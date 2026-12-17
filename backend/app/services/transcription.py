from __future__ import annotations

import contextlib
import json
import inspect
import logging
import os
import re
import socket
import sys
import threading
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, Optional, Protocol
from uuid import NAMESPACE_URL, uuid4, uuid5

from ..config import AppConfig
from ..db import Database
from ..domain import canonical_json, seconds_to_ms
from .media import CancelledError


class TranscriptionError(RuntimeError):
    pass


_CUDA_DLL_HANDLES: list[Any] = []
_CONFIGURED_CUDA_DIRS: set[str] = set()
_EXPECTED_UNSET = object()


def _configure_windows_cuda_dll_search() -> list[str]:
    """Expose existing CUDA DLL bundles to CTranslate2 for this process only.

    PyTorch's Windows wheel keeps cuBLAS/cuDNN beside ``torch.dll`` rather than
    on the machine PATH. CTranslate2 loads those same compatible DLLs by name.
    Discovering the base interpreter's existing Torch bundle lets this local
    venv use the RTX GPU without changing system PATH, drivers, or CUDA installs.
    """

    if sys.platform != "win32":
        return []
    candidates: list[Path] = []
    configured = os.getenv("STANLEY_CUDA_DLL_DIR")
    if configured:
        candidates.append(Path(configured).expanduser())
    candidates.append(Path(sys.prefix) / "Lib" / "site-packages" / "torch" / "lib")
    base_executable = Path(getattr(sys, "_base_executable", sys.executable))
    candidates.append(base_executable.parent / "Lib" / "site-packages" / "torch" / "lib")
    cuda_path = os.getenv("CUDA_PATH")
    if cuda_path:
        candidates.append(Path(cuda_path) / "bin")

    added: list[str] = []
    path_entries = {value.casefold() for value in os.environ.get("PATH", "").split(os.pathsep) if value}
    for candidate in candidates:
        try:
            directory = candidate.resolve()
        except OSError:
            continue
        key = str(directory).casefold()
        if key in _CONFIGURED_CUDA_DIRS or not directory.is_dir():
            continue
        if not any(directory.glob("cublas64_*.dll")):
            continue
        if key not in path_entries:
            os.environ["PATH"] = str(directory) + os.pathsep + os.environ.get("PATH", "")
            path_entries.add(key)
        if hasattr(os, "add_dll_directory"):
            try:
                _CUDA_DLL_HANDLES.append(os.add_dll_directory(str(directory)))
            except OSError:
                # Process PATH is the lookup used by the current CTranslate2
                # Windows build, so add_dll_directory is useful but optional.
                pass
        _CONFIGURED_CUDA_DIRS.add(key)
        added.append(str(directory))
    return added


@dataclass(frozen=True)
class TranscriptWord:
    ordinal: int
    start_ms: int
    end_ms: int
    text: str
    normalized_text: str
    confidence: Optional[float] = None


@dataclass(frozen=True)
class TranscriptSegment:
    ordinal: int
    start_ms: int
    end_ms: int
    text: str
    speaker_label: Optional[str] = None
    confidence: Optional[float] = None


@dataclass(frozen=True)
class TranscriptResult:
    engine: str
    model: str
    language: str
    text: str
    segments: list[TranscriptSegment]
    words: list[TranscriptWord]
    metadata: dict[str, Any]


class TranscriptAdapter(Protocol):
    def transcribe(
        self,
        source_path: Path,
        audio_path: Path,
        cancelled: Callable[[], bool] = lambda: False,
        initial_prompt: Optional[str] = None,
    ) -> TranscriptResult: ...


class SidecarTranscriptAdapter:
    """Deterministic fixture adapter, only constructed behind the explicit test flag.

    Contract: ``<source>.transcript.json`` containing millisecond timestamps.
    It is intentionally not a production fallback because fabricated timing would
    make editing and exports unsafe.
    """

    def transcribe(
        self,
        source_path: Path,
        audio_path: Path,
        cancelled: Callable[[], bool] = lambda: False,
        initial_prompt: Optional[str] = None,
    ) -> TranscriptResult:
        del audio_path, initial_prompt
        if cancelled():
            raise CancelledError("job cancelled")
        sidecar = source_path.with_suffix(".transcript.json")
        if not sidecar.exists():
            sidecar = Path(str(source_path) + ".transcript.json")
        if not sidecar.exists():
            raise TranscriptionError(f"fixture transcript sidecar not found: {sidecar}")
        try:
            # Windows PowerShell 5.1 writes UTF-8 JSON with a BOM by default.
            payload = json.loads(sidecar.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError) as exc:
            raise TranscriptionError(f"invalid transcript sidecar: {exc}") from exc
        if cancelled():
            raise CancelledError("job cancelled")
        if payload.get("schema_version") != 1:
            raise TranscriptionError("fixture transcript schema_version must be 1")
        segments = [
            TranscriptSegment(
                ordinal=index,
                start_ms=int(item["start_ms"]),
                end_ms=int(item["end_ms"]),
                text=str(item["text"]).strip(),
                speaker_label=str(item["speaker_label"]) if item.get("speaker_label") else None,
                confidence=float(item["confidence"]) if item.get("confidence") is not None else None,
            )
            for index, item in enumerate(payload.get("segments", []))
        ]
        words = [
            TranscriptWord(
                ordinal=int(item.get("ordinal", index)),
                start_ms=int(item["start_ms"]),
                end_ms=int(item["end_ms"]),
                text=str(item["text"]).strip(),
                normalized_text=str(item.get("normalized_text") or item["text"]).strip().lower(),
                confidence=float(item["confidence"]) if item.get("confidence") is not None else None,
            )
            for index, item in enumerate(payload.get("words", []))
        ]
        _validate_result(segments, words)
        return TranscriptResult(
            engine="fixture-sidecar",
            model="deterministic-smoke-test",
            language=str(payload.get("language") or "en"),
            text=str(payload.get("text") or " ".join(segment.text for segment in segments)).strip(),
            segments=segments,
            words=words,
            metadata={"fixture_only": True, "sidecar": str(sidecar)},
        )


# A short, punctuated context encourages natural casing and sentence breaks.
STYLE_ANCHOR = "Yeah, exactly. No, I don't think so. Wait, what did he say? Okay, well, that's the thing."
BRITISH_ANCHOR = "The colour was my favourite, I realise. We apologise to the neighbours."
ECHO_RETRY_ANCHOR = "Right, so here is what happened. I mean, it is fine, is it not? Hold on, let me think."
RECOGNITION_CHUNK_SECONDS = 240.
RECOGNITION_CHUNK_SEARCH_SECONDS = 60.
DRIFT_RETRY_SHARE = .25
# More unhearable stretches than this in one episode is a device problem.
MAX_SKIPPED_CHUNKS = 3

# A full graphics card is retried this many times, this far apart, per stretch.
DEVICE_RETRIES = 4
DEVICE_RETRY_WAIT_S = 20.0
_DEVICE_ERROR = re.compile(r"out of memory|cuda|cudnn|cublas|\bgpu\b|device", re.I)


def _device_error(error: BaseException) -> bool:
    """True for a graphics-card failure (no memory, driver), not a recogniser fault."""
    return bool(_DEVICE_ERROR.search(f"{type(error).__name__}: {error}"))


def _pause(seconds: float, cancelled: Callable[[], bool]) -> None:
    waited = 0.0
    while waited < seconds:
        if cancelled():
            raise CancelledError("job cancelled")
        time.sleep(min(0.5, seconds - waited))
        waited += 0.5


# Held while one episode is being recognised on the graphics card.
_GPU_RECOGNITION = threading.Lock()
_IPV4_LOCK = threading.Lock()
_CACHED_WHISPER_FALLBACKS = (
    "large-v3-turbo",
    "large-v3",
    "medium",
    "medium.en",
    "small",
    "small.en",
    "base",
    "base.en",
)
_LOG = logging.getLogger(__name__)


