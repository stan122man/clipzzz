"""Per-episode moment index: ranked moments, used/rejected tracking, coverage and background indexing."""
from __future__ import annotations

import json
import time

import pytest
from fastapi.testclient import TestClient

from backend.app import mcp_server
from backend.app.config import AppConfig
from backend.app.db import Database
from backend.app.main import create_app
from backend.app.services.moment_index import MomentIndexError, MomentIndexService

PROFILE = "show-interviews"


def _db(tmp_path):
    db = Database(tmp_path / "moments.sqlite")
    db.migrate()
    return db


def _page(db):
    db.execute("INSERT OR IGNORE INTO page_profiles(id,slug,name,config_json) VALUES (?,?,?,?)", (PROFILE, PROFILE, "Interviews", "{}"))


def _source(db, source_id="src-ep451", minutes=70, transcript_at="2026-11-09 10:00:00"):
    _page(db)
    db.execute(
        """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height,status)
        VALUES (?,?,?,?,?,?,?,?,?,'ready')""",
        (source_id, f"C:/{source_id}.mp4", f"{source_id}.mp4", ".mp4", 1, f"hash-{source_id}", minutes * 60000, 1920, 1080))
    db.execute("INSERT INTO transcripts(id,source_id,engine,model,text,updated_at) VALUES (?,?, 'faster-whisper','m','x',?)",
               (f"tr-{source_id}", source_id, transcript_at))


def _words(db, source_id, start_s, end_s):
    transcript_id = f"tr-{source_id}"
    segment_id = f"seg-{source_id}-{int(start_s)}"
    db.execute("INSERT INTO transcript_segments(id,transcript_id,ordinal,start_ms,end_ms,text) VALUES (?,?,?,?,?,?)",
               (segment_id, transcript_id, int(start_s), int(start_s * 1000), int(end_s * 1000), "so my sister's boyfriend"))
    for ordinal, at in enumerate(range(int(start_s), int(end_s), 2)):
        db.execute("""INSERT INTO transcript_words(id,transcript_id,segment_id,ordinal,start_ms,end_ms,text,normalized_text)
                   VALUES (?,?,?,?,?,?,?,?)""", (f"w-{source_id}-{at}", transcript_id, segment_id, ordinal, at * 1000, at * 1000 + 400, "word", "word"))


def _clip(db, source_id, start_s, end_s, status="exported", clip_id="clip-1"):
    db.execute(
        """INSERT INTO clip_candidates(id,source_id,profile_id,start_ms,end_ms,original_start_ms,original_end_ms,title,
        transcript_excerpt,overall_score,hook_score,clarity_score,payoff_score,context_score,relevance_score,rationale,warnings_json,status)
        VALUES (?,?,?,?,?,?,?,?, '', 50,50,50,50,50,50,'','[]',?)""",
        (clip_id, source_id, PROFILE, int(start_s * 1000), int(end_s * 1000), int(start_s * 1000), int(end_s * 1000), "Exported bit", status))


class _Signals:
    def highlights(self, _source_id, cached_only=False):
        assert cached_only
        return {"youtube": {"replay_peaks": [{"start_s": 3583.0, "end_s": 3625.0, "score": 1.0, "chapter": "Closing story"}]},
                "subtitles": {"events": [{"t": 610.0, "kind": "laugh"}, {"t": 615.0, "kind": "laugh"}]}}


MOMENTS = [
    {"start_s": 3570, "end_s": 3680, "title": "Yelling at cops", "kind": "funny", "score": 80, "hook": "So the cop says", "why": "Escalates"},
    {"start_s": 3575, "end_s": 3678, "title": "Cops (duplicate)", "kind": "funny", "score": 70},
    {"start_s": 548, "end_s": 640, "title": "Sister's boyfriend", "kind": "story", "score": 76},
    {"start_s": 1200, "end_s": 1300, "title": "Already clipped", "kind": "funny", "score": 90},
]


