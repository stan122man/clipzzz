"""AI Brand Template Builder — inspects uploaded reel screenshots/videos + notes
and generates a complete, validated Clipzzz brand template using the user's
connected AI provider (Claude, ChatGPT/Codex, Gemini, Grok, or Local Vision AI).
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Mapping, Optional
from uuid import uuid4

from PIL import Image, ImageDraw, ImageOps

from ..config import AppConfig
from . import (
    claude_runner,
    fonts as font_service,
    frontier_accounts,
    gemini_runner,
    grok_runner,
    model_catalog,
    openai_compat_runner,
    templates as template_service,
    usage_analytics,
)

_LOG = logging.getLogger(__name__)
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp"}
VIDEO_EXTENSIONS = {".mp4", ".mov", ".mkv", ".webm", ".m4v"}
ALLOWED_REFERENCE_EXTENSIONS = IMAGE_EXTENSIONS | VIDEO_EXTENSIONS
MAX_IMAGE_REFERENCE_BYTES = 25 * 1024 * 1024
MAX_VIDEO_REFERENCE_BYTES = 200 * 1024 * 1024
MAX_REFERENCES_PER_REQUEST = 4
MAX_KEPT_REFERENCES = 40

_CLAUDE_DISALLOWED_ALL = (
    "Bash,BashOutput,KillShell,Read,Write,Edit,MultiEdit,NotebookEdit,Glob,Grep,"
    "WebFetch,WebSearch,Task,TodoWrite,ExitPlanMode,EnterPlanMode,Skill"
)

_LAYOUT_ALIASES = {
    "fill": "center",
    "center_crop": "center",
    "centre_crop": "center",
    "full": "center",
    "fit": "background",
    "wide": "background",
    "blur": "background",
    "split": "split_50_50",
    "50/50": "split_50_50",
    "50_50": "split_50_50",
    "split_screen": "split_50_50",
    "3_panel": "three",
    "three_panels": "three",
    "3_panels": "three",
    "4_panel": "four",
    "four_panels": "four",
    "4_panels": "four",
}

_ANIMATION_ALIASES = {
    "static": "none",
    "off": "none",
    "karaoke": "highlight",
    "word_highlight": "highlight",
    "word": "highlight",
    "bounce": "pop",
    "scale": "pop",
    "zoom": "pop",
    "smooth": "fade",
    "slide": "slide_left",
}

_FORMAT_ALIASES = {
    "9:16": "portrait_9_16",
    "vertical": "portrait_9_16",
    "portrait": "portrait_9_16",
    "4:5": "portrait_4_5",
    "1:1": "square_1_1",
    "square": "square_1_1",
    "16:9": "landscape_16_9",
    "landscape": "landscape_16_9",
    "horizontal": "landscape_16_9",
}

_PRIORITY_FONTS = (
    "Arial Black",
    "Impact",
    "Montserrat",
    "Montserrat ExtraBold",
    "Montserrat Bold",
    "Bebas Neue",
    "Poppins",
    "Anton",
    "Inter",
    "Roboto",
    "Oswald",
    "Bangers",
    "Komika Axis",
    "The Bold Font",
    "Futura",
    "Helvetica",
    "Arial",
    "Segoe UI",
    "Georgia",
    "Trebuchet MS",
    "Verdana",
    "Tahoma",
    "Calibri",
    "Cambria",
    "Times New Roman",
)


class TemplateBuilderError(RuntimeError):
    pass


def _refs_dir(config: AppConfig) -> Path:
    root = (config.cache_dir / "template-ai-refs").resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root


def _prune_old_refs(root: Path) -> None:
    def _safe_mtime(path: Path) -> float:
        try:
            return path.stat().st_mtime
        except OSError:
            return 0.0

    metas = sorted(root.glob("ref-*.json"), key=_safe_mtime, reverse=True)
    for stale in metas[MAX_KEPT_REFERENCES:]:
        stem = stale.stem
        for sibling in root.glob(f"{stem}*"):
            sibling.unlink(missing_ok=True)


def _probe_video(config: AppConfig, video_path: Path) -> dict[str, Any]:
    cmd = [
        config.ffprobe_path,
        "-v",
        "error",
        "-select_streams",
        "v:0",
        "-show_entries",
        "stream=width,height,r_frame_rate,avg_frame_rate:format=duration",
        "-of",
        "json",
        str(video_path),
    ]
    result = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
        creationflags=_NO_WINDOW,
        stdin=subprocess.DEVNULL,
    )
    if result.returncode != 0:
        raise TemplateBuilderError("Could not read video metadata from that file.")
    try:
        payload = json.loads(result.stdout or "{}")
    except json.JSONDecodeError as exc:
        raise TemplateBuilderError("Could not parse video metadata.") from exc
    streams = payload.get("streams") or []
    stream = streams[0] if streams and isinstance(streams[0], dict) else {}
    fmt = payload.get("format") if isinstance(payload.get("format"), dict) else {}
    width = int(stream.get("width") or 0)
    height = int(stream.get("height") or 0)
    duration = float(fmt.get("duration") or 0.0)
    fps = 30.0
    for key in ("avg_frame_rate", "r_frame_rate"):
        raw = str(stream.get(key) or "")
        if "/" in raw:
            num, den = raw.split("/", 1)
            try:
                n, d = float(num), float(den)
                if d > 0 and 1 <= (n / d) <= 120:
                    fps = n / d
                    break
            except ValueError:
                pass
        elif raw:
            try:
                val = float(raw)
                if 1 <= val <= 120:
                    fps = val
                    break
            except ValueError:
                pass
    if width <= 0 or height <= 0:
        raise TemplateBuilderError("That file does not contain a readable video track.")
    return {"width": width, "height": height, "fps": round(fps, 2), "duration": round(duration, 2)}


def _extract_video_frame(config: AppConfig, video_path: Path, timestamp: float, output_jpg: Path) -> bool:
    cmd = [
        config.ffmpeg_path,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-ss",
        f"{max(0.0, timestamp):.3f}",
        "-i",
        str(video_path),
        "-frames:v",
        "1",
        "-vf",
        "scale='min(900,iw)':'min(900,ih)':force_original_aspect_ratio=decrease",
        "-q:v",
        "3",
        str(output_jpg),
    ]
    res = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
        creationflags=_NO_WINDOW,
        stdin=subprocess.DEVNULL,
    )
    return res.returncode == 0 and output_jpg.is_file() and output_jpg.stat().st_size > 0


def _stitch_contact_sheet(frame_paths: list[tuple[str, Path]], out_path: Path) -> None:
    loaded: list[tuple[str, Image.Image]] = []
    try:
        for label, path in frame_paths:
            with Image.open(path) as img:
                loaded.append((label, ImageOps.exif_transpose(img).convert("RGB")))
        if not loaded:
            raise TemplateBuilderError("No readable video frames were extracted.")
        if len(loaded) == 1:
            img = loaded[0][1]
            img.thumbnail((960, 960), Image.Resampling.LANCZOS)
            img.save(out_path, format="JPEG", quality=88)
            return

        # Keep each panel crisp (~360px wide x 640px tall for vertical reels) in one row.
        panel_w = 360
        panel_h = 640
        pad = 12
        header_h = 26
        total_w = pad + len(loaded) * (panel_w + pad)
        total_h = header_h + panel_h + pad * 2
        sheet = Image.new("RGB", (total_w, total_h), "#0c1018")
        draw = ImageDraw.Draw(sheet)
        for idx, (label, img) in enumerate(loaded):
            x = pad + idx * (panel_w + pad)
            draw.text((x + 4, 6), label, fill="#e2e8f0")
            fitted = ImageOps.contain(img, (panel_w, panel_h), Image.Resampling.LANCZOS)
            ox = x + (panel_w - fitted.width) // 2
            oy = header_h + pad + (panel_h - fitted.height) // 2
            sheet.paste(fitted, (ox, oy))
        sheet.save(out_path, format="JPEG", quality=88)
    finally:
        for _, img in loaded:
            img.close()


def save_reference_upload(config: AppConfig, filename: str, data: bytes) -> dict[str, Any]:
    """Ingest a user-uploaded reference screenshot or example reel video.

    Extracts crisp JPEG frames (and a 3-panel contact sheet for videos) so the
    AI can inspect typography, colours, layout, and animation without keeping
    huge raw video files around.
    """
    clean_name = Path(filename or "reference").name.strip() or "reference"
    ext = Path(clean_name).suffix.lower()
    if ext not in ALLOWED_REFERENCE_EXTENSIONS:
        raise TemplateBuilderError(
            "Upload PNG, JPG, WebP screenshots or MP4, MOV, MKV, WebM example reels."
        )
    if not data:
        raise TemplateBuilderError("Uploaded reference file is empty.")
    is_video = ext in VIDEO_EXTENSIONS
    max_bytes = MAX_VIDEO_REFERENCE_BYTES if is_video else MAX_IMAGE_REFERENCE_BYTES
    if len(data) > max_bytes:
        limit_mb = max_bytes // (1024 * 1024)
        raise TemplateBuilderError(f"Reference {'video' if is_video else 'image'} must be smaller than {limit_mb} MB.")

    root = _refs_dir(config)
    ref_id = f"ref-{uuid4().hex[:12]}"
    ai_jpg = root / f"{ref_id}_ai.jpg"
    preview_jpg = root / f"{ref_id}_preview.jpg"

    if not is_video:
        try:
            with _open_bytes_image(data) as img:
                fixed = ImageOps.exif_transpose(img).convert("RGB")
                orig_w, orig_h = fixed.size
                ai_copy = fixed.copy()
                ai_copy.thumbnail((960, 960), Image.Resampling.LANCZOS)
                ai_copy.save(ai_jpg, format="JPEG", quality=88)
                prev_copy = fixed.copy()
                prev_copy.thumbnail((720, 720), Image.Resampling.LANCZOS)
                prev_copy.save(preview_jpg, format="JPEG", quality=85)
        except Exception as exc:
            for orphan in root.glob(f"{ref_id}_*"):
                orphan.unlink(missing_ok=True)
            raise TemplateBuilderError("Could not read that image file. Try a standard PNG, JPG, or WebP.") from exc
        meta = {
            "id": ref_id,
            "filename": clean_name,
            "kind": "image",
            "width": orig_w,
            "height": orig_h,
            "fps": None,
            "duration": None,
            "frame_count": 1,
            "ai_image": ai_jpg.name,
            "preview_image": preview_jpg.name,
            "preview_url": f"/api/templates/ai-references/{ref_id}/preview",
        }
    else:
        raw_tmp = root / f"{ref_id}_raw{ext}"
        extracted_tmp: list[tuple[str, Path]] = []
        try:
            raw_tmp.write_bytes(data)
            info = _probe_video(config, raw_tmp)
            dur = float(info["duration"] or 0.0)
            if dur >= 2.0:
                stamps = [("EARLY (20%)", dur * 0.2), ("MID (50%)", dur * 0.5), ("LATE (80%)", dur * 0.8)]
            elif dur > 0.3:
                stamps = [("START", 0.1), ("MID", dur * 0.5)]
            else:
                stamps = [("FRAME", 0.0)]
            for idx, (label, ts) in enumerate(stamps):
                frame_out = root / f"{ref_id}_f{idx}.jpg"
                if _extract_video_frame(config, raw_tmp, ts, frame_out):
                    extracted_tmp.append((label, frame_out))
            if not extracted_tmp:
                fallback = root / f"{ref_id}_f0.jpg"
                if _extract_video_frame(config, raw_tmp, 0.0, fallback):
                    extracted_tmp.append(("FRAME", fallback))
            if not extracted_tmp:
                raise TemplateBuilderError("Could not extract any video frames from that example reel.")
            _stitch_contact_sheet(extracted_tmp, ai_jpg)
            mid_frame = extracted_tmp[len(extracted_tmp) // 2][1]
            with Image.open(mid_frame) as mf:
                prev = mf.convert("RGB")
                prev.thumbnail((720, 720), Image.Resampling.LANCZOS)
                prev.save(preview_jpg, format="JPEG", quality=85)
        except Exception:
            for orphan in root.glob(f"{ref_id}_*"):
                orphan.unlink(missing_ok=True)
            raise
        finally:
            raw_tmp.unlink(missing_ok=True)
            for _, fp in extracted_tmp:
                fp.unlink(missing_ok=True)
        meta = {
            "id": ref_id,
            "filename": clean_name,
            "kind": "video",
            "width": info["width"],
            "height": info["height"],
            "fps": info["fps"],
            "duration": info["duration"],
            "frame_count": len(extracted_tmp),
            "ai_image": ai_jpg.name,
            "preview_image": preview_jpg.name,
            "preview_url": f"/api/templates/ai-references/{ref_id}/preview",
        }

    (root / f"{ref_id}.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    _prune_old_refs(root)
    return {k: v for k, v in meta.items() if k not in {"ai_image", "preview_image"}}


def _open_bytes_image(data: bytes) -> Image.Image:
    import io

    return Image.open(io.BytesIO(data))


def get_reference_preview_path(config: AppConfig, ref_id: str) -> Path:
    if not re.fullmatch(r"ref-[0-9a-f]{12}", str(ref_id or "")):
        raise TemplateBuilderError("Reference preview not found.")
    root = _refs_dir(config)
    path = (root / f"{ref_id}_preview.jpg").resolve()
    if path.parent != root or not path.is_file():
        raise TemplateBuilderError("Reference preview not found.")
    return path


def _load_references(config: AppConfig, reference_ids: list[str]) -> list[dict[str, Any]]:
    root = _refs_dir(config)
    loaded: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw_id in reference_ids[:MAX_REFERENCES_PER_REQUEST]:
        ref_id = str(raw_id or "").strip()
        if not ref_id or ref_id in seen:
            continue
        if not re.fullmatch(r"ref-[0-9a-f]{12}", ref_id):
            raise TemplateBuilderError(f"Unknown reference ID: {ref_id}")
        meta_path = (root / f"{ref_id}.json").resolve()
        if meta_path.parent != root or not meta_path.is_file():
            raise TemplateBuilderError("One of the uploaded reference examples expired. Please upload it again.")
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        ai_path = (root / str(meta.get("ai_image") or "")).resolve()
        if ai_path.parent != root or not ai_path.is_file():
            raise TemplateBuilderError("One of the uploaded reference examples is missing its preview image.")
        meta["ai_image_path"] = ai_path
        loaded.append(meta)
        seen.add(ref_id)
    return loaded


def _curated_font_list(config: AppConfig) -> tuple[list[str], list[str]]:
    """Return (short_prompt_list, all_installed_fonts)."""
    catalogue = font_service.FontService(config.data_dir / "custom-fonts").list()
    all_fonts: list[str] = []
    seen_lower: set[str] = set()
    custom_fonts: list[str] = []
    for entry in catalogue.get("custom_fonts") or []:
        fam = str(entry.get("family") or "").strip()
        if fam and fam.lower() not in seen_lower:
            custom_fonts.append(fam)
            all_fonts.append(fam)
            seen_lower.add(fam.lower())
    for fam in catalogue.get("system_fonts") or catalogue.get("fonts") or []:
        clean = str(fam or "").strip()
        if clean and clean.lower() not in seen_lower:
            all_fonts.append(clean)
            seen_lower.add(clean.lower())
    for fam in font_service.DEFAULT_FONT_FAMILIES:
        if fam.lower() not in seen_lower:
            all_fonts.append(fam)
            seen_lower.add(fam.lower())

    by_lower = {f.lower(): f for f in all_fonts}
    prompt_fonts: list[str] = list(custom_fonts)
    prompt_lower = {f.lower() for f in prompt_fonts}
    for pref in _PRIORITY_FONTS:
        if pref.lower() in by_lower and pref.lower() not in prompt_lower:
            prompt_fonts.append(by_lower[pref.lower()])
            prompt_lower.add(pref.lower())
    # Add extra bold/display system fonts up to 65 total so the AI has plenty of choices without bloating tokens.
    for fam in all_fonts:
        if len(prompt_fonts) >= 65:
            break
        if fam.lower() in prompt_lower:
            continue
        low = fam.lower()
        if any(tok in low for tok in ("bold", "black", "heavy", "condensed", "display", "sans", "serif", "mono", "bebas", "mont", "popp", "lato", "oswald", "rubik", "open", "noto", "avenir", "gotham", "proxima", "franklin", "gill", "futura", "century", "garamond")):
            prompt_fonts.append(fam)
            prompt_lower.add(low)
    for fam in all_fonts:
        if len(prompt_fonts) >= 65:
            break
        if fam.lower() not in prompt_lower:
            prompt_fonts.append(fam)
            prompt_lower.add(fam.lower())
    return prompt_fonts, all_fonts


def _build_template_prompt(
    *,
    references: list[dict[str, Any]],
    notes: str,
    prompt_fonts: list[str],
    previous_draft: Optional[dict[str, Any]] = None,
    refinement: Optional[str] = None,
    image_filename_hints: Optional[list[str]] = None,
) -> str:
    ref_lines: list[str] = []
    for idx, ref in enumerate(references, start=1):
        dims = f"{ref.get('width')}x{ref.get('height')}" if ref.get("width") and ref.get("height") else "unknown size"
        extra = ""
        if ref.get("kind") == "video":
            fps = ref.get("fps") or 30
            dur = ref.get("duration") or 0
            extra = f", {fps:g} fps, {dur:g}s reel shown as {ref.get('frame_count', 1)}-frame contact sheet (Early / Mid / Late)"
        file_hint = f" — staged file: ./{image_filename_hints[idx - 1]}" if image_filename_hints and idx <= len(image_filename_hints) else ""
        ref_lines.append(f"- Example {idx}: {ref.get('filename')} ({ref.get('kind')}, {dims}{extra}){file_hint}")

    ref_section = "\n".join(ref_lines) if ref_lines else "- No visual examples uploaded (build from the user's description below)."
    notes_clean = " ".join((notes or "").split()).strip()[:2000]
    refinement_clean = " ".join((refinement or "").split()).strip()[:2000]

    prev_section = ""
    if previous_draft and refinement_clean:
        prev_section = (
            "\n\nPREVIOUS GENERATED TEMPLATE (update this surgically based on the user's refinement request):\n"
            + json.dumps(previous_draft, ensure_ascii=False)
            + f"\n\nUSER REFINEMENT REQUEST:\n{refinement_clean}\n"
        )

    return f"""You are Clipzzz's Brand Template Designer. Your job is to inspect the provided reel/short visual example(s) and user instructions, reverse-engineer the exact visual & editing style, and return ONE valid JSON object describing a ready-to-use Clipzzz Brand Template.

