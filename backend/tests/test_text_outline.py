from pathlib import Path
import shutil
import subprocess
import pytest
from backend.app.domain import validate_timeline, ValidationError
from backend.app.services.exports import build_video_filter, build_ass_document
from backend.tests.test_slow_zoom import sample


def outlined(width=6):
    t=sample()
    t["camera_scenes"][0].pop("slow_zoom")
    t["text_overlays"]=[dict(id="title",text="HELLO",start=0,end=4,x=5,y=15,style=dict(fontFamily="Arial Black",fontSize=120,width=90,outlineWidth=width))]
    return t


def test_text_outline_and_caption_positions_roundtrip():
    t=outlined()
    t["camera_scenes"][0]["caption_position"]=83.5
    saved=validate_timeline(t,source_duration=5)
    assert saved["text_overlays"][0]["style"]["outlineWidth"]==6
    assert validate_timeline(saved,source_duration=5)==saved
    assert saved["camera_scenes"][0]["caption_position"]==83.5
    graph=build_video_filter(saved,Path("captions.ass"))
    assert "borderw=0.500:bordercolor=black" in graph


@pytest.mark.parametrize("width",[-1,21,float("nan")])
def test_invalid_text_outline_rejected(width):
    with pytest.raises(ValidationError):
        validate_timeline(outlined(width),source_duration=5)


def test_real_export_black_outline_draws_around_white_text(tmp_path):
    if not shutil.which("ffmpeg"):
        pytest.skip("FFmpeg unavailable")
    renders=[]
    for width in (0,12):
        t=validate_timeline(outlined(width),source_duration=5)
        ass=tmp_path/"text.ass"
        ass.write_text(build_ass_document(t),encoding="utf-8-sig")
        script=tmp_path/"text.filter"
        script.write_text(build_video_filter(t,ass,source_fps=30),encoding="utf-8")
        raw=subprocess.check_output(["ffmpeg","-v","error","-f","lavfi","-i","color=white:s=160x90:r=30:d=4","-filter_complex_script",str(script),"-map","[vout]","-frames:v","1","-pix_fmt","gray","-f","rawvideo","-"])
        renders.append(raw)
    assert len(renders[0])==90*160
    assert sum(v<80 for v in renders[1])>sum(v<80 for v in renders[0])+20