def test_index_ranks_by_evidence_merges_duplicates_and_hides_used_moments(tmp_path):
    db = _db(tmp_path)
    _source(db)
    _clip(db, "src-ep451", 1195, 1310)  # an exported clip already covers the 1200-1300 moment
    service = MomentIndexService(db, _Signals())

    saved = service.save("src-ep451", PROFILE, MOMENTS, model="claude-opus-5-5")
    listed = service.list(profile_id=PROFILE)

    assert saved["saved"] == 3 and saved["merged_duplicates"] == 1 and saved["with_replay_peak"] == 1
    titles = [m["title"] for m in listed["moments"]]
    assert titles == ["Yelling at cops", "Sister's boyfriend"]  # used moment left out; replay peak outranks
    top = listed["moments"][0]
    assert top["evidence"] == {"replay_peak": 1.0, "chapter": "Closing story"} and top["rank_score"] == 95.0
    assert listed["moments"][1]["evidence"] == {"laughs": 2}
    used = service.list(profile_id=PROFILE, statuses=["used"])["moments"]
    assert [m["title"] for m in used] == ["Already clipped"] and used[0]["used_by"]["clip_status"] == "exported"
    assert listed["coverage"] == {"indexed": 1, "unindexed": [], "stale": [], "episodes": 1}


def test_rejections_survive_reindexing(tmp_path):
    db = _db(tmp_path)
    _source(db)
    service = MomentIndexService(db)
    service.save("src-ep451", PROFILE, MOMENTS[:1] + MOMENTS[2:3])
    cops = next(m for m in service.list(source_id="src-ep451")["moments"] if m["title"] == "Yelling at cops")
    service.mark(cops["moment_id"], "rejected", "already posted on TikTok")

    again = service.save("src-ep451", PROFILE, [{**MOMENTS[0], "title": "Cops again"}, MOMENTS[2]])

    assert again["kept_rejected"] == 1 and again["saved"] == 1
    assert [m["title"] for m in service.list(source_id="src-ep451")["moments"]] == ["Sister's boyfriend"]
    rejected = service.list(source_id="src-ep451", statuses=["rejected"])["moments"]
    assert rejected[0]["title"] == "Yelling at cops" and rejected[0]["status_reason"] == "already posted on TikTok"


def test_coverage_reports_unindexed_and_stale_episodes(tmp_path):
    db = _db(tmp_path)
    _source(db, "src-a")
    _source(db, "src-b")
    _clip(db, "src-b", 10, 50, status="new", clip_id="clip-b")  # puts src-b on the page
    service = MomentIndexService(db)
    service.save("src-a", PROFILE, [MOMENTS[2]])

    assert service.list(profile_id=PROFILE)["coverage"]["unindexed"] == ["src-b"]
    db.execute("UPDATE transcripts SET updated_at='2026-11-10 09:00:00' WHERE source_id='src-a'")  # re-transcribed
    assert service.list(profile_id=PROFILE)["coverage"]["stale"] == ["src-a"]


@pytest.mark.parametrize("moment,message", [
    ({"start_s": 10, "end_s": 12, "title": "Too short", "score": 50}, "must last"),
    ({"start_s": 10, "end_s": 60, "title": "", "score": 50}, "needs a title"),
    ({"start_s": "x", "end_s": 60, "title": "Bad", "score": 50}, "numeric"),
])
def test_invalid_moments_are_refused(tmp_path, moment, message):
    db = _db(tmp_path)
    _source(db)
    with pytest.raises(MomentIndexError, match=message):
        MomentIndexService(db).save("src-ep451", PROFILE, [moment])


def test_one_bad_moment_is_left_out_and_reported_not_the_whole_episode(tmp_path):
    db = _db(tmp_path)
    _source(db)
    result = MomentIndexService(db).save("src-ep451", PROFILE, [
        MOMENTS[2],
        {"start_s": 700, "end_s": 1100, "title": "Six minutes", "score": 60},
        {"start_s": 900, "end_s": 960, "title": "", "score": 60},
    ])
    assert result["saved"] == 1
    assert result["skipped"] == ["moment 2: must last 8-300 s inside the episode", "moment 3: needs a title"]


# Spoken lines of a stretch of transcript: (start, end) in seconds.
LINES = [(100.6, 103.8), (104.3, 109.2), (109.25, 112.0), (118.4, 131.0), (131.2, 133.0)]
WORDS = [(100.6, 100.9), (101.0, 101.4), (103.2, 103.8), (104.3, 104.7), (108.6, 109.2), (109.25, 109.6), (111.5, 112.0),
         (118.4, 118.9), (121.0, 121.5), (125.6, 126.2), (130.4, 131.0), (131.2, 131.5), (132.4, 133.0)]


