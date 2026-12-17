from __future__ import annotations

import json
from pathlib import Path
import re
from string import Formatter
from typing import Any, Mapping
from uuid import uuid4

from ..db import Database
from ..domain import canonical_json
from .stand_up_style import PROFILE_CONFIG as STAND_UP_PROFILE_CONFIG, TEMPLATE_CONFIG as STAND_UP_TEMPLATE_CONFIG, TEMPLATE_NAME as STAND_UP_TEMPLATE_NAME
from .podcast_style import PROFILE_CONFIG as PODCAST_PROFILE_CONFIG, TEMPLATE_CONFIG as PODCAST_TEMPLATE_CONFIG, TEMPLATE_NAME as PODCAST_TEMPLATE_NAME


class TemplateError(RuntimeError):
    pass


VALID_FORMATS = {
    "portrait_9_16": (1080, 1920),
    "portrait_4_5": (1080, 1350),
    "square_1_1": (1080, 1080),
    "landscape_16_9": (1920, 1080),
}
RESOLUTION_DIMENSIONS: dict[str, dict[str, tuple[int, int]]] = {
    "720p": {
        "portrait_9_16": (720, 1280),
        "portrait_4_5": (720, 900),
        "square_1_1": (720, 720),
        "landscape_16_9": (1280, 720),
    },
    "1080p": dict(VALID_FORMATS),
    "4k": {
        "portrait_9_16": (2160, 3840),
        "portrait_4_5": (2160, 2700),
        "square_1_1": (2160, 2160),
        "landscape_16_9": (3840, 2160),
    },
}
SUPPORTED_OUTPUT_SIZES: frozenset[tuple[int, int]] = frozenset(
    size for tier in RESOLUTION_DIMENSIONS.values() for size in tier.values()
)


def resolve_output_dimensions(output_format: str, output: Mapping[str, Any]) -> tuple[int, int]:
    """Return canonical (width, height) for a template format & resolution tier (720p / 1080p / 4k)."""
    tier = str(output.get("resolution") or "").strip().lower()
    if tier in RESOLUTION_DIMENSIONS and output_format in RESOLUTION_DIMENSIONS[tier]:
        return RESOLUTION_DIMENSIONS[tier][output_format]
    try:
        req_w = int(output.get("width", 0))
        req_h = int(output.get("height", 0))
    except (TypeError, ValueError):
        req_w = req_h = 0
    for dims_by_format in RESOLUTION_DIMENSIONS.values():
        if dims_by_format.get(output_format) == (req_w, req_h):
            return (req_w, req_h)
    return VALID_FORMATS[output_format]
VALID_ANIMATIONS = {"none", "highlight", "pop", "fade", "slide_left"}
VALID_LAYOUTS = {"center", "background", "top_bottom", "lotr_story", "show_stack", "split_50_50", "three", "four"}
EXPORT_PLACEHOLDERS = {"profile", "source", "candidate", "candidate_id"}