@contextlib.contextmanager
def _prefer_ipv4() -> Iterator[None]:
    """Temporarily resolve hostnames to IPv4 only when Windows IPv6 resets Hub connections."""
    with _IPV4_LOCK:
        original_getaddrinfo = socket.getaddrinfo

        def _ipv4_getaddrinfo(host: Any, port: Any, family: int = 0, *args: Any, **kwargs: Any) -> Any:
            target_family = socket.AF_INET if family in (0, socket.AF_UNSPEC) else family
            return original_getaddrinfo(host, port, target_family, *args, **kwargs)

        socket.getaddrinfo = _ipv4_getaddrinfo  # type: ignore[assignment]
        try:
            yield
        finally:
            socket.getaddrinfo = original_getaddrinfo  # type: ignore[assignment]


def _resolve_whisper_model_source(
    faster_whisper_module: Any,
    model_name: str,
    *,
    language: Optional[str] = None,
    task: str = "transcribe",
) -> tuple[str, str]:
    """Return (model_path_or_name, effective_model_name) using local cache first, then IPv4 retry, then cached fallback."""
    if Path(model_name).is_dir():
        return model_name, model_name
    download_model = getattr(faster_whisper_module, "download_model", None)
    if not callable(download_model):
        return model_name, model_name

    # 1. Offline-first: if the requested model is already cached on disk, never hit Hugging Face.
    try:
        local_path = download_model(model_name, local_files_only=True)
        if local_path:
            return str(local_path), model_name
    except Exception:
        pass

    # 2. Download over default network, retrying over IPv4 if IPv6 resets (common WinError 10054 on Windows).
    first_error: Optional[Exception] = None
    try:
        downloaded = download_model(model_name)
        if downloaded:
            return str(downloaded), model_name
    except Exception as exc:
        first_error = exc
        try:
            with _prefer_ipv4():
                downloaded = download_model(model_name)
            if downloaded:
                _LOG.info("Downloaded Whisper model %s over IPv4 fallback.", model_name)
                return str(downloaded), model_name
        except Exception as ipv4_exc:
            first_error = ipv4_exc

    # 3. Still unreachable: fall back cleanly to the best compatible already-cached Whisper model on disk.
    effective_lang = str(language or "en").strip().lower()
    needs_multilingual = task == "translate" or effective_lang != "en"
    for fallback in _CACHED_WHISPER_FALLBACKS:
        if fallback == model_name:
            continue
        if needs_multilingual and fallback.endswith(".en"):
            continue
        if task == "translate" and "turbo" in fallback:
            continue
        try:
            local_fallback = download_model(fallback, local_files_only=True)
            if local_fallback:
                _LOG.warning(
                    "Whisper model %s could not be downloaded (%s); using locally cached %s instead.",
                    model_name,
                    first_error,
                    fallback,
                )
                return str(local_fallback), fallback
        except Exception:
            continue

    if first_error is not None:
        raise first_error
    return model_name, model_name


@contextlib.contextmanager
def _gpu_turn(cancelled: Callable[[], bool]) -> Iterator[None]:
    """Wait for the graphics card, giving up promptly if the job is cancelled."""
    while not _GPU_RECOGNITION.acquire(timeout=0.5):
        if cancelled():
            raise CancelledError("job cancelled")
    try:
        yield
    finally:
        _GPU_RECOGNITION.release()


def caption_style_prompt(
    names: Iterable[str] = (),
    vocabulary: Iterable[str] = (),
    *,
    british: bool = False,
    english_anchor: bool = True,
) -> tuple[str, int]:
    """A punctuated, properly cased prompt carrying the page's names and terms.

    Returns the prompt and how many page terms fitted. The conversational
    anchor always comes last: Whisper keeps only the final ~220 tokens.
    Skipped for non-English transcripts so foreign speech isn't biased toward English.
    """
    terms: list[str] = []
    seen: set[str] = set()
    for value in [*names, *vocabulary]:
        term = " ".join(str(value).split()).strip(" ,.")
        if not term or term.casefold() in seen:
            continue
        if sum(len(item) + 2 for item in terms) + len(term) > 520:
            break
        seen.add(term.casefold())
        terms.append(term)
    parts = []
    if terms:
        listed = ", ".join(terms)
        parts.append(listed[:1].upper() + listed[1:] + ".")
    if english_anchor:
        if british:
            parts.append(BRITISH_ANCHOR)
        parts.append(STYLE_ANCHOR)
    return " ".join(parts), len(terms)


def select_whisper_model_for_language(
    configured_model: str,
    device: str,
    language: Optional[str],
    task: str = "transcribe",
) -> str:
    """Choose a compatible Whisper model when a show uses a non-English language or translation."""
    model = str(configured_model or "small.en").strip()
    is_cpu = str(device or "").strip().lower() == "cpu"
    is_en_only = model.lower().endswith(".en")
    is_turbo = "turbo" in model.lower()
    if task == "translate":
        if is_en_only or is_turbo:
            return "small" if is_cpu else "medium"
        return model
    if language != "en" and is_en_only:
        return "small" if is_cpu else "large-v3-turbo"
    return model


def recognition_pace(seconds: float, audio_seconds: Any) -> dict[str, float]:
    """How long the listening took and how many times faster than the audio it ran.

    Saved with the transcript: an episode once took eight hours to hear on the
    graphics card (normally under one) and nothing recorded that it had.
    """
    pace = {"recognition_seconds": round(max(0.0, float(seconds)), 1)}
    try:
        audio = float(audio_seconds)
    except (TypeError, ValueError):
        return pace
    if audio > 0 and seconds > 0:
        pace["recognition_speed"] = round(audio / seconds, 2)
    return pace


def style_drift(segments: Iterable[Any]) -> float:
    """Share of spoken time written as unpunctuated lowercase.

    That degraded mode is not just cosmetic: the same stretches drop
    overlapping speech and mishear words, so it is worth a second listen.
    """
    total = bad = 0.
    for segment in segments:
        length = max(0., float(segment.end) - float(segment.start))
        text = str(segment.text).strip()
        total += length
        if len(text.split()) >= 6 and text[:1].islower() and not re.search(r"[.,!?]", text):
            bad += length
    return bad / total if total else 0.


def prompt_echo(segments: Iterable[Any], prompt: Optional[str], *, run: int = 6) -> list[tuple[int, int]]:
    """(segment, word) positions where Whisper recited its own prompt.

    One saved episode had real dialogue replaced by "Names and terms for this
    page" - the old prompt, read back. Six consecutive prompt words in prompt
    order is not something a speaker says by chance.
    """
    tokens = [_normalize(token) for token in str(prompt or "").split()]
    tokens = [token for token in tokens if token]
    if len(tokens) < run:
        return []
    following: dict[str, set[int]] = {}
    for index, token in enumerate(tokens):
        following.setdefault(token, set()).add(index)
    flat = [(s_index, w_index, _normalize(str(word.word)))
            for s_index, segment in enumerate(segments) for w_index, word in enumerate(segment.words or [])]
    flat = [item for item in flat if item[2]]
    echoed: list[tuple[int, int]] = []
    start = 0
    while start < len(flat):
        best = 0
        for position in following.get(flat[start][2], ()):
            length = 0
            while start + length < len(flat) and position + length < len(tokens) and flat[start + length][2] == tokens[position + length]:
                length += 1
            best = max(best, length)
        if best >= run:
            echoed.extend((s_index, w_index) for s_index, w_index, _ in flat[start:start + best])
            start += best
        else:
            start += 1
    return echoed


