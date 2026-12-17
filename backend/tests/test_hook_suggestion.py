from __future__ import annotations

import hashlib
import json

from fastapi.testclient import TestClient

from backend.app.config import AppConfig
from backend.app.db import Database
from backend.app.main import create_app
from backend.app.services.hook_suggestion import HookSuggestionService
from backend.app.services.timelines import TimelineService


PROFILE_ID = "profile-comedy"
CANDIDATE_ID = "clip-hook-suggestion"


def seed_candidate(database: Database, media_path, *, status: str = "new", soft_tag_only: bool = False) -> None:
    digest = hashlib.sha256(media_path.read_bytes()).hexdigest()
    database.execute(
        """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height)
           VALUES ('source-hook',?,?,?,?,?,60000,1920,1080)""",
        (str(media_path), media_path.name, media_path.suffix, media_path.stat().st_size, digest),
    )
    database.execute(
        "INSERT INTO transcripts(id,source_id,engine,text) VALUES ('transcript-hook','source-hook','fixture','background hook payoff')",
    )
    hook_text = "This is still happening, right?" if soft_tag_only else "Listen, why did he do that?"
    segments = [
        ("hook-segment-current", 0, 1000, 5000, "And this is the background."),
        ("hook-segment-proposed", 1, 6000, 9000, hook_text),
        ("hook-segment-payoff", 2, 12000, 18000, "Then the full answer and payoff arrives."),
    ]
    for segment in segments:
        database.execute(
            """INSERT INTO transcript_segments(id,transcript_id,ordinal,start_ms,end_ms,text)
               VALUES (?,'transcript-hook',?,?,?,?)""",
            segment,
        )
    words = [
        (1100, 1500, "And", "hook-segment-current"), (1600, 2100, "this", "hook-segment-current"),
        (2200, 2800, "is", "hook-segment-current"), (2900, 3500, "background", "hook-segment-current"),
        (6100, 6600, "Listen", "hook-segment-proposed"), (6700, 7200, "why", "hook-segment-proposed"),
        (7300, 7800, "did", "hook-segment-proposed"), (7900, 8500, "that", "hook-segment-proposed"),
        (12100, 12700, "Then", "hook-segment-payoff"), (12800, 13500, "payoff", "hook-segment-payoff"),
    ]
    for ordinal, (start, end, word, segment_id) in enumerate(words):
        database.execute(
            """INSERT INTO transcript_words(id,transcript_id,segment_id,ordinal,start_ms,end_ms,text,normalized_text)
               VALUES (?,'transcript-hook',?,?,?,?,?,?)""",
            (f"hook-word-{ordinal}", segment_id, ordinal, start, end, word, word.lower()),
        )
    database.execute(
        """INSERT INTO clip_candidates(
             id,source_id,profile_id,start_ms,end_ms,original_start_ms,original_end_ms,title,transcript_excerpt,
             overall_score,hook_score,clarity_score,payoff_score,context_score,relevance_score,rationale,status)
           VALUES (?,'source-hook',?,800,40000,800,40000,'Hook test','And this is the background',
             80,50,80,80,80,80,'fixture',?)""",
        (CANDIDATE_ID, PROFILE_ID, status),
    )


def test_hook_suggestion_compares_explainable_segment_cues_without_writes(tmp_path) -> None:
    media = tmp_path / "source.mp4"; media.write_bytes(b"immutable source")
    database = Database(tmp_path / "stanley.db"); database.migrate(); seed_candidate(database, media)
    timeline = TimelineService(database).default_timeline(CANDIDATE_ID)
    before = {table: database.query_one(f"SELECT COUNT(*) AS count FROM {table}")["count"] for table in (
        "edit_timelines", "timeline_revisions", "review_decisions", "exports", "agent_plans",
    )}
    result = HookSuggestionService(database).suggest(CANDIDATE_ID, timeline)
    assert result["usable"] is True and result["read_only"] is True and result["changed"] is True
    assert result["proposed_start"] == 5.88 and result["trimmed_seconds"] == 5.08
    assert result["proposed_hook_score"] >= result["current_hook_score"] + 2
    assert "direct question" in result["proposed_reasons"] and "hook phrase: listen" in result["proposed_reasons"]
    assert result["excerpt"] == "Listen, why did he do that?"
    assert {table: database.query_one(f"SELECT COUNT(*) AS count FROM {table}")["count"] for table in before} == before


