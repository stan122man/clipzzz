import json
import shutil
import subprocess

import pytest

from backend.app.services.exports import build_ass_document, build_export_command
from backend.tests.test_export_command import timeline


def test_export_excludes_inherited_chapters_and_metadata(tmp_path):
    value = timeline()
    command = build_export_command("ffmpeg", tmp_path / "source.mkv", tmp_path / "clip.mp4", tmp_path / "subs.ass", value)
    assert command[command.index("-map_chapters") + 1] == "-1"
    assert command[command.index("-map_metadata") + 1] == "-1"


def test_real_export_has_no_full_episode_chapter_track(tmp_path):
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("FFmpeg unavailable")
    metadata = tmp_path / "chapters.txt"
    metadata.write_text(";FFMETADATA1\ntitle=Full DVD episode\n[CHAPTER]\nTIMEBASE=1/1000\nSTART=0\nEND=2400000\ntitle=Original long chapter\n", encoding="utf-8")
    source = tmp_path / "source.mkv"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=24:d=4",
                    "-f", "lavfi", "-i", "sine=frequency=440:duration=4", "-f", "ffmetadata", "-i", str(metadata),
                    "-map", "0:v", "-map", "1:a", "-map_metadata", "2", "-map_chapters", "2", "-c:v", "libx264",
                    "-preset", "ultrafast", "-c:a", "aac", str(source)], check=True)
    value = timeline()
    value.update(clip_start=1, clip_end=3, crop_keyframes=[], output=dict(format="source", width=320, height=180, fps=24))
    value["captions"]["words"] = [dict(id="word", text="Hello", start=1.2, end=1.8)]
    ass = tmp_path / "subs.ass"
    ass.write_text(build_ass_document(value), encoding="utf-8-sig")
    output = tmp_path / "clip.mp4"
    command = build_export_command("ffmpeg", source, output, ass, value, encoder="libx264", source_fps=24)
    subprocess.run(command, check=True)
    probe = json.loads(subprocess.check_output(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-show_chapters", "-of", "json", str(output)]))
    assert not probe.get("chapters")
    assert {stream["codec_type"] for stream in probe["streams"]} == {"video", "audio"}
    assert float(probe["format"]["duration"]) == pytest.approx(2, abs=.1)
    assert all(float(stream["duration"]) < 2.1 for stream in probe["streams"])
    assert "Full DVD episode" not in json.dumps(probe)
    # Reproduce the previous bug with the same render, but automatic chapter copying.
    old = command.copy()
    for option in ("-map_chapters", "-map_metadata"):
        index = old.index(option); del old[index:index + 2]
    old[-1] = str(tmp_path / "old-behaviour.mp4")
    subprocess.run(old, check=True)
    old_probe = json.loads(subprocess.check_output(["ffprobe", "-v", "error", "-show_streams", "-of", "json", old[-1]]))
    assert any(stream["codec_type"] == "data" and float(stream["duration"]) > 2000 for stream in old_probe["streams"])
