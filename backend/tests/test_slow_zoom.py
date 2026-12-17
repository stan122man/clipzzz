from copy import deepcopy
import shutil
import subprocess

import pytest

from backend.app.domain import validate_timeline, ValidationError
from backend.app.services.exports import build_video_filter, build_ass_document, export_variant_timeline
from backend.tests.test_export_command import timeline


def sample():
    t = timeline()
    t.update(clip_start=0, clip_end=4, crop_keyframes=[], cuts=[])
    t["captions"]["words"] = []
    t["output"] = dict(format="source", width=90, height=160, fps=30)
    t["camera_scenes"] = [dict(id=str(i), start=i*2, end=(i+1)*2,
                              crop=dict(x=.5, y=.5, zoom=1)) for i in range(2)]
    t["camera_scenes"][0]["slow_zoom"] = dict(enabled=True, amount=1.4, x=.25, y=.3)
    return t


def test_zoom_validation_roundtrip_and_original_export_is_non_destructive():
    t = sample()
    saved = validate_timeline(t, source_duration=5)
    assert saved["camera_scenes"][0]["slow_zoom"] == t["camera_scenes"][0]["slow_zoom"]
    original = deepcopy(saved)
    x = export_variant_timeline(saved, "original_16_9")
    assert "slow_zoom" not in x["camera_scenes"][0]
    assert saved == original
    saved["camera_scenes"][0]["slow_zoom"]["enabled"] = False
    assert validate_timeline(saved, source_duration=5)["camera_scenes"][0]["slow_zoom"]["amount"] == 1.4


@pytest.mark.parametrize("change", [dict(amount=2), dict(x=-.1), dict(y=1.01), dict(amount=float("nan")), dict(enabled="false"), dict(target="bad"), dict(target=[]), dict(target=None)])
def test_zoom_rejects_invalid_settings(change):
    t = sample()
    t["camera_scenes"][0]["slow_zoom"].update(change)
    with pytest.raises(ValidationError):
        validate_timeline(t, source_duration=5)


@pytest.mark.parametrize("cut", [False, True])
def test_real_render_zoom_resets_at_next_scene_without_changing_frame_count(tmp_path, cut):
    if not shutil.which("ffmpeg"):
        pytest.skip("FFmpeg unavailable")
    t = sample()
    if cut:
        t["cuts"] = [dict(id="pause", start=.5, end=1)]
    ass = tmp_path / "captions.ass"
    ass.write_text(build_ass_document(t), encoding="utf-8-sig")
    script = tmp_path / "render.filter"
    graph = build_video_filter(t, ass, source_fps=30)
    assert graph.count("zoompan=") == 1
    assert graph.index("zoompan=") < graph.index("ass=")
    script.write_text(graph)
    # Static pattern: frame changes can only come from the zoom, not motion.
    raw = subprocess.check_output(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
        "testsrc=size=160x90:rate=30:duration=4,select=eq(n\\,0),loop=loop=119:size=1:start=0,setpts=N/30/TB",
        "-filter_complex_script", str(script), "-map", "[vout]", "-an", "-pix_fmt", "gray",
        "-fps_mode", "passthrough", "-f", "rawvideo", "-"])
    size = 90 * 160
    frames = [raw[i:i+size] for i in range(0, len(raw), size)]
    boundary = 45 if cut else 60
    assert len(frames) == (105 if cut else 120)
    difference = lambda a, b: sum(abs(x-y) for x, y in zip(a, b)) / size
    assert difference(frames[0], frames[boundary-1]) > 10
    assert difference(frames[0], frames[boundary]) < 3
    assert frames[boundary] == frames[-1]


@pytest.mark.parametrize("layout,target,box", [
    ("split_50_50", "primary", (0, 0, 120, 150)),
    ("split_50_50", "secondary", (0, 150, 120, 150)),
    ("show_stack", "primary", (0, 72, 120, 228)),
    ("show_stack", "secondary", (0, 0, 120, 72)),
    ("three", "tertiary", (0, 200, 120, 100)),
    ("four", "quaternary", (60, 150, 60, 150)),
])
@pytest.mark.parametrize("cut", [False, True])
def test_panel_zoom_render_leaves_other_panels_unchanged(tmp_path, layout, target, box, cut):
    if not shutil.which("ffmpeg"):
        pytest.skip("FFmpeg unavailable")
    import numpy as np
    t = sample()
    t["layout"] = layout
    if cut:
        t["cuts"] = [dict(id="pause", start=.5, end=1)]
    t["output"].update(width=120, height=300)
    t["camera_scenes"][0]["slow_zoom"]["target"] = target
    t = validate_timeline(t, source_duration=5)
    assert t["camera_scenes"][0]["slow_zoom"]["target"] == target
    ass = tmp_path / "captions.ass"
    ass.write_text(build_ass_document(t), encoding="utf-8-sig")
    script = tmp_path / "render.filter"
    script.write_text(build_video_filter(t, ass, source_fps=30))
    raw = subprocess.check_output(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
        "testsrc=size=160x90:rate=30:duration=4,select=eq(n\\,0),loop=loop=119:size=1:start=0,setpts=N/30/TB",
        "-filter_complex_script", str(script), "-map", "[vout]", "-an", "-pix_fmt", "gray",
        "-fps_mode", "passthrough", "-f", "rawvideo", "-"])
    frames = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 300, 120)
    assert len(frames) == (105 if cut else 120)
    boundary = 45 if cut else 60
    x, y, w, h = box
    mask = np.zeros((300, 120), dtype=bool)
    mask[y:y+h, x:x+w] = True
    assert np.array_equal(frames[0][~mask], frames[boundary-1][~mask])
    assert np.abs(frames[0][mask].astype(float) - frames[boundary-1][mask]).mean() > 5
    # The next chunk is unzoomed and no effect leaks across the boundary.
    assert np.array_equal(frames[boundary], frames[-1])
    assert np.abs(frames[0].astype(float) - frames[boundary]).mean() < 4


@pytest.mark.parametrize("layout,expected", [("center", "s=90x160"), ("split_50_50", "s=90x80")])
def test_zoom_falls_back_to_main_camera_if_layout_removes_selected_panel(tmp_path, layout, expected):
    t = sample()
    t["layout"] = layout
    t["camera_scenes"][0]["slow_zoom"]["target"] = "quaternary"
    graph = build_video_filter(t, tmp_path / "caption.ass", source_fps=30)
    assert graph.count("zoompan=") == 1
    assert expected in graph
