"""Regression checks for the real media and incremental editing paths."""
from __future__ import annotations

import json
import shutil
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import pytest

from backend.app import mcp_server
from backend.app.services.candidates import CandidateError
from backend.app.services.codex_agent import CodexAgent
from backend.app.services.openai_compat_runner import _execute_local_tool
from backend.app.services.operations import OperationError, StudioOperations
from backend.app.services.speakers import SpeakerTurn
from backend.app.services.timelines import RevisionConflict
from backend.tests.test_montages import PROFILE, config, make_test_video, seed_clip, seed_source, seed_transcript, wait_for
from backend.tests.test_processing_targets import RecordingMedia, _episode_job


@pytest.fixture
def studio(tmp_path):
    ops = StudioOperations(config(tmp_path))
    try:
        yield ops
    finally:
        ops.shutdown()


@pytest.fixture
def media_source(studio, tmp_path):
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg or not shutil.which("ffprobe"):
        pytest.skip("needs FFmpeg and FFprobe")
    source = tmp_path / "episode.mp4"
    make_test_video(ffmpeg, source, 3)
    original = source.read_bytes()
    row, _duplicate = studio.media.import_local_media(str(source))
    seed_transcript(studio, row["id"], [(500, 900, "First", None), (1000, 1500, "line.", None)])
    yield row["id"]
    assert source.read_bytes() == original


def test_real_proxy_keeps_transcribed_audio_for_later_analysis(studio, media_source):
    job = studio.create_source_proxy(media_source)
    wait_for(lambda: studio.get_job_status(job["id"])["status"] not in {"queued", "running"}, timeout=45)
    result = studio.get_job_status(job["id"])
    assert result["status"] == "completed", result
    # A fake filename or nonexistent WAV bypasses the actual cleanup branch.
    wav = Path(studio.media.read_source(media_source)["audio_path"])
    assert wav.name == "transcription.wav" and wav.stat().st_size > 44


@pytest.mark.parametrize("scope", ["clip", "episode"])
def test_speaker_work_recovers_after_cache_eviction(studio, media_source, monkeypatch, scope):
    wav = studio.media.extract_audio(media_source)
    wav.rename(wav.with_suffix(".evicted"))
    monkeypatch.setattr(studio.speakers.models, "ensure", lambda cancelled: (None, None))
    monkeypatch.setattr(studio.speakers, "_run_engine", lambda *args: [SpeakerTurn(0, 3000, 0)])
    if scope == "clip":
        result = studio.speakers.identify_range(media_source, 0, 2)
        assert len(result["words"]) == 2
    else:
        studio.speakers.identify(media_source)
        assert studio.db.query_one("SELECT id FROM speakers WHERE source_id=?", (media_source,))
    assert wav.is_file()


def test_agent_caption_style_patch_keeps_tracks_and_accepts_explicit_clear(studio):
    cid, sid = "clip-caption", "src-caption"
    seed_clip(studio, cid, sid, 0, 10000)
    seed_transcript(studio, sid, [(500, 900, "First", None), (1000, 1500, "line.", None)])
    timeline, revision = studio.timeline_service.get_or_create(cid)
    words = timeline["captions"]["words"]
    assert len(words) == 2
    timeline["captions"]["scriptWords"] = words
    timeline["captions"]["style"]["fontSize"] = 60
    original = studio.save_timeline(cid, timeline, "human_ui", revision)
    before = original["timeline"]["captions"]
    update = {"captions": {"style": {"fontSize": 82}}}
    after = studio.save_timeline(cid, update, "agent", original["revision"], merge=True)
    assert after["timeline"]["captions"] == {**before, "style": {**before["style"], "fontSize": 82}}
    with pytest.raises(RevisionConflict):
        studio.save_timeline(cid, {"volume": 0.3}, "agent", original["revision"], merge=True)
    clear = studio.save_timeline(cid, {"captions": {"words": []}}, "agent", after["revision"], merge=True)
    assert clear["timeline"]["captions"]["words"] == []
    assert clear["timeline"]["captions"]["scriptWords"] == words


def test_agent_and_named_versions_still_restore_after_many_autosaves(studio):
    cid = "clip-history"
    seed_clip(studio, cid, "src-history", 0, 10000)
    _timeline, rev = studio.timeline_service.get_or_create(cid)
    agent = studio.save_timeline(cid, {"volume": 0.42}, "agent", rev, "Quiet intro", merge=True)
    named = studio.save_timeline(cid, {"volume": 0.45}, "human_ui", agent["revision"], "My mix", merge=True)
    current = named
    for n in range(36):
        current = studio.save_timeline(cid, {"volume": 0.5 + n / 100}, "human_ui", current["revision"], merge=True)
    page = studio.list_timeline_revisions(cid)
    earlier = studio.list_timeline_revisions(cid, before_revision=page[-1]["revision"])
    assert [item["revision"] for item in page + earlier] == list(range(current["revision"], 0, -1))
    important = studio.list_timeline_revisions(cid, hide_autosaves=True)
    assert [item["revision"] for item in important] == [named["revision"], agent["revision"], rev]
    for previous in (agent, named):
        restored = studio.restore_timeline_revision(cid, previous["revision"])
        assert restored["timeline"]["volume"] == previous["timeline"]["volume"]
        assert restored["revision"] > current["revision"]


