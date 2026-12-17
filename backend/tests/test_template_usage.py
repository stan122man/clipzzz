from __future__ import annotations

import json

from fastapi.testclient import TestClient

from backend.app.config import AppConfig
from backend.app.main import create_app


def test_template_usage_tracks_effective_stored_references_once_and_is_read_only(tmp_path):
    config = AppConfig(
        data_dir=tmp_path, database_path=tmp_path / "usage.sqlite", cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "outputs", frontend_dist=tmp_path / "dist",
    )
    with TestClient(create_app(config)) as client:
        operations = client.app.state.operations
        active = operations.template_service.list("profile-comedy")[0]
        archived = operations.template_service.duplicate(active["id"], "Archived Look")
        archived = operations.template_service.archive(archived["id"])
        operations.db.execute(
            """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height)
            VALUES ('src-usage','C:/fixture.mp4','fixture.mp4','.mp4',10,'usage-hash',60000,1920,1080)"""
        )
        for candidate_id, status, assigned in (
            ("clip-assigned", "new", active["id"]),
            ("clip-switched", "approved", active["id"]),
            ("clip-legacy", "exported", active["id"]),
            ("clip-unassigned", "rejected", None),
        ):
            operations.db.execute(
                """INSERT INTO clip_candidates(
                id,source_id,profile_id,start_ms,end_ms,original_start_ms,original_end_ms,title,transcript_excerpt,
                overall_score,hook_score,clarity_score,payoff_score,context_score,relevance_score,rationale,status,template_id)
                VALUES (?,?,?,?,?,?,?,?,?,70,70,70,70,70,70,'rules',?,?)""",
                (candidate_id, "src-usage", "profile-comedy", 1000, 5000, 1000, 5000, candidate_id, "words", status, assigned),
            )
        operations.db.execute(
            "INSERT INTO edit_timelines(id,candidate_id,data_json) VALUES ('timeline-switched','clip-switched',?)",
            (json.dumps({"template_id": archived["id"]}),),
        )
        operations.db.execute(
            "INSERT INTO edit_timelines(id,candidate_id,data_json) VALUES ('timeline-legacy','clip-legacy','{}')"
        )
        tables = ("clip_templates", "clip_template_revisions", "clip_candidates", "edit_timelines", "timeline_revisions", "review_decisions", "exports")
        before = {table: operations.db.query_one(f"SELECT COUNT(*) AS count FROM {table}")["count"] for table in tables}

        response = client.get("/api/profiles/profile-comedy/template-usage")
        assert response.status_code == 200
        body = response.json()
        assert body["read_only"] is True
        assert body["totals"] == {
            "candidate_count": 4, "assigned_only_count": 2, "saved_timeline_count": 2,
            "unassigned_count": 1, "unknown_reference_count": 0,
        }
        usage = {item["template_id"]: item for item in body["templates"]}
        assert usage[active["id"]]["effective_clip_count"] == 2
        assert usage[active["id"]]["assigned_only_count"] == 1
        assert usage[active["id"]]["saved_timeline_count"] == 1
        assert usage[active["id"]]["status_counts"]["new"] == 1
        assert usage[active["id"]]["status_counts"]["exported"] == 1
        assert usage[archived["id"]]["archived"] is True
        assert usage[archived["id"]]["effective_clip_count"] == 1
        assert usage[archived["id"]]["status_counts"]["approved"] == 1

        filtered = client.get(
            "/api/profiles/profile-comedy/template-usage",
            params={"template_id": archived["id"]},
        )
        assert filtered.status_code == 200
        assert [item["template_id"] for item in filtered.json()["templates"]] == [archived["id"]]
        wrong_page = client.get(
            "/api/profiles/profile-stories/template-usage", params={"template_id": active["id"]},
        )
        assert wrong_page.status_code == 400
        agent = operations.interpret_agent_command(
            "How many clips use the selected template?", False, [],
            "profile-comedy", template_id=active["id"],
        )
        assert agent["requires_confirmation"] is False
        assert agent["template_usage"]["read_only"] is True
        assert [item["template_id"] for item in agent["template_usage"]["templates"]] == [active["id"]]
        assert "2 clips currently reference" in agent["message"]
        all_usage = operations.interpret_agent_command(
            "Which clip templates are in use on this page?", False, [], "profile-comedy",
        )
        assert len(all_usage["template_usage"]["templates"]) >= 2
        assert all_usage["requires_confirmation"] is False
        after = {table: operations.db.query_one(f"SELECT COUNT(*) AS count FROM {table}")["count"] for table in tables}
        assert after == before