@pytest.mark.parametrize("given,expected,why", [
    ((100, 112), (100.6, 112.0), "a stamp cut to whole seconds is early: start on the line's first word"),
    ((104, 109), (104.3, 109.2), "start was inside the previous line's tail; end was inside the last line"),
    ((100.6, 114.0), (100.6, 114.0), "silence after the last line (the laugh) is kept"),
    ((100.6, 109.5), (100.6, 109.2), "barely into the next line: that line stays out"),
    ((100.6, 121.2), (100.6, 121.5), "a long line: finish the word, do not run on to its end"),
    ((101.2, 112.0), (101.0, 112.0), "mid-word start goes to the word's start"),
    ((104.5, 112.0), (104.3, 112.0), "a line that began a moment earlier is included from its first word"),
    ((500.0, 520.0), (500.0, 520.0), "nothing spoken nearby: left alone"),
])
def test_moment_boundaries_land_on_spoken_lines(given, expected, why):
    from backend.app.services.moment_index import snap_to_speech

    snapped = snap_to_speech(*given, LINES, WORDS)
    assert snapped == pytest.approx(expected), why
    # Snapping what is already snapped changes nothing.
    assert snap_to_speech(*snapped, LINES, WORDS) == pytest.approx(snapped)


def test_saved_moments_and_clips_made_from_old_moments_start_and_end_on_speech(tmp_path):
    config = AppConfig(data_dir=tmp_path, database_path=tmp_path / "api.sqlite", cache_dir=tmp_path / "cache",
                       output_dir=tmp_path / "outputs", frontend_dist=tmp_path / "dist")
    with TestClient(create_app(config)) as client:
        ops = client.app.state.operations
        _source(ops.db)
        transcript_id = "tr-src-ep451"
        for ordinal, (start, end) in enumerate([(600.7, 604.2), (604.5, 660.0), (660.4, 668.3), (671.9, 675.0)]):
            ops.db.execute("INSERT INTO transcript_segments(id,transcript_id,ordinal,start_ms,end_ms,text) VALUES (?,?,?,?,?,?)",
                           (f"seg-{ordinal}", transcript_id, ordinal, int(start * 1000), int(end * 1000), "a spoken line"))
            for index, at in enumerate((start, end - 0.5)):
                ops.db.execute(
                    """INSERT INTO transcript_words(id,transcript_id,segment_id,ordinal,start_ms,end_ms,text,normalized_text)
                    VALUES (?,?,?,?,?,?,?,?)""",
                    (f"w-{ordinal}-{index}", transcript_id, f"seg-{ordinal}", ordinal * 2 + index,
                     int(at * 1000), int(at * 1000) + 500, "word", "word"))

        # A new index run: whole-second times from the model are snapped as they are saved.
        ops.save_moment_index("src-ep451", PROFILE, [{"start_s": 600, "end_s": 667, "title": "Snapped on save", "score": 70}])
        saved = ops.list_moments(source_id="src-ep451")["moments"][0]
        assert (saved["start_s"], saved["end_s"]) == (600.7, 668.3)

        # A moment indexed before this fix still sits on whole seconds...
        ops.db.execute("UPDATE moments SET start_ms=600000, end_ms=667000")
        made = client.post(f"/api/moments/{saved['moment_id']}/clip").json()
        clip = ops.db.query_one("SELECT start_ms, end_ms FROM clip_candidates WHERE id=?", (made["candidate_id"],))
        # ...and the clip made from it does not: first word of the opening line,
        # end of the closing line plus the usual 0.3 s breath.
        assert (clip["start_ms"], clip["end_ms"]) == (600700, 668600)

        # An episode whose transcript has no words is not sent for an AI read.
        _source(ops.db, "src-empty")
        _clip(ops.db, "src-empty", 10, 60, status="new", clip_id="clip-empty")
        ops.jobs.moment_index_runner = lambda **_kwargs: {"moment_count": 0}
        queued = ops.queue_moment_index(PROFILE, ["src-empty"])
        assert queued == []


def test_untranscribed_episodes_cannot_be_indexed(tmp_path):
    db = _db(tmp_path)
    _source(db)
    db.execute("DELETE FROM transcripts")
    with pytest.raises(MomentIndexError, match="no transcript"):
        MomentIndexService(db).save("src-ep451", PROFILE, MOMENTS[:1])


