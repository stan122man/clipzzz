from __future__ import annotations

import hashlib
import json

from fastapi.testclient import TestClient

from backend.app.config import AppConfig
from backend.app.db import Database
from backend.app.main import create_app
from backend.app.services.reaction_tail import ReactionTailSuggestionService
from backend.app.services.timelines import TimelineService


PROFILE_ID = "profile-comedy"
CANDIDATE_ID = "clip-reaction-tail"


def seed_candidate(database: Database, media_path, waveform_path, *, status: str = "new", next_word_ms: int | None = None) -> None:
    digest = hashlib.sha256(media_path.read_bytes()).hexdigest()
    database.execute(
        """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height,waveform_path)
           VALUES ('source-reaction-tail',?,?,?,?,?,10000,1920,1080,?)""",
        (str(media_path), media_path.name, media_path.suffix, media_path.stat().st_size, digest, str(waveform_path)),
    )
    database.execute(
        "INSERT INTO transcripts(id,source_id,engine,text) VALUES ('transcript-reaction-tail','source-reaction-tail','fixture','setup payoff')",
    )
    words = [(1000, 1400, "setup"), (5200, 5600, "payoff")]
    if next_word_ms is not None:
        words.append((next_word_ms, next_word_ms + 300, "next"))
    for ordinal, (start, end, word) in enumerate(words):
        database.execute(
            """INSERT INTO transcript_words(id,transcript_id,ordinal,start_ms,end_ms,text,normalized_text)
               VALUES (?,?,?,?,?,?,?)""",
            (f"reaction-word-{ordinal}", "transcript-reaction-tail", ordinal, start, end, word, word),
        )
    database.execute(
        """INSERT INTO clip_candidates(
             id,source_id,profile_id,start_ms,end_ms,original_start_ms,original_end_ms,title,transcript_excerpt,
             overall_score,hook_score,clarity_score,payoff_score,context_score,relevance_score,rationale,status)
           VALUES (?,'source-reaction-tail',?,800,6000,800,6000,'Reaction test','setup payoff',
             80,80,80,80,80,80,'fixture',?)""",
        (CANDIDATE_ID, PROFILE_ID, status),
    )


def write_waveform(path) -> None:
    peaks = [.001] * 100
    for index in range(60, 72):
        peaks[index] = .20
    path.write_text(json.dumps({"sample_rate": 16000, "duration": 10, "peaks": peaks}), encoding="utf-8")


def test_reaction_tail_uses_immediate_waveform_energy_without_writing(tmp_path) -> None:
    media = tmp_path / "source.mp4"
    waveform = tmp_path / "waveform.json"
    media.write_bytes(b"immutable source")
    write_waveform(waveform)
    database = Database(tmp_path / "stanley.db")
    database.migrate()
    seed_candidate(database, media, waveform)
    timeline = TimelineService(database).default_timeline(CANDIDATE_ID)
    service = ReactionTailSuggestionService(database)
    before = {table: database.query_one(f"SELECT COUNT(*) AS count FROM {table}")["count"] for table in (
        "edit_timelines", "timeline_revisions", "review_decisions", "exports", "agent_plans",
    )}

    result = service.suggest(CANDIDATE_ID, timeline)

    assert result["usable"] is True and result["read_only"] is True and result["changed"] is True
    assert result["audible_seconds"] == 1.2
    assert result["proposed_end"] == 7.42
    assert result["extension_seconds"] == 1.42
    assert "laughter" in result["warnings"][0]
    assert {table: database.query_one(f"SELECT COUNT(*) AS count FROM {table}")["count"] for table in before} == before


def test_timed_next_speech_blocks_a_reaction_tail_extension(tmp_path) -> None:
    media = tmp_path / "source.mp4"
    waveform = tmp_path / "waveform.json"
    media.write_bytes(b"immutable source")
    write_waveform(waveform)
    database = Database(tmp_path / "stanley.db")
    database.migrate()
    seed_candidate(database, media, waveform, next_word_ms=6250)
    result = ReactionTailSuggestionService(database).suggest(
        CANDIDATE_ID, TimelineService(database).default_timeline(CANDIDATE_ID),
    )
    assert result["changed"] is False
    assert result["next_speech_seconds"] == .25
    assert "speech" in result["message"].lower()


def test_agent_reaction_tail_preview_then_confirmation_saves_one_reversible_revision(tmp_path) -> None:
    config = AppConfig(
        data_dir=tmp_path / "data",
        database_path=tmp_path / "data" / "stanley.db",
        cache_dir=tmp_path / "data" / "cache",
        output_dir=tmp_path / "data" / "outputs",
        frontend_dist=tmp_path / "dist",
    )
    media = tmp_path / "source.mp4"
    waveform = tmp_path / "waveform.json"
    media.write_bytes(b"immutable source")
    write_waveform(waveform)
    with TestClient(create_app(config)) as client:
        operations = client.app.state.operations
        seed_candidate(operations.db, media, waveform, status="approved")
        preview_response = client.post("/api/agent/command", json={
            "text": "Suggest an audible reaction ending for this clip",
            "profile_id": PROFILE_ID,
            "candidate_id": CANDIDATE_ID,
        })
        assert preview_response.status_code == 200
        preview = preview_response.json()
        assert preview["requires_confirmation"] is True
        assert preview["reaction_tail_suggestion"]["phase"] == "preview"
        assert preview["reaction_tail_suggestion"]["returns_to_review"] is False
        assert operations.db.query_one("SELECT COUNT(*) AS count FROM edit_timelines")["count"] == 0

        applied_response = client.post(f"/api/agent/plans/{preview['plan_id']}/confirm")
        assert applied_response.status_code == 202
        applied = applied_response.json()
        assert applied["reaction_tail_suggestion"]["phase"] == "applied"
        assert applied["reaction_tail_suggestion"]["revision"] == 1
        timeline = json.loads(operations.db.query_one(
            "SELECT data_json FROM edit_timelines WHERE candidate_id=?", (CANDIDATE_ID,),
        )["data_json"])
        assert timeline["clip_start"] == .8
        assert timeline["clip_end"] == 7.42
        assert operations.db.query_one("SELECT status FROM clip_candidates WHERE id=?", (CANDIDATE_ID,))["status"] == "approved"
        assert operations.db.query_one("SELECT COUNT(*) AS count FROM review_decisions")["count"] == 0
        assert operations.db.query_one("SELECT COUNT(*) AS count FROM exports")["count"] == 0