def recognition_chunks(speech: list[tuple[float, float]], duration: float, *,
                       target: float = RECOGNITION_CHUNK_SECONDS, search: float = RECOGNITION_CHUNK_SEARCH_SECONDS) -> list[tuple[float, float]]:
    """Split long audio at real pauses, so the style prompt is restated often.

    A bad stretch can then only affect its own few minutes, never the rest of
    an episode. Cuts land mid-pause; a word is never split.
    """
    if duration <= target + search:
        return [(0., duration)]
    gaps = [(a_end, b_start) for (_, a_end), (b_start, _) in zip(speech, speech[1:]) if b_start - a_end >= .3]
    edges = [0.]
    while duration - edges[-1] > target + search:
        goal = edges[-1] + target
        near = [gap for gap in gaps if abs((gap[0] + gap[1]) / 2 - goal) <= search]
        # Prefer a long pause, but not one far from the goal.
        best = max(near, key=lambda gap: min(gap[1] - gap[0], 2.) - abs((gap[0] + gap[1]) / 2 - goal) / search, default=None)
        edges.append((best[0] + best[1]) / 2 if best else goal)
    edges.append(duration)
    return list(zip(edges, edges[1:]))


class FasterWhisperAdapter:
    def __init__(self, model_name: str, device: str, compute_type: str = "auto") -> None:
        self.model_name = model_name
        self.device = device
        self.compute_type = compute_type

    @staticmethod
    def _long_audio(audio_path: Path) -> Optional[tuple[Any, list[tuple[float, float]]]]:
        """Samples plus pause-based chunks for long 16 kHz audio, else None."""
        import wave
        try:
            with wave.open(str(audio_path), "rb") as wav:
                rate, frames = wav.getframerate(), wav.getnframes()
        except (OSError, EOFError, wave.Error):
            return None
        if not rate or frames / rate <= RECOGNITION_CHUNK_SECONDS + RECOGNITION_CHUNK_SEARCH_SECONDS:
            return None
        try:
            from faster_whisper.audio import decode_audio  # type: ignore
            from faster_whisper.vad import VadOptions, get_speech_timestamps  # type: ignore
        except ImportError:
            return None
        samples = decode_audio(str(audio_path), sampling_rate=16000)
        speech = [(item["start"] / 16000, item["end"] / 16000) for item in get_speech_timestamps(
            samples, VadOptions(min_speech_duration_ms=100, min_silence_duration_ms=300, speech_pad_ms=0))]
        return samples, recognition_chunks(speech, len(samples) / 16000)

    def _recognise(self, model: Any, audio_path: Path, options: dict[str, Any], initial_prompt: Optional[str],
                   language: Optional[str], cancelled: Callable[[], bool], progress: Callable[[float], None]) -> tuple[list[Any], Any, dict[str, Any]]:
        from types import SimpleNamespace

        echoes = [0]

        def once(audio: Any, prompt: Optional[str], language: Optional[str], offset: float, total: Optional[float], report: bool,
                 overrides: Optional[dict[str, Any]] = None) -> tuple[list[Any], Any]:
            stream, info = model.transcribe(audio, initial_prompt=prompt or None, language=language, **{**options, **(overrides or {})})
            heard = []
            for segment in stream:
                if cancelled():
                    raise CancelledError("job cancelled")
                heard.append(segment)
                if report:
                    progress(min(1.0, (offset + float(segment.end)) / max(1.0, total if total is not None else float(getattr(info, "duration", 1)))))
            return heard, info

        def listen(audio: Any, prompt: Optional[str], language: Optional[str], offset: float, total: Optional[float], report: bool = True) -> tuple[list[Any], Any]:
            heard, info = once(audio, prompt, language, offset, total, report)
            if not prompt_echo(heard, prompt):
                return heard, info
            # Whisper recited its prompt instead of the speech. Listen again
            # with different words in front of it; if it still recites them,
            # those words were never spoken and are removed.
            echoes[0] += 1
            other = ECHO_RETRY_ANCHOR if STYLE_ANCHOR in str(prompt) else STYLE_ANCHOR
            heard, _ = once(audio, other, language or getattr(info, "language", None), offset, total, False)
            recited = set(prompt_echo(heard, other))
            if not recited:
                return heard, info
            cleaned = []
            for s_index, segment in enumerate(heard):
                kept = [word for w_index, word in enumerate(segment.words or []) if (s_index, w_index) not in recited]
                if kept:
                    cleaned.append(SimpleNamespace(start=float(kept[0].start), end=float(kept[-1].end),
                                                   text="".join(str(word.word) for word in kept), words=kept))
            return cleaned, info

        plan = self._long_audio(audio_path)
        if plan is None:
            segments, info = listen(str(audio_path), initial_prompt, language, 0., None)
            return segments, info, {"recognition_chunks": 1, "style_drift": round(style_drift(segments), 3),
                                    **({"prompt_echo_retries": echoes[0]} if echoes[0] else {})}
        samples, chunks = plan
        total = len(samples) / 16000
        segments: list[Any] = []
        info: Any = None
        retried = 0
        tail = ""
        skipped: list[list[float]] = []
        for start, end in chunks:
            if cancelled():
                raise CancelledError("job cancelled")
            piece = samples[round(start * 16000):round(end * 16000)]
            # Recent, well-written dialogue keeps names and context flowing
            # across the chunk seam without carrying a degraded style over.
            try:
                heard, chunk_info = listen(piece, " ".join(filter(None, [initial_prompt, tail])), language, start, total)
            except CancelledError:
                raise
            except Exception as first_error:
                if _device_error(first_error):
                    # The graphics card ran out of room, usually because another
                    # program is using it too. That says nothing about this
                    # stretch of audio, so it is never left out for it: wait
                    # for room and hear it again, and if the card stays full
                    # let the caller fall back as before.
                    heard_it = False
                    for _attempt in range(DEVICE_RETRIES):
                        _pause(DEVICE_RETRY_WAIT_S, cancelled)
                        try:
                            heard, chunk_info = listen(piece, " ".join(filter(None, [initial_prompt, tail])), language, start, total)
                            heard_it = True
                            break
                        except CancelledError:
                            raise
                        except Exception as again:
                            if not _device_error(again):
                                break
                    if not heard_it:
                        raise first_error
                else:
                    # One four-minute stretch the recogniser chokes on used to
                    # fail the whole pass, which then re-ran the entire episode
                    # on the CPU (a 52-minute episode took over two hours).
                    # Hear the stretch once more without the carried-over
                    # context; if it still fails, leave it out and say so.
                    try:
                        heard, chunk_info = once(piece, initial_prompt, language, start, total, False,
                                                 {"condition_on_previous_text": False})
                    except CancelledError:
                        raise
                    except Exception:
                        # Nothing heard yet, or stretch after stretch failing,
                        # is a device problem rather than one bad stretch: let
                        # the caller fall back.
                        if not segments or len(skipped) >= MAX_SKIPPED_CHUNKS:
                            raise first_error
                        skipped.append([round(start, 1), round(end, 1)])
                        tail = ""
                        continue
            info = info or chunk_info
            language = language or getattr(chunk_info, "language", None)
            if style_drift(heard) > DRIFT_RETRY_SHARE:
                # Listen again in minute-long pieces, each restating the style.
                retried += 1
                again: list[Any] = []
                voiced = [(float(s.start), float(s.end)) for s in heard]
                try:
                    for a, b in recognition_chunks(voiced, end - start, target=60., search=20.):
                        if cancelled():
                            raise CancelledError("job cancelled")
                        # A second listen to the same audio is not new progress.
                        part, _ = listen(piece[round(a * 16000):round(b * 16000)], initial_prompt, language, start + a, total, report=False)
                        again.extend(SimpleNamespace(start=float(s.start) + a, end=float(s.end) + a, text=s.text, words=[
                            SimpleNamespace(word=w.word, start=float(w.start) + a, end=float(w.end) + a, probability=w.probability)
                            for w in (s.words or [])]) for s in part)
                    if again and style_drift(again) < style_drift(heard):
                        heard = again
                except CancelledError:
                    raise
                except Exception:
                    # Drift retry is optional; keep the already-succeeded pass.
                    pass
            for segment in heard:
                segments.append(SimpleNamespace(
                    start=float(segment.start) + start, end=float(segment.end) + start, text=segment.text,
                    words=[SimpleNamespace(word=w.word, start=float(w.start) + start, end=float(w.end) + start, probability=w.probability)
                           for w in (segment.words or [])]))
            text = " ".join(str(s.text).strip() for s in heard)
            tail = (text if len(text) <= 160 else text[-160:].split(" ", 1)[-1]) if style_drift(heard) <= .05 and re.search(r"[.!?]$", text) else ""
        if info is None:
            info = SimpleNamespace(language=language or "en", language_probability=None, duration=total)
        # A long episode is heard in pieces and `info` describes only the first,
        # so the whole length is passed on for the speed record.
        return segments, info, {"recognition_chunks": len(chunks), "drift_retries": retried, "style_drift": round(style_drift(segments), 3),
                                "audio_seconds": round(total, 1),
                                **({"prompt_echo_retries": echoes[0]} if echoes[0] else {}),
                                **({"skipped_chunks": skipped} if skipped else {})}

    def transcribe(
        self,
        source_path: Path,
        audio_path: Path,
        cancelled: Callable[[], bool] = lambda: False,
        initial_prompt: Optional[str] = None,
        hotwords: Optional[str] = None,
        quality: bool = False,
        language: Optional[str] = None,
        task: str = "transcribe",
        progress: Callable[[float], None] = lambda value: None,
    ) -> TranscriptResult:
        del source_path
        if cancelled():
            raise CancelledError("job cancelled")
        try:
            import faster_whisper  # type: ignore
            from faster_whisper import WhisperModel  # type: ignore
        except ImportError as exc:
            raise TranscriptionError(
                "faster-whisper is not installed. Install backend/requirements-whisper.txt into the project virtual environment."
            ) from exc
        try:
            resolved_model_source, effective_model_name = _resolve_whisper_model_source(
                faster_whisper, self.model_name, language=language, task=task,
            )
        except Exception as exc:
            raise TranscriptionError(f"faster-whisper could not load model {self.model_name!r}: {exc}") from exc
        requested = self.device.lower()
        cuda_dll_directories = _configure_windows_cuda_dll_search() if requested in {"auto", "cuda"} else []
        devices = ["cuda", "cpu"] if requested in {"auto", "cuda"} else ["cpu"]
        errors: list[str] = []
        actual_device = devices[0]
        info: Any = None
        raw_segments: list[Any] = []
        recognition: dict[str, Any] = {}
        options: dict[str, Any] = {
            "word_timestamps": True,
            "vad_filter": True,
            "task": "translate" if task == "translate" else "transcribe",
            # Earlier dialogue carries the prompt's punctuated style forward;
            # without it Whisper falls back to lowercase and drops speech.
            "condition_on_previous_text": True,
            # Suppress phantom hallucinations across sustained silences.
            "hallucination_silence_threshold": 2.0,
            # Biases decoding toward the page's recurring names far more
            # strongly than the prompt alone (faster-whisper >= 1.0).
            "hotwords": hotwords or None,
            **({"beam_size": 8, "vad_parameters": {"min_silence_duration_ms": 500, "speech_pad_ms": 400}} if quality else {}),
        }
        for candidate_device in devices:
            if cancelled():
                raise CancelledError("job cancelled")
            if self.compute_type == "auto":
                compute_type = "float16" if candidate_device == "cuda" else "int8"
            elif candidate_device == "cpu" and "float16" in self.compute_type:
                compute_type = "int8"
            else:
                compute_type = self.compute_type
            device_model_source = resolved_model_source
            device_model_name = effective_model_name
            if candidate_device == "cpu" and errors:
                # Stepping down from CUDA to CPU: pick a CPU-sized model so a 1h episode doesn't stall on large-v3-turbo.
                cpu_target = select_whisper_model_for_language(self.model_name, "cpu", language, task)
                if cpu_target != effective_model_name:
                    try:
                        device_model_source, device_model_name = _resolve_whisper_model_source(
                            faster_whisper, cpu_target, language=language, task=task,
                        )
                    except Exception:
                        pass
            try:
                # One episode on the graphics card at a time: two models share
                # its memory badly (the second spills into system memory and
                # both crawl, or one fails and re-runs on the CPU).
                with _gpu_turn(cancelled) if candidate_device == "cuda" else contextlib.nullcontext():
                    model = WhisperModel(device_model_source, device=candidate_device, compute_type=compute_type)
                    try:
                        listening_began = time.monotonic()
                        raw_segments, info, recognition = self._recognise(model, audio_path, options, initial_prompt, language, cancelled, progress)
                        recognition = {**recognition, **recognition_pace(
                            time.monotonic() - listening_began, recognition.get("audio_seconds") or getattr(info, "duration", None))}
                    finally:
                        del model  # free the card's memory before the next episode loads
                        import gc
                        gc.collect()
                actual_device = candidate_device
                effective_model_name = device_model_name
                break
            except CancelledError:
                raise
            except Exception as exc:
                errors.append(f"{candidate_device}: {exc}")
                exc = None  # release traceback references to model/VRAM before fallback
                import gc
                gc.collect()
        else:
            raise TranscriptionError("faster-whisper failed on available devices: " + " | ".join(errors))

        # VAD may omit trailing silence, so the final spoken segment need not
        # reach the file duration. Mark recognition complete before timing checks.
        progress(1.0)
        segments: list[TranscriptSegment] = []
        words: list[TranscriptWord] = []
        ordinal = 0
        prev_seg_start = 0
        prev_word_start = 0
        for segment_index, segment in enumerate(raw_segments):
            segment_words = list(segment.words or [])
            confidence_values = [float(word.probability) for word in segment_words if word.probability is not None]
            seg_start = max(0, prev_seg_start, seconds_to_ms(max(0.0, float(segment.start))))
            seg_end = max(seg_start + 1, seconds_to_ms(max(0.0, float(segment.end))))
            prev_seg_start = seg_start
            segments.append(
                TranscriptSegment(
                    ordinal=segment_index,
                    start_ms=seg_start,
                    end_ms=seg_end,
                    text=str(segment.text).strip(),
                    confidence=sum(confidence_values) / len(confidence_values) if confidence_values else None,
                )
            )
            for word in segment_words:
                text = str(word.word).strip()
                if not text:
                    continue
                start_ms = max(0, prev_word_start, seconds_to_ms(max(0.0, float(word.start))))
                end_ms = max(start_ms, seconds_to_ms(max(0.0, float(word.end))))
                prev_word_start = start_ms
                words.append(
                    TranscriptWord(
                        ordinal=ordinal,
                        start_ms=start_ms,
                        end_ms=end_ms,
                        text=text,
                        normalized_text=_normalize(text),
                        confidence=float(word.probability) if word.probability is not None else None,
                    )
                )
                ordinal += 1
        _validate_result(segments, words)
        language = str(getattr(info, "language", "en"))
        language_probability = getattr(info, "language_probability", None)
        metadata = {
            "language_probability": language_probability,
            "word_timestamps": True,
            "diarization": False,
            "quality_pass": quality,
            "requested_device": requested,
            "actual_device": actual_device,
            **recognition,
        }
        if cuda_dll_directories:
            metadata["cuda_dll_directories"] = cuda_dll_directories
        if errors:
            metadata["device_fallback"] = errors[0]
        if effective_model_name != self.model_name:
            metadata["requested_model"] = self.model_name
            metadata["model_fallback"] = effective_model_name
        return TranscriptResult(
            engine="faster-whisper",
            model=effective_model_name,
            language=language,
            text=" ".join(segment.text for segment in segments),
            segments=segments,
            words=words,
            metadata=metadata,
        )