def test_background_indexing_runs_on_its_own_lane_and_records_the_result(tmp_path):
    config = AppConfig(data_dir=tmp_path, database_path=tmp_path / "api.sqlite", cache_dir=tmp_path / "cache",
                       output_dir=tmp_path / "outputs", frontend_dist=tmp_path / "dist")
    with TestClient(create_app(config)) as client:
        ops = client.app.state.operations
        _source(ops.db)
        _words(ops.db, "src-ep451", 540, 650)
        _clip(ops.db, "src-ep451", 10, 60, status="new", clip_id="clip-page")
        calls = []

        def fake_runner(*, source_id, profile_id, model, cancelled, progress):
            calls.append((source_id, profile_id, model))
            progress("Claude is reading the episode — 50%", 0.5)
            result = ops.save_moment_index(source_id, profile_id, MOMENTS[2:3], model)
            return {"run_id": result["run_id"], "moment_count": result["saved"], "model": model}

        ops.jobs.moment_index_runner = fake_runner
        queued = client.post("/api/moments/index-jobs", json={"profile_id": PROFILE}).json()
        assert queued["queued"] == 1
        job_id = queued["jobs"][0]["id"]
        for _ in range(100):
            job = ops.jobs.get_job(job_id)
            if job["status"] in {"completed", "failed"}:
                break
            time.sleep(0.05)

        assert job["status"] == "completed", job
        assert calls == [("src-ep451", PROFILE, "claude-opus")]
        listed = client.get("/api/moments", params={"profile_id": PROFILE}).json()
        assert [m["title"] for m in listed["moments"]] == ["Sister's boyfriend"]
        # Nothing left to index: queuing again starts no job.
        assert client.post("/api/moments/index-jobs", json={"profile_id": PROFILE}).json()["queued"] == 0
        moment_id = listed["moments"][0]["moment_id"]
        assert client.post(f"/api/moments/{moment_id}/status", json={"status": "rejected", "reason": "not funny"}).status_code == 200
        assert client.get("/api/moments", params={"profile_id": PROFILE}).json()["moments"] == []
        assert client.post("/api/agent/moment-index", json={"source_id": "src-ep451", "profile_id": PROFILE,
                                                            "moments": [{"start_s": 1, "end_s": 2, "title": "x", "score": 1}]}).status_code == 400


def test_make_clip_from_a_moment_hides_it_until_finished_then_marks_the_moment_used(tmp_path):
    config = AppConfig(data_dir=tmp_path, database_path=tmp_path / "api.sqlite", cache_dir=tmp_path / "cache",
                       output_dir=tmp_path / "outputs", frontend_dist=tmp_path / "dist")
    with TestClient(create_app(config)) as client:
        ops = client.app.state.operations
        _source(ops.db)
        _words(ops.db, "src-ep451", 540, 650)
        ops.save_moment_index("src-ep451", PROFILE, MOMENTS[2:3])
        moment_id = ops.list_moments(source_id="src-ep451")["moments"][0]["moment_id"]
        seen = {}

        def fake_finisher(*, candidate_id, profile_id, cancelled, progress):
            seen["building_while_finishing"] = ops.db.query_one("SELECT building FROM clip_candidates WHERE id=?", (candidate_id,))["building"]
            seen["moment_state"] = ops.list_moments(source_id="src-ep451", statuses=["used"])["moments"][0]["used_by"]["finishing"]
            progress("Directing cameras and applying the template", 0.7)
            return {"scene_count": 3}

        ops.jobs.clip_finisher = fake_finisher
        made = client.post(f"/api/moments/{moment_id}/clip").json()
        for _ in range(100):
            job = ops.jobs.get_job(made["job_id"])
            if job["status"] in {"completed", "failed"}:
                break
            time.sleep(0.05)

        assert job["status"] == "completed", job
        clip = ops.db.query_one("SELECT title, building, start_ms FROM clip_candidates WHERE id=?", (made["candidate_id"],))
        assert clip["title"] == "Sister's boyfriend" and clip["building"] == 0 and clip["start_ms"] == 548000
        assert seen == {"building_while_finishing": 1, "moment_state": True}
        used = ops.list_moments(source_id="src-ep451", statuses=["used"])["moments"][0]
        assert used["used_by"]["candidate_id"] == made["candidate_id"] and used["used_by"]["finishing"] is False
        assert ops.list_moments(source_id="src-ep451")["moments"] == []


