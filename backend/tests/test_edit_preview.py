import json
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
import pytest
from backend.app.services.edit_preview import EditPreviewService, compile_ranges
from backend.app.services.media import MediaError

@pytest.fixture
def service(tmp_path):
    proxy=tmp_path/"source.mp4";proxy.write_bytes(b"original")
    source=dict(id="src-test",proxy_path=str(proxy),original_path=str(proxy),fps_num=25,fps_den=1,duration_ms=10000,audio_codec="aac")
    db=Mock();db.query_one.return_value={"source_id":"src-test"}
    media=Mock();media.read_source.return_value=source;media.source_cache_dir.return_value=tmp_path/"cache"
    ops=SimpleNamespace(db=db,media=media,config=SimpleNamespace(ffmpeg_path="ffmpeg",ffprobe_path="ffprobe"))
    svc=EditPreviewService(ops)
    yield svc,source,tmp_path
    svc.shutdown()

@pytest.mark.parametrize("ranges",[[],[{"sourceStart":-1,"sourceEnd":2}],[{"sourceStart":2,"sourceEnd":2}],[{"sourceStart":0,"sourceEnd":11}],[{"sourceStart":float("nan"),"sourceEnd":2}],[{"sourceStart":0,"sourceEnd":float("inf")}],[{"sourceStart":0,"sourceEnd":1}]*257])
def test_rejects_unbounded_ranges(ranges):
    with pytest.raises(MediaError): compile_ranges(ranges,10,25)

def test_rounds_each_section_to_frames_preserving_reordered_source_map():
    plan=compile_ranges([dict(sourceStart=8,sourceEnd=8.101),dict(sourceStart=1,sourceEnd=2)],10,25)
    assert plan[0]["frames"]==3 and plan[1]["mediaStart"]==.12
    assert plan[-1]["mediaEnd"]==1.12
    with pytest.raises(MediaError):compile_ranges([dict(sourceStart=0,sourceEnd=1900)],2000,25)


def test_fractional_deletion_uses_absolute_source_frames_not_rounded_durations():
    plan=compile_ranges([dict(sourceStart=0,sourceEnd=2.258827283481953),
                         dict(sourceStart=4.420212679596603,sourceEnd=47.113)],47.113,30)
    assert plan[0]["frames"] == 68
    assert plan[1]["frameStart"] == 133/30
    assert plan[1]["frames"] == 1280
    assert plan[1]["sourceStart"] == 4.420212679596603
    assert plan[1]["sourceEnd"] == 47.113
    assert plan[-1]["mediaEnd"] == pytest.approx(1348/30)


def test_rounded_scene_boundaries_tile_without_losing_or_repeating_frames():
    bounds=[0,5.467,13.433,14.167,15.8,19.733,23.7,30.167,32.567,42.6,44.5,47.113]
    plan=compile_ranges([dict(sourceStart=a,sourceEnd=b) for a,b in zip(bounds,bounds[1:])],47.113,30)
    assert sum(s["frames"] for s in plan)==1413
    for left,right in zip(plan,plan[1:]):
        assert left["frameStart"] + left["frames"]/30 == pytest.approx(right["frameStart"])

def test_deduplicates_retries_and_recovers_superseded_undo(service, monkeypatch):
    monkeypatch.setattr("backend.app.services.edit_preview._proxy_clock", lambda *args: (25.0, 0.0))
    svc,source,folder=service
    svc.pool.shutdown();svc.pool=Mock()
    ranges=[dict(sourceStart=0,sourceEnd=1)]
    first=svc.request("clip",ranges);svc.request("clip",ranges)
    assert svc.pool.submit.call_count==1
    old=svc.jobs[first["key"]];old.update(status="failed",error="temporary")
    assert svc.request("clip",ranges)["status"]=="failed"
    svc.request("clip",ranges,retry=True);assert svc.pool.submit.call_count==2
    old=svc.jobs[first["key"]]
    svc.request("clip",[dict(sourceStart=3,sourceEnd=4)])
    assert old["cancel"].is_set()
    svc.request("clip",ranges) # undo to a cancelled queued edit must prepare again
    assert svc.pool.submit.call_count==4
    sourcefile=Path(source["proxy_path"]);sourcefile.write_bytes(b"new proxy fingerprint")
    assert svc.request("clip",ranges)["key"]!=first["key"]
    svc.ops.db.execute.assert_not_called()