def _normalize(text: str) -> str:
    return re.sub(r"[^a-z0-9']+", "", text.lower())


def join_word_fragments(result: TranscriptResult) -> TranscriptResult:
    """Whisper can split 'high' + '-end' or 'it' + "'s" into fake words."""
    words: list[TranscriptWord] = []
    ordinal_map: dict[int, int] = {}
    for word in result.words:
        continuation = len(word.text) > 1 and word.text[0] in "-'’" and word.text[1].isalpha()
        # "48" + ".6" is one number, "10" + ",000" one figure.
        decimal = bool(words and re.match(r"[.,]\d", word.text) and words[-1].text[-1:].isdigit())
        if words and (continuation or decimal) and word.start_ms - words[-1].end_ms <= 150 and not re.search(r"[.,!?;:]$", words[-1].text):
            previous = words[-1]
            text = previous.text + word.text
            scores = [s for s in (previous.confidence, word.confidence) if s is not None]
            words[-1] = replace(previous, text=text, normalized_text=_normalize(text), end_ms=max(previous.end_ms, word.end_ms), confidence=min(scores) if scores else None)
            ordinal_map[word.ordinal] = previous.ordinal
        else:
            ordinal_map[word.ordinal] = len(words)
            words.append(replace(word, ordinal=len(words)))
    metadata = dict(result.metadata)
    if len(words) != len(result.words):
        metadata["joined_word_fragments"] = metadata.get("joined_word_fragments", 0) + len(result.words)-len(words)
        if "alignment" in metadata:
            alignment = dict(metadata["alignment"])
            unaligned = sorted({ordinal_map[i] for i in alignment.get("unaligned_ordinals", []) if i in ordinal_map})
            alignment.update(unaligned_ordinals=unaligned, unaligned_words=len(unaligned), aligned_words=len(words)-len(unaligned))
            metadata["alignment"] = alignment
    return replace(result, words=words, metadata=metadata)


