"""Render both shipped page templates through the real FFmpeg pipeline.

This is deliberately isolated from the personal Clipzzz database. It creates a
small synthetic source, loads the seeded templates through migrations, applies
each template to the same validated timeline, renders it, and verifies the
result and source-file safety. Evidence is retained as MP4, ASS, preview frame,
and JSON manifest files.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any

from backend.app.db import Database
from backend.app.domain import validate_timeline
from backend.app.services.exports import build_ass_document, build_export_command
from backend.app.services.templates import TemplateService
from backend.app.services.timelines import TimelineService


TEMPLATES = {
    "template-comic-clean-pop": {
        "name": "Comedy — Clean Pop",
        "font": "Arial Black",
        "animation": "pop",
        "animation_fragment": r"\fscx110.000\fscy110.000}Every",
        "highlight_ass": "&H004AE1FF&",
    },
    "template-stories-gold-fade": {
        "name": "Stories — Gold Story",
        "font": "Georgia",
        "animation": "fade",
        "animation_fragment": r"\alpha&HD3&}Every",
        "highlight_ass": "&H005AB4D7&",
    },
}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def run(command: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, check=True, capture_output=True, text=True)


def base_timeline() -> dict[str, Any]:
    words = [
        ("one", "Every", 0.25, 0.65),
        ("two", "page", 0.65, 1.00),
        ("three", "deserves", 1.00, 1.45),
        ("four", "its", 1.45, 1.70),
        ("five", "own", 1.70, 2.05),
        ("six", "story", 2.05, 2.55),
    ]
    return {
        "clip_start": 0.0,
        "clip_end": 3.5,
        "layout": "center",
        "crop": {"x": 0.5, "y": 0.5, "zoom": 1.0},
        "crop_keyframes": [],
        "volume": 0.8,
        "cuts": [],
        "keep_pauses": True,
        "output": {"format": "portrait_9_16", "fps": 30},
        "export": {"quality": 19},
        "captions": {
            "words": [
                {
                    "id": word_id,
                    "text": text,
                    "originalText": text,
                    "start": start,
                    "end": end,
                    "lineBreakAfter": word_id == "three",
                }
                for word_id, text, start, end in words
            ],
            "style": {},
        },
    }


def probe(ffprobe: str, path: Path) -> dict[str, Any]:
    result = run([
        ffprobe, "-v", "error", "-show_streams", "-show_format",
        "-of", "json", str(path),
    ])
    return json.loads(result.stdout)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-directory", type=Path)
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--ffprobe", default="ffprobe")
    arguments = parser.parse_args()

    ffmpeg = shutil.which(arguments.ffmpeg) or arguments.ffmpeg
    ffprobe = shutil.which(arguments.ffprobe) or arguments.ffprobe
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")[:-3]
    root = (arguments.output_directory or Path("artifacts") / f"template-render-{stamp}").resolve()
    root.mkdir(parents=True, exist_ok=False)

    source = root / "synthetic-source.mp4"
    run([
        ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
        "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=30",
        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
        "-t", "3.5", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "24",
        "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k", str(source),
    ])
    source_before = {"sha256": sha256(source), "size": source.stat().st_size, "mtime_ns": source.stat().st_mtime_ns}

    database = Database(root / "templates.sqlite")
    database.migrate()
    templates = TemplateService(database)
    timelines = TimelineService(database)
    results: list[dict[str, Any]] = []

    for template_id, expected in TEMPLATES.items():
        template = templates.get(template_id)
        if template["name"] != expected["name"]:
            raise RuntimeError(f"{template_id} name changed unexpectedly: {template['name']}")
        projected = timelines._timeline_with_template(validate_timeline(base_timeline(), 3.5), template)
        timeline = validate_timeline(projected, 3.5)
        style = timeline["captions"]["style"]
        if style["fontFamily"] != expected["font"] or style["animation"] != expected["animation"]:
            raise RuntimeError(f"{template['name']} did not reach the timeline styling contract")

        stem = template["slug"]
        ass_path = root / f"{stem}.ass"
        output_path = root / f"{stem}.mp4"
        frame_path = root / f"{stem}-frame.jpg"
        document = build_ass_document(timeline)
        ass_path.write_text(document, encoding="utf-8-sig")
        for required in (
            f"Style: Clipzzz,{expected['font']},",
            expected["animation_fragment"],
            expected["highlight_ass"],
            "PlayResX: 1080",
            "PlayResY: 1920",
        ):
            if required not in document:
                raise RuntimeError(f"{template['name']} ASS evidence is missing {required!r}")

        command = build_export_command(
            ffmpeg, source, output_path, ass_path, timeline,
            encoder="libx264", quality=int(timeline["export"]["quality"]),
        )
        run(command)
        media = probe(ffprobe, output_path)
        video = next(stream for stream in media["streams"] if stream.get("codec_type") == "video")
        audio = next(stream for stream in media["streams"] if stream.get("codec_type") == "audio")
        if (video.get("codec_name"), int(video.get("width", 0)), int(video.get("height", 0))) != ("h264", 1080, 1920):
            raise RuntimeError(f"{template['name']} output is not H.264 1080x1920")
        if audio.get("codec_name") != "aac":
            raise RuntimeError(f"{template['name']} output audio is not AAC")
        run([
            ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-ss", "1.2",
            "-i", str(output_path), "-frames:v", "1", "-q:v", "2", str(frame_path),
        ])
        if output_path.stat().st_size < 100_000 or frame_path.stat().st_size < 10_000:
            raise RuntimeError(f"{template['name']} rendered evidence is unexpectedly small")
        results.append({
            "template_id": template_id,
            "template_name": template["name"],
            "font": style["fontFamily"],
            "animation": style["animation"],
            "format": timeline["output"]["format"],
            "width": int(video["width"]),
            "height": int(video["height"]),
            "video_codec": video["codec_name"],
            "audio_codec": audio["codec_name"],
            "quality": timeline["export"]["quality"],
            "video": str(output_path),
            "captions": str(ass_path),
            "preview_frame": str(frame_path),
        })

    source_after = {"sha256": sha256(source), "size": source.stat().st_size, "mtime_ns": source.stat().st_mtime_ns}
    if source_after != source_before:
        raise RuntimeError("The synthetic source changed while rendering seeded templates")
    manifest = {
        "ok": True,
        "isolated": True,
        "source": str(source),
        "source_unchanged": source_after,
        "templates": results,
    }
    manifest_path = root / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({**manifest, "manifest": str(manifest_path)}, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
