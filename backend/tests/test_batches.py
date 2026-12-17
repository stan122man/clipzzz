from __future__ import annotations

import json
from uuid import uuid4

import pytest

from backend.app.db import Database
from backend.app.services.batches import BatchError, BatchService
from backend.app.services.notifications import NotificationService


class FakeJobs:
    def __init__(self, db: Database) -> None:
        self.db = db

    def create_processing_job(self, source_id: str, profile_id: str, target_stage: str = "candidates") -> dict:
        job_id = f"job-{uuid4().hex}"
        self.db.execute(
            "INSERT INTO processing_jobs(id,source_id,kind,status,payload_json) VALUES (?,?,'process_source','queued',?)",
            (job_id, source_id, json.dumps({"profile_id": profile_id, "target_stage": target_stage})),
        )
        return self.db.query_one("SELECT * FROM processing_jobs WHERE id=?", (job_id,))

    def cancel(self, job_id: str) -> dict:
        self.db.execute("UPDATE processing_jobs SET status='cancelled', progress=0 WHERE id=?", (job_id,))
        return self.db.query_one("SELECT * FROM processing_jobs WHERE id=?", (job_id,))

    def retry(self, job_id: str) -> dict:
        self.db.execute("UPDATE processing_jobs SET status='queued', progress=0, error=NULL WHERE id=?", (job_id,))
        return self.db.query_one("SELECT * FROM processing_jobs WHERE id=?", (job_id,))

    def pause(self, job_id: str) -> dict:
        self.db.execute("UPDATE processing_jobs SET pause_requested=1, status='queued', stage='Paused' WHERE id=?", (job_id,))
        return self.db.query_one("SELECT * FROM processing_jobs WHERE id=?", (job_id,))

    def resume(self, job_id: str) -> dict:
        self.db.execute("UPDATE processing_jobs SET pause_requested=0, status='queued', stage='resuming' WHERE id=?", (job_id,))
        return self.db.query_one("SELECT * FROM processing_jobs WHERE id=?", (job_id,))


