import copy
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app.main import create_app
from backend.app.services.exports import export_variant_timeline, build_video_filter, build_ass_document, ExportError
from backend.tests.test_export_command import timeline
from backend.tests.test_export_readiness import config, seed_candidate


def test_original_variant_preserves_edit_order_words_audio_and_saved_portrait():
    original = timeline()
    original.update(camera_scenes=[dict(id="a", start=12, end=16, layout="split_50_50", crop=dict(x=.8, y=.2, zoom=2), keyframes=[dict(time=12, x=.9, y=.5)]),
                                   dict(id="b", start=16, end=20, crop=dict(x=.1, y=.5, zoom=1))], scene_order=["b", "a"],
                    cuts=[dict(id="cut", start=13, end=14)], music_tracks=[dict(asset="music.wav")],
                    overlays=[dict(placement="story_bottom"), dict(placement="full", asset="broll.mp4")])
    before = copy.deepcopy(original)
    wide = export_variant_timeline(original, "original_16_9")
    assert original == before
    for key in ("scene_order", "cuts", "music_tracks", "clip_start", "clip_end"):
        assert wide[key] == original[key]
    expected_captions = copy.deepcopy(original["captions"])
    expected_captions["style"]["verticalPosition"] = 88
    assert wide["captions"] == expected_captions
    assert (wide["output"]["width"], wide["output"]["height"]) == (1920, 1080)
    assert all(s["layout"] == "original_frame" and not s["keyframes"] for s in wide["camera_scenes"])
    assert wide["overlays"] == [original["overlays"][1]]
    with pytest.raises(ExportError):
        export_variant_timeline(original, "bad")


@pytest.mark.parametrize("position", [15, 50, 72, 95])
def test_widescreen_captions_stay_at_bottom_regardless_of_scene_overrides(position, monkeypatch):
    monkeypatch.setattr("backend.app.services.exports.caption_font_ass_scale", lambda *args, **kwargs: 1.4)
    original = timeline()
    original["captions"]["style"]["verticalPosition"] = position
    original["camera_scenes"] = [dict(id=str(i), start=12+i, end=13+i, caption_position=p)
                                 for i,p in enumerate((30, 52, 78, 95))]
    original["captions"]["words"] = [dict(id=str(i), text="Fixed", start=12+i, end=12.8+i) for i in range(4)]
    before = copy.deepcopy(original)
    wide = export_variant_timeline(original, "original_16_9")
    assert wide["captions"]["style"]["verticalPosition"] == 88
    assert all("caption_position" not in s for s in wide["camera_scenes"])
    assert original == before
    assert export_variant_timeline(original) == before
    document = build_ass_document(wide)
    style_line = next(line for line in document.splitlines() if line.startswith("Style: Clipzzz,"))
    # 12% bottom margin, compensated for the font's extra leading so the visible
    # baseline matches the CSS line box rather than jumping with font metrics.
    assert style_line.split(",")[-2] == "125"
    events = [line.split(",", 9) for line in document.splitlines() if line.startswith("Dialogue:")]
    assert events
    assert all(event[7] == "0" for event in events)  # Every event inherits the same baseline.
    assert export_variant_timeline(wide, "original_16_9") == wide


