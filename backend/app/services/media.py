from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
import wave
from array import array
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Optional, Sequence
from uuid import uuid4
from weakref import WeakValueDictionary

from ..config import AppConfig
from ..db import Database
from ..domain import SourceFingerprint, canonical_json, seconds_to_ms


ALLOWED_MEDIA_EXTENSIONS = {".mp4", ".mov", ".mkv", ".webm"}
EDITING_PROXY_VERSION = 3
# Audio the desktop window (WebView2) decodes. Dolby (EAC3/AC3), DTS and
# TrueHD originals play as silent picture, so their AAC proxy is the only
# preview with sound.
EDITOR_AUDIO_CODECS = {"aac", "mp3", "opus", "vorbis", "flac", "pcm_s16le", "pcm_s24le", "pcm_s32le", "pcm_f32le", "pcm_u8"}


def editor_can_play_audio(codec: Any) -> bool:
    """True when the original's sound plays in the editor (or it has none)."""

    name = str(codec or "").strip().lower()
    return not name or name in EDITOR_AUDIO_CODECS


# Incomplete files can decode just seconds of audio. Do not save an empty transcript.
MIN_AUDIO_COVERAGE = 0.5

# The language clips are made in. A file with several audio tracks (a dubbed
# release puts the dub first) is read from the track in this language.
WORKING_AUDIO_LANGUAGES = ("eng", "en", "english")


def audio_stream_index(source: Mapping[str, Any]) -> int:
    """Which of a source's audio tracks to hear, counted among its audio streams.

    The first track tagged with the working language; failing that the track
    the file marks as default; failing that the first. Files with one audio
    track, or no saved stream list, always give 0.
    """
    metadata = source.get("metadata_json")
    if isinstance(metadata, str):
        try:
            metadata = json.loads(metadata or "{}")
        except json.JSONDecodeError:
            return 0
    if not isinstance(metadata, Mapping):
        return 0
    probe = metadata.get("ffprobe")
    streams = probe.get("streams") if isinstance(probe, Mapping) else None
    audio = [stream for stream in streams or [] if isinstance(stream, Mapping) and stream.get("codec_type") == "audio"]
    if len(audio) < 2:
        return 0
    for position, stream in enumerate(audio):
        tags = stream.get("tags") if isinstance(stream.get("tags"), Mapping) else {}
        if str(tags.get("language") or "").strip().lower() in WORKING_AUDIO_LANGUAGES:
            return position
    for position, stream in enumerate(audio):
        disposition = stream.get("disposition") if isinstance(stream.get("disposition"), Mapping) else {}
        if disposition.get("default"):
            return position
    return 0


def wav_seconds(path: Path) -> float:
    """Length of a PCM WAV in seconds; 0 when it is missing or unreadable."""

    try:
        with wave.open(str(path), "rb") as wav:
            rate = wav.getframerate()
            return wav.getnframes() / float(rate) if rate else 0.0
    except (wave.Error, EOFError, OSError):
        return 0.0


class MediaError(RuntimeError):
    pass


class CancelledError(MediaError):
    pass


def _replace_media_file(temporary: Path, output: Path) -> None:
    """Atomic swap that tolerates Windows read-locks.

    A montage rebuild replaces a proxy the editor may be streaming right now;
    Windows can refuse the rename while a read handle is open. Retry briefly -
    range requests release the handle between reads.
    """

    for attempt in range(10):
        try:
            os.replace(temporary, output)
            return
        except PermissionError:
            if attempt == 9:
                raise
            time.sleep(0.5)


def resolve_local_media_path(raw_path: str) -> Path:
    normalized_input = raw_path.strip().replace("/", "\\")
    if normalized_input.startswith("\\\\"):
        raise MediaError("network/UNC media paths are not supported; choose a file on a local drive")
    selected_path = Path(raw_path).expanduser()
    try:
        path = selected_path.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        # Windows' native picker can silently remove spaces immediately before
        # a filename extension, particularly inside folders whose names also
        # end in a space. Recover only one matching file from the exact folder
        # the user selected; never search elsewhere or guess between matches.
        try:
            parent = selected_path.parent
            expected_stem = selected_path.stem.rstrip().casefold()
            expected_suffix = selected_path.suffix.casefold()
            matches = [
                candidate for candidate in parent.iterdir()
                if candidate.is_file()
                and candidate.suffix.casefold() == expected_suffix
                and candidate.stem.rstrip().casefold() == expected_stem
            ] if expected_stem and parent.is_dir() else []
            if len(matches) != 1:
                raise exc
            path = matches[0].resolve(strict=True)
        except (OSError, RuntimeError) as recovery_error:
            raise MediaError(f"local media path is unavailable: {exc}") from recovery_error
    if str(path).startswith("\\\\"):
        raise MediaError("network/UNC media paths are not supported; choose a file on a local drive")
    if not path.is_file():
        raise MediaError("selected path is not a file")
    extension = path.suffix.lower()
    if extension not in ALLOWED_MEDIA_EXTENSIONS:
        raise MediaError(f"unsupported media extension: {extension}")
    return path


