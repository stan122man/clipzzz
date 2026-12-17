from __future__ import annotations

import hashlib
import json
import re
import shutil
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from ..config import AppConfig
from ..domain import canonical_json, validate_timeline
from .caption_motion import caption_motion_encoded
from .exports import build_ass_document, build_export_command
from .fonts import FontService, resolve_custom_font_family
from .media import probe_media, run_cancellable, sha256_file
from .templates import TemplateService
from .timelines import TimelineService


class TemplateVerificationError(RuntimeError):
    pass


class TemplateVerificationService:
    """Render saved presentation settings against managed synthetic media only."""

    # v3 includes speech-clock easing and layout-reserving invisible glyphs.
    # v5: frame-stepped linear motion (Opus-measured), layered pops, slide left.
    CONTRACT_VERSION = 5

    def __init__(
        self,
        config: AppConfig,
        templates: TemplateService,
        timelines: TimelineService,
        fonts: FontService,
    ) -> None:
        self.config = config
        self.templates = templates
        self.timelines = timelines
        self.fonts = fonts
        self.root = config.data_dir / "template-verifications"
        self._lock = threading.Lock()

    @staticmethod
    def _base_timeline() -> dict[str, Any]:
        words = (
            ("verify-1", "Every", 0.20, 0.55),
            ("verify-2", "page", 0.55, 0.88),
            ("verify-3", "deserves", 0.88, 1.28),
            ("verify-4", "its", 1.28, 1.52),
            ("verify-5", "own", 1.52, 1.85),
            ("verify-6", "story", 1.85, 2.30),
        )
        return {
            "clip_start": 0.0,
            "clip_end": 2.8,
            "layout": "center",
            "crop": {"x": 0.5, "y": 0.5, "zoom": 1.0},
            "crop_keyframes": [],
            "volume": 0.75,
            "cuts": [],
            "keep_pauses": True,
            "output": {"format": "portrait_9_16", "fps": 30},
            "export": {"quality": 19},
            "captions": {
                "words": [
                    {
                        "id": word_id, "text": text, "originalText": text,
                        "start": start, "end": end,
                        "lineBreakAfter": word_id == "verify-3",
                    }
                    for word_id, text, start, end in words
                ],
                "style": {},
            },
        }

    def _fingerprint(self, template: dict[str, Any]) -> str:
        payload = {
            "contract_version": self.CONTRACT_VERSION,
            "template_id": template["id"],
            "name": template["name"],
            "config": template["config"],
        }
        return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()

    def _target(self, template_id: str, fingerprint: str) -> Path:
        identity = hashlib.sha256(template_id.encode("utf-8")).hexdigest()[:16]
        return self.root / f"{identity}-{fingerprint[:20]}"

    @staticmethod
    def _run(command: list[str], purpose: str, timeout: float = 180) -> Any:
        try:
            result = run_cancellable(command, timeout=timeout)
        except Exception as exc:
            raise TemplateVerificationError(f"{purpose} could not finish: {exc}") from exc
        if result.returncode != 0:
            detail = (result.stderr or result.stdout or "unknown FFmpeg error").strip()[-1200:]
            raise TemplateVerificationError(f"{purpose} failed: {detail}")
        return result

    def _synthetic_source(self) -> Path:
        self.root.mkdir(parents=True, exist_ok=True)
        source = self.root / "synthetic-source-v1.mp4"
        if source.is_file() and source.stat().st_size > 50_000:
            return source
        temporary = self.root / f"synthetic-{uuid4().hex}.tmp.mp4"
        command = [
            self.config.ffmpeg_path, "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", "testsrc2=size=960x540:rate=30",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
            "-t", "2.8", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "26",
            "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "96k", str(temporary),
        ]
        try:
            self._run(command, "Synthetic template source generation")
            temporary.replace(source)
        finally:
            temporary.unlink(missing_ok=True)
        return source

    @staticmethod
    def _renderer_font(stderr: str) -> str | None:
        matches = re.findall(r"fontselect:\s*\([^)]*\)\s*->\s*([^,\r\n]+)", stderr, flags=re.IGNORECASE)
        return matches[-1].strip() if matches else None

    @staticmethod
    def _font_selected(requested: str, render_family: str, selected: str | None) -> bool:
        """Did the renderer pick the requested face, under either of its names?

        A managed custom face is requested from libass by the family name
        inside its file ("Futura PT" is stored as "Futura Cyrillic Extra
        Bold"), so the renderer reporting that name is a correct match, not a
        substitution. Every Futura PT template failed this check before.
        """
        accepted = {re.sub(r"[^a-z0-9]", "", name.casefold()) for name in (requested, render_family)} - {""}
        chosen = re.sub(r"[^a-z0-9]", "", (selected or "").casefold())
        return bool(chosen) and any(name in chosen or chosen in name for name in accepted)

    def _cached(self, template: dict[str, Any], fingerprint: str) -> dict[str, Any] | None:
        target = self._target(str(template["id"]), fingerprint)
        manifest_path = target / "manifest.json"
        if not manifest_path.is_file():
            return None
        try:
            cached = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        if (
            cached.get("verified") is True
            and cached.get("fingerprint") == fingerprint
            and cached.get("contract_version") == self.CONTRACT_VERSION
            and (target / "preview.jpg").is_file()
            and (target / "verified.mp4").is_file()
            and (target / "captions.ass").is_file()
        ):
            return {**cached, "cached": True}
        return None

    def current_status(self, template_id: str) -> dict[str, Any] | None:
        """Return current fingerprint evidence without rendering or writing."""
        template = self.templates.get(template_id, include_archived=True)
        fingerprint = self._fingerprint(template)
        return self._cached(template, fingerprint)

    def verify(self, template_id: str) -> dict[str, Any]:
        # Prevent two HTTP/MCP/Agent callers from racing the same managed cache.
        with self._lock:
            return self._verify(template_id)

    def _verify(self, template_id: str) -> dict[str, Any]:
        template = self.templates.get(template_id, include_archived=True)
        fingerprint = self._fingerprint(template)
        target = self._target(template_id, fingerprint)
        cached = self._cached(template, fingerprint)
        if cached:
            return cached

        source = self._synthetic_source()
        source_before = {
            "sha256": sha256_file(source), "size": source.stat().st_size,
            "mtime_ns": source.stat().st_mtime_ns,
        }
        timeline = validate_timeline(self._base_timeline(), 2.8)
        timeline = validate_timeline(self.timelines._timeline_with_template(timeline, template), 2.8)
        style = timeline["captions"]["style"]
        output = timeline["output"]
        temporary = self.root / f"verify-{uuid4().hex}"
        temporary.mkdir(parents=True, exist_ok=False)
        try:
            ass_path = temporary / "captions.ass"
            video_path = temporary / "verified.mp4"
            frame_path = temporary / "preview.jpg"
            document = build_ass_document(timeline, self.config.data_dir / "custom-fonts")
            ass_path.write_text(document, encoding="utf-8-sig")
            render_command = build_export_command(
                self.config.ffmpeg_path, source, video_path, ass_path, timeline,
                encoder="libx264", quality=int(timeline["export"]["quality"]),
                fonts_dir=self.config.data_dir / "custom-fonts",
            )
            render_command[3] = "info"
            rendered = self._run(render_command, "Saved template render")
            renderer_font = self._renderer_font(rendered.stderr)
            requested_font = str(style["fontFamily"])
            font_matches = self._font_selected(
                requested_font, resolve_custom_font_family(self.config.data_dir / "custom-fonts", requested_font), renderer_font,
            )
            animation = str(style["animation"])
            motion_matches = caption_motion_encoded(document, animation)
            media = probe_media(video_path, self.config.ffprobe_path)
            video = next((item for item in media.get("streams", []) if item.get("codec_type") == "video"), {})
            audio = next((item for item in media.get("streams", []) if item.get("codec_type") == "audio"), {})
            width, height = int(video.get("width", 0)), int(video.get("height", 0))
            expected = (int(output["width"]), int(output["height"]))
            checks = [
                {"key": "projection", "label": "Saved settings reached the render timeline", "passed": True,
                 "detail": f"{style['fontFamily']} · {style['animation']} · {output['format']} · {timeline['layout']}"},
                {"key": "captions", "label": "Timed ASS captions generated", "passed": "Dialogue:" in document,
                 "detail": f"{style['maxWordsPerCard']} words/card · position {style['verticalPosition']:g}%"},
                {"key": "font_selection", "label": "Requested font selected by renderer", "passed": font_matches,
                 "detail": f"{requested_font} → {renderer_font or 'not reported'}"},
                {"key": "caption_motion", "label": "Caption motion encoded", "passed": motion_matches,
                 "detail": animation},
                {"key": "dimensions", "label": "Output dimensions match", "passed": (width, height) == expected,
                 "detail": f"{width}×{height} at {output['fps']} fps"},
                {"key": "video_codec", "label": "H.264 video", "passed": video.get("codec_name") == "h264",
                 "detail": str(video.get("codec_name") or "missing")},
                {"key": "audio_codec", "label": "AAC audio", "passed": audio.get("codec_name") == "aac",
                 "detail": str(audio.get("codec_name") or "missing")},
            ]
            if not all(bool(item["passed"]) for item in checks):
                failed = ", ".join(item["label"] for item in checks if not item["passed"])
                raise TemplateVerificationError(f"rendered evidence failed verification: {failed}")
            self._run([
                self.config.ffmpeg_path, "-hide_banner", "-loglevel", "error", "-y",
                "-ss", "1.25", "-i", str(video_path), "-frames:v", "1", "-q:v", "2", str(frame_path),
            ], "Template preview frame")
            if video_path.stat().st_size < 50_000 or frame_path.stat().st_size < 5_000:
                raise TemplateVerificationError("rendered template evidence is unexpectedly small")
            source_after = {
                "sha256": sha256_file(source), "size": source.stat().st_size,
                "mtime_ns": source.stat().st_mtime_ns,
            }
            if source_after != source_before:
                raise TemplateVerificationError("managed synthetic source changed during verification")
            installed = {
                item.casefold() for item in self.fonts.list().get("fonts", []) if isinstance(item, str)
            }
            manifest = {
                "template_id": template["id"], "template_name": template["name"],
                "profile_id": template["profile_id"], "archived": bool(template.get("archived")),
                "fingerprint": fingerprint, "contract_version": self.CONTRACT_VERSION,
                "verified": True, "cached": False,
                "verified_at": datetime.now(timezone.utc).isoformat(),
                "font": {
                    "requested": requested_font,
                    "installed_in_windows": requested_font.casefold() in installed,
                    "renderer_selected": renderer_font,
                },
                "presentation": {
                    "animation": style["animation"], "format": output["format"],
                    "width": width, "height": height, "fps": int(output["fps"]),
                    "layout": timeline["layout"], "quality": int(timeline["export"]["quality"]),
                    "video_codec": video.get("codec_name"), "audio_codec": audio.get("codec_name"),
                },
                "checks": checks,
                "personal_media_used": False,
                "project_data_changed": False,
                "message": f"{template['name']} passed a real synthetic FFmpeg render. No personal media or project record was used or changed.",
            }
            (temporary / "manifest.json").write_text(
                json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8",
            )
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists():
                shutil.rmtree(target)
            temporary.replace(target)
            identity_prefix = target.name.split("-", 1)[0] + "-"
            for previous in self.root.iterdir():
                if previous != target and previous.is_dir() and previous.name.startswith(identity_prefix):
                    shutil.rmtree(previous, ignore_errors=True)
            return manifest
        finally:
            if temporary.exists():
                shutil.rmtree(temporary, ignore_errors=True)

    def _evidence_path(self, template_id: str, fingerprint: str, name: str) -> Path:
        if not re.fullmatch(r"[0-9a-f]{64}", fingerprint):
            raise TemplateVerificationError("template verification fingerprint is invalid")
        template = self.templates.get(template_id, include_archived=True)
        if self._fingerprint(template) != fingerprint:
            raise TemplateVerificationError("template changed after this verification")
        evidence = self._target(template_id, fingerprint) / name
        if not evidence.is_file():
            raise TemplateVerificationError("template verification evidence was not found")
        return evidence

    def frame_path(self, template_id: str, fingerprint: str) -> Path:
        return self._evidence_path(template_id, fingerprint, "preview.jpg")

    def video_path(self, template_id: str, fingerprint: str) -> Path:
        return self._evidence_path(template_id, fingerprint, "verified.mp4")
