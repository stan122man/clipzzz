from __future__ import annotations

import json
import hashlib
import sys

from fastapi.testclient import TestClient

from backend.app.config import AppConfig
from backend.app.main import create_app
from backend.app.services.operations import StudioOperations


PROFILE_ID = "profile-comedy"


def config(tmp_path, name: str = "approved-exports.sqlite") -> AppConfig:
    return AppConfig(
        data_dir=tmp_path,
        database_path=tmp_path / name,
        cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "outputs",
        frontend_dist=tmp_path / "dist",
        ffmpeg_path=sys.executable,
    )


def seed_candidate(
    operations: StudioOperations,
    tmp_path,
    candidate_id: str,
    template_id: str = "template-comic-clean-pop",
    *,
    approved: bool = True,
    save_timeline: bool = True,
) -> None:
    source_path = tmp_path / f"{candidate_id}.mp4"
    source_path.write_bytes(f"authorised fixture for {candidate_id}".encode())
    stat = source_path.stat()
    source_id = f"source-{candidate_id}"
    operations.db.execute(
        """INSERT INTO sources(
           id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height,metadata_json)
           VALUES (?,?,?,?,?,?,?,?,?,?)""",
        (
            source_id, str(source_path), source_path.name, ".mp4", stat.st_size,
            hashlib.sha256(source_path.read_bytes()).hexdigest(),
            60000, 1920, 1080,
            json.dumps({"source_safety": {"after": {"modified_ns": stat.st_mtime_ns}}}),
        ),
    )
    template = operations.template_service.get(template_id)
    operations.db.execute(
        """INSERT INTO clip_candidates(
           id,source_id,profile_id,start_ms,end_ms,original_start_ms,original_end_ms,title,transcript_excerpt,
           overall_score,hook_score,clarity_score,payoff_score,context_score,relevance_score,rationale,warnings_json,
           template_id,template_snapshot_json)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            candidate_id, source_id, PROFILE_ID, 0, 30000, 0, 30000,
            f"Clip {candidate_id}", "fixture words", 80, 80, 80, 80, 80, 80, "rules", "[]",
            template_id, json.dumps(template),
        ),
    )
    if save_timeline:
        operations.timeline_service.get_or_create(candidate_id)
    if approved:
        operations.review_candidate(candidate_id, "approved", actor="human_ui", reason="Ready")
        if not save_timeline:
            # Simulate a damaged/legacy approval row: the batch exporter must
            # refuse to create a timeline as a hidden confirmation side effect.
            operations.db.execute("DELETE FROM edit_timelines WHERE candidate_id=?", (candidate_id,))


def protected_counts(operations: StudioOperations) -> dict[str, int]:
    return {
        table: operations.db.query_one(f"SELECT COUNT(*) AS count FROM {table}")["count"]
        for table in (
            "clip_candidates", "edit_timelines", "timeline_revisions", "review_decisions",
            "clip_templates", "exports", "processing_jobs",
        )
    }


def test_preview_is_read_only_scoped_and_confirmation_queues_only_exact_approved_clips(tmp_path):
    operations = StudioOperations(config(tmp_path))
    alternate = operations.template_service.duplicate(
        "template-comic-clean-pop", "Comic Quiet Alternate",
    )
    seed_candidate(operations, tmp_path, "clip-ready-one")
    seed_candidate(operations, tmp_path, "clip-ready-two", alternate["id"])
    seed_candidate(operations, tmp_path, "clip-not-approved", approved=False)
    seed_candidate(operations, tmp_path, "clip-unsaved", save_timeline=False)
    before = protected_counts(operations)

    preview = operations.preview_approved_exports(PROFILE_ID)
    assert preview["read_only"] is True
    assert preview["requires_confirmation"] is True
    assert preview["counts"] == {
        "approved": 3, "ready": 2, "already_queued": 0,
        "already_exported": 0, "blocked": 1, "attention": 3,
    }
    assert {item["candidate_id"] for item in preview["items"] if item["state"] == "ready"} == {
        "clip-ready-one", "clip-ready-two",
    }
    unsaved = next(item for item in preview["items"] if item["candidate_id"] == "clip-unsaved")
    assert unsaved["state"] == "blocked"
    assert "open and save" in unsaved["blocked_reasons"][0].lower()
    assert protected_counts(operations) == before

    alternate_preview = operations.preview_approved_exports(PROFILE_ID, alternate["id"])
    assert alternate_preview["counts"]["approved"] == 1
    assert [item["candidate_id"] for item in alternate_preview["items"]] == ["clip-ready-two"]
    assert protected_counts(operations) == before

    try:
        operations.confirm_approved_exports(PROFILE_ID, "0" * 64)
        raise AssertionError("stale confirmation should fail")
    except RuntimeError as exc:
        assert "stale" in str(exc).lower()
    assert protected_counts(operations) == before

    operations.jobs.submit_export = lambda export_id, job_id: None
    result = operations.confirm_approved_exports(PROFILE_ID, preview["fingerprint"])
    assert result["requested_count"] == 2
    assert result["queued_count"] == 2
    assert result["failed_count"] == 0
    assert result["publishing_enabled"] is False
    assert {item["candidate_id"] for item in result["queued"]} == {"clip-ready-one", "clip-ready-two"}
    assert operations.db.query_one("SELECT status FROM clip_candidates WHERE id='clip-ready-one'")["status"] == "approved"
    assert operations.db.query_one("SELECT COUNT(*) AS count FROM exports WHERE is_draft=0")["count"] == 2
    assert operations.db.query_one("SELECT COUNT(*) AS count FROM exports WHERE is_draft=1")["count"] == 0
    assert protected_counts(operations)["timeline_revisions"] == before["timeline_revisions"]
    assert protected_counts(operations)["review_decisions"] == before["review_decisions"]
    assert protected_counts(operations)["clip_templates"] == before["clip_templates"]

    after = operations.preview_approved_exports(PROFILE_ID)
    assert after["counts"]["ready"] == 0
    assert after["counts"]["already_queued"] == 2

    completed = operations.db.query_one(
        "SELECT * FROM exports WHERE candidate_id='clip-ready-one'"
    )
    operations.db.execute("UPDATE exports SET status='completed' WHERE id=?", (completed["id"],))
    operations.db.execute(
        """INSERT INTO exports(id,candidate_id,timeline_revision,status,is_draft,output_path,settings_json)
           VALUES ('export-later-failure','clip-ready-one',?,'failed',0,?,'{}')""",
        (completed["timeline_revision"], str(tmp_path / "failed-retry.mp4")),
    )
    prioritised = operations.preview_approved_exports(PROFILE_ID)
    first = next(item for item in prioritised["items"] if item["candidate_id"] == "clip-ready-one")
    assert first["state"] == "exported"
    assert first["current_export_id"] == completed["id"]


def test_late_approval_invalidates_the_whole_reviewed_scope(tmp_path):
    operations = StudioOperations(config(tmp_path, "late.sqlite"))
    seed_candidate(operations, tmp_path, "clip-first")
    preview = operations.preview_approved_exports(PROFILE_ID)
    seed_candidate(operations, tmp_path, "clip-late")
    before_exports = operations.db.query_one("SELECT COUNT(*) AS count FROM exports")["count"]

    try:
        operations.confirm_approved_exports(PROFILE_ID, preview["fingerprint"])
        raise AssertionError("late approval should invalidate confirmation")
    except RuntimeError as exc:
        assert "stale" in str(exc).lower()
    assert operations.db.query_one("SELECT COUNT(*) AS count FROM exports")["count"] == before_exports


def test_approved_export_http_flow_requires_the_matching_preview(tmp_path):
    with TestClient(create_app(config(tmp_path, "api.sqlite"))) as client:
        operations = client.app.state.operations
        operations.jobs.submit_export = lambda export_id, job_id: None
        seed_candidate(operations, tmp_path, "clip-http")
        before = protected_counts(operations)

        preview = client.get(f"/api/profiles/{PROFILE_ID}/approved-export-preview")
        assert preview.status_code == 200
        assert preview.json()["counts"]["ready"] == 1
        assert protected_counts(operations) == before
        assert client.post(
            f"/api/profiles/{PROFILE_ID}/approved-exports",
            json={"fingerprint": "0" * 64},
        ).status_code == 400
        queued = client.post(
            f"/api/profiles/{PROFILE_ID}/approved-exports",
            json={"fingerprint": preview.json()["fingerprint"]},
        )
        assert queued.status_code == 202
        assert queued.json()["queued_count"] == 1
        assert client.get(
            f"/api/profiles/{PROFILE_ID}/approved-export-preview",
            params={"template_id": "template-stories-gold-fade"},
        ).status_code == 400