def test_a_failed_finish_still_shows_the_clip(tmp_path):
    config = AppConfig(data_dir=tmp_path, database_path=tmp_path / "api.sqlite", cache_dir=tmp_path / "cache",
                       output_dir=tmp_path / "outputs", frontend_dist=tmp_path / "dist")
    with TestClient(create_app(config)) as client:
        ops = client.app.state.operations
        _source(ops.db)
        _words(ops.db, "src-ep451", 540, 650)
        ops.save_moment_index("src-ep451", PROFILE, MOMENTS[2:3])
        moment_id = ops.list_moments(source_id="src-ep451")["moments"][0]["moment_id"]

        def broken(**_kwargs):
            raise RuntimeError("frame analysis failed")

        ops.jobs.clip_finisher = broken
        made = client.post(f"/api/moments/{moment_id}/clip").json()
        for _ in range(100):
            job = ops.jobs.get_job(made["job_id"])
            if job["status"] in {"completed", "failed"}:
                break
            time.sleep(0.05)

        assert job["status"] == "failed"
        assert ops.db.query_one("SELECT building FROM clip_candidates WHERE id=?", (made["candidate_id"],))["building"] == 0
        ops.mark_moment(moment_id, "rejected", "not funny")
        assert client.post(f"/api/moments/{moment_id}/clip").status_code >= 400


def test_short_imports_are_clips_not_episodes_to_index(tmp_path):
    db = _db(tmp_path)
    _source(db, "src-episode", minutes=48)
    _source(db, "src-bad-car", minutes=2)
    _clip(db, "src-episode", 10, 50, status="new", clip_id="clip-e")
    _clip(db, "src-bad-car", 0, 100, status="new", clip_id="clip-b")
    coverage = MomentIndexService(db).list(profile_id=PROFILE)["coverage"]
    assert coverage == {"indexed": 0, "unindexed": ["src-episode"], "stale": [], "episodes": 1}


def test_a_finished_index_run_leaves_no_conversation_behind(tmp_path, monkeypatch):
    from backend.app.services.codex_agent import CodexAgent

    config = AppConfig(data_dir=tmp_path, database_path=tmp_path / "api.sqlite", cache_dir=tmp_path / "cache",
                       output_dir=tmp_path / "outputs", frontend_dist=tmp_path / "dist")
    with TestClient(create_app(config)) as client:
        ops = client.app.state.operations
        _source(ops.db)
        agent = CodexAgent(config, ops)
        ops.db.execute("""INSERT INTO agent_chat_sessions(id, profile_id, title, model, provider)
                       VALUES ('chat-index', ?, 'Moment index', 'claude-opus-5-5', 'codex')""", (PROFILE,))

        async def fake_stream(**_kwargs):
            yield 'data: {"type": "session", "session_id": "chat-index"}\n\n'
            yield 'data: {"type": "tool", "name": "get_transcript", "input": {"start_s": 900}}\n\n'
            ops.save_moment_index("src-ep451", PROFILE, MOMENTS[2:3], "claude-opus-5-5")
            yield 'data: {"type": "tool", "name": "save_moment_index", "input": {}}\n\n'

        monkeypatch.setattr(agent, "chat_stream", fake_stream)
        result = agent.run_moment_index(source_id="src-ep451", profile_id=PROFILE)

        assert result["moment_count"] == 1
        assert ops.db.query_one("SELECT id FROM agent_chat_sessions WHERE id='chat-index'") is None


def test_mcp_moment_tools_shape_requests(monkeypatch):
    calls = []
    monkeypatch.setattr(mcp_server, "_request", lambda method, path, body=None, timeout=120: calls.append((method, path, body)) or {})

    mcp_server.get_moment_index(profile_id=PROFILE, include_used=True, limit=5)
    mcp_server.save_moment_index("src-1", PROFILE, MOMENTS[:1])
    mcp_server.mark_moment("mom-1", "rejected", "already posted")
    mcp_server.index_episodes(PROFILE)

    assert calls[0][0] == "GET" and "status=available%2Cused" in calls[0][1] and "profile_id=show-interviews" in calls[0][1]
    assert calls[1] == ("POST", "/agent/moment-index", {"source_id": "src-1", "profile_id": PROFILE, "moments": MOMENTS[:1], "model": None})
    assert calls[2] == ("POST", "/moments/mom-1/status", {"status": "rejected", "reason": "already posted"})
    assert calls[3] == ("POST", "/moments/index-jobs", {"profile_id": PROFILE, "source_ids": None, "model": None})


def test_codex_can_use_every_moment_tool():
    from backend.app.services.codex_agent import STANLEY_TOOLS
    assert {"get_moment_index", "save_moment_index", "mark_moment", "index_episodes", "get_episode_highlights"} <= set(STANLEY_TOOLS)
