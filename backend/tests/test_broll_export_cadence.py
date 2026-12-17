import shutil
import subprocess

import pytest

from backend.app.services.exports import _overlay_tail


@pytest.mark.parametrize("placement", ["fullscreen", "free", "story_bottom"])
def test_variable_timestamp_video_keeps_every_motion_frame(placement):
    """Actual FFmpeg regression: 24fps footage on a 60Hz timestamp grid.

    At this non-frame-aligned offset, previous-frame framesync repeats/skips
    alternate frames. Each test frame has a unique, steadily increasing luma.
    """
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("ffmpeg unavailable")
    timeline = {"clip_start": 0, "clip_end": 2, "overlays": [{
        "id": "video", "asset": "synthetic.mp4", "start": .035, "end": 1.9,
        "placement": placement, "asset_start": 0, "width": 100, "x": 0, "y": 0,
    }]}
    tail = _overlay_tail(timeline, [], 32, 48, "null")
    assert "ts_sync_mode=nearest" in tail
    assert "eof_action=pass:repeatlast=0" in tail
    samples = {}
    for mode in ("default", "nearest"):
        graph = ("[0:v]settb=AVTB[vcomp];"
                 "[1:v]geq=lum='30+N*3':cb=128:cr=128,settb=1/60,setpts=ceil(N*2.5),settb=1/15360[vfr];"
                 + tail.replace("[1:v]", "[vfr]").replace("ts_sync_mode=nearest", f"ts_sync_mode={mode}")
                 + ";[vout]format=gray[result]")
        command = [ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=black:s=32x48:r=24:d=2",
                   "-f", "lavfi", "-i", "color=gray:s=32x48:r=24:d=2", "-filter_complex", graph,
                   "-map", "[result]", "-t", "2", "-fps_mode", "passthrough", "-f", "rawvideo", "-"]
        result = subprocess.run(command, capture_output=True, timeout=30)
        assert result.returncode == 0, result.stderr.decode(errors="replace")
        assert len(result.stdout) == 48 * 32 * 48
        # Lower centre is inside every supported B-roll placement.
        samples[mode] = [result.stdout[n*32*48+42*32+16] for n in range(3, 40)]
    old = samples["default"]
    fixed = samples["nearest"]
    assert sum(a == b for a, b in zip(old, old[1:])) >= 15
    assert all(b > a for a, b in zip(fixed, fixed[1:]))


def test_still_images_keep_their_hold_behaviour():
    timeline = {"clip_start": 0, "clip_end": 2, "overlays": [
        {"asset": "still.png", "start": 0, "end": 2, "placement": "fullscreen"}]}
    tail = _overlay_tail(timeline, [], 32, 48, "null")
    assert "ts_sync_mode" not in tail and "repeatlast=0" not in tail