PROFILE_PRESETS: tuple[dict[str, Any], ...] = (
    {
        "id": "comedy",
        "name": "Comedy",
        "description": "Fast comedy clips, roasts and complete joke setups with high-energy pop captions.",
        "accent": "#FFE14A",
        "base_profile_id": "profile-comedy",
        "template_name": "Comedy — Clean Pop",
        "config": {
            "schema_version": 1,
            "known_names": [],
            "vocabulary": [],
            "preferred_duration": {"min_seconds": 20, "target_seconds": 55, "max_seconds": 120},
            "ranking": {"instructions": "Find sharp comedy bits, fast setups and clean punchlines.", "weights": {"hook": 0.25, "clarity": 0.2, "payoff": 0.25, "context": 0.1, "relevance": 0.2}},
            "default_layout": {"mode": "center_crop", "x": 0.5, "y": 0.5, "zoom": 1.0},
            "timing": {"setup_padding_ms": 800, "ending_padding_ms": 1400, "preserve_reaction": True},
            "export": {"folder_template": "{profile}/{source}", "filename_template": "{candidate}.mp4", "quality_crf": 19},
        },
        "template": {
            "output": {"format": "portrait_9_16", "width": 1080, "height": 1920, "fps": 30},
            "captions": {"font_family": "Arial Black", "font_size": 74, "primary_color": "#FFFFFF", "highlight_color": "#FFE14A", "outline_color": "#111111", "outline_width": 6, "vertical_position": 76, "uppercase": False, "max_words_per_card": 6, "animation": "pop", "animation_duration_ms": 120, "animation_intensity": 1.12},
            "layout": {"mode": "center", "x": 0.5, "y": 0.5, "zoom": 1.0},
            "export": {"quality_crf": 19, "folder_template": "{profile}/{source}", "filename_template": "{candidate}.mp4"},
        },
    },
    {
        "id": "stories-gold-story",
        "name": "Gold Story",
        "description": "Context-rich lore, dialogue and character stories with restrained gold fade captions.",
        "accent": "#D7B45A",
        "base_profile_id": "profile-stories",
        "template_name": "Stories — Gold Story",
        "config": {
            "schema_version": 1,
            "known_names": [],
            "vocabulary": [],
            "preferred_duration": {"min_seconds": 25, "target_seconds": 65, "max_seconds": 150},
            "ranking": {"instructions": "Find vivid stories, commentary, and character moments with complete narrative context.", "weights": {"hook": 0.2, "clarity": 0.25, "payoff": 0.2, "context": 0.2, "relevance": 0.15}},
            "default_layout": {"mode": "center_crop", "x": 0.5, "y": 0.5, "zoom": 1.0},
            "timing": {"setup_padding_ms": 1000, "ending_padding_ms": 1400, "preserve_reaction": True},
            "export": {"folder_template": "{profile}/{source}", "filename_template": "{candidate}.mp4", "quality_crf": 19},
        },
        "template": {
            "output": {"format": "portrait_9_16", "width": 1080, "height": 1920, "fps": 30},
            "captions": {"font_family": "Georgia", "font_size": 70, "primary_color": "#FFF7DD", "highlight_color": "#D7B45A", "outline_color": "#17120A", "outline_width": 5, "vertical_position": 76, "uppercase": False, "max_words_per_card": 7, "animation": "fade", "animation_duration_ms": 160, "animation_intensity": 1.08},
            "layout": {"mode": "center", "x": 0.5, "y": 0.5, "zoom": 1.0},
            "export": {"quality_crf": 19, "folder_template": "{profile}/{source}", "filename_template": "{candidate}.mp4"},
        },
    },
    {
        "id": "debate",
        "name": "Debate",
        "description": "Longer, complete comedy arguments with enough setup and a clean payoff.",
        "accent": "#59E1FF",
        "config": {
            "schema_version": 1,
            "known_names": [],
            "vocabulary": [],
            "preferred_duration": {"min_seconds": 35, "target_seconds": 75, "max_seconds": 180},
            "ranking": {"instructions": "Prioritise complete arguments, stories and stand-up sections with enough setup, a clear turn and a finished payoff rather than isolated punchlines.", "weights": {"hook": 0.2, "clarity": 0.23, "payoff": 0.22, "context": 0.2, "relevance": 0.15}},
            "caption_theme": {"id": "debate-clean-blue", "font": "Arial Black", "font_size": 70, "primary_color": "#FFFFFF", "highlight_color": "#59E1FF", "outline_color": "#101319", "outline_width": 6, "vertical_position": 0.76, "max_words_per_card": 7},
            "default_layout": {"mode": "center_crop", "x": 0.5, "y": 0.48, "zoom": 1.0},
            "timing": {"setup_padding_ms": 1400, "ending_padding_ms": 1800, "preserve_reaction": True},
            "export": {"folder_template": "{profile}/{source}", "filename_template": "{candidate}.mp4", "quality_crf": 19},
            "known_faces": [], "known_voices": [], "performance_history": [],
        },
        "template_name": "Debate — Clean Argument",
        "template": {"output": {"format": "portrait_9_16", "fps": 30}, "captions": {"font_family": "Arial Black", "font_size": 70, "primary_color": "#FFFFFF", "highlight_color": "#59E1FF", "outline_color": "#101319", "outline_width": 6, "vertical_position": 76, "uppercase": False, "max_words_per_card": 7, "animation": "highlight", "animation_duration_ms": 120, "animation_intensity": 1.08}, "layout": {"mode": "center", "x": 0.5, "y": 0.48, "zoom": 1.0}, "export": {"quality_crf": 19}},
    },
    {
        "id": "field-notes",
        "name": "Field Notes",
        "description": "Short demonstrations with a clear result, full-screen action and green captions.",
        "accent": "#8ED957",
        "config": {
            "schema_version": 1,
            "known_names": [],
            "vocabulary": [],
            "preferred_duration": {"min_seconds": 55, "target_seconds": 75, "max_seconds": 160},
            "ranking": {"instructions": "Keep the question, key steps and result together. Prefer a visible outcome to an introduction.", "weights": {"hook": 0.24, "clarity": 0.18, "payoff": 0.25, "context": 0.13, "relevance": 0.2}},
            "caption_theme": {"id": "field-notes-green", "font": "Arial Black", "font_size": 64, "primary_color": "#FFFFFF", "highlight_color": "#8ED957", "outline_color": "#000000", "outline_width": 5, "vertical_position": 0.5, "max_words_per_card": 3, "uppercase": True},
            "default_layout": {"mode": "center_crop", "x": 0.5, "y": 0.5, "zoom": 1.0},
            "timing": {"setup_padding_ms": 0, "ending_padding_ms": 250, "preserve_reaction": True},
            "export": {"folder_template": "{profile}/{source}", "filename_template": "{candidate}.mp4", "quality_crf": 19},
            "style_rubric": "Follow the demonstration and keep the work area in frame. Leave room for captions.",
            "known_faces": [], "known_voices": [], "performance_history": [],
        },
        "template_name": "Field Notes — Full 9:16 Green",
        "template": {"output": {"format": "portrait_9_16", "fps": 30}, "captions": {"font_family": "Arial Black", "font_size": 64, "primary_color": "#FFFFFF", "highlight_color": "#8ED957", "outline_color": "#000000", "outline_width": 5, "vertical_position": 50, "uppercase": True, "max_words_per_card": 3, "animation": "highlight", "animation_duration_ms": 120, "animation_intensity": 1.05}, "layout": {"mode": "center", "x": 0.5, "y": 0.5, "zoom": 1.0}, "export": {"quality_crf": 19}},
    },
    {
        "id": "deep-dive",
        "name": "Deep Dive",
        "description": "Context-first interview clips that explain a complex topic.",
        "accent": "#72F6D1",
        "config": {
            "schema_version": 1,
            "known_names": [],
            "vocabulary": [],
            "preferred_duration": {"min_seconds": 40, "target_seconds": 90, "max_seconds": 210},
            "ranking": {"instructions": "Prioritise complete, clearly attributed claims with a supporting example. Preserve necessary context and avoid sensational fragments without explanation.", "weights": {"hook": 0.18, "clarity": 0.25, "payoff": 0.14, "context": 0.25, "relevance": 0.18}},
            "caption_theme": {"id": "deep-dive-fade", "font": "Arial", "font_size": 68, "primary_color": "#F4FFFC", "highlight_color": "#72F6D1", "outline_color": "#081412", "outline_width": 6, "vertical_position": 0.76, "max_words_per_card": 7},
            "default_layout": {"mode": "background", "x": 0.5, "y": 0.48, "zoom": 1.0},
            "timing": {"setup_padding_ms": 1600, "ending_padding_ms": 1400, "preserve_reaction": False},
            "export": {"folder_template": "{profile}/{source}", "filename_template": "{candidate}.mp4", "quality_crf": 19},
            "known_faces": [], "known_voices": [], "performance_history": [],
        },
        "template_name": "Deep Dive — Signal Fade",
        "template": {"output": {"format": "portrait_9_16", "fps": 30}, "captions": {"font_family": "Arial", "font_size": 68, "primary_color": "#F4FFFC", "highlight_color": "#72F6D1", "outline_color": "#081412", "outline_width": 6, "vertical_position": 76, "uppercase": False, "max_words_per_card": 7, "animation": "fade", "animation_duration_ms": 170, "animation_intensity": 1.05}, "layout": {"mode": "background", "x": 0.5, "y": 0.48, "zoom": 1.0}, "export": {"quality_crf": 19}},
    },
    {
        "id": "stand-up-comedy", "name": "Stand-up Comedy",
        "description": "One comedian, full 9:16 stage tracking, complete jokes and yellow-highlight subtitles.",
        "accent": "#FFE14A", "config": STAND_UP_PROFILE_CONFIG,
        "template_name": STAND_UP_TEMPLATE_NAME, "template": STAND_UP_TEMPLATE_CONFIG,
    },
    {
        "id": "podcast-clips", "name": "Podcast Clips",
        "description": "General podcasts: 9:16 split-screen, face-led camera tracking and clean cyan-highlight captions.",
        "accent": "#59E1FF", "config": PODCAST_PROFILE_CONFIG,
        "template_name": PODCAST_TEMPLATE_NAME, "template": PODCAST_TEMPLATE_CONFIG,
    },
)


