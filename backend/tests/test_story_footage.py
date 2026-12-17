import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.app.db import Database
from backend.app.domain import validate_timeline
from backend.app.services.exports import build_video_filter
from backend.app.services.story_footage import StoryFootageService, parse_srt, story_title
from backend.app.services.templates import TemplateService, validate_template_config
from backend.app.services.timelines import TimelineService, TimelineError, RevisionConflict
from backend.tests.test_timeline import sample_timeline


def test_story_layout_roundtrips_through_template_and_timeline():
    config = validate_template_config({"layout": {"mode": "lotr_story"}})
    value = sample_timeline(); value["layout"] = config["layout"]["mode"]
    value["text_overlays"] = [story_title("How they built the valley", 10, 22.5)]
    value["overlays"] = [{"asset": "movie.mp4", "start": 10, "end": 20, "placement": "story_bottom"}]
    saved = validate_timeline(value)
    assert saved["layout"] == "lotr_story"
    assert saved["overlays"][0]["placement"] == "story_bottom"
    assert saved["text_overlays"][0]["id"] == "story-headline"
    assert TemplateService.config_from_timeline(saved)["layout"]["mode"] == "lotr_story"


@pytest.mark.parametrize("scenes", [False, True])
def test_story_export_fits_extras_and_crops_only_the_lower_movie(scenes):
    value = sample_timeline(); value.update(layout="lotr_story", crop_keyframes=[])
    value["overlays"] = [{"asset": "movie.mp4", "start": 10, "end": 22.5, "placement": "story_bottom"}]
    if scenes:
        value["camera_scenes"] = [{"id": "a", "start": 10, "end": 22.5, "crop": value["crop"]}]
    graph = build_video_filter(validate_timeline(value), Path("captions.ass"))
    assert "scale=1080:614:force_original_aspect_ratio=decrease" in graph
    assert "pad=1080:1920:0:384" in graph
    assert "crop=1080:806" in graph
    assert "overlay=0:1114:ts_sync_mode=nearest:eof_action=pass:repeatlast=0" in graph


def test_movie_clock_survives_cuts_and_reordering():
    value = sample_timeline(); value.update(layout="lotr_story", crop_keyframes=[], clip_end=20)
    value["camera_scenes"] = [{"id": str(a), "start": a, "end": a+5, "crop": value["crop"]} for a in (10, 15)]
    value["scene_order"] = ["15", "10"]
    value["cuts"] = [{"start": 12, "end": 13}]
    value["overlays"] = [{"asset": "movie.mp4", "start": 10, "end": 20, "asset_start": 2, "placement": "story_bottom"}]
    graph = build_video_filter(validate_timeline(value), Path("captions.ass"))
    assert "trim=7.000000:12.000000,setpts=PTS-STARTPTS+0.000000/TB" in graph
    assert "trim=2.000000:4.000000,setpts=PTS-STARTPTS+5.000000/TB" in graph
    assert "trim=5.000000:7.000000,setpts=PTS-STARTPTS+7.000000/TB" in graph


def test_srt_parser_keeps_times_but_strips_markup():
    assert parse_srt("1\r\n00:00:02,100 --> 00:00:03,200\r\n<i>Set One</i>\r\nWelcome.") == [
        {"start": 2.1, "end": 3.2, "text": "Set One Welcome."}]


def test_multiline_headline_exports_as_separate_readable_lines():
    value = sample_timeline()
    value["text_overlays"] = [story_title("How Piper Wallace tested Set One before filming The Adventures of the Hero", 10, 22.5)]
    graph = build_video_filter(validate_timeline(value), Path("captions.ass"))
    assert graph.count(",drawtext=") == 3
    assert "text='How Piper Wallace tested Set One'" in graph
    assert "text='before filming The Adventures of'" in graph
    assert "text='the Hero'" in graph


def test_source_display_ratio_preserves_anamorphic_dvd_metadata():
    from backend.app.services.operations import StudioOperations
    ops = object.__new__(StudioOperations)
    row = {"id":"dvd", "filename":"dvd.mp4", "original_path":"missing.mp4", "duration_ms":1000,
           "width":720,"height":480,"fps_num":30,"fps_den":1,"status":"ready","created_at":"now",
           "metadata_json":json.dumps({"ffprobe":{"streams":[{"codec_type":"video","sample_aspect_ratio":"32:27"}]}})}
    assert ops._source(row, include_display_ratio=True)["display_ratio"] == pytest.approx(16/9)


