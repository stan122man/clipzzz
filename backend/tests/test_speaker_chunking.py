from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest

from backend.app.services.codex_agent import CodexAgent
from backend.app.services.crop_suggestions import CropSuggestionService
from backend.app.services.jobs import JobManager, JobError
from backend.app.services.media import CancelledError


def word(start, end, speaker):
    return {"start": start, "end": end, "speaker": speaker}


def test_podcast_adds_turns_inside_source_shots_without_moving_real_cuts():
    args = ([], 0, 20, [], {"x": .5, "y": .5, "zoom": 1},
            [word(0, 2, "a"), word(3, 7, "b"), word(8.2, 10, "a"),
             word(11, 15, "b"), word(16.2, 19, "a")],
            [{"time": 8}, {"time": 16}])
    scenes = CropSuggestionService._scene_summaries(*args, speaker_chunks=True)
    assert [s["start"] for s in scenes] == [0, 3, 8, 11, 16]
    assert [s["start"] for s in CropSuggestionService._scene_summaries(*args)] == [0, 8, 16]


def test_backchannel_does_not_hide_the_next_real_speaker_change():
    turns = [word(0, 2, "a"), word(2, 2.2, "b"), word(3, 5, "c"),
             word(5, 5.2, "a"), word(5.3, 7, "c"), word(8, 10, "a")]
    assert CropSuggestionService._speaker_turn_boundaries(turns, 0, 12) == [3, 8]


def test_three_quick_words_take_the_floor_but_isolated_acks_do_not():
    turns = [word(0, 2, "a"), word(3, 3.15, "b"), word(3.2, 3.35, "b"),
             word(3.4, 3.55, "b"), word(5, 5.1, "c"), word(8, 8.1, "c"), word(11, 11.1, "c")]
    assert CropSuggestionService._speaker_turn_boundaries(turns, 0, 14) == [3]


@pytest.mark.parametrize("profile", ["show-podcast-clips", "show-field-notes"])
def test_auto_clip_selects_moments_then_identifies_clip_speakers_before_directing(profile):
    events = []
    def ensure(*args, **kwargs): events.append("speakers")
    ops = SimpleNamespace(
        db=SimpleNamespace(execute=lambda *args: None),
        media=SimpleNamespace(read_source=lambda _: {"duration_ms": 10000}),
        jobs=SimpleNamespace(ensure_clip_speaker_evidence=ensure),
        timeline_service=SimpleNamespace(get_or_create=lambda _: ({'clip_start': 1, 'clip_end': 8}, 1)),
        list_candidates=lambda **kwargs: [{'id': 'clip', 'start': 1}] if 'model' in events else [],
    )
    agent = CodexAgent(SimpleNamespace(), ops)
    agent._local_api_root = lambda: "http://local"
    async def stream(**kwargs):
        events.append("model")
        yield 'data: {"type":"session","session_id":"chat"}\n\n'
    agent.chat_stream = stream
    agent._direct_clip = lambda _: events.append('director')
    agent.run_auto_clip(source_id="source", profile_id=profile, template_id="template")
    assert events == (["model", "director"] if profile == "show-field-notes" else ["model", "speakers", "director"])


def manager_with_jobs(jobs, labelled=False):
    manager = JobManager.__new__(JobManager)
    evidence = {"ready": labelled}
    manager.db = SimpleNamespace(query_one=lambda *_: {"id": "word"} if evidence["ready"] else None)
    manager._closing = threading.Event()
    manager.create_speaker_job = lambda _: {"id": "shared"}
    iterator = iter(jobs)
    def get(_):
        job = next(iterator)
        if job.pop("publish", False): evidence["ready"] = True
        return {"id": "shared", **job}
    manager.get_job = get
    return manager


def test_evidence_waits_until_labels_are_published():
    manager = manager_with_jobs([{"status": "running", "progress": .3},
                                 {"status": "completed", "publish": True}])
    reports = []
    manager.ensure_speaker_evidence("source", progress=lambda *args: reports.append(args))
    assert reports[-1][1] == .3


@pytest.mark.parametrize("job,match", [
    ({"status": "completed"}, "without word labels"),
    ({"status": "failed", "error": "model unavailable"}, "model unavailable"),
    ({"status": "cancelled"}, "cancelled"),
    ({"status": "queued", "pause_requested": 1}, "paused"),
])
def test_evidence_never_reports_failed_or_paused_analysis_as_ready(job, match):
    with pytest.raises(JobError, match=match):
        manager_with_jobs([job]).ensure_speaker_evidence("source")


def test_existing_evidence_needs_no_new_job():
    manager = manager_with_jobs([], labelled=True)
    manager.create_speaker_job = lambda _: pytest.fail("must reuse labels")
    manager.ensure_speaker_evidence("source")


