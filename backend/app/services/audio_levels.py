from __future__ import annotations

import math
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence


ANALYZER_VERSION = "ebur128-levels-v1"
# Social platforms play speech back at roughly this loudness.
DEFAULT_TARGET_LUFS = -14.0
MIN_TARGET_LUFS = -24.0
MAX_TARGET_LUFS = -9.0
# Below this a part is room tone, not speech: boosting it only adds hiss.
SILENCE_LUFS = -50.0
MIN_MEASURABLE_SECONDS = 0.4
MAX_RANGES = 60
MAX_GAIN = 4.0
MIN_GAIN = 0.06
# The export limiter holds peaks at -1 dBFS; let it absorb at most this much.
LIMITER_REACH_DB = 6.0
PEAK_CEILING_DB = -1.0
# One very quiet part may pull the shared target down this far, no further.
MAX_TARGET_DROP_DB = 6.0
# Smaller corrections are inaudible and would only clutter the editor.
IGNORE_BELOW_DB = 0.5

_INTEGRATED = re.compile(r"\bI:\s+(-?inf|nan|-?\d+(?:\.\d+)?)\s+LUFS")
_PEAK = re.compile(r"\bPeak:\s+(-?inf|nan|-?\d+(?:\.\d+)?)\s+dBFS")


class AudioLevelError(RuntimeError):
    pass


def _finite(text: Optional[str]) -> Optional[float]:
    if text is None:
        return None
    try:
        value = float(text)
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def parse_loudness(report: str) -> tuple[Optional[float], Optional[float]]:
    """Integrated loudness (LUFS) and true peak (dBFS) from ffmpeg's ebur128 summary."""

    summary = report[report.rfind("Summary:"):] if "Summary:" in report else report
    integrated = _INTEGRATED.findall(summary)
    peaks = _PEAK.findall(summary)
    loudness = _finite(integrated[-1]) if integrated else None
    # Multi-channel summaries print one peak; keep the loudest if several appear.
    peak_values = [value for value in (_finite(item) for item in peaks) if value is not None]
    return loudness, (max(peak_values) if peak_values else None)


