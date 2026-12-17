from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from string import Formatter
from typing import Any, Mapping, Sequence


VALID_LAYOUTS = {"center", "background", "top_bottom", "lotr_story", "show_stack", "split_50_50", "three", "four"}

# The stacked layout stacks the whole picture in a strip above the speaker. The
# strip's share of the frame height is adjustable per clip; 0.24 is the look
# every clip had before it could be changed, so a clip that never set it is
# unchanged.
STACK_TOP_DEFAULT = 0.24
STACK_TOP_MIN, STACK_TOP_MAX = 0.12, 0.45
# A slow zoom spreads over its whole chunk at speed 1. Faster reaches full zoom
# early and holds; slower is still moving, and short of full zoom, at the cut.
SLOW_ZOOM_SPEED_MIN, SLOW_ZOOM_SPEED_MAX = 0.25, 4.0


def stack_top(timeline: Mapping[str, Any]) -> float:
    """The top strip's share of the frame height in the stacked layout."""
    try:
        value = float(timeline.get("stack_top", STACK_TOP_DEFAULT))
    except (TypeError, ValueError):
        return STACK_TOP_DEFAULT
    return max(STACK_TOP_MIN, min(STACK_TOP_MAX, value)) if math.isfinite(value) else STACK_TOP_DEFAULT


def slow_zoom_speed(slow_zoom: Mapping[str, Any]) -> float:
    try:
        value = float(slow_zoom.get("speed", 1.0))
    except (TypeError, ValueError):
        return 1.0
    return max(SLOW_ZOOM_SPEED_MIN, min(SLOW_ZOOM_SPEED_MAX, value)) if math.isfinite(value) else 1.0
VALID_CANDIDATE_STATUSES = {"new", "reviewing", "approved", "rejected", "exported"}
EXPORT_PLACEHOLDERS = {"profile", "source", "candidate", "candidate_id"}


class ValidationError(ValueError):
    pass


def _export_pattern(value: Any, name: str, default: str, *, folder: bool) -> str:
    result = " ".join(str(value if value is not None else default).split()).strip()
    maximum = 240 if folder else 160
    if not result or len(result) > maximum:
        raise ValidationError(f"{name} must be between 1 and {maximum} characters")
    if "\\" in result or (not folder and "/" in result):
        raise ValidationError(f"{name} contains an invalid path separator")
    if folder and (result.startswith("/") or ":" in result or any(part in {"", ".", ".."} for part in result.split("/"))):
        raise ValidationError(f"{name} must stay inside the Clipzzz output directory")
    try:
        parsed = list(Formatter().parse(result))
    except ValueError as exc:
        raise ValidationError(f"{name} contains unmatched braces") from exc
    for _literal, field_name, format_spec, conversion in parsed:
        if field_name is not None and field_name not in EXPORT_PLACEHOLDERS:
            raise ValidationError(f"{name} contains unsupported placeholder {{{field_name}}}")
        if field_name is not None and (format_spec or conversion):
            raise ValidationError(f"{name} does not support formatting modifiers")
    if not folder and not result.lower().endswith(".mp4"):
        result += ".mp4"
    return result


