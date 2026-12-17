from __future__ import annotations

from fastapi.testclient import TestClient

from backend.app.config import AppConfig
from backend.app.main import create_app
from backend.app.services.operations import StudioOperations


TRANSCRIPT = (
    "the strange thing about this story is that everyone believed the confident volunteer "
    "until the final question exposed the whole ridiculous plan and the room started laughing"
)


def config(tmp_path, name: str = "prior-use.sqlite") -> AppConfig:
    return AppConfig(
        data_dir=tmp_path,
        database_path=tmp_path / name,
        cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "outputs",
        frontend_dist=tmp_path / "dist",
    )


def seed(operations: StudioOperations) -> None:
    for source_id in ("source-new", "source-used", "source-same"):
        operations.db.execute(
            """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (source_id, f"C:/{source_id}.mp4", f"{source_id}.mp4", ".mp4", 100, f"hash-{source_id}", 60000, 1920, 1080),
        )
    candidates = (
        ("clip-new", "source-new", "New suggestion", TRANSCRIPT, "new"),
        ("clip-used", "source-used", "Earlier approved clip", f"intro words {TRANSCRIPT} closing words", "approved"),
        ("clip-same-source", "source-new", "Same source alternative", TRANSCRIPT, "approved"),
        ("clip-undecided", "source-same", "Undecided repeat", TRANSCRIPT, "new"),
    )
    for candidate_id, source_id, title, transcript, status in candidates:
        operations.db.execute(
            """INSERT INTO clip_candidates(
               id,source_id,profile_id,start_ms,end_ms,original_start_ms,original_end_ms,title,transcript_excerpt,
               overall_score,hook_score,clarity_score,payoff_score,context_score,relevance_score,rationale,warnings_json,status)
               VALUES (?,?, 'profile-comedy',0,30000,0,30000,?,?,80,80,80,80,80,80,'Evidence','[]',?)""",
            (candidate_id, source_id, title, transcript, status),
        )


def counts(operations: StudioOperations) -> dict[str, int]:
    return {
        table: operations.db.query_one(f"SELECT COUNT(*) AS count FROM {table}")["count"]
        for table in ("sources", "clip_candidates", "review_decisions", "edit_timelines", "exports", "agent_plans")
    }


def test_candidate_list_preloads_card_relations_without_per_card_queries(tmp_path, monkeypatch):
    operations = StudioOperations(config(tmp_path))
    seed(operations)
    rows = operations.db.query_all("SELECT * FROM clip_candidates")
    expected = {row["id"]: operations._candidate(row) for row in rows}
    statements = []
    query_one, query_all = operations.db.query_one, operations.db.query_all

    def one(sql, params=()):
        statements.append(sql)
        return query_one(sql, params)

    def all_rows(sql, params=()):
        statements.append(sql)
        return query_all(sql, params)

    monkeypatch.setattr(operations.db, "query_one", one)
    monkeypatch.setattr(operations.db, "query_all", all_rows)
    actual = operations.list_candidates()
    # cards + template names + running framing passes + prior-use references:
    # a fixed number, never one per card.
    assert len(statements) == 4
    for item in actual:
        assert {key: item[key] for key in expected[item["id"]]} == expected[item["id"]]


def test_prior_use_is_conservative_cross_source_read_only_evidence(tmp_path) -> None:
    operations = StudioOperations(config(tmp_path))
    seed(operations)
    before = counts(operations)

    report = operations.candidate_prior_use("clip-new")

    assert report["read_only"] is True
    assert report["automatic_decision"] is False
    assert report["threshold_percent"] == 72
    assert [item["candidate_id"] for item in report["matches"]] == ["clip-used"]
    assert report["matches"][0]["match_basis"] == "approved"
    assert report["matches"][0]["similarity"] >= 72
    queue_item = next(item for item in operations.list_candidates(profile_id="profile-comedy") if item["id"] == "clip-new")
    assert queue_item["prior_use_count"] == 1
    assert queue_item["prior_use_matches"][0]["source_name"] == "source-used.mp4"
    assert counts(operations) == before


def test_prior_use_http_and_typed_agent_share_the_same_read_only_report(tmp_path) -> None:
    with TestClient(create_app(config(tmp_path, "prior-use-api.sqlite"))) as client:
        operations = client.app.state.operations
        seed(operations)
        before = counts(operations)

        response = client.get("/api/candidates/clip-new/prior-use")
        assert response.status_code == 200
        assert response.json()["matches"][0]["candidate_id"] == "clip-used"
        agent = client.post("/api/agent/command", json={
            "text": "Have I used this clip before?",
            "profile_id": "profile-comedy",
            "candidate_id": "clip-new",
            "use_ollama": True,
        })
        assert agent.status_code == 200
        assert agent.json()["prior_use"] == response.json()
        assert agent.json()["requires_confirmation"] is False
        assert counts(operations) == before