def test_variant_route_has_distinct_jobs_paths_and_no_saved_timeline_change(tmp_path, monkeypatch):
    with TestClient(create_app(config(tmp_path))) as client:
        ops = client.app.state.operations
        seed_candidate(ops, tmp_path)
        ops.timeline_service.get_or_create("clip-ready")
        before = ops.db.query_one("SELECT * FROM edit_timelines WHERE candidate_id='clip-ready'")
        monkeypatch.setattr(ops.jobs, "submit_export", lambda *args: None)
        normal = client.post("/api/candidates/clip-ready/export", json={})
        wide = client.post("/api/candidates/clip-ready/export", json={"variant": "original_16_9"})
        assert normal.status_code == wide.status_code == 202
        records = ops.db.query_all("SELECT * FROM exports ORDER BY rowid")
        assert len(records) == 2
        assert records[0]["id"] != records[1]["id"]
        assert records[1]["output_path"].endswith("-x.mp4")
        settings = json.loads(records[1]["settings_json"])
        assert settings["variant"] == "original_16_9"
        assert settings["width"] == 1920 and settings["height"] == 1080
        assert settings["render_style"]["layout"] == "original_frame"
        for variant in ("edited", "original_16_9"):
            assert client.post("/api/candidates/clip-ready/export", json={"variant": variant}).status_code == 202
        assert len(ops.db.query_all("SELECT id FROM exports")) == 2
        assert ops.db.query_one("SELECT * FROM edit_timelines WHERE candidate_id='clip-ready'") == before
        assert client.post("/api/candidates/clip-ready/export", json={"variant": "bad"}).status_code == 422
        with pytest.raises(ExportError, match="draft"):
            ops.queue_export("clip-ready", actor="agent", variant="original_16_9")
        # Render must derive from the queued immutable revision, not the live editor.
        from backend.app.services import exports as module
        from unittest.mock import Mock
        source = ops.db.query_one("SELECT * FROM sources WHERE id='source-clip-ready'")
        monkeypatch.setattr(module, "verify_source_for_export", lambda *args: (Path(source["original_path"]), None))
        monkeypatch.setattr(module, "verify_unchanged", lambda *args: None)
        renderer = Mock()
        monkeypatch.setattr(ops.export_service, "render_timeline", renderer)
        live = json.loads(before["data_json"])
        live["clip_end"] = 12
        ops.db.execute("UPDATE edit_timelines SET data_json=? WHERE candidate_id='clip-ready'", (json.dumps(live),))
        ops.export_service.render(records[1]["id"])
        rendered = renderer.call_args.args[2]
        assert rendered["clip_end"] == 30
        assert rendered["layout"] == "original_frame"
        assert renderer.call_args.kwargs["expected_width"] == 1920
        assert json.loads(ops.db.query_one("SELECT data_json FROM edit_timelines WHERE candidate_id='clip-ready'")["data_json"]) == live


@pytest.mark.parametrize("scenes", [False, True])
def test_original_picture_render_has_both_edges_and_correct_sequence(tmp_path, scenes):
    if not shutil.which("ffmpeg"):
        pytest.skip("FFmpeg unavailable")
    # Left white/right grey: cropping either edge would fail the pixel checks.
    left_right = (bytes([240,240,240])*80 + bytes([100,100,100])*80)*90
    second = (bytes([100,100,100])*80 + bytes([240,240,240])*80)*90
    source = tmp_path / "source.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "160x90", "-r", "24", "-i", "-", "-c:v", "libx264", str(source)], input=left_right*24+second*24, check=True)
    value=timeline(); value.update(clip_start=0, clip_end=2, cuts=[], crop=dict(x=1,y=.5,zoom=3), crop_keyframes=[])
    value["captions"]["words"]=[]
    if scenes:
        value.update(camera_scenes=[dict(id="a",start=0,end=1),dict(id="b",start=1,end=2)],scene_order=["b","a"])
    wide=export_variant_timeline(value,"original_16_9")
    wide["output"].update(format="source",width=160,height=90)
    ass=tmp_path/"subs.ass";ass.write_text(build_ass_document(wide),encoding="utf-8-sig")
    graph=build_video_filter(wide,ass,source_fps=24)
    raw=subprocess.check_output(["ffmpeg","-v","error","-i",str(source),"-filter_complex",graph,"-map","[vout]","-an","-pix_fmt","gray","-f","rawvideo","-"])
    assert len(raw)==48*160*90
    first=raw[:160*90];last=raw[-160*90:]
    assert (first[40*160+5] > first[40*160+155]) is (not scenes)
    assert (last[40*160+5] > last[40*160+155]) is scenes
    assert min(first[40*160+5],first[40*160+155])>80


@pytest.mark.parametrize('width,height,sar,expected', [
    (1920,872,'1:1',(1920,872)), (1920,872,'959:960',(1918,872)),
    (3840,1600,'1:1',(1920,800)), (1280,720,'1:1',(1280,720)),
    (720,576,'16:15',(768,576)), (1920,1080,'N/A',(1920,1080)),
])
def test_original_picture_dimensions_follow_display_aspect(width,height,sar,expected):
    from backend.app.services.exports import original_picture_size
    source = dict(width=width,height=height,metadata_json=json.dumps({'ffprobe':{'streams':[{'codec_type':'video','sample_aspect_ratio':sar}]}}))
    assert original_picture_size(source) == expected


