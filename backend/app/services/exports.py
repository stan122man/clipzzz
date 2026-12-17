from __future__ import annotations

import hashlib
from copy import deepcopy
import json
import math
import os
import re
import shutil
import threading
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence
from uuid import uuid4

from PIL import ImageFont

from ..config import AppConfig
from ..db import Database
from ..domain import SourceFingerprint, ass_timestamp, slow_zoom_speed, stack_top
from .fonts import caption_font_ass_scale, resolve_custom_font_family
from .money_captions import group_money_captions
from .caption_motion import (
    CAPTION_MICRO_GAP_SECONDS, ass_centiseconds, caption_display_end, caption_fade_opacity, caption_frame_start,
    caption_highlight_end, caption_pop_scale, caption_slide_offset,
)
from .media import CancelledError, audio_stream_index, probe_media, run_cancellable, sha256_file, stat_fingerprint, verify_unchanged


class ExportError(RuntimeError):
    pass


CAPTION_SILENCE_TIMEOUT_SECONDS = 0.15


def finished_import_mode(candidate: Mapping[str, Any]) -> str | None:
    """Return the direct-edit import mode, if this is already a human-finished clip."""
    try:
        snapshot = json.loads(candidate.get("template_snapshot_json") or "null")
    except (TypeError, json.JSONDecodeError):
        return None
    config = snapshot.get("config", {}) if isinstance(snapshot, Mapping) else {}
    if not isinstance(config, Mapping):
        return None
    if config.get("caption_only"):
        return "caption_only"
    if config.get("auto_reframe"):
        return "auto_reframe"
    return None


def is_caption_only_candidate(candidate: Mapping[str, Any]) -> bool:
    return finished_import_mode(candidate) == "caption_only"


def is_auto_reframe_candidate(candidate: Mapping[str, Any]) -> bool:
    return finished_import_mode(candidate) == "auto_reframe"


def verify_source_for_export(
    source: Mapping[str, Any],
    cancelled: Callable[[], bool] = lambda: False,
) -> tuple[Path, SourceFingerprint]:
    """Validate a registered source against its import fingerprint before FFmpeg."""

    source_path = Path(str(source["original_path"]))
    try:
        metadata = json.loads(source.get("metadata_json") or "{}")
        imported_mtime = int(metadata.get("source_safety", {}).get("after", {}).get("modified_ns", 0))
        initial_stat = source_path.stat()
        if initial_stat.st_size != int(source["size_bytes"]):
            raise ExportError("source changed since import: file size differs")
        if imported_mtime and initial_stat.st_mtime_ns != imported_mtime:
            raise ExportError("source changed since import: modification time differs")
        actual_sha256 = sha256_file(source_path, cancelled=cancelled)
        after_hash = source_path.stat()
        if after_hash.st_size != initial_stat.st_size or after_hash.st_mtime_ns != initial_stat.st_mtime_ns:
            raise ExportError("source changed while its integrity was being verified")
        if actual_sha256 != source["sha256"]:
            raise ExportError("source changed since import: SHA-256 differs")
        return source_path, stat_fingerprint(source_path, actual_sha256)
    except ExportError:
        raise
    except (OSError, TypeError, ValueError) as exc:
        raise ExportError(f"source integrity check failed: {exc}") from exc


class _SourceCheck:
    """verify_source_for_export running on its own thread beside a render."""

    def __init__(self, source: Mapping[str, Any], cancelled: Callable[[], bool]) -> None:
        self._stop = threading.Event()
        self._fingerprint: Any = None
        self._error: BaseException | None = None
        self._thread = threading.Thread(
            target=self._run, args=(source, lambda: self._stop.is_set() or cancelled()),
            name="stanley-source-check", daemon=True,
        )
        self._thread.start()

    def _run(self, source: Mapping[str, Any], cancelled: Callable[[], bool]) -> None:
        try:
            _path, self._fingerprint = verify_source_for_export(source, cancelled)
        except BaseException as exc:  # noqa: BLE001 - re-raised on the render's thread
            self._error = exc

    def raise_if_failed(self, wait: float = 0.0) -> None:
        """Surface a failure that is already known (size or date differs)."""
        self._thread.join(wait)
        if not self._thread.is_alive() and self._error is not None:
            raise self._error

    def finish(self) -> Any:
        """Wait for the full check; the source's fingerprint, or its error."""
        self._thread.join()
        if self._error is not None:
            raise self._error
        return self._fingerprint

    def abandon(self) -> None:
        """Stop reading the source when the render ended some other way."""
        self._stop.set()


_WINDOWS_RESERVED_STEMS = frozenset({
    "con", "prn", "aux", "nul",
    *(f"com{n}" for n in range(1, 10)),
    *(f"lpt{n}" for n in range(1, 10)),
})


def safe_filename(value: str, fallback: str = "clip") -> str:
    cleaned = re.sub(r"[<>:\"/\\|?*\x00-\x1f]+", " ", value)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    result = cleaned[:100].strip(" .") or fallback
    stem = result.split(".", 1)[0].rstrip(" ").lower()
    if stem in _WINDOWS_RESERVED_STEMS:
        result = f"_{result}"[:100].strip(" .") or f"_{fallback}"
    return result


def _verified_local_asset(raw: Any, label: str) -> Path:
    text = str(raw or "").strip()
    if not text or text.startswith(("\\\\", "//")) or "://" in text or any(ord(ch) < 32 for ch in text):
        raise ExportError(f"{label} asset path is not a safe local file")
    asset = Path(text)
    if ".." in asset.parts:
        raise ExportError(f"{label} asset path contains parent traversal")
    if not asset.is_file():
        raise ExportError(f"{label} asset is missing: {asset}")
    return asset


def _ass_colour(value: str, fallback: str) -> str:
    match = re.fullmatch(r"#?([0-9a-fA-F]{6})", value)
    rgb = match.group(1) if match else fallback.lstrip("#")
    return f"&H00{rgb[4:6]}{rgb[2:4]}{rgb[0:2]}".upper()


_SPEAKER_CAPTION_COLOURS = ("#ffffff", "#ffd166", "#77d9ff", "#ff8fab", "#b8ff3d", "#c8a7ff")


def _speaker_caption_colour(speaker: Any) -> str:
    name = str(speaker or "")
    index = sum(ord(character) for character in name) % len(_SPEAKER_CAPTION_COLOURS) if name else 0
    return _ass_colour(_SPEAKER_CAPTION_COLOURS[index], "#ffffff") + "&"


def _drawtext_colour(value: str, fallback: str) -> str:
    match = re.fullmatch(r"#?([0-9a-fA-F]{6})", value)
    return f"0x{(match.group(1) if match else fallback.lstrip('#')).upper()}"


def _drawtext_escape(value: str) -> str:
    """Escape user text for FFmpeg's drawtext option and filter parsers.

    The result goes inside ``text='...'``. FFmpeg reads it three times: the
    filter graph strips the quotes, the option parser unescapes, then drawtext
    expands ``%`` and ``\\``. A quote cannot be escaped inside quotes, so an
    apostrophe closes them, adds an escaped quote and reopens them; written as
    ``\\'`` it ended the text early and the export failed on the next comma.
    """

    return (
        value.replace("\\", "\\\\\\\\")
        .replace("'", "'\\\\\\''")
        .replace(":", r"\:")
        .replace("%", r"\\\%")
        .replace("\r\n", r"\n")
        .replace("\r", r"\n")
        .replace("\n", r"\n")
    )


def _drawtext_font_file(font_family: Any, font_weight: Any = 900, italic: Any = False) -> str:
    """Choose the same installed Windows face that the canvas preview uses.

    The editor only offers local/system fonts. Keeping the mapping explicit is
    more deterministic than asking FFmpeg/fontconfig to guess a substitute.
    Montserrat is not bundled with Clipzzz, so both preview and export fall back
    to Arial rather than silently showing two different typefaces.
    """

    family = str(font_family or "Arial").strip().lower()
    weight = int(font_weight or 400)
    if "emoji" in family:
        return "seguiemj.ttf"
    if "impact" in family:
        return "impact.ttf"
    if "arial black" in family:
        return "ariblk.ttf"
    if "trebuchet" in family:
        if italic and weight >= 600:
            return "trebucbi.ttf"
        if italic:
            return "trebucit.ttf"
        return "trebucbd.ttf" if weight >= 600 else "trebuc.ttf"
    if "verdana" in family:
        if italic and weight >= 600:
            return "verdanaz.ttf"
        if italic:
            return "verdanai.ttf"
        return "verdanab.ttf" if weight >= 600 else "verdana.ttf"
    if "georgia" in family:
        if italic and weight >= 600:
            return "georgiaz.ttf"
        if italic:
            return "georgiai.ttf"
        return "georgiab.ttf" if weight >= 600 else "georgia.ttf"
    # Arial is also the deliberate preview fallback for an unavailable
    # Montserrat selection.
    if italic and weight >= 600:
        return "arialbi.ttf"
    if italic:
        return "ariali.ttf"
    return "arialbd.ttf" if weight >= 600 else "arial.ttf"


def _ass_escape(value: str) -> str:
    return value.replace("\r\n", "\n").replace("\r", "").replace("\\", r"\\").replace("{", r"\{").replace("}", r"\}").replace("\n", r"\N")


def _wrap_overlay_text(text: str, font_path: Path, font_size: int, width: float) -> list[str]:
    """Match preview pre-wrap/overflow-wrap within the padded text box."""
    try:
        font = ImageFont.truetype(str(font_path), font_size)
        measure = font.getlength
    except OSError:
        # A portable/test install may not have the Windows face. Still wrap
        # safely rather than reverting to a single, horizontally clipped line.
        measure = lambda value: len(value) * font_size * .65
    lines: list[str] = []
    for paragraph in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = ""
        for token in re.findall(r"\s+|\S+", paragraph):
            if line and measure(line + token.rstrip()) > width:
                lines.append(line.rstrip())
                line = ""
                if token.isspace():
                    continue
            # Long unbroken words/URLs wrap just as overflow-wrap:anywhere.
            for character in token:
                if line and not character.isspace() and measure(line + character) > width:
                    lines.append(line.rstrip())
                    line = ""
                line += character
        lines.append(line.rstrip())
    return lines


def _filter_path(path: Path) -> str:
    # FFmpeg filter syntax needs a separately escaped Windows drive colon, and
    # single quotes inside '...' must close/escape/reopen (matching _drawtext_escape).
    return str(path.resolve()).replace("\\", "/").replace(":", r"\:").replace("'", "'\\\\\\''")


def _relative_cuts(timeline: Mapping[str, Any], source_fps: float | None = None) -> list[tuple[float, float]]:
    """Validated cut ranges expressed relative to the clip start (input-seek time)."""

    clip_start = float(timeline["clip_start"])
    clip_end = float(timeline["clip_end"])
    cuts: list[tuple[float, float]] = []
    for cut in timeline.get("cuts", []) or []:
        start = max(clip_start, float(cut["start"])) - clip_start
        end = min(clip_end, float(cut["end"])) - clip_start
        if end - start > 0.001:
            cuts.append((start, end))
    cuts.sort()
    if not source_fps or source_fps <= 0:
        return cuts
    # Snap every removed range to whole source frames. The frame grid lives in
    # ABSOLUTE source time (frame k sits at k/fps), so quantize there and only
    # then translate back to clip-relative seconds. The select filter can only
    # drop complete frames, but the seconds arithmetic used to subtract
    # fractional cut durations - so each cut nudged every later chunk boundary
    # off its true source frame, and chunks briefly rendered the neighbouring
    # shot with the wrong camera: a visible boundary jolt.
    quantized: list[tuple[float, float]] = []
    for start, end in cuts:
        first = _frame_at_or_after(clip_start + start, source_fps)
        # Half-open [start, end): a cut ending exactly on a frame boundary
        # must NOT swallow that frame - it is the first frame of the kept
        # content. (The scene-boundary math already treats it as kept; the
        # one-frame disagreement shifted every later chunk boundary.)
        last = _frame_at_or_after(clip_start + end, source_fps) - 1
        if last < first:
            continue  # narrower than one frame: select would drop nothing
        quantized.append((first / source_fps - clip_start, (last + 1) / source_fps - clip_start))
    merged: list[list[float]] = []
    for start, end in quantized:
        if merged and start <= merged[-1][1] + 1e-6:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return [(start, end) for start, end in merged]


def _frame_at_or_after(time_s: float, fps: float) -> int:
    """First frame index at/after a time, tolerant of millisecond-rounded input.

    Stored times are rounded to 3 decimals, so a true frame time like
    70.0667s arrives as 70.067 - fractionally PAST the frame. A bare ceil
    then lands one frame late (a third of 30fps boundaries hit this), leaving
    one frame of the previous chunk's framing on screen. Snap to the nearest
    frame when within a twentieth of a frame of the grid.
    """

    exact = time_s * fps
    nearest = round(exact)
    return int(nearest) if abs(exact - nearest) <= 0.05 else math.ceil(exact)


def _frame_at_or_before(time_s: float, fps: float) -> int:
    exact = time_s * fps
    nearest = round(exact)
    return int(nearest) if abs(exact - nearest) <= 0.05 else math.floor(exact)


def _output_time(relative: float, cuts: list[tuple[float, float]]) -> float:
    """Map a clip-relative source time onto the compressed output timeline.

    Times inside a removed range collapse onto the moment the cut closes, so an
    event straddling a cut keeps a zero-length hole instead of shifting content.
    """

    removed = 0.0
    for start, end in cuts:
        if relative >= end:
            removed += end - start
        elif relative > start:
            removed += relative - start
        else:
            break
    return max(0.0, relative - removed)


def _in_cut(relative: float, cuts: list[tuple[float, float]]) -> bool:
    return any(start < relative < end for start, end in cuts)


