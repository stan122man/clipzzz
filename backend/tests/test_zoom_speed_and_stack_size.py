"""Two per-clip settings: how fast a slow zoom moves, and how tall the Stacked top frame is.

Both are left out of a saved clip at their standard value, so every clip made
before they existed keeps its exact saved form and renders exactly as before.
"""
from __future__ import annotations

import re
import shutil
import subprocess

import pytest

from backend.app.domain import ValidationError, slow_zoom_speed, stack_top, validate_timeline
from backend.app.services.exports import build_ass_document, build_video_filter
from backend.tests.test_slow_zoom import sample


def _saved(**zoom):
    clip = sample()
    clip["camera_scenes"][0]["slow_zoom"].update(zoom)
    return validate_timeline(clip, source_duration=5)


def _progress(graph: str) -> str:
    """The zoom's progress term: min(1,on/<fps>/<seconds to reach full zoom>)."""
    return re.search(r"min\(1,on/[0-9.]+/[0-9.]+\)", graph).group(0)


def test_zoom_speed_is_saved_only_when_it_is_not_the_normal_speed():
    assert "speed" not in _saved()["camera_scenes"][0]["slow_zoom"]
    assert "speed" not in _saved(speed=1)["camera_scenes"][0]["slow_zoom"]
    assert _saved(speed=2)["camera_scenes"][0]["slow_zoom"]["speed"] == 2
    assert _saved(speed=0.5)["camera_scenes"][0]["slow_zoom"]["speed"] == 0.5
    for bad in (0.1, 5, "fast", float("nan"), True):
        with pytest.raises(ValidationError):
            _saved(speed=bad)
    assert slow_zoom_speed({}) == 1 and slow_zoom_speed({"speed": 3}) == 3 and slow_zoom_speed({"speed": 99}) == 4


def test_a_faster_zoom_reaches_full_strength_sooner_and_the_normal_speed_is_unchanged(tmp_path):
    ass = tmp_path / "captions.ass"
    normal = build_video_filter(_saved(), ass, source_fps=30)
    assert build_video_filter(_saved(speed=1), ass, source_fps=30) == normal
    # The first chunk is 2 s long: the zoom takes all of it, half of it at 2x, twice it at 0.5x.
    assert _progress(normal) == "min(1,on/30.000000000/2.000000000)"
    assert _progress(build_video_filter(_saved(speed=2), ass, source_fps=30)) == "min(1,on/30.000000000/1.000000000)"
    assert _progress(build_video_filter(_saved(speed=0.5), ass, source_fps=30)) == "min(1,on/30.000000000/4.000000000)"


def _stack(**extra):
    clip = sample()
    clip["layout"] = "show_stack"
    clip["output"] = dict(format="source", width=1080, height=1920, fps=30)
    clip.update(extra)
    return validate_timeline(clip, source_duration=5)


def test_the_interviews_top_frame_size_is_saved_only_when_changed():
    assert "stack_top" not in _stack()
    assert "stack_top" not in _stack(stack_top=0.24)
    assert _stack(stack_top=0.316)["stack_top"] == 0.316
    for bad in (0.05, 0.6, "big", float("inf"), True):
        with pytest.raises(ValidationError):
            _stack(stack_top=bad)
    assert stack_top({}) == 0.24 and stack_top({"stack_top": 0.3}) == 0.3 and stack_top({"stack_top": 2}) == 0.45


@pytest.mark.parametrize("scenes", [True, False])
def test_the_export_gives_the_top_frame_the_chosen_height(tmp_path, scenes):
    ass = tmp_path / "captions.ass"

    def graph(**extra):
        clip = _stack(**extra)
        if not scenes:
            clip.pop("camera_scenes")
        return build_video_filter(clip, ass, source_fps=30)

    standard = graph()
    assert "crop=1080:460:" in standard and "crop=1080:1460:" in standard          # 24% of 1920, as always
    assert graph(stack_top=0.24) == standard
    taller = graph(stack_top=0.3)
    assert "crop=1080:576:" in taller and "crop=1080:1344:" in taller              # 30%, and the speaker box takes the rest
    assert "crop=1080:460:" not in taller


@pytest.mark.parametrize("scenes", [True, False])
@pytest.mark.parametrize("size", [0.12, 0.24, 0.45])
def test_every_top_frame_size_really_renders(tmp_path, scenes, size):
    """A top frame taller than the picture itself must fill its width, not fail to crop."""
    if not shutil.which("ffmpeg"):
        pytest.skip("FFmpeg unavailable")
    clip = sample()
    clip["layout"] = "show_stack"
    clip["output"] = dict(format="source", width=180, height=320, fps=30)
    clip["stack_top"] = size
    clip = validate_timeline(clip, source_duration=5)
    if not scenes:
        clip.pop("camera_scenes")
    ass = tmp_path / "captions.ass"
    ass.write_text(build_ass_document(clip), encoding="utf-8-sig")
    script = tmp_path / "render.filter"
    script.write_text(build_video_filter(clip, ass, source_fps=30))
    out = tmp_path / "out.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=320x180:rate=30:duration=4",
                    "-filter_complex_script", str(script), "-map", "[vout]", "-an", "-frames:v", "20", str(out)],
                   check=True, cwd=tmp_path)
    probe = subprocess.check_output(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                                     "stream=width,height", "-of", "csv=p=0", str(out)], text=True).strip()
    assert probe == "180,320"