UPLOADED EXAMPLES:
{ref_section}

USER NOTES / INSTRUCTIONS:
{notes_clean or "(None — match the visual examples as accurately as possible.)"}{prev_section}

INSTALLED FONTS ON THIS COMPUTER (you MUST choose `captions.font_family` from this exact list; pick the closest visual match in weight, width, and serif/sans style):
{json.dumps(prompt_fonts, ensure_ascii=False)}

CLIPZZZ TEMPLATE SPECIFICATION & CALIBRATION GUIDE:
- `output.format`: one of `"portrait_9_16"` (1080x1920), `"portrait_4_5"` (1080x1350), `"square_1_1"` (1080x1080), `"landscape_16_9"` (1920x1080).
- `output.fps`: integer 24-60 (prefer 30 unless the example is clearly 60fps or 24/25fps cinematic).
- `captions.font_family`: exact string from the INSTALLED FONTS list above. If the example uses a custom font not installed, choose the closest installed match and mention the original font in `font_match_note`.
- `captions.font_size`: number 16-160 (calibrated to a 1080x1920 canvas: 46-56 = clean/subtle, 60-72 = bold social standard, 76-94 = huge viral Hormozi/podcast impact text).
- `captions.primary_color`: 6-digit hex `#RRGGBB` of the non-highlighted caption text (usually `#FFFFFF` or warm cream `#FFF7DD`).
- `captions.highlight_color`: 6-digit hex `#RRGGBB` of the active/emphasized spoken word (sample the exact hue from the examples — e.g. neon green `#8ED957`, hot pink `#FF5FA2`, yellow `#FFE14A`, cyan `#59E1FF`).
- `captions.outline_color`: 6-digit hex `#RRGGBB` of the text stroke/outline (usually `#000000` or dark tint `#101319`).
- `captions.outline_width`: number 0-20 (0 = no outline, 3-4 = crisp thin stroke, 5-7 = bold social outline, 8-12 = chunky comic outline).
- `captions.vertical_position`: number 0-100 representing the vertical baseline percentage from the TOP of the frame (0 = very top, 50 = dead centre, 64-74 = lower-third sweet spot above TikTok/Reels UI buttons, 78-82 = low).
- `captions.uppercase`: boolean (`true` if ALL CAPS, `false` if normal sentence/title case).
- `captions.max_words_per_card`: integer 1-12 (1-2 = rapid punchy karaoke, 3-4 = modern viral reels, 5-7 = conversational full-phrase captions).
- `captions.animation`: one of `"none"`, `"highlight"` (karaoke word colour highlight), `"pop"` (active word pops bigger + colour), `"fade"`, `"slide_left"`.
- `captions.animation_duration_ms`: integer 60-400 (typically 100-160).
- `captions.animation_intensity`: number 1.0-1.5 (e.g. 1.05 subtle, 1.12 lively pop, 1.22 punchy).
- `layout.mode`: default layout — one of `"center"` (Full 9:16 Fill), `"background"` (Wide + blurred Fit), `"split_50_50"` (2-panel 50/50 split screen), `"three"` (3 panels), `"four"` (4 panels).
- `layout.allowed_modes`: array of 1+ layouts the AI editor is allowed to use for this brand (always include `layout.mode` first). For example, if examples show single full-screen AND 2-speaker split screen, set `["split_50_50", "center"]` or `["center", "split_50_50"]`. If examples only show full-screen Fill, set `["center"]`.
- `ai_clipping.max_clip_seconds`: integer 10-900 or `null` (null = Auto / no hard cap; only set a number if the user asked for a length cap or the style clearly targets ultra-short clips).
- `ai_clipping.ai_instructions`: concise optional string (or `""`) capturing any editing/pacing rules the user asked for or clearly implied by the style.

