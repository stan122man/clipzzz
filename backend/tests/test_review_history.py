from __future__ import annotations

from fastapi.testclient import TestClient

from backend.app.config import AppConfig
from backend.app.main import create_app
from backend.app.services.operations import StudioOperations


def config(tmp_path, name: str = "review-history.sqlite") -> AppConfig:
    return AppConfig(
        data_dir=tmp_path,
        database_path=tmp_path / name,
        cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "outputs",
        frontend_dist=tmp_path / "dist",
    )


def seed_candidate(operations: StudioOperations, candidate_id: str = "clip-review", profile_id: str = "profile-comedy") -> None:
    source_id = f"source-{candidate_id}"
    operations.db.execute(
        """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height)
           VALUES (?,?,?,?,?,?,?,?,?)""",
        (source_id, f"C:/{candidate_id}.mp4", f"{candidate_id}.mp4", ".mp4", 100, f"hash-{candidate_id}", 60000, 1920, 1080),
    )
    operations.db.execute(
        """INSERT INTO clip_candidates(
           id,source_id,profile_id,start_ms,end_ms,original_start_ms,original_end_ms,title,transcript_excerpt,
           overall_score,hook_score,clarity_score,payoff_score,context_score,relevance_score,rationale,warnings_json)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (candidate_id, source_id, profile_id, 0, 30000, 0, 30000, "A rejected section", "A complete excerpt", 72, 70, 74, 68, 71, 77, "Stored deterministic score", "[]"),
    )


def table_counts(operations: StudioOperations) -> dict[str, int]:
    return {
        table: operations.db.query_one(f"SELECT COUNT(*) AS count FROM {table}")["count"]
        for table in (
            "sources", "clip_candidates", "edit_timelines", "timeline_revisions", "review_decisions",
            "exports", "processing_jobs", "clip_templates", "clip_template_revisions", "agent_plans",
        )
    }


def test_review_history_recalls_exact_human_reason_without_any_write(tmp_path):
    operations = StudioOperations(config(tmp_path))
    seed_candidate(operations)
    operations.review_candidate("clip-review", "reviewing", actor="human_ui", reason="Opened for review", time_spent_ms=1000)
    operations.review_candidate("clip-review", "rejected", actor="human_ui", reason="Missing context", time_spent_ms=9400)
    before = table_counts(operations)

    history = operations.candidate_review_history("clip-review")
    assert history["read_only"] is True
    assert history["human_approval_required"] is True
    assert history["decision_count"] == 2
    assert history["current_status"] == "rejected"
    assert history["latest_decision"] == {
        "id": history["latest_decision"]["id"],
        "actor": "human_ui",
        "decision": "rejected",
        "reason": "Missing context",
        "time_spent_ms": 9400,
        "created_at": history["latest_decision"]["created_at"],
    }
    assert history["decisions"][1]["decision"] == "reviewing"
    assert "Missing context" in history["message"]
    assert table_counts(operations) == before

    agent = operations.interpret_agent_command(
        "Why did I reject this clip?", False, [], "profile-comedy", "clip-review"
    )
    assert agent["requires_confirmation"] is False
    assert agent["review_history"]["latest_decision"]["reason"] == "Missing context"
    assert "plan_id" not in agent
    assert table_counts(operations) == before


def test_review_history_handles_missing_decision_and_enforces_agent_page_scope(tmp_path):
    operations = StudioOperations(config(tmp_path))
    seed_candidate(operations)
    before = table_counts(operations)
    history = operations.candidate_review_history("clip-review")
    assert history["latest_decision"] is None
    assert history["decisions"] == []
    assert "no recorded review decision" in history["message"]

    wrong_page = operations.interpret_agent_command(
        "Explain the rejection reason", False, [], "profile-stories", "clip-review"
    )
    assert wrong_page["requires_confirmation"] is False
    assert "review_history" not in wrong_page
    assert "not available" in wrong_page["message"]
    missing_clip = operations.interpret_agent_command(
        "Why was this rejected?", False, [], "profile-comedy"
    )
    assert "Open a clip first" in missing_clip["message"]
    assert table_counts(operations) == before


def test_review_history_http_route_is_read_only(tmp_path):
    with TestClient(create_app(config(tmp_path, "review-history-api.sqlite"))) as client:
        operations = client.app.state.operations
        seed_candidate(operations, "clip-review-api")
        operations.review_candidate(
            "clip-review-api", "rejected", actor="human_ui", reason="No payoff", time_spent_ms=4200
        )
        before = table_counts(operations)
        response = client.get("/api/candidates/clip-review-api/review-history")
        assert response.status_code == 200
        body = response.json()
        assert body["candidate_id"] == "clip-review-api"
        assert body["latest_decision"]["reason"] == "No payoff"
        assert body["latest_decision"]["time_spent_ms"] == 4200
        assert body["read_only"] is True
        assert client.get("/api/candidates/missing/review-history").status_code == 400
        assert table_counts(operations) == before