def seconds_to_ms(value: float | int | str | Decimal) -> int:
    try:
        decimal = Decimal(str(value))
    except Exception as exc:
        raise ValidationError("time must be numeric") from exc
    if not decimal.is_finite() or decimal < 0:
        raise ValidationError("time must be finite and non-negative")
    return int((decimal * 1000).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def ms_to_seconds(value: int) -> float:
    if value < 0:
        raise ValidationError("milliseconds must be non-negative")
    return value / 1000.0


def ass_timestamp(seconds: float) -> str:
    total_cs = max(0, int(Decimal(str(seconds * 100)).quantize(Decimal("1"), rounding=ROUND_HALF_UP)))
    hours, remainder = divmod(total_cs, 360000)
    minutes, remainder = divmod(remainder, 6000)
    whole_seconds, centiseconds = divmod(remainder, 100)
    return f"{hours}:{minutes:02d}:{whole_seconds:02d}.{centiseconds:02d}"


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _number(value: Any, path: str) -> float:
    if isinstance(value, bool):
        raise ValidationError(f"{path} must be numeric")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValidationError(f"{path} must be numeric") from exc
    if not math.isfinite(number):
        raise ValidationError(f"{path} must be finite")
    return number


def _crop(value: Any, path: str) -> dict[str, float]:
    if not isinstance(value, Mapping):
        raise ValidationError(f"{path} must be an object")
    x = _number(value.get("x"), f"{path}.x")
    y = _number(value.get("y"), f"{path}.y")
    zoom = _number(value.get("zoom"), f"{path}.zoom")
    if not (0 <= x <= 1 and 0 <= y <= 1):
        raise ValidationError(f"{path} x/y must be between 0 and 1")
    if not (1 <= zoom <= 5):
        raise ValidationError(f"{path}.zoom must be between 1 and 5")
    return {"x": x, "y": y, "zoom": zoom}


def _validate_local_media_asset(asset: str, label: str) -> str:
    """Reject UNC network shares, URL schemes, control chars, and traversal segments."""
    if not asset:
        raise ValidationError(f"{label} is required")
    if any(ord(ch) < 32 for ch in asset):
        raise ValidationError(f"{label} contains invalid control characters")
    if asset.startswith(("\\\\", "//")):
        raise ValidationError(f"{label} must be a local file path, not a network share")
    if "://" in asset:
        raise ValidationError(f"{label} must be a local file path, not a URL")
    parts = [part for part in re.split(r"[\\/]+", asset) if part]
    if ".." in parts:
        raise ValidationError(f"{label} must not contain parent-directory traversal")
    return asset


def _music_track(value: Any, path: str, clip_start: float, clip_end: float, *, track_id: str | None = None) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise ValidationError(f"{path} must be an object")
    asset = _validate_local_media_asset(str(value.get("asset", "")).strip(), f"{path}.asset")
    suffix = ("." + asset.rsplit(".", 1)[-1].lower()) if "." in asset else ""
    if suffix not in {".mp3", ".wav", ".m4a", ".aac"}:
        raise ValidationError(f"{path}.asset must be an MP3, WAV, M4A, or AAC file")
    start = _number(value.get("start", clip_start), f"{path}.start")
    end = _number(value.get("end", clip_end), f"{path}.end")
    asset_start = _number(value.get("asset_start", 0), f"{path}.asset_start")
    # Match Opus' quiet default so newly-added music supports speech instead of
    # immediately competing with it.
    volume = _number(value.get("volume", 0.15), f"{path}.volume")
    fade_in = _number(value.get("fade_in", 0), f"{path}.fade_in")
    fade_out = _number(value.get("fade_out", 0), f"{path}.fade_out")
    ducking = _number(value.get("ducking", 0), f"{path}.ducking")
    if start < clip_start - 0.001 or end > clip_end + 0.001 or end - start < 0.2:
        raise ValidationError(f"{path} must cover at least 0.2 seconds inside the clip")
    if asset_start < 0:
        raise ValidationError(f"{path}.asset_start cannot be negative")
    if not (0 <= volume <= 1):
        raise ValidationError(f"{path}.volume must be between 0 and 1")
    if not (0 <= fade_in <= 5) or not (0 <= fade_out <= 5):
        raise ValidationError(f"{path} fades must be between 0 and 5 seconds")
    if not (0 <= ducking <= 1):
        raise ValidationError(f"{path}.ducking must be between 0 and 1")
    result = {
        "asset": asset[:1000],
        "name": str(value.get("name") or asset.rsplit("/", 1)[-1].rsplit("\\", 1)[-1])[:200],
        "start": max(clip_start, start),
        "end": min(clip_end, end),
        "asset_start": asset_start,
        "volume": volume,
        "fade_in": fade_in,
        "fade_out": fade_out,
        "ducking": ducking,
    }
    if track_id is not None:
        result["id"] = track_id[:200]
    return result


def _text_overlay_style(value: Any, path: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise ValidationError(f"{path} must be an object")
    outline_width = _number(value.get("outlineWidth", 0), f"{path}.outlineWidth")
    if not 0 <= outline_width <= 20:
        raise ValidationError("text outline width must be between 0 and 20")
    font_size = _number(value.get("fontSize", 64), f"{path}.fontSize")
    font_weight = int(_number(value.get("fontWeight", 900), f"{path}.fontWeight"))
    radius = _number(value.get("borderRadius", 10), f"{path}.borderRadius")
    width = _number(value.get("width", 75), f"{path}.width")
    align = str(value.get("align", "center"))
    if not (12 <= font_size <= 180):
        raise ValidationError("text font size must be between 12 and 180")
    if not (100 <= font_weight <= 900):
        raise ValidationError("text font weight must be between 100 and 900")
    if not (0 <= radius <= 50):
        raise ValidationError("text background radius must be between 0 and 50")
    if not (10 <= width <= 100):
        raise ValidationError("text width must be between 10 and 100 percent")
    if align not in {"left", "center", "right"}:
        raise ValidationError("text alignment must be left, center, or right")
    return {
        "fontFamily": str(value.get("fontFamily", "Montserrat"))[:100],
        "fontSize": font_size,
        "outlineWidth": outline_width,
        "fontWeight": font_weight,
        "italic": bool(value.get("italic", False)),
        "underline": bool(value.get("underline", False)),
        "color": str(value.get("color", "#ffffff"))[:20],
        "backgroundColor": str(value.get("backgroundColor", "#000000"))[:20],
        "backgroundEnabled": bool(value.get("backgroundEnabled", False)),
        "borderRadius": radius,
        "width": width,
        "align": align,
    }



def _validate_caption_words(words_raw: Any) -> list[dict[str, Any]]:
    if not isinstance(words_raw, Sequence) or isinstance(words_raw, (str, bytes)):
        raise ValidationError("captions.words must be an array")
    words: list[dict[str, Any]] = []
    seen_word_ids: set[str] = set()
    for index, item in enumerate(words_raw):
        if not isinstance(item, Mapping):
            raise ValidationError(f"captions.words[{index}] must be an object")
        word_id = str(item.get("id") or "")
        if not word_id or word_id in seen_word_ids:
            raise ValidationError("caption word ids must be present and unique")
        seen_word_ids.add(word_id)
        word_start = _number(item.get("start"), f"captions.words[{index}].start")
        word_end = _number(item.get("end"), f"captions.words[{index}].end")
        if word_start < 0 or word_end < word_start:
            raise ValidationError("caption word timings are invalid")
        text = str(item.get("text", "")).strip()
        original = str(item.get("originalText", text)).strip()
        if not text:
            raise ValidationError("caption text cannot be empty")
        word: dict[str, Any] = {
            "id": word_id,
            "text": text,
            "originalText": original,
            "start": word_start,
            "end": word_end,
            "lineBreakAfter": bool(item.get("lineBreakAfter", False)),
        }
        if item.get("confidence") is not None:
            word["confidence"] = _number(item["confidence"], f"captions.words[{index}].confidence")
        if item.get("speaker"):
            word["speaker"] = str(item["speaker"])
        words.append(word)
    # Stable sort: words sharing a timestamp keep their spoken order. Adding id
    # to the key shuffled tied words into nonsense captions.
    words.sort(key=lambda word: (word["start"], word["end"]))

    return words

def validate_timeline(value: Mapping[str, Any], source_duration: float | None = None) -> dict[str, Any]:
    """Validate and normalize the stable editor JSON contract.

    Timeline times are seconds at the service/UI boundary; SQLite media indexes use
    integer milliseconds. Unknown keys are deliberately discarded to keep renders
    deterministic and prevent an agent from smuggling executable values.
    """

    if not isinstance(value, Mapping):
        raise ValidationError("timeline must be an object")
    start = _number(value.get("clip_start"), "clip_start")
    end = _number(value.get("clip_end"), "clip_end")
    if start < 0 or end <= start:
        raise ValidationError("clip_end must be greater than non-negative clip_start")
    if end - start < 0.1:
        raise ValidationError("clip must be at least 0.1 seconds")
    if source_duration is not None and end > source_duration + 0.001:
        raise ValidationError("clip cannot extend beyond source duration")

    layout = str(value.get("layout", "center"))
    if layout not in VALID_LAYOUTS:
        raise ValidationError(f"layout must be one of {sorted(VALID_LAYOUTS)}")
    crop = _crop(value.get("crop", {}), "crop")
    fit_crop_present = value.get("fit_crop") is not None
    fit_crop = _crop(value.get("fit_crop"), "fit_crop") if fit_crop_present else None
    stack_top_value = None
    if value.get("stack_top") is not None:
        stack_top_value = _number(value["stack_top"], "stack_top")
        if not STACK_TOP_MIN <= stack_top_value <= STACK_TOP_MAX:
            raise ValidationError("stack_top (the Stacked top frame's share of the height) must be 0.12–0.45")

    frames_raw = value.get("crop_keyframes", [])
    if not isinstance(frames_raw, Sequence) or isinstance(frames_raw, (str, bytes)):
        raise ValidationError("crop_keyframes must be an array")
    frames: list[dict[str, Any]] = []
    seen_times: set[int] = set()
    for index, item in enumerate(frames_raw):
        frame_crop = _crop(item, f"crop_keyframes[{index}]")
        if not isinstance(item, Mapping):
            raise ValidationError(f"crop_keyframes[{index}] must be an object")
        time = _number(item.get("time"), f"crop_keyframes[{index}].time")
        if time < start or time > end:
            raise ValidationError("crop keyframes must fall inside the clip")
        time_ms = seconds_to_ms(time)
        if time_ms in seen_times:
            raise ValidationError("crop keyframe times must be unique")
        seen_times.add(time_ms)
        frames.append({"id": str(item.get("id") or f"crop-{time:.3f}"), "time": time, **frame_crop})
    frames.sort(key=lambda frame: frame["time"])

    camera_scenes_present = "camera_scenes" in value
    camera_scenes_raw = value.get("camera_scenes", [])
    if not isinstance(camera_scenes_raw, Sequence) or isinstance(camera_scenes_raw, (str, bytes)):
        raise ValidationError("camera_scenes must be an array")
    if len(camera_scenes_raw) > 240:
        raise ValidationError("camera_scenes may contain at most 240 scenes")
    camera_scenes: list[dict[str, Any]] = []
    scene_ids: set[str] = set()
    all_camera_times = set(seen_times)
    total_scene_keyframes = 0
    for index, item in enumerate(camera_scenes_raw):
        if not isinstance(item, Mapping):
            raise ValidationError(f"camera_scenes[{index}] must be an object")
        scene_start = _number(item.get("start"), f"camera_scenes[{index}].start")
        scene_end = _number(item.get("end"), f"camera_scenes[{index}].end")
        if scene_start < start - 0.001 or scene_end > end + 0.001:
            raise ValidationError("camera scenes must fall inside the clip")
        scene_start = max(start, scene_start)
        scene_end = min(end, scene_end)
        # Camera chunks may contain a single source frame (24 fps = 0.0417s).
        # Unlike a deliberate content deletion, they have no 50ms minimum.
        # Keep the editor's 1ms precision floor without moving real source cuts.
        if scene_end - scene_start < 0.001 - 1e-9:
            raise ValidationError("each camera scene must last at least 0.001 seconds")
        scene_id = str(item.get("id") or f"scene-{int(round(scene_start * 1000))}")
        if scene_id in scene_ids:
            raise ValidationError("camera scene ids must be unique")
        scene_ids.add(scene_id)
        scene: dict[str, Any] = {
            "id": scene_id,
            "start": scene_start,
            "end": scene_end,
            "crop": _crop(item.get("crop", crop), f"camera_scenes[{index}].crop"),
        }
        if item.get("layout") is not None:
            scene_layout = str(item.get("layout"))
            if scene_layout not in VALID_LAYOUTS:
                raise ValidationError(
                    f"camera_scenes[{index}].layout must be one of {sorted(VALID_LAYOUTS)}"
                )
            scene["layout"] = scene_layout
        if item.get("secondary_crop") is not None:
            scene["secondary_crop"] = _crop(item.get("secondary_crop"), f"camera_scenes[{index}].secondary_crop")
        if item.get("fit_crop") is not None:
            scene["fit_crop"] = _crop(item.get("fit_crop"), f"camera_scenes[{index}].fit_crop")
        if item.get("extra_crops") is not None:
            extra_crops_raw = item.get("extra_crops")
            if not isinstance(extra_crops_raw, Sequence) or isinstance(extra_crops_raw, (str, bytes)):
                raise ValidationError(f"camera_scenes[{index}].extra_crops must be an array")
            if len(extra_crops_raw) > 2:
                raise ValidationError(f"camera_scenes[{index}].extra_crops may contain at most 2 crops")
            scene["extra_crops"] = [
                _crop(extra_crop, f"camera_scenes[{index}].extra_crops[{crop_index}]")
                for crop_index, extra_crop in enumerate(extra_crops_raw)
            ]
        if item.get("caption_position") is not None:
            caption_position = _number(item.get("caption_position"), f"camera_scenes[{index}].caption_position")
            if not 0 <= caption_position <= 100:
                raise ValidationError("camera scene caption position must be between 0 and 100")
            scene["caption_position"] = caption_position
        if item.get("motion_enabled") is not None:
            # false parks this scene's camera on its static crop; keyframes are
            # kept so the movement can be switched back on losslessly.
            scene["motion_enabled"] = bool(item.get("motion_enabled"))
        if item.get("tracking_target") is not None:
            target = item["tracking_target"]
            if not isinstance(target, Mapping):
                raise ValidationError("tracking target must be an object")
            sw, sh = (_number(target.get(k), f"tracking_target.{k}") for k in ("source_width", "source_height"))
            raw = target.get("keyframes")
            if not (1 <= sw <= 32768 and 1 <= sh <= 32768) or not isinstance(raw, list) or not 1 <= len(raw) <= 1200:
                raise ValidationError("tracking target needs valid source dimensions and 1–1200 points")
            points = []
            for point in raw:
                if not isinstance(point, Mapping):
                    raise ValidationError("tracking target point must be an object")
                t, x, y = (_number(point.get(k), f"tracking_target.{k}") for k in ("time", "x", "y"))
                if t < 0 or not (0 <= x <= 1 and 0 <= y <= 1) or (source_duration is not None and t > source_duration + .001):
                    raise ValidationError("tracking target points must be inside the source")
                points.append(dict(time=t, x=x, y=y))
            scene["tracking_target"] = dict(source_width=sw, source_height=sh, keyframes=sorted({p["time"]: p for p in points}.values(), key=lambda p: p["time"]))
        if item.get("slow_zoom") is not None:
            raw_zoom = item["slow_zoom"]
            if not isinstance(raw_zoom, Mapping):
                raise ValidationError("camera scene slow_zoom must be an object")
            zoom = {key: _number(raw_zoom.get(key, default), f"slow_zoom.{key}")
                    for key, default in (("amount", 1.2), ("x", .5), ("y", .5))}
            if not 1 <= zoom["amount"] <= 1.6 or not all(0 <= zoom[key] <= 1 for key in ("x", "y")):
                raise ValidationError("slow zoom amount must be 1–1.6 and its target must be inside the picture")
            if not isinstance(raw_zoom.get("enabled", False), bool):
                raise ValidationError("slow zoom enabled must be true or false")
            scene["slow_zoom"] = {"enabled": raw_zoom.get("enabled", False), **zoom}
            if raw_zoom.get("speed") is not None:
                speed = _number(raw_zoom["speed"], "slow_zoom.speed")
                if not SLOW_ZOOM_SPEED_MIN <= speed <= SLOW_ZOOM_SPEED_MAX:
                    raise ValidationError("slow zoom speed must be 0.25–4 (1 spreads the zoom over the whole chunk)")
                if speed != 1:
                    # Left out at the normal speed so older clips keep their saved form.
                    scene["slow_zoom"]["speed"] = speed
            if "follow_tracking" in raw_zoom:
                if not isinstance(raw_zoom["follow_tracking"], bool):
                    raise ValidationError("slow zoom follow tracking must be true or false")
                scene["slow_zoom"]["follow_tracking"] = raw_zoom["follow_tracking"]
            if "target" in raw_zoom:
                if raw_zoom["target"] not in ("all", "primary", "secondary", "tertiary", "quaternary"):
                    raise ValidationError("slow zoom target must be a camera panel or all")
                scene["slow_zoom"]["target"] = raw_zoom["target"]
        source = str(item.get("source") or "").strip().lower()
        if source:
            if source not in {"manual", "agent", "system", "detected", "imported"}:
                raise ValidationError(f"camera_scenes[{index}].source is invalid")
            scene["source"] = source
        scene_frames_raw = item.get("keyframes", [])
        if not isinstance(scene_frames_raw, Sequence) or isinstance(scene_frames_raw, (str, bytes)):
            raise ValidationError(f"camera_scenes[{index}].keyframes must be an array")
        scene_frames: list[dict[str, Any]] = []
        seen_scene_times: set[int] = set()
        for frame_index, frame_item in enumerate(scene_frames_raw):
            if not isinstance(frame_item, Mapping):
                raise ValidationError(f"camera_scenes[{index}].keyframes[{frame_index}] must be an object")
            frame_time = _number(frame_item.get("time"), f"camera_scenes[{index}].keyframes[{frame_index}].time")
            if frame_time < scene_start - 0.001 or frame_time > scene_end + 0.001:
                raise ValidationError("camera scene keyframes must fall inside their scene")
            frame_time = max(scene_start, min(scene_end, frame_time))
            frame_time_ms = seconds_to_ms(frame_time)
            if frame_time_ms in seen_scene_times:
                raise ValidationError("camera scene keyframe times must be unique inside each scene")
            if frame_time_ms in all_camera_times:
                raise ValidationError("camera keyframe times must be unique across the complete timeline")
            seen_scene_times.add(frame_time_ms)
            all_camera_times.add(frame_time_ms)
            scene_frames.append({
                "id": str(frame_item.get("id") or f"scene-crop-{frame_time:.3f}"),
                "time": frame_time,
                **_crop(frame_item, f"camera_scenes[{index}].keyframes[{frame_index}]"),
            })
        scene_frames.sort(key=lambda frame: frame["time"])
        total_scene_keyframes += len(scene_frames)
        if total_scene_keyframes > 480:
            raise ValidationError("camera scenes may contain at most 480 keyframes")
        if scene_frames:
            scene["keyframes"] = scene_frames
        camera_scenes.append(scene)
    camera_scenes.sort(key=lambda scene: (scene["start"], scene["end"]))
    if camera_scenes:
        if frames:
            raise ValidationError("camera_scenes and legacy crop_keyframes cannot be used together")
        if abs(camera_scenes[0]["start"] - start) > 0.002 or abs(camera_scenes[-1]["end"] - end) > 0.002:
            raise ValidationError("camera scenes must cover the complete clip")
        camera_scenes[0]["start"] = start
        camera_scenes[-1]["end"] = end
        for previous, current in zip(camera_scenes, camera_scenes[1:]):
            if abs(current["start"] - previous["end"]) > 0.002:
                raise ValidationError("camera scenes must be continuous and must not overlap")
            current["start"] = previous["end"]
        for scene in camera_scenes:
            if scene["end"] - scene["start"] < 0.001 - 1e-9:
                raise ValidationError("camera scenes must have positive duration after boundary alignment")

    scene_order_present = "scene_order" in value
    scene_order_raw = value.get("scene_order", [])
    if not isinstance(scene_order_raw, Sequence) or isinstance(scene_order_raw, (str, bytes)):
        raise ValidationError("scene_order must be an array")
    scene_order = [str(scene_id) for scene_id in scene_order_raw]
    if len(scene_order) != len(set(scene_order)):
        raise ValidationError("scene_order may not contain duplicate scene ids")
    if scene_order and set(scene_order) != scene_ids:
        raise ValidationError("scene_order must contain every camera scene id exactly once")
    if scene_order and not camera_scenes:
        raise ValidationError("scene_order requires camera_scenes")

    volume = _number(value.get("volume", 1), "volume")
    if not (0 <= volume <= 4):
        raise ValidationError("volume must be between 0 and 4")

    cuts_raw = value.get("cuts", [])
    if not isinstance(cuts_raw, Sequence) or isinstance(cuts_raw, (str, bytes)):
        raise ValidationError("cuts must be an array")
    cuts: list[dict[str, Any]] = []
    for index, item in enumerate(cuts_raw):
        if not isinstance(item, Mapping):
            raise ValidationError(f"cuts[{index}] must be an object")
        cut_start = _number(item.get("start"), f"cuts[{index}].start")
        cut_end = _number(item.get("end"), f"cuts[{index}].end")
        if cut_start < start - 0.001 or cut_end > end + 0.001:
            raise ValidationError("cuts must fall inside the clip")
        cut_start = max(start, cut_start)
        cut_end = min(end, cut_end)
        if cut_end - cut_start < 0.05:
            raise ValidationError("each cut must remove at least 0.05 seconds")
        cut = {"id": str(item.get("id") or f"cut-{cut_start:.3f}"), "start": cut_start, "end": cut_end}
        if item.get("source") is not None:
            source = str(item.get("source") or "").strip().lower()
            if source not in {"manual", "agent", "system", "imported"}:
                raise ValidationError(f"cuts[{index}].source is invalid")
            cut["source"] = source
        cuts.append(cut)
    cuts.sort(key=lambda cut: (cut["start"], cut["end"]))
    for previous, current in zip(cuts, cuts[1:]):
        if current["start"] < previous["end"] - 0.001:
            raise ValidationError("cuts must not overlap")
    removed_total = sum(cut["end"] - cut["start"] for cut in cuts)
    if (end - start) - removed_total < 0.5:
        raise ValidationError("cuts must leave at least 0.5 seconds of clip")

    censor_raw = value.get("censor_ranges", [])
    if not isinstance(censor_raw, Sequence) or isinstance(censor_raw, (str, bytes)):
        raise ValidationError("censor_ranges must be an array")
    if len(censor_raw) > 240:
        raise ValidationError("censor_ranges may contain at most 240 items")
    censor_ranges: list[dict[str, Any]] = []
    for index, item in enumerate(censor_raw):
        if not isinstance(item, Mapping):
            raise ValidationError(f"censor_ranges[{index}] must be an object")
        censor_start = _number(item.get("start"), f"censor_ranges[{index}].start")
        censor_end = _number(item.get("end"), f"censor_ranges[{index}].end")
        if censor_start < start - .001 or censor_end > end + .001 or censor_end - censor_start < .02:
            raise ValidationError("censor ranges must stay inside the clip and last at least 0.02 seconds")
        censor_ranges.append({
            "id": str(item.get("id") or f"censor-{index}")[:200],
            "start": max(start, censor_start),
            "end": min(end, censor_end),
            "source": "system",
        })
    censor_ranges.sort(key=lambda item: (item["start"], item["end"]))

    levels_raw = value.get("audio_levels", [])
    if not isinstance(levels_raw, Sequence) or isinstance(levels_raw, (str, bytes)):
        raise ValidationError("audio_levels must be an array")
    if len(levels_raw) > 240:
        raise ValidationError("audio_levels may contain at most 240 items")
    audio_levels: list[dict[str, Any]] = []
    for index, item in enumerate(levels_raw):
        if not isinstance(item, Mapping):
            raise ValidationError(f"audio_levels[{index}] must be an object")
        level_start = _number(item.get("start"), f"audio_levels[{index}].start")
        level_end = _number(item.get("end"), f"audio_levels[{index}].end")
        gain = _number(item.get("gain", 1), f"audio_levels[{index}].gain")
        if not (0 <= gain <= 4):
            raise ValidationError("audio level gain must be between 0 and 4")
        # A level is a mix setting, not content: trimming the clip past one
        # shortens or drops it instead of blocking the save.
        level_start = max(start, level_start)
        level_end = min(end, level_end)
        if level_end - level_start < .02:
            continue
        audio_levels.append({
            "id": str(item.get("id") or f"level-{index}")[:200],
            "start": level_start,
            "end": level_end,
            "gain": gain,
        })
    audio_levels.sort(key=lambda item: (item["start"], item["end"]))
    for previous, current in zip(audio_levels, audio_levels[1:]):
        if current["start"] < previous["end"] - .002:
            raise ValidationError("audio_levels must not overlap")
        current["start"] = max(current["start"], previous["end"])

    overlays_raw = value.get("overlays", [])
    if not isinstance(overlays_raw, Sequence) or isinstance(overlays_raw, (str, bytes)):
        raise ValidationError("overlays must be an array")
    overlay_extensions = {".png", ".jpg", ".jpeg", ".webp", ".mp4", ".mov", ".webm"}
    overlays: list[dict[str, Any]] = []
    for index, item in enumerate(overlays_raw):
        if not isinstance(item, Mapping):
            raise ValidationError(f"overlays[{index}] must be an object")
        asset = _validate_local_media_asset(str(item.get("asset", "")).strip(), f"overlays[{index}].asset")
        suffix = ("." + asset.rsplit(".", 1)[-1].lower()) if "." in asset else ""
        if suffix not in overlay_extensions:
            raise ValidationError(f"overlays[{index}].asset must be one of {sorted(overlay_extensions)}")
        overlay_start = _number(item.get("start"), f"overlays[{index}].start")
        overlay_end = _number(item.get("end"), f"overlays[{index}].end")
        if overlay_start < start - 0.001 or overlay_end > end + 0.001:
            raise ValidationError("overlays must fall inside the clip")
        overlay_start = max(start, overlay_start)
        overlay_end = min(end, overlay_end)
        if overlay_end - overlay_start < 0.2:
            raise ValidationError("each overlay must cover at least 0.2 seconds")
        placement = str(item.get("placement", "fullscreen"))
        if placement not in {"fullscreen", "free", "story_bottom"}:
            raise ValidationError("overlay placement must be fullscreen, free or story_bottom")
        if placement == "story_bottom" and suffix not in {".mp4", ".mov", ".webm"}:
            raise ValidationError("the movie lower panel needs a video asset")
        asset_start = _number(item.get("asset_start", 0), f"overlays[{index}].asset_start")
        if asset_start < 0:
            raise ValidationError("overlay asset_start cannot be negative")
        overlay_width = _number(item.get("width", 75), f"overlays[{index}].width")
        overlay_x = _number(item.get("x", 12.5), f"overlays[{index}].x")
        overlay_y = _number(item.get("y", 15), f"overlays[{index}].y")
        overlay_height = _number(item["height"], f"overlays[{index}].height") if item.get("height") is not None else None
        if not (1 <= overlay_width <= 300) or (overlay_height is not None and not 1 <= overlay_height <= 300):
            raise ValidationError("overlay dimensions must be between 1 and 300 percent")
        # Width-only edits use the source aspect ratio; its height is unknown here.
        if not (1 - overlay_width - 1e-6 <= overlay_x <= 99) or not (1 - (overlay_height or 300) - 1e-6 <= overlay_y <= 99):
            raise ValidationError("keep at least one percent of the media on the canvas")
        overlays.append(
            {
                "id": str(item.get("id") or f"overlay-{overlay_start:.3f}"),
                "asset": asset[:1000],
                "start": overlay_start,
                "end": overlay_end,
                "placement": placement,
                "asset_start": asset_start,
                "x": overlay_x,
                "y": overlay_y,
                "width": overlay_width,
                **({"height": overlay_height} if overlay_height is not None else {}),
            }
        )
        if item.get("asset_duration") is not None:
            asset_duration = _number(item["asset_duration"], f"overlays[{index}].asset_duration")
            if asset_duration <= 0:
                raise ValidationError("overlay asset_duration must be positive")
            overlays[-1]["asset_duration"] = asset_duration
    overlays.sort(key=lambda overlay: (overlay["start"], overlay["end"]))

    transition_raw = value.get("transition", {})
    if not isinstance(transition_raw, Mapping):
        raise ValidationError("transition must be an object")
    transition_style = str(transition_raw.get("style", "none"))
    valid_transitions = {"none", "cross_fade", "cross_zoom", "zoom_in", "zoom_out", "fade_in", "fade_out"}
    if transition_style not in valid_transitions:
        raise ValidationError(f"transition.style must be one of {sorted(valid_transitions)}")
    transition_duration = _number(transition_raw.get("duration", 0.3), "transition.duration")
    if not (0.1 <= transition_duration <= 0.8):
        raise ValidationError("transition.duration must be between 0.1 and 0.8 seconds")
    transition = {
        "enabled": bool(transition_raw.get("enabled", transition_style != "none")),
        "style": transition_style,
        "duration": transition_duration,
    }

    music_raw = value.get("music")
    music: dict[str, Any] | None = None
    if music_raw is not None:
        music = _music_track(music_raw, "music", start, end)

    music_tracks_raw = value.get("music_tracks", [])
    if not isinstance(music_tracks_raw, Sequence) or isinstance(music_tracks_raw, (str, bytes)):
        raise ValidationError("music_tracks must be an array")
    if len(music_tracks_raw) > 12:
        raise ValidationError("music_tracks may contain at most 12 items")
    music_tracks: list[dict[str, Any]] = []
    music_track_ids: set[str] = set()
    for index, item in enumerate(music_tracks_raw):
        if not isinstance(item, Mapping):
            raise ValidationError(f"music_tracks[{index}] must be an object")
        track_id = str(item.get("id") or f"music-{index}")
        if track_id in music_track_ids:
            raise ValidationError("music track ids must be unique")
        music_track_ids.add(track_id)
        music_tracks.append(_music_track(item, f"music_tracks[{index}]", start, end, track_id=track_id))
    music_tracks.sort(key=lambda item: (item["start"], item["end"], item["id"]))

    voiceover_raw = value.get("voiceover")
    voiceover: dict[str, Any] | None = None
    if voiceover_raw is not None:
        if not isinstance(voiceover_raw, Mapping):
            raise ValidationError("voiceover must be an object")
        voiceover_asset = _validate_local_media_asset(str(voiceover_raw.get("asset", "")).strip(), "voiceover.asset")
        voiceover_suffix = ("." + voiceover_asset.rsplit(".", 1)[-1].lower()) if "." in voiceover_asset else ""
        if voiceover_suffix not in {".mp3", ".wav", ".m4a", ".aac"}:
            raise ValidationError("voiceover.asset must be an MP3, WAV, M4A, or AAC file")
        voiceover_start = _number(voiceover_raw.get("start", start), "voiceover.start")
        voiceover_end = _number(voiceover_raw.get("end", end), "voiceover.end")
        voiceover_asset_start = _number(voiceover_raw.get("asset_start", 0), "voiceover.asset_start")
        voiceover_volume = _number(voiceover_raw.get("volume", 1), "voiceover.volume")
        if voiceover_start < start - 0.001 or voiceover_end > end + 0.001 or voiceover_end - voiceover_start < 0.2:
            raise ValidationError("voiceover must cover at least 0.2 seconds inside the clip")
        if voiceover_asset_start < 0 or not (0 <= voiceover_volume <= 1):
            raise ValidationError("voiceover timing or volume is invalid")
        voiceover = {
            "asset": voiceover_asset[:1000],
            "name": str(voiceover_raw.get("name") or voiceover_asset.rsplit("/", 1)[-1].rsplit("\\", 1)[-1])[:200],
            "start": max(start, voiceover_start),
            "end": min(end, voiceover_end),
            "asset_start": voiceover_asset_start,
            "volume": voiceover_volume,
        }

    sound_effects_raw = value.get("sound_effects", [])
    if not isinstance(sound_effects_raw, Sequence) or isinstance(sound_effects_raw, (str, bytes)):
        raise ValidationError("sound_effects must be an array")
    if len(sound_effects_raw) > 120:
        raise ValidationError("sound_effects may contain at most 120 items")
    sound_effects: list[dict[str, Any]] = []
    sound_ids: set[str] = set()
    for index, item in enumerate(sound_effects_raw):
        if not isinstance(item, Mapping):
            raise ValidationError(f"sound_effects[{index}] must be an object")
        sound_id = str(item.get("id") or f"sfx-{index}")[:200]
        if sound_id in sound_ids:
            raise ValidationError("sound effect ids must be unique")
        sound_ids.add(sound_id)
        asset = _validate_local_media_asset(str(item.get("asset", "")).strip(), f"sound_effects[{index}].asset")
        suffix = ("." + asset.rsplit(".", 1)[-1].lower()) if "." in asset else ""
        if suffix not in {".mp3", ".wav", ".m4a", ".aac"}:
            raise ValidationError("sound effect assets must be MP3, WAV, M4A, or AAC files")
        sound_start = _number(item.get("start", start), f"sound_effects[{index}].start")
        sound_end = _number(item.get("end", sound_start + .4), f"sound_effects[{index}].end")
        asset_start = _number(item.get("asset_start", 0), f"sound_effects[{index}].asset_start")
        sound_volume = _number(item.get("volume", .55), f"sound_effects[{index}].volume")
        sound_style = str(item.get("style", "pop"))
        if sound_start < start - .001 or sound_end > end + .001 or sound_end - sound_start < .05:
            raise ValidationError("sound effects must stay inside the clip and last at least 0.05 seconds")
        if asset_start < 0 or not (0 <= sound_volume <= 1):
            raise ValidationError("sound effect timing or volume is invalid")
        if sound_style not in {"pop", "whoosh", "impact"}:
            raise ValidationError("sound effect style must be pop, whoosh, or impact")
        sound_effects.append({
            "id": sound_id,
            "asset": asset[:1000],
            "name": str(item.get("name") or asset.rsplit("/", 1)[-1].rsplit("\\", 1)[-1])[:200],
            "start": max(start, sound_start),
            "end": min(end, sound_end),
            "asset_start": asset_start,
            "volume": sound_volume,
            "style": sound_style,
        })
    sound_effects.sort(key=lambda item: (item["start"], item["end"], item["id"]))

    valid_outputs = {
        "portrait_9_16": (1080, 1920),
        "portrait_4_5": (1080, 1350),
        "square_1_1": (1080, 1080),
        "landscape_16_9": (1920, 1080),
    }
    valid_resolution_tiers = {
        "720p": {
            "portrait_9_16": (720, 1280),
            "portrait_4_5": (720, 900),
            "square_1_1": (720, 720),
            "landscape_16_9": (1280, 720),
        },
        "1080p": valid_outputs,
        "4k": {
            "portrait_9_16": (2160, 3840),
            "portrait_4_5": (2160, 2700),
            "square_1_1": (2160, 2160),
            "landscape_16_9": (3840, 2160),
        },
    }
    output_raw = value.get("output", {})
    if not isinstance(output_raw, Mapping):
        raise ValidationError("output must be an object")
    output_format = str(output_raw.get("format", "portrait_9_16"))
    if output_format == "source":
        output_width = int(_number(output_raw.get("width", 0), "output.width"))
        output_height = int(_number(output_raw.get("height", 0), "output.height"))
        if not (2 <= output_width <= 7680 and 2 <= output_height <= 7680 and output_width % 2 == 0 and output_height % 2 == 0):
            raise ValidationError("source output dimensions must be even numbers between 2 and 7680")
    else:
        if output_format not in valid_outputs:
            raise ValidationError(f"output format must be source or one of {sorted(valid_outputs)}")
        tier_key = str(output_raw.get("resolution") or "").strip().lower()
        if tier_key in valid_resolution_tiers:
            output_width, output_height = valid_resolution_tiers[tier_key][output_format]
        else:
            try:
                req_w = int(_number(output_raw.get("width", 0), "output.width"))
                req_h = int(_number(output_raw.get("height", 0), "output.height"))
            except ValidationError:
                req_w = req_h = 0
            allowed_for_format = {tier[output_format] for tier in valid_resolution_tiers.values()}
            if (req_w, req_h) in allowed_for_format:
                output_width, output_height = req_w, req_h
            else:
                output_width, output_height = valid_outputs[output_format]
    output_fps = int(_number(output_raw.get("fps", 30), "output.fps"))
    if not (24 <= output_fps <= 60):
        raise ValidationError("output fps must be between 24 and 60")
    export_raw = value.get("export", {})
    if not isinstance(export_raw, Mapping):
        raise ValidationError("export must be an object")
    export_quality = int(_number(export_raw.get("quality", 19), "export.quality"))
    if not (12 <= export_quality <= 35):
        raise ValidationError("export quality must be between 12 and 35")
    export_folder = _export_pattern(export_raw.get("folderTemplate", export_raw.get("folder_template")), "export.folderTemplate", "{profile}/{source}", folder=True)
    export_filename = _export_pattern(export_raw.get("filenameTemplate", export_raw.get("filename_template")), "export.filenameTemplate", "{candidate}.mp4", folder=False)

    captions_raw = value.get("captions", {})
    if not isinstance(captions_raw, Mapping):
        raise ValidationError("captions must be an object")
    words_raw = captions_raw.get("words", [])
    words = _validate_caption_words(words_raw)
    script_words = _validate_caption_words(captions_raw["scriptWords"]) if "scriptWords" in captions_raw else None

    style_raw = captions_raw.get("style", {})
    if not isinstance(style_raw, Mapping):
        raise ValidationError("captions.style must be an object")
    font_size = _number(style_raw.get("fontSize", 54), "captions.style.fontSize")
    font_weight = int(_number(style_raw.get("fontWeight", 800), "captions.style.fontWeight"))
    vertical = _number(style_raw.get("verticalPosition", 72), "captions.style.verticalPosition")
    outline_width = _number(style_raw.get("outlineWidth", 6), "captions.style.outlineWidth")
    shadow_x = _number(style_raw.get("shadowX", 1), "captions.style.shadowX")
    shadow_y = _number(style_raw.get("shadowY", 1), "captions.style.shadowY")
    shadow_blur = _number(style_raw.get("shadowBlur", 4), "captions.style.shadowBlur")
    max_words = int(_number(style_raw.get("maxWordsPerCard", 6), "captions.style.maxWordsPerCard"))
    animation = str(style_raw.get("animation", "highlight"))
    animation_duration = int(_number(style_raw.get("animationDurationMs", 120), "captions.style.animationDurationMs"))
    animation_intensity = _number(style_raw.get("animationIntensity", 1.1), "captions.style.animationIntensity")
    if not (16 <= font_size <= 160):
        raise ValidationError("caption font size must be between 16 and 160")
    if not (100 <= font_weight <= 900):
        raise ValidationError("caption font weight must be between 100 and 900")
    if not (0 <= vertical <= 100):
        raise ValidationError("caption vertical position must be between 0 and 100")
    if not (0 <= outline_width <= 20):
        raise ValidationError("caption outline width must be between 0 and 20")
    if not (-20 <= shadow_x <= 20 and -20 <= shadow_y <= 20):
        raise ValidationError("caption shadow offsets must be between -20 and 20")
    if not (0 <= shadow_blur <= 30):
        raise ValidationError("caption shadow blur must be between 0 and 30")
    if not (1 <= max_words <= 12):
        raise ValidationError("caption words per card must be between 1 and 12")
    if animation not in {"none", "highlight", "pop", "fade", "slide_left"}:
        raise ValidationError("caption animation must be none, highlight, pop, fade, or slide_left")
    if not (0 <= animation_duration <= 1000):
        raise ValidationError("caption animation duration must be between 0 and 1000 milliseconds")
    if not (1 <= animation_intensity <= 1.5):
        raise ValidationError("caption animation intensity must be between 1 and 1.5")
    style = {
        "enabled": bool(style_raw.get("enabled", True)),
        "fontFamily": str(style_raw.get("fontFamily", "Arial Black"))[:100],
        "fontSize": font_size,
        "fontWeight": font_weight,
        "italic": bool(style_raw.get("italic", False)),
        "underline": bool(style_raw.get("underline", False)),
        "outlineWidth": outline_width,
        "color": str(style_raw.get("color", "#ffffff"))[:20],
        "highlightColor": str(style_raw.get("highlightColor", "#b8ff3d"))[:20],
        "outlineColor": str(style_raw.get("outlineColor", "#101319"))[:20],
        "shadowEnabled": bool(style_raw.get("shadowEnabled", True)),
        "shadowColor": str(style_raw.get("shadowColor", "#000000"))[:20],
        "shadowX": shadow_x,
        "shadowY": shadow_y,
        "shadowBlur": shadow_blur,
        "verticalPosition": vertical,
        "uppercase": bool(style_raw.get("uppercase", False)),
        "maxWordsPerCard": max_words,
        "animation": animation,
        "animationDurationMs": animation_duration,
        "animationIntensity": animation_intensity,
        "speakerColors": bool(style_raw.get("speakerColors", False)),
    }

    tag_raw = str(value.get("tag", "")).strip()
    if len(tag_raw) > 60:
        raise ValidationError("tag must be at most 60 characters")
    if tag_raw and not all(ch.isalnum() or ch in " #-._" for ch in tag_raw):
        raise ValidationError("tag may only contain letters, numbers, spaces, #, -, . and _")
    tag_start = min(end, max(start, _number(value.get("tag_start", start), "tag_start")))
    tag_end = min(end, max(start, _number(value.get("tag_end", end), "tag_end")))
    if tag_raw and tag_end - tag_start < .2:
        raise ValidationError("tag must stay inside the clip and last at least 0.2 seconds")
    tag_position_raw = value.get("tag_position", {})
    if not isinstance(tag_position_raw, Mapping):
        raise ValidationError("tag_position must be an object")
    tag_position = {
        "x": min(95.0, max(0.0, _number(tag_position_raw.get("x", 3.3), "tag_position.x"))),
        "y": min(95.0, max(0.0, _number(tag_position_raw.get("y", 13.5), "tag_position.y"))),
    }
    text_style = _text_overlay_style(value.get("text_style", {}), "text_style")
    text_overlays_raw = value.get("text_overlays", [])
    if not isinstance(text_overlays_raw, Sequence) or isinstance(text_overlays_raw, (str, bytes)):
        raise ValidationError("text_overlays must be an array")
    if len(text_overlays_raw) > 100:
        raise ValidationError("text_overlays may contain at most 100 items")
    text_overlays: list[dict[str, Any]] = []
    text_ids: set[str] = set()
    for index, item in enumerate(text_overlays_raw):
        if not isinstance(item, Mapping):
            raise ValidationError(f"text_overlays[{index}] must be an object")
        text_id = str(item.get("id") or f"text-{index}")[:200]
        if text_id in text_ids:
            raise ValidationError("text overlay ids must be unique")
        text_ids.add(text_id)
        text = str(item.get("text", "")).strip()
        if not text:
            raise ValidationError(f"text_overlays[{index}].text is required")
        if len(text) > 500:
            raise ValidationError("text overlay content must be at most 500 characters")
        text_start = _number(item.get("start"), f"text_overlays[{index}].start")
        text_end = _number(item.get("end"), f"text_overlays[{index}].end")
        if text_start < start - .001 or text_end > end + .001 or text_end - text_start < .2:
            raise ValidationError("text overlays must stay inside the clip and last at least 0.2 seconds")
        text_x = _number(item.get("x", 12.5), f"text_overlays[{index}].x")
        text_y = _number(item.get("y", 15), f"text_overlays[{index}].y")
        if not (0 <= text_x <= 95 and 0 <= text_y <= 95):
            raise ValidationError("text overlay x/y must be between 0 and 95 percent")
        text_overlays.append({
            "id": text_id,
            "text": text,
            "start": max(start, text_start),
            "end": min(end, text_end),
            "x": text_x,
            "y": text_y,
            "style": _text_overlay_style(item.get("style", {}), f"text_overlays[{index}].style"),
        })
    text_overlays.sort(key=lambda item: (item["start"], item["end"], item["id"]))

    output_dir_raw = str(export_raw.get("outputDir") or export_raw.get("output_dir") or "").strip()
    validated_output_dir = ""
    if output_dir_raw:
        if len(output_dir_raw) > 500 or "\x00" in output_dir_raw or "\n" in output_dir_raw or "\r" in output_dir_raw:
            raise ValidationError("export.outputDir must be a valid folder path")
        out_candidate = Path(output_dir_raw).expanduser()
        if not out_candidate.is_absolute():
            raise ValidationError("export.outputDir must be a full folder path")
        out_resolved = out_candidate.resolve()
        if out_resolved == out_resolved.parent:
            raise ValidationError("export.outputDir cannot be a bare drive root")
        out_lower = str(out_resolved).lower().rstrip("\\/")
        if any(out_lower == p or out_lower.startswith(p + "\\") for p in ("c:\\windows", "c:\\program files", "c:\\program files (x86)", "c:\\programdata")):
            raise ValidationError("export.outputDir cannot point inside a Windows system folder")
        validated_output_dir = str(out_resolved)

    result = {
        "clip_start": start,
        "clip_end": end,
        "tag": tag_raw,
        "tag_start": tag_start,
        "tag_end": tag_end,
        "tag_position": tag_position,
        "text_style": text_style,
        "text_overlays": text_overlays,
        "layout": layout,
        "crop": crop,
        "crop_keyframes": frames,
        "volume": volume,
        "speech_enhance": bool(value.get("speech_enhance", False)),
        "censor_ranges": censor_ranges,
        "cuts": cuts,
        "output": {"format": output_format, "width": output_width, "height": output_height, "fps": output_fps},
        "export": {
            "quality": export_quality,
            "folderTemplate": export_folder,
            "filenameTemplate": export_filename,
            **({"outputDir": validated_output_dir} if validated_output_dir else {}),
        },
        "captions": {"words": words, "style": style, **({"scriptWords": script_words} if script_words is not None else {})},
        "keep_pauses": bool(value.get("keep_pauses", True)),
        "overlays": overlays,
        "transition": transition,
        "sound_effects": sound_effects,
        "music_tracks": music_tracks,
    }
    if music is not None:
        result["music"] = music
    if voiceover is not None:
        result["voiceover"] = voiceover
    if audio_levels:
        # Omitted when empty so timelines without levels keep their saved form.
        result["audio_levels"] = audio_levels
    if fit_crop_present:
        result["fit_crop"] = fit_crop
    if stack_top_value is not None and stack_top_value != STACK_TOP_DEFAULT:
        # Left out at the standard size so older clips keep their saved form.
        result["stack_top"] = stack_top_value
    if camera_scenes_present:
        result["camera_scenes"] = camera_scenes
    if scene_order_present and scene_order:
        result["scene_order"] = scene_order
    template_id = str(value.get("template_id", "")).strip()
    if len(template_id) > 200:
        raise ValidationError("template_id must be at most 200 characters")
    if template_id:
        result["template_id"] = template_id
    brand_logo_raw = value.get("brand_logo")
    if isinstance(brand_logo_raw, Mapping) and str(brand_logo_raw.get("asset") or "").strip():
        logo_asset = str(brand_logo_raw.get("asset") or "").strip()
        if len(logo_asset) > 500 or "\x00" in logo_asset or "\n" in logo_asset or "\r" in logo_asset or logo_asset.startswith("\\\\") or logo_asset.startswith("//"):
            raise ValidationError("brand_logo.asset must be a valid local image path")
        logo_path = Path(logo_asset)
        if ".." in logo_path.parts:
            raise ValidationError("brand_logo.asset cannot contain parent path traversal")
        logo_filename = str(brand_logo_raw.get("filename") or logo_path.name).strip()
        if Path(logo_filename).name != logo_filename or logo_path.name != logo_filename or Path(logo_filename).suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp"}:
            raise ValidationError("brand_logo.filename must be a PNG, JPG, or WebP filename")
        result["brand_logo"] = {
            "asset": logo_asset,
            "filename": logo_filename,
            "url": f"/api/brand-logos/{logo_filename}",
            "x": round(min(100.0, max(0.0, _number(brand_logo_raw.get("x", 50), "brand_logo.x"))), 2),
            "y": round(min(100.0, max(0.0, _number(brand_logo_raw.get("y", 14), "brand_logo.y"))), 2),
            "width": round(min(80.0, max(5.0, _number(brand_logo_raw.get("width", 22), "brand_logo.width"))), 2),
            "opacity": round(min(1.0, max(0.1, _number(brand_logo_raw.get("opacity", 0.95), "brand_logo.opacity"))), 2),
            "enabled": bool(brand_logo_raw.get("enabled", True)),
        }
    return result


def validate_candidate(candidate: Mapping[str, Any], source_duration_ms: int | None = None) -> None:
    start = int(candidate["start_ms"])
    end = int(candidate["end_ms"])
    if start < 0 or end <= start:
        raise ValidationError("candidate end must be after start")
    if source_duration_ms is not None and end > source_duration_ms:
        raise ValidationError("candidate exceeds source duration")
    for key in ("overall_score", "hook_score", "clarity_score", "payoff_score", "context_score", "relevance_score"):
        score = _number(candidate[key], key)
        if not (0 <= score <= 100):
            raise ValidationError(f"{key} must be between 0 and 100")


@dataclass(frozen=True)
class SourceFingerprint:
    size_bytes: int
    modified_ns: int
    sha256: str
