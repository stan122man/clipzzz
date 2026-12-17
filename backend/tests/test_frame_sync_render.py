"""End-to-end frame tests: inspecting filter text alone missed timebase rounding."""
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from backend.app.services.exports import build_ass_document, build_video_filter
from backend.app.services.edit_preview import EditPreviewService
from backend.tests.test_export_command import timeline

BOUNDS = [0, 164, 403, 425, 474, 592, 711, 905, 977, 1278, 1335, 1413]


@pytest.fixture(scope="module")
def frame_grid(tmp_path_factory):
    if not shutil.which("ffmpeg"):
        pytest.skip("FFmpeg unavailable")
    folder = tmp_path_factory.mktemp("frame-sync")
    source = folder / "grid.mp4"
    # Each shot puts the subject on the opposite side. A wrong crop is black.
    # A coarse 1/30 timebase reproduces the actual imported MP4's rounding.
    left = (bytes([255]) * (80 * 3) + bytes(80 * 3)) * 90
    right = (bytes(80 * 3) + bytes([255]) * (80 * 3)) * 90
    raw = b"".join((left if i % 2 == 0 else right) * (b-a)
                   for i, (a, b) in enumerate(zip(BOUNDS, BOUNDS[1:])))
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
                    "-s", "160x90", "-r", "30", "-i", "-", "-an", "-c:v", "libx264",
                    "-crf", "10", "-video_track_timescale", "30", str(source)],
                   input=raw, capture_output=True, check=True)
    return source


@pytest.mark.parametrize("with_cut", [False, True])
@pytest.mark.parametrize("clip_start", [0, 0.017])
def test_every_encoded_frame_uses_its_own_shots_crop(frame_grid, tmp_path, with_cut, clip_start):
    value = timeline()
    value.update(clip_start=clip_start, clip_end=47.1, crop_keyframes=[], layout="center",
                 cuts=[dict(id="cut", start=2.258827283481953, end=4.420212679596603)] if with_cut else [])
    value["output"] = dict(format="source", width=90, height=160, fps=30)
    value["captions"]["words"] = []
    value["camera_scenes"] = [dict(id=str(i), start=max(clip_start, round(a/30, 3)),
                                    end=round(b/30, 3), crop=dict(x=i % 2, y=.5, zoom=1))
                               for i, (a, b) in enumerate(zip(BOUNDS, BOUNDS[1:]))]
    ass = tmp_path / "captions.ass"
    ass.write_text(build_ass_document(value), encoding="utf-8-sig")
    script = tmp_path / "render.filter"
    script.write_text(build_video_filter(value, ass, source_fps=30))
    # Use the real decoder seek and production graph, not mocked timestamps.
    raw = subprocess.check_output(["ffmpeg", "-v", "error", "-ss", str(clip_start), "-i", str(frame_grid),
                                   "-filter_complex_script", str(script), "-map", "[vout]", "-an",
                                   "-pix_fmt", "gray", "-fps_mode", "passthrough", "-f", "rawvideo", "-"])
    size = 90 * 160
    count = len(raw) // size
    assert count == 1413 - int(clip_start > 0) - (65 if with_cut else 0)
    bad = [i for i in range(count) if sum(raw[i*size:(i+1)*size]) / size < 200]
    assert not bad, f"Neighbouring-shot crop on frames {bad}"


def test_prepared_preview_picture_matches_the_frame_clock_after_a_delete(frame_grid, tmp_path):
    if not shutil.which("ffprobe"):
        pytest.skip("FFprobe unavailable")
    source = dict(id="test", original_path=str(frame_grid), proxy_path=str(frame_grid),
                  fps_num=30, fps_den=1, duration_ms=47113, audio_codec=None)
    media = Mock()
    media.read_source.return_value = source
    media.source_cache_dir.return_value = tmp_path
    db = Mock()
    db.query_one.return_value = dict(source_id="test")
    svc = EditPreviewService(SimpleNamespace(db=db, media=media,
                             config=SimpleNamespace(ffmpeg_path="ffmpeg", ffprobe_path="ffprobe")))
    ranges = [dict(sourceStart=0, sourceEnd=2.258827283481953),
              dict(sourceStart=4.420212679596603, sourceEnd=47.113)]
    try:
        result = svc.request("clip", ranges)
        svc.jobs[result["key"]]["future"].result(timeout=90)
        result = svc.request("clip", ranges)
        assert result["status"] == "ready", result
        raw = subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(svc.file("test", result["key"])),
                                       "-vf", "crop=iw/2:ih:0:0,scale=1:1", "-an", "-pix_fmt", "gray",
                                       "-fps_mode", "passthrough", "-f", "rawvideo", "-"])
        assert len(raw) == 1348
        changes = [i for i in range(1, len(raw)) if (raw[i] > 128) != (raw[i-1] > 128)]
        assert changes == [b-65 for b in BOUNDS[1:-1]]
        segment = result["segments"][1]
        for output_frame, source_frame in zip(changes, BOUNDS[1:-1]):
            clock = segment["frameStart"] + output_frame/30 - segment["mediaStart"]
            assert clock == pytest.approx(source_frame/30, abs=1e-8)
        db.execute.assert_not_called()
    finally:
        svc.shutdown()