@pytest.mark.parametrize(("created", "framed", "expected"), [
    (0, 0, "no new clips"),
    (1, 0, "1 new, 0 framed, 1 to review"),
    (2, 2, "2 new clips"),
])
def test_auto_clip_reports_this_run_and_keeps_results(studio, tmp_path, created, framed, expected):
    _sid, jid = _episode_job(studio.db, tmp_path, "run", "codex_auto_clip", words=3)
    ids = [f"clip-{n}" for n in range(created)]
    result = {"created_count": created, "created_candidate_ids": ids, "directed_count": framed,
              "candidate_count": 7 + created,
              "direct_failures": [{"candidate_id": cid, "error": "framing failed"} for cid in ids[framed:]]}
    studio.jobs.media = RecordingMedia(studio.db, tmp_path)
    studio.jobs.codex_auto_clip_runner = lambda **kwargs: result
    studio.jobs._run_pipeline(jid, studio.jobs.get_job(jid))
    status = studio.get_job_status(jid)
    assert status["status"] == "completed" and expected in status["message"]
    assert status["created_candidate_ids"] == ids
    assert status["framing_review_ids"] == ids[framed:]
    assert status["created_count"] == created and status["directed_count"] == framed
    assert "framing failed" not in json.dumps(status)
    saved = json.loads(studio.jobs.get_job(jid)["result_json"])
    assert saved["direct_failures"] == result["direct_failures"]
    assert saved["candidate_count"] == 7 + created
    alert = next(item for item in studio.notifications.list() if item["entity_id"] == jid)
    assert alert["message"].startswith(expected)
    assert alert["severity"] == ("success" if created and framed == created else "info")


def test_runtime_and_excerpt_follow_each_edit_without_replacing_the_pick(studio):
    sid = "ep-brave"
    seed_source(studio, sid)
    seed_transcript(studio, sid, [
        (1000, 2000, "First", None), (5000, 5800, "filler", None), (12000, 12500, "punchline.", None),
    ])
    title, why = "The brave part", "A punchline that changes the whole story."
    row = studio.candidate_service.create_from_transcript_range(
        sid, PROFILE, 0, 14749, title=title, why=why)
    cid = row["id"]
    _, rev = studio.timeline_service.get_or_create(cid)
    assert studio.list_candidates()[0]["duration"] == 14.749  # warm the card cache
    saved = studio.save_timeline(cid, {"cuts": [{"start": 4, "end": 9}]}, "human_ui", rev, merge=True)
    for clip in (studio.list_candidates()[0], studio.list_candidates()[0],
                 studio.get_candidate_metadata(cid), studio.get_candidate(cid, preview_only=True)):
        assert clip["title"] == title and clip["selection_reason"] == why
        assert clip["duration"] == 9.749 and clip["source_span"] == 14.749
        assert clip["start"] == 0 and clip["end"] == 14.749 and clip["cut_count"] == 1
        assert clip["timeline_revision"] == saved["revision"]
        assert clip["transcript_excerpt"] == "First punchline."
    history = studio.list_timeline_revisions(cid)
    assert [(v["duration"], v["source_span"]) for v in history] == [(9.749, 14.749), (14.749, 14.749)]
    studio.restore_timeline_revision(cid, rev)
    restored = studio.list_candidates()[0]
    assert restored["duration"] == 14.749 and restored["cut_count"] == 0
    assert restored["title"] == title and "filler" in restored["transcript_excerpt"]


def test_review_reads_the_finished_clip_not_the_episode_and_does_not_create_a_version(studio):
    cid, sid = "clip-preview", "ep-preview"
    seed_clip(studio, cid, sid, 0, 10000)
    seed_transcript(studio, sid, [(500, 900, "Hello", None), (60000, 61000, "Outside", None)])
    preview = studio.get_candidate(cid, preview_only=True)
    assert preview["words"] == preview["segments"] == preview["edit_history"] == []
    assert preview["timeline_revision"] == 0 and studio.list_timeline_revisions(cid) == []
    assert [word["text"] for word in preview["timeline"]["captions"]["words"]] == ["Hello"]
    assert not studio.db.query_one("SELECT id FROM edit_timelines WHERE candidate_id=?", (cid,))
    editor = studio.get_candidate(cid)
    assert preview["timeline"] == editor["timeline"]
    assert len(editor["words"]) == 2 and editor["timeline_revision"] == 1


