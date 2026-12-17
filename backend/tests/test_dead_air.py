from __future__ import annotations

import hashlib
import json

from fastapi.testclient import TestClient

from backend.app.config import AppConfig
from backend.app.db import Database
from backend.app.main import create_app
from backend.app.services.dead_air import DeadAirSuggestionError, DeadAirSuggestionService
from backend.app.services.timelines import TimelineService


PROFILE_ID = "profile-comedy"
CANDIDATE_ID = "clip-dead-air"


def seed_candidate(database: Database, media_path, waveform_path, *, status: str = "new") -> None:
    digest = hashlib.sha256(media_path.read_bytes()).hexdigest()
    database.execute(
        """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height,waveform_path)
           VALUES ('source-dead-air',?,?,?,?,?,10000,1920,1080,?)""",
        (str(media_path), media_path.name, media_path.suffix, media_path.stat().st_size, digest, str(waveform_path)),
    )
    database.execute(
        "INSERT INTO transcripts(id,source_id,engine,text) VALUES ('transcript-dead-air','source-dead-air','fixture','one two three four')",
    )
    words = [(1000, 1400, "one"), (2400, 2800, "two"), (4000, 4400, "three"), (4800, 5200, "four")]
    for ordinal, (start, end, word) in enumerate(words):
        database.execute(
            """INSERT INTO transcript_words(id,transcript_id,ordinal,start_ms,end_ms,text,normalized_text)
               VALUES (?,?,?,?,?,?,?)""",
            (f"word-{ordinal}", "transcript-dead-air", ordinal, start, end, word, word),
        )
    database.execute(
        """INSERT INTO clip_candidates(
             id,source_id,profile_id,start_ms,end_ms,original_start_ms,original_end_ms,title,transcript_excerpt,
             overall_score,hook_score,clarity_score,payoff_score,context_score,relevance_score,rationale,status)
           VALUES (?,'source-dead-air',?,800,6000,800,6000,'Dead air test','one two three four',
             80,80,80,80,80,80,'fixture',?)""",
        (CANDIDATE_ID, PROFILE_ID, status),
    )


def write_waveform(path) -> None:
    peaks = [.2] * 100
    for index in range(15, 23):
        peaks[index] = .001
    path.write_text(json.dumps({"sample_rate": 16000, "duration": 10, "peaks": peaks}), encoding="utf-8")


def test_dead_air_analysis_uses_both_word_gaps_and_low_waveform_energy_without_writes(tmp_path) -> None:
    media = tmp_path / "source.mp4"
    waveform = tmp_path / "waveform.json"
    media.write_bytes(b"immutable source")
    write_waveform(waveform)
    database = Database(tmp_path / "stanley.db")
    database.migrate()
    seed_candidate(database, media, waveform)
    timeline = TimelineService(database).default_timeline(CANDIDATE_ID)
    service = DeadAirSuggestionService(database)
    before = {table: database.query_one(f"SELECT COUNT(*) AS count FROM {table}")["count"] for table in (
        "edit_timelines", "timeline_revisions", "review_decisions", "exports", "agent_plans",
    )}

    result = service.suggest(CANDIDATE_ID, timeline)

    assert result["usable"] is True and result["read_only"] is True and result["changed"] is True
    assert result["examined_gap_count"] == 2
    assert result["audible_gap_count"] == 1
    assert result["new_cut_count"] == 1
    assert result["new_cuts"] == [{"id": "cut-auto-1-1540", "start": 1.54, "end": 2.26, "source": "agent"}]
    assert result["removed_seconds"] == .72
    assert any("audible reactions" in warning for warning in result["warnings"])
    after = {table: database.query_one(f"SELECT COUNT(*) AS count FROM {table}")["count"] for table in before}
    assert after == before

    service.verify_waveform_fingerprint(CANDIDATE_ID, result["waveform_fingerprint"])
    waveform.write_text(waveform.read_text(encoding="utf-8") + " ", encoding="utf-8")
    try:
        service.verify_waveform_fingerprint(CANDIDATE_ID, result["waveform_fingerprint"])
        assert False, "changed waveform should make the preview stale"
    except DeadAirSuggestionError as exc:
        assert "changed after analysis" in str(exc)


def test_exact_agent_dead_air_command_previews_then_saves_one_reversible_revision(tmp_path) -> None:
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
            "text": "Remove dead air from this clip",
            "profile_id": PROFILE_ID,
            "candidate_id": CANDIDATE_ID,
        })
        assert preview_response.status_code == 200
        preview = preview_response.json()
        assert preview["requires_confirmation"] is True
        assert preview["dead_air_suggestion"]["phase"] == "preview"
        assert preview["dead_air_suggestion"]["returns_to_review"] is False
        assert operations.db.query_one("SELECT COUNT(*) AS count FROM edit_timelines")["count"] == 0

        applied_response = client.post(f"/api/agent/plans/{preview['plan_id']}/confirm")
        assert applied_response.status_code == 202
        applied = applied_response.json()
        assert applied["dead_air_suggestion"]["phase"] == "applied"
        assert applied["dead_air_suggestion"]["revision"] == 1
        timeline = json.loads(operations.db.query_one(
            "SELECT data_json FROM edit_timelines WHERE candidate_id=?", (CANDIDATE_ID,),
        )["data_json"])
        assert timeline["keep_pauses"] is False
        assert timeline["cuts"] == [{"id": "cut-auto-1-1540", "start": 1.54, "end": 2.26, "source": "agent"}]
        revision = operations.db.query_one(
            """SELECT author,reason FROM timeline_revisions r JOIN edit_timelines t ON t.id=r.timeline_id
               WHERE t.candidate_id=?""", (CANDIDATE_ID,),
        )
        assert revision["author"] == "agent" and "dead-air suggestion" in revision["reason"]
        assert operations.db.query_one("SELECT status FROM clip_candidates WHERE id=?", (CANDIDATE_ID,))["status"] == "approved"
        assert operations.db.query_one("SELECT COUNT(*) AS count FROM review_decisions")["count"] == 0
        assert operations.db.query_one("SELECT COUNT(*) AS count FROM exports")["count"] == 0


def test_dead_air_confirmation_refuses_changed_waveform(tmp_path) -> None:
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
        seed_candidate(operations.db, media, waveform)
        preview = client.post(
            f"/api/candidates/{CANDIDATE_ID}/dead-air-suggestion/preview", json={"profile_id": PROFILE_ID},
        ).json()
        waveform.write_text(waveform.read_text(encoding="utf-8") + " ", encoding="utf-8")

        refused = client.post(f"/api/agent/plans/{preview['plan_id']}/confirm")
        assert refused.status_code == 400
        assert "waveform changed after analysis" in refused.json()["detail"]
        assert operations.db.query_one("SELECT COUNT(*) AS count FROM edit_timelines")["count"] == 0
