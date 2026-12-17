from copy import deepcopy
from types import SimpleNamespace
import shutil
import subprocess

import numpy as np
import pytest

from backend.app.domain import validate_timeline, ValidationError
from backend.app.services import crop_suggestions as module
from backend.app.services.crop_suggestions import CropSuggestionService
from backend.app.services.exports import build_video_filter, build_ass_document
from backend.tests.test_slow_zoom import sample


@pytest.mark.parametrize("duration", [.001, 1/30, .12, 1.9])
def test_tracking_short_chunks_and_selected_scene_geometry(monkeypatch, tmp_path, duration):
    reads = []
    class Capture:
        position = 0
        def isOpened(self): return True
        def set(self, _prop, value): self.position = value / 1000
        def get(self, _prop): return 30
        def read(self):
            reads.append(self.position)
            self.position += 1/30
            return True, np.zeros((100, 200, 3), dtype=np.uint8)
        def release(self): pass
    class Tracker:
        def init(self, _frame, box): self.box = box
        def update(self, _frame): return True, self.box
    monkeypatch.setattr(module, "cv2", SimpleNamespace(VideoCapture=lambda _: Capture(), CAP_PROP_POS_MSEC=0, CAP_PROP_FPS=1, TrackerMIL_create=Tracker))
    service = CropSuggestionService(None)
    monkeypatch.setattr(service, "_profile_tracking_settings", lambda *_: ("auto", "smooth", False))
    monkeypatch.setattr(service, "_context", lambda _: {})
    monkeypatch.setattr(service, "_select_media", lambda _: (tmp_path / "fake.mp4", "proxy"))
    monkeypatch.setattr(service, "_media_fingerprint", lambda *_: {})
    value = sample()
    value["camera_scenes"][0].update(end=duration, layout="split_50_50", crop=dict(x=.5,y=.5,zoom=1.4))
    result = service.track_subject("test", value, scene_start=0, scene_end=duration, seed_time=duration,
                                   seed=dict(x=.7,y=.3,width=.12,height=.2))
    assert result["usable"]
    assert result["keyframes"][0]["time"] == 0
    assert result["keyframes"][-1]["time"] == pytest.approx(duration, abs=.001)
    assert all(frame["zoom"] == 1.4 for frame in result["keyframes"])
    assert all(0 <= time < duration for time in reads)
    assert result["tracking_target"]["source_width"] == 200


def test_subject_lock_rejects_switches_and_invalid_boxes():
    previous = (30, 20, 20, 25)
    assert CropSuggestionService._same_tracking_box(previous, (32,21,21,25),200,100)
    for box in [(130,20,20,25), (30,20,100,90), (float("nan"),20,20,25), (30,20,0,25)]:
        assert not CropSuggestionService._same_tracking_box(previous, box,200,100)


@pytest.mark.parametrize("layout,target", [("center","all"),("split_50_50","primary"),("show_stack","primary"),("show_stack","all")])
@pytest.mark.parametrize("cut", [False, True])
def test_tracking_zoom_real_render_and_roundtrip(tmp_path, layout, target, cut):
    if not shutil.which("ffmpeg"): pytest.skip("FFmpeg unavailable")
    t = sample(); t["layout"] = layout
    if cut: t["cuts"] = [dict(id="removed",start=.5,end=1)]
    scene = t["camera_scenes"][0]
    scene["slow_zoom"].update(target=target,follow_tracking=True)
    scene["tracking_target"] = dict(source_width=160,source_height=90,keyframes=[dict(time=0,x=.3,y=.25),dict(time=2,x=.7,y=.4)])
    original = deepcopy(t)
    t = validate_timeline(t,source_duration=4)
    assert t["camera_scenes"][0]["tracking_target"] == original["camera_scenes"][0]["tracking_target"]
    ass = tmp_path / "captions.ass"; ass.write_text(build_ass_document(t),encoding="utf-8-sig")
    graph = build_video_filter(t,ass,source_fps=30)
    assert "clip((" in graph
    script = tmp_path / "graph.txt"; script.write_text(graph)
    rendered = subprocess.run(["ffmpeg","-v","error","-f","lavfi","-i","testsrc=size=160x90:rate=30:duration=4",
        "-filter_complex_script",str(script),"-map","[vout]","-an","-pix_fmt","gray","-f","rawvideo","-"],capture_output=True,timeout=40)
    assert rendered.returncode == 0, rendered.stderr.decode()
    assert len(rendered.stdout) == (105 if cut else 120)*90*160
    scene = t["camera_scenes"][0]; scene["slow_zoom"]["follow_tracking"] = False
    assert "clip((" not in build_video_filter(t,ass,source_fps=30)


def test_tracking_metadata_validation():
    t = sample(); scene=t["camera_scenes"][0]
    scene["slow_zoom"]["follow_tracking"] = "true"
    with pytest.raises(ValidationError): validate_timeline(t,4)
    scene["slow_zoom"]["follow_tracking"] = True
    scene["tracking_target"] = dict(source_width=160,source_height=90,keyframes=[dict(time=0,x=float("nan"),y=.5)])
    with pytest.raises(ValidationError): validate_timeline(t,4)