def measure_range(ffmpeg_path: str, media_path: Path, start: float, end: float, timeout: float = 120.0, audio_stream: int = 0) -> dict[str, Any]:
    """Measure one source range without writing anything."""

    duration = max(0.0, float(end) - float(start))
    measurement: dict[str, Any] = {"start": round(float(start), 3), "end": round(float(end), 3), "loudness": None, "peak": None}
    if duration < MIN_MEASURABLE_SECONDS:
        return measurement
    command = [
        ffmpeg_path, "-hide_banner", "-nostats", "-nostdin",
        "-ss", f"{float(start):.3f}", "-t", f"{duration:.3f}", "-i", str(media_path),
        "-map", f"0:a:{int(audio_stream)}", "-vn", "-sn", "-dn",
        "-af", "ebur128=peak=true:framelog=quiet", "-f", "null", "-",
    ]
    try:
        completed = subprocess.run(
            command, shell=False, stdin=subprocess.DEVNULL, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout, check=False,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise AudioLevelError(f"could not measure the clip's sound: {exc}") from exc
    if completed.returncode != 0:
        if "matches no streams" in (completed.stderr or ""):
            raise AudioLevelError("this clip has no sound to measure")
        detail = (completed.stderr or "").strip().splitlines()[-1:] or ["ffmpeg failed"]
        raise AudioLevelError(f"could not measure the clip's sound: {detail[0]}")
    loudness, peak = parse_loudness(completed.stderr or "")
    if loudness is not None and loudness > -70.0:
        measurement["loudness"] = round(loudness, 1)
    if peak is not None:
        measurement["peak"] = round(peak, 1)
    return measurement


def measure_ranges(ffmpeg_path: str, media_path: Path, ranges: Sequence[tuple[float, float]], audio_stream: int = 0) -> list[dict[str, Any]]:
    if not ranges:
        return []
    with ThreadPoolExecutor(max_workers=min(4, len(ranges))) as pool:
        return list(pool.map(lambda item: measure_range(ffmpeg_path, media_path, item[0], item[1], audio_stream=audio_stream), ranges))


def normalize_ranges(raw: Any, clip_start: float, clip_end: float) -> list[tuple[float, float]]:
    """Validate caller-chosen measurement ranges against the clip."""

    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        raise AudioLevelError("ranges must be an array of {start, end}")
    if len(raw) > MAX_RANGES:
        raise AudioLevelError(f"at most {MAX_RANGES} ranges can be measured at once")
    ranges: list[tuple[float, float]] = []
    for item in raw:
        if not isinstance(item, Mapping):
            raise AudioLevelError("each range must be an object with start and end")
        try:
            start, end = float(item["start"]), float(item["end"])
        except (KeyError, TypeError, ValueError) as exc:
            raise AudioLevelError("each range needs numeric start and end seconds") from exc
        if not (math.isfinite(start) and math.isfinite(end)):
            raise AudioLevelError("range times must be finite")
        start, end = max(clip_start, start), min(clip_end, end)
        if end - start < MIN_MEASURABLE_SECONDS:
            raise AudioLevelError(f"each range must cover at least {MIN_MEASURABLE_SECONDS} seconds inside the clip")
        ranges.append((start, end))
    ranges.sort()
    for previous, current in zip(ranges, ranges[1:]):
        if current[0] < previous[1] - .002:
            raise AudioLevelError("ranges must not overlap")
    return ranges


def default_ranges(clip_start: float, clip_end: float, pieces: Sequence[Mapping[str, Any]] = ()) -> list[dict[str, Any]]:
    """What to level by default: each montage part, otherwise the whole clip."""

    groups: list[dict[str, Any]] = []
    for piece in pieces:
        start = max(clip_start, float(piece.get("start") or 0.0))
        end = min(clip_end, float(piece.get("end") or 0.0))
        if end - start <= 0:
            continue
        source_id = str(piece.get("source_id") or "")
        if groups and source_id and groups[-1]["source_id"] == source_id and abs(groups[-1]["end"] - start) < .01:
            # Neighbouring stretches of one episode share its mix: level them
            # together so a moment never changes loudness part-way through.
            groups[-1]["end"] = end
            continue
        groups.append({"start": start, "end": end, "label": str(piece.get("title") or f"Part {len(groups) + 1}"), "source_id": source_id})
    groups = [
        {"start": group["start"], "end": group["end"], "label": group["label"]}
        for group in groups if group["end"] - group["start"] >= MIN_MEASURABLE_SECONDS
    ]
    if len(groups) >= 2:
        return groups
    return [{"start": clip_start, "end": clip_end, "label": "Whole clip"}]


def suggest_levels(
    measurements: Sequence[Mapping[str, Any]],
    *,
    clip_volume: float = 1.0,
    target_lufs: float = DEFAULT_TARGET_LUFS,
) -> dict[str, Any]:
    """Turn per-part loudness into matching gains.

    Every audible part is moved to one shared loudness. A part that cannot be
    raised that far without distorting may pull the shared target down a
    little so the parts still match; beyond that it is raised as far as is
    safe and reported as still quieter.
    """

    requested = max(MIN_TARGET_LUFS, min(MAX_TARGET_LUFS, float(target_lufs)))
    if clip_volume <= 0:
        raise AudioLevelError("the clip's sound is muted; unmute it before matching levels")
    volume_db = 20 * math.log10(clip_volume)
    max_gain_db = 20 * math.log10(MAX_GAIN)
    min_gain_db = 20 * math.log10(MIN_GAIN)

    audible: list[tuple[int, float, float]] = []  # index, loudness, most this part may be raised
    for index, item in enumerate(measurements):
        loudness = item.get("loudness")
        if loudness is None or float(loudness) <= SILENCE_LUFS:
            continue
        peak = item.get("peak")
        ceiling = max_gain_db
        if peak is not None:
            ceiling = min(ceiling, PEAK_CEILING_DB + LIMITER_REACH_DB - float(peak) - volume_db)
        audible.append((index, float(loudness), ceiling))

    target = requested
    if audible:
        reachable = min(loudness + volume_db + ceiling for _index, loudness, ceiling in audible)
        target = min(requested, max(requested - MAX_TARGET_DROP_DB, reachable))

    described: list[dict[str, Any]] = []
    levels: list[dict[str, Any]] = []
    by_index = {index: (loudness, ceiling) for index, loudness, ceiling in audible}
    for index, item in enumerate(measurements):
        entry: dict[str, Any] = {
            "index": index,
            "label": str(item.get("label") or f"Part {index + 1}"),
            "start": round(float(item["start"]), 3),
            "end": round(float(item["end"]), 3),
            "loudness": item.get("loudness"),
            "peak": item.get("peak"),
            "gain": 1.0,
            "gain_db": 0.0,
            "note": "",
        }
        if index not in by_index:
            entry["note"] = "too quiet to measure; left unchanged"
            described.append(entry)
            continue
        loudness, ceiling = by_index[index]
        wanted = target - loudness - volume_db
        gain_db = max(min_gain_db, min(ceiling, wanted))
        if wanted - gain_db > IGNORE_BELOW_DB:
            entry["note"] = "raised as far as is safe; still a little quieter than the others"
        if abs(gain_db) >= IGNORE_BELOW_DB:
            gain = round(max(MIN_GAIN, min(MAX_GAIN, 10 ** (gain_db / 20))), 3)
            entry["gain"] = gain
            entry["gain_db"] = round(gain_db, 1)
            levels.append({"id": f"level-auto-{index}", "start": entry["start"], "end": entry["end"], "gain": gain})
        described.append(entry)

    if not audible:
        summary = "No audible sound was found to match."
    elif not levels:
        summary = "Levels already match; nothing to change."
    else:
        changed = len(levels)
        summary = f"Matched {changed} part{'s' if changed != 1 else ''} to {target:.0f} LUFS."
    return {
        "analyzer_version": ANALYZER_VERSION,
        "target_lufs": round(target, 1),
        "requested_target_lufs": round(requested, 1),
        "audio_levels": levels,
        "parts": described,
        "summary": summary,
    }
