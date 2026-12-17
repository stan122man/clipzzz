from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from backend.app.config import AppConfig
from backend.app.main import create_app
from backend.app.services.operations import StudioOperations


def config(tmp_path, name: str = "export-readiness.sqlite") -> AppConfig:
    return AppConfig(
        data_dir=tmp_path,
        database_path=tmp_path / name,
        cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "outputs",
        frontend_dist=tmp_path / "dist",
    )


def seed_candidate(operations: StudioOperations, tmp_path, candidate_id: str = "clip-ready") -> str:
    source_path = tmp_path / f"{candidate_id}.mp4"
    source_path.write_bytes(b"authorised local fixture")
    stat = source_path.stat()
    source_id = f"source-{candidate_id}"
    operations.db.execute(
        """INSERT INTO sources(
           id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height,metadata_json)
           VALUES (?,?,?,?,?,?,?,?,?,?)""",
        (
            source_id, str(source_path), source_path.name, ".mp4", stat.st_size, "a" * 64,
            60000, 1920, 1080,
            json.dumps({"source_safety": {"after": {"modified_ns": stat.st_mtime_ns}}}),
        ),
    )
    template = operations.template_service.get("template-comic-clean-pop")
    operations.db.execute(
        """INSERT INTO clip_candidates(
           id,source_id,profile_id,start_ms,end_ms,original_start_ms,original_end_ms,title,transcript_excerpt,
           overall_score,hook_score,clarity_score,payoff_score,context_score,relevance_score,rationale,warnings_json,
           template_id,template_snapshot_json)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            candidate_id, source_id, "profile-comedy", 0, 30000, 0, 30000,
            "A ready clip", "fixture words", 80, 80, 80, 80, 80, 80, "rules", "[]",
            template["id"], json.dumps(template),
        ),
    )
    return str(source_path)


def table_counts(operations: StudioOperations) -> dict[str, int]:
    tables = (
        "clip_candidates", "edit_timelines", "timeline_revisions", "review_decisions",
        "exports", "processing_jobs", "agent_plans", "clip_templates",
    )
    return {table: operations.db.query_one(f"SELECT COUNT(*) AS count FROM {table}")["count"] for table in tables}


def test_export_preflight_is_read_only_and_needs_no_approval(tmp_path):
    operations = StudioOperations(config(tmp_path))
    seed_candidate(operations, tmp_path)
    before = table_counts(operations)

    readiness = operations.candidate_export_readiness("clip-ready")
    assert readiness["read_only"] is True
    assert readiness["draft_ready"] is True
    assert readiness["final_ready"] is True
    assert readiness["blocked_count"] == 0
    assert {check["key"] for check in readiness["checks"]} == {
        "source", "timeline", "output", "captions", "template", "renderer", "export",
    }
    assert next(check for check in readiness["checks"] if check["key"] == "source")["status"] == "ready"
    assert next(check for check in readiness["checks"] if check["key"] == "timeline")["status"] == "attention"
    export_check = next(check for check in readiness["checks"] if check["key"] == "export")
    assert export_check["status"] == "ready"
    assert "No approval step is required" in export_check["detail"]
    assert operations.db.query_one("SELECT id FROM edit_timelines WHERE candidate_id='clip-ready'") is None

    agent = operations.interpret_agent_command(
        "Check export readiness for this clip", False, [], "profile-comedy", "clip-ready",
    )
    assert agent["requires_confirmation"] is False
    assert agent["export_readiness"]["draft_ready"] is True
    assert "plan_id" not in agent
    assert table_counts(operations) == before

    # Readiness and final export do not mutate the legacy candidate status.
    assert operations.db.query_one("SELECT status FROM clip_candidates WHERE id='clip-ready'")["status"] == "new"


def test_export_preflight_blocks_a_changed_original_without_hashing_or_writing(tmp_path):
    operations = StudioOperations(config(tmp_path, "changed.sqlite"))
    source_path = seed_candidate(operations, tmp_path, "clip-changed")
    before = table_counts(operations)
    with open(source_path, "ab") as stream:
        stream.write(b"changed")

    readiness = operations.candidate_export_readiness("clip-changed")
    assert readiness["draft_ready"] is False
    assert readiness["final_ready"] is False
    assert readiness["blocked_count"] == 1
    source_check = next(check for check in readiness["checks"] if check["key"] == "source")
    assert source_check["status"] == "blocked"
    assert "size changed" in source_check["detail"].lower()
    assert table_counts(operations) == before


def test_export_preflight_http_surface_is_read_only(tmp_path):
    with TestClient(create_app(config(tmp_path, "api.sqlite"))) as client:
        operations = client.app.state.operations
        seed_candidate(operations, tmp_path, "clip-api-ready")
        before = table_counts(operations)

        response = client.get("/api/candidates/clip-api-ready/export-readiness")
        assert response.status_code == 200
        assert response.json()["candidate_id"] == "clip-api-ready"
        assert response.json()["draft_ready"] is True
        assert response.json()["read_only"] is True
        assert client.get("/api/candidates/missing/export-readiness").status_code == 400
        assert table_counts(operations) == before


def test_caption_only_finished_clip_can_export_directly(tmp_path):
    operations = StudioOperations(config(tmp_path, "caption-only-export.sqlite"))
    seed_candidate(operations, tmp_path, "clip-caption-only")
    snapshot = json.loads(operations.db.query_one(
        "SELECT template_snapshot_json FROM clip_candidates WHERE id='clip-caption-only'"
    )["template_snapshot_json"])
    normal_snapshot = json.loads(json.dumps(snapshot))
    snapshot["config"] = {
        "caption_only": True,
        "captions": snapshot["config"].get("captions", {}),
        "export": snapshot["config"].get("export", {}),
    }
    operations.db.execute(
        "UPDATE clip_candidates SET template_snapshot_json=?,status='reviewing' WHERE id='clip-caption-only'",
        (json.dumps(snapshot),),
    )
    operations.timeline_service.get_or_create("clip-caption-only")

    readiness = operations.candidate_export_readiness("clip-caption-only")
    assert readiness["final_ready"] is True
    export_check = next(check for check in readiness["checks"] if check["key"] == "export")
    assert export_check["label"] == "Final export" and export_check["status"] == "ready"
    record, _job_id = operations.export_service.create_export_record("clip-caption-only", "human_ui", False, {})
    assert record["is_draft"] == 0

    operations.db.execute(
        "UPDATE clip_candidates SET template_snapshot_json=? WHERE id='clip-caption-only'",
        (json.dumps(normal_snapshot),),
    )
    regular_record, _regular_job_id = operations.export_service.create_export_record(
        "clip-caption-only", "human_ui", False, {},
    )
    assert regular_record["is_draft"] == 0


def test_auto_reframed_finished_clip_can_export_directly(tmp_path):
    operations = StudioOperations(config(tmp_path, "auto-reframe-export.sqlite"))
    seed_candidate(operations, tmp_path, "clip-auto-reframe")
    snapshot = json.loads(operations.db.query_one(
        "SELECT template_snapshot_json FROM clip_candidates WHERE id='clip-auto-reframe'"
    )["template_snapshot_json"])
    snapshot["config"] = {
        "auto_reframe": True,
        "captions": snapshot["config"].get("captions", {}),
        "export": snapshot["config"].get("export", {}),
        "output": {"format": "portrait_9_16", "width": 1080, "height": 1920, "fps": 30},
        "layout": {"mode": "center", "x": .5, "y": .5, "zoom": 1},
    }
    operations.db.execute(
        "UPDATE clip_candidates SET template_snapshot_json=?,status='reviewing' WHERE id='clip-auto-reframe'",
        (json.dumps(snapshot),),
    )
    operations.timeline_service.get_or_create("clip-auto-reframe")

    readiness = operations.candidate_export_readiness("clip-auto-reframe")
    assert readiness["final_ready"] is True
    export_check = next(check for check in readiness["checks"] if check["key"] == "export")
    assert export_check["label"] == "Final export" and export_check["status"] == "ready"
    record, _job_id = operations.export_service.create_export_record("clip-auto-reframe", "human_ui", False, {})
    assert record["is_draft"] == 0


def test_export_folders_are_discovered_live_and_selected_safely(tmp_path):
    app_config = config(tmp_path, "export-folders.sqlite")
    for name in ("field notes", "interviews", "studio team", "travel"):
        (app_config.output_dir / name).mkdir(parents=True, exist_ok=True)

    with TestClient(create_app(app_config)) as client:
        operations = client.app.state.operations
        seed_candidate(operations, tmp_path, "clip-folder-choice")
        operations.timeline_service.get_or_create("clip-folder-choice")
        operations.db.execute("UPDATE clip_candidates SET status='approved' WHERE id='clip-folder-choice'")
        operations.jobs.submit_export = lambda export_id, job_id: None

        first = client.get("/api/export-destinations")
        assert first.status_code == 200
        assert first.json()["root"] == str(app_config.output_dir.resolve())
        assert [item["name"] for item in first.json()["destinations"]] == [
            "field notes", "interviews", "studio team", "travel",
        ]

        (app_config.output_dir / "new show").mkdir()
        refreshed = client.get("/api/export-destinations")
        assert [item["name"] for item in refreshed.json()["destinations"]] == [
            "field notes", "interviews", "new show", "studio team", "travel",
        ]

        queued = client.post(
            "/api/candidates/clip-folder-choice/export",
            json={"destination": "interviews"},
        )
        assert queued.status_code == 202
        assert (app_config.output_dir / "interviews") == Path(queued.json()["export"]["output_path"]).parent

        unsafe = client.post(
            "/api/candidates/clip-folder-choice/export",
            json={"destination": "../outside"},
        )
        assert unsafe.status_code == 400