def _number(value: Any, name: str, minimum: float, maximum: float) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError) as exc:
        raise TemplateError(f"{name} must be a number") from exc
    if not minimum <= result <= maximum:
        raise TemplateError(f"{name} must be between {minimum:g} and {maximum:g}")
    return result


def _colour(value: Any, name: str) -> str:
    result = str(value).upper()
    if not re.fullmatch(r"#[0-9A-F]{6}", result):
        raise TemplateError(f"{name} must be a six-digit hex colour")
    return result


def _export_pattern(value: Any, name: str, default: str, *, folder: bool) -> str:
    result = " ".join(str(value if value is not None else default).split()).strip()
    maximum = 240 if folder else 160
    if not result or len(result) > maximum:
        raise TemplateError(f"{name} must be between 1 and {maximum} characters")
    if "\\" in result or (not folder and "/" in result):
        raise TemplateError(f"{name} must use placeholders and safe {'/' if folder else 'filename'} text")
    if folder and (result.startswith("/") or ":" in result or any(part in {"", ".", ".."} for part in result.split("/"))):
        raise TemplateError(f"{name} must be a relative folder inside the Clipzzz output directory")
    try:
        fields = []
        for _literal, field_name, format_spec, conversion in Formatter().parse(result):
            if field_name is not None:
                fields.append(field_name)
                if format_spec or conversion:
                    raise TemplateError(f"{name} does not support formatting modifiers")
    except ValueError as exc:
        raise TemplateError(f"{name} contains unmatched braces") from exc
    unknown = sorted(set(fields) - EXPORT_PLACEHOLDERS)
    if unknown:
        raise TemplateError(f"{name} contains unsupported placeholder {{{unknown[0]}}}")
    if not folder and not result.lower().endswith(".mp4"):
        result += ".mp4"
    return result


def _profile_number(value: Any, name: str, minimum: float, maximum: float) -> float:
    return _number(value, name, minimum, maximum)


def _profile_terms(value: Any, name: str, maximum: int = 200) -> list[str]:
    if not isinstance(value, list):
        raise TemplateError(f"{name} must be a list")
    if len(value) > maximum:
        raise TemplateError(f"{name} can contain at most {maximum} entries")
    result: list[str] = []
    seen: set[str] = set()
    for raw in value:
        item = " ".join(str(raw).split()).strip()[:120]
        if not item:
            continue
        key = item.casefold()
        if key not in seen:
            seen.add(key)
            result.append(item)
    return result


VALID_SHOW_LANGUAGES = {
    "auto", "en", "es", "fr", "de", "pt", "it", "nl", "pl", "ru", "uk", "tr",
    "ar", "hi", "ur", "ja", "ko", "zh", "vi", "id", "sv", "no", "da", "fi",
    "el", "he", "cs", "ro", "th",
}