def _sound_key(word: str) -> str:
    """Rough English sound of a name: Carin/Karin, Wynter/Winter, Jerald/Gerald."""
    text = re.sub(r"[^a-z]", "", word.lower())
    text = text.replace("ph", "f").replace("ck", "k").replace("gh", "g")
    text = re.sub(r"c(?=[eiy])", "s", text).replace("c", "k").replace("q", "k").replace("x", "ks").replace("z", "s")
    text = re.sub(r"g(?=[eiy])", "j", text)
    text = text[:1] + text[1:].replace("h", "")
    text = re.sub(r"[aeiouy]+", "a", text)
    return re.sub(r"(.)\1+", r"\1", text)


def respell_known_names(result: TranscriptResult, names: Iterable[str]) -> TranscriptResult:
    """Spell a page's saved names the way the page spells them.

    Whisper hears "Carin" where the show writes "Karin". Only a capitalised
    word that sounds exactly like one saved name, and is not already a saved
    name, changes; ordinary words and near-misses are left alone.
    """
    by_sound: dict[str, set[str]] = {}
    known: set[str] = set()
    for name in names:
        for token in str(name).split():
            token = token.strip(".,'\"")
            if len(token) >= 4 and token[:1].isupper() and token.isalpha():
                by_sound.setdefault(_sound_key(token), set()).add(token)
                known.add(token.casefold())
    if not by_sound:
        return result
    pattern = re.compile(r"(\W*)([A-Za-z]+)((?:['’]s)?\W*)")
    # A capital after a full stop proves nothing ("Murder" is not "Northport").
    # A spelling counts as a name only once it is capitalised mid-sentence.
    spellings: dict[str, str] = {}
    sentence_start = True
    for word in result.words:
        match = pattern.fullmatch(word.text)
        if match and not sentence_start:
            heard = match.group(2)
            options = by_sound.get(_sound_key(heard))
            if options and len(options) == 1 and heard[:1].isupper() and len(heard) >= 4 and heard.casefold() not in known:
                spellings[heard] = next(iter(options))
        sentence_start = bool(re.search(r"[.!?][\"'”’)\]]*$", word.text))
    if not spellings:
        return result
    changed = 0
    words: list[TranscriptWord] = []
    for word in result.words:
        match = pattern.fullmatch(word.text)
        if match and match.group(2) in spellings:
            text = match.group(1) + spellings[match.group(2)] + match.group(3)
            words.append(replace(word, text=text, normalized_text=_normalize(text)))
            changed += 1
        else:
            words.append(word)
    return replace(result, words=words, metadata={**result.metadata, "known_names_respelled": changed})


def _drop_words(result: TranscriptResult, ordinals: set[int]) -> TranscriptResult:
    """Remove words by ordinal, renumbering the rest and their alignment notes."""
    if not ordinals:
        return result
    renumber: dict[int, int] = {}
    words: list[TranscriptWord] = []
    after_removed = False
    for word in result.words:
        if word.ordinal in ordinals:
            after_removed = True
            continue
        if after_removed and word.text[:1].islower() and (not words or re.search(r"(?<!\.\.)[.!?][\"'”’)\]]*$", words[-1].text)):
            # The removed words began this sentence; it still starts with a capital.
            word = replace(word, text=word.text[:1].upper() + word.text[1:])
        after_removed = False
        renumber[word.ordinal] = len(words)
        words.append(replace(word, ordinal=len(words)))
    metadata = dict(result.metadata)
    if "alignment" in metadata:
        alignment = dict(metadata["alignment"])
        unaligned = sorted(renumber[i] for i in alignment.get("unaligned_ordinals", []) if i in renumber)
        alignment.update(unaligned_ordinals=unaligned, unaligned_words=len(unaligned))
        metadata["alignment"] = alignment
    if "reference_subtitles" in metadata:
        metadata["reference_subtitles"] = {**metadata["reference_subtitles"], "unconfirmed_dropped": len(ordinals)}
    return replace(result, words=words, text=" ".join(word.text for word in words), metadata=metadata)


def _unconfirmed_words(result: TranscriptResult, offered: set[int], scores: dict[int, float]) -> set[int]:
    """Subtitle-only words the audio alignment did not really find.

    Official subtitles are sometimes reworded, so a word the recogniser never
    heard needs acoustic evidence: a confident phonetic match with real length.
    """
    by_ordinal = {word.ordinal: word for word in result.words}
    failed = {ordinal for ordinal in offered
              if scores.get(ordinal, 0.) < .35 or by_ordinal[ordinal].end_ms - by_ordinal[ordinal].start_ms < 50}
    # A phrase is confirmed whole or not at all: keeping "was..." from an
    # unconfirmed "Well, it was..." would leave a stray fragment on screen.
    rejected: set[int] = set()
    for ordinal in sorted(offered):
        if ordinal - 1 in offered:
            continue
        run = [ordinal]
        while run[-1] + 1 in offered:
            run.append(run[-1] + 1)
        if failed.intersection(run):
            rejected.update(run)
    return rejected


def _segment_membership(result: TranscriptResult) -> list[int]:
    """Index of the segment each word was recognised in (by Whisper's clock)."""
    from bisect import bisect_right
    starts = [segment.start_ms for segment in result.segments]
    return [max(0, bisect_right(starts, word.start_ms) - 1) if starts else -1 for word in result.words]


def _refresh_segments(result: TranscriptResult, membership: list[int]) -> TranscriptResult:
    """Make sentence text and spans follow their corrected, retimed words."""
    if not result.segments or len(membership) != len(result.words):
        return result
    grouped: dict[int, list[TranscriptWord]] = {}
    for word, index in zip(result.words, membership):
        grouped.setdefault(index, []).append(word)
    segments: list[TranscriptSegment] = []
    for index, segment in enumerate(result.segments):
        words = grouped.get(index)
        if words:
            start = words[0].start_ms
            if segments:
                start = max(start, segments[-1].start_ms)
            segment = replace(segment, start_ms=start, end_ms=max(start + 1, words[-1].end_ms), text=" ".join(word.text for word in words))
        elif segments and segment.start_ms < segments[-1].start_ms:
            segment = replace(segment, start_ms=segments[-1].start_ms, end_ms=max(segment.end_ms, segments[-1].start_ms + 1))
        segments.append(replace(segment, ordinal=len(segments)))
    return replace(result, segments=segments, text=" ".join(segment.text for segment in segments))


