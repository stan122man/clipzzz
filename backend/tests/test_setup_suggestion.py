from __future__ import annotations

import hashlib
import json

from fastapi.testclient import TestClient

from backend.app.config import AppConfig
from backend.app.db import Database
from backend.app.main import create_app
from backend.app.services.setup_suggestion import SetupSuggestionService
from backend.app.services.timelines import TimelineService


PROFILE_ID = "profile-comedy"
CANDIDATE_ID = "clip-setup-suggestion"


def seed_candidate(database: Database, media_path, *, status: str = "new", distant: bool = False) -> None:
    digest = hashlib.sha256(media_path.read_bytes()).hexdigest()
    database.execute(
        """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height)
           VALUES ('source-setup',?,?,?,?,?,30000,1920,1080)""",
        (str(media_path), media_path.name, media_path.suffix, media_path.stat().st_size, digest),
    )
    database.execute(
        "INSERT INTO transcripts(id,source_id,engine,text) VALUES ('transcript-setup','source-setup','fixture','previous current payoff')",
    )
    previous_start, previous_end = ((2000, 3000) if distant else (7000, 9500))
    segments = [
        ("segment-previous", 0, previous_start, previous_end, "Are you sure about that?"),
        ("segment-current", 1, 10800, 15000, "Here is the answer and payoff."),
    ]
    for segment in segments:
        database.execute(
            """INSERT INTO transcript_segments(id,transcript_id,ordinal,start_ms,end_ms,text)
               VALUES (?,'transcript-setup',?,?,?,?)""",
            segment,
        )
    words = [
        (previous_start + 100, previous_start + 400, "Are", "segment-previous"),
        (previous_start + 500, previous_start + 900, "you", "segment-previous"),
        (previous_start + 1000, previous_start + 1500, "sure", "segment-previous"),
        (10900, 11300, "Here", "segment-current"),
        (11400, 11800, "answer", "segment-current"),
    ]
    for ordinal, (start, end, word, segment_id) in enumerate(words):
        database.execute(
            """INSERT INTO transcript_words(id,transcript_id,segment_id,ordinal,start_ms,end_ms,text,normalized_text)
               VALUES (?,'transcript-setup',?,?,?,?,?,?)""",
            (f"setup-word-{ordinal}", segment_id, ordinal, start, end, word, word.lower()),
        )
    database.execute(
        """INSERT INTO clip_candidates(
             id,source_id,profile_id,start_ms,end_ms,original_start_ms,original_end_ms,title,transcript_excerpt,
             overall_score,hook_score,clarity_score,payoff_score,context_score,relevance_score,rationale,status)
           VALUES (?,'source-setup',?,10000,18000,10000,18000,'Setup test','Here is the answer',
             80,80,80,80,80,80,'fixture',?)""",
        (CANDIDATE_ID, PROFILE_ID, status),
    )


def test_setup_suggestion_uses_previous_segment_and_existing_caption_buffer_without_writes(tmp_path) -> None:
    media = tmp_path / "source.mp4"
    media.write_bytes(b"immutable source")
    database = Database(tmp_path / "stanley.db")
    database.migrate()
    seed_candidate(database, media)
    timeline = TimelineService(database).default_timeline(CANDIDATE_ID)
    service = SetupSuggestionService(database)
    before = {table: database.query_one(f"SELECT COUNT(*) AS count FROM {table}")["count"] for table in (
        "edit_timelines", "timeline_revisions", "review_decisions", "exports", "agent_plans",
    )}

    result = service.suggest(CANDIDATE_ID, timeline)

    assert result["usable"] is True and result["read_only"] is True and result["changed"] is True
    assert result["proposed_start"] == 6.85
    assert result["extension_seconds"] == 3.15
    assert result["excerpt"] == "Are you sure about that?"
    assert result["added_word_count"] == 3
    assert {table: database.query_one(f"SELECT COUNT(*) AS count FROM {table}")["count"] for table in before} == before