def validate_profile_config(value: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise TemplateError("profile config must be an object")
    preferred = value.get("preferred_duration", {})
    ranking = value.get("ranking", {})
    layout = value.get("default_layout", {})
    timing = value.get("timing", {})
    if not all(isinstance(item, Mapping) for item in (preferred, ranking, layout, timing)):
        raise TemplateError("preferred_duration, ranking, default_layout and timing must be objects")

    minimum = int(_profile_number(preferred.get("min_seconds", 20), "preferred_duration.min_seconds", 5, 900))
    target = int(_profile_number(preferred.get("target_seconds", 55), "preferred_duration.target_seconds", 5, 900))
    maximum = int(_profile_number(preferred.get("max_seconds", 120), "preferred_duration.max_seconds", 5, 900))
    if not minimum <= target <= maximum:
        raise TemplateError("preferred duration must satisfy minimum ≤ target ≤ maximum")

    weights_raw = ranking.get("weights", {})
    if not isinstance(weights_raw, Mapping):
        raise TemplateError("ranking.weights must be an object")
    default_weights = {"hook": 0.25, "clarity": 0.2, "payoff": 0.25, "context": 0.1, "relevance": 0.2}
    weights = {key: _profile_number(weights_raw.get(key, fallback), f"ranking.weights.{key}", 0, 1) for key, fallback in default_weights.items()}
    if abs(sum(weights.values()) - 1.0) > 0.01:
        raise TemplateError("ranking weights must total 1.0 (100%)")
    instructions = " ".join(str(ranking.get("instructions", "")).split()).strip()[:4000]
    if not instructions:
        instructions = "Find viral, funny, exciting, and complete standalone moments."

    mode = str(layout.get("mode", "center_crop"))
    if mode not in {"center_crop", "background", "top_bottom", "lotr_story", "show_stack", "split_50_50", "three", "four"}:
        raise TemplateError(
            "default layout mode must be center_crop, background, top_bottom, show_stack, split_50_50, three or four"
        )

    if "speaker_chunks" in value and not isinstance(value["speaker_chunks"], bool):
        raise TemplateError("speaker_chunks must be true or false")
    ai_instructions_raw = value.get("ai_instructions")
    ai_instructions = str(ai_instructions_raw).strip()[:4000] if ai_instructions_raw is not None else None
    max_clip_raw = value.get("max_clip_seconds")
    if max_clip_raw in (None, "", 0):
        max_clip_seconds = None
    else:
        max_clip_seconds = int(_profile_number(max_clip_raw, "max_clip_seconds", 10, 900))

    normalized = dict(value)
    normalized.update({
        "schema_version": 1,
        "known_names": _profile_terms(value.get("known_names", []), "known_names"),
        "vocabulary": _profile_terms(value.get("vocabulary", []), "vocabulary"),
        "preferred_duration": {"min_seconds": minimum, "target_seconds": target, "max_seconds": maximum},
        "ranking": {"instructions": instructions, "weights": weights},
        "default_layout": {
            "mode": mode,
            "x": _profile_number(layout.get("x", 0.5), "default_layout.x", 0, 1),
            "y": _profile_number(layout.get("y", 0.5), "default_layout.y", 0, 1),
            "zoom": _profile_number(layout.get("zoom", 1), "default_layout.zoom", 1, 5),
        },
        "timing": {
            "setup_padding_ms": int(_profile_number(timing.get("setup_padding_ms", 800), "timing.setup_padding_ms", 0, 10000)),
            "ending_padding_ms": int(_profile_number(timing.get("ending_padding_ms", 1400), "timing.ending_padding_ms", 0, 10000)),
            "preserve_reaction": bool(timing.get("preserve_reaction", True)),
        },
    })
    if ai_instructions is not None:
        normalized["ai_instructions"] = ai_instructions
    if max_clip_raw is not None:
        normalized["max_clip_seconds"] = max_clip_seconds
    for key in ("caption_theme", "export"):
        if key in normalized and not isinstance(normalized[key], Mapping):
            raise TemplateError(f"{key} must be an object")
    if "spelling" in normalized:
        # "" / "american" = US English (color, realize); "british" = UK English (colour, realise).
        spelling_val = str(normalized["spelling"] or "").strip().lower()
        if spelling_val == "american":
            spelling_val = ""
        if spelling_val not in {"", "british"}:
            raise TemplateError("spelling must be american, british, or blank")
        normalized["spelling"] = spelling_val
    if "language" in normalized:
        lang_val = str(normalized["language"] or "en").strip().lower()
        if lang_val not in VALID_SHOW_LANGUAGES:
            raise TemplateError(f"unsupported language code: {lang_val}")
        normalized["language"] = lang_val
    if "translate_to_english" in normalized:
        effective_lang = str(normalized.get("language") or "en").strip().lower()
        normalized["translate_to_english"] = bool(normalized["translate_to_english"]) and effective_lang != "en"
    for key in ("known_faces", "known_voices", "performance_history"):
        if key in normalized and not isinstance(normalized[key], list):
            raise TemplateError(f"{key} must be a list")
    for folder_key in ("episode_library_folder", "watch_folder"):
        if folder_key in normalized:
            validated_folder = _validate_output_dir(normalized[folder_key])
            normalized[folder_key] = validated_folder or ""
    return normalized


def _validate_output_dir(value: Any) -> str | None:
    if value is None:
        return None
    raw = str(value).strip()
    if not raw:
        return None
    if len(raw) > 500 or "\x00" in raw or "\n" in raw or "\r" in raw:
        raise TemplateError("export.output_dir must be a valid folder path")
    if raw.startswith("\\\\") or raw.startswith("//"):
        raise TemplateError("export.output_dir cannot be a network UNC path; choose a local folder")
    candidate = Path(raw).expanduser()
    if not candidate.is_absolute():
        raise TemplateError("export.output_dir must be a full folder path on your PC")
    try:
        resolved = candidate.resolve()
    except OSError as exc:
        raise TemplateError("export.output_dir must be a valid local folder path") from exc
    if str(resolved).startswith("\\\\"):
        raise TemplateError("export.output_dir cannot resolve to a network UNC path; choose a local folder")
    if resolved == resolved.parent:
        raise TemplateError("export.output_dir cannot be a bare drive root; choose a folder inside it")
    lower = str(resolved).lower().rstrip("\\/")
    blocked_prefixes = ("c:\\windows", "c:\\program files", "c:\\program files (x86)", "c:\\programdata")
    if any(lower == prefix or lower.startswith(prefix + "\\") for prefix in blocked_prefixes):
        raise TemplateError("export.output_dir cannot point inside a Windows system folder")
    return str(resolved)


def _validate_logo(raw: Any) -> dict[str, Any] | None:
    if raw is None:
        return None
    if not isinstance(raw, Mapping):
        raise TemplateError("logo must be an object")
    asset = str(raw.get("asset") or "").strip()
    if not asset:
        return None
    if len(asset) > 500 or "\x00" in asset or "\n" in asset or "\r" in asset or asset.startswith("\\\\") or asset.startswith("//"):
        raise TemplateError("logo.asset must be a valid local image path")
    asset_path = Path(asset)
    if ".." in asset_path.parts:
        raise TemplateError("logo.asset cannot contain parent path traversal")
    filename = str(raw.get("filename") or asset_path.name).strip()
    ext = Path(filename).suffix.lower()
    if Path(filename).name != filename or asset_path.name != filename or ext not in {".png", ".jpg", ".jpeg", ".webp"}:
        raise TemplateError("logo.filename must be a PNG, JPG, or WebP filename")
    return {
        "asset": asset,
        "filename": filename,
        "url": f"/api/brand-logos/{filename}",
        "x": round(_number(raw.get("x", 50), "logo.x", 0, 100), 2),
        "y": round(_number(raw.get("y", 14), "logo.y", 0, 100), 2),
        "width": round(_number(raw.get("width", 22), "logo.width", 5, 80), 2),
        "opacity": round(_number(raw.get("opacity", 0.95), "logo.opacity", 0.1, 1.0), 2),
        "enabled": bool(raw.get("enabled", True)),
    }


def validate_template_config(value: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise TemplateError("template config must be an object")
    output = value.get("output", {})
    captions = value.get("captions", {})
    layout = value.get("layout", {})
    export = value.get("export", {})
    if not all(isinstance(item, Mapping) for item in (output, captions, layout, export)):
        raise TemplateError("output, captions, layout and export must be objects")

    output_format = str(output.get("format", "portrait_9_16"))
    # Older editor builds used `source`/`original` for the unchanged source
    # ratio. Brand templates need a concrete social format, so keep those
    # clients compatible instead of rejecting an otherwise valid save.
    if output_format in {"source", "original"}:
        try:
            source_width = float(output.get("width", 0))
            source_height = float(output.get("height", 0))
        except (TypeError, ValueError):
            source_width = source_height = 0
        if source_width > 0 and source_height > 0:
            source_ratio = source_width / source_height
            output_format = min(
                VALID_FORMATS,
                key=lambda item: abs(source_ratio - (VALID_FORMATS[item][0] / VALID_FORMATS[item][1])),
            )
        else:
            output_format = "landscape_16_9"
    if output_format not in VALID_FORMATS:
        raise TemplateError(f"output format must be one of {sorted(VALID_FORMATS)}")
    width, height = resolve_output_dimensions(output_format, output)
    fps = int(_number(output.get("fps", 30), "output.fps", 24, 60))

    font_family = " ".join(str(captions.get("font_family", "Arial Black")).split())[:100]
    if not font_family:
        raise TemplateError("captions.font_family cannot be blank")
    if "," in font_family:
        raise TemplateError("captions.font_family cannot contain commas because ASS uses commas as style separators")
    animation = str(captions.get("animation", "highlight"))
    if animation not in VALID_ANIMATIONS:
        raise TemplateError(f"caption animation must be one of {sorted(VALID_ANIMATIONS)}")
    mode = str(layout.get("mode", "center"))
    if mode not in VALID_LAYOUTS:
        raise TemplateError(f"layout mode must be one of {sorted(VALID_LAYOUTS)}")

    layout_obj: dict[str, Any] = {
        "mode": mode,
        "x": _number(layout.get("x", 0.5), "layout.x", 0, 1),
        "y": _number(layout.get("y", 0.5), "layout.y", 0, 1),
        "zoom": _number(layout.get("zoom", 1), "layout.zoom", 1, 5),
    }
    allowed_raw = layout.get("allowed_modes")
    if allowed_raw is not None:
        if not isinstance(allowed_raw, list):
            raise TemplateError("layout.allowed_modes must be a list")
        cleaned_allowed: list[str] = []
        for raw_mode in allowed_raw:
            item_mode = str(raw_mode)
            if item_mode not in VALID_LAYOUTS:
                raise TemplateError(f"layout.allowed_modes must only contain {sorted(VALID_LAYOUTS)}")
            if item_mode not in cleaned_allowed:
                cleaned_allowed.append(item_mode)
        if mode not in cleaned_allowed:
            cleaned_allowed.insert(0, mode)
        layout_obj["allowed_modes"] = cleaned_allowed

    export_obj: dict[str, Any] = {
        "quality_crf": int(_number(export.get("quality_crf", 19), "export.quality_crf", 12, 35)),
        "folder_template": _export_pattern(export.get("folder_template"), "export.folder_template", "{profile}/{source}", folder=True),
        "filename_template": _export_pattern(export.get("filename_template"), "export.filename_template", "{candidate}.mp4", folder=False),
    }
    output_dir = _validate_output_dir(export.get("output_dir"))
    if output_dir:
        export_obj["output_dir"] = output_dir

    logo_obj = _validate_logo(value.get("logo"))

    result: dict[str, Any] = {
        "schema_version": 1,
        "output": {"format": output_format, "width": width, "height": height, "fps": fps},
        "captions": {
            "font_family": font_family,
            "font_size": _number(captions.get("font_size", 54), "captions.font_size", 16, 160),
            "primary_color": _colour(captions.get("primary_color", "#FFFFFF"), "captions.primary_color"),
            "highlight_color": _colour(captions.get("highlight_color", "#B8FF3D"), "captions.highlight_color"),
            "outline_color": _colour(captions.get("outline_color", "#101319"), "captions.outline_color"),
            "outline_width": _number(captions.get("outline_width", 6), "captions.outline_width", 0, 20),
            "vertical_position": _number(captions.get("vertical_position", 72), "captions.vertical_position", 0, 100),
            "uppercase": bool(captions.get("uppercase", False)),
            "max_words_per_card": int(_number(captions.get("max_words_per_card", 6), "captions.max_words_per_card", 1, 12)),
            "animation": animation,
            "animation_duration_ms": int(_number(captions.get("animation_duration_ms", 120), "captions.animation_duration_ms", 0, 1000)),
            "animation_intensity": _number(captions.get("animation_intensity", 1.1), "captions.animation_intensity", 1, 1.5),
        },
        "layout": layout_obj,
        "export": export_obj,
    }
    if logo_obj is not None:
        result["logo"] = logo_obj
    return result


class TemplateService:
    def __init__(self, db: Database) -> None:
        self.db = db

    @staticmethod
    def config_from_timeline(timeline: Mapping[str, Any]) -> dict[str, Any]:
        """Capture only reusable presentation/output fields from a clip timeline."""

        if not isinstance(timeline, Mapping):
            raise TemplateError("clip timeline must be an object")
        output = timeline.get("output", {})
        captions = timeline.get("captions", {})
        style = captions.get("style", {}) if isinstance(captions, Mapping) else {}
        crop = timeline.get("crop", {})
        export = timeline.get("export", {})
        if not all(isinstance(item, Mapping) for item in (output, style, crop, export)):
            raise TemplateError("clip presentation settings are invalid")
        return validate_template_config({
            "output": {
                "format": output.get("format", "portrait_9_16"),
                **({"width": output.get("width")} if output.get("width") is not None else {}),
                **({"height": output.get("height")} if output.get("height") is not None else {}),
                "fps": output.get("fps", 30),
            },
            "captions": {
                "font_family": style.get("fontFamily", "Arial Black"),
                "font_size": style.get("fontSize", 54),
                "primary_color": style.get("color", "#FFFFFF"),
                "highlight_color": style.get("highlightColor", "#B8FF3D"),
                "outline_color": style.get("outlineColor", "#101319"),
                "outline_width": style.get("outlineWidth", 6),
                "vertical_position": style.get("verticalPosition", 72),
                "uppercase": style.get("uppercase", False),
                "max_words_per_card": style.get("maxWordsPerCard", 6),
                "animation": style.get("animation", "highlight"),
                "animation_duration_ms": style.get("animationDurationMs", 120),
                "animation_intensity": style.get("animationIntensity", 1.1),
            },
            "layout": {
                "mode": timeline.get("layout", "center"),
                "x": crop.get("x", 0.5),
                "y": crop.get("y", 0.5),
                "zoom": crop.get("zoom", 1),
            },
            "export": {
                "quality_crf": export.get("quality", 19),
                "folder_template": export.get("folderTemplate", "{profile}/{source}"),
                "filename_template": export.get("filenameTemplate", "{candidate}.mp4"),
                **({"output_dir": export.get("outputDir") or export.get("output_dir")} if (export.get("outputDir") or export.get("output_dir")) else {}),
            },
            **({"logo": timeline["brand_logo"]} if isinstance(timeline.get("brand_logo"), Mapping) and timeline["brand_logo"].get("asset") else {}),
        })

    @staticmethod
    def _record(row: Mapping[str, Any]) -> dict[str, Any]:
        archived_at = row.get("archived_at")
        return {
            "id": row["id"],
            "profile_id": row["profile_id"],
            "slug": row["slug"],
            "name": row["name"],
            "config": validate_template_config(json.loads(row["config_json"])),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "archived_at": archived_at,
            "archived": bool(archived_at),
        }

    def list(self, profile_id: str | None = None, include_archived: bool = False) -> list[dict[str, Any]]:
        archive_clause = "" if include_archived else " AND archived_at IS NULL"
        if profile_id:
            rows = self.db.query_all(
                f"SELECT * FROM clip_templates WHERE profile_id=?{archive_clause} ORDER BY archived_at IS NOT NULL, created_at, name",
                (profile_id,),
            )
        else:
            rows = self.db.query_all(
                f"SELECT * FROM clip_templates WHERE 1=1{archive_clause} ORDER BY profile_id, archived_at IS NOT NULL, created_at, name"
            )
        return [self._record(row) for row in rows]

    def _preset_template(self, preset: Mapping[str, Any]) -> dict[str, Any]:
        base_profile_id = str(preset.get("base_profile_id") or "").strip()
        if base_profile_id:
            profile = self.db.query_one("SELECT default_template_id FROM page_profiles WHERE id=?", (base_profile_id,))
            row = self.db.query_one(
                "SELECT config_json FROM clip_templates WHERE id=? AND archived_at IS NULL",
                (profile.get("default_template_id"),),
            ) if profile and profile.get("default_template_id") else None
            if row:
                return validate_template_config(json.loads(row["config_json"]))
            if not preset.get("template"):
                raise TemplateError(f"{preset['name']} preset source is unavailable")
        return validate_template_config(preset.get("template", {}))

    def list_profile_presets(self) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        for item in PROFILE_PRESETS:
            template = self._preset_template(item)
            captions = template["captions"]
            output = template["output"]
            layout = template["layout"]
            export = template["export"]
            result.append({
                "id": item["id"], "name": item["name"], "description": item["description"],
                "accent": item["accent"], "template_name": item["template_name"],
                "summary": {
                    "font": captions["font_family"], "animation": captions["animation"],
                    "format": output["format"], "layout": layout["mode"], "quality": export["quality_crf"],
                    "font_size": captions["font_size"],
                    "primary_color": captions["primary_color"],
                    "highlight_color": captions["highlight_color"],
                    "outline_color": captions["outline_color"],
                    "uppercase": captions["uppercase"],
                    "vertical_position": captions["vertical_position"],
                },
            })
        return result

    def get(self, template_id: str, include_archived: bool = False) -> dict[str, Any]:
        row = self.db.query_one(
            "SELECT * FROM clip_templates WHERE id=?" + ("" if include_archived else " AND archived_at IS NULL"),
            (template_id,),
        )
        if not row:
            raise TemplateError("clip template not found")
        return self._record(row)

    def archive(self, template_id: str) -> dict[str, Any]:
        row = self.db.query_one("SELECT * FROM clip_templates WHERE id=?", (template_id,))
        if not row:
            raise TemplateError("clip template not found")
        if row.get("archived_at"):
            return self._record(row)
        profile = self.db.query_one("SELECT default_template_id FROM page_profiles WHERE id=?", (row["profile_id"],))
        if profile and profile.get("default_template_id") == template_id:
            raise TemplateError("the default template cannot be archived; choose another default first")
        active_count = self.db.query_one(
            "SELECT COUNT(*) AS count FROM clip_templates WHERE profile_id=? AND archived_at IS NULL",
            (row["profile_id"],),
        )
        if not active_count or int(active_count["count"]) <= 1:
            raise TemplateError("a page must keep at least one active template")
        self.db.execute(
            "UPDATE clip_templates SET archived_at=CURRENT_TIMESTAMP, updated_at=CURRENT_TIMESTAMP WHERE id=? AND archived_at IS NULL",
            (template_id,),
        )
        archived = self.db.query_one("SELECT * FROM clip_templates WHERE id=?", (template_id,))
        if not archived:
            raise TemplateError("template archive did not persist")
        return self._record(archived)

    def unarchive(self, template_id: str) -> dict[str, Any]:
        row = self.db.query_one("SELECT * FROM clip_templates WHERE id=?", (template_id,))
        if not row:
            raise TemplateError("clip template not found")
        if not row.get("archived_at"):
            return self._record(row)
        self.db.execute(
            "UPDATE clip_templates SET archived_at=NULL, updated_at=CURRENT_TIMESTAMP WHERE id=? AND archived_at IS NOT NULL",
            (template_id,),
        )
        return self.get(template_id)

    @staticmethod
    def _snapshot(connection: Any, template_id: str, name: str, config_json: str, actor: str, reason: str) -> int:
        if actor not in {"human_ui", "agent", "system"}:
            raise TemplateError("template revision actor is invalid")
        row = connection.execute(
            "SELECT COALESCE(MAX(revision),0) AS revision FROM clip_template_revisions WHERE template_id=?",
            (template_id,),
        ).fetchone()
        revision = int(row["revision"]) + 1
        connection.execute(
            """INSERT INTO clip_template_revisions(id,template_id,revision,name,config_json,actor,reason)
            VALUES (?,?,?,?,?,?,?)""",
            (f"template-revision-{uuid4().hex}", template_id, revision, name, config_json, actor, reason[:300]),
        )
        return revision

    @staticmethod
    def _revision_changes(previous: Mapping[str, Any] | None, current: Mapping[str, Any]) -> list[str]:
        if previous is None:
            return ["Initial version"]
        changes: list[str] = []
        if previous["name"] != current["name"]:
            changes.append("Template name")
        previous_config = json.loads(previous["config_json"])
        current_config = json.loads(current["config_json"])
        labels = {
            "output": "Format and frame rate",
            "captions": "Caption styling",
            "layout": "Video layout and crop",
            "export": "Export defaults",
            "logo": "Brand logo",
        }
        for key, label in labels.items():
            if previous_config.get(key) != current_config.get(key):
                changes.append(label)
        if previous_config.get("schema_version") != current_config.get("schema_version"):
            changes.append("Template schema")
        return changes or ["No visual change"]

    def list_revisions(self, template_id: str) -> list[dict[str, Any]]:
        current = self.db.query_one("SELECT * FROM clip_templates WHERE id=?", (template_id,))
        if not current:
            raise TemplateError("clip template not found")
        rows = self.db.query_all(
            "SELECT * FROM clip_template_revisions WHERE template_id=? ORDER BY revision",
            (template_id,),
        )
        latest_revision = max((int(row["revision"]) for row in rows), default=0)
        result: list[dict[str, Any]] = []
        previous: Mapping[str, Any] | None = None
        for row in rows:
            result.append({
                "id": row["id"],
                "template_id": row["template_id"],
                "revision": int(row["revision"]),
                "name": row["name"],
                "config": json.loads(row["config_json"]),
                "actor": row["actor"],
                "reason": row["reason"],
                "created_at": row["created_at"],
                "is_current": int(row["revision"]) == latest_revision and row["name"] == current["name"] and row["config_json"] == current["config_json"],
                "changes": self._revision_changes(previous, row),
            })
            previous = row
        return list(reversed(result))

    def create_in_transaction(
        self,
        connection: Any,
        profile_id: str,
        name: str,
        config: Mapping[str, Any],
        make_default: bool = False,
        *,
        actor: str = "human_ui",
        reason: str = "Template created",
    ) -> dict[str, Any]:
        if not connection.execute("SELECT id FROM page_profiles WHERE id=?", (profile_id,)).fetchone():
            raise TemplateError("profile not found")
        clean_name = " ".join(name.split()).strip()[:100]
        if not clean_name:
            raise TemplateError("template name cannot be blank")
        template_id = f"template-{uuid4().hex}"
        slug_base = re.sub(r"[^a-z0-9]+", "-", clean_name.lower()).strip("-") or "template"
        slug = f"{slug_base}-{template_id[-6:]}"
        normalized = validate_template_config(config)
        serialized = canonical_json(normalized)
        connection.execute(
            "INSERT INTO clip_templates(id,profile_id,slug,name,config_json) VALUES (?,?,?,?,?)",
            (template_id, profile_id, slug, clean_name, serialized),
        )
        self._snapshot(connection, template_id, clean_name, serialized, actor, reason)
        if make_default:
            connection.execute(
                "UPDATE page_profiles SET default_template_id=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                (template_id, profile_id),
            )
        row = connection.execute("SELECT * FROM clip_templates WHERE id=?", (template_id,)).fetchone()
        if not row:
            raise TemplateError("template creation did not persist")
        return self._record(dict(row))

    def create(
        self,
        profile_id: str,
        name: str,
        config: Mapping[str, Any],
        make_default: bool = False,
        *,
        actor: str = "human_ui",
        reason: str = "Template created",
    ) -> dict[str, Any]:
        with self.db.transaction() as connection:
            return self.create_in_transaction(
                connection, profile_id, name, config, make_default, actor=actor, reason=reason,
            )

    def update(
        self,
        template_id: str,
        name: str,
        config: Mapping[str, Any],
        *,
        actor: str = "human_ui",
        reason: str = "Template saved",
        expected_name: str | None = None,
        expected_config: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        clean_name = " ".join(name.split()).strip()[:100]
        if not clean_name:
            raise TemplateError("template name cannot be blank")
        normalized = validate_template_config(config)
        serialized = canonical_json(normalized)
        expected_serialized = canonical_json(validate_template_config(expected_config)) if expected_config is not None else None
        with self.db.transaction() as connection:
            existing = connection.execute(
                "SELECT * FROM clip_templates WHERE id=? AND archived_at IS NULL", (template_id,)
            ).fetchone()
            if not existing:
                raise TemplateError("clip template not found")
            if expected_name is not None and existing["name"] != expected_name:
                raise TemplateError("template changed after preview")
            existing_semantic = canonical_json(validate_template_config(json.loads(existing["config_json"])))
            if expected_serialized is not None and existing_semantic != expected_serialized:
                raise TemplateError("template changed after preview")
            if existing["name"] != clean_name or existing["config_json"] != serialized:
                connection.execute(
                    "UPDATE clip_templates SET name=?, config_json=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                    (clean_name, serialized, template_id),
                )
                self._snapshot(connection, template_id, clean_name, serialized, actor, reason)
        return self.get(template_id)

    def restore(self, template_id: str, revision: int, actor: str = "human_ui") -> dict[str, Any]:
        source = self.db.query_one(
            "SELECT * FROM clip_template_revisions WHERE template_id=? AND revision=?",
            (template_id, revision),
        )
        if not source:
            raise TemplateError("template revision not found")
        before = self.get(template_id)
        restored = before["name"] != source["name"] or canonical_json(before["config"]) != source["config_json"]
        template = self.update(
            template_id,
            source["name"],
            json.loads(source["config_json"]),
            actor=actor,
            reason=f"Restored template version {revision}",
        )
        latest = self.list_revisions(template_id)[0]
        return {
            "template": template,
            "restored": restored,
            "source_revision": revision,
            "created_revision": latest["revision"],
            "message": (
                f"Restored version {revision} as new version {latest['revision']}. Existing clip timelines were not changed."
                if restored else f"Version {revision} already matches the saved template. No new version was created."
            ),
        }

    def duplicate(self, template_id: str, name: str | None = None, make_default: bool = False) -> dict[str, Any]:
        source = self.get(template_id)
        if name is None:
            root_name = re.sub(r"\s+(?:—\s*)?Copy(?:\s+\d+)?$", "", source["name"], flags=re.IGNORECASE).strip() or source["name"]
            existing_names = {
                str(item["name"]).casefold()
                for item in self.db.query_all("SELECT name FROM clip_templates WHERE profile_id=?", (source["profile_id"],))
            }
            copy_number = 1
            while True:
                suffix = " — Copy" if copy_number == 1 else f" — Copy {copy_number}"
                copy_name = f"{root_name[:100 - len(suffix)].rstrip()}{suffix}"
                if copy_name.casefold() not in existing_names:
                    break
                copy_number += 1
        else:
            copy_name = " ".join(name.split()).strip()[:100]
        return self.create(source["profile_id"], copy_name, source["config"], make_default, reason=f"Duplicated from {source['name']}")

    def copy_to_profile(self, template_id: str, target_profile_id: str, name: str | None = None, make_default: bool = False) -> dict[str, Any]:
        source = self.get(template_id)
        if not self.db.query_one("SELECT id FROM page_profiles WHERE id=?", (target_profile_id,)):
            raise TemplateError("target profile not found")
        copy_name = " ".join((name or source["name"]).split()).strip()[:100]
        return self.create(target_profile_id, copy_name, source["config"], make_default, reason=f"Copied from {source['name']}")

    def set_default(self, profile_id: str, template_id: str) -> dict[str, Any]:
        row = self.db.query_one("SELECT * FROM clip_templates WHERE id=? AND profile_id=? AND archived_at IS NULL", (template_id, profile_id))
        if not row:
            raise TemplateError("template does not belong to this profile")
        self.db.execute("UPDATE page_profiles SET default_template_id=?, updated_at=CURRENT_TIMESTAMP WHERE id=?", (template_id, profile_id))
        return self._record(row)

    def update_profile_config(self, profile_id: str, config: Mapping[str, Any]) -> dict[str, Any]:
        if not self.db.query_one("SELECT id FROM page_profiles WHERE id=?", (profile_id,)):
            raise TemplateError("profile not found")
        normalized = validate_profile_config(config)
        self.db.execute(
            "UPDATE page_profiles SET config_json=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (canonical_json(normalized), profile_id),
        )
        updated = self.db.query_one("SELECT * FROM page_profiles WHERE id=?", (profile_id,))
        if not updated:
            raise TemplateError("profile update did not persist")
        return updated

    def create_profile(
        self, name: str, base_profile_id: str, *, template_name: str | None = None,
        reason: str = "Created with page",
    ) -> dict[str, Any]:
        clean_name = " ".join(name.split()).strip()[:100]
        if not clean_name:
            raise TemplateError("page name cannot be blank")
        base = self.db.query_one("SELECT * FROM page_profiles WHERE id=?", (base_profile_id,))
        if not base:
            raise TemplateError("base profile not found")
        source_template = None
        if base.get("default_template_id"):
            source_template = self.db.query_one("SELECT * FROM clip_templates WHERE id=? AND archived_at IS NULL", (base["default_template_id"],))
        if not source_template:
            raise TemplateError("base profile has no default clip template")

        suffix = uuid4().hex
        profile_id = f"profile-{suffix}"
        slug_base = re.sub(r"[^a-z0-9]+", "-", clean_name.lower()).strip("-") or "page"
        profile_slug = f"{slug_base}-{suffix[-6:]}"
        template_id = f"template-{uuid4().hex}"
        template_slug = f"{slug_base}-default-{template_id[-6:]}"
        created_template_name = " ".join((template_name or f"{clean_name} — Default").split()).strip()[:100]
        normalized_template = validate_template_config(json.loads(source_template["config_json"]))
        corrections = self.db.query_all(
            "SELECT incorrect,replacement FROM spelling_dictionary WHERE profile_id=? ORDER BY id", (base_profile_id,)
        )

        with self.db.transaction() as connection:
            connection.execute(
                "INSERT INTO page_profiles(id,slug,name,config_json,default_template_id) VALUES (?,?,?,?,NULL)",
                (profile_id, profile_slug, clean_name, base["config_json"]),
            )
            connection.execute(
                "INSERT INTO clip_templates(id,profile_id,slug,name,config_json) VALUES (?,?,?,?,?)",
                (template_id, profile_id, template_slug, created_template_name, canonical_json(normalized_template)),
            )
            self._snapshot(connection, template_id, created_template_name, canonical_json(normalized_template), "human_ui", reason)
            connection.execute(
                "UPDATE page_profiles SET default_template_id=? WHERE id=?",
                (template_id, profile_id),
            )
            for correction in corrections:
                connection.execute(
                    "INSERT INTO spelling_dictionary(profile_id,incorrect,replacement,use_count) VALUES (?,?,?,0)",
                    (profile_id, correction["incorrect"], correction["replacement"]),
                )
        created = self.db.query_one("SELECT * FROM page_profiles WHERE id=?", (profile_id,))
        if not created:
            raise TemplateError("page profile did not persist")
        return created

    def create_profile_from_preset(self, name: str, preset_id: str) -> dict[str, Any]:
        clean_name = " ".join(name.split()).strip()[:100]
        if not clean_name:
            raise TemplateError("page name cannot be blank")
        preset = next((item for item in PROFILE_PRESETS if item["id"] == preset_id), None)
        if not preset:
            raise TemplateError("page preset not found")
        base_profile_id = str(preset.get("base_profile_id") or "").strip()
        if base_profile_id and self.db.query_one("SELECT id FROM page_profiles WHERE id=?", (base_profile_id,)):
            return self.create_profile(
                clean_name, base_profile_id, template_name=str(preset["template_name"]),
                reason=f"Created from {preset['name']} preset",
            )
        suffix = uuid4().hex
        profile_id = f"profile-{suffix}"
        slug_base = re.sub(r"[^a-z0-9]+", "-", clean_name.lower()).strip("-") or "page"
        template_id = f"template-{uuid4().hex}"
        normalized_template = self._preset_template(preset)
        with self.db.transaction() as connection:
            connection.execute(
                "INSERT INTO page_profiles(id,slug,name,config_json,default_template_id) VALUES (?,?,?,?,NULL)",
                (profile_id, f"{slug_base}-{suffix[-6:]}", clean_name, canonical_json(preset["config"])),
            )
            connection.execute(
                "INSERT INTO clip_templates(id,profile_id,slug,name,config_json) VALUES (?,?,?,?,?)",
                (template_id, profile_id, f"{slug_base}-default-{template_id[-6:]}", preset["template_name"], canonical_json(normalized_template)),
            )
            self._snapshot(connection, template_id, preset["template_name"], canonical_json(normalized_template), "human_ui", f"Created from {preset['name']} preset")
            connection.execute("UPDATE page_profiles SET default_template_id=? WHERE id=?", (template_id, profile_id))
        created = self.db.query_one("SELECT * FROM page_profiles WHERE id=?", (profile_id,))
        if not created:
            raise TemplateError("page profile did not persist")
        return created