def sha256_file(
    path: Path,
    chunk_size: int = 4 * 1024 * 1024,
    cancelled: Callable[[], bool] = lambda: False,
) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        while True:
            if cancelled():
                raise CancelledError("job cancelled")
            chunk = source.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def fingerprint(path: Path) -> SourceFingerprint:
    stat = path.stat()
    return SourceFingerprint(size_bytes=stat.st_size, modified_ns=stat.st_mtime_ns, sha256=sha256_file(path))


def stat_fingerprint(path: Path, known_sha256: str) -> SourceFingerprint:
    """Cheap safety signature for routine read-only stages.

    Full hashing is intentionally reserved for registration and final pipeline
    verification: re-reading a 50 GB source around every FFmpeg stage would make
    the safety feature itself unusable.
    """

    stat = path.stat()
    return SourceFingerprint(size_bytes=stat.st_size, modified_ns=stat.st_mtime_ns, sha256=known_sha256)


def verify_unchanged(before: SourceFingerprint, after: SourceFingerprint) -> None:
    if before != after:
        raise MediaError("source safety check failed: source size, modification time, or SHA-256 changed")


def _run(argv: Sequence[str], timeout: Optional[float] = None) -> subprocess.CompletedProcess[str]:
    # FFmpeg/ffprobe emit UTF-8 metadata. Windows' legacy console encoding cannot
    # decode many valid language names, which can otherwise discard stdout and
    # turn a healthy probe into a 500 error.
    return subprocess.run(
        list(argv),
        shell=False,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
        creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
    )


def _terminate_process(process: subprocess.Popen[str], grace_seconds: float = 2.0) -> tuple[str, str]:
    """Stop a child promptly, escalating to kill if it ignores terminate."""

    if process.poll() is None:
        process.terminate()
    try:
        return process.communicate(timeout=grace_seconds)
    except subprocess.TimeoutExpired:
        process.kill()
        try:
            return process.communicate(timeout=5.0)
        except subprocess.TimeoutExpired:
            return ("", "")


def run_cancellable(
    argv: Sequence[str],
    cancelled: Callable[[], bool] = lambda: False,
    *,
    timeout: Optional[float] = None,
    poll_interval: float = 0.1,
) -> subprocess.CompletedProcess[str]:
    """Run an argv-only child while polling a cooperative cancellation flag.

    ``communicate(timeout=...)`` drains both pipes while it waits, avoiding the
    pipe deadlock that a plain ``poll`` loop can cause when FFmpeg emits enough
    diagnostics. Cancellation always reaps the child before ``CancelledError``
    reaches the job thread.
    """

    command = list(argv)
    if cancelled():
        raise CancelledError("job cancelled")
    process = subprocess.Popen(
        command,
        shell=False,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
    )
    started = time.monotonic()
    while True:
        try:
            if cancelled():
                _terminate_process(process)
                raise CancelledError("job cancelled")
        except BaseException:
            if process.poll() is None:
                _terminate_process(process)
            raise

        wait_seconds = max(0.01, poll_interval)
        if timeout is not None:
            remaining = timeout - (time.monotonic() - started)
            if remaining <= 0:
                stdout, stderr = _terminate_process(process)
                raise subprocess.TimeoutExpired(command, timeout, output=stdout, stderr=stderr)
            wait_seconds = min(wait_seconds, remaining)
        try:
            stdout, stderr = process.communicate(timeout=wait_seconds)
            return subprocess.CompletedProcess(command, int(process.returncode or 0), stdout, stderr)
        except subprocess.TimeoutExpired:
            continue


