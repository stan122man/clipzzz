from __future__ import annotations

import hashlib
import json
import os
import tarfile
import threading
import urllib.request
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional
from uuid import NAMESPACE_URL, uuid5

import numpy as np

from ..config import AppConfig
from ..db import Database
from .media import CancelledError, MediaService


class SpeakerDiarizationError(RuntimeError):
    pass


def can_refine_automatic_speakers(rows: list[dict[str, Any]], expected_speakers: Optional[int]) -> bool:
    """Only replace a clearly over-fragmented, entirely unnamed machine pass."""
    if expected_speakers is None or not 2 <= expected_speakers <= 12 or len(rows) <= 12:
        return False
    for row in rows:
        if row.get("display_name") not in (None, "", row.get("label")):
            return False
        try:
            if json.loads(row.get("metadata_json") or "{}").get("engine") != "sherpa-onnx":
                return False
        except (TypeError, ValueError):
            return False
    return True


@dataclass(frozen=True)
class SpeakerTurn:
    start_ms: int
    end_ms: int
    speaker: int


_MODEL_VERSION = "sherpa-onnx-pyannote3-titanet-1"
_SEGMENTATION_ARCHIVE_URL = "https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-segmentation-models/sherpa-onnx-pyannote-segmentation-3-0.tar.bz2"
_SEGMENTATION_ARCHIVE_SHA256 = "24615ee884c897d9d2ba09bb4d30da6bb1b15e685065962db5b02e76e4996488"
_SEGMENTATION_MODEL_SHA256 = "d582f4b4c6b48205de7e0643c57df0df5615a3c176189be3fc461e9d18827b5d"
_EMBEDDING_MODEL_URL = "https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/nemo_en_titanet_small.onnx"
_EMBEDDING_MODEL_SHA256 = "ad4a1802485d8b34c722d2a9d04249662f2ece5d28a7a039063ca22f515a789e"
_MAX_DOWNLOAD_BYTES = 64 * 1024 * 1024
_MODEL_LOCK = threading.Lock()
_VERIFIED_SHA256_CACHE: dict[tuple[str, int, int], str] = {}
_ENGINE_TLS = threading.local()


def _sha256(path: Path) -> str:
    try:
        st = path.stat()
        key = (str(path.resolve()), int(st.st_size), int(st.st_mtime_ns))
        cached = _VERIFIED_SHA256_CACHE.get(key)
        if cached is not None:
            return cached
    except OSError:
        key = None
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    result = digest.hexdigest()
    if key is not None:
        if len(_VERIFIED_SHA256_CACHE) >= 64:
            _VERIFIED_SHA256_CACHE.clear()
        _VERIFIED_SHA256_CACHE[key] = result
    return result


def _download_verified(url: str, destination: Path, expected_sha256: str, cancelled: Callable[[], bool]) -> None:
    if destination.is_file() and _sha256(destination) == expected_sha256:
        return
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(destination.suffix + ".part")
    temporary.unlink(missing_ok=True)
    request = urllib.request.Request(url, headers={"User-Agent": "Clipzzz"})
    try:
        with urllib.request.urlopen(request, timeout=45) as response, temporary.open("wb") as output:
            final_url = response.geturl()
            if not final_url.lower().startswith("https://"):
                raise SpeakerDiarizationError("speaker model download was redirected outside HTTPS")
            expected_length = int(response.headers.get("Content-Length") or 0)
            if expected_length > _MAX_DOWNLOAD_BYTES:
                raise SpeakerDiarizationError("speaker model download is unexpectedly large")
            total = 0
            while True:
                if cancelled():
                    raise CancelledError("job cancelled")
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > _MAX_DOWNLOAD_BYTES:
                    raise SpeakerDiarizationError("speaker model download exceeded its safety limit")
                output.write(chunk)
        if _sha256(temporary) != expected_sha256:
            raise SpeakerDiarizationError("speaker model checksum did not match the pinned release")
        temporary.replace(destination)
    except (CancelledError, SpeakerDiarizationError):
        raise
    except Exception as exc:
        raise SpeakerDiarizationError("the pinned local speaker model could not be downloaded") from exc
    finally:
        temporary.unlink(missing_ok=True)