def test_attention_is_visible_before_opening_and_follows_the_reviewed_picture(studio):
    cid = "clip-attention"
    seed_clip(studio, cid, "ep-attention", 0, 10000)
    timeline, rev = studio.timeline_service.get_or_create(cid)
    timeline["cuts"] = [{"start": 4, "end": 7}]
    timeline["camera_scenes"] = [
        {"id": name, "start": start, "end": end, "crop": timeline["crop"]}
        for name, start, end in [("first", 0, 4), ("gone", 4, 7), ("reaction", 7, 10)]
    ]
    rev = studio.save_timeline(cid, timeline, "human_ui", rev)["revision"]
    assert not studio.list_candidates()[0].get("framing_attention")
    studio.portrait.review(cid, "gone", "attention", "Not visible", rev)
    assert not studio.list_candidates()[0].get("framing_attention")
    studio.portrait.review(cid, "reaction", "attention", "Check the right face.", rev)
    assert studio.list_candidates()[0]["framing_attention"]
    assert studio.list_candidates()[0]["framing_attention"]  # cached
    preview = studio.get_candidate(cid, preview_only=True)
    assert preview["framing_points"] == [{"time": pytest.approx(7.18), "note": "Check the right face."}]
    studio.save_timeline(cid, {"crop": {"x": .45, "y": .5, "zoom": 1.2}}, "agent", rev, merge=True)
    assert not studio.list_candidates()[0].get("framing_attention")
    assert studio.get_candidate(cid, preview_only=True)["framing_points"] == []
    restored = studio.restore_timeline_revision(cid, rev)
    assert studio.list_candidates()[0]["framing_attention"]
    studio.portrait.review(cid, "reaction", "checked", "All good.", restored["revision"])
    assert not studio.list_candidates()[0].get("framing_attention")


def test_chat_turns_and_simultaneous_auto_clip_runs_do_not_steal_each_others_clips(studio):
    sid = "ep-batches"
    seed_source(studio, sid)
    seed_transcript(studio, sid, [(500, 900, "First", None), (1500, 2400, "line.", None)])
    agent = CodexAgent(studio.config, studio)
    session = agent._ensure_session(None, PROFILE, "template-comic-clean-pop", "gpt-sol", "Pick a moment.")
    first = agent._store_message(session, "user", [])
    response = agent._store_message(session, "assistant", [])
    second = agent._store_message(session, "user", [])
    for jid in ("job-one", "job-two"):
        studio.db.execute("""INSERT INTO processing_jobs(id,source_id,kind,status,payload_json)
            VALUES (?,?,'process_source','running',?)""",
            (jid, sid, json.dumps({"profile_id": PROFILE, "target_stage": "codex_auto_clip"})))

    def make(**options):
        return studio.create_candidate_from_transcript(sid, PROFILE, 0, 6, respect_rejections=True, **options)

    old = make(request_id=first)
    repeat = make(request_id=first)
    latest = make(request_id=second)
    run_one = make(run_id="job-one")
    run_two = make(run_id="job-two")
    manual = studio.create_candidate_from_transcript(sid, PROFILE, 0, 6)
    assert old["id"] == repeat["id"] and old["creation_order"] < latest["creation_order"]
    assert len({clip["id"] for clip in [old, latest, run_one, run_two, manual]}) == 5
    assert [run_one["run_id"], run_two["run_id"]] == ["job-one", "job-two"]
    assert {item["id"] for item in studio.list_candidates()} == {old["id"], latest["id"], manual["id"]}
    with pytest.raises(OperationError, match="does not belong"):
        make(request_id=response)
    with pytest.raises(OperationError, match="does not belong"):
        studio.create_candidate_from_transcript(sid, "profile-stories", 0, 6, request_id=first)
    with pytest.raises(CandidateError, match="not running"):
        make(run_id="job-gone")
    agent.delete_session(session)
    assert studio.get_candidate_metadata(latest["id"])["request_id"] == second


def test_local_model_tools_keep_simultaneous_turns_and_servers_separate(monkeypatch):
    barrier = Barrier(2)

    def inspect_request(method, path, body):
        barrier.wait(timeout=5)
        return {"server": mcp_server.resolve_api_root(), "body": body}

    monkeypatch.setattr(mcp_server, "_request", inspect_request)
    monkeypatch.setenv("STANLEY_API_URL", "http://outer/api")

    def create(turn):
        raw, error = _execute_local_tool("create_clip", {
            "source_id": "ep", "profile_id": PROFILE, "start_s": 1, "end_s": 5,
        }, f"http://{turn[-1]}/api/", request_id=turn)
        assert not error
        assert mcp_server.local_turn.get() is None
        assert mcp_server.resolve_api_root() == "http://outer/api"
        return json.loads(raw)

    with ThreadPoolExecutor(max_workers=2) as pool:
        chat, auto = pool.map(create, ["message-a", "run:job-b"])
    assert chat["server"] == "http://a/api" and chat["body"]["request_id"] == "message-a"
    assert auto["server"] == "http://b/api" and auto["body"]["run_id"] == "job-b"
    assert "request_id" not in auto["body"] and "run_id" not in chat["body"]