def _ordered_camera_scenes(timeline: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    scenes = [scene for scene in timeline.get("camera_scenes") or [] if isinstance(scene, Mapping)]
    order = [str(scene_id) for scene_id in timeline.get("scene_order") or []]
    if not order:
        return scenes
    by_id = {str(scene.get("id")): scene for scene in scenes}
    ordered = [by_id[scene_id] for scene_id in order if scene_id in by_id]
    included = {str(scene.get("id")) for scene in ordered}
    return ordered + [scene for scene in scenes if str(scene.get("id")) not in included]


def _caption_position_at_time(timeline: Mapping[str, Any], absolute_time: float) -> tuple[float, bool]:
    """Return the subtitle height for a source frame and whether it is a
    scene override. Camera chunks stay tied to source time even when reordered.
    """

    style = timeline.get("captions", {}).get("style", {})
    fallback = float(style.get("verticalPosition", 72)) if isinstance(style, Mapping) else 72.0
    scenes = [scene for scene in timeline.get("camera_scenes") or [] if isinstance(scene, Mapping)]
    for index, scene in enumerate(scenes):
        start = float(scene.get("start", timeline["clip_start"]))
        end = float(scene.get("end", timeline["clip_end"]))
        if absolute_time >= start - .001 and (absolute_time < end - .001 or (index == len(scenes) - 1 and absolute_time <= end + .001)):
            if scene.get("caption_position") is not None:
                return float(scene["caption_position"]), True
            return fallback, False
    return fallback, False


def _crop_from_frames(
    frames: Sequence[Mapping[str, Any]],
    time: float,
    fallback: Mapping[str, Any],
) -> dict[str, float]:
    ordered = sorted(frames, key=lambda frame: float(frame["time"]))
    zoom = float(fallback.get("zoom", 1.0))
    if not ordered:
        return {"x": float(fallback.get("x", .5)), "y": float(fallback.get("y", .5)), "zoom": zoom}
    if time <= float(ordered[0]["time"]):
        return {"x": float(ordered[0]["x"]), "y": float(ordered[0]["y"]), "zoom": zoom}
    if time >= float(ordered[-1]["time"]):
        return {"x": float(ordered[-1]["x"]), "y": float(ordered[-1]["y"]), "zoom": zoom}
    after_index = next(index for index, frame in enumerate(ordered) if float(frame["time"]) >= time)
    before = ordered[after_index - 1]
    after = ordered[after_index]
    span = max(.001, float(after["time"]) - float(before["time"]))
    amount = (time - float(before["time"])) / span
    return {
        "x": float(before["x"]) + (float(after["x"]) - float(before["x"])) * amount,
        "y": float(before["y"]) + (float(after["y"]) - float(before["y"])) * amount,
        "zoom": zoom,
    }


def _inferred_camera_scenes(timeline: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """Mirror the editor's scene inference for legacy tracking keyframes.

    Older candidates predate explicit ``camera_scenes`` but the editor still
    shows their abrupt speaker changes as scene chunks. Transitions selected on
    those clips must use the same boundaries during export.
    """

    frames = sorted(
        [frame for frame in timeline.get("crop_keyframes") or [] if isinstance(frame, Mapping)],
        key=lambda frame: float(frame["time"]),
    )
    clip_start = float(timeline["clip_start"])
    clip_end = float(timeline["clip_end"])
    boundaries = [clip_start]
    for index in range(1, len(frames)):
        frame = frames[index]
        previous = frames[index - 1]
        parked_gap = float(frame["time"]) - float(previous["time"])
        direct_change = math.hypot(float(frame["x"]) - float(previous["x"]), float(frame["y"]) - float(previous["y"]))
        inside_clip = clip_start + .55 < float(frame["time"]) < clip_end - .55
        if parked_gap >= .45 and direct_change >= .1 and inside_clip:
            boundaries.append(float(frame["time"]))
        if index == len(frames) - 1:
            continue
        next_gap = float(frames[index + 1]["time"]) - float(frame["time"])
        if parked_gap < .45 or next_gap > .36:
            continue
        move_distance = 0.0
        for future in frames[index + 1:]:
            if float(future["time"]) - float(frame["time"]) > 1.35:
                break
            move_distance = max(
                move_distance,
                math.hypot(float(future["x"]) - float(frame["x"]), float(future["y"]) - float(frame["y"])),
            )
        if move_distance >= .1 and inside_clip:
            boundaries.append(float(frame["time"]))
    boundaries.append(clip_end)
    clean: list[float] = []
    for boundary in sorted(set(round(value, 3) for value in boundaries)):
        if not clean or boundary == round(clip_end, 3) or boundary - clean[-1] >= .55:
            clean.append(boundary)
    if len(clean) <= 2:
        return []
    scenes: list[Mapping[str, Any]] = []
    for index, scene_start in enumerate(clean[:-1]):
        scene_end = clean[index + 1]
        scene_frames = [
            frame for frame in frames
            if float(frame["time"]) >= scene_start - .001
            and (float(frame["time"]) <= scene_end + .001 if index == len(clean) - 2 else float(frame["time"]) < scene_end - .001)
        ]
        scenes.append({
            "id": f"scene-imported-{round(scene_start * 1000)}",
            "start": scene_start,
            "end": scene_end,
            "crop": _crop_from_frames(frames, scene_start, timeline["crop"]),
            "keyframes": scene_frames,
            "source": "imported",
        })
    return scenes


def _has_reordered_camera_scenes(timeline: Mapping[str, Any]) -> bool:
    """Ignore a redundant source-order list left behind after an undone drag."""

    if not timeline.get("scene_order"):
        return False
    scenes = [scene for scene in timeline.get("camera_scenes") or [] if isinstance(scene, Mapping)]
    if len(scenes) <= 1:
        return False
    source_ids = [str(scene.get("id")) for scene in scenes]
    ordered_ids = [str(scene.get("id")) for scene in _ordered_camera_scenes(timeline)]
    return ordered_ids != source_ids


def _sequence_segments(timeline: Mapping[str, Any], cuts: list[tuple[float, float]]) -> list[tuple[float, float, float, float]]:
    """Visible source-relative spans in final playback order.

    Each tuple is source start/end followed by output start/end. Keeping this
    mapping in one place ensures reordered video, audio, captions and overlays
    cannot drift apart.
    """

    clip_start = float(timeline["clip_start"])
    duration = float(timeline["clip_end"]) - clip_start
    ordered = _ordered_camera_scenes(timeline) if _has_reordered_camera_scenes(timeline) else []
    ranges = [
        (max(0.0, float(scene["start"]) - clip_start), min(duration, float(scene["end"]) - clip_start))
        for scene in ordered
    ] if ordered else [(0.0, duration)]
    segments: list[tuple[float, float, float, float]] = []
    output_cursor = 0.0
    for range_start, range_end in ranges:
        source_cursor = range_start
        for cut_start, cut_end in cuts:
            if cut_end <= range_start or cut_start >= range_end:
                continue
            bounded_start = max(range_start, cut_start)
            bounded_end = min(range_end, cut_end)
            if bounded_start > source_cursor + .001:
                span = bounded_start - source_cursor
                segments.append((source_cursor, bounded_start, output_cursor, output_cursor + span))
                output_cursor += span
            source_cursor = max(source_cursor, bounded_end)
        if source_cursor < range_end - .001:
            span = range_end - source_cursor
            segments.append((source_cursor, range_end, output_cursor, output_cursor + span))
            output_cursor += span
    return segments


def _timeline_output_time(timeline: Mapping[str, Any], absolute: float, cuts: list[tuple[float, float]], *, prefer_end: bool = False) -> float:
    relative = absolute - float(timeline["clip_start"])
    if not _has_reordered_camera_scenes(timeline):
        return _output_time(relative, cuts)
    segments = _sequence_segments(timeline, cuts)
    if not prefer_end:
        exact = next((segment for segment in segments if abs(segment[0] - relative) < .001), None)
        if exact:
            return exact[2]
    for source_start, source_end, output_start, output_end in segments:
        if source_start - .001 <= relative <= source_end + .001:
            if prefer_end and abs(relative - source_end) < .001:
                return output_end
            return output_start + max(0.0, min(relative, source_end) - source_start)
    after = next((segment for segment in segments if segment[0] > relative), None)
    return after[2] if after else (segments[-1][3] if segments else 0.0)


def _source_range_output_spans(timeline: Mapping[str, Any], start: float, end: float, cuts: list[tuple[float, float]]) -> list[tuple[float, float]]:
    clip_start = float(timeline["clip_start"])
    relative_start = start - clip_start
    relative_end = end - clip_start
    spans: list[tuple[float, float]] = []
    for source_start, source_end, output_start, _output_end in _sequence_segments(timeline, cuts):
        overlap_start = max(relative_start, source_start)
        overlap_end = min(relative_end, source_end)
        if overlap_end - overlap_start <= .001:
            continue
        spans.append((output_start + overlap_start - source_start, output_start + overlap_end - source_start))
    return spans


def _select_keep_expression(cuts: list[tuple[float, float]], source_fps: float | None = None) -> str:
    # Commas are escaped rather than quoted so the expression survives both
    # -filter_complex and -af parsing, matching the crop expressions above.
    if source_fps and source_fps > 0:
        # Frame-quantized cuts are half-open [first/fps, (last+1)/fps); shift
        # both bounds back half a frame so the inclusive between() drops
        # exactly frames first..last regardless of timestamp jitter.
        half = 0.5 / source_fps
        removed = "+".join(rf"between(t\,{start - half:.6f}\,{end - half:.6f})" for start, end in cuts)
    else:
        removed = "+".join(rf"between(t\,{start:.3f}\,{end:.3f})" for start, end in cuts)
    return f"not({removed})"


def _audio_cut_filter(cuts: list[tuple[float, float]], duration: float, volume: float, enhance: bool = False) -> str:
    """Concatenate kept audio ranges so cut audio and video have equal duration."""

    kept: list[tuple[float, float]] = []
    cursor = 0.0
    for start, end in cuts:
        if start > cursor + .001:
            kept.append((cursor, start))
        cursor = max(cursor, end)
    if duration > cursor + .001:
        kept.append((cursor, duration))
    if not kept:
        raise ExportError("cuts must leave some audio content")
    filters = [
        f"[0:a:0]atrim=start={start:.3f}:end={end:.3f},asetpts=PTS-STARTPTS[akeep{index}]"
        for index, (start, end) in enumerate(kept)
    ]
    inputs = "".join(f"[akeep{index}]" for index in range(len(kept)))
    enhancement = "afftdn=nf=-25," if enhance else ""
    limiter = ",alimiter=limit=0.891:level=0:latency=1" if volume > 1.001 else ""
    filters.append(f"{inputs}concat=n={len(kept)}:v=0:a=1,{enhancement}volume={volume:.6f}{limiter}[aout]")
    return ";".join(filters)


def _audio_sequence_filter(timeline: Mapping[str, Any], cuts: list[tuple[float, float]], volume: float, enhance: bool = False) -> str:
    segments = _sequence_segments(timeline, cuts)
    if not segments:
        raise ExportError("scene order must leave some audio content")
    filters = [
        f"[0:a:0]atrim=start={source_start:.3f}:end={source_end:.3f},asetpts=PTS-STARTPTS[asequence{index}]"
        for index, (source_start, source_end, _output_start, _output_end) in enumerate(segments)
    ]
    inputs = "".join(f"[asequence{index}]" for index in range(len(segments)))
    enhancement = "afftdn=nf=-25," if enhance else ""
    limiter = ",alimiter=limit=0.891:level=0:latency=1" if volume > 1.001 else ""
    filters.append(f"{inputs}concat=n={len(segments)}:v=0:a=1,{enhancement}volume={volume:.6f}{limiter}[aout]")
    return ";".join(filters)


def _audio_level_ranges(timeline: Mapping[str, Any]) -> list[tuple[float, float, float]]:
    """Clip-relative (start, end, gain) ranges whose level differs from normal."""

    clip_start = float(timeline["clip_start"])
    duration = float(timeline["clip_end"]) - clip_start
    ranges: list[tuple[float, float, float]] = []
    for item in timeline.get("audio_levels") or []:
        if not isinstance(item, Mapping):
            continue
        gain = max(0.0, min(4.0, float(item.get("gain", 1))))
        start = max(0.0, float(item["start"]) - clip_start)
        end = min(duration, float(item["end"]) - clip_start)
        if end - start < .002 or abs(gain - 1) < .0005:
            continue
        ranges.append((start, end, gain))
    return sorted(ranges)


def _audio_level_filter(
    timeline: Mapping[str, Any],
    cuts: list[tuple[float, float]],
    volume: float,
    levels: list[tuple[float, float, float]],
    enhance: bool = False,
) -> str:
    """Kept audio in playback order, with each levelled range at its own gain.

    Gain is applied to source-timed pieces before they are joined, so a level
    stays sample-exact on its footage through cuts and reordered chunks.
    """

    pieces: list[tuple[float, float, float]] = []
    for source_start, source_end, _output_start, _output_end in _sequence_segments(timeline, cuts):
        points = [source_start]
        for level_start, level_end, _gain in levels:
            for point in (level_start, level_end):
                if source_start < point < source_end:
                    points.append(point)
        boundaries: list[float] = []
        for point in sorted(points):
            # A sliver thinner than 2ms joins its neighbour rather than being
            # dropped, so the audio keeps exactly the video's duration.
            if (not boundaries or point - boundaries[-1] >= .002) and source_end - point >= .002:
                boundaries.append(point)
        boundaries.append(source_end)
        for piece_start, piece_end in zip(boundaries, boundaries[1:]):
            midpoint = (piece_start + piece_end) / 2
            gain = next((gain for level_start, level_end, gain in levels if level_start <= midpoint < level_end), 1.0)
            if pieces and abs(pieces[-1][1] - piece_start) < 1e-6 and abs(pieces[-1][2] - gain) < 1e-6:
                pieces[-1] = (pieces[-1][0], piece_end, gain)
            else:
                pieces.append((piece_start, piece_end, gain))
    if not pieces:
        raise ExportError("audio levels must leave some audio content")
    filters = [
        f"[0:a:0]atrim=start={piece_start:.3f}:end={piece_end:.3f},asetpts=PTS-STARTPTS"
        f"{'' if abs(gain - 1) < 1e-6 else f',volume={gain:.6f}'}[alevel{index}]"
        for index, (piece_start, piece_end, gain) in enumerate(pieces)
    ]
    inputs = "".join(f"[alevel{index}]" for index in range(len(pieces)))
    enhancement = "afftdn=nf=-25," if enhance else ""
    # A boosted part can push peaks past full scale; catch them just under it
    # instead of letting the encoder clip. Unboosted mixes are left untouched.
    limiter = ",alimiter=limit=0.891:level=0:latency=1" if volume * max(gain for _start, _end, gain in pieces) > 1.0005 else ""
    filters.append(f"{inputs}concat=n={len(pieces)}:v=0:a=1,{enhancement}volume={volume:.6f}{limiter}[aout]")
    return ";".join(filters)


def _audio_censor_chain(timeline: Mapping[str, Any], cuts: list[tuple[float, float]]) -> str:
    filters: list[str] = []
    for item in timeline.get("censor_ranges") or []:
        if not isinstance(item, Mapping):
            continue
        for out_start, out_end in _source_range_output_spans(timeline, float(item["start"]), float(item["end"]), cuts):
            if out_end - out_start >= .01:
                filters.append(f"volume=0:enable='between(t,{out_start:.3f},{out_end:.3f})'")
    return ",".join(filters)


def _timeline_music_tracks(timeline: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    tracks: list[Mapping[str, Any]] = []
    primary = timeline.get("music")
    if isinstance(primary, Mapping):
        tracks.append(primary)
    tracks.extend(track for track in timeline.get("music_tracks") or [] if isinstance(track, Mapping))
    return tracks


def _audio_filter(
    timeline: Mapping[str, Any],
    cuts: list[tuple[float, float]],
    duration: float,
    overlay_count: int,
    *,
    has_audio: bool = True,
) -> str:
    """Build source audio and optional uploaded music into one export-safe stream."""

    music_tracks = _timeline_music_tracks(timeline)
    voiceover = timeline.get("voiceover") if isinstance(timeline.get("voiceover"), Mapping) else None
    tracks = music_tracks + ([voiceover] if voiceover else []) + [track for track in timeline.get("sound_effects") or [] if isinstance(track, Mapping)]
    if not has_audio:
        if not tracks:
            return ""
        segments = _sequence_segments(timeline, cuts)
        kept_duration = max(0.05, sum(end - start for start, end, _os, _oe in segments)) if segments else max(0.05, duration)
        pieces: list[str] = [f"anullsrc=r=48000:cl=stereo:d={kept_duration:.3f}[abase]"]
        base_label = "abase"
        labels: list[str] = []
        for index, track in enumerate(tracks):
            track_spans = _source_range_output_spans(timeline, float(track["start"]), float(track["end"]), cuts)
            if not track_spans:
                continue
            out_start = track_spans[0][0]
            out_end = track_spans[-1][1]
            span = max(0.05, out_end - out_start)
            asset_start = float(track.get("asset_start") or 0)
            input_index = overlay_count + 1 + index
            delay_ms = max(0, int(round(out_start * 1000)))
            label = f"atrack{index}"
            labels.append(f"[{label}]")
            fade_in = min(max(0.0, float(track.get("fade_in") or 0.0)), span / 2)
            fade_out = min(max(0.0, float(track.get("fade_out") or 0.0)), span / 2)
            fades = ""
            if fade_in >= .01:
                fades += f",afade=t=in:st=0:d={fade_in:.3f}"
            if fade_out >= .01:
                fades += f",afade=t=out:st={span - fade_out:.3f}:d={fade_out:.3f}"
            pieces.append(
                f"[{input_index}:a:0]atrim=start={asset_start:.3f}:end={asset_start + span:.3f},"
                f"asetpts=PTS-STARTPTS,volume={float(track.get('volume') or 0):.6f}{fades},"
                f"adelay={delay_ms}:all=1[{label}]"
            )
        if not labels:
            return ""
        pieces.append(
            f"[{base_label}]{''.join(labels)}amix=inputs={len(labels) + 1}:duration=first:dropout_transition=0:normalize=0,"
            f"alimiter=limit=0.891:level=0:latency=1[aout]"
        )
        return ";".join(pieces)

    volume = float(timeline["volume"])
    enhance = bool(timeline.get("speech_enhance", False))
    censor_chain = _audio_censor_chain(timeline, cuts)
    reordered = _has_reordered_camera_scenes(timeline)
    levels = _audio_level_ranges(timeline)
    if levels:
        base_filter = _audio_level_filter(timeline, cuts, volume, levels, enhance)
    else:
        base_filter = _audio_sequence_filter(timeline, cuts, volume, enhance) if reordered else _audio_cut_filter(cuts, duration, volume, enhance)
    if not tracks:
        if cuts or reordered or levels:
            base = base_filter
            return base.replace("[aout]", "[acensorbase]") + f";[acensorbase]{censor_chain}[aout]" if censor_chain else base
        if enhance or censor_chain:
            limiter_list = ["alimiter=limit=0.891:level=0:latency=1"] if volume > 1.001 else []
            filters = (["afftdn=nf=-25"] if enhance else []) + [f"volume={volume:.6f}"] + limiter_list + ([censor_chain] if censor_chain else [])
            return f"[0:a:0]{','.join(filters)}[aout]"
        return ""

    pieces = []
    if cuts or reordered or levels:
        source_filter = base_filter.replace("[aout]", "[acensorbase]" if censor_chain else "[abase]")
        pieces.append(source_filter)
    else:
        enhancement = "afftdn=nf=-25," if enhance else ""
        limiter = ",alimiter=limit=0.891:level=0:latency=1" if volume > 1.001 else ""
        pieces.append(f"[0:a:0]{enhancement}volume={volume:.6f}{limiter}[{'acensorbase' if censor_chain else 'abase'}]")
    if censor_chain:
        pieces.append(f"[acensorbase]{censor_chain}[abase]")
    clip_start = float(timeline["clip_start"])
    # Precompute track spans so tracks completely inside cuts never produce unconnected sidechain pads.
    computed_track_spans = [
        _source_range_output_spans(timeline, float(track["start"]), float(track["end"]), cuts)
        for track in tracks
    ]
    ducked_music = {
        index: max(0.0, min(1.0, float(track.get("ducking") or 0)))
        for index, track in enumerate(music_tracks)
        if float(track.get("ducking") or 0) > 0 and computed_track_spans[index]
    }
    speech_spans: list[tuple[float, float]] = []
    if ducked_music:
        captions = timeline.get("captions") if isinstance(timeline.get("captions"), Mapping) else {}
        for word in captions.get("words") or []:
            if not isinstance(word, Mapping):
                continue
            source_start = max(clip_start, float(word["start"]) - .08)
            source_end = min(float(timeline["clip_end"]), float(word["end"]) + .18)
            midpoint = (float(word["start"]) + float(word["end"])) / 2 - clip_start
            if source_end <= source_start or _in_cut(midpoint, cuts):
                continue
            speech_spans.extend(_source_range_output_spans(timeline, source_start, source_end, cuts))
        speech_spans.sort()
        merged_speech: list[tuple[float, float]] = []
        for out_start, out_end in speech_spans:
            if out_end - out_start < .01:
                continue
            if merged_speech and out_start <= merged_speech[-1][1] + .22:
                merged_speech[-1] = (merged_speech[-1][0], max(merged_speech[-1][1], out_end))
            else:
                merged_speech.append((out_start, out_end))
        speech_spans = merged_speech

    base_label = "abase"
    if speech_spans and ducked_music:
        speech_expression = "+".join(f"between(t,{start:.3f},{end:.3f})" for start, end in speech_spans)
        sidechain_labels = "".join(f"[duckbase{index}]" for index in ducked_music)
        pieces.append(f"[abase]asplit={len(ducked_music) + 1}[abaseout]{sidechain_labels}")
        for index in ducked_music:
            pieces.append(f"[duckbase{index}]volume='if(gt({speech_expression},0),1,0)':eval=frame[duckside{index}]")
        base_label = "abaseout"
    labels = []
    for index, track in enumerate(tracks):
        track_spans = computed_track_spans[index]
        if not track_spans:
            continue
        out_start = track_spans[0][0]
        out_end = track_spans[-1][1]
        span = max(0.05, out_end - out_start)
        asset_start = float(track.get("asset_start") or 0)
        input_index = overlay_count + 1 + index
        delay_ms = max(0, int(round(out_start * 1000)))
        label = f"atrack{index}"
        labels.append(f"[{label}]")
        fade_in = min(max(0.0, float(track.get("fade_in") or 0.0)), span / 2)
        fade_out = min(max(0.0, float(track.get("fade_out") or 0.0)), span / 2)
        fades = ""
        if fade_in >= .01:
            fades += f",afade=t=in:st=0:d={fade_in:.3f}"
        if fade_out >= .01:
            fades += f",afade=t=out:st={span - fade_out:.3f}:d={fade_out:.3f}"
        raw_label = f"musicraw{index}" if index in ducked_music and speech_spans else label
        pieces.append(
            f"[{input_index}:a:0]atrim=start={asset_start:.3f}:end={asset_start + span:.3f},"
            f"asetpts=PTS-STARTPTS,volume={float(track.get('volume') or 0):.6f}{fades},"
            f"adelay={delay_ms}:all=1[{raw_label}]"
        )
        if raw_label.startswith("musicraw"):
            pieces.append(
                f"[{raw_label}][duckside{index}]sidechaincompress=threshold=0.025:ratio=12:"
                f"attack=80:release=300:mix={ducked_music[index]:.3f}[{label}]"
            )
    if not labels:
        pieces.append(f"[{base_label}]anull[aout]")
        return ";".join(pieces)
    pieces.append(
        f"[{base_label}]{''.join(labels)}amix=inputs={len(labels) + 1}:duration=first:dropout_transition=0:normalize=0,"
        f"alimiter=limit=0.891:level=0:latency=1[aout]"
    )
    return ";".join(pieces)


def original_picture_size(source: Mapping[str, Any]) -> tuple[int, int]:
    """Square-pixel source picture, bounded to an HD box, without a 16:9 mat."""
    width, height = float(source.get("width") or 0), float(source.get("height") or 0)
    if not 2 <= width <= 32768 or not 2 <= height <= 32768:
        raise ExportError("Source picture dimensions are unavailable; recheck the imported video")
    from fractions import Fraction
    rotation = 0.
    try:
        metadata = json.loads(source.get("metadata_json") or "{}")
        video = next((v for v in metadata.get("ffprobe", {}).get("streams", []) if v.get("codec_type") == "video"), {})
        rotation = float(next((item["rotation"] for item in video.get("side_data_list", []) if "rotation" in item),
                              video.get("tags", {}).get("rotate", 0)))
        sar = float(Fraction(str(video.get("sample_aspect_ratio") or "1:1").replace(":", "/")))
        if not math.isfinite(sar) or not .1 <= sar <= 10:
            sar = 1.
    except (ValueError, TypeError, ZeroDivisionError, AttributeError):
        sar = 1.
    width *= sar
    if math.isfinite(rotation) and round(rotation) % 180 == 90:
        width, height = height, width
    scale = min(1., 1920 / width, 1080 / height)
    return max(2, round(width * scale / 2) * 2), max(2, round(height * scale / 2) * 2)


EXPORT_RESOLUTION_DIMENSIONS: dict[str, dict[str, tuple[int, int]]] = {
    "720p": {
        "portrait_9_16": (720, 1280),
        "portrait_4_5": (720, 900),
        "square_1_1": (720, 720),
        "landscape_16_9": (1280, 720),
    },
    "1080p": {
        "portrait_9_16": (1080, 1920),
        "portrait_4_5": (1080, 1350),
        "square_1_1": (1080, 1080),
        "landscape_16_9": (1920, 1080),
    },
    "4k": {
        "portrait_9_16": (2160, 3840),
        "portrait_4_5": (2160, 2700),
        "square_1_1": (2160, 2160),
        "landscape_16_9": (3840, 2160),
    },
}


def apply_export_resolution(timeline: Mapping[str, Any], resolution: Optional[str]) -> dict[str, Any]:
    """Return a render-only copy of timeline scaled to 720p / 1080p / 4k when requested."""
    result = deepcopy(dict(timeline))
    tier = str(resolution or "").strip().lower()
    if not tier or tier not in EXPORT_RESOLUTION_DIMENSIONS:
        return result
    output = dict(result.get("output") or {})
    fmt = str(output.get("format") or "portrait_9_16")
    if fmt in EXPORT_RESOLUTION_DIMENSIONS[tier]:
        w, h = EXPORT_RESOLUTION_DIMENSIONS[tier][fmt]
        output["width"], output["height"] = w, h
    elif fmt == "source":
        cur_w = max(2, int(output.get("width", 1080)))
        cur_h = max(2, int(output.get("height", 1920)))
        target_short = 720 if tier == "720p" else 2160 if tier == "4k" else 1080
        scale = target_short / max(1, min(cur_w, cur_h))
        output["width"] = max(2, min(7680, int(round(cur_w * scale / 2)) * 2))
        output["height"] = max(2, min(7680, int(round(cur_h * scale / 2)) * 2))
    result["output"] = output
    return result


def export_variant_timeline(timeline: Mapping[str, Any], variant: str = "edited", *, picture_size: tuple[int, int] | None = None) -> dict[str, Any]:
    """Derive render-only framing; never modify the saved portrait revision."""
    if variant not in {"edited", "original_16_9"}:
        raise ExportError("unknown export version")
    result = deepcopy(dict(timeline))
    if variant == "edited":
        return result
    result.setdefault("output", {}).update(format="landscape_16_9", width=1920, height=1080)
    if picture_size is not None:
        width, height = picture_size
        if not (2 <= width <= 1920 and 2 <= height <= 1080 and width % 2 == 0 and height % 2 == 0):
            raise ExportError("Original picture export size is invalid")
        result["output"].update(format="source", width=width, height=height)
        result["original_frame_unpadded"] = True
    result["layout"] = "original_frame"
    result["crop"] = dict(x=.5, y=.5, zoom=1)
    result["crop_keyframes"] = []
    # X exports use one bottom-safe caption baseline, independent of portrait
    # layouts and per-scene placement. Offsetting those placements still made
    # the subtitles jump into the middle on split/story clips.
    result["captions"]["style"]["verticalPosition"] = 88.0
    # Keep scenes and their order: they also encode the user's sequence edits.
    for scene in result.get("camera_scenes") or []:
        scene.update(layout="original_frame", crop=dict(x=.5, y=.5, zoom=1), keyframes=[])
        scene.pop("slow_zoom", None)
        scene.pop("caption_position", None)
    # The optional story layout’s lower movie panel belongs to the portrait composition.
    result["overlays"] = [o for o in result.get("overlays") or [] if o.get("placement") != "story_bottom"]
    return result


def _original_frame_filter(width: int, height: int, unpadded: bool = False) -> str:
    if unpadded:
        # The output already matches display aspect (including pixel aspect).
        # Direct scaling only rounds to encoder-safe even dimensions; no crop.
        return f"scale={width}:{height},setsar=1"
    return (
        "scale=trunc(iw*sar/2)*2:ih,setsar=1,"
        f"scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2,"
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1"
    )


SUPPORTED_TEMPLATE_OUTPUT_SIZES = frozenset({
    (720, 1280), (720, 900), (720, 720), (1280, 720),
    (1080, 1920), (1080, 1350), (1080, 1080), (1920, 1080),
    (2160, 3840), (2160, 2700), (2160, 2160), (3840, 2160),
})


def _output_settings(timeline: Mapping[str, Any]) -> tuple[int, int, int]:
    output = timeline.get("output", {})
    if not isinstance(output, Mapping):
        output = {}
    width = int(output.get("width", 1080))
    height = int(output.get("height", 1920))
    fps = int(output.get("fps", 30))
    source_sized = str(output.get("format") or "") == "source" and 2 <= width <= 7680 and 2 <= height <= 7680 and width % 2 == 0 and height % 2 == 0
    if not source_sized and (width, height) not in SUPPORTED_TEMPLATE_OUTPUT_SIZES:
        raise ExportError("timeline output dimensions are not a supported template format")
    if not 24 <= fps <= 60:
        raise ExportError("timeline output frame rate is invalid")
    return width, height, fps


def caption_frame_rate(timeline: Mapping[str, Any], source_fps: float | None = None) -> float:
    """Rate of the distinct frames libass draws for this export.

    Mirrors ``build_export_command``: a non-integer conversion keeps the
    source cadence; otherwise the slower of source and output is what viewers
    see (the other frames are dropped or duplicates).
    """
    _, _, output_fps = _output_settings(timeline)
    if not source_fps or source_fps <= 0:
        return float(output_fps)
    ratio = max(float(output_fps), source_fps) / min(float(output_fps), source_fps)
    return float(source_fps) if abs(ratio - round(ratio)) > 1e-3 else float(min(output_fps, source_fps))


def build_ass_document(timeline: Mapping[str, Any], fonts_dir: Path | None = None, source_fps: float | None = None) -> str:
    style = timeline["captions"]["style"]
    output_width, output_height, _ = _output_settings(timeline)
    output_fps = caption_frame_rate(timeline, source_fps)
    # Caption controls use the 1080x1920 portrait canvas as their design unit.
    # The browser preview scales type by canvas height and strokes/shadows by
    # canvas width, so arbitrary source-sized, square and landscape exports must
    # do the same rather than reusing the raw portrait pixel values.
    width_scale = output_width / 1080
    height_scale = output_height / 1920
    font_size = max(1, int(round(float(style["fontSize"]) * height_scale)))
    css_font_size = font_size
    font_scale = caption_font_ass_scale(
        fonts_dir, str(style["fontFamily"]),
        bold=int(style.get("fontWeight", 800)) >= 600, italic=bool(style.get("italic")),
    )
    font_size = round(css_font_size * font_scale, 3)
    # CSS centres the font metrics in a 1.12em line box. ASS positions the
    # full font-height box, so compensate its extra leading for resolved faces.
    font_leading = (font_size - css_font_size * 1.12) / 2 if font_scale != 1 else 0
    # CSS text strokes are centred on the glyph edge, so only half of the
    # editor's configured stroke is visible outside the letter. ASS ``Outline``
    # extends the full value outwards. Halving it here makes the burned caption
    # match the canvas instead of producing a border twice as heavy that also
    # swallows most of a highlighted word's colour.
    outline_width = max(0.0, round(float(style.get("outlineWidth", 6)) * width_scale / 2, 3))
    margin_v = max(0, int(round(output_height * (100 - float(style["verticalPosition"])) / 100 - font_leading)))
    margin_h = max(1, int(round(output_width * .06)))
    primary = _ass_colour(str(style["color"]), "#ffffff")
    highlight = _ass_colour(str(style["highlightColor"]), "#b8ff3d")
    outline = _ass_colour(str(style["outlineColor"]), "#101319")
    shadow = _ass_colour(str(style.get("shadowColor", "#000000")), "#000000")
    bold = -1 if int(style.get("fontWeight", 800)) >= 600 else 0
    italic = -1 if style.get("italic") else 0
    underline = -1 if style.get("underline") else 0
    shadow_enabled = bool(style.get("shadowEnabled", True))
    shadow_x = max(-20.0, min(20.0, float(style.get("shadowX", 1)))) * width_scale
    shadow_y = max(-20.0, min(20.0, float(style.get("shadowY", 1)))) * height_scale
    shadow_blur = max(0.0, min(30.0, float(style.get("shadowBlur", 4)))) * width_scale
    shadow_depth = max(abs(shadow_x), abs(shadow_y), 1.0) if shadow_enabled else 0.0
    letter_spacing = -0.015 * css_font_size
    animation = str(style.get("animation", "highlight"))
    animation_duration = max(0, min(1000, int(style.get("animationDurationMs", 120))))
    animation_intensity = max(100, min(150, int(round(float(style.get("animationIntensity", 1.1)) * 100)))) / 100
    max_words_per_card = max(1, min(12, int(style.get("maxWordsPerCard", 6))))
    render_font_family = resolve_custom_font_family(fonts_dir, str(style["fontFamily"])).replace(",", " ").replace("\r", "").replace("\n", " ").strip() or "Arial"
    header = f"""[Script Info]
ScriptType: v4.00+
; Colours come directly from CSS RGB; do not apply legacy VSFilter BT.601 mangling.
YCbCr Matrix: None
PlayResX: {output_width}
PlayResY: {output_height}
ScaledBorderAndShadow: yes
; Smart wrapping keeps six-word cards inside the portrait safe margins.
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Clipzzz,{render_font_family},{font_size:g},{primary},{highlight},{outline},{shadow},{bold},{italic},{underline},0,100,100,{letter_spacing:g},0,1,{outline_width:g},{shadow_depth:g},2,{margin_h},{margin_h},{margin_v},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    clip_start = float(timeline["clip_start"])
    cuts = _relative_cuts(timeline, source_fps)
    censor_sources = [
        (float(item["start"]), float(item["end"]))
        for item in timeline.get("censor_ranges") or []
        if isinstance(item, Mapping)
    ]
    words = [
        word
        for word in group_money_captions(timeline["captions"]["words"], timeline.get("cuts") or [])
        if float(word["end"]) >= float(timeline["clip_start"]) and float(word["start"]) <= float(timeline["clip_end"])
        # Words spoken inside a removed range disappear with their audio.
        and not _in_cut((float(word["start"]) + float(word["end"])) / 2 - clip_start, cuts)
    ] if style.get("enabled", True) else []
    words.sort(key=lambda word: _timeline_output_time(timeline, float(word["start"]), cuts))
    # Trust saved/audio-aligned word times. Never guess a delay from silence.
    events: list[str] = []
    cards: list[list[Mapping[str, Any]]] = []
    card: list[Mapping[str, Any]] = []

    def emit(items: list[Mapping[str, Any]], next_card_out_start: float | None = None, next_card_source_start: float | None = None) -> None:
        if not items:
            return
        card_out_start = _timeline_output_time(timeline, float(items[0]["start"]), cuts)
        primary_override = primary + "&"
        highlight_override = highlight + "&"
        clip_start_time = float(timeline["clip_start"])
        clip_end_time = float(timeline["clip_end"])
        # Motion clocks use the centisecond times libass actually shows.
        card_motion_start = ass_centiseconds(card_out_start)
        word_out_starts = [
            ass_centiseconds(_timeline_output_time(timeline, max(clip_start_time, float(word["start"])), cuts))
            for word in items
        ]

        def motion_ms(index: int) -> float:
            if animation != "fade":
                return float(animation_duration)
            # A fade still finishes inside half the spoken word so fast speech
            # stays readable; its first frame is never blank (see fade opacity).
            word_end = min(float(items[index]["end"]), clip_end_time)
            if index + 1 < len(items):
                word_end = min(word_end, float(items[index + 1]["start"]))
            spoken = _timeline_output_time(timeline, word_end, cuts) - word_out_starts[index]
            return min(float(animation_duration), max(0., spoken * 500))

        def word_motion(index: int, at: float) -> tuple[float, float]:
            """(scale, opacity) of a revealed word, timed from its own start.

            A word finishes its entrance after the next word is spoken instead
            of snapping to rest, exactly as the preview does.
            """
            if animation == "pop":
                return caption_pop_scale(at, word_out_starts[index], animation_duration, animation_intensity, output_fps), 1.
            if animation == "fade":
                return 1., caption_fade_opacity(at, word_out_starts[index], motion_ms(index), output_fps)
            return 1., 1.

        def rendered_text(
            revealed_count: int, active_index: int | None, at: float, *,
            only: int | None = None, hide: frozenset[int] = frozenset(), fills_only: bool = False,
        ) -> str:
            pieces: list[str] = []
            # Invisible future glyphs reserve the final card width/line breaks.
            # Previously each reveal re-centred all the earlier spoken words.
            for index, word in enumerate(items):
                text = str(word["text"]).upper() if style.get("uppercase") else str(word["text"])
                word_midpoint = (float(word["start"]) + float(word["end"])) / 2
                if any(start <= word_midpoint <= end for start, end in censor_sources):
                    text = re.sub(r"[A-Za-z0-9]", "*", text)
                active = active_index is not None and index == active_index
                colour = highlight_override if active and animation != "none" else (_speaker_caption_colour(word.get("speaker")) if style.get("speakerColors") else primary_override)
                tags = r"\1c" + colour
                scale, opacity = word_motion(index, at) if index < revealed_count else (1., 0.)
                invisible = index >= revealed_count or index in hide or (only is not None and index != only)
                tags += r"\alpha&HFF&" if invisible else rf"\alpha&H{round(255 * (1 - opacity)):02X}&"
                scaled = only == index and scale != 1
                if scaled:
                    tags += rf"\fscx{scale * 100:.3f}\fscy{scale * 100:.3f}"
                if fills_only:
                    # Steady words' fills sit over a popping word's outline, as
                    # when libass draws a single line (all outlines, then fills).
                    tags += r"\bord0\shad0\blur0"
                shadow_tags = (
                    rf"{{\4c{shadow}&\xshad{shadow_x:g}\yshad{shadow_y:g}\blur{shadow_blur:g}}}"
                    if shadow_enabled and not fills_only else ""
                )
                pieces.append(shadow_tags + "{" + tags + "}" + _ass_escape(text))
                if index + 1 < len(items):
                    # A line break divides a single card into two rows. It must not
                    # terminate the card, otherwise the break lands at the end of an
                    # ASS event and the following word is rendered in a new card.
                    separator = r"\N" if word.get("lineBreakAfter") else " "
                    # The popping word's trailing space stays unscaled, so the
                    # centred line grows equally either side of that word.
                    pieces.append((r"{\fscx100\fscy100}" if scaled else "") + separator)
            return "".join(pieces)

        def motion_samples(out_start: float, out_end: float, revealed_count: int):
            """Split a span at frame midpoints while anything is animating.

            Each piece is static and sampled at the one frame that shows it, so
            the export draws the same equal steps as the preview (and Opus).
            """
            windows: list[tuple[float, float]] = []
            if animation == "slide_left":
                windows.append((card_motion_start, float(animation_duration)))
            elif animation in {"pop", "fade"}:
                windows.extend((word_out_starts[index], motion_ms(index)) for index in range(revealed_count))
            points = {out_start, out_end}
            for motion_start, duration_ms in windows:
                first_frame = caption_frame_start(motion_start, output_fps)
                for step in range(max(0, math.ceil(duration_ms * output_fps / 1000 - 1e-6))):
                    point = first_frame + (step + .5) / output_fps
                    if out_start < point < out_end:
                        points.add(point)
            ordered = sorted(points)
            for left, right in zip(ordered, ordered[1:]):
                left, right = ass_centiseconds(left), ass_centiseconds(right)
                if right > left:
                    at = caption_frame_start(left, output_fps)
                    yield left, right, at if at < right else left

        def write_events(left: float, right: float, at: float, revealed_count: int, active_index: int | None, event_margin_v: int) -> None:
            timing = f"{ass_timestamp(left)},{ass_timestamp(right)},Clipzzz,"
            margin_l = margin_r = 0
            if animation == "slide_left":
                # Move the whole card with opposite side margins: the wrap width
                # and reserved word widths stay identical while it glides left.
                offset = int(round(caption_slide_offset(at, card_motion_start, animation_duration, output_fps, output_width)))
                if offset:
                    margin_l, margin_r = margin_h + offset, max(1, margin_h - offset)
            popping = [index for index in range(revealed_count) if animation == "pop" and word_motion(index, at)[0] > 1.0005]
            if not popping:
                events.append(f"Dialogue: 0,{timing},{margin_l},{margin_r},{event_margin_v},,{rendered_text(revealed_count, active_index, at)}")
                return
            # libass reflows a line when one word is scaled, which shoved every
            # neighbour sideways during a pop. Steady words keep their own
            # layer; each popping word is drawn alone on a copy of the line
            # (neighbours invisible), where centring makes it grow evenly.
            hide = frozenset(popping)
            steady = revealed_count > len(popping)
            if steady:
                events.append(f"Dialogue: 0,{timing},{margin_l},{margin_r},{event_margin_v},,{rendered_text(revealed_count, active_index, at, hide=hide)}")
            for layer, index in enumerate(popping, start=1):
                scale = word_motion(index, at)[0]
                # A scaled line box grows upward from its bottom margin; lower it
                # by half the growth so the word scales about its centre. Each
                # word has its own layer: libass pushes same-layer overlaps apart.
                pop_margin_v = max(1, int(round((event_margin_v or margin_v) - (scale - 1) * font_size / 2)))
                events.append(f"Dialogue: {layer},{timing},{margin_l},{margin_r},{pop_margin_v},,{rendered_text(revealed_count, active_index, at, only=index)}")
            if steady:
                events.append(f"Dialogue: {len(popping) + 1},{timing},{margin_l},{margin_r},{event_margin_v},,{rendered_text(revealed_count, active_index, at, hide=hide, fills_only=True)}")

        def add_event(source_start: float, source_end: float, revealed_count: int, active_index: int | None) -> None:
            """Write an editor-equivalent card, moving it at camera boundaries.

            The browser keeps the same word card when a camera chunk changes,
            but immediately applies that chunk's subtitle position. Split the
            ASS event at those exact boundaries rather than starting a new card
            (which previously changed the exported words).
            """

            if source_end - source_start <= 0.001:
                return
            boundaries = {source_start, source_end}
            for scene in timeline.get("camera_scenes") or []:
                if not isinstance(scene, Mapping):
                    continue
                for boundary in (float(scene.get("start", source_start)), float(scene.get("end", source_end))):
                    if source_start + .001 < boundary < source_end - .001:
                        boundaries.add(boundary)
            ordered_boundaries = sorted(boundaries)
            for index in range(len(ordered_boundaries) - 1):
                piece_start = ordered_boundaries[index]
                piece_end = ordered_boundaries[index + 1]
                midpoint = (piece_start + piece_end) / 2
                card_position, scene_position_override = _caption_position_at_time(timeline, midpoint)
                event_margin_v = max(1, int(round(output_height * (100 - card_position) / 100 - font_leading))) if scene_position_override else 0
                for out_start, out_end in _source_range_output_spans(timeline, piece_start, piece_end, cuts):
                    # A source-time hold can cross into a shot moved EARLIER
                    # in playback. Never project that hold before its card was
                    # spoken: libass otherwise stacks unrelated future words.
                    out_start = max(out_start, card_out_start)
                    if next_card_out_start is not None:
                        out_end = min(out_end, next_card_out_start)
                    if out_end - out_start <= 0.001:
                        continue
                    for left, right, at in motion_samples(out_start, out_end, revealed_count):
                        write_events(left, right, at, revealed_count, active_index, event_margin_v)

        # Reveal each word at its own speech timestamp. Neutral intervals retain
        # only the words already spoken, then clear after a brief 150 ms reading tail.
        for active_index, active_word in enumerate(items):
            start = max(float(timeline["clip_start"]), float(active_word["start"]))
            next_start = float(items[active_index + 1]["start"]) if active_index + 1 < len(items) else next_card_source_start
            end = float(active_word["end"])
            active_end = min(float(timeline["clip_end"]), next_start if next_start is not None and next_start >= start else float("inf"), caption_highlight_end(end, next_start))
            gap_end = min(float(timeline["clip_end"]), caption_display_end(end, next_start if next_start is None or next_start >= start else None))
            add_event(start, active_end, active_index + 1, active_index)
            add_event(active_end, gap_end, active_index + 1, None)

    for word in words:
        if card and float(word["start"]) < float(card[-1]["start"]):
            # A reordered scene is a hard editorial seam. Never leave a
            # caption card hanging across the jump to a different source range.
            cards.append(card)
            card = []
        if card and float(word["start"]) - float(card[-1]["end"]) > CAPTION_MICRO_GAP_SECONDS + 1e-6:
            # Long silence starts a fresh phrase, so earlier words do not
            # reappear when speech resumes.
            cards.append(card)
            card = []
        card.append(word)
        if len(card) >= max_words_per_card:
            cards.append(card)
            card = []
    if card:
        cards.append(card)
    for index, items in enumerate(cards):
        next_card_out_start = None
        if index + 1 < len(cards):
            next_card_out_start = _timeline_output_time(timeline, float(cards[index + 1][0]["start"]), cuts)
        next_card_source_start = float(cards[index + 1][0]["start"]) if index + 1 < len(cards) else None
        emit(items, next_card_out_start, next_card_source_start)
    return header + "\n".join(events) + ("\n" if events else "")


def _active_brand_logo(timeline: Mapping[str, Any]) -> Mapping[str, Any] | None:
    logo = timeline.get("brand_logo")
    if not isinstance(logo, Mapping) or not bool(logo.get("enabled", True)):
        return None
    asset_str = str(logo.get("asset") or "").strip()
    if not asset_str:
        return None
    if not Path(asset_str).is_file():
        return None
    return logo


def _overlay_tail(timeline: Mapping[str, Any], cuts: list[tuple[float, float]], output_width: int, output_height: int, ass: str) -> str:
    """Chain b-roll overlays between the composed layout ([vcomp]) and captions ([vout]).

    Captions are drawn after overlays so they stay on top of b-roll. Overlay
    times are source seconds; they are remapped onto compressed output time the
    same way the ASS events are.
    """

    tag_text = str(timeline.get("tag") or "").strip()
    tag_filter = ""
    if tag_text:
        tag_spans = _source_range_output_spans(
            timeline,
            float(timeline.get("tag_start", timeline["clip_start"])),
            float(timeline.get("tag_end", timeline["clip_end"])),
            cuts,
        )
        tag_enable = "+".join(f"between(t,{out_start:.3f},{out_end:.3f})" for out_start, out_end in tag_spans) or "0"
        tag_position = timeline.get("tag_position") if isinstance(timeline.get("tag_position"), Mapping) else {}
        tag_x = min(95.0, max(0.0, float(tag_position.get("x", 3.3))))
        tag_y = min(95.0, max(0.0, float(tag_position.get("y", 13.5))))
        text_style = timeline.get("text_style") if isinstance(timeline.get("text_style"), Mapping) else {}
        font_weight = int(text_style.get("fontWeight", 900))
        italic = bool(text_style.get("italic", False))
        font_file = _drawtext_font_file(text_style.get("fontFamily", "Montserrat"), font_weight, italic)
        font_size = max(12, int(float(text_style.get("fontSize", 64)) * output_width / 1080))
        font_colour = _drawtext_colour(str(text_style.get("color", "#ffffff")), "#ffffff")
        text_width = min(output_width, max(int(output_width * .1), int(output_width * float(text_style.get("width", 75)) / 100)))
        text_align = str(text_style.get("align", "center"))
        if text_align not in {"left", "center", "right"}:
            text_align = "center"
        background = ""
        if bool(text_style.get("backgroundEnabled", False)):
            background_colour = _drawtext_colour(str(text_style.get("backgroundColor", "#000000")), "#000000")
            pad_y = max(1, int(font_size * .15))
            pad_x = max(2, int(font_size * .28))
            background = f":box=1:boxcolor={background_colour}@0.8:boxborderw={pad_y}|{pad_x}|{pad_y}|{pad_x}"
        text_outline = max(0., min(20., float(text_style.get("outlineWidth", 0)))) * output_width / 1080
        tag_filter = (
            f",drawtext=fontfile='C\\:/Windows/Fonts/{font_file}':text='" + _drawtext_escape(tag_text) + "':"
            f"fontcolor={font_colour}:fontsize={font_size}:"
            f"boxw={text_width}:text_align={text_align}:"
            f"x={int(output_width * tag_x / 100)}:y={int(output_height * tag_y / 100)}:"
            f"borderw={text_outline:.3f}:bordercolor=black:shadowcolor=black@0.7:shadowx=2:shadowy=2{background}:enable='{tag_enable}'"
        )
    text_filters = ""
    clip_start = float(timeline["clip_start"])
    for item in timeline.get("text_overlays") or []:
        text = str(item.get("text") or "").strip()
        if not text:
            continue
        spans = _source_range_output_spans(timeline, float(item["start"]), float(item["end"]), cuts)
        if not spans:
            continue
        style = item.get("style") if isinstance(item.get("style"), Mapping) else {}
        font_weight = int(style.get("fontWeight", 900))
        italic = bool(style.get("italic", False))
        font_file = _drawtext_font_file(style.get("fontFamily", "Montserrat"), font_weight, italic)
        font_size = max(12, int(float(style.get("fontSize", 64)) * output_width / 1080))
        font_colour = _drawtext_colour(str(style.get("color", "#ffffff")), "#ffffff")
        text_outline = max(0., min(20., float(style.get("outlineWidth", 0)))) * output_width / 1080
        text_width = min(output_width, max(int(output_width * .1), int(output_width * float(style.get("width", 75)) / 100)))
        text_align = str(style.get("align", "center"))
        if text_align not in {"left", "center", "right"}:
            text_align = "center"
        x = int(output_width * min(95.0, max(0.0, float(item.get("x", 12.5)))) / 100)
        y = int(output_height * min(95.0, max(0.0, float(item.get("y", 15)))) / 100)
        enable = "+".join(f"between(t,{out_start:.3f},{out_end:.3f})" for out_start, out_end in spans)
        background = ""
        if bool(style.get("backgroundEnabled", False)):
            background_colour = _drawtext_colour(str(style.get("backgroundColor", "#000000")), "#000000")
            pad_y = max(1, int(font_size * .12))
            pad_x = max(2, int(font_size * .22))
            background = f":box=1:boxcolor={background_colour}@0.8:boxborderw={pad_y}|{pad_x}|{pad_y}|{pad_x}"
        # drawtext's boxw aligns/clips text; it does NOT wrap it. Use the same
        # font advances and inner width as .preview-text-layer instead.
        lines = _wrap_overlay_text(text, Path("C:/Windows/Fonts") / font_file,
                                   font_size, max(1, text_width - font_size * .44))
        baseline_offset = 0.0
        baseline_option = ""
        try:
            face = ImageFont.truetype(str(Path("C:/Windows/Fonts") / font_file), font_size)
            ascent, descent = face.getmetrics()
            baseline_offset = font_size * .12 + (font_size * 1.08 - ascent - descent) / 2 + ascent
            baseline_option = ":y_align=baseline"
        except OSError:
            pass
        for line_index, line in enumerate(lines):
            if not line:
                continue
            line_y = y + int(round(baseline_offset + line_index * font_size * 1.08))
            text_filters += (
                f",drawtext=fontfile='C\\:/Windows/Fonts/{font_file}':text='{_drawtext_escape(line)}':"
                f"fontcolor={font_colour}:fontsize={font_size}:boxw={text_width}:text_align={text_align}:"
                f"x={x}:y={line_y}{baseline_option}:borderw={text_outline:.3f}:bordercolor=black:shadowcolor=black@0.7:shadowx=2:shadowy=2{background}:enable='{enable}'"
            )
        if bool(style.get("underline", False)):
            estimated_width = min(text_width, max(font_size, int(max(len(line) for line in text.splitlines() or [text]) * font_size * .58)))
            underline_y = min(output_height - 2, y + int(font_size * 1.08))
            text_filters += f",drawbox=x={x}:y={underline_y}:w={estimated_width}:h={max(1, font_size // 18)}:color={font_colour}:t=fill:enable='{enable}'"
    overlays = timeline.get("overlays") or []
    brand_logo = _active_brand_logo(timeline)
    if not overlays and not brand_logo:
        return f"[vcomp]{ass}{tag_filter}{text_filters}[vout]"
    stills = {".png", ".jpg", ".jpeg", ".webp"}
    pieces: list[str] = []
    current = "[vcomp]"
    for index, overlay in enumerate(overlays):
        input_index = index + 1
        if overlay.get("placement") == "story_bottom":
            # Retain source-clock offsets after deletions and scene reordering.
            start, end = float(overlay["start"]), float(overlay["end"])
            base = float(timeline["clip_start"])
            mapped = []
            for src_a, src_b, out_a, _ in _sequence_segments(timeline, cuts):
                a, b = max(start, src_a + base), min(end, src_b + base)
                if b - a > .001:
                    mapped.append((float(overlay.get("asset_start", 0)) + a - start,
                                   out_a + a - base - src_a, b - a))
            if not mapped:
                continue
            labels = [f"[storyin{index}_{j}]" for j in range(len(mapped))]
            pieces.append(f"[{input_index}:v]split={len(labels)}{''.join(labels)}")
            top = int(round(output_height * .58 / 2)) * 2
            height = output_height - top
            for j, (asset_time, output_time, length) in enumerate(mapped):
                label = f"story{index}_{j}"
                pieces.append(
                    f"{labels[j]}trim={asset_time:.6f}:{asset_time + length:.6f},"
                    f"setpts=PTS-STARTPTS+{output_time:.6f}/TB,"
                    f"scale={output_width}:{height}:force_original_aspect_ratio=increase,"
                    f"crop={output_width}:{height},setsar=1[{label}]"
                )
                pieces.append(
                    f"{current}[{label}]overlay=0:{top}:ts_sync_mode=nearest:eof_action=pass:repeatlast=0:"
                    f"enable='gte(t,{output_time:.6f})*lt(t,{output_time + length:.6f})'[{label}out]"
                )
                current = f"[{label}out]"
            continue
        spans = _source_range_output_spans(timeline, float(overlay["start"]), float(overlay["end"]), cuts)
        if not spans:
            continue
        out_start = spans[0][0]
        out_end = spans[-1][1]
        enable = "+".join(f"between(t,{span_start:.3f},{span_end:.3f})" for span_start, span_end in spans)
        placement = str(overlay.get("placement") or "fullscreen")
        if placement == "free":
            overlay_width = max(2, int(round(output_width * float(overlay.get("width", 75)) / 200)) * 2)
            fit = f"scale={overlay_width}:-2"
            if overlay.get("height") is not None:
                overlay_height = max(2, int(round(output_height * float(overlay["height"]) / 200)) * 2)
                fit = f"scale={overlay_width}:{overlay_height},setsar=1"
            overlay_x = int(round(output_width * float(overlay.get("x", 12.5)) / 100))
            overlay_y = int(round(output_height * float(overlay.get("y", 15)) / 100))
        else:
            fit = f"scale={output_width}:{output_height}:force_original_aspect_ratio=increase,crop={output_width}:{output_height}"
            overlay_x = 0
            overlay_y = 0
        suffix = "." + str(overlay["asset"]).rsplit(".", 1)[-1].lower()
        if suffix in stills:
            pieces.append(f"[{input_index}:v]{fit}[ov{index}]")
        else:
            asset_start = float(overlay.get("asset_start") or 0.0)
            asset_span = out_end - out_start
            pieces.append(
                f"[{input_index}:v]trim={asset_start:.3f}:{asset_start + asset_span:.3f},"
                f"setpts=PTS-STARTPTS+{out_start:.3f}/TB,{fit}[ov{index}]"
            )
        # Default framesync always chooses the previous B-roll frame. A common
        # AI-video cadence alternates 50/33ms (24fps on a 60Hz clock). When the
        # layer starts between output frames, that policy repeats/skips pairs,
        # reducing smooth 24fps movement to 12fps. Nearest timestamp selection
        # keeps the original cadence without interpolation or changing speed.
        sync = "" if suffix in stills else ":ts_sync_mode=nearest:eof_action=pass:repeatlast=0"
        pieces.append(
            f"{current}[ov{index}]overlay={overlay_x}:{overlay_y}{sync}:enable='{enable}'[vov{index}]"
        )
        current = f"[vov{index}]"
    if brand_logo:
        logo_input_index = len(overlays) + 1
        logo_w = max(2, int(round(output_width * max(5.0, min(80.0, float(brand_logo.get("width", 22)))) / 200)) * 2)
        logo_x_frac = max(0.0, min(1.0, float(brand_logo.get("x", 50)) / 100.0))
        logo_y_frac = max(0.0, min(1.0, float(brand_logo.get("y", 14)) / 100.0))
        logo_opacity = max(0.1, min(1.0, float(brand_logo.get("opacity", 0.95))))
        pieces.append(
            f"[{logo_input_index}:v]scale={logo_w}:-2,format=rgba,colorchannelmixer=aa={logo_opacity:.3f}[brandlogo]"
        )
        pieces.append(
            f"{current}[brandlogo]overlay=x=round(W*{logo_x_frac:.6f}-w/2):y=round(H*{logo_y_frac:.6f}-h/2)[vbrandlogo]"
        )
        current = "[vbrandlogo]"
    if not pieces:
        return f"[vcomp]{ass}{tag_filter}{text_filters}[vout]"
    return ";".join(pieces) + f";{current}{ass}{tag_filter}{text_filters}[vout]"


def _coordinate_expression(
    frames: list[Mapping[str, Any]],
    name: str,
    default: float,
    base_time: float,
) -> str:
    """Build an exact balanced per-frame camera path for FFmpeg's crop filter."""

    if not frames:
        return f"{default:.6f}"
    relative = [(max(0.0, float(frame["time"]) - base_time), float(frame[name])) for frame in frames]
    if len(relative) == 1:
        return f"{relative[0][1]:.6f}"

    def interpolation(index: int) -> str:
        time_a, value_a = relative[index]
        time_b, value_b = relative[index + 1]
        span = max(0.001, time_b - time_a)
        return f"{value_a:.6f}+({value_b - value_a:.6f})*(t-{time_a:.3f})/{span:.3f}"

    def balanced_segments(first: int, last: int) -> str:
        if first == last:
            return interpolation(first)
        middle = (first + last) // 2
        boundary = relative[middle + 1][0]
        return (
            f"if(lt(t,{boundary:.3f}),"
            f"{balanced_segments(first, middle)},"
            f"{balanced_segments(middle + 1, last)})"
        )

    first_time, first_value = relative[0]
    last_time, last_value = relative[-1]
    expression = balanced_segments(0, len(relative) - 2)
    expression = f"if(gte(t,{last_time:.3f}),{last_value:.6f},{expression})"
    expression = f"if(lte(t,{first_time:.3f}),{first_value:.6f},{expression})"
    return expression.replace(",", r"\,")


def _camera_scene_video_filter(
    timeline: Mapping[str, Any],
    scenes: list[Mapping[str, Any]],
    *,
    cut_prefix: str,
    head: str,
    cuts: list[tuple[float, float]],
    output_width: int,
    output_height: int,
    overlay_tail: str,
    source_fps: float | None = None,
) -> str:
    """Compose independently framed camera scenes, then join them without drift."""

    clip_start = float(timeline["clip_start"])
    default_layout = str(timeline["layout"])

    frame_exact = bool(source_fps and source_fps > 0)
    if frame_exact:
        # The kept stream is re-stamped to a clean 0-based n/fps grid, so a
        # chunk boundary's exact position is a KEPT-FRAME COUNT: source frames
        # before it, minus the frame at -ss and every select-dropped frame.
        origin = _frame_at_or_after(clip_start, source_fps)
        cut_frames = [
            (_frame_at_or_after(clip_start + s, source_fps), _frame_at_or_after(clip_start + e, source_fps) - 1)
            for s, e in cuts
        ]

        def kept_index(absolute_t: float) -> int:
            k = _frame_at_or_after(absolute_t, source_fps)
            dropped = sum(max(0, min(last, k - 1) - first + 1) for first, last in cut_frames)
            return max(0, k - origin - dropped)

        def kept_seconds(absolute_t: float) -> float:
            removed = 0.0
            for first, last in cut_frames:
                cut_open, cut_close = first / source_fps, (last + 1) / source_fps
                if absolute_t >= cut_close:
                    removed += cut_close - cut_open
                elif absolute_t > cut_open:
                    removed += absolute_t - cut_open
            return max(0.0, absolute_t - origin / source_fps - removed)

    prepared: list[tuple[Mapping[str, Any], float, float, list[dict[str, Any]]]] = []
    for scene in scenes:
        if frame_exact:
            out_start = kept_index(float(scene["start"])) / source_fps
            out_end = kept_index(float(scene["end"])) / source_fps
        else:
            out_start = _output_time(float(scene["start"]) - clip_start, cuts)
            out_end = _output_time(float(scene["end"]) - clip_start, cuts)
        if out_end - out_start < 0.001:
            continue
        mapped_frames = [
            {
                **frame,
                "time": (kept_seconds(float(frame["time"])) if frame_exact else _output_time(float(frame["time"]) - clip_start, cuts)) - out_start,
            }
            for frame in list(scene.get("keyframes") or [])
            if not _in_cut(float(frame["time"]) - clip_start, cuts)
        ] if scene.get("motion_enabled") is not False else []
        prepared.append((scene, out_start, out_end, mapped_frames))
    if not prepared:
        raise ExportError("camera scenes must leave some visible video")

    transition = timeline.get("transition") if isinstance(timeline.get("transition"), Mapping) else {}
    transition_style = str(transition.get("style", "none"))
    transitions_enabled = bool(transition.get("enabled", False)) and transition_style != "none" and len(prepared) > 1
    xfade_enabled = transitions_enabled and transition_style in {"cross_fade", "cross_zoom", "zoom_in"}
    transition_duration = min(0.8, max(0.1, float(transition.get("duration", 0.3))))

    parts: list[str] = []
    if len(prepared) == 1:
        inputs = [head]
    else:
        inputs = [f"[sceneinput{index}]" for index in range(len(prepared))]
        parts.append(f"{head}split={len(prepared)}{''.join(inputs)}")

    for index, ((scene, out_start, out_end, scene_frames), input_label) in enumerate(zip(prepared, inputs)):
        source_label = f"[scenesrc{index}]"
        output_label = "[vcomp]" if len(prepared) == 1 else f"[sceneout{index}]"
        composed_label = f"[sceneraw{index}]" if transitions_enabled else output_label
        slow_zoom = scene.get("slow_zoom") or {}
        slow_enabled = bool(slow_zoom.get("enabled")) and str(scene.get("layout", default_layout)) not in {"original_frame", "lotr_story"}
        unzoomed_label = composed_label
        slow_target = slow_zoom.get("target", "all")
        zoom_layout = str(scene.get("layout") or default_layout)
        available_targets = {
            "split_50_50": ("primary", "secondary"), "show_stack": ("primary", "secondary"),
            "three": ("primary", "secondary", "tertiary"),
            "four": ("primary", "secondary", "tertiary", "quaternary"),
        }.get(zoom_layout, ())
        # If a human changes the layout, a removed panel falls back to the main
        # camera (or whole picture for a single-camera layout), as in preview.
        if slow_target != "all" and slow_target not in available_targets:
            slow_target = "primary" if available_targets else "all"
        if slow_enabled and slow_target == "all":
            composed_label = f"[slowzoominput{index}]"
        xfade_fmt = ",format=yuv420p" if xfade_enabled else ""
        if source_fps and source_fps > 0:
            # trim's second-based bounds are rounded to the input timebase.
            # Even half-frame offsets can round onto the neighbouring frame
            # (notably for MP4s with a 1/30 timebase). Counts are unambiguous.
            first_frame = round(out_start * source_fps)
            end_frame = round(out_end * source_fps)
            parts.append(
                f"{input_label}trim=start_frame={first_frame}:end_frame={end_frame},"
                f"setpts=PTS-STARTPTS{xfade_fmt}{source_label}"
            )
        else:
            parts.append(f"{input_label}trim=start={out_start:.3f}:end={out_end:.3f},setpts=PTS-STARTPTS{xfade_fmt}{source_label}")
        crop = scene.get("crop") if isinstance(scene.get("crop"), Mapping) else timeline["crop"]
        x = max(0.0, min(1.0, float(crop.get("x", .5))))
        y = max(0.0, min(1.0, float(crop.get("y", .5))))
        zoom = max(1.0, min(5.0, float(crop.get("zoom", 1.0))))
        x_expression = _coordinate_expression(scene_frames, "x", x, 0.0)
        y_expression = _coordinate_expression(scene_frames, "y", y, 0.0)
        scene_layout = str(scene.get("layout") or default_layout)

        def panel_zoom(width: int, height: int, target: str) -> str:
            if not slow_enabled or slow_target != target:
                return ""
            # Frame-count based progress keeps cuts, reordered chunks and audio
            # unchanged. Apply before stacking so the other panels stay still.
            rate = source_fps or float((timeline.get("output") or {}).get("fps", 30))
            # Speed 1 spreads the zoom over the whole chunk; faster reaches
            # full zoom early and holds there (the same rule as the preview).
            progress = f"min(1,on/{rate:.9f}/{(out_end - out_start) / slow_zoom_speed(slow_zoom):.9f})"
            eased = f"({progress})*({progress})*(3-2*({progress}))"
            amount = max(1.0, min(1.6, float(slow_zoom.get("amount", 1.2))))
            target_x = max(0., min(1., float(slow_zoom.get("x", .5))))
            target_y = max(0., min(1., float(slow_zoom.get("y", .5))))
            target_x_expr, target_y_expr = f"{target_x:.6f}", f"{target_y:.6f}"
            tracking = scene.get("tracking_target") or {}
            if tracking.get("keyframes") and slow_zoom.get("follow_tracking") is not False and target in {"all", "primary"} and scene_layout in {"center", "split_50_50", "show_stack", "three", "four"}:
                source_points = tracking["keyframes"]
                def point_at(time):
                    before = source_points[0]
                    for after in source_points:
                        if after["time"] >= time:
                            fraction = max(0., min(1., (time-before["time"])/max(.001, after["time"]-before["time"])))
                            return dict(time=time, **{axis: before[axis]+(after[axis]-before[axis])*fraction for axis in ("x", "y")})
                        before = after
                    return {**before, "time": time}
                scoped_points = [point_at(float(scene["start"])), *[p for p in source_points if float(scene["start"]) < p["time"] < float(scene["end"])], point_at(float(scene["end"]))]
                target_frames = [{**point, "time": (kept_seconds(float(point["time"])) if frame_exact else _output_time(float(point["time"])-clip_start, cuts))-out_start}
                                 for point in scoped_points if not _in_cut(float(point["time"])-clip_start, cuts)]
                if not target_frames:
                    target_frames = [{**tracking["keyframes"][0], "time": 0}]
                # Project the selected source point through the SAME moving camera,
                # then use it as zoom origin. This includes residual head movement
                # when the camera is smoothing or cannot pan at a picture edge.
                pw, ph, left, top = output_width, output_height, 0., 0.
                if scene_layout == "split_50_50":
                    top_h_pz = (output_height // 2) & ~1
                    ph = top_h_pz if target == "primary" else output_height - top_h_pz
                elif scene_layout == "show_stack": top = int(round(output_height*stack_top(timeline)/2))*2; ph -= top
                elif scene_layout == "three": ph = (output_height // 3) & ~1
                elif scene_layout == "four":
                    pw = (output_width // 2) & ~1
                    ph = (output_height // 2) & ~1
                sw, sh = float(tracking["source_width"]), float(tracking["source_height"])
                factor = max(max(pw, round(pw*zoom/2)*2)/sw, max(ph, round(ph*zoom/2)*2)/sh)
                sw, sh = sw*factor, sh*factor
                tx = _coordinate_expression(target_frames, "x", .5, 0)
                ty = _coordinate_expression(target_frames, "y", .5, 0)
                target_x_expr = f"clip((({tx})*{sw:.6f}-({x_expression})*{sw-pw:.6f})/{pw:.6f},0,1)"
                target_y_expr = f"clip((({ty})*{sh:.6f}-({y_expression})*{sh-ph:.6f})/{ph:.6f},0,1)"
                if target == "all":
                    target_x_expr = f"({left:.6f}+({target_x_expr})*{pw})/{output_width}"
                    target_y_expr = f"({top:.6f}+({target_y_expr})*{ph})/{output_height}"
                target_x_expr = re.sub(r"\bt\b", f"(on/{rate:.9f})", target_x_expr)
                target_y_expr = re.sub(r"\bt\b", f"(on/{rate:.9f})", target_y_expr)
            # Avoid 8K CPU software oversampling on 4K exports while keeping 2x crispness at <=1080p.
            oversample = "scale=iw*2:ih*2," if width * height <= 1920 * 1080 else ""
            return (
                f",{oversample}zoompan=z='1+{amount - 1:.6f}*({eased})':"
                f"x='(iw-iw/zoom)*({target_x_expr})':y='(ih-ih/zoom)*({target_y_expr})':"
                f"d=1:s={width}x{height}:fps={rate:.9f},setsar=1"
            )

        if scene_layout == "original_frame":
            parts.append(f"{source_label}{_original_frame_filter(output_width, output_height, bool(timeline.get('original_frame_unpadded')))}{composed_label}")
        elif scene_layout == "split_50_50":
            top_h = (output_height // 2) & ~1
            bottom_h = output_height - top_h
            secondary = scene.get("secondary_crop") if isinstance(scene.get("secondary_crop"), Mapping) else None
            lower_x = max(0.0, min(1.0, float(secondary.get("x", 1 - x)))) if secondary else 1 - x
            lower_y = max(0.0, min(1.0, float(secondary.get("y", y)))) if secondary else y
            lower_zoom = max(1.0, min(5.0, float(secondary.get("zoom", zoom)))) if secondary else zoom
            upper_scaled_w = max(output_width, int(round(output_width * zoom / 2)) * 2)
            upper_scaled_h = max(top_h, int(round(top_h * zoom / 2)) * 2)
            lower_scaled_w = max(output_width, int(round(output_width * lower_zoom / 2)) * 2)
            lower_scaled_h = max(bottom_h, int(round(bottom_h * lower_zoom / 2)) * 2)
            parts.extend([
                f"{source_label}split[sceneupperin{index}][scenelowerin{index}]",
                f"[sceneupperin{index}]scale={upper_scaled_w}:{upper_scaled_h}:force_original_aspect_ratio=increase,"
                f"crop={output_width}:{top_h}:(in_w-out_w)*({x_expression}):(in_h-out_h)*({y_expression}){panel_zoom(output_width, top_h, 'primary')}[sceneupper{index}]",
                f"[scenelowerin{index}]scale={lower_scaled_w}:{lower_scaled_h}:force_original_aspect_ratio=increase,"
                f"crop={output_width}:{bottom_h}:(in_w-out_w)*({lower_x:.6f}):(in_h-out_h)*({lower_y:.6f}){panel_zoom(output_width, bottom_h, 'secondary')}[scenelower{index}]",
                f"[sceneupper{index}][scenelower{index}]vstack=2,"
                f"drawbox=x=0:y={top_h - 2}:w={output_width}:h=4:color=black@0.88:t=fill,setsar=1{composed_label}",
            ])
        elif scene_layout in {"three", "four"}:
            # Opus' Three/Four layouts are independent camera views of the
            # same source frame. Each lane keeps its own crop; the primary
            # lane may also follow keyframes while the others remain fixed.
            secondary = scene.get("secondary_crop") if isinstance(scene.get("secondary_crop"), Mapping) else {}
            extras = scene.get("extra_crops") if isinstance(scene.get("extra_crops"), Sequence) else []
            safe_extras = [item for item in extras if isinstance(item, Mapping)][:2]

            def lane_crop(raw: Mapping[str, Any] | None, fallback_x: float) -> tuple[float, float, float]:
                lane = raw or {}
                return (
                    max(0.0, min(1.0, float(lane.get("x", fallback_x)))),
                    max(0.0, min(1.0, float(lane.get("y", y)))),
                    max(1.0, min(5.0, float(lane.get("zoom", zoom)))),
                )

            lane_values = [
                (x, y, zoom),
                lane_crop(secondary, 1 - x),
                lane_crop(safe_extras[0] if len(safe_extras) > 0 else None, .5),
                lane_crop(safe_extras[1] if len(safe_extras) > 1 else None, .85),
            ]
            lane_count = 3 if scene_layout == "three" else 4
            if scene_layout == "three":
                lane_widths = [output_width, output_width, output_width]
                base_h = (output_height // 3) & ~1
                lane_heights = [base_h, base_h, output_height - base_h * 2]
                cell_w = output_width
            else:
                left_w = (output_width // 2) & ~1
                right_w = output_width - left_w
                top_h = (output_height // 2) & ~1
                bottom_h = output_height - top_h
                lane_widths = [left_w, right_w, left_w, right_w]
                lane_heights = [top_h, top_h, bottom_h, bottom_h]
                cell_w, base_h = left_w, top_h
            input_labels = [f"[scenegridin{index}_{lane}]" for lane in range(lane_count)]
            output_labels = [f"[scenegrid{index}_{lane}]" for lane in range(lane_count)]
            parts.append(f"{source_label}split={lane_count}{''.join(input_labels)}")
            for lane_index, (lane_x, lane_y, lane_zoom) in enumerate(lane_values[:lane_count]):
                lane_w = lane_widths[lane_index]
                lane_h = lane_heights[lane_index]
                scaled_lane_w = max(lane_w, int(round(lane_w * lane_zoom / 2)) * 2)
                scaled_lane_h = max(lane_h, int(round(lane_h * lane_zoom / 2)) * 2)
                lane_x_expression = x_expression if lane_index == 0 else f"{lane_x:.6f}"
                lane_y_expression = y_expression if lane_index == 0 else f"{lane_y:.6f}"
                parts.append(
                    f"{input_labels[lane_index]}scale={scaled_lane_w}:{scaled_lane_h}:force_original_aspect_ratio=increase,"
                    f"crop={lane_w}:{lane_h}:(in_w-out_w)*({lane_x_expression}):(in_h-out_h)*({lane_y_expression})"
                    f"{panel_zoom(lane_w, lane_h, ('primary', 'secondary', 'tertiary', 'quaternary')[lane_index])}{output_labels[lane_index]}"
                )
            if scene_layout == "three":
                parts.append(
                    f"{''.join(output_labels)}vstack=3,"
                    f"drawbox=x=0:y={base_h - 2}:w={output_width}:h=4:color=black@0.88:t=fill,"
                    f"drawbox=x=0:y={base_h * 2 - 2}:w={output_width}:h=4:color=black@0.88:t=fill,"
                    f"setsar=1{composed_label}"
                )
            else:
                parts.extend([
                    f"{output_labels[0]}{output_labels[1]}hstack=2[scenegridtop{index}]",
                    f"{output_labels[2]}{output_labels[3]}hstack=2[scenegridbottom{index}]",
                    f"[scenegridtop{index}][scenegridbottom{index}]vstack=2,"
                    f"drawbox=x={cell_w - 2}:y=0:w=4:h={output_height}:color=black@0.88:t=fill,"
                    f"drawbox=x=0:y={base_h - 2}:w={output_width}:h=4:color=black@0.88:t=fill,"
                    f"setsar=1{composed_label}",
                ])
        elif scene_layout == "show_stack":
            strip_h = int(round(output_height * stack_top(timeline) / 2)) * 2
            box_h = output_height - strip_h
            box_scaled_w = max(output_width, int(round(output_width * zoom / 2)) * 2)
            box_scaled_h = max(box_h, int(round(box_h * zoom / 2)) * 2)
            parts.extend([
                f"{source_label}split[scenestripin{index}][sceneboxin{index}]",
                f"[scenestripin{index}]scale={output_width}:{strip_h}:force_original_aspect_ratio=increase,crop={output_width}:{strip_h}:(in_w-out_w)/2:(in_h-out_h)*0.3{panel_zoom(output_width, strip_h, 'secondary')}[scenestrip{index}]",
                f"[sceneboxin{index}]scale={box_scaled_w}:{box_scaled_h}:force_original_aspect_ratio=increase,"
                f"crop={output_width}:{box_h}:(in_w-out_w)*({x_expression}):(in_h-out_h)*({y_expression}){panel_zoom(output_width, box_h, 'primary')}[scenebox{index}]",
                f"[scenestrip{index}][scenebox{index}]vstack=2,setsar=1{composed_label}",
            ])
        elif scene_layout == "background":
            fit_crop = scene.get("fit_crop") if isinstance(scene.get("fit_crop"), Mapping) else {}
            fit_x = max(0.0, min(1.0, float(fit_crop.get("x", .5))))
            fit_y = max(0.0, min(1.0, float(fit_crop.get("y", .5))))
            fit_zoom = max(1.0, min(5.0, float(fit_crop.get("zoom", 1.0))))
            background_w = max(output_width, int(round(output_width * 1.18 / 2)) * 2)
            background_h = max(output_height, int(round(output_height * 1.18 / 2)) * 2)
            # Fit is an editable foreground layer, not a fake portrait crop.
            # x/y place the fitted frame and zoom resizes it; this mirrors the
            # direct canvas handles and the layout-aware reframe dialog.
            foreground_w = max(2, int(round(output_width * .94 * fit_zoom / 2)) * 2)
            foreground_h = max(2, int(round(output_height * .75 * fit_zoom / 2)) * 2)
            parts.extend([
                f"{source_label}split[scenebgin{index}][scenefgin{index}]",
                f"[scenebgin{index}]scale={background_w}:{background_h}:force_original_aspect_ratio=increase,"
                f"crop={output_width}:{output_height},colorchannelmixer=rr=.42:gg=.42:bb=.42,eq=saturation=.85,boxblur=30:5[scenebg{index}]",
                f"[scenefgin{index}]scale={foreground_w}:{foreground_h}:force_original_aspect_ratio=decrease[scenefg{index}]",
                f"[scenebg{index}][scenefg{index}]overlay=(W-w)*{fit_x:.6f}:"
                f"(H-h)*{fit_y:.6f}:shortest=1,setsar=1{composed_label}",
            ])
        elif scene_layout == "lotr_story":
            parts.append(f"{source_label}{_story_base_filter(output_width, output_height)}{composed_label}")
        elif scene_layout == "top_bottom":
            scene_duration = out_end - out_start
            video_h = max(2, int(round(output_height * .58 / 2)) * 2)
            bg_fps = source_fps if source_fps and source_fps > 0 else float(_output_settings(timeline)[2])
            parts.extend([
                f"gradients=s={output_width}x{output_height}:r={bg_fps:.9f}:c0=0x141a22:c1=0x090c11:"
                f"x0={output_width}:y0=0:x1=0:y1={output_height}:d={scene_duration:.3f}:speed=0,format=yuv420p[scenebg{index}]",
                f"{source_label}scale={output_width}:{video_h}:force_original_aspect_ratio=increase,"
                f"crop={output_width}:{video_h}[scenefg{index}]",
                f"[scenebg{index}][scenefg{index}]overlay=0:0:shortest=1,setsar=1{composed_label}",
            ])
        else:
            scaled_w = max(output_width, int(round(output_width * zoom / 2)) * 2)
            scaled_h = max(output_height, int(round(output_height * zoom / 2)) * 2)
            parts.append(
                f"{source_label}scale={scaled_w}:{scaled_h}:force_original_aspect_ratio=increase,"
                f"crop={output_width}:{output_height}:(in_w-out_w)*({x_expression}):(in_h-out_h)*({y_expression}),setsar=1{composed_label}"
            )

        if slow_enabled and slow_target == "all":
            # Legacy whole-picture zoom; overlays are still composited later.
            parts.append(f"{composed_label}null{panel_zoom(output_width, output_height, 'all')}{unzoomed_label}")
            composed_label = unzoomed_label

        if transitions_enabled:
            scene_duration = out_end - out_start
            if xfade_enabled:
                if index < len(prepared) - 1:
                    next_dur = prepared[index + 1][2] - prepared[index + 1][1]
                    seam_dur = min(transition_duration, min(scene_duration, next_dur) / 3)
                    hold = f"tpad=stop_mode=clone:stop_duration={seam_dur:.3f}," if seam_dur >= 0.05 else ""
                else:
                    hold = ""
                parts.append(f"{composed_label}{hold}format=yuv420p,settb=AVTB,setpts=PTS-STARTPTS{output_label}")
            else:
                effect_duration = min(transition_duration, max(0.05, scene_duration / 3))
                effects: list[str] = []
                if index > 0 and transition_style in {"zoom_out", "fade_in"}:
                    effects.append(f"fade=t=in:st=0:d={effect_duration:.3f}")
                if index < len(prepared) - 1 and transition_style == "fade_out":
                    effects.append(f"fade=t=out:st={max(0.0, scene_duration - effect_duration):.3f}:d={effect_duration:.3f}")
                parts.append(f"{composed_label}{','.join(effects) if effects else 'null'}{output_label}")

    if len(prepared) > 1:
        if xfade_enabled:
            current = "[sceneout0]"
            elapsed = prepared[0][2] - prepared[0][1]
            effect_name = "fade" if transition_style == "cross_fade" else "zoomin"
            for index in range(1, len(prepared)):
                prev_duration = prepared[index - 1][2] - prepared[index - 1][1]
                next_duration = prepared[index][2] - prepared[index][1]
                seam_dur = min(transition_duration, min(prev_duration, next_duration) / 3)
                output_label = "[vcomp]" if index == len(prepared) - 1 else f"[xfade{index}]"
                if seam_dur >= 0.05:
                    parts.append(
                        f"{current}[sceneout{index}]xfade=transition={effect_name}:"
                        f"duration={seam_dur:.3f}:offset={elapsed:.3f}{output_label}"
                    )
                else:
                    parts.append(f"{current}[sceneout{index}]concat=n=2:v=1:a=0{output_label}")
                current = output_label
                elapsed += prepared[index][2] - prepared[index][1]
        else:
            parts.append(f"{''.join(f'[sceneout{index}]' for index in range(len(prepared)))}concat=n={len(prepared)}:v=1:a=0[vcomp]")
    return f"{cut_prefix}{';'.join(parts)};{overlay_tail}"


def _story_base_filter(width: int, height: int) -> str:
    """Fixed Fit panel, sharing geometry with the browser story canvas."""
    panel_h = int(round(height * .32 / 2)) * 2
    top = int(round(height * .20 / 2)) * 2
    return (
        "scale=trunc(iw*sar/2)*2:ih,setsar=1,"
        f"scale={width}:{panel_h}:force_original_aspect_ratio=decrease:force_divisible_by=2,"
        f"pad={width}:{panel_h}:(ow-iw)/2:(oh-ih)/2:color=0x08090b,"
        f"pad={width}:{height}:0:{top}:color=0x08090b,setsar=1"
    )


def build_video_filter(timeline: Mapping[str, Any], ass_path: Path, fonts_dir: Path | None = None, source_fps: float | None = None) -> str:
    crop = timeline["crop"]
    x = max(0.0, min(1.0, float(crop["x"])))
    y = max(0.0, min(1.0, float(crop["y"])))
    zoom = max(1.0, min(5.0, float(crop["zoom"])))
    output_width, output_height, _ = _output_settings(timeline)
    ass = f"ass=filename='{_filter_path(ass_path)}'"
    if fonts_dir is not None and fonts_dir.is_dir():
        ass += f":fontsdir='{_filter_path(fonts_dir)}'"
    layout = timeline["layout"]
    cuts = _relative_cuts(timeline, source_fps)
    # Removed ranges are dropped up front; setpts renumbers the surviving frames
    # so every later filter (and the remapped ASS captions) sees compressed time.
    cut_prefix = (
        f"[0:v]select={_select_keep_expression(cuts, source_fps)},setpts=N/FRAME_RATE/TB[vkept];" if cuts else ""
    )
    head = "[vkept]" if cuts else "[0:v]"
    overlay_tail = _overlay_tail(timeline, cuts, output_width, output_height, ass)
    camera_scenes = _ordered_camera_scenes(timeline)
    transition = timeline.get("transition") if isinstance(timeline.get("transition"), Mapping) else {}
    if (
        not camera_scenes
        and bool(transition.get("enabled", False))
        and str(transition.get("style", "none")) != "none"
    ):
        camera_scenes = _inferred_camera_scenes(timeline)
    if camera_scenes:
        return _camera_scene_video_filter(
            timeline,
            camera_scenes,
            cut_prefix=cut_prefix,
            head=head,
            cuts=cuts,
            output_width=output_width,
            output_height=output_height,
            overlay_tail=overlay_tail,
            source_fps=source_fps,
        )
    if layout == "original_frame":
        return f"{cut_prefix}{head}{_original_frame_filter(output_width, output_height, bool(timeline.get('original_frame_unpadded')))}[vcomp];{overlay_tail}"
    if layout == "lotr_story":
        return f"{cut_prefix}{head}{_story_base_filter(output_width, output_height)}[vcomp];{overlay_tail}"
    if layout == "background":
        # A filter input pad may have only one consumer. Always split the source
        # before feeding the blurred background and fitted foreground branches.
        background_w = max(output_width, int(round(output_width * 1.18 / 2)) * 2)
        background_h = max(output_height, int(round(output_height * 1.18 / 2)) * 2)
        fit_crop = timeline.get("fit_crop") if isinstance(timeline.get("fit_crop"), Mapping) else {}
        fit_x = max(0.0, min(1.0, float(fit_crop.get("x", .5))))
        fit_y = max(0.0, min(1.0, float(fit_crop.get("y", .5))))
        fit_zoom = max(1.0, min(5.0, float(fit_crop.get("zoom", 1.0))))
        foreground_w = max(2, int(round(output_width * .94 * fit_zoom / 2)) * 2)
        foreground_h = max(2, int(round(output_height * .75 * fit_zoom / 2)) * 2)
        split = f"{cut_prefix}{head}split[vbg][vfg];"
        return (
            f"{split}[vbg]scale={background_w}:{background_h}:force_original_aspect_ratio=increase,"
            f"crop={output_width}:{output_height},colorchannelmixer=rr=.42:gg=.42:bb=.42,eq=saturation=.85,boxblur=30:5[bg];"
            f"[vfg]scale={foreground_w}:{foreground_h}:force_original_aspect_ratio=decrease[fg];"
            f"[bg][fg]overlay=(W-w)*{fit_x:.6f}:(H-h)*{fit_y:.6f}:shortest=1,setsar=1[vcomp];{overlay_tail}"
        )
    if layout == "top_bottom":
        video_h = max(2, int(round(output_height * .58 / 2)) * 2)
        bg_fps = source_fps if source_fps and source_fps > 0 else float(_output_settings(timeline)[2])
        return (
            f"{cut_prefix}gradients=s={output_width}x{output_height}:r={bg_fps:.9f}:c0=0x141a22:c1=0x090c11:"
            f"x0={output_width}:y0=0:x1=0:y1={output_height}:speed=0,format=yuv420p[bg];"
            f"{head}scale={output_width}:{video_h}:force_original_aspect_ratio=increase,"
            f"crop={output_width}:{video_h}[fg];"
            # The generated gradient is infinite. Bound the overlay to the
            # source or FFmpeg will keep encoding background frames forever.
            f"[bg][fg]overlay=0:0:shortest=1,setsar=1[vcomp];{overlay_tail}"
        )
    scaled_w = max(output_width, int(round(output_width * zoom / 2)) * 2)
    scaled_h = max(output_height, int(round(output_height * zoom / 2)) * 2)
    keyframes_raw = sorted(timeline.get("crop_keyframes", []), key=lambda frame: float(frame["time"]))
    clip_start_time = float(timeline["clip_start"])
    # Keyframes inside removed ranges vanish; survivors move onto compressed time.
    frames = [
        {**frame, "time": _output_time(float(frame["time"]) - clip_start_time, cuts) + clip_start_time}
        for frame in keyframes_raw
        if not _in_cut(float(frame["time"]) - clip_start_time, cuts)
    ]

    x_expression = _coordinate_expression(frames, "x", x, clip_start_time)
    y_expression = _coordinate_expression(frames, "y", y, clip_start_time)
    if layout == "split_50_50":
        # A genuine equal top/bottom split made from two independent crops of
        # the same widescreen frame. ``crop.x`` frames the upper subject and
        # the lower subject mirrors it, which keeps the compact timeline
        # contract useful for the common left/right two-character shot.
        top_h = (output_height // 2) & ~1
        bottom_h = output_height - top_h
        split_scaled_w = max(output_width, int(round(output_width * zoom / 2)) * 2)
        upper_scaled_h = max(top_h, int(round(top_h * zoom / 2)) * 2)
        lower_scaled_h = max(bottom_h, int(round(bottom_h * zoom / 2)) * 2)
        lower_x_expression = f"1-({x_expression})"
        return (
            f"{cut_prefix}{head}split[vupper][vlower];"
            f"[vupper]scale={split_scaled_w}:{upper_scaled_h}:force_original_aspect_ratio=increase,"
            f"crop={output_width}:{top_h}:(in_w-out_w)*({x_expression}):(in_h-out_h)*({y_expression})[upper];"
            f"[vlower]scale={split_scaled_w}:{lower_scaled_h}:force_original_aspect_ratio=increase,"
            f"crop={output_width}:{bottom_h}:(in_w-out_w)*({lower_x_expression}):(in_h-out_h)*({y_expression})[lower];"
            f"[upper][lower]vstack=2,drawbox=x=0:y={top_h - 2}:w={output_width}:h=4:color=black@0.88:t=fill,setsar=1[vcomp];"
            f"{overlay_tail}"
        )
    if layout in {"three", "four"}:
        lane_count = 3 if layout == "three" else 4
        if layout == "three":
            lane_widths = [output_width, output_width, output_width]
            base_h = (output_height // 3) & ~1
            lane_heights = [base_h, base_h, output_height - base_h * 2]
            cell_w = output_width
        else:
            left_w = (output_width // 2) & ~1
            right_w = output_width - left_w
            top_h = (output_height // 2) & ~1
            bottom_h = output_height - top_h
            lane_widths = [left_w, right_w, left_w, right_w]
            lane_heights = [top_h, top_h, bottom_h, bottom_h]
            cell_w, base_h = left_w, top_h
        lane_x_expressions = [x_expression, f"1-({x_expression})", "0.5", "0.85"]
        lane_y_expressions = [y_expression, y_expression, y_expression, y_expression]
        inputs = [f"[vgridin{lane}]" for lane in range(lane_count)]
        outputs = [f"[vgrid{lane}]" for lane in range(lane_count)]
        filters = [f"{cut_prefix}{head}split={lane_count}{''.join(inputs)}"]
        for lane in range(lane_count):
            lane_w = lane_widths[lane]
            lane_h = lane_heights[lane]
            lane_scaled_w = max(lane_w, int(round(lane_w * zoom / 2)) * 2)
            lane_scaled_h = max(lane_h, int(round(lane_h * zoom / 2)) * 2)
            filters.append(
                f"{inputs[lane]}scale={lane_scaled_w}:{lane_scaled_h}:force_original_aspect_ratio=increase,"
                f"crop={lane_w}:{lane_h}:(in_w-out_w)*({lane_x_expressions[lane]}):"
                f"(in_h-out_h)*({lane_y_expressions[lane]}){outputs[lane]}"
            )
        if layout == "three":
            filters.append(
                f"{''.join(outputs)}vstack=3,"
                f"drawbox=x=0:y={base_h - 2}:w={output_width}:h=4:color=black@0.88:t=fill,"
                f"drawbox=x=0:y={base_h * 2 - 2}:w={output_width}:h=4:color=black@0.88:t=fill,setsar=1[vcomp]"
            )
        else:
            filters.extend([
                f"{outputs[0]}{outputs[1]}hstack=2[vgridtop]",
                f"{outputs[2]}{outputs[3]}hstack=2[vgridbottom]",
                f"[vgridtop][vgridbottom]vstack=2,"
                f"drawbox=x={cell_w - 2}:y=0:w=4:h={output_height}:color=black@0.88:t=fill,"
                f"drawbox=x=0:y={base_h - 2}:w={output_width}:h=4:color=black@0.88:t=fill,setsar=1[vcomp]",
            ])
        return f"{';'.join(filters)};{overlay_tail}"
    if layout == "show_stack":
        # Show-stack: a wide strip of the whole room on top (24% unless the
        # clip resized it), a big crop-keyframe-driven speaker box below.
        strip_h = int(round(output_height * stack_top(timeline) / 2)) * 2
        box_h = output_height - strip_h
        box_scaled_w = max(output_width, int(round(output_width * zoom / 2)) * 2)
        box_scaled_h = max(box_h, int(round(box_h * zoom / 2)) * 2)
        return (
            f"{cut_prefix}{head}split[vstrip][vbox];"
            # Cover, centred: a strip made taller than the picture fills its
            # width instead of failing to crop.
            f"[vstrip]scale={output_width}:{strip_h}:force_original_aspect_ratio=increase,"
            f"crop={output_width}:{strip_h}:(in_w-out_w)/2:(in_h-out_h)*0.3[strip];"
            f"[vbox]scale={box_scaled_w}:{box_scaled_h}:force_original_aspect_ratio=increase,"
            f"crop={output_width}:{box_h}:(in_w-out_w)*({x_expression}):(in_h-out_h)*({y_expression})[box];"
            f"[strip][box]vstack=2,setsar=1[vcomp];{overlay_tail}"
        )
    return (
        f"{cut_prefix}{head}scale={scaled_w}:{scaled_h}:force_original_aspect_ratio=increase,"
        f"crop={output_width}:{output_height}:(in_w-out_w)*({x_expression}):(in_h-out_h)*({y_expression}),setsar=1[vcomp];{overlay_tail}"
    )


def build_export_command(
    ffmpeg_path: str,
    source_path: Path,
    output_path: Path,
    ass_path: Path,
    timeline: Mapping[str, Any],
    encoder: str = "h264_nvenc",
    quality: int = 19,
    fonts_dir: Path | None = None,
    source_fps: float | None = None,
    filter_script: Path | None = None,
    audio_stream: int = 0,
    has_audio: bool = True,
) -> list[str]:
    duration = float(timeline["clip_end"]) - float(timeline["clip_start"])
    cuts = _relative_cuts(timeline, source_fps)
    _, _, output_fps = _output_settings(timeline)
    if source_fps and source_fps > 0:
        ratio = max(float(output_fps), source_fps) / min(float(output_fps), source_fps)
        if abs(ratio - round(ratio)) > 1e-3:
            # A non-integer rate conversion (25 -> 30) must duplicate frames
            # unevenly, and the doubled frame loves landing on chunk
            # boundaries - a 66ms hold that reads as the cut being off-beat.
            # The source's native cadence keeps every boundary crisp; social
            # platforms accept any of these rates.
            output_fps = source_fps
    brand_logo = _active_brand_logo(timeline)
    video_filter = build_video_filter(timeline, ass_path, fonts_dir, source_fps=source_fps)
    audio_filter = _audio_filter(
        timeline,
        cuts,
        duration,
        len(timeline.get("overlays") or []) + (1 if brand_logo else 0),
        has_audio=has_audio,
    )
    if audio_stream and audio_filter:
        # The graph builders name the source's sound as its first audio track.
        # A dubbed file keeps the wanted language on a later one (input 0 is
        # always the source; music and effects are later inputs).
        audio_filter = audio_filter.replace("[0:a:0]", f"[0:a:{int(audio_stream)}]")
    filter_complex = f"{video_filter};{audio_filter}" if audio_filter else video_filter
    command = [
        ffmpeg_path,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-seek_timestamp",
        "1",
        "-ss",
        f"{float(timeline['clip_start']):.3f}",
        "-t",
        f"{duration:.3f}",
        "-i",
        str(source_path),
    ]
    for overlay in timeline.get("overlays") or []:
        asset = _verified_local_asset(overlay["asset"], "overlay")
        command += ["-i", str(asset)]
    if brand_logo:
        command += ["-i", str(_verified_local_asset(brand_logo["asset"], "brand logo"))]
    for track in _timeline_music_tracks(timeline):
        track_asset = _verified_local_asset(track["asset"], "music")
        # Background music is a reusable bed rather than a one-shot clip.
        command += ["-stream_loop", "-1", "-i", str(track_asset)]
    voiceover = timeline.get("voiceover") if isinstance(timeline.get("voiceover"), Mapping) else None
    if voiceover:
        voiceover_asset = _verified_local_asset(voiceover["asset"], "voiceover")
        command += ["-i", str(voiceover_asset)]
    for track in timeline.get("sound_effects") or []:
        if not isinstance(track, Mapping):
            continue
        track_asset = _verified_local_asset(track["asset"], "sound effect")
        command += ["-i", str(track_asset)]
    # A clip with a hundred-plus chunks carries a filter expression per chunk;
    # inline that blows past Windows' process argument limit (WinError 206).
    # Passing the graph as a script file has no length ceiling.
    if filter_script is not None:
        filter_script.parent.mkdir(parents=True, exist_ok=True)
        filter_script.write_text(filter_complex, encoding="utf-8")
        command += ["-filter_complex_script", str(filter_script)]
    else:
        command += ["-filter_complex", filter_complex]
    command += ["-map", "[vout]"]
    if audio_filter:
        command += ["-map", "[aout]"]
    elif has_audio:
        command += ["-map", f"0:a:{int(audio_stream)}?"]
        vol = float(timeline["volume"])
        af = f"volume={vol:.6f}"
        if vol > 1.001:
            af += ",alimiter=limit=0.891:level=0:latency=1"
        command += ["-af", af]
    command += ["-c:v", encoder, "-r", f"{float(output_fps):g}"]
    if encoder == "h264_nvenc":
        # Highest-quality NVENC path that remains ordinary H.264/yuv420p for
        # broad phone and social-platform compatibility. Full-resolution
        # multipass and adaptive quantisation retain detail in faces, captions
        # and busy foliage far better than the previous speed-balanced preset.
        command += [
            "-preset", "p7", "-tune", "hq", "-rc", "vbr", "-cq", str(quality),
            "-b:v", "0", "-multipass", "fullres", "-spatial-aq", "1", "-temporal-aq", "1",
            "-rc-lookahead", "32", "-g", str(max(24, int(round(float(output_fps) * 2)))),
        ]
    else:
        command += ["-preset", "slow", "-crf", str(quality), "-g", str(max(24, int(round(float(output_fps) * 2))))]
    command += [
        "-profile:v",
        "high",
        "-pix_fmt",
        "yuv420p",
        "-colorspace",
        "bt709",
        "-color_primaries",
        "bt709",
        "-color_trc",
        "bt709",
        "-c:a",
        "aac",
        # Social platforms and ordinary laptop/phone players expect stereo.
        # Preserving a 5.1 source put most dialogue in the centre channel and
        # some players presented the finished reel as silent. Let FFmpeg
        # downmix that centre dialogue into both stereo channels explicitly.
        "-ac",
        "2",
        "-b:a",
        "320k",
        "-ar",
        "48000",
        # Source DVD/episode chapters otherwise become a long MP4 data track.
        # Windows uses that track's duration even when audio/video are short.
        "-map_chapters",
        "-1",
        "-map_metadata",
        "-1",
        "-movflags",
        "+faststart",
        str(output_path),
    ]
    return command


class ExportService:
    def __init__(self, db: Database, config: AppConfig) -> None:
        self.db = db
        self.config = config

    def export_destinations(self) -> dict[str, Any]:
        """Return the current, safe first-level folders in the export root."""

        root = self.config.output_dir.resolve()
        root.mkdir(parents=True, exist_ok=True)
        destinations = []
        for folder in sorted(root.iterdir(), key=lambda item: item.name.casefold()):
            if folder.is_symlink() or not folder.is_dir():
                continue
            resolved = folder.resolve()
            if resolved.parent != root:
                continue
            destinations.append({"id": folder.name, "name": folder.name, "path": str(resolved)})
        return {"root": str(root), "destinations": destinations}

    def resolve_export_destination(self, destination: str) -> Path:
        """Resolve one selected first-level folder without allowing path traversal."""

        name = str(destination or "").strip()
        if not name or name in {".", ".."} or Path(name).name != name or "/" in name or "\\" in name:
            raise ExportError("select a valid export folder")
        root = self.config.output_dir.resolve()
        folder = root / name
        if folder.is_symlink() or not folder.is_dir():
            raise ExportError("the selected export folder no longer exists")
        resolved = folder.resolve()
        if resolved.parent != root:
            raise ExportError("export destination must be a folder directly inside the export root")
        return resolved

    def reserve_output_path(
        self,
        candidate: Mapping[str, Any],
        source: Mapping[str, Any],
        profile: Mapping[str, Any],
        export_defaults: Mapping[str, Any] | None = None,
        destination: str | None = None,
    ) -> Path:
        source_name = safe_filename(Path(str(source["filename"])).stem, "source")
        profile_slug = safe_filename(str(profile["slug"]), "profile")
        candidate_name = safe_filename(str(candidate["title"]), str(candidate["id"]))
        candidate_id = safe_filename(str(candidate["id"]), "clip")
        values = {"profile": profile_slug, "source": source_name, "candidate": candidate_name, "candidate_id": candidate_id}
        defaults = export_defaults if isinstance(export_defaults, Mapping) else {}
        filename_pattern = str(defaults.get("filenameTemplate", defaults.get("filename_template", "{candidate}.mp4")))
        custom_output_dir = str(defaults.get("outputDir") or defaults.get("output_dir") or "").strip()
        if custom_output_dir and not destination:
            custom_root = Path(custom_output_dir).expanduser()
            if not custom_root.is_absolute():
                raise ExportError("custom export folder must be a full path on your PC")
            output_root = custom_root.resolve()
            if output_root == output_root.parent:
                raise ExportError("custom export folder cannot be a bare drive root")
        else:
            output_root = self.config.output_dir.resolve()
        try:
            rendered_filename = filename_pattern.format(**values)
            if destination:
                directory = self.resolve_export_destination(destination)
            else:
                folder_pattern = str(defaults.get("folderTemplate", defaults.get("folder_template", "{profile}/{source}")))
                rendered_folder = folder_pattern.format(**values)
                if "\\" in rendered_folder or rendered_folder.startswith("/") or ":" in rendered_folder:
                    raise ExportError("export folder template must stay inside the configured output folder")
                raw_parts = rendered_folder.split("/")
                if any(part in {"", ".", ".."} for part in raw_parts):
                    raise ExportError("export folder template contains an unsafe path segment")
                folder_parts = [safe_filename(part, "folder") for part in raw_parts]
                directory = output_root.joinpath(*folder_parts).resolve()
                if directory != output_root and output_root not in directory.parents:
                    raise ExportError("export path escaped the configured output folder")
                directory.mkdir(parents=True, exist_ok=True)
        except (KeyError, ValueError) as exc:
            raise ExportError(f"invalid export path template: {exc}") from exc
        rendered_filename = safe_filename(rendered_filename, f"{candidate_id}.mp4")
        if not rendered_filename.lower().endswith(".mp4"):
            rendered_filename += ".mp4"
        base = directory / rendered_filename
        output = base
        counter = 2
        while output.exists() or self.db.query_one("SELECT id FROM exports WHERE output_path = ?", (str(output),)):
            output = directory / f"{base.stem}-{counter}.mp4"
            counter += 1
        if output == Path(str(source["original_path"])).resolve():
            raise ExportError("export path must never collide with source media")
        if output_root not in output.parents:
            raise ExportError("export path escaped the configured output folder")
        return output

    def create_export_record(self, candidate_id: str, actor: str, draft: bool, settings: Mapping[str, Any]) -> tuple[dict[str, Any], str]:
        candidate = self.db.query_one("SELECT * FROM clip_candidates WHERE id = ?", (candidate_id,))
        if not candidate:
            raise ExportError("candidate not found")
        if actor == "agent" and not draft:
            raise ExportError("agents may queue draft exports only")
        source = self.db.query_one("SELECT * FROM sources WHERE id = ?", (candidate["source_id"],))
        profile = self.db.query_one("SELECT * FROM page_profiles WHERE id = ?", (candidate["profile_id"],))
        timeline = self.db.query_one("SELECT * FROM edit_timelines WHERE candidate_id = ?", (candidate_id,))
        if not source or not profile or not timeline:
            raise ExportError("candidate source, profile, or timeline is missing")
        export_id = f"export-{uuid4().hex}"
        job_id = f"job-{uuid4().hex}"
        variant = str(settings.get("variant") or "edited")
        resolution = str(settings.get("resolution") or "").strip().lower() or None
        picture_size = original_picture_size(source) if variant == "original_16_9" else None
        timeline_data = export_variant_timeline(json.loads(timeline["data_json"]), variant, picture_size=picture_size)
        if variant == "edited" and resolution:
            timeline_data = apply_export_resolution(timeline_data, resolution)
        width, height, fps = _output_settings(timeline_data)
        timeline_export = timeline_data.get("export", {}) if isinstance(timeline_data.get("export", {}), Mapping) else {}
        destination = str(settings.get("destination") or "").strip() or None
        if variant == "original_16_9":
            timeline_export = dict(timeline_export)
            pattern = str(timeline_export.get("filenameTemplate") or "{candidate}.mp4")
            timeline_export["filenameTemplate"] = (pattern[:-4] if pattern.lower().endswith(".mp4") else pattern) + "-x.mp4"
        requested_quality = settings.get("quality")
        quality = int(requested_quality if requested_quality is not None else timeline_export.get("quality", 19))
        template_id = str(timeline_data.get("template_id") or "").strip()
        template_name = None
        try:
            assigned_snapshot = json.loads(candidate.get("template_snapshot_json") or "null")
        except (TypeError, json.JSONDecodeError):
            assigned_snapshot = None
        if isinstance(assigned_snapshot, Mapping) and str(assigned_snapshot.get("id") or "") == template_id:
            template_name = str(assigned_snapshot.get("name") or "").strip() or None
        if template_id and not template_name:
            template_row = self.db.query_one("SELECT name FROM clip_templates WHERE id=?", (template_id,))
            if template_row:
                template_name = str(template_row.get("name") or "").strip() or None
        caption_style = timeline_data.get("captions", {}).get("style", {}) if isinstance(timeline_data.get("captions"), Mapping) else {}
        if not isinstance(caption_style, Mapping):
            caption_style = {}
        output_settings = timeline_data.get("output", {}) if isinstance(timeline_data.get("output"), Mapping) else {}
        crop_settings = timeline_data.get("crop", {}) if isinstance(timeline_data.get("crop"), Mapping) else {}
        render_style = {
            "provenance_version": 1,
            "template_id": template_id or None,
            "template_name": template_name,
            "font_family": str(caption_style.get("fontFamily") or "") or None,
            "font_size": caption_style.get("fontSize"),
            "uppercase": bool(caption_style.get("uppercase", False)),
            "primary_color": str(caption_style.get("color") or "") or None,
            "highlight_color": str(caption_style.get("highlightColor") or "") or None,
            "outline_color": str(caption_style.get("outlineColor") or "") or None,
            "outline_width": caption_style.get("outlineWidth"),
            "vertical_position": caption_style.get("verticalPosition"),
            "max_words_per_card": caption_style.get("maxWordsPerCard"),
            "animation": str(caption_style.get("animation") or "") or None,
            "animation_duration_ms": caption_style.get("animationDurationMs"),
            "animation_intensity": caption_style.get("animationIntensity"),
            "format": str(output_settings.get("format") or "") or None,
            "width": width,
            "height": height,
            "fps": fps,
            "layout": str(timeline_data.get("layout") or "") or None,
            "crop_x": crop_settings.get("x"),
            "crop_y": crop_settings.get("y"),
            "zoom": crop_settings.get("zoom"),
            "quality": quality,
            "folder_template": str(timeline_export.get("folderTemplate") or "{profile}/{source}"),
            "filename_template": str(timeline_export.get("filenameTemplate") or "{candidate}.mp4"),
        }
        render_style["fingerprint"] = hashlib.sha256(
            json.dumps(render_style, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        ).hexdigest()
        normalized_settings = {
            "variant": variant,
            **({"resolution": resolution} if resolution else {}),
            **({"original_picture_size": list(picture_size)} if picture_size else {}),
            "width": width, "height": height, "fps": fps,
            "video_codec": "h264", "audio_codec": "aac", "quality": quality,
            "destination": destination,
            "render_style": render_style,
        }
        with self.db.transaction() as connection:
            output = self.reserve_output_path(candidate, source, profile, timeline_export, destination)
            connection.execute(
                "INSERT INTO processing_jobs(id, source_id, kind, status, payload_json) VALUES (?, ?, 'export', 'queued', ?)",
                (job_id, candidate["source_id"], json.dumps({"export_id": export_id})),
            )
            connection.execute(
                "INSERT INTO exports(id, candidate_id, job_id, timeline_revision, status, is_draft, output_path, settings_json) VALUES (?, ?, ?, ?, 'queued', ?, ?, ?)",
                (export_id, candidate_id, job_id, timeline["current_revision"], int(draft), str(output), json.dumps(normalized_settings)),
            )
        record = self.db.query_one("SELECT * FROM exports WHERE id = ?", (export_id,))
        if not record:
            raise ExportError("export did not persist")
        return record, job_id

    def render(
        self,
        export_id: str,
        cancelled: Callable[[], bool] = lambda: False,
    ) -> Path:
        if cancelled():
            raise CancelledError("job cancelled")
        export = self.db.query_one("SELECT * FROM exports WHERE id = ?", (export_id,))
        if not export:
            raise ExportError("export not found")
        candidate = self.db.query_one("SELECT * FROM clip_candidates WHERE id = ?", (export["candidate_id"],))
        timeline_row = self.db.query_one("SELECT * FROM edit_timelines WHERE candidate_id = ?", (export["candidate_id"],))
        if not candidate or not timeline_row:
            raise ExportError("export candidate or timeline missing")
        revision_row = self.db.query_one(
            "SELECT data_json FROM timeline_revisions WHERE timeline_id = ? AND revision = ?",
            (timeline_row["id"], export["timeline_revision"]),
        )
        if not revision_row:
            raise ExportError("export timeline revision is missing")
        source = self.db.query_one("SELECT * FROM sources WHERE id = ?", (candidate["source_id"],))
        if not source:
            raise ExportError("export source missing")
        # Revalidate the immutable source contract for every export. Size and
        # mtime catch ordinary replacements cheaply; hashing also detects a
        # same-size replacement whose timestamp was preserved deliberately or by
        # a copy tool. Reading a whole episode to hash it takes 6-90 s from the
        # library disk, so it runs beside the render instead of in front of it:
        # the finished file is only published once the hash has matched.
        check = _SourceCheck(source, cancelled)
        try:
            check.raise_if_failed(wait=0.25)  # a changed size or date stops here, before any rendering
            return self._render_verified(export, source, revision_row, check, cancelled)
        finally:
            check.abandon()

    def _render_verified(self, export: Mapping[str, Any], source: Mapping[str, Any], revision_row: Mapping[str, Any],
                         check: "_SourceCheck", cancelled: Callable[[], bool]) -> Path:
        export_id = str(export["id"])
        source_path = Path(str(source["original_path"]))
        # Render the immutable revision captured when the export was queued.
        # Continued editing must not change the meaning of an in-flight export.
        timeline = json.loads(revision_row["data_json"])
        settings = json.loads(export["settings_json"])
        # Older queued exports retain their promised padded 16:9 dimensions.
        # New jobs freeze picture size at queue time, not from later source edits.
        picture_size = tuple(settings["original_picture_size"]) if settings.get("original_picture_size") else None
        variant_val = str(settings.get("variant") or "edited")
        timeline = export_variant_timeline(timeline, variant_val, picture_size=picture_size)
        if variant_val == "edited" and settings.get("resolution"):
            timeline = apply_export_resolution(timeline, str(settings["resolution"]))
        expected_width = int(settings.get("width", 1080))
        expected_height = int(settings.get("height", 1920))
        output = Path(export["output_path"])
        output.parent.mkdir(parents=True, exist_ok=True)
        if output.exists():
            # A process may have exited after atomic rename but before committing
            # job completion. Validate and adopt that durable render on retry.
            existing_probe = probe_media(output, self.config.ffprobe_path, cancelled)
            existing_video = next(
                (stream for stream in existing_probe.get("streams", []) if stream.get("codec_type") == "video"), None
            )
            if (
                existing_video
                and int(existing_video.get("width", 0)) == expected_width
                and int(existing_video.get("height", 0)) == expected_height
                and existing_video.get("codec_name") == "h264"
            ):
                verify_unchanged(check.finish(), stat_fingerprint(source_path, source["sha256"]))
                return output
            raise ExportError("reserved export path already contains an invalid file")
        timeline = self.auto_levelled(source, source_path, timeline)
        # Rendered beside its final name and moved there only after the source
        # is proven to be the imported file, so an unverified clip never
        # appears in the finished-clips folder.
        holding = output.with_name(f".{output.stem}-{uuid4().hex}.unverified{output.suffix}")
        try:
            self.render_timeline(
                source,
                source_path,
                timeline,
                holding,
                quality=int(settings["quality"]),
                expected_width=expected_width,
                expected_height=expected_height,
                work_key=export_id,
                cancelled=cancelled,
            )
            verify_unchanged(check.finish(), stat_fingerprint(source_path, source["sha256"]))
            if holding.exists():
                os.replace(holding, output)
        finally:
            holding.unlink(missing_ok=True)
        return output

    def auto_levelled(self, source: Mapping[str, Any], source_path: Path, timeline: Mapping[str, Any]) -> Mapping[str, Any]:
        """The timeline to render, with the clip's sound brought to social loudness.

        Episodes are mixed anywhere from about -13 to -26 LUFS, so untouched
        clips came out at whatever their episode happened to be. A clip whose
        sound the user (or a montage build) has already shaped - it has
        audio_levels, or a volume other than 1 - is rendered exactly as saved.
        The level is applied to this render only; the saved timeline is not
        changed. Measuring must never fail an export: on any problem the clip
        renders as it always did.
        """

        from . import audio_levels

        if not getattr(self.config, "auto_level_exports", True):
            return timeline
        try:
            untouched = not timeline.get("audio_levels") and abs(float(timeline.get("volume", 1.0)) - 1.0) < 1e-6
            start, end = float(timeline["clip_start"]), float(timeline["clip_end"])
        except (KeyError, TypeError, ValueError):
            return timeline
        if not untouched or end - start < audio_levels.MIN_MEASURABLE_SECONDS:
            return timeline
        try:
            ffmpeg = shutil.which(self.config.ffmpeg_path) or str(self.config.ffmpeg_path)
            measurement = audio_levels.measure_range(ffmpeg, source_path, start, end, audio_stream=audio_stream_index(source))
            levels = audio_levels.suggest_levels([measurement])["audio_levels"]
        except (audio_levels.AudioLevelError, OSError, ValueError):
            return timeline
        if not levels:
            return timeline
        # One level over the whole clip, kept exactly inside it.
        return {**timeline, "audio_levels": [{"id": "level-export", "start": start, "end": end, "gain": levels[0]["gain"]}]}

    def encoder_order(self) -> tuple[str, str]:
        """Preferred and fallback H.264 encoders, honouring the configured choice."""

        preferred = self.config.export_encoder if self.config.export_encoder in {"h264_nvenc", "libx264"} else "h264_nvenc"
        fallback = "libx264" if preferred != "libx264" else "h264_nvenc"
        return preferred, fallback

    def render_timeline(
        self,
        source: Mapping[str, Any],
        source_path: Path,
        timeline: Mapping[str, Any],
        output: Path,
        *,
        quality: int,
        expected_width: int,
        expected_height: int,
        work_key: str,
        cancelled: Callable[[], bool] = lambda: False,
    ) -> Path:
        """Render one validated timeline from ``source_path`` to ``output``.

        This is the single FFmpeg pass shared by ordinary exports and montage
        segments: captions are burned from a generated ASS document, the
        preferred encoder is tried first, and the finished file is published
        atomically only after its dimensions are verified.
        """

        output.parent.mkdir(parents=True, exist_ok=True)
        temporary = output.with_name(f".{output.stem}-{uuid4().hex}.partial.mp4")
        ass_path = self.config.cache_dir / str(source["id"]) / "exports" / f"{safe_filename(work_key, 'render')}.ass"
        ass_path.parent.mkdir(parents=True, exist_ok=True)
        fonts_dir = self.config.data_dir / "custom-fonts"
        fps_num = int(source.get("fps_num") or 0)
        fps_den = int(source.get("fps_den") or 1)
        source_fps = fps_num / fps_den if fps_num > 0 and fps_den > 0 else None
        ass_path.write_text(build_ass_document(timeline, fonts_dir, source_fps=source_fps), encoding="utf-8-sig")
        filter_script = ass_path.with_suffix(".filter")
        try:
            preferred_encoder, fallback_encoder = self.encoder_order()
            track = audio_stream_index(source)
            has_audio = "audio_codec" not in source or bool(source.get("audio_codec"))
            errors: list[str] = []
            for encoder in (preferred_encoder, fallback_encoder):
                command = build_export_command(
                    self.config.ffmpeg_path, source_path, temporary, ass_path, timeline,
                    encoder, quality, fonts_dir, source_fps=source_fps,
                    filter_script=filter_script, audio_stream=track, has_audio=has_audio,
                )
                result = run_cancellable(command, cancelled, timeout=1800)
                if result.returncode == 0:
                    break
                errors.append(result.stderr[-2000:])
                temporary.unlink(missing_ok=True)
            else:
                raise ExportError("FFmpeg export failed: " + " | ".join(errors))
            probe = probe_media(temporary, self.config.ffprobe_path, cancelled)
            video = next((stream for stream in probe.get("streams", []) if stream.get("codec_type") == "video"), None)
            if not video or int(video.get("width", 0)) != expected_width or int(video.get("height", 0)) != expected_height:
                raise ExportError(f"render verification failed: output is not {expected_width}x{expected_height} video")
            if any(stream.get("codec_type") not in {"video", "audio"} for stream in probe.get("streams", [])):
                raise ExportError("render verification failed: unexpected extra track could give this clip the wrong duration")
            if output.exists():
                raise ExportError("refusing to overwrite an existing export")
            if cancelled():
                raise CancelledError("job cancelled")
            os.replace(temporary, output)
        finally:
            temporary.unlink(missing_ok=True)
            ass_path.unlink(missing_ok=True)
            filter_script.unlink(missing_ok=True)
        return output