def test_setup_suggestion_refuses_a_distant_previous_segment(tmp_path) -> None:
    media = tmp_path / "source.mp4"
    media.write_bytes(b"immutable source")
    database = Database(tmp_path / "stanley.db")
    database.migrate()
    seed_candidate(database, media, distant=True)
    result = SetupSuggestionService(database).suggest(
        CANDIDATE_ID, TimelineService(database).default_timeline(CANDIDATE_ID),
    )
    assert result["changed"] is False
    assert result["gap_seconds"] == 7
    assert "too much silence" in result["message"]


def test_include_previous_exchange_routes_to_guarded_setup_preview_and_confirmation(tmp_path) -> None:
    config = AppConfig(
        data_dir=tmp_path / "data", database_path=tmp_path / "data" / "stanley.db",
        cache_dir=tmp_path / "data" / "cache", output_dir=tmp_path / "data" / "outputs",
        frontend_dist=tmp_path / "dist",
    )
    media = tmp_path / "source.mp4"
    media.write_bytes(b"immutable source")
    with TestClient(create_app(config)) as client:
        operations = client.app.state.operations
        seed_candidate(operations.db, media, status="approved")
        preview = client.post("/api/agent/command", json={
            "text": "Include the previous exchange", "profile_id": PROFILE_ID, "candidate_id": CANDIDATE_ID,
        }).json()
        assert preview["requires_confirmation"] is True
        assert "setup_suggestion" in preview and "clip_adjustment" not in preview
        assert preview["setup_suggestion"]["extension_seconds"] == 3.15
        assert preview["setup_suggestion"]["returns_to_review"] is False
        assert operations.db.query_one("SELECT COUNT(*) AS count FROM edit_timelines")["count"] == 0

        applied = client.post(f"/api/agent/plans/{preview['plan_id']}/confirm").json()
        assert applied["setup_suggestion"]["phase"] == "applied"
        timeline = json.loads(operations.db.query_one(
            "SELECT data_json FROM edit_timelines WHERE candidate_id=?", (CANDIDATE_ID,),
        )["data_json"])
        assert timeline["clip_start"] == 6.85 and timeline["clip_end"] == 18
        assert operations.db.query_one("SELECT status FROM clip_candidates WHERE id=?", (CANDIDATE_ID,))["status"] == "approved"
        assert operations.db.query_one("SELECT COUNT(*) AS count FROM review_decisions")["count"] == 0
        assert operations.db.query_one("SELECT COUNT(*) AS count FROM exports")["count"] == 0


def test_setup_confirmation_refuses_changed_transcript_evidence(tmp_path) -> None:
    config = AppConfig(
        data_dir=tmp_path / "data", database_path=tmp_path / "data" / "stanley.db",
        cache_dir=tmp_path / "data" / "cache", output_dir=tmp_path / "data" / "outputs",
        frontend_dist=tmp_path / "dist",
    )
    media = tmp_path / "source.mp4"
    media.write_bytes(b"immutable source")
    with TestClient(create_app(config)) as client:
        operations = client.app.state.operations
        seed_candidate(operations.db, media)
        operations.timeline_service.get_or_create(CANDIDATE_ID)
        preview = client.post(
            f"/api/candidates/{CANDIDATE_ID}/setup-suggestion/preview", json={"profile_id": PROFILE_ID},
        ).json()
        operations.db.execute("UPDATE transcript_words SET text='Changed',normalized_text='changed' WHERE id='setup-word-0'")
        refused = client.post(f"/api/agent/plans/{preview['plan_id']}/confirm")
        assert refused.status_code == 400
        assert "transcript setup evidence changed" in refused.json()["detail"]
        assert operations.db.query_one("SELECT COUNT(*) AS count FROM edit_timelines")["count"] == 1
        assert operations.db.query_one("SELECT COUNT(*) AS count FROM timeline_revisions")["count"] == 1
        saved = json.loads(operations.db.query_one(
            "SELECT data_json FROM edit_timelines WHERE candidate_id=?", (CANDIDATE_ID,),
        )["data_json"])
        assert saved["clip_start"] == 10