def seeded_service(tmp_path) -> tuple[Database, BatchService, list[str]]:
    db = Database(tmp_path / "batches.sqlite")
    db.migrate()
    source_ids = ["src-one", "src-two"]
    for index, source_id in enumerate(source_ids):
        db.execute(
            """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (source_id, f"C:/fixture-{index}.mp4", f"fixture-{index}.mp4", ".mp4", 1_000_000, f"hash-{index}", 60_000, 1920, 1080),
        )
    return db, BatchService(db, FakeJobs(db)), source_ids


def test_batch_aggregates_child_progress_and_supports_cancel_retry(tmp_path):
    db, service, source_ids = seeded_service(tmp_path)
    batch = service.create(source_ids, "profile-comedy", "Two episodes")
    assert batch["status"] == "queued"
    assert batch["source_count"] == 2
    first_job = batch["items"][0]["processing_job_id"]
    db.execute("UPDATE processing_jobs SET status='running', progress=.5, stage='transcribing' WHERE id=?", (first_job,))
    running = service.get(batch["id"])
    assert running["status"] == "running"
    assert running["progress"] == pytest.approx(0.25)

    second_job = batch["items"][1]["processing_job_id"]
    db.execute("UPDATE processing_jobs SET status='completed', progress=1 WHERE id=?", (second_job,))

    cancelled = service.cancel(batch["id"])
    assert cancelled["status"] == "cancelled"
    retried = service.retry(batch["id"])
    assert retried["status"] == "queued"


def _batch_notifications(db: Database) -> list[dict]:
    return db.query_all("SELECT id,event_key FROM app_notifications WHERE kind='batch' ORDER BY created_at,id")


def test_finished_batch_keeps_its_finish_time_and_one_notification_across_polls(tmp_path):
    db, service, source_ids = seeded_service(tmp_path)
    batch = service.create(source_ids, "profile-comedy", "Two episodes")
    db.execute("UPDATE processing_jobs SET status='completed', progress=1")
    assert service.get(batch["id"])["status"] == "completed"
    # Pin the stamps to the past so any re-stamp by a later poll would show.
    db.execute(
        "UPDATE batch_jobs SET completed_at='2026-01-01 10:00:05', updated_at='2026-01-01 10:00:05' WHERE id=?",
        (batch["id"],),
    )
    notifications = NotificationService(db)
    for _poll in range(4):
        listed = service.list()
        notifications.list()
    assert listed[0]["completed_at"] == "2026-01-01 10:00:05"
    row = db.query_one("SELECT completed_at,updated_at FROM batch_jobs WHERE id=?", (batch["id"],))
    assert row == {"completed_at": "2026-01-01 10:00:05", "updated_at": "2026-01-01 10:00:05"}
    assert len(_batch_notifications(db)) == 1

    # Work starting again re-opens the batch; finishing again is a new event.
    db.execute("UPDATE processing_jobs SET status='running', progress=.5 WHERE source_id=?", (source_ids[0],))
    assert service.get(batch["id"])["completed_at"] is None
    db.execute("UPDATE processing_jobs SET status='completed', progress=1")
    assert service.get(batch["id"])["completed_at"] not in (None, "2026-01-01 10:00:05")
    notifications.list()
    assert len(_batch_notifications(db)) == 2


def test_migration_0029_collapses_the_batch_notification_flood(tmp_path):
    db, service, source_ids = seeded_service(tmp_path)
    batch = service.create(source_ids, "profile-comedy", "Two episodes")
    batch_id = batch["id"]
    db.execute("UPDATE processing_jobs SET status='completed', progress=1, completed_at='2026-01-01 10:00:00'")
    db.execute("UPDATE processing_jobs SET completed_at='2026-01-01 09:00:00' WHERE source_id=?", (source_ids[0],))
    # What the old code left behind: a finish time re-stamped by the last poll
    # and one notification per poll.
    db.execute("UPDATE batch_jobs SET status='completed', progress=1, completed_at='2026-01-03 08:00:04' WHERE id=?", (batch_id,))
    for poll in range(5):
        stamp = f"2026-01-03 08:00:0{poll}"
        db.execute(
            """INSERT INTO app_notifications(id,event_key,kind,severity,title,message,entity_id,created_at)
            VALUES (?,?,'batch','success','Batch complete','Two episodes: All source jobs finished.',?,?)""",
            (f"notification-{poll}", f"batch:{batch_id}:completed:{stamp}", batch_id, stamp),
        )
    db.execute(
        """INSERT INTO app_notifications(id,event_key,kind,severity,title,message,entity_id)
        VALUES ('notification-other','system:other','system','info','Other','Kept.',NULL)"""
    )
    script = (db.migrations_dir / "0029_batch_notification_cleanup.sql").read_text(encoding="utf-8")
    with db.transaction() as connection:
        for statement in script.split(";\n"):
            if statement.strip():
                connection.execute(statement)

    assert db.query_one("SELECT completed_at FROM batch_jobs WHERE id=?", (batch_id,))["completed_at"] == "2026-01-01 10:00:00"
    assert _batch_notifications(db) == [
        {"id": "notification-0", "event_key": f"batch:{batch_id}:completed:2026-01-01 10:00:00"}
    ]
    assert db.query_one("SELECT COUNT(*) AS n FROM app_notifications WHERE id='notification-other'")["n"] == 1
    # The repaired row is recognised: polling again records nothing new.
    for _poll in range(3):
        service.list()
        NotificationService(db).list()
    assert [row["id"] for row in _batch_notifications(db)] == ["notification-0"]


def test_batch_aggregates_paused_children_and_resumes_them(tmp_path):
    _db, service, source_ids = seeded_service(tmp_path)
    batch = service.create(source_ids, "profile-comedy", "Pause both")
    paused = service.pause(batch["id"])
    assert paused["status"] == "paused"
    assert all(item["status"] == "paused" for item in paused["items"])
    resumed = service.resume(batch["id"])
    assert resumed["status"] == "queued"
    assert all(item["status"] == "queued" for item in resumed["items"])


def test_agent_plan_is_persisted_and_requires_sources_before_execution(tmp_path):
    _db, service, source_ids = seeded_service(tmp_path)
    empty = service.preview_agent_plan("Process these podcasts", [], "profile-comedy")
    assert empty["requires_confirmation"] is True
    assert empty["job_preview"]["ambiguity"]
    with pytest.raises(BatchError, match="select at least one"):
        service.confirm_agent_plan(empty["plan_id"])

    planned = service.preview_agent_plan("Make the best clips", source_ids, "profile-comedy")
    assert planned["job_preview"]["expected_videos"] == 2
    executed = service.confirm_agent_plan(planned["plan_id"])
    assert executed["plan"]["status"] == "executed"
    assert executed["batch"]["created_by"] == "agent"
    with pytest.raises(BatchError, match="only a preview"):
        service.confirm_agent_plan(planned["plan_id"])


def test_agent_batch_preserves_a_reviewed_transcript_only_target(tmp_path):
    db, service, source_ids = seeded_service(tmp_path)
    planned = service.preview_agent_plan(
        "Transcribe these without making clips", source_ids, "profile-comedy", target_stage="transcript",
    )
    assert planned["job_preview"]["target_stage"] == "transcript"
    assert "no candidate ranking" in planned["job_preview"]["processing"].lower()
    executed = service.confirm_agent_plan(planned["plan_id"])
    assert executed["batch"]["target_stage"] == "transcript"
    for item in executed["batch"]["items"]:
        payload = json.loads(db.query_one("SELECT payload_json FROM processing_jobs WHERE id=?", (item["processing_job_id"],))["payload_json"])
        assert payload["target_stage"] == "transcript"


def test_batch_refuses_to_reuse_an_active_job_from_another_profile(tmp_path):
    db, service, source_ids = seeded_service(tmp_path)
    service.create([source_ids[0]], "profile-comedy")
    with pytest.raises(BatchError, match="already has an active candidates job"):
        service.create([source_ids[0]], "profile-stories")
