from __future__ import annotations

import io
import json
import subprocess
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from backend.app.config import AppConfig
from backend.app.main import create_app
from backend.app.services import ai_template_builder


def _make_sample_reel_png() -> bytes:
    img = Image.new("RGB", (540, 960), "#101828")
    draw = ImageDraw.Draw(img)
    draw.rectangle([0, 0, 540, 480], fill="#1d2939")
    draw.rectangle([0, 480, 540, 960], fill="#0f172a")
    draw.text((130, 680), "THAT CHANGED EVERYTHING", fill="#FF5FA2")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_sample_video_bytes(ffmpeg_path: str, tmp_path: Path) -> bytes:
    out = tmp_path / "sample_reel.mp4"
    res = subprocess.run(
        [
            ffmpeg_path,
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=#182438:s=360x640:r=30:d=2.4",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(out),
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert res.returncode == 0, res.stderr
    return out.read_bytes()


def test_parse_and_validate_ai_template_normalizes_aliases_and_fonts() -> None:
    raw = """Here is your brand template:
```json
{
  "template_name": "Punchy Pink Podcast",
  "show_name_suggestion": "Late Night Pod",
  "summary": "High-energy uppercase captions with hot pink karaoke highlights.",
  "observations": ["9:16 vertical split screen", "Hot pink active word highlight"],
  "template_config": {
    "output": {"format": "9:16", "fps": 30},
    "captions": {
      "font_family": "SomeUninstalledCustomFont",
      "font_size": 70,
      "primary_color": "#fff",
      "highlight_color": "ff5fa2",
      "outline_color": "#000",
      "outline_width": 25,
      "vertical_position": 0.74,
      "uppercase": true,
      "max_words_per_card": 3,
      "animation": "karaoke",
      "animation_duration_ms": 130,
      "animation_intensity": 1.15
    },
    "layout": {
      "mode": "split",
      "allowed_modes": ["split", "fill"]
    },
    "export": {"quality_crf": 18}
  },
  "ai_clipping": {
    "max_clip_seconds": 45,
    "ai_instructions": "Focus on funny banter and quick reactions."
  }
}
```"""
    parsed = ai_template_builder.parse_and_validate_ai_template(
        raw,
        installed_fonts=["Arial Black", "Impact", "Georgia"],
        references=[],
    )
    cfg = parsed["template_config"]
    assert parsed["template_name"] == "Punchy Pink Podcast"
    assert cfg["output"]["format"] == "portrait_9_16"
    assert cfg["output"]["width"] == 1080
    assert cfg["output"]["height"] == 1920
    assert cfg["captions"]["font_family"] in {"Arial Black", "Arial", "Impact", "Georgia"}
    assert "not installed" in parsed["font_match_note"].lower()
    assert cfg["captions"]["primary_color"] == "#FFFFFF"
    assert cfg["captions"]["highlight_color"] == "#FF5FA2"
    assert cfg["captions"]["outline_color"] == "#000000"
    assert cfg["captions"]["outline_width"] == 20.0  # clamped cleanly
    assert cfg["captions"]["vertical_position"] == 74.0  # converted 0.74 -> 74
    assert cfg["captions"]["animation"] == "highlight"
    assert cfg["layout"]["mode"] == "split_50_50"
    assert cfg["layout"]["allowed_modes"] == ["split_50_50", "center"]
    assert parsed["ai_clipping"]["max_clip_seconds"] == 45


def test_upload_image_and_video_references_and_generate_via_api(tmp_path: Path) -> None:
    cfg = AppConfig(
        data_dir=tmp_path,
        database_path=tmp_path / "ai-tpl.sqlite",
        cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "outputs",
        frontend_dist=tmp_path / "dist",
    )
    app = create_app(cfg)
    with TestClient(app) as client:
        # 1) Upload PNG screenshot
        png_bytes = _make_sample_reel_png()
        up_img = client.post(
            "/api/templates/ai-references/upload?filename=reel_shot.png",
            content=png_bytes,
            headers={"Content-Type": "image/png"},
        )
        assert up_img.status_code == 200, up_img.text
        ref_img = up_img.json()["reference"]
        assert ref_img["kind"] == "image"
        assert ref_img["width"] == 540
        assert ref_img["height"] == 960
        assert ref_img["frame_count"] == 1

        prev_resp = client.get(ref_img["preview_url"])
        assert prev_resp.status_code == 200
        assert prev_resp.headers["content-type"].startswith("image/jpeg")

        # 2) Upload real synthetic 2.4s vertical MP4 video -> extracts 3 frames & stitches contact sheet
        mp4_bytes = _make_sample_video_bytes(cfg.ffmpeg_path, tmp_path)
        up_vid = client.post(
            "/api/templates/ai-references/upload?filename=example_reel.mp4",
            content=mp4_bytes,
            headers={"Content-Type": "video/mp4"},
        )
        assert up_vid.status_code == 200, up_vid.text
        ref_vid = up_vid.json()["reference"]
        assert ref_vid["kind"] == "video"
        assert ref_vid["width"] == 360
        assert ref_vid["height"] == 640
        assert ref_vid["frame_count"] == 3

        # Raw MP4 should be cleaned up immediately after frame extraction
        refs_dir = cfg.cache_dir / "template-ai-refs"
        assert not list(refs_dir.glob("*_raw.mp4"))

        # 3) Generate via mocked Claude vision runner & verify full API contract
        mock_json = json.dumps({
            "template_name": "Pink Split Podcast",
            "show_name_suggestion": "My Podcast",
            "summary": "Clean 9:16 template matching your pink karaoke reel.",
            "observations": ["9:16 vertical", "Pink karaoke word highlight"],
            "font_match_note": "",
            "template_config": {
                "output": {"format": "portrait_9_16", "fps": 30},
                "captions": {
                    "font_family": "Arial Black",
                    "font_size": 68,
                    "primary_color": "#FFFFFF",
                    "highlight_color": "#FF5FA2",
                    "outline_color": "#000000",
                    "outline_width": 6,
                    "vertical_position": 72,
                    "uppercase": True,
                    "max_words_per_card": 3,
                    "animation": "highlight",
                    "animation_duration_ms": 120,
                    "animation_intensity": 1.1,
                },
                "layout": {"mode": "split_50_50", "allowed_modes": ["split_50_50", "center"]},
                "export": {"quality_crf": 19},
            },
            "ai_clipping": {"max_clip_seconds": 60, "ai_instructions": "Keep punchlines snappy."},
        })

        with patch.object(
            ai_template_builder,
            "_run_claude_vision",
            new=AsyncMock(return_value=(mock_json, {"input_tokens": 900, "output_tokens": 220, "total_tokens": 1120}, "claude-sonnet-4-6")),
        ) as mock_claude:
            gen = client.post(
                "/api/templates/ai-generate",
                json={
                    "reference_ids": [ref_img["id"], ref_vid["id"]],
                    "notes": "Match these two reels",
                    "model": "claude-sonnet",
                },
            )
            assert gen.status_code == 200, gen.text
            body = gen.json()
            assert body["template_name"] == "Pink Split Podcast"
            assert body["template_config"]["captions"]["highlight_color"] == "#FF5FA2"
            assert body["template_config"]["layout"]["allowed_modes"] == ["split_50_50", "center"]
            assert body["provider_used"] == "claude"
            assert body["preview_backdrop_url"] == ref_img["preview_url"]
            assert mock_claude.await_count == 1
            # Verify BOTH reference JPEG images were handed to the vision runner
            called_images = mock_claude.await_args.kwargs["image_paths"]
            assert len(called_images) == 2
            assert all(p.is_file() for p in called_images)