def test_hook_suggestion_does_not_treat_a_soft_tag_as_a_strong_question(tmp_path) -> None:
    media = tmp_path / "source.mp4"; media.write_bytes(b"immutable source")
    database = Database(tmp_path / "stanley.db"); database.migrate(); seed_candidate(database, media, soft_tag_only=True)
    result = HookSuggestionService(database).suggest(CANDIDATE_ID, TimelineService(database).default_timeline(CANDIDATE_ID))
    assert result["changed"] is False
    assert "materially stronger" in result["message"]


def test_start_on_hook_routes_to_guarded_preview_then_one_reversible_revision(tmp_path) -> None:
    config = AppConfig(
        data_dir=tmp_path / "data", database_path=tmp_path / "data" / "stanley.db",
        cache_dir=tmp_path / "data" / "cache", output_dir=tmp_path / "data" / "outputs", frontend_dist=tmp_path / "dist",
    )
    media = tmp_path / "source.mp4"; media.write_bytes(b"immutable source")
    with TestClient(create_app(config)) as client:
        operations = client.app.state.operations; seed_candidate(operations.db, media, status="approved")
        preview = client.post("/api/agent/command", json={
            "text": "Start on hook", "profile_id": PROFILE_ID, "candidate_id": CANDIDATE_ID,
        }).json()
        assert preview["requires_confirmation"] is True and "hook_suggestion" in preview
        assert preview["hook_suggestion"]["returns_to_review"] is False
        assert operations.db.query_one("SELECT COUNT(*) AS count FROM edit_timelines")["count"] == 0
        applied = client.post(f"/api/agent/plans/{preview['plan_id']}/confirm").json()
        assert applied["hook_suggestion"]["phase"] == "applied" and applied["hook_suggestion"]["revision"] == 1
        timeline = json.loads(operations.db.query_one(
            "SELECT data_json FROM edit_timelines WHERE candidate_id=?", (CANDIDATE_ID,),
        )["data_json"])
        assert timeline["clip_start"] == 5.88 and timeline["clip_end"] == 40
        assert operations.db.query_one("SELECT status FROM clip_candidates WHERE id=?", (CANDIDATE_ID,))["status"] == "approved"
        assert operations.db.query_one("SELECT COUNT(*) AS count FROM review_decisions")["count"] == 0
        assert operations.db.query_one("SELECT COUNT(*) AS count FROM exports")["count"] == 0


def test_hook_confirmation_refuses_changed_transcript_evidence(tmp_path) -> None:
    config = AppConfig(
        data_dir=tmp_path / "data", database_path=tmp_path / "data" / "stanley.db",
        cache_dir=tmp_path / "data" / "cache", output_dir=tmp_path / "data" / "outputs", frontend_dist=tmp_path / "dist",
    )
    media = tmp_path / "source.mp4"; media.write_bytes(b"immutable source")
    with TestClient(create_app(config)) as client:
        operations = client.app.state.operations; seed_candidate(operations.db, media)
        operations.timeline_service.get_or_create(CANDIDATE_ID)
        preview = client.post(
            f"/api/candidates/{CANDIDATE_ID}/hook-suggestion/preview", json={"profile_id": PROFILE_ID},
        ).json()
        operations.db.execute("UPDATE transcript_words SET text='Changed',normalized_text='changed' WHERE id='hook-word-4'")
        refused = client.post(f"/api/agent/plans/{preview['plan_id']}/confirm")
        assert refused.status_code == 400 and "transcript hook evidence changed" in refused.json()["detail"]
        assert operations.db.query_one("SELECT COUNT(*) AS count FROM timeline_revisions")["count"] == 1