def test_concurrent_requests_share_one_durable_speaker_job(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from backend.app.db import Database
    db = Database(tmp_path / "speakers.db"); db.migrate()
    db.execute("""INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height)
                  VALUES ('s','fixture.mp4','fixture.mp4','.mp4',1,'test',1000,1920,1080)""")
    db.execute("INSERT INTO transcripts(id,source_id,engine,text) VALUES ('t','s','fixture','hello')")
    manager = JobManager.__new__(JobManager)
    manager.db = db
    manager._speaker_request_lock = threading.Lock()
    submitted = []
    manager._submit = submitted.append
    db.execute("""INSERT INTO processing_jobs(id,source_id,kind,status,payload_json)
                  VALUES ('clip-analysis','s','identify_speakers','queued','{"scope":"clip"}')""")
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: manager.create_speaker_job("s"), range(8)))
    assert len({job["id"] for job in results}) == 1
    assert results[0]['id'] != 'clip-analysis'  # full-source callers must not join a range job
    assert len(submitted) == 1
    # Exercise the actual word-evidence join, not just the existence of a speaker.
    db.execute("INSERT INTO speakers(id,source_id,label,confidence) VALUES ('voice','s','SPEAKER_00',.9)")
    db.execute("""INSERT INTO transcript_words(id,transcript_id,ordinal,start_ms,end_ms,text,normalized_text,speaker_id)
                  VALUES ('w','t',0,0,300,'hello','hello','voice')""")
    manager._closing = threading.Event()
    manager.ensure_speaker_evidence("s")
    assert len(submitted) == 1


def test_cancelled_parent_does_not_cancel_shared_analysis():
    manager = manager_with_jobs([])
    manager.create_speaker_job = lambda _: pytest.fail("must check cancellation first")
    with pytest.raises(CancelledError):
        manager.ensure_speaker_evidence("source", cancelled=lambda: True)


def test_repair_preserves_content_order_and_existing_camera_path():
    from copy import deepcopy
    from backend.app.services.exports import _crop_from_frames
    from backend.app.services.speaker_chunking import subdivide_saved_scenes
    timeline = {
        "clip_start": 0, "clip_end": 12,
        "captions": {"words": [{"text": "my corrected word"}]},
        "segments": [{"start": 0, "end": 12}], "scene_order": ["b", "a"],
        "camera_scenes": [
            {"id": "a", "start": 0, "end": 10, "crop": {"x": .2, "y": .5, "zoom": 1.2},
             "secondary_crop": {"x": .8, "y": .5, "zoom": 1.5}, "caption_position": 46,
             "keyframes": [{"id": "k1", "time": 0, "x": .2, "y": .5, "zoom": 1.2},
                           {"id": "k2", "time": 9, "x": .8, "y": .4, "zoom": 1.2}]},
            {"id": "b", "start": 10, "end": 12, "crop": {"x": .5, "y": .5, "zoom": 1},
             "keyframes": [{"id": "kb", "time": 10, "x": .5, "y": .5, "zoom": 1}]},
        ],
    }
    before = deepcopy(timeline)
    result = subdivide_saved_scenes(timeline, [3, 3.2, 6, 9.7, 10.2])
    assert timeline == before
    assert result["scene_order"] == ["b", "a", "a-speaker-3000", "a-speaker-6000"]
    assert result["captions"] == timeline["captions"] and result["segments"] == timeline["segments"]
    assert result["camera_scenes"][-1] == timeline["camera_scenes"][-1]
    assert subdivide_saved_scenes(result, [3, 6]) == result
    for piece in result["camera_scenes"][:-1]:
        assert piece["secondary_crop"] == timeline["camera_scenes"][0]["secondary_crop"]
        assert piece["caption_position"] == 46
    times = [f["time"] for s in result["camera_scenes"] for f in s["keyframes"]]
    assert len(times) == len(set(times))
    for frame in range(300):
        time = frame / 30
        scene = next(s for s in result["camera_scenes"] if s["start"] <= time < s["end"])
        assert _crop_from_frames(scene["keyframes"], time, scene["crop"]) == pytest.approx(
            _crop_from_frames(timeline["camera_scenes"][0]["keyframes"], time, scene["crop"]), abs=.0001)


def test_repair_will_not_silently_restart_a_slow_zoom():
    from backend.app.services.speaker_chunking import subdivide_saved_scenes
    with pytest.raises(ValueError, match="zoom"):
        subdivide_saved_scenes({"clip_end": 8, "camera_scenes": [
            {"id": "a", "start": 0, "end": 8, "slow_zoom": {"enabled": True}}
        ]}, [4])