# Whisper sometimes loops: the same few words over and over with no real
# length, or faster than anyone speaks. Real repeats ("Sit." x9 to a dog,
# "Push," x12 at a lambing) carry speech timing and stay. A library scan on
# 2026-11-09 found 480 runs of 4+ back-to-back repeats; the ~50 with this
# signature were all garbage, e.g. "and" x234 with 90% zero-length words.
LOOP_MIN_REPEATS = 4
LOOP_MAX_GRAM = 6
LOOP_ZERO_MS = 20
LOOP_ZERO_SHARE = .5
LOOP_MAX_WORDS_PER_S = 8.


def _repetition_loop_ordinals(words: list[TranscriptWord]) -> set[int]:
    """Ordinals of every repeat after the first saying, in loops only."""
    tokens = [word.normalized_text for word in words]
    dropped: set[int] = set()
    index = 0
    while index < len(tokens):
        best: Optional[tuple[int, int]] = None
        for size in range(1, LOOP_MAX_GRAM + 1):
            if index + LOOP_MIN_REPEATS * size > len(tokens):
                break
            gram = tokens[index:index + size]
            if not all(gram):
                continue
            repeats = 1
            while tokens[index + repeats * size:index + (repeats + 1) * size] == gram:
                repeats += 1
            if repeats >= LOOP_MIN_REPEATS and (best is None or repeats * size > best[0] * best[1]):
                best = (repeats, size)
        if best is None:
            index += 1
            continue
        repeats, size = best
        run = words[index:index + repeats * size]
        seconds = max(.001, (run[-1].end_ms - run[0].start_ms) / 1000)
        zero_share = sum(1 for word in run if word.end_ms - word.start_ms <= LOOP_ZERO_MS) / len(run)
        if zero_share >= LOOP_ZERO_SHARE or len(run) / seconds > LOOP_MAX_WORDS_PER_S:
            dropped.update(word.ordinal for word in run[size:])
        index += repeats * size
    return dropped


def drop_repetition_loops(result: TranscriptResult) -> TranscriptResult:
    """Collapse Whisper loops to one saying; drop sentences that were only loop."""
    dropped = _repetition_loop_ordinals(result.words)
    if not dropped:
        return result
    membership = _segment_membership(result)
    kept = [segment for word, segment in zip(result.words, membership) if word.ordinal not in dropped]
    trimmed = _refresh_segments(_drop_words(result, dropped), kept)
    emptied = set(membership) - set(kept)
    if emptied and trimmed.segments:
        segments = [replace(segment, ordinal=ordinal) for ordinal, segment in
                    enumerate(segment for index, segment in enumerate(trimmed.segments) if index not in emptied)]
        trimmed = replace(trimmed, segments=segments, text=" ".join(segment.text for segment in segments))
    return replace(trimmed, metadata={**trimmed.metadata, "repetition_loop_words_dropped": len(dropped)})


def _validate_result(segments: Iterable[TranscriptSegment], words: Iterable[TranscriptWord]) -> None:
    previous_start = -1
    for segment in segments:
        if segment.start_ms < 0 or segment.end_ms <= segment.start_ms or segment.start_ms < previous_start:
            raise TranscriptionError("transcript segment timing is invalid or unsorted")
        previous_start = segment.start_ms
    previous_start = -1
    for word in words:
        if word.start_ms < 0 or word.end_ms < word.start_ms or word.start_ms < previous_start or not word.text:
            raise TranscriptionError("transcript word timing is invalid or unsorted")
        previous_start = word.start_ms


def _replace_phrase(text: str, incorrect: str, replacement: str) -> str:
    tokens = [re.escape(token) for token in incorrect.strip().split() if token]
    if not tokens:
        return text
    pattern = re.compile(r"(?<!\w)" + r"\s+".join(tokens) + r"(?!\w)", re.IGNORECASE)
    return pattern.sub(lambda _match: replacement, text)


def _apply_dictionary(
    result: TranscriptResult,
    corrections: list[dict[str, Any]],
) -> tuple[TranscriptResult, dict[int, int]]:
    """Apply longest phrase matches while preserving word-level edit timing."""

    prepared: list[tuple[dict[str, Any], list[str], list[str]]] = []
    for row in corrections:
        incorrect_tokens = [_normalize(token) for token in str(row["incorrect"]).split()]
        incorrect_tokens = [token for token in incorrect_tokens if token]
        replacement_tokens = [token for token in str(row["replacement"]).split() if token]
        if incorrect_tokens and replacement_tokens:
            prepared.append((row, incorrect_tokens, replacement_tokens))
    prepared.sort(key=lambda item: (-len(item[1]), -len(str(item[0]["incorrect"])), int(item[0]["id"])))
    by_first_token: dict[str, list[tuple[dict[str, Any], list[str], list[str]]]] = {}
    for entry in prepared:
        by_first_token.setdefault(entry[1][0], []).append(entry)

    corrected_words: list[TranscriptWord] = []
    use_counts: dict[int, int] = {}
    words = result.words
    normalized_words = [word.normalized_text or _normalize(word.text) for word in words]
    index = 0
    while index < len(words):
        match: Optional[tuple[dict[str, Any], list[str], list[str], list[TranscriptWord]]] = None
        candidates = by_first_token.get(normalized_words[index])
        if candidates:
            for row, incorrect_tokens, replacement_tokens in candidates:
                end_index = index + len(incorrect_tokens)
                if end_index > len(words):
                    continue
                if normalized_words[index:end_index] == incorrect_tokens:
                    match = (row, incorrect_tokens, replacement_tokens, words[index:end_index])
                    break
        if match is None:
            original = words[index]
            corrected_words.append(
                TranscriptWord(
                    ordinal=len(corrected_words),
                    start_ms=original.start_ms,
                    end_ms=original.end_ms,
                    text=original.text,
                    normalized_text=normalized_words[index],
                    confidence=original.confidence,
                )
            )
            index += 1
            continue

        row, incorrect_tokens, replacement_tokens, window = match
        start_ms = window[0].start_ms
        end_ms = max(start_ms, window[-1].end_ms)
        next_index = index + len(incorrect_tokens)
        if next_index < len(words):
            # Keep replacement tokens monotonic against overlapping following words.
            end_ms = max(start_ms, min(end_ms, words[next_index].start_ms))
        duration = max(0, end_ms - start_ms)
        confidences = [word.confidence for word in window if word.confidence is not None]
        confidence = sum(confidences) / len(confidences) if confidences else None
        for replacement_index, token in enumerate(replacement_tokens):
            token_start = start_ms + round(duration * replacement_index / len(replacement_tokens))
            token_end = start_ms + round(duration * (replacement_index + 1) / len(replacement_tokens))
            corrected_words.append(
                TranscriptWord(
                    ordinal=len(corrected_words),
                    start_ms=token_start,
                    end_ms=max(token_start, token_end),
                    text=token,
                    normalized_text=_normalize(token),
                    confidence=confidence,
                )
            )
        correction_id = int(row["id"])
        use_counts[correction_id] = use_counts.get(correction_id, 0) + 1
        index += len(incorrect_tokens)

    compiled_rules: list[tuple[re.Pattern[str], str]] = []
    for row, _incorrect_tokens, _replacement_tokens in prepared:
        raw_tokens = [re.escape(token) for token in str(row["incorrect"]).strip().split() if token]
        if raw_tokens:
            compiled_rules.append((
                re.compile(r"(?<!\w)" + r"\s+".join(raw_tokens) + r"(?!\w)", re.IGNORECASE),
                str(row["replacement"]),
            ))
    corrected_segments = list(result.segments)
    corrected_text = result.text
    for pattern, replacement in compiled_rules:
        corrected_segments = [
            TranscriptSegment(
                ordinal=segment.ordinal,
                start_ms=segment.start_ms,
                end_ms=segment.end_ms,
                text=pattern.sub(lambda _match, repl=replacement: repl, segment.text),
                speaker_label=segment.speaker_label,
                confidence=segment.confidence,
            )
            for segment in corrected_segments
        ]
        corrected_text = pattern.sub(lambda _match, repl=replacement: repl, corrected_text)

    metadata = dict(result.metadata)
    if use_counts:
        metadata["dictionary_corrections"] = sum(use_counts.values())
    corrected = TranscriptResult(
        engine=result.engine,
        model=result.model,
        language=result.language,
        text=corrected_text,
        segments=corrected_segments,
        words=corrected_words,
        metadata=metadata,
    )
    _validate_result(corrected.segments, corrected.words)
    return corrected, use_counts


