"""Non-zero video start timestamps must not shift scene detection by a frame."""
import shutil
import subprocess
from types import SimpleNamespace
from unittest.mock import Mock

import av
import pytest

from backend.app.services.crop_suggestions import CropSuggestionService
from backend.app.services.exports import build_ass_document, build_video_filter
from backend.tests.test_export_command import timeline
from backend.app.services.edit_preview import EditPreviewService


@pytest.mark.parametrize("extension", ["mkv", "mp4"])
@pytest.mark.parametrize("offset", [0, .042, .127])
def test_scene_boundary_uses_actual_presented_frame_pts(tmp_path, extension, offset):
    if not shutil.which("ffmpeg"):
        pytest.skip("FFmpeg unavailable")
    path = tmp_path / f"offset.{extension}"
    # Three unmistakable shots at NTSC cadence, like the Travel source. Start
    # timestamps reproduce the case OpenCV's zero-based media clock missed.
    colors = [bytes([160, 60, 20]), bytes([20, 160, 60]), bytes([60, 20, 160])]
    raw = b"".join(c * (96 * 54 * 24) for c in colors)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "96x54",
                    "-r", "24000/1001", "-i", "-", "-an", "-c:v", "libx264", "-bf", "0",
                    "-output_ts_offset", str(offset), str(path)], input=raw, capture_output=True, check=True)
    with av.open(str(path)) as container:
        timestamps = [float(f.pts * f.time_base) for f in container.decode(video=0)]
    expected = [timestamps[24], timestamps[48]]
    cuts = CropSuggestionService._detect_exact_scene_cuts(path, .1, 3.0 + offset)
    assert [cut["time"] for cut in cuts] == pytest.approx(expected, abs=.00051)


@pytest.mark.parametrize("with_cut", [False, True])
def test_detected_offset_shots_render_without_a_neighbouring_crop(tmp_path, with_cut):
    if not shutil.which("ffmpeg"):
        pytest.skip("FFmpeg unavailable")
    path = tmp_path / "offset-shots.mkv"
    left = (bytes([240, 240, 255]) * 80 + bytes(80 * 3)) * 90
    right = (bytes(80 * 3) + bytes([255, 240, 240]) * 80) * 90
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "160x90",
                    "-r", "24000/1001", "-i", "-", "-an", "-c:v", "libx264", "-bf", "0",
                    "-output_ts_offset", "0.042", str(path)], input=left * 24 + right * 24 + left * 24, capture_output=True, check=True)
    cuts = CropSuggestionService._detect_exact_scene_cuts(path, .217, 3)
    assert len(cuts) == 2
    value = timeline(); value.update(clip_start=.217, clip_end=3, crop_keyframes=[], layout="center",
                                    cuts=[dict(id="delete", start=1.45, end=1.66)] if with_cut else [])
    value["output"] = dict(format="source", width=90, height=160, fps=24)
    value["captions"]["words"] = []
    bounds = [.217, *[c["time"] for c in cuts], 3]
    value["camera_scenes"] = [dict(id=str(i), start=a, end=b, crop=dict(x=i % 2, y=.5, zoom=1)) for i,(a,b) in enumerate(zip(bounds,bounds[1:]))]
    ass = tmp_path / "captions.ass"; ass.write_text(build_ass_document(value), encoding="utf-8-sig")
    script = tmp_path / "render.filter"; script.write_text(build_video_filter(value, ass, source_fps=24000/1001))
    raw = subprocess.check_output(["ffmpeg", "-v", "error", "-seek_timestamp", "1", "-ss", "0.217", "-i", str(path), "-filter_complex_script", str(script),
                                   "-map", "[vout]", "-an", "-pix_fmt", "gray", "-fps_mode", "passthrough", "-f", "rawvideo", "-"])
    size=90*160
    bad=[i for i in range(len(raw)//size) if sum(raw[i*size:(i+1)*size])/size < 200]
    assert not bad, f"Neighbouring shot crop at frames {bad}"


def test_prepared_movie_uses_proxy_frame_origin_without_skipping_the_first_frame(tmp_path):
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("FFmpeg unavailable")
    path = tmp_path / "fractional-clock.mp4"
    colors = [bytes([160,60,20]), bytes([20,160,60]), bytes([60,20,160])]
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "96x54",
                    "-r", "27021/1127", "-i", "-", "-an", "-c:v", "libx264", "-bf", "0", "-video_track_timescale", "27021",
                    "-output_ts_offset", "0.041", str(path)], input=b"".join(c*(96*54*24) for c in colors), capture_output=True, check=True)
    with av.open(str(path)) as container:
        pts = [float(f.pts*f.time_base) for f in container.decode(video=0)]
    source = dict(id="test", original_path=str(path), proxy_path=str(path), fps_num=27021, fps_den=1127, duration_ms=3100, audio_codec=None)
    media=Mock(); media.read_source.return_value=source; media.source_cache_dir.return_value=tmp_path/"cache"
    db=Mock(); db.query_one.return_value=dict(source_id="test")
    service=EditPreviewService(SimpleNamespace(media=media,db=db,config=SimpleNamespace(ffmpeg_path="ffmpeg",ffprobe_path="ffprobe")))
    ranges=[dict(sourceStart=.217,sourceEnd=1.6),dict(sourceStart=1.8,sourceEnd=2.9)]
    try:
        result=service.request("clip",ranges);service.jobs[result["key"]]["future"].result(timeout=60)
        result=service.request("clip",ranges);assert result["status"]=="ready",result
        assert result["segments"][0]["frameStart"]==pytest.approx(next(t for t in pts if t>=.217),abs=1e-8)
        changes=CropSuggestionService._detect_exact_scene_cuts(service.file("test",result["key"]),0,result["duration"])
        clocks=[]
        for change in changes:
            segment=next(s for s in result["segments"] if change["time"]<s["mediaEnd"]-.000001)
            clocks.append(segment["frameStart"]+change["time"]-segment["mediaStart"])
        assert clocks==pytest.approx([pts[24],pts[48]],abs=.00051)
        db.execute.assert_not_called()
    finally:
        service.shutdown()