OUTPUT FORMAT:
Return ONLY a single raw JSON object (no markdown fences, no extra prose outside the JSON) matching this exact structure:
{{
  "template_name": "Short memorable template name (max 60 chars)",
  "show_name_suggestion": "Optional clean show/brand name (max 40 chars)",
  "summary": "1-2 friendly sentences describing the style you built.",
  "observations": [
    "3 to 5 concise bullet points describing what you detected (aspect/layout, typography, colours, placement, pacing)"
  ],
  "font_match_note": "Empty string if matched closely, or a helpful note if the reel used a custom font the user can upload in Fonts.",
  "template_config": {{
    "output": {{"format": "portrait_9_16", "fps": 30}},
    "captions": {{
      "font_family": "Arial Black",
      "font_size": 68,
      "primary_color": "#FFFFFF",
      "highlight_color": "#FFE14A",
      "outline_color": "#000000",
      "outline_width": 6,
      "vertical_position": 72,
      "uppercase": true,
      "max_words_per_card": 3,
      "animation": "highlight",
      "animation_duration_ms": 120,
      "animation_intensity": 1.1
    }},
    "layout": {{
      "mode": "center",
      "allowed_modes": ["center"],
      "x": 0.5,
      "y": 0.5,
      "zoom": 1.0
    }},
    "export": {{"quality_crf": 19}}
  }},
  "ai_clipping": {{
    "max_clip_seconds": null,
    "ai_instructions": ""
  }}
}}"""


def _extract_json_object(raw_text: str) -> dict[str, Any]:
    text = (raw_text or "").strip()
    if not text:
        raise TemplateBuilderError("The AI returned an empty response. Please try again.")
    # Try non-greedy markdown code fences first so multiple fenced blocks never over-capture.
    for match in re.finditer(r"```(?:json)?\s*(\{[\s\S]*?\})\s*```", text, re.IGNORECASE):
        try:
            parsed = json.loads(match.group(1).strip())
            if isinstance(parsed, dict) and ("template_config" in parsed or "captions" in parsed):
                return parsed
        except json.JSONDecodeError:
            continue
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass
    # Fallback: scan balanced braces for the largest valid JSON object containing template_config or captions.
    candidates: list[dict[str, Any]] = []
    depth = 0
    start = -1
    in_str = False
    esc = False
    for idx, ch in enumerate(text):
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            if depth == 0:
                start = idx
            depth += 1
        elif ch == "}":
            if depth > 0:
                depth -= 1
                if depth == 0 and start >= 0:
                    snippet = text[start : idx + 1]
                    try:
                        obj = json.loads(snippet)
                        if isinstance(obj, dict):
                            candidates.append(obj)
                    except json.JSONDecodeError:
                        pass
                    start = -1
    for obj in reversed(candidates):
        if "template_config" in obj or "captions" in obj:
            return obj
    if candidates:
        return candidates[-1]
    raise TemplateBuilderError("Could not parse a template JSON from the AI response. Please retry or pick another model.")


def _normalize_hex(value: Any, fallback: str) -> str:
    raw = str(value or "").strip().lstrip("#").upper()
    if re.fullmatch(r"[0-9A-F]{3}", raw):
        raw = "".join(ch * 2 for ch in raw)
    if re.fullmatch(r"[0-9A-F]{6}", raw):
        return f"#{raw}"
    return fallback


def _clamp_num(value: Any, lo: float, hi: float, fallback: float) -> float:
    try:
        val = float(value)
    except (TypeError, ValueError):
        return fallback
    if val != val:  # NaN
        return fallback
    return max(lo, min(hi, val))


def _parse_bool(value: Any, fallback: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        low = value.strip().lower()
        if low in {"true", "1", "yes", "on"}:
            return True
        if low in {"false", "0", "no", "off", ""}:
            return False
    return fallback


def _normalize_layout(raw: Any, fallback: str = "center") -> str:
    key = str(raw or "").strip().lower().replace("-", "_").replace(" ", "_")
    key = _LAYOUT_ALIASES.get(key, key)
    return key if key in template_service.VALID_LAYOUTS else fallback


def _match_installed_font(requested: str, installed_fonts: list[str]) -> tuple[str, str]:
    clean = " ".join(str(requested or "").split()).replace(",", "").strip()[:100]
    if not clean:
        return "Arial Black", ""
    by_lower = {f.lower(): f for f in installed_fonts}
    if clean.lower() in by_lower:
        return by_lower[clean.lower()], ""
    # Prefix or partial word match against installed fonts.
    req_low = clean.lower()
    for fam in installed_fonts:
        if fam.lower().startswith(req_low) or req_low.startswith(fam.lower()):
            return fam, f"Matched '{clean}' to installed font '{fam}'."
    fallback = "Arial Black" if any(tok in req_low for tok in ("black", "bold", "heavy", "impact", "bebas", "anton", "komika", "bangers")) else "Arial"
    if fallback.lower() not in by_lower and installed_fonts:
        fallback = installed_fonts[0]
    return fallback, f"'{clean}' is not installed on this PC — using '{fallback}'. You can upload '{clean}' (.ttf/.otf) in the Font picker."


def parse_and_validate_ai_template(
    raw_text: str,
    *,
    installed_fonts: list[str],
    references: list[dict[str, Any]],
) -> dict[str, Any]:
    """Parse AI response text and return a 100% Clipzzz-valid template payload."""
    data = _extract_json_object(raw_text)
    raw_cfg = data.get("template_config") if isinstance(data.get("template_config"), Mapping) else data

    raw_out = raw_cfg.get("output") if isinstance(raw_cfg.get("output"), Mapping) else {}
    raw_cap = raw_cfg.get("captions") if isinstance(raw_cfg.get("captions"), Mapping) else {}
    raw_lay = raw_cfg.get("layout") if isinstance(raw_cfg.get("layout"), Mapping) else {}
    raw_exp = raw_cfg.get("export") if isinstance(raw_cfg.get("export"), Mapping) else {}

    # Detect sensible default format from the first reference if omitted.
    inferred_format = "portrait_9_16"
    inferred_fps = 30
    if references:
        w = float(references[0].get("width") or 0)
        h = float(references[0].get("height") or 0)
        if w > 0 and h > 0:
            ratio = w / h
            inferred_format = min(
                template_service.VALID_FORMATS,
                key=lambda k: abs(ratio - (template_service.VALID_FORMATS[k][0] / template_service.VALID_FORMATS[k][1])),
            )
        if references[0].get("fps"):
            inferred_fps = int(_clamp_num(round(float(references[0]["fps"])), 24, 60, 30))

    fmt_raw = str(raw_out.get("format") or "").strip().lower()
    fmt = _FORMAT_ALIASES.get(fmt_raw, fmt_raw)
    if fmt not in template_service.VALID_FORMATS:
        fmt = inferred_format
    fps = int(_clamp_num(raw_out.get("fps", inferred_fps), 24, 60, inferred_fps))

    matched_font, auto_font_note = _match_installed_font(str(raw_cap.get("font_family") or "Arial Black"), installed_fonts)
    anim_raw = str(raw_cap.get("animation") or "highlight").strip().lower().replace("-", "_").replace(" ", "_")
    anim = _ANIMATION_ALIASES.get(anim_raw, anim_raw)
    if anim not in template_service.VALID_ANIMATIONS:
        anim = "highlight"

    vpos_raw = raw_cap.get("vertical_position", 72)
    try:
        vpos_float = float(vpos_raw)
        # If AI returned normalized 0..1 fraction (e.g. 0.72), convert to 0..100 percentage.
        if 0.0 < vpos_float <= 1.0:
            vpos_float *= 100.0
    except (TypeError, ValueError):
        vpos_float = 72.0

    mode = _normalize_layout(raw_lay.get("mode"), "center")
    allowed_raw = raw_lay.get("allowed_modes")
    allowed_modes: list[str] = []
    if isinstance(allowed_raw, list):
        for entry in allowed_raw:
            norm = _normalize_layout(entry, "")
            if norm and norm not in allowed_modes:
                allowed_modes.append(norm)
    if mode not in allowed_modes:
        allowed_modes.insert(0, mode)

    candidate_config = {
        "output": {"format": fmt, "fps": fps},
        "captions": {
            "font_family": matched_font,
            "font_size": round(_clamp_num(raw_cap.get("font_size", 66), 16, 160, 66)),
            "primary_color": _normalize_hex(raw_cap.get("primary_color"), "#FFFFFF"),
            "highlight_color": _normalize_hex(raw_cap.get("highlight_color"), "#FFE14A"),
            "outline_color": _normalize_hex(raw_cap.get("outline_color"), "#000000"),
            "outline_width": round(_clamp_num(raw_cap.get("outline_width", 6), 0, 20, 6), 1),
            "vertical_position": round(_clamp_num(vpos_float, 5, 95, 72)),
            "uppercase": _parse_bool(raw_cap.get("uppercase", False), False),
            "max_words_per_card": int(_clamp_num(raw_cap.get("max_words_per_card", 4), 1, 12, 4)),
            "animation": anim,
            "animation_duration_ms": int(_clamp_num(raw_cap.get("animation_duration_ms", 120), 0, 1000, 120)),
            "animation_intensity": round(_clamp_num(raw_cap.get("animation_intensity", 1.1), 1.0, 1.5, 1.1), 2),
        },
        "layout": {
            "mode": mode,
            "allowed_modes": allowed_modes,
            "x": round(_clamp_num(raw_lay.get("x", 0.5), 0.0, 1.0, 0.5), 3),
            "y": round(_clamp_num(raw_lay.get("y", 0.5), 0.0, 1.0, 0.5), 3),
            "zoom": round(_clamp_num(raw_lay.get("zoom", 1.0), 1.0, 5.0, 1.0), 2),
        },
        "export": {
            "quality_crf": int(_clamp_num(raw_exp.get("quality_crf", 19), 12, 35, 19)),
        },
    }
    validated_config = template_service.validate_template_config(candidate_config)

    raw_clip = data.get("ai_clipping") if isinstance(data.get("ai_clipping"), Mapping) else {}
    max_sec_raw = raw_clip.get("max_clip_seconds")
    max_clip_seconds: Optional[int] = None
    if max_sec_raw not in (None, "", 0):
        max_clip_seconds = int(_clamp_num(max_sec_raw, 10, 900, 60))
    ai_instructions = str(raw_clip.get("ai_instructions") or "").strip()[:4000]

    template_name = " ".join(str(data.get("template_name") or "").split()).strip()[:100] or "AI Brand Style"
    show_name_suggestion = " ".join(str(data.get("show_name_suggestion") or "").split()).strip()[:80]
    summary = " ".join(str(data.get("summary") or "").split()).strip()[:600] or "Built a custom brand template matching your examples."
    raw_obs = data.get("observations")
    observations = [
        " ".join(str(item).split()).strip()[:220]
        for item in (raw_obs if isinstance(raw_obs, list) else [])
        if str(item).strip()
    ][:6]
    ai_font_note = " ".join(str(data.get("font_match_note") or "").split()).strip()[:300]
    font_match_note = ai_font_note or auto_font_note

    return {
        "template_name": template_name,
        "show_name_suggestion": show_name_suggestion,
        "summary": summary,
        "observations": observations,
        "font_match_note": font_match_note,
        "template_config": validated_config,
        "ai_clipping": {
            "max_clip_seconds": max_clip_seconds,
            "ai_instructions": ai_instructions,
        },
    }


def _pick_default_model(db: Any, config: AppConfig) -> str:
    """Choose the best available connected AI model when none was explicitly passed."""
    try:
        if claude_runner.claude_available():
            claude_acc = frontier_accounts.active_claude_account(db, config, probe_cli=False)
            if claude_acc.get("connected") or claude_acc.get("email") or claude_acc.get("has_saved_profile"):
                return "claude-sonnet"
    except Exception:
        pass
    try:
        codex_acc = frontier_accounts.active_codex_account(db, config)
        if codex_acc.get("connected") or codex_acc.get("email"):
            return "gpt-sol"
    except Exception:
        pass
    try:
        frontier = frontier_accounts.frontier_status(db, config, refresh=False)
        for prov in ("gemini", "grok"):
            info = frontier.get(prov) or {}
            if info.get("configured") and info.get("models"):
                return str(info["models"][0]["id"])
    except Exception:
        pass
    if claude_runner.claude_available():
        return "claude-sonnet"
    return "gpt-sol"


async def _kill_process_tree(proc: asyncio.subprocess.Process) -> None:
    if proc.returncode is not None:
        return
    if os.name == "nt" and proc.pid:
        try:
            await asyncio.to_thread(
                subprocess.run,
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                capture_output=True,
                stdin=subprocess.DEVNULL,
                timeout=10,
                creationflags=_NO_WINDOW,
                check=False,
            )
        except Exception:
            pass
    if proc.returncode is None:
        try:
            proc.kill()
        except ProcessLookupError:
            pass
    try:
        await asyncio.wait_for(proc.wait(), timeout=5.0)
    except Exception:
        pass


async def _run_claude_vision(
    db: Any,
    config: AppConfig,
    *,
    model: str,
    prompt: str,
    image_paths: list[Path],
) -> tuple[str, dict[str, Any], str]:
    binary = claude_runner.claude_binary()
    if not binary:
        raise TemplateBuilderError("Claude Code is not installed. Pick another AI model or install Claude in Settings.")

    resolved = model_catalog.catalog().resolve(model)
    fallback = model_catalog.catalog().claude_alias(model)
    account_opts = frontier_accounts.claude_runner_account_options(db, config)

    content_blocks: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
    for img_path in image_paths:
        b64 = base64.b64encode(img_path.read_bytes()).decode("ascii")
        content_blocks.append({
            "type": "image",
            "source": {"type": "base64", "media_type": "image/jpeg", "data": b64},
        })
    ndjson_line = json.dumps({
        "type": "user",
        "message": {"role": "user", "content": content_blocks},
    }, ensure_ascii=False) + "\n"

    async def run_once(target_model: str) -> tuple[str, dict[str, Any], bool]:
        with tempfile.TemporaryDirectory(prefix="clipzzz-tpl-claude-") as tmp_dir:
            cmd = [
                binary,
                "-p",
                "--input-format", "stream-json",
                "--output-format", "stream-json",
                "--verbose",
                "--model", target_model,
                "--disallowedTools", _CLAUDE_DISALLOWED_ALL,
                "--mcp-config", json.dumps({"mcpServers": {}}),
                "--strict-mcp-config",
            ]
            env = {**os.environ}
            if account_opts.get("config_dir"):
                env["CLAUDE_CONFIG_DIR"] = str(account_opts["config_dir"])
            if account_opts.get("use_env_token") is False:
                env.pop("CLAUDE_CODE_OAUTH_TOKEN", None)

            spawn_kwargs: dict[str, Any] = {
                "cwd": tmp_dir,
                "env": env,
                "stdin": asyncio.subprocess.PIPE,
                "stdout": asyncio.subprocess.PIPE,
                "stderr": asyncio.subprocess.PIPE,
                "limit": 64 * 1024 * 1024,
            }
            if os.name == "nt":
                spawn_kwargs["creationflags"] = _NO_WINDOW
            proc = await asyncio.create_subprocess_exec(*cmd, **spawn_kwargs)
            assert proc.stdin and proc.stdout and proc.stderr
            stderr_task = asyncio.create_task(proc.stderr.read())
            text_parts: list[str] = []
            result_text = ""
            usage: dict[str, Any] = {}
            refused = False
            err_msg = ""
            stderr_bytes = b""
            try:
                try:
                    proc.stdin.write(ndjson_line.encode("utf-8"))
                    await proc.stdin.drain()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass
                finally:
                    try:
                        proc.stdin.close()
                    except Exception:
                        pass

                while True:
                    line = await asyncio.wait_for(proc.stdout.readline(), timeout=180.0)
                    if not line:
                        break
                    raw = line.decode("utf-8", errors="replace").strip()
                    if not raw or not raw.startswith("{"):
                        continue
                    try:
                        evt = json.loads(raw)
                    except json.JSONDecodeError:
                        continue
                    etype = evt.get("type")
                    if etype == "assistant":
                        msg = evt.get("message") or {}
                        blocks = msg.get("content") or []
                        if evt.get("is_api_error_message"):
                            detail = " ".join(str(b.get("text") or "") for b in blocks if isinstance(b, dict)).strip()
                            if claude_runner.is_model_refusal(detail):
                                refused = True
                            err_msg = detail or err_msg
                            continue
                        for block in blocks:
                            if isinstance(block, dict) and block.get("type") == "text" and block.get("text"):
                                text_parts.append(str(block["text"]))
                    elif etype == "result":
                        if evt.get("is_error"):
                            detail = str(evt.get("result") or "")
                            if claude_runner.is_model_refusal(detail):
                                refused = True
                            err_msg = detail or err_msg
                        elif evt.get("result"):
                            result_text = str(evt["result"])
                        raw_usage = evt.get("usage") if isinstance(evt.get("usage"), dict) else {}
                        if raw_usage:
                            in_tok = int(raw_usage.get("input_tokens") or 0)
                            cr_tok = int(raw_usage.get("cache_read_input_tokens") or 0)
                            cw_tok = int(raw_usage.get("cache_creation_input_tokens") or 0)
                            out_tok = int(raw_usage.get("output_tokens") or 0)
                            usage = {
                                "input_tokens": in_tok,
                                "cache_read_tokens": cr_tok,
                                "cache_write_tokens": cw_tok,
                                "output_tokens": out_tok,
                                "total_tokens": in_tok + cr_tok + cw_tok + out_tok,
                                "context_tokens": in_tok + cr_tok + cw_tok,
                            }
                await asyncio.wait_for(proc.wait(), timeout=15.0)
            except asyncio.TimeoutError as exc:
                await _kill_process_tree(proc)
                raise TemplateBuilderError("Claude timed out analysing the examples. Try again or use a faster model.") from exc
            finally:
                await _kill_process_tree(proc)
                stderr_bytes = b""
                try:
                    stderr_bytes = await asyncio.wait_for(stderr_task, timeout=2.0)
                except Exception:
                    stderr_task.cancel()
            if refused:
                return "", usage, True
            final = result_text or "".join(text_parts)
            if not final.strip():
                stderr_txt = stderr_bytes.decode("utf-8", errors="replace").strip()
                raise TemplateBuilderError(claude_runner.plain_error(err_msg or stderr_txt or "Claude returned no template."))
            return final, usage, False

    final_text, usage, refused = await run_once(resolved)
    used_model = resolved
    if refused and fallback and fallback != resolved:
        final_text, usage, _ = await run_once(fallback)
        used_model = fallback
    return final_text, usage, used_model


async def _run_codex_vision(
    db: Any,
    config: AppConfig,
    ops: Any,
    *,
    model: str,
    prompt: str,
    image_paths: list[Path],
) -> tuple[str, dict[str, Any], str]:
    from openai_codex import ApprovalMode, AsyncCodex, LocalImageInput, Sandbox, TextInput
    from .codex_agent import CodexAgent

    resolved = model_catalog.catalog().resolve(model)
    agent = CodexAgent(config, ops)
    text_chunks: list[str] = []
    codex_usage: dict[str, Any] = {}

    with tempfile.TemporaryDirectory(prefix="clipzzz-tpl-codex-") as tmp_dir:
        inputs: list[Any] = [TextInput(text=prompt)]
        for idx, src_img in enumerate(image_paths, start=1):
            staged = Path(tmp_dir) / f"example_{idx}.jpg"
            shutil.copy2(src_img, staged)
            inputs.append(LocalImageInput(path=str(staged)))

        restricted_codex_cfg = {
            "mcp_servers": {},
            "memories": {"use_memories": False, "generate_memories": False},
            "features": {
                "collab": False,
                "goals": False,
                "hooks": False,
                "multi_agent": False,
                "remote_plugin": False,
                "shell_tool": False,
                "skill_mcp_dependency_install": False,
            },
            "tools": {"view_image": False, "web_search": False},
            "web_search": "disabled",
        }
        async with AsyncCodex(agent._codex_sdk_config()) as codex:
            try:
                thread = await asyncio.wait_for(
                    codex.thread_start(
                        model=resolved,
                        ephemeral=True,
                        cwd=tmp_dir,
                        sandbox=Sandbox.read_only,
                        approval_mode=ApprovalMode.deny_all,
                        config=restricted_codex_cfg,
                        base_instructions="You are Clipzzz's Brand Template Designer. Return ONLY valid JSON matching the requested schema.",
                    ),
                    timeout=180.0,
                )
                turn = await asyncio.wait_for(thread.turn(inputs), timeout=180.0)
                stream = turn.stream()
                while True:
                    try:
                        event = await asyncio.wait_for(stream.__anext__(), timeout=180.0)
                    except StopAsyncIteration:
                        break
                    if event.method == "item/agentMessage/delta":
                        delta = str(getattr(event.payload, "delta", "") or "")
                        if delta:
                            text_chunks.append(delta)
                    elif event.method == "thread/tokenUsage/updated":
                        tu = getattr(event.payload, "token_usage", None)
                        last = getattr(tu, "last", None) if tu is not None else None
                        if last is not None:
                            raw_in = int(getattr(last, "input_tokens", 0) or 0)
                            cached = int(getattr(last, "cached_input_tokens", 0) or 0)
                            codex_usage = {
                                "input_tokens": max(0, raw_in - cached),
                                "cache_read_tokens": cached,
                                "cache_write_tokens": int(getattr(last, "cache_write_input_tokens", 0) or 0),
                                "output_tokens": int(getattr(last, "output_tokens", 0) or 0),
                                "thinking_tokens": int(getattr(last, "reasoning_output_tokens", 0) or 0),
                                "total_tokens": int(getattr(last, "total_tokens", 0) or 0),
                                "context_tokens": raw_in,
                            }
                    elif event.method == "turn/completed" and getattr(getattr(event.payload, "turn", None), "error", None):
                        raise TemplateBuilderError(str(event.payload.turn.error))
            except asyncio.TimeoutError as exc:
                raise TemplateBuilderError("ChatGPT / Codex timed out analysing the examples. Try again or use a faster model.") from exc

    final = "".join(text_chunks).strip()
    if not final:
        raise TemplateBuilderError("ChatGPT / Codex returned an empty response. Please try again.")
    return final, codex_usage, resolved


async def _run_openai_compat_vision(
    *,
    base_url: str,
    api_key: str,
    raw_model: str,
    prompt: str,
    image_paths: list[Path],
) -> tuple[str, dict[str, Any], str]:
    content: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
    for img_path in image_paths:
        b64 = base64.b64encode(img_path.read_bytes()).decode("ascii")
        content.append({
            "type": "image_url",
            "image_url": {"url": f"data:image/jpeg;base64,{b64}"},
        })

    body = {
        "model": raw_model,
        "temperature": 0.2,
        "messages": [
            {"role": "system", "content": "You are Clipzzz's Brand Template Designer. Return ONLY valid JSON."},
            {"role": "user", "content": content},
        ],
    }

    def _call_sync() -> dict[str, Any]:
        url = f"{base_url.rstrip('/')}/chat/completions"
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=150) as resp:
                return json.loads(resp.read().decode("utf-8", errors="replace"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:400]
            raise TemplateBuilderError(f"AI API returned HTTP {exc.code}: {detail}") from exc
        except (OSError, urllib.error.URLError, ValueError) as exc:
            raise TemplateBuilderError(f"Could not reach the AI server: {exc}") from exc

    payload = await asyncio.to_thread(_call_sync)
    choices = payload.get("choices") or []
    message = choices[0].get("message") if choices and isinstance(choices[0], dict) else {}
    raw_content = message.get("content") if isinstance(message, dict) else ""
    if isinstance(raw_content, list):
        text = "".join(str(part.get("text") or "") for part in raw_content if isinstance(part, dict))
    else:
        text = str(raw_content or "")
    raw_usage = payload.get("usage") if isinstance(payload.get("usage"), dict) else {}
    usage: dict[str, Any] = {}
    if raw_usage:
        prompt_tok = int(raw_usage.get("prompt_tokens") or raw_usage.get("input_tokens") or 0)
        comp_tok = int(raw_usage.get("completion_tokens") or raw_usage.get("output_tokens") or 0)
        usage = {
            "input_tokens": prompt_tok,
            "output_tokens": comp_tok,
            "total_tokens": int(raw_usage.get("total_tokens") or (prompt_tok + comp_tok)),
            "context_tokens": prompt_tok,
        }
    return text, usage, raw_model


async def _run_agy_cli_vision(
    *,
    raw_model: str,
    prompt: str,
    image_paths: list[Path],
) -> tuple[str, dict[str, Any], str]:
    binary = gemini_runner.agy_binary()
    if not binary:
        raise TemplateBuilderError("Google Antigravity CLI is not installed.")
    chosen = gemini_runner.resolve_model_for_effort(raw_model, "medium")

    with tempfile.TemporaryDirectory(prefix="clipzzz-tpl-agy-") as tmp_dir:
        work = Path(tmp_dir)
        staged_names: list[str] = []
        for idx, src in enumerate(image_paths, start=1):
            name = f"example_{idx}.jpg"
            shutil.copy2(src, work / name)
            staged_names.append(name)

        # Allow reading ONLY the exact staged JPEGs inside this isolated temporary folder.
        allow_rules: list[str] = []
        for name in staged_names:
            full = str((work / name).resolve())
            allow_rules.append(f"read_file({full})")
            allow_rules.append(f"read_file({name})")
            allow_rules.append(f"Read({full})")
            allow_rules.append(f"Read({name})")
        settings = {
            "agentMode": "",
            "toolPermission": "request-review",
            "permissions": {
                "allow": allow_rules,
                "deny": ["run_command(*)", "write_file(*)", "edit_file(*)", "Bash(*)", "Edit(*)", "Write(*)", "WebFetch(*)", "WebSearch(*)"],
            },
        }
        settings_path = work / "settings.json"
        settings_path.write_text(json.dumps(settings, indent=1), encoding="utf-8")
        full_prompt = prompt
        if staged_names:
            full_prompt = (
                f"First inspect the reference image file(s) in the current directory using read_file: "
                f"{', '.join(str((work / name).resolve()) for name in staged_names)}. "
                "Then follow the instructions below and return ONLY the JSON object.\n\n"
                + prompt
            )

        cmd = [
            binary,
            "--input-format", "stream-json",
            "--output-format", "stream-json",
            "--model", chosen,
            "--disable-slash-commands",
            "--settings", str(settings_path),
            "--print-timeout", "3m",
        ]
        env = {**os.environ}
        env.pop("GEMINI_API_KEY", None)
        env.pop("GOOGLE_API_KEY", None)
        spawn_kwargs: dict[str, Any] = {
            "cwd": str(work),
            "env": env,
            "stdin": asyncio.subprocess.PIPE,
            "stdout": asyncio.subprocess.PIPE,
            "stderr": asyncio.subprocess.PIPE,
            "limit": 64 * 1024 * 1024,
        }
        if os.name == "nt":
            spawn_kwargs["creationflags"] = _NO_WINDOW

        proc = await asyncio.create_subprocess_exec(*cmd, **spawn_kwargs)
        assert proc.stdin and proc.stdout and proc.stderr
        stderr_task = asyncio.create_task(proc.stderr.read())
        envelope = json.dumps({"event": "user", "message": {"content": full_prompt}}, ensure_ascii=False) + "\n"
        text_parts: list[str] = []
        usage: dict[str, Any] = {}
        agy_error = ""
        try:
            try:
                proc.stdin.write(envelope.encode("utf-8"))
                await proc.stdin.drain()
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass
            finally:
                try:
                    proc.stdin.close()
                except Exception:
                    pass

            while True:
                line = await asyncio.wait_for(proc.stdout.readline(), timeout=180.0)
                if not line:
                    break
                raw = line.decode("utf-8", errors="replace").strip()
                if not raw or not raw.startswith("{"):
                    continue
                try:
                    evt = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                kind = str(evt.get("event") or "")
                if kind == "step_update":
                    step = evt.get("step_update") if isinstance(evt.get("step_update"), dict) else {}
                    if step.get("step_type") == "agent_response" and step.get("text_delta"):
                        text_parts.append(str(step["text_delta"]))
                elif kind == "result":
                    res = evt.get("result") if isinstance(evt.get("result"), dict) else evt
                    if str(res.get("status") or "").upper() == "ERROR" and res.get("error"):
                        agy_error = str(res["error"])
                    if res.get("response") and not text_parts:
                        text_parts.append(str(res["response"]))
                    raw_usage = res.get("usage") if isinstance(res.get("usage"), dict) else {}
                    if raw_usage:
                        cr_tok = int(raw_usage.get("cache_read_tokens") or 0)
                        raw_in = int(raw_usage.get("input_tokens") or 0)
                        fresh_in = max(0, raw_in - cr_tok) if raw_in >= cr_tok else raw_in
                        out_tok = int(raw_usage.get("output_tokens") or 0)
                        usage = {
                            "input_tokens": fresh_in,
                            "cache_read_tokens": cr_tok,
                            "output_tokens": out_tok,
                            "thinking_tokens": int(raw_usage.get("thinking_tokens") or 0),
                            "total_tokens": int(raw_usage.get("total_tokens") or (fresh_in + cr_tok + out_tok)),
                            "context_tokens": raw_in,
                        }
            await asyncio.wait_for(proc.wait(), timeout=15.0)
        except asyncio.TimeoutError as exc:
            await _kill_process_tree(proc)
            raise TemplateBuilderError("Google Gemini timed out analysing the examples.") from exc
        finally:
            await _kill_process_tree(proc)
            try:
                await asyncio.wait_for(stderr_task, timeout=2.0)
            except Exception:
                stderr_task.cancel()
    final = "".join(text_parts).strip()
    if not final:
        raise TemplateBuilderError(agy_error or "Google Gemini returned an empty response. Try again or pick another model.")
    return final, usage, chosen


async def generate_template_with_ai(
    *,
    config: AppConfig,
    db: Any,
    ops: Any,
    reference_ids: list[str],
    notes: str = "",
    model: Optional[str] = None,
    profile_id: Optional[str] = None,
    previous_draft: Optional[dict[str, Any]] = None,
    refinement: Optional[str] = None,
) -> dict[str, Any]:
    """Inspect uploaded reel screenshots/videos + notes and generate a validated brand template."""
    references = await asyncio.to_thread(_load_references, config, reference_ids)
    notes_clean = (notes or "").strip()
    refinement_clean = (refinement or "").strip()
    if not references and not notes_clean and not refinement_clean:
        raise TemplateBuilderError("Upload at least one example screenshot/reel or describe the style you want.")

    prompt_fonts, installed_fonts = await asyncio.to_thread(_curated_font_list, config)
    image_paths = [Path(ref["ai_image_path"]) for ref in references]
    staged_hints = [f"example_{i}.jpg" for i in range(1, len(image_paths) + 1)] if image_paths else None

    chosen_model = str(model or "").strip() or await asyncio.to_thread(_pick_default_model, db, config)
    frontier_route: Optional[tuple[str, str, str, str, str]] = None
    if chosen_model.startswith("gemini:") or chosen_model.startswith("grok:"):
        frontier_route = await asyncio.to_thread(frontier_accounts.resolve_frontier_route, db, config, chosen_model)
    use_cli_image_hints = bool(frontier_route and frontier_route[1] != "api" and frontier_route[0] == "gemini")
    prompt = _build_template_prompt(
        references=references,
        notes=notes_clean,
        prompt_fonts=prompt_fonts,
        previous_draft=previous_draft,
        refinement=refinement_clean,
        image_filename_hints=staged_hints if use_cli_image_hints else None,
    )

    started = time.monotonic()
    usage: dict[str, Any] = {}
    provider_used = "codex"
    billing_mode = "subscription"
    account_label = "Default"
    used_model = chosen_model
    status = "completed"

    try:
        if model_catalog.is_claude(chosen_model):
            provider_used = "claude"
            acc = await asyncio.to_thread(frontier_accounts.active_claude_account, db, config, probe_cli=False)
            account_label = str(acc.get("email") or acc.get("label") or "Default Claude")
            raw_text, usage, used_model = await _run_claude_vision(
                db, config, model=chosen_model, prompt=prompt, image_paths=image_paths
            )
        elif openai_compat_runner.is_local_model(chosen_model):
            provider_used = "local"
            billing_mode = "local"
            account_label = "Local AI"
            saved_url_row = db.query_one("SELECT value FROM app_preferences WHERE key = 'local_llm_url'")
            saved_key_row = db.query_one("SELECT value FROM app_preferences WHERE key = 'local_llm_api_key'")
            saved_url = str(saved_url_row["value"]) if saved_url_row else ""
            saved_key = str(saved_key_row["value"]) if saved_key_row else ""
            prov_key, raw_model = openai_compat_runner.parse_local_model_id(chosen_model)
            endpoints = openai_compat_runner.configured_endpoints(
                config.ollama_url, custom_url=saved_url, custom_key=saved_key
            )
            endpoint = next((ep for ep in endpoints if ep["key"] == prov_key), endpoints[0] if endpoints else None)
            if not endpoint:
                raise TemplateBuilderError("Local AI server is not configured.")
            raw_text, usage, used_model = await _run_openai_compat_vision(
                base_url=endpoint["base_url"],
                api_key=endpoint.get("api_key", ""),
                raw_model=raw_model,
                prompt=prompt,
                image_paths=image_paths,
            )
        elif frontier_route is not None:
            f_provider, f_mode, f_base, f_key, f_model = frontier_route
            provider_used = f_provider
            if f_mode == "api":
                billing_mode = "api"
                account_label = "API key"
                raw_text, usage, used_model = await _run_openai_compat_vision(
                    base_url=f_base,
                    api_key=f_key,
                    raw_model=f_model,
                    prompt=prompt,
                    image_paths=image_paths,
                )
            elif f_provider == "gemini":
                billing_mode = "subscription"
                account_label = "Google Antigravity"
                raw_text, usage, used_model = await _run_agy_cli_vision(
                    raw_model=f_model,
                    prompt=prompt,
                    image_paths=image_paths,
                )
            else:
                raise TemplateBuilderError(
                    "Grok CLI vision is not available without an xAI API key. Switch to Claude, ChatGPT/Codex, Gemini, or add a Grok API key in Settings."
                )
        else:
            provider_used = "codex"
            acc = await asyncio.to_thread(frontier_accounts.active_codex_account, db, config)
            account_label = str(acc.get("email") or acc.get("label") or "Default Codex")
            raw_text, usage, used_model = await _run_codex_vision(
                db, config, ops, model=chosen_model, prompt=prompt, image_paths=image_paths
            )

        parsed = parse_and_validate_ai_template(
            raw_text,
            installed_fonts=installed_fonts,
            references=references,
        )
    except Exception:
        status = "error"
        raise
    finally:
        if usage:
            usage_analytics.record_usage(
                db,
                provider=provider_used,
                billing_mode=billing_mode,
                account_label=account_label,
                model=used_model,
                task_kind="template_builder",
                profile_id=profile_id,
                duration_ms=int((time.monotonic() - started) * 1000),
                status=status,
                **usage,
            )

    parsed["model_used"] = used_model
    parsed["provider_used"] = provider_used
    parsed["preview_backdrop_url"] = references[0]["preview_url"] if references else None
    return parsed