def test_native_x_variant_keeps_bottom_subtitles_and_saved_portrait():
    original = timeline(); before = copy.deepcopy(original)
    wide = export_variant_timeline(original, 'original_16_9', picture_size=(1920,872))
    assert wide['output']['height'] == 872 and wide['output']['format'] == 'source'
    assert wide['captions']['style']['verticalPosition'] == 88
    assert original == before
    graph = build_video_filter(wide, Path('captions.ass'))
    assert 'pad=1920' not in graph and 'scale=1920:872,setsar=1' in graph
    document = build_ass_document(wide)
    assert 'PlayResY: 872' in document


def test_new_x_queue_freezes_picture_size_and_does_not_reuse_old_padded_job(tmp_path,monkeypatch):
    from unittest.mock import Mock
    from backend.app.services import exports as module
    with TestClient(create_app(config(tmp_path))) as client:
        ops = client.app.state.operations; seed_candidate(ops,tmp_path)
        monkeypatch.setattr(ops.jobs,'submit_export',lambda *args:None)
        # Simulate an older queued 16:9 job, without the new dimension snapshot.
        legacy = client.post('/api/candidates/clip-ready/export',json={'variant':'original_16_9'}).json()
        row = ops.db.query_one('SELECT * FROM exports'); settings=json.loads(row['settings_json']);settings.pop('original_picture_size')
        ops.db.execute('UPDATE exports SET settings_json=? WHERE id=?',(json.dumps(settings),row['id']))
        ops.db.execute("UPDATE sources SET height=872 WHERE id='source-clip-ready'")
        assert client.post('/api/candidates/clip-ready/export',json={'variant':'original_16_9'}).status_code == 202
        records=ops.db.query_all('SELECT * FROM exports ORDER BY rowid'); assert len(records)==2
        new=json.loads(records[1]['settings_json']); assert new['original_picture_size']==[1920,872]
        assert (new['width'],new['height'])==(1920,872)
        # An unrelated later metadata refresh cannot reshape either queued job.
        ops.db.execute("UPDATE sources SET height=1080 WHERE id='source-clip-ready'")
        source=ops.db.query_one("SELECT * FROM sources WHERE id='source-clip-ready'")
        monkeypatch.setattr(module,'verify_source_for_export',lambda *a:(Path(source['original_path']),None))
        monkeypatch.setattr(module,'verify_unchanged',lambda *a:None)
        render=Mock();monkeypatch.setattr(ops.export_service,'render_timeline',render)
        ops.export_service.render(records[1]['id'])
        assert render.call_args.args[2]['output']['height']==872
        assert render.call_args.kwargs['expected_height']==872
        ops.export_service.render(records[0]['id'])
        assert render.call_args.args[2]['output']['height']==1080
        assert not render.call_args.args[2].get('original_frame_unpadded')


@pytest.mark.parametrize('scenes', [False, True])
def test_native_picture_render_fills_every_edge_without_added_bars(tmp_path,scenes):
    if not shutil.which('ffmpeg'): pytest.skip('FFmpeg unavailable')
    source=tmp_path/'wide.mp4'
    subprocess.run(['ffmpeg','-v','error','-y','-f','lavfi','-i','color=c=white:s=220x100:r=25:d=0.4','-c:v','libx264',str(source)],check=True)
    value=timeline();value.update(clip_start=0,clip_end=.4,cuts=[],crop_keyframes=[]);value['captions']['words']=[]
    if scenes: value.update(camera_scenes=[dict(id='a',start=0,end=.2),dict(id='b',start=.2,end=.4)],scene_order=['b','a'])
    wide=export_variant_timeline(value,'original_16_9',picture_size=(220,100))
    ass=tmp_path/'subs.ass';ass.write_text(build_ass_document(wide),encoding='utf-8-sig')
    raw=subprocess.check_output(['ffmpeg','-v','error','-i',str(source),'-filter_complex',build_video_filter(wide,ass,source_fps=25),'-map','[vout]','-frames:v','1','-pix_fmt','gray','-f','rawvideo','-'])
    assert len(raw)==220*100 and min(raw)>240


def test_original_picture_size_respects_rotated_video():
    from backend.app.services.exports import original_picture_size
    source=dict(width=1920,height=1080,metadata_json=json.dumps({'ffprobe':{'streams':[
        {'codec_type':'video','sample_aspect_ratio':'1:1','side_data_list':[{'rotation':-90}]}]}}))
    assert original_picture_size(source)==(608,1080)