def test_only_serves_complete_generated_media_and_bounded_keys(service):
    svc,source,folder=service
    for key in ["../source.mp4","../"+"a"*64,"g"*64]:
        with pytest.raises(MediaError):svc.file(source["id"],key)
    key="a"*64;out=svc.folder(source["id"]);out.mkdir(parents=True)
    (out/(key+".mp4")).write_bytes(b"partial")
    with pytest.raises(MediaError):svc.file(source["id"],key)
    (out/(key+".json")).write_text("{}")
    assert svc.file(source["id"],key).name==key+".mp4"

@pytest.mark.parametrize("cold",[True,False])
@pytest.mark.parametrize("audio",[True,False])
def test_real_media_keeps_reordered_picture_audio_and_exact_duration(service,audio,cold):
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):pytest.skip("FFmpeg unavailable")
    svc,source,folder=service;proxy=Path(source["proxy_path"])
    # Red first half, blue second half; known tone verifies the audio survives.
    cmd=["ffmpeg","-v","error","-y","-f","lavfi","-i","color=red:s=160x90:r=25:d=2","-f","lavfi","-i","color=blue:s=160x90:r=25:d=2"]
    if audio:cmd += ["-f","lavfi","-i","sine=frequency=440:sample_rate=48000:duration=4"]
    cmd += ["-filter_complex","[0:v][1:v]concat=n=2:v=1:a=0[v]","-map","[v]"]
    if audio:cmd += ["-map","2:a","-c:a","aac"]
    cmd += ["-c:v","libx264","-pix_fmt","yuv420p",str(proxy)]
    subprocess.run(cmd,check=True,capture_output=True)
    before=proxy.read_bytes();source.update(duration_ms=4000,audio_codec="aac" if audio else None)
    if cold: source["proxy_path"] = str(proxy.with_name("evicted.mp4"))
    ranges=[dict(sourceStart=2.2,sourceEnd=3.2),dict(sourceStart=.2,sourceEnd=1.2)]
    response=svc.request("clip",ranges);svc.jobs[response["key"]]["future"].result(timeout=60)
    response=svc.request("clip",ranges);assert response["status"]=="ready",response
    out=svc.file(source["id"],response["key"])
    probe=json.loads(subprocess.check_output(["ffprobe","-v","error","-show_streams","-show_format","-of","json",str(out)]))
    streams={s["codec_type"]:s for s in probe["streams"]}
    assert abs(float(streams["video"]["duration"])-2)<.01
    assert abs(float(streams["audio"]["duration"])-2)<.03
    for time,color in [("0.2",2),("1.2",0)]:
        raw=subprocess.check_output(["ffmpeg","-v","error","-ss",time,"-i",str(out),"-frames:v","1","-vf","scale=1:1","-pix_fmt","rgb24","-f","rawvideo","-"])
        assert raw[color]>200 and raw[2-color]<50
    pcm=subprocess.check_output(["ffmpeg","-v","error","-i",str(out),"-vn","-ac","1","-f","s16le","-"])
    import array
    samples=array.array("h",pcm)
    assert (max(abs(v) for v in samples)>100)==audio
    assert proxy.read_bytes()==before
    assert not list(out.parent.rglob("*.partial.*"))
    # Undo can reuse the already-prepared file without scheduling another job.
    count=len(svc.jobs);assert svc.request("clip",ranges)["status"]=="ready";assert len(svc.jobs)==count
    svc.ops.db.execute.assert_not_called()