class TranscriptionService:
    def __init__(self, db: Database, config: AppConfig) -> None:
        self.db = db
        self.config = config

    def _adapter(self, source_path: Path, *, model_override: Optional[str] = None) -> TranscriptAdapter:
        sidecars = (source_path.with_suffix(".transcript.json"), Path(str(source_path) + ".transcript.json"))
        if self.config.allow_fixture_sidecars and any(sidecar.exists() for sidecar in sidecars):
            return SidecarTranscriptAdapter()
        return FasterWhisperAdapter(
            model_override or self.config.whisper_model,
            self.config.whisper_device,
            self.config.whisper_compute_type,
        )

    def recognize_source(
        self,
        source_id: str,
        audio_path: Path,
        profile_id: str,
        cancelled: Callable[[], bool] = lambda: False,
        *,
        quality: bool = False,
        language: Optional[str] = None,
        progress: Callable[[float], None] = lambda value: None,
        align_words: bool = True,
        time_offset: float = 0.,
        timing_progress: Optional[Callable[[float], None]] = None,
    ) -> TranscriptResult:
        if cancelled():
            raise CancelledError("job cancelled")
        source = self.db.query_one("SELECT * FROM sources WHERE id = ?", (source_id,))
        if not source:
            raise TranscriptionError("source not found")
        profile = self.db.query_one("SELECT config_json FROM page_profiles WHERE id=?", (profile_id,))
        if not profile:
            raise TranscriptionError("profile not found")
        try:
            profile_config = json.loads(profile["config_json"])
        except (TypeError, json.JSONDecodeError) as exc:
            raise TranscriptionError("profile configuration is invalid") from exc
        profile_lang = str(profile_config.get("language") or "en").strip().lower()
        effective_lang = language if language is not None else (None if profile_lang == "auto" else profile_lang)
        translate_to_english = bool(profile_config.get("translate_to_english", False)) and (effective_lang != "en")
        task = "translate" if translate_to_english else "transcribe"
        selected_model = select_whisper_model_for_language(
            self.config.whisper_model, self.config.whisper_device, effective_lang, task=task,
        )
        adapter_sig = inspect.signature(self._adapter).parameters
        adapter = self._adapter(Path(source["original_path"]), model_override=selected_model) if "model_override" in adapter_sig else self._adapter(Path(source["original_path"]))
        transcribe = adapter.transcribe
        british = str(profile_config.get("spelling") or "").casefold() == "british"
        english_output = effective_lang == "en" or translate_to_english
        # Every English page gets the style prompt, including pages with no saved names:
        # with no prompt at all Whisper invented words on real podcast audio.
        initial_prompt, prompt_term_count = caption_style_prompt(
            profile_config.get("known_names", []),
            profile_config.get("vocabulary", []),
            british=british and english_output,
            english_anchor=english_output,
        )
        parameters = inspect.signature(transcribe).parameters
        kwargs: dict[str, Any] = {}
        if "cancelled" in parameters:
            kwargs["cancelled"] = cancelled
        if "initial_prompt" in parameters:
            kwargs["initial_prompt"] = initial_prompt
        # Do not duplicate the vocabulary as strong decoder hotwords. On real
        # short clips this replaced speech with repeated place names.
        # Gentle initial context plus explicit human spelling corrections is
        # safer; vocabulary must never act as words the model has to output.
        for key, value in {"quality": quality, "language": effective_lang, "task": task, "progress": progress}.items():
            if key in parameters:
                kwargs[key] = value
        result = transcribe(Path(source["original_path"]), audio_path, **kwargs)
        result = join_word_fragments(result)
        # Before alignment: zero-length words are the loop's fingerprint.
        result = drop_repetition_loops(result)
        if prompt_term_count:
            result.metadata["page_prompt_term_count"] = prompt_term_count
            result.metadata["page_prompt_used"] = True
        result.metadata["style_prompt_used"] = "initial_prompt" in parameters
        result.metadata["strong_hotwords_used"] = False
        result.metadata["transcription_task"] = task
        result.metadata["requested_language"] = profile_lang
        corrections = self.db.query_all(
            """SELECT id, incorrect, replacement FROM spelling_dictionary
            WHERE profile_id = ? OR profile_id IS NULL
            ORDER BY length(incorrect) DESC, id""",
            (profile_id,),
        )
        result, correction_use_counts = _apply_dictionary(result, corrections)
        result.metadata["dictionary_use_counts"] = correction_use_counts
        if result.engine != "faster-whisper":
            return result
        result = respell_known_names(result, [*profile_config.get("known_names", []), *profile_config.get("vocabulary", [])])
        result, offered = self._apply_reference_subtitles(source, result, corrections, time_offset, cancelled)
        if british and english_output:
            from .spelling_variants import british_spelling
            respelled = [(word, british_spelling(word.text)) for word in result.words]
            changed = sum(1 for word, text in respelled if text != word.text)
            if changed:
                result = replace(result, words=[replace(word, text=text, normalized_text=_normalize(text)) for word, text in respelled],
                                 metadata={**result.metadata, "british_spelling": changed})
        # Decide which sentence each word belongs to while both still share
        # Whisper's clock; retiming must not shuffle words between sentences.
        membership = _segment_membership(result)
        rejected = offered
        aligned = False
        if align_words:
            from .caption_quality import _alignment_python, audit_audio, repair_pause_timings, retime_result
            if task == "translate":
                result.metadata["alignment_skipped"] = "Skipped phonetic alignment for translated transcript."
            elif not _alignment_python().is_file():
                # Allow high-quality wording/spelling polish even on installs
                # that did not bundle the optional WhisperX alignment runtime.
                result.metadata["alignment_skipped"] = "Local word aligner not installed; used Whisper word timings."
            else:
                try:
                    # Whisper's own word times run early; place every word on the audio.
                    result, scores = retime_result(result, audio_path, self.config, cancelled,
                                                   **({"progress": timing_progress} if timing_progress is not None else {}))
                    rejected = _unconfirmed_words(result, offered, scores)
                    aligned = True
                except (TranscriptionError, OSError, ValueError) as exc:
                    if quality:
                        # A clip polish must not claim accurate timing it does not have.
                        raise exc if isinstance(exc, TranscriptionError) else TranscriptionError(f"Local alignment failed; old captions were kept. {exc}") from exc
                    # An episode import still completes on Whisper's own times.
                    result.metadata["alignment_skipped"] = str(exc)[:300]
        # Subtitle-only words nobody could confirm against the audio never stay.
        kept_membership = [segment for word, segment in zip(result.words, membership) if word.ordinal not in rejected]
        dropped_result = _drop_words(result, rejected)
        if align_words and not aligned and task != "translate":
            dropped_result = repair_pause_timings(dropped_result, audio_path, self.config, cancelled)
        result = _refresh_segments(dropped_result, kept_membership)
        emptied = set(membership) - set(kept_membership)
        if emptied and result.segments:
            surviving = [
                replace(segment, ordinal=ordinal)
                for ordinal, segment in enumerate(
                    segment for index, segment in enumerate(result.segments) if index not in emptied
                )
            ]
            if surviving:
                result = replace(result, segments=surviving, text=" ".join(segment.text for segment in surviving))
        if align_words and quality:
            result.metadata["caption_quality"] = audit_audio(result, audio_path, cancelled)
        return result

    def _apply_reference_subtitles(self, source: Any, result: TranscriptResult, corrections: list[dict[str, Any]],
                                   time_offset: float, cancelled: Callable[[], bool]) -> tuple[TranscriptResult, set[int]]:
        """Correct wording against the episode's own subtitle track, when it has one."""
        from .reference_subtitles import apply_reference, reference_cues
        try:
            cues, info = reference_cues(
                Path(source["original_path"]), self.config.cache_dir / str(source["id"]),
                self.config.ffmpeg_path, self.config.ffprobe_path, result.words, cancelled, offset=time_offset)
        except CancelledError:
            raise
        except Exception as exc:  # A reference is optional; never fail a transcript over it.
            return replace(result, metadata={**result.metadata, "reference_subtitles": {"available": False, "note": str(exc)[:200]}}), set()
        if not cues:
            return replace(result, metadata={**result.metadata, "reference_subtitles": info}), set()
        protected = {_normalize(token) for row in corrections for token in str(row["replacement"]).split()}
        words, stats, offered = apply_reference(result.words, cues, offset=time_offset, protected=protected)
        _validate_result(result.segments, words)
        return replace(result, words=words, text=" ".join(word.text for word in words) if stats else result.text,
                       metadata={**result.metadata, "reference_subtitles": {**info, **stats}}), offered

    def transcribe_source(
        self, source_id: str, audio_path: Path, profile_id: str,
        cancelled: Callable[[], bool] = lambda: False, *,
        quality: bool = False, language: Optional[str] = None,
        progress: Callable[[float], None] = lambda value: None,
        timing_progress: Optional[Callable[[float], None]] = None,
    ) -> dict[str, Any]:
        original = self.db.query_one("SELECT * FROM transcripts WHERE source_id=?", (source_id,))
        result = self.recognize_source(source_id, audio_path, profile_id, cancelled, quality=quality, language=language,
                                       progress=progress, timing_progress=timing_progress)
        if timing_progress is not None:
            timing_progress(1.0)   # word timings are settled; what is left is the save
        if original and original["text"].strip() and not result.words:
            raise TranscriptionError("New transcript is empty; the previous transcript was kept")
        return self.persist_result(source_id, result, cancelled, expected=original)

    def persist_result(self, source_id: str, result: TranscriptResult, cancelled: Callable[[], bool] = lambda: False, *, expected: Any = _EXPECTED_UNSET) -> dict[str, Any]:
        _validate_result(result.segments, result.words)
        correction_use_counts = result.metadata.get("dictionary_use_counts", {})
        if cancelled():
            raise CancelledError("job cancelled")
        transcript_id = f"tr-{source_id[4:]}"
        speaker_ids = {
            label: f"spk-{uuid5(NAMESPACE_URL, f'{source_id}:{label}').hex[:24]}"
            for label in sorted({segment.speaker_label for segment in result.segments if segment.speaker_label})
        }
        generation = uuid4().hex
        # Precompute segment/word IDs and parent links outside the exclusive write lock.
        segment_ids: list[tuple[TranscriptSegment, str]] = []
        for idx, segment in enumerate(result.segments):
            if idx % 250 == 0 and cancelled():
                raise CancelledError("job cancelled")
            segment_id = f"seg-{uuid5(NAMESPACE_URL, f'{transcript_id}:{generation}:{segment.ordinal}').hex[:24]}"
            segment_ids.append((segment, segment_id))
        segment_rows = [
            (
                segment_id,
                transcript_id,
                segment.ordinal,
                segment.start_ms,
                segment.end_ms,
                segment.text,
                speaker_ids.get(segment.speaker_label or ""),
                segment.confidence,
            )
            for segment, segment_id in segment_ids
        ]
        import bisect
        seg_starts = [seg.start_ms for seg, _ in segment_ids]
        word_rows: list[tuple[Any, ...]] = []
        for idx_w, word in enumerate(result.words):
            if idx_w % 500 == 0 and cancelled():
                raise CancelledError("job cancelled")
            parent_segment_id = None
            idx = bisect.bisect_right(seg_starts, word.start_ms) - 1
            while idx >= 0:
                seg, seg_id = segment_ids[idx]
                if seg.start_ms <= word.start_ms <= seg.end_ms:
                    parent_segment_id = seg_id
                    break
                if seg.end_ms < word.start_ms and idx < len(segment_ids) - 1:
                    break
                idx -= 1
            word_id = f"word-{uuid5(NAMESPACE_URL, f'{transcript_id}:{generation}:{word.ordinal}').hex[:24]}"
            word_rows.append((
                word_id,
                transcript_id,
                parent_segment_id,
                word.ordinal,
                word.start_ms,
                word.end_ms,
                word.text,
                word.normalized_text,
                word.confidence,
            ))
        if cancelled():
            raise CancelledError("job cancelled")
        with self.db.transaction() as connection:
            old = connection.execute("SELECT * FROM transcripts WHERE source_id=?", (source_id,)).fetchone()
            if expected is not _EXPECTED_UNSET and (dict(old) if old else None) != expected:
                raise TranscriptionError("Transcript changed during processing; replacement was not applied")
            if old:
                snapshot = {"transcript": dict(old)}
                for table in ("transcript_segments", "transcript_words"):
                    snapshot[table] = [dict(row) for row in connection.execute(f"SELECT * FROM {table} WHERE transcript_id=? ORDER BY ordinal", (old["id"],))]
                connection.execute("INSERT INTO transcript_history(id,source_id,snapshot_json,reason) VALUES (?,?,?,?)", (f"trhist-{generation}", source_id, canonical_json(snapshot), "Before transcript replacement"))
                connection.execute(
                    """DELETE FROM transcript_history
                       WHERE source_id = ?
                         AND id NOT IN (
                             SELECT id FROM transcript_history
                             WHERE source_id = ?
                             ORDER BY rowid DESC
                             LIMIT 3
                         )""",
                    (source_id, source_id),
                )
            connection.execute("DELETE FROM transcripts WHERE source_id = ?", (source_id,))
            connection.execute(
                "INSERT INTO transcripts(id, source_id, engine, model, language, text, metadata_json) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    transcript_id,
                    source_id,
                    result.engine,
                    result.model,
                    result.language,
                    result.text,
                    canonical_json(result.metadata),
                ),
            )
            for label, speaker_id in speaker_ids.items():
                connection.execute(
                    "INSERT OR IGNORE INTO speakers(id, source_id, label, display_name) VALUES (?, ?, ?, ?)",
                    (speaker_id, source_id, label, label),
                )
            if segment_rows:
                connection.executemany(
                    "INSERT INTO transcript_segments(id, transcript_id, ordinal, start_ms, end_ms, text, speaker_id, confidence) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    segment_rows,
                )
            if word_rows:
                connection.executemany(
                    "INSERT INTO transcript_words(id, transcript_id, segment_id, ordinal, start_ms, end_ms, text, normalized_text, confidence) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    word_rows,
                )
            for correction_id, count in correction_use_counts.items():
                connection.execute(
                    "UPDATE spelling_dictionary SET use_count = use_count + ? WHERE id = ?",
                    (count, correction_id),
                )
        transcript = self.db.query_one("SELECT * FROM transcripts WHERE id = ?", (transcript_id,))
        if not transcript:
            raise TranscriptionError("transcript did not persist")
        return transcript