class SpeakerModelStore:
    def __init__(self, config: AppConfig) -> None:
        self.root = config.cache_dir / "speaker-diarization" / _MODEL_VERSION

    def ensure(self, cancelled: Callable[[], bool] = lambda: False) -> tuple[Path, Path]:
        with _MODEL_LOCK:
            return self._ensure_locked(cancelled)

    def _ensure_locked(self, cancelled: Callable[[], bool]) -> tuple[Path, Path]:
        segmentation = self.root / "segmentation.int8.onnx"
        embedding = self.root / "nemo_en_titanet_small.onnx"
        if not segmentation.is_file() or _sha256(segmentation) != _SEGMENTATION_MODEL_SHA256:
            archive = self.root / "segmentation.tar.bz2"
            _download_verified(_SEGMENTATION_ARCHIVE_URL, archive, _SEGMENTATION_ARCHIVE_SHA256, cancelled)
            try:
                with tarfile.open(archive, "r:bz2") as bundle:
                    member = bundle.getmember("sherpa-onnx-pyannote-segmentation-3-0/model.int8.onnx")
                    source = bundle.extractfile(member)
                    if source is None:
                        raise SpeakerDiarizationError("speaker segmentation model is missing from its release bundle")
                    temporary = segmentation.with_suffix(".onnx.part")
                    with temporary.open("wb") as output:
                        while True:
                            if cancelled():
                                raise CancelledError("job cancelled")
                            chunk = source.read(1024 * 1024)
                            if not chunk:
                                break
                            output.write(chunk)
                    if _sha256(temporary) != _SEGMENTATION_MODEL_SHA256:
                        raise SpeakerDiarizationError("extracted speaker segmentation model checksum did not match")
                    temporary.replace(segmentation)
                    license_member = bundle.getmember("sherpa-onnx-pyannote-segmentation-3-0/LICENSE")
                    license_source = bundle.extractfile(license_member)
                    if license_source is not None:
                        (self.root / "segmentation-LICENSE.txt").write_bytes(license_source.read())
            finally:
                archive.unlink(missing_ok=True)
                segmentation.with_suffix(".onnx.part").unlink(missing_ok=True)
        _download_verified(_EMBEDDING_MODEL_URL, embedding, _EMBEDDING_MODEL_SHA256, cancelled)
        manifest = {
            "version": _MODEL_VERSION,
            "engine": "sherpa-onnx",
            "segmentation_source": _SEGMENTATION_ARCHIVE_URL,
            "embedding_source": _EMBEDDING_MODEL_URL,
            "segmentation_license": "MIT; included in the official model archive",
            "fully_local_after_download": True,
        }
        (self.root / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        return segmentation, embedding


def _best_speaker(start_ms: int, end_ms: int, turns: list[SpeakerTurn], start_index: int = 0) -> Optional[int]:
    overlap_by_speaker: dict[int, int] = {}
    for index in range(start_index, len(turns)):
        turn = turns[index]
        if turn.start_ms >= end_ms:
            break
        if turn.end_ms <= start_ms:
            continue
        overlap = min(end_ms, turn.end_ms) - max(start_ms, turn.start_ms)
        if overlap > 0:
            overlap_by_speaker[turn.speaker] = overlap_by_speaker.get(turn.speaker, 0) + overlap
    if not overlap_by_speaker:
        return None
    return max(overlap_by_speaker, key=lambda speaker: (overlap_by_speaker[speaker], -speaker))


def _align_spans_to_turns(spans: list[dict[str, Any]], turns: list[SpeakerTurn]) -> dict[str, Optional[int]]:
    """Two-pointer O(W + T) speaker alignment preserving exact _best_speaker semantics."""
    if not spans or not turns:
        return {row["id"]: None for row in spans}
    ordered = sorted(spans, key=lambda row: (int(row["start_ms"]), int(row["end_ms"])))
    sorted_turns = sorted(turns, key=lambda t: (t.start_ms, t.end_ms))
    # Prefix maximum end_ms so we only advance cursor past turns that can never overlap future spans.
    prefix_max_end: list[int] = []
    running_max = -1
    for t in sorted_turns:
        if t.end_ms > running_max:
            running_max = t.end_ms
        prefix_max_end.append(running_max)
    assignments: dict[str, Optional[int]] = {}
    cursor = 0
    total = len(sorted_turns)
    for row in ordered:
        start_ms = int(row["start_ms"])
        end_ms = int(row["end_ms"])
        while cursor < total and prefix_max_end[cursor] <= start_ms:
            cursor += 1
        assignments[row["id"]] = _best_speaker(start_ms, end_ms, sorted_turns, cursor)
    return assignments


class SpeakerDiarizationService:
    def __init__(self, db: Database, config: AppConfig, model_store: Optional[SpeakerModelStore] = None) -> None:
        self.db = db
        self.config = config
        self.models = model_store or SpeakerModelStore(config)

    def _speaker_audio(self, source_id: str, cached: Optional[str], cancelled: Callable[[], bool]) -> Path:
        # A transcript outlives its cache. Reuse the recorded track when possible,
        # even offline; otherwise rebuild it from the original, never from a proxy.
        path = Path(cached or "")
        if path.is_file():
            return path
        return MediaService(self.db, self.config).extract_audio(source_id, cancelled)

    def identify_range(self, source_id: str, start: float, end: float, *,
                       cancelled: Callable[[], bool] = lambda: False,
                       progress: Callable[[float], None] = lambda _value: None) -> dict[str, Any]:
        """Identify the chosen conversation, not unrelated intros/ads elsewhere.

        Results are clip-local evidence; never overwrite source identities or
        caption text. The durable job stores these words for camera analysis.
        """
        if not 0 < end - start <= 900 or start < 0:
            raise SpeakerDiarizationError("Speaker-aware clips must be between 0 and 15 minutes long.")
        source = self.db.query_one("SELECT audio_path,duration_ms FROM sources WHERE id=?", (source_id,))
        transcript = self.db.query_one("SELECT id,updated_at FROM transcripts WHERE source_id=?", (source_id,))
        if not source or not transcript or end > float(source['duration_ms']) / 1000 + .001:
            raise SpeakerDiarizationError("A saved source transcript is required for speaker chunks.")
        if cancelled():
            raise CancelledError("job cancelled")
        audio_path = self._speaker_audio(source_id, source.get("audio_path"), cancelled)
        models = self.models.ensure(cancelled)
        audio_start = max(0, start - 1)
        audio_end = min(float(source['duration_ms']) / 1000, end + 1)
        with wave.open(str(audio_path), 'rb') as audio:
            if audio.getframerate() != 16000 or audio.getnchannels() != 1 or audio.getsampwidth() != 2:
                raise SpeakerDiarizationError("Speaker identification requires 16 kHz mono PCM audio.")
            total_frames = audio.getnframes()
            start_frame = min(total_frames, max(0, round(audio_start * 16000)))
            frame_count = max(0, min(total_frames - start_frame, round((audio_end - audio_start) * 16000)))
            audio.setpos(start_frame)
            samples = np.frombuffer(audio.readframes(frame_count), dtype='<i2').astype(np.float32) / 32768
        if samples.size == 0:
            raise SpeakerDiarizationError("The clip's audio slice is empty; review its speakers before automatic framing.")
        turns = self._run_engine(samples, *models, None, cancelled, progress)
        if cancelled():
            raise CancelledError("job cancelled")
        count = len({turn.speaker for turn in turns})
        if not 1 <= count <= 12:
            raise SpeakerDiarizationError(f"The clip's voice count is unreliable ({count} detected); review its speakers before automatic framing.")
        offset = round(audio_start * 1000)
        turns = [SpeakerTurn(turn.start_ms+offset, turn.end_ms+offset, turn.speaker) for turn in turns]
        words = self.db.query_all("""SELECT id,start_ms,end_ms FROM transcript_words
            WHERE transcript_id=? AND end_ms>=? AND start_ms<=? ORDER BY ordinal""",
            (transcript['id'], round(start*1000), round(end*1000)))
        labelled = []
        for word in words:
            speaker = _best_speaker(word['start_ms'], word['end_ms'], turns)
            if speaker is None and turns:
                mid = (word['start_ms'] + word['end_ms']) / 2.0
                nearest = min(turns, key=lambda t: 0.0 if t.start_ms <= mid <= t.end_ms else min(abs(mid - t.start_ms), abs(mid - t.end_ms)))
                dist = 0.0 if nearest.start_ms <= mid <= nearest.end_ms else min(abs(mid - nearest.start_ms), abs(mid - nearest.end_ms))
                if dist <= 1500.0:
                    speaker = nearest.speaker
            if speaker is not None:
                labelled.append({'start': word['start_ms']/1000, 'end': word['end_ms']/1000,
                                 'speaker': f'CLIP_SPEAKER_{speaker:02d}'})
        if not labelled:
            raise SpeakerDiarizationError("No speaker turns overlapped this clip's words.")
        current = self.db.query_one("SELECT id,updated_at FROM transcripts WHERE source_id=?", (source_id,))
        if current != transcript:
            raise SpeakerDiarizationError("Transcript changed during speaker analysis; retry with its current words.")
        return {'source_id': source_id, 'clip_start': start, 'clip_end': end, 'words': labelled,
                'speaker_count': count, 'transcript_id': transcript['id'], 'transcript_updated_at': transcript['updated_at'],
                'scope': 'clip', 'local_only': True}

    def identify(
        self,
        source_id: str,
        expected_speakers: Optional[int] = None,
        *,
        cancelled: Callable[[], bool] = lambda: False,
        progress: Callable[[float], None] = lambda _value: None,
    ) -> dict[str, Any]:
        source = self.db.query_one("SELECT audio_path FROM sources WHERE id=?", (source_id,))
        if not source:
            raise SpeakerDiarizationError("source not found")
        transcript = self.db.query_one("SELECT * FROM transcripts WHERE source_id=?", (source_id,))
        if not transcript:
            raise SpeakerDiarizationError("a saved transcript is required before identifying speakers")
        existing = self.db.query_all("SELECT * FROM speakers WHERE source_id=? ORDER BY id", (source_id,))
        if existing and not can_refine_automatic_speakers(existing, expected_speakers):
            raise SpeakerDiarizationError("this project already has speaker evidence")
        if expected_speakers is not None and not 2 <= expected_speakers <= 12:
            raise SpeakerDiarizationError("expected speaker count must be between 2 and 12")
        audio_path = self._speaker_audio(source_id, source.get("audio_path"), cancelled)

        progress(0.02)
        segmentation_model, embedding_model = self.models.ensure(cancelled)
        progress(0.10)
        samples = self._read_audio(audio_path, cancelled)
        progress(0.13)
        turns = self._run_engine(samples, segmentation_model, embedding_model, expected_speakers, cancelled, progress)
        if cancelled():
            raise CancelledError("job cancelled")
        if not turns:
            raise SpeakerDiarizationError("no reliable speech turns were identified")
        if expected_speakers is None and len({turn.speaker for turn in turns}) > 12:
            raise SpeakerDiarizationError(
                "The automatic voice count is unreliable. Identify speakers again with the actual speaker count; no labels were saved."
            )
        result = self._publish(source_id, transcript, turns, expected_speakers, replace_snapshot=existing or None)
        progress(1.0)
        return result

    @staticmethod
    def _read_audio(path: Path, cancelled: Callable[[], bool]) -> np.ndarray:
        with wave.open(str(path), "rb") as audio:
            if audio.getframerate() != 16000 or audio.getnchannels() != 1 or audio.getsampwidth() != 2:
                raise SpeakerDiarizationError("speaker identification requires Clipzzz's 16 kHz mono PCM audio")
            chunks: list[bytes] = []
            while True:
                if cancelled():
                    raise CancelledError("job cancelled")
                chunk = audio.readframes(16000 * 30)
                if not chunk:
                    break
                chunks.append(chunk)
        if not chunks:
            raise SpeakerDiarizationError("the transcription audio is empty")
        return np.frombuffer(b"".join(chunks), dtype="<i2").astype(np.float32) / 32768.0

    @staticmethod
    def _run_engine(
        samples: np.ndarray,
        segmentation_model: Path,
        embedding_model: Path,
        expected_speakers: Optional[int],
        cancelled: Callable[[], bool],
        progress: Callable[[float], None],
    ) -> list[SpeakerTurn]:
        try:
            import sherpa_onnx
        except ImportError as exc:
            raise SpeakerDiarizationError("the local speaker runtime is not installed; rerun setup.ps1") from exc
        threads = min(8, max(2, (os.cpu_count() or 4) // 2))
        cache = getattr(_ENGINE_TLS, "diarizers", None)
        if cache is None:
            cache = {}
            _ENGINE_TLS.diarizers = cache
        engine_key = (str(segmentation_model), str(embedding_model), expected_speakers or -1, threads)
        diarizer = cache.get(engine_key)
        if diarizer is None:
            config = sherpa_onnx.OfflineSpeakerDiarizationConfig(
                segmentation=sherpa_onnx.OfflineSpeakerSegmentationModelConfig(
                    pyannote=sherpa_onnx.OfflineSpeakerSegmentationPyannoteModelConfig(model=str(segmentation_model)),
                    num_threads=threads,
                ),
                embedding=sherpa_onnx.SpeakerEmbeddingExtractorConfig(
                    model=str(embedding_model),
                    num_threads=threads,
                ),
                clustering=sherpa_onnx.FastClusteringConfig(num_clusters=expected_speakers or -1, threshold=0.9),
                min_duration_on=0.3,
                min_duration_off=0.5,
            )
            if not config.validate():
                raise SpeakerDiarizationError("the local speaker model configuration is invalid")
            diarizer = sherpa_onnx.OfflineSpeakerDiarization(config)
            if len(cache) >= 4:
                cache.clear()
            cache[engine_key] = diarizer

        def callback(processed: int, total: int) -> int:
            if cancelled():
                return 1
            progress(0.13 + (0.77 * processed / max(1, total)))
            return 0

        try:
            result = diarizer.process(samples, callback=callback).sort_by_start_time()
        except Exception:
            if cancelled():
                raise CancelledError("job cancelled")
            raise
        if cancelled():
            raise CancelledError("job cancelled")
        raw = [SpeakerTurn(round(item.start * 1000), round(item.end * 1000), int(item.speaker)) for item in result if item.end > item.start]
        first_seen: dict[int, int] = {}
        for turn in raw:
            first_seen.setdefault(turn.speaker, turn.start_ms)
        normalized = {speaker: index for index, speaker in enumerate(sorted(first_seen, key=lambda value: (first_seen[value], value)))}
        return [SpeakerTurn(turn.start_ms, turn.end_ms, normalized[turn.speaker]) for turn in raw]

    def _publish(self, source_id: str, transcript: dict[str, Any], turns: list[SpeakerTurn], expected_speakers: Optional[int],
                 *, replace_snapshot: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        first_seen: dict[int, int] = {}
        for turn in turns:
            first_seen.setdefault(turn.speaker, turn.start_ms)
        normalized = {speaker: index for index, speaker in enumerate(sorted(first_seen, key=lambda value: (first_seen[value], value)))}
        turns = [SpeakerTurn(turn.start_ms, turn.end_ms, normalized[turn.speaker]) for turn in turns]
        segments = self.db.query_all("SELECT id,start_ms,end_ms FROM transcript_segments WHERE transcript_id=? ORDER BY ordinal", (transcript["id"],))
        words = self.db.query_all("SELECT id,segment_id,start_ms,end_ms FROM transcript_words WHERE transcript_id=? ORDER BY ordinal", (transcript["id"],))
        segment_assignments = _align_spans_to_turns(segments, turns)
        direct_word_assignments = _align_spans_to_turns(words, turns)
        word_assignments: dict[str, Optional[int]] = {
            row["id"]: (
                direct_word_assignments[row["id"]]
                if direct_word_assignments.get(row["id"]) is not None
                else segment_assignments.get(row.get("segment_id"))
            )
            for row in words
        }
        used = sorted({speaker for speaker in [*segment_assignments.values(), *word_assignments.values()] if speaker is not None})
        if not used:
            raise SpeakerDiarizationError("speaker turns did not overlap the saved transcript")
        speaker_ids = {speaker: f"speaker-{uuid5(NAMESPACE_URL, f'stanley:{source_id}:speaker:{speaker}').hex}" for speaker in used}
        try:
            metadata = json.loads(transcript.get("metadata_json") or "{}")
        except (TypeError, json.JSONDecodeError):
            metadata = {}
        metadata["speaker_diarization"] = {
            "engine": "sherpa-onnx",
            "model": _MODEL_VERSION,
            "threshold": 0.9,
            "expected_speakers": expected_speakers,
            "speaker_count": len(used),
            "turn_count": len(turns),
            "local_only": True,
        }
        with self.db.transaction() as connection:
            if replace_snapshot is not None:
                current = [dict(row) for row in connection.execute(
                    "SELECT * FROM speakers WHERE source_id=? ORDER BY id", (source_id,),
                ).fetchall()]
                if current != replace_snapshot or not can_refine_automatic_speakers(current, expected_speakers):
                    raise SpeakerDiarizationError("Speaker evidence changed during analysis; existing labels were kept.")
                connection.execute("DELETE FROM speakers WHERE source_id=?", (source_id,))
            connection.executemany(
                "INSERT INTO speakers(id,source_id,label,display_name,metadata_json) VALUES (?,?,?,?,?)",
                [
                    (speaker_ids[speaker], source_id, f"SPEAKER_{speaker:02d}", f"SPEAKER_{speaker:02d}",
                     json.dumps({"engine": "sherpa-onnx", "model": _MODEL_VERSION}))
                    for speaker in used
                ],
            )
            connection.executemany(
                "UPDATE transcript_segments SET speaker_id=? WHERE id=?",
                [(speaker_ids.get(speaker), segment_id) for segment_id, speaker in segment_assignments.items()],
            )
            connection.executemany(
                "UPDATE transcript_words SET speaker_id=? WHERE id=?",
                [(speaker_ids.get(speaker), word_id) for word_id, speaker in word_assignments.items()],
            )
            connection.execute(
                "UPDATE transcripts SET metadata_json=?,updated_at=CURRENT_TIMESTAMP WHERE id=?",
                (json.dumps(metadata), transcript["id"]),
            )
        return {
            "source_id": source_id,
            "transcript_id": transcript["id"],
            "speaker_count": len(used),
            "turn_count": len(turns),
            "segment_count": len(segments),
            "word_count": len(words),
            "engine": "sherpa-onnx",
            "model": _MODEL_VERSION,
            "local_only": True,
        }