def probe_media(
    path: Path,
    ffprobe_path: str,
    cancelled: Optional[Callable[[], bool]] = None,
) -> dict[str, Any]:
    command = [
        ffprobe_path,
        "-v",
        "error",
        "-show_streams",
        "-show_format",
        "-of",
        "json",
        str(path),
    ]
    result = run_cancellable(command, cancelled, timeout=120) if cancelled else _run(command, timeout=120)
    if result.returncode != 0:
        raise MediaError(f"ffprobe failed: {result.stderr.strip() or 'unknown error'}")
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise MediaError("ffprobe returned invalid JSON") from exc


def _parse_rate(value: str | None) -> tuple[int, int]:
    try:
        numerator, denominator = (value or "0/1").split("/", 1)
        return max(0, int(numerator)), max(1, int(denominator))
    except (ValueError, ZeroDivisionError):
        return 0, 1


class MediaService:
    def __init__(self, db: Database, config: AppConfig) -> None:
        self.db = db
        self.config = config

    def import_local_media(self, raw_path: str) -> tuple[dict[str, Any], bool]:
        path = resolve_local_media_path(raw_path)
        extension = path.suffix.lower()

        initial_stat = path.stat()
        digest = sha256_file(path)
        before = SourceFingerprint(initial_stat.st_size, initial_stat.st_mtime_ns, digest)
        probe = probe_media(path, self.config.ffprobe_path)
        after = stat_fingerprint(path, digest)
        verify_unchanged(before, after)

        existing = self.db.query_one("SELECT * FROM sources WHERE sha256 = ?", (before.sha256,))
        if existing:
            return existing, True

        video = next((stream for stream in probe.get("streams", []) if stream.get("codec_type") == "video"), {})
        audio = next((stream for stream in probe.get("streams", []) if stream.get("codec_type") == "audio"), {})
        duration_value = probe.get("format", {}).get("duration") or video.get("duration") or 0
        fps_num, fps_den = _parse_rate(video.get("avg_frame_rate") or video.get("r_frame_rate"))
        source_id = f"src-{before.sha256[:24]}"
        metadata = {
            "ffprobe": probe,
            "source_safety": {
                "before": {"size_bytes": before.size_bytes, "modified_ns": before.modified_ns, "sha256": before.sha256},
                "after": {"size_bytes": after.size_bytes, "modified_ns": after.modified_ns, "sha256": after.sha256},
                "verified": True,
            },
        }
        try:
            self.db.execute(
                """
                INSERT INTO sources(
                    id, original_path, filename, extension, size_bytes, sha256, duration_ms,
                    width, height, fps_num, fps_den, video_codec, audio_codec, metadata_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    source_id,
                    str(path),
                    path.name,
                    extension,
                    before.size_bytes,
                    before.sha256,
                    seconds_to_ms(duration_value),
                    int(video.get("width") or 0),
                    int(video.get("height") or 0),
                    fps_num,
                    fps_den,
                    video.get("codec_name"),
                    audio.get("codec_name"),
                    canonical_json(metadata),
                ),
            )
        except sqlite3.IntegrityError:
            existing = self.db.query_one("SELECT * FROM sources WHERE sha256 = ?", (before.sha256,))
            if existing:
                return existing, True
            raise
        source = self.db.query_one("SELECT * FROM sources WHERE id = ?", (source_id,))
        if not source:
            raise MediaError("source import did not persist")
        return source, False

    def check_duplicate(self, raw_path: str) -> dict[str, Any]:
        """Hash a selected local file read-only without importing or probing it."""

        path = resolve_local_media_path(raw_path)
        initial_stat = path.stat()
        digest = sha256_file(path)
        before = SourceFingerprint(initial_stat.st_size, initial_stat.st_mtime_ns, digest)
        verify_unchanged(before, stat_fingerprint(path, digest))
        existing = self.db.query_one("SELECT * FROM sources WHERE sha256 = ?", (digest,))
        return {
            "path": str(path),
            "filename": path.name,
            "size_bytes": before.size_bytes,
            "sha256": digest,
            "duplicate": existing is not None,
            "source_id": existing["id"] if existing else None,
        }

    def relink_source(self, source_id: str, raw_path: str) -> tuple[dict[str, Any], str, bool]:
        """Point a saved project at the same read-only media in a new location.

        The candidate file is fully hashed before the path is changed. No proxy,
        transcript, candidate, timeline, decision, template, or export is touched.
        """

        source = self.read_source(source_id)
        path = resolve_local_media_path(raw_path)
        previous_path = str(source["original_path"])
        new_path = str(path)
        changed = str(Path(previous_path)).casefold() != new_path.casefold()
        if changed and self.db.query_one(
            """SELECT id FROM processing_jobs
            WHERE source_id=? AND status IN ('queued','running','paused') LIMIT 1""",
            (source_id,),
        ):
            raise MediaError("wait for this project's active job to finish or cancel it before relinking the original")
        initial_stat = path.stat()
        digest = sha256_file(path)
        fingerprint_before = SourceFingerprint(initial_stat.st_size, initial_stat.st_mtime_ns, digest)
        fingerprint_after = stat_fingerprint(path, digest)
        verify_unchanged(fingerprint_before, fingerprint_after)
        if digest != str(source["sha256"]) or initial_stat.st_size != int(source["size_bytes"]):
            raise MediaError("selected file does not exactly match this project's original SHA-256 and size")

        existing_meta = json.loads(source.get("metadata_json") or "{}") if isinstance(source.get("metadata_json"), str) else {}
        existing_after_mtime = (
            ((existing_meta.get("source_safety") or {}).get("after") or {}).get("modified_ns")
            if isinstance(existing_meta, dict)
            else None
        )
        if not changed and existing_after_mtime == fingerprint_after.modified_ns:
            return source, previous_path, False

        with self.db.transaction() as connection:
            current_row = connection.execute("SELECT * FROM sources WHERE id=?", (source_id,)).fetchone()
            if current_row is None:
                raise MediaError("source not found")
            current = dict(current_row)
            if str(current["sha256"]) != digest or int(current["size_bytes"]) != initial_stat.st_size:
                raise MediaError("source identity changed while the replacement file was being verified")
            active = connection.execute(
                """SELECT id FROM processing_jobs
                WHERE source_id=? AND status IN ('queued','running','paused') LIMIT 1""",
                (source_id,),
            ).fetchone()
            if active is not None:
                raise MediaError("wait for this project's active job to finish or cancel it before relinking the original")
            metadata = json.loads(current.get("metadata_json") or "{}")
            if not isinstance(metadata, dict):
                metadata = {}
            safety = metadata.get("source_safety")
            if not isinstance(safety, dict):
                safety = {}
            before_entry = dict(safety.get("before")) if isinstance(safety.get("before"), dict) else {}
            after_entry = dict(safety.get("after")) if isinstance(safety.get("after"), dict) else {}
            before_entry.update({
                "size_bytes": fingerprint_before.size_bytes,
                "modified_ns": fingerprint_before.modified_ns,
                "sha256": digest,
            })
            after_entry.update({
                "size_bytes": fingerprint_after.size_bytes,
                "modified_ns": fingerprint_after.modified_ns,
                "sha256": digest,
            })
            safety["before"] = before_entry
            safety["after"] = after_entry
            metadata["source_safety"] = safety
            if changed:
                history = metadata.get("source_relinks")
                if not isinstance(history, list):
                    history = []
                history.append({
                    "previous_path": previous_path,
                    "new_path": new_path,
                    "verified_sha256": digest,
                    "relinked_at": datetime.now(timezone.utc).isoformat(),
                })
                metadata["source_relinks"] = history[-50:]
            connection.execute(
                "UPDATE sources SET original_path=?,metadata_json=?,updated_at=CURRENT_TIMESTAMP WHERE id=?",
                (new_path, canonical_json(metadata), source_id),
            )
        updated = self.read_source(source_id)
        return updated, previous_path, changed

    def source_cache_dir(self, source_id: str) -> Path:
        if not source_id.startswith("src-") or any(char not in "abcdefghijklmnopqrstuvwxyz0123456789-" for char in source_id):
            raise MediaError("invalid source id")
        directory = self.config.cache_dir / source_id
        directory.mkdir(parents=True, exist_ok=True)
        return directory

    # A page of clip cards asks for dozens of stills at once; a few FFmpeg
    # processes at a time keeps the disk and the editor responsive.
    _thumbnail_slots = threading.BoundedSemaphore(3)
    _thumbnail_guard = threading.Lock()
    _thumbnail_writers = WeakValueDictionary()

    def thumbnail(self, source_id: str, at_seconds: float) -> Path:
        """A small still of one moment of a source, made once and kept.

        Clip cards used to show a paused <video> of the whole episode each: a
        full page opened dozens of decoders on 1-2 hour files. A card now loads
        this ~20 KB picture instead. Read from the preview copy when there is
        one, otherwise from the original.
        """
        source = self.read_source(source_id)
        duration = max(0.0, float(source.get("duration_ms") or 0) / 1000.0)
        at = max(0.0, min(float(at_seconds), max(0.0, duration - 0.2)))
        output = self.source_cache_dir(source_id) / "thumbs" / f"{int(round(at * 1000))}.jpg"
        if output.is_file() and output.stat().st_size > 0:
            return output
        proxy = Path(str(source["proxy_path"])) if source.get("proxy_path") else None
        media = proxy if proxy and proxy.is_file() else Path(str(source["original_path"]))
        if not media.is_file():
            raise MediaError("media file is not ready")
        output.parent.mkdir(parents=True, exist_ok=True)
        temporary = output.with_name(f".{output.stem}-{uuid4().hex}.partial.jpg")
        # Different clips can start on the same frame. A second writer would
        # replace the JPEG while the first card is reading it (denied on Windows).
        # Only active requests keep a strong reference to their frame's lock.
        with self._thumbnail_guard:
            writer = self._thumbnail_writers.setdefault(output, threading.Lock())
        with writer:
            if output.is_file() and output.stat().st_size > 0:
                return output  # another card asked for the same still meanwhile
            with self._thumbnail_slots:
                if output.is_file() and output.stat().st_size > 0:
                    return output
                try:
                    result = run_cancellable(
                        [
                            self.config.ffmpeg_path, "-hide_banner", "-loglevel", "error", "-y",
                            "-ss", f"{at:.3f}", "-i", str(media),
                            "-frames:v", "1", "-an", "-sn", "-dn",
                            "-vf", "scale=-2:360:force_original_aspect_ratio=decrease:force_divisible_by=2",
                            "-pix_fmt", "yuvj420p", "-q:v", "5", "-f", "mjpeg", str(temporary),
                        ],
                        timeout=45,
                    )
                    if result.returncode != 0 or not temporary.is_file() or temporary.stat().st_size == 0:
                        raise MediaError(f"could not make a still: {(result.stderr or '').strip()[-300:]}")
                    _replace_media_file(temporary, output)
                except (subprocess.TimeoutExpired, OSError) as exc:
                    raise MediaError(f"could not make a still: {exc}") from exc
                finally:
                    temporary.unlink(missing_ok=True)
        return output

    def _source_and_fingerprint(self, source_id: str) -> tuple[dict[str, Any], SourceFingerprint]:
        source = self.db.query_one("SELECT * FROM sources WHERE id = ?", (source_id,))
        if not source:
            raise MediaError("source not found")
        path = Path(source["original_path"])
        metadata = json.loads(source["metadata_json"])
        imported_mtime = int(metadata.get("source_safety", {}).get("after", {}).get("modified_ns", 0))
        current = stat_fingerprint(path, source["sha256"])
        if (
            current.size_bytes != source["size_bytes"]
            or (imported_mtime and current.modified_ns != imported_mtime)
        ):
            raise MediaError("source changed since import")
        return source, current

    def verify_source_sha(self, source_id: str, cancelled: Callable[[], bool] = lambda: False) -> None:
        source, before = self._source_and_fingerprint(source_id)
        path = Path(source["original_path"])
        actual_sha = sha256_file(path, cancelled=cancelled)
        after = stat_fingerprint(path, actual_sha)
        if actual_sha != source["sha256"]:
            raise MediaError("source SHA-256 changed during processing")
        verify_unchanged(before, after)

    def _ffmpeg(
        self,
        argv: list[str],
        fallback_argv: Optional[list[str]] = None,
        cancelled: Callable[[], bool] = lambda: False,
    ) -> None:
        result = run_cancellable(argv, cancelled)
        if result.returncode != 0 and fallback_argv:
            result = run_cancellable(fallback_argv, cancelled)
        if result.returncode != 0:
            message = (result.stderr or result.stdout).strip()
            raise MediaError(f"ffmpeg failed: {message[-2000:]}")

    @staticmethod
    def _proxy_marker(source: Mapping[str, Any], stamp: os.stat_result) -> dict[str, Any]:
        """What a current preview copy's marker file must say."""
        track = audio_stream_index(source)
        # Recorded only for a non-first track, so existing previews of ordinary
        # one-language files stay valid; a preview built from the wrong
        # language reads as out of date and is rebuilt.
        return {"version": EDITING_PROXY_VERSION, "size": stamp.st_size, "mtime_ns": stamp.st_mtime_ns,
                **({"audio_stream": track} if track else {})}

    def playback_info(self, source_id: str) -> dict[str, Any]:
        source = self.read_source(source_id)
        proxy = Path(source["proxy_path"]) if source.get("proxy_path") else None
        available = bool(proxy and proxy.is_file())
        media = proxy if available else Path(source["original_path"])
        stamp = media.stat() if media.is_file() else None
        version = f"{stamp.st_mtime_ns:x}-{stamp.st_size:x}" if stamp else "missing"
        optimized = False
        if available and stamp is not None:
            try:
                marker = json.loads(proxy.with_suffix(".editing.json").read_text())
                optimized = marker == self._proxy_marker(source, stamp)
            except (OSError, ValueError):
                pass
        audio_playable = editor_can_play_audio(source.get("audio_codec"))
        if optimized:
            message = "Seek-friendly preview ready"
        elif available:
            message = "Older preview — optimise for smoother seeking"
        elif not audio_playable:
            message = f"Original {str(source.get('audio_codec')).upper()} sound can't play in the editor — a preview copy with sound is needed"
        else:
            message = "Using original media — prepare a lightweight preview"
        return {"optimized": optimized, "proxy_ready": available, "audio_playable": audio_playable,
                "audio_codec": source.get("audio_codec"),
                "media_url": f"/api/sources/{source_id}/media?proxy=true&v={version}",
                "message": message}

    def create_proxy(self, source_id: str, cancelled: Callable[[], bool] = lambda: False, force: bool = False, upgrade: bool = False) -> Path:
        source, before = self._source_and_fingerprint(source_id)
        output = self.source_cache_dir(source_id) / "proxy.mp4"
        track = audio_stream_index(source)
        # A preview made from another language's track is rebuilt even when an
        # upgrade was not asked for: its sound is simply the wrong one.
        current = not (upgrade or track) or self.playback_info(source_id)["optimized"]
        if not force and output.exists() and output.stat().st_size > 0 and current:
            return output
        if cancelled():
            raise CancelledError("job cancelled")
        temporary = output.with_name(f"proxy-{uuid4().hex}.partial.mp4")
        common = [
            self.config.ffmpeg_path,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-i",
            source["original_path"],
            "-map",
            "0:v:0",
            "-map",
            f"0:a:{track}?",
            "-vf",
            # force_original_aspect_ratio overrides -2's even-rounding, so a
            # cinemascope source (2.20:1 -> 1585x720) produced an odd width the
            # encoder refuses. force_divisible_by keeps both sides even.
            "scale=-2:720:force_original_aspect_ratio=decrease:force_divisible_by=2",
            # A ten-bit source otherwise stays ten-bit in the software fallback,
            # making the lightweight browser preview unnecessarily hard to decode.
            # This is preview-only; exports continue to use the original source.
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-movflags",
            "+faststart",
        ]
        # Twelve-frame GOPs bound decode work after a seek. More disk than long
        # GOPs, but original media and export quality are unaffected.
        seekable = ["-g", "12", "-bf", "0"]
        nvenc = common + ["-c:v", "h264_nvenc", "-preset", "p4", "-rc", "vbr", "-b:v", "0", "-cq", "29", "-forced-idr", "1", *seekable, str(temporary)]
        software = common + ["-c:v", "libx264", "-preset", "veryfast", "-crf", "29", *seekable, str(temporary)]
        try:
            self._ffmpeg(nvenc, software, cancelled)
            if cancelled():
                raise CancelledError("job cancelled")
            probe_media(temporary, self.config.ffprobe_path, cancelled)
            _replace_media_file(temporary, output)
        finally:
            temporary.unlink(missing_ok=True)
        verify_unchanged(before, stat_fingerprint(Path(source["original_path"]), source["sha256"]))
        stamp = output.stat()
        marker = output.with_suffix(".editing.json")
        marker_tmp = marker.with_name(f".{marker.stem}-{uuid4().hex}.tmp")
        try:
            marker_tmp.write_text(json.dumps(self._proxy_marker(source, stamp)), encoding="utf-8")
            os.replace(marker_tmp, marker)
        finally:
            marker_tmp.unlink(missing_ok=True)
        self.db.execute("UPDATE sources SET proxy_path = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?", (str(output), source_id))
        return output

    def extract_audio(self, source_id: str, cancelled: Callable[[], bool] = lambda: False, force: bool = False) -> Path:
        source, before = self._source_and_fingerprint(source_id)
        output = self.source_cache_dir(source_id) / "transcription.wav"
        expected_s = max(0.0, float(source.get("duration_ms") or 0) / 1000.0)

        def covers_episode(path: Path) -> bool:
            return not expected_s or wav_seconds(path) >= expected_s * MIN_AUDIO_COVERAGE

        # Which of the file's audio tracks this WAV was taken from. Only kept
        # for a non-first track: a WAV with no note beside it came from the
        # first track, which is the wrong language for such a file.
        track = audio_stream_index(source)
        track_note = output.with_suffix(".track")

        def right_track() -> bool:
            if not track:
                return True
            try:
                return track_note.read_text(encoding="utf-8").strip() == str(track)
            except OSError:
                return False

        if not force and output.exists() and output.stat().st_size > 44 and covers_episode(output) and right_track():
            return output
        if cancelled():
            raise CancelledError("job cancelled")
        temporary = output.with_name(f"audio-{uuid4().hex}.partial.wav")
        try:
            self._ffmpeg(
                [
                    self.config.ffmpeg_path,
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-y",
                    "-i",
                    source["original_path"],
                    *(["-map", f"0:a:{track}"] if track else []),
                    "-vn",
                    "-ac",
                    "1",
                    "-ar",
                    "16000",
                    "-c:a",
                    "pcm_s16le",
                    str(temporary),
                ],
                cancelled=cancelled,
            )
            if cancelled():
                raise CancelledError("job cancelled")
            if not covers_episode(temporary):
                raise MediaError(
                    f"Only {wav_seconds(temporary):.0f} seconds of sound could be read from this "
                    f"{expected_s / 60:.0f}-minute episode. The video file looks damaged or not fully "
                    "downloaded; replace it and import it again."
                )
            _replace_media_file(temporary, output)
            if track:
                track_note.write_text(str(track), encoding="utf-8")
            else:
                track_note.unlink(missing_ok=True)
        finally:
            temporary.unlink(missing_ok=True)
        verify_unchanged(before, stat_fingerprint(Path(source["original_path"]), source["sha256"]))
        self.db.execute("UPDATE sources SET audio_path = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?", (str(output), source_id))
        return output

    def create_waveform(
        self,
        source_id: str,
        audio_path: Path,
        points: int = 2400,
        cancelled: Callable[[], bool] = lambda: False,
        force: bool = False,
    ) -> Path:
        output = self.source_cache_dir(source_id) / "waveform.json"
        if not force and output.exists() and output.stat().st_size > 2:
            return output
        peaks: list[float] = []
        with wave.open(str(audio_path), "rb") as wav:
            sample_width = wav.getsampwidth()
            channels = wav.getnchannels()
            frames = wav.getnframes()
            rate = wav.getframerate()
            if sample_width != 2 or channels != 1 or rate <= 0:
                raise MediaError("waveform input must be mono 16-bit PCM with a valid sample rate")
            frames_per_point = max(1, (frames + points - 1) // points)
            while True:
                if cancelled():
                    raise CancelledError("job cancelled")
                raw = wav.readframes(frames_per_point)
                if not raw:
                    break
                samples = array("h")
                samples.frombytes(raw)
                if sys.byteorder == "big":
                    samples.byteswap()
                peak = max((abs(value) for value in samples), default=0) / 32768.0
                peaks.append(round(peak, 5))
        temporary = output.with_name(f"waveform-{uuid4().hex}.partial.json")
        try:
            temporary.write_text(canonical_json({"sample_rate": rate, "duration": frames / rate, "peaks": peaks}), encoding="utf-8")
            _replace_media_file(temporary, output)
        finally:
            temporary.unlink(missing_ok=True)
        self.db.execute("UPDATE sources SET waveform_path = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?", (str(output), source_id))
        return output

    def read_source(self, source_id: str) -> dict[str, Any]:
        source = self.db.query_one("SELECT * FROM sources WHERE id = ?", (source_id,))
        if not source:
            raise MediaError("source not found")
        return source
