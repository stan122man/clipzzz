"""A clip an AI is still working on says so in the clip list, and stops saying so when the work ends."""
from __future__ import annotations

import json

from fastapi.testclient import TestClient

from backend.app.config import AppConfig
from backend.app.main import create_app
from backend.app.services import clip_activity

PROFILE = "profile-comedy"


def _library(tmp_path):
    config = AppConfig(data_dir=tmp_path, database_path=tmp_path / "api.sqlite", cache_dir=tmp_path / "cache",
                       output_dir=tmp_path / "outputs", frontend_dist=tmp_path / "dist")
    return TestClient(create_app(config))


def _add_clips(db, *clip_ids):
    db.execute(
        """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height)
        VALUES ('src-1','C:/e1.mp4','e1.mp4','.mp4',1,'hash-1',3600000,1920,1080)""")
    for index, clip_id in enumerate(clip_ids):
        db.execute(
            """INSERT INTO clip_candidates(id,source_id,profile_id,start_ms,end_ms,original_start_ms,original_end_ms,title,
            transcript_excerpt,overall_score,hook_score,clarity_score,payoff_score,context_score,relevance_score,rationale,warnings_json,status)
            VALUES (?,'src-1',?,?,?,?,?,?,'words',50,50,50,50,50,50,'','[]','new')""",
            (clip_id, PROFILE, index * 60000, index * 60000 + 30000, index * 60000, index * 60000 + 30000, f"Title {clip_id}"))


def _processing(ops):
    return {item["id"]: item.get("processing") for item in ops.list_candidates()}


def test_clips_are_only_remembered_while_a_chat_is_working(tmp_path):
    library = tmp_path / "one.sqlite"
    clip_activity.note(library, "clip-a")                   # no chat: an outside tool edited it
    assert clip_activity.busy(library) == set()

    clip_activity.chat_started(library, "clip-open")        # the chat in the editor, on its clip
    clip_activity.note(library, "clip-a")
    clip_activity.note(tmp_path / "other.sqlite", "clip-z")  # another library is another list
    assert clip_activity.busy(library) == {"clip-open", "clip-a"}
    assert clip_activity.busy(tmp_path / "other.sqlite") == set()

    clip_activity.chat_started(library)                     # a second chat at the same time
    clip_activity.note(library, "clip-b")
    clip_activity.chat_finished(library)
    assert clip_activity.busy(library) == {"clip-open", "clip-a", "clip-b"}   # held until the last one stops
    clip_activity.chat_finished(library)
    assert clip_activity.busy(library) == set()

    clip_activity.chat_started(library)                     # nothing carries over to the next chat
    assert clip_activity.busy(library) == set()
    clip_activity.chat_finished(library)
    clip_activity.chat_finished(library)                    # one finish too many is harmless
    assert clip_activity.busy(library) == set()


def test_the_clip_list_marks_a_clip_while_its_framing_pass_runs(tmp_path):
    with _library(tmp_path) as client:
        ops = client.app.state.operations
        _add_clips(ops.db, "clip-a", "clip-b")
        assert _processing(ops) == {"clip-a": None, "clip-b": None}
        assert all("processing" not in item for item in ops.list_candidates())

        ops.db.execute(
            "INSERT INTO portrait_jobs(id,candidate_id,kind,status,payload_json) VALUES ('portrait-1','clip-a','direct','queued',?)",
            (json.dumps({"model": "claude-opus"}),))
        marked = _processing(ops)
        assert marked["clip-b"] is None
        assert marked["clip-a"].endswith("is still framing this clip") and "Claude" in marked["clip-a"]
        # The list the window polls carries it too.
        polled = {item["id"]: item.get("processing") for item in client.get("/api/bootstrap").json()["candidates"]}
        assert polled == marked

        ops.db.execute("UPDATE portrait_jobs SET status='running' WHERE id='portrait-1'")
        assert _processing(ops)["clip-a"]
        # A draft preview or a finished, failed or cancelled pass does not hold the clip.
        ops.db.execute("INSERT INTO portrait_jobs(id,candidate_id,kind,status,payload_json) VALUES ('portrait-2','clip-b','preview','running','{}')")
        for ended in ("completed", "failed", "cancelled"):
            ops.db.execute("UPDATE portrait_jobs SET status=? WHERE id='portrait-1'", (ended,))
            assert _processing(ops) == {"clip-a": None, "clip-b": None}


def test_a_clip_an_ai_chat_made_or_changed_is_marked_until_that_chat_stops(tmp_path):
    with _library(tmp_path) as client:
        ops = client.app.state.operations
        _add_clips(ops.db, "clip-a", "clip-b")
        timeline, revision = ops.timeline_service.get_or_create("clip-a")

        # Saved by an outside tool with no chat working: nothing to wait for.
        ops.save_timeline("clip-a", timeline, actor="agent", expected_revision=revision, reason="outside edit")
        assert _processing(ops) == {"clip-a": None, "clip-b": None}

        clip_activity.chat_started(ops.db.path)
        try:
            assert _processing(ops) == {"clip-a": None, "clip-b": None}       # a chat that touched nothing
            timeline, revision = ops.timeline_service.get_or_create("clip-a")
            ops.save_timeline("clip-a", timeline, actor="agent", expected_revision=revision, reason="caption fix")
            assert _processing(ops) == {"clip-a": "The AI is still editing this clip", "clip-b": None}
            # The person's own save never marks a clip.
            timeline, revision = ops.timeline_service.get_or_create("clip-b")
            ops.save_timeline("clip-b", timeline, actor="human_ui", expected_revision=revision)
            assert _processing(ops)["clip-b"] is None
        finally:
            clip_activity.chat_finished(ops.db.path)
        assert _processing(ops) == {"clip-a": None, "clip-b": None}