@pytest.fixture
def service(tmp_path):
    db = Database(tmp_path / "db.sqlite"); db.migrate()
    movie = tmp_path / "movie.mkv"; movie.write_bytes(b"local-movie")
    ops = SimpleNamespace(db=db, config=SimpleNamespace(cache_dir=tmp_path / "cache", ffmpeg_path="ffmpeg", ffprobe_path="ffprobe"),
                          list_episode_library=lambda profile: {"episodes": [{"path": str(movie)}]}, timeline_service=TimelineService(db))
    db.execute("""INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height)
        VALUES ('src-test','C:/fixture.mp4','fixture.mp4','.mp4',10,'abc',60000,1920,1080)""")
    db.execute("""INSERT INTO clip_candidates(id,source_id,profile_id,start_ms,end_ms,original_start_ms,original_end_ms,title,transcript_excerpt,
        overall_score,hook_score,clarity_score,payoff_score,context_score,relevance_score,rationale)
        VALUES ('clip-test','src-test','profile-stories',10000,22500,10000,22500,'Test','Test',70,70,70,70,70,70,'rules')""")
    value = sample_timeline(); value["layout"] = "lotr_story"
    ops.timeline_service.save("clip-test", value, actor="system")
    svc = StoryFootageService(ops)
    token = "a"*32
    (svc.root / f"proof-{token}.json").write_text(json.dumps({"profile_id":"profile-stories", "path":str(movie),
        "fingerprint":svc._fingerprint(movie), "start":30, "end":35}))
    return svc, movie, token


def test_rejects_outside_paths_and_proof_traversal(service):
    svc, movie, _ = service
    with pytest.raises(TimelineError, match="library"):
        svc.search("profile-stories", str(movie.parent / "outside.mkv"), "harbour")
    with pytest.raises(TimelineError, match="Inspect"):
        svc.attach("clip-test", "../outside", 10, 1, "match")


def test_stale_revision_never_encodes_or_writes(service, monkeypatch):
    svc, _, token = service
    monkeypatch.setattr(svc, "_run", lambda *args, **kwargs: pytest.fail("stale edit must not render"))
    with pytest.raises(RevisionConflict):
        svc.attach("clip-test", token, 10, 99, "match")
    assert svc.ops.timeline_service.get_or_create("clip-test")[1] == 1


def test_attach_is_muted_reversible_and_rejects_overlap(service, monkeypatch):
    svc, _, token = service
    commands = []
    def encode(command, **kwargs):
        commands.append(command); Path(command[-1]).write_bytes(b"test-encoded"); return b""
    monkeypatch.setattr(svc, "_run", encode)
    before, _ = svc.ops.timeline_service.get_or_create("clip-test")
    result = svc.attach("clip-test", token, 10, 1, "Set One set discussion")
    assert result["revision"] == 2 and "-an" in commands[0]
    after, _ = svc.ops.timeline_service.get_or_create("clip-test")
    assert after["captions"] == before["captions"] and after["volume"] == before["volume"]
    with pytest.raises(TimelineError, match="overlap"):
        svc.attach("clip-test", token, 12, 2, "overlap")


def test_changed_movie_and_cross_show_proof_are_rejected(service):
    svc, movie, token = service
    movie.write_bytes(b"different")
    with pytest.raises(TimelineError, match="changed"):
        svc.attach("clip-test", token, 10, 1, "match")
    proof = svc.root / f"proof-{token}.json"
    data = json.loads(proof.read_text()); data["profile_id"] = "wrong-show"; proof.write_text(json.dumps(data))
    with pytest.raises(TimelineError, match="same show"):
        svc.attach("clip-test", token, 10, 1, "match")


def test_search_uses_evidence_and_empty_query_lists_chapters(service, monkeypatch):
    svc, movie, _ = service
    monkeypatch.setattr(svc, "_index", lambda path: {"duration":100, "subtitles":[{"start":5,"end":7,"text":"Welcome to Set One"}],
                                                   "chapters":[{"start":0,"end":100,"text":"Harbour Town"}]})
    assert svc.search("profile-stories", str(movie), "Set One")["matches"][0]["start"] == 5
    assert svc.search("profile-stories", str(movie), "") ["matches"][0]["kind"] == "chapters"
    assert not svc.search("profile-stories", str(movie), "Helm's Deep")["matches"]
