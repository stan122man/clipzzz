from __future__ import annotations

import threading

from fastapi.testclient import TestClient

from backend.app.config import AppConfig
from backend.app.db import Database
from backend.app.main import create_app
from backend.app.services.notifications import NotificationService
from backend.app.services.operations import StudioOperations


def seed_completed_work(db: Database) -> None:
    db.execute(
        """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height)
        VALUES ('source-notify','C:/notify.mp4','notify.mp4','.mp4',1000,'notify-hash',60000,1920,1080)"""
    )
    db.execute(
        """INSERT INTO clip_candidates(
            id,source_id,profile_id,start_ms,end_ms,original_start_ms,original_end_ms,title,transcript_excerpt,
            overall_score,hook_score,clarity_score,payoff_score,context_score,relevance_score,rationale,warnings_json,status
        ) VALUES ('clip-notify','source-notify','profile-comedy',0,30000,0,30000,'Notify clip','A clip.',
            80,80,80,80,80,80,'test','[]','exported')"""
    )
    db.execute(
        """INSERT INTO processing_jobs(id,source_id,kind,status,stage,progress,completed_at,updated_at)
        VALUES ('job-complete','source-notify','process_source','completed','complete',1,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)"""
    )
    db.execute(
        """INSERT INTO processing_jobs(id,source_id,kind,status,stage,progress,error,updated_at)
        VALUES ('job-failed','source-notify','process_source','failed','transcription',.5,'Local transcription failed',CURRENT_TIMESTAMP)"""
    )
    db.execute(
        """INSERT INTO processing_jobs(id,source_id,kind,status,stage,progress,completed_at,updated_at)
        VALUES ('job-export','source-notify','export_candidate','completed','complete',1,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)"""
    )
    db.execute(
        """INSERT INTO exports(id,candidate_id,job_id,timeline_revision,status,is_draft,output_path,settings_json,completed_at)
        VALUES ('export-notify','clip-notify','job-export',1,'completed',0,'C:/notify-output.mp4','{}',CURRENT_TIMESTAMP)"""
    )
    db.execute(
        """INSERT INTO batch_jobs(id,name,profile_id,status,progress,completed_at,updated_at)
        VALUES ('batch-notify','Two episodes','profile-comedy','completed',1,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)"""
    )


def test_notifications_sync_deduplicates_persists_and_marks_read(tmp_path):
    db = Database(tmp_path / "notifications.sqlite")
    db.migrate()
    seed_completed_work(db)
    service = NotificationService(db)

    first = service.list()
    second = service.list()
    assert len(first) == 4
    assert len(second) == 4
    assert db.query_one("SELECT COUNT(*) AS count FROM app_notifications")["count"] == 4
    assert {item["kind"] for item in first} == {"job", "export", "batch"}
    assert sum(1 for item in first if item["kind"] == "job") == 2
    assert all(item["action_view"] == "activity" for item in first)
    assert service.unread_count() == 4

    assert service.mark_read([first[0]["id"]]) == 1
    assert service.unread_count() == 3
    restarted = NotificationService(db)
    assert len(restarted.list()) == 4
    assert restarted.unread_count() == 3
    assert restarted.mark_read() == 3
    assert restarted.unread_count() == 0


def test_notification_sync_records_each_finished_event_once_and_then_goes_quiet(tmp_path, monkeypatch):
    db = Database(tmp_path / "notifications.sqlite")
    db.migrate()
    seed_completed_work(db)
    # Stamp fallbacks: an export with no completion time borrows its job's
    # update time, and a blank completion time counts as missing.
    db.execute(
        """INSERT INTO processing_jobs(id,source_id,kind,status,stage,progress,error,updated_at)
        VALUES ('job-export-failed','source-notify','export_candidate','failed','render',.2,'Encoder stopped','2026-07-22 06:00:00')"""
    )
    db.execute(
        """INSERT INTO exports(id,candidate_id,job_id,timeline_revision,status,is_draft,output_path,settings_json,error)
        VALUES ('export-failed','clip-notify','job-export-failed',1,'failed',1,'C:/failed.mp4','{}','Encoder stopped')"""
    )
    db.execute(
        """INSERT INTO processing_jobs(id,source_id,kind,status,stage,progress,completed_at,updated_at)
        VALUES ('job-blank-stamp','source-notify','process_source','completed','complete',1,'','2026-07-22 07:00:00')"""
    )
    service = NotificationService(db)
    prepared: list[str] = []
    build_values = NotificationService._values

    def counting_values(event_key, *args, **kwargs):
        prepared.append(event_key)
        return build_values(event_key, *args, **kwargs)

    monkeypatch.setattr(NotificationService, "_values", staticmethod(counting_values))
    pooled = db._pooled()
    def unexpected_connection(**kwargs):
        raise AssertionError("Sync must reuse the existing database connection")
    monkeypatch.setattr(db, "connect", unexpected_connection)
    service.sync()
    assert db._pooled() is pooled
    assert sorted(prepared) == sorted(
        row["event_key"] for row in db.query_all("SELECT event_key FROM app_notifications")
    )
    assert len(prepared) == 6
    assert "export:export-failed:failed:2026-07-22 06:00:00" in prepared
    assert "job:job-blank-stamp:completed:2026-07-22 07:00:00" in prepared
    # Jobs that back an export are announced by the export, never twice.
    assert not [key for key in prepared if key.startswith(("job:job-export:", "job:job-export-failed:"))]

    # Nothing changed: the next polls find nothing to record and write nothing.
    first = db.query_all("SELECT * FROM app_notifications ORDER BY id")
    prepared.clear()
    unchanged = pooled.total_changes
    service.sync()
    service.sync()
    assert prepared == []
    assert pooled.total_changes == unchanged and db._pooled() is pooled
    assert db.query_all("SELECT * FROM app_notifications ORDER BY id") == first

    # Newly finished work is announced exactly once, and reading survives it.
    assert service.mark_read() == 6
    db.execute(
        """INSERT INTO processing_jobs(id,source_id,kind,status,stage,progress,completed_at,updated_at)
        VALUES ('job-later','source-notify','process_source','completed','complete',1,'2026-07-23 08:00:00','2026-07-23 08:00:00')"""
    )
    service.sync()
    service.sync()
    assert prepared == ["job:job-later:completed:2026-07-23 08:00:00"]
    assert db.query_one("SELECT COUNT(*) AS count FROM app_notifications")["count"] == 7
    assert service.unread_count() == 1

    # A retry that fails later is a new event for the same job.
    prepared.clear()
    db.execute(
        "UPDATE processing_jobs SET status='failed',error='Disk full',completed_at='2026-07-24 09:00:00' WHERE id='job-later'"
    )
    service.sync()
    service.sync()
    assert prepared == ["job:job-later:failed:2026-07-24 09:00:00"]
    retried = [item for item in service.list() if item["entity_id"] == "job-later"]
    assert sorted((item["title"], item["severity"]) for item in retried) == [
        ("Processing complete", "success"),
        ("Processing failed", "error"),
    ]
    assert service.unread_count() == 2
    assert db.query_one("SELECT COUNT(*) AS count FROM app_notifications")["count"] == 8


def test_concurrent_notification_syncs_never_duplicate_an_event(tmp_path):
    db = Database(tmp_path / "notifications.sqlite")
    db.migrate()
    seed_completed_work(db)
    barrier = threading.Barrier(6)
    errors: list[BaseException] = []

    def poll() -> None:
        try:
            barrier.wait(timeout=10)
            NotificationService(db).sync()
        except BaseException as exc:  # surfaced below; a thread must not hide it
            errors.append(exc)

    threads = [threading.Thread(target=poll) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert errors == []
    keys = [row["event_key"] for row in db.query_all("SELECT event_key FROM app_notifications")]
    assert len(keys) == len(set(keys)) == 4


def test_notification_api_bootstrap_and_read_are_navigation_only(tmp_path):
    config = AppConfig(
        data_dir=tmp_path,
        database_path=tmp_path / "notification-api.sqlite",
        cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "outputs",
        frontend_dist=tmp_path / "dist",
    )
    with TestClient(create_app(config)) as client:
        seed_completed_work(client.app.state.operations.db)
        bootstrap = client.get("/api/bootstrap")
        assert bootstrap.status_code == 200
        assert bootstrap.json()["unread_notifications"] == 4
        jobs = {job["id"]: job for job in bootstrap.json()["jobs"]}
        assert jobs["job-complete"]["profile_id"] == "profile-comedy"
        assert jobs["job-export"]["profile_id"] == "profile-comedy"
        notifications = bootstrap.json()["notifications"]
        assert len(notifications) == 4
        before_jobs = client.app.state.operations.db.query_one("SELECT COUNT(*) AS count FROM processing_jobs")["count"]
        marked = client.post("/api/notifications/read", json={"ids": [notifications[0]["id"]]})
        assert marked.status_code == 200
        assert marked.json() == {"updated": 1, "unread": 3}
        assert client.app.state.operations.db.query_one("SELECT COUNT(*) AS count FROM processing_jobs")["count"] == before_jobs
        assert client.post("/api/notifications/read", json={"ids": None}).json()["unread"] == 0


def test_startup_records_one_clear_notification_for_interrupted_work(tmp_path, monkeypatch):
    config = AppConfig(
        data_dir=tmp_path,
        database_path=tmp_path / "recovery-notification.sqlite",
        cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "outputs",
        frontend_dist=tmp_path / "dist",
    )
    operations = StudioOperations(config)
    operations.db.execute(
        """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height)
        VALUES ('source-running','C:/running.mp4','running.mp4','.mp4',1000,'running-hash',60000,1920,1080),
               ('source-interrupted','C:/interrupted.mp4','interrupted.mp4','.mp4',1000,'interrupted-hash',60000,1920,1080),
               ('source-queued','C:/queued.mp4','queued.mp4','.mp4',1000,'queued-hash',60000,1920,1080),
               ('source-paused','C:/paused.mp4','paused.mp4','.mp4',1000,'paused-hash',60000,1920,1080)"""
    )
    payload = '{"profile_id":"profile-comedy","target_stage":"candidates"}'
    operations.db.execute(
        """INSERT INTO processing_jobs(id,source_id,kind,status,stage,progress,payload_json,pause_requested,updated_at)
        VALUES ('job-running','source-running','process_source','running','Transcribing',.4,?,0,'2026-07-22 06:00:00'),
               ('job-interrupted','source-interrupted','process_source','queued','Interrupted — will resume',.6,?,0,'2026-07-22 06:01:00'),
               ('job-queued','source-queued','process_source','queued','Waiting to process',0,?,0,'2026-07-22 06:02:00'),
               ('job-paused','source-paused','process_source','queued','Paused',.2,?,1,'2026-07-22 06:03:00')""",
        (payload, payload, payload, payload),
    )
    submitted: list[str] = []
    monkeypatch.setattr(operations.jobs, "_submit", submitted.append)
    monkeypatch.setattr(operations.discovery, "start_scheduler", lambda: None)

    operations.start()
    operations.start()

    notifications = operations.notifications.list()
    recovery = [item for item in notifications if item["title"] == "2 tasks resumed after restart"]
    assert len(recovery) == 1
    assert recovery[0]["kind"] == "system"
    assert recovery[0]["severity"] == "info"
    assert recovery[0]["profile_id"] == "profile-comedy"
    assert recovery[0]["action_view"] == "activity"
    assert "running.mp4" in recovery[0]["message"]
    assert "interrupted.mp4" in recovery[0]["message"]
    assert "queued.mp4" not in recovery[0]["message"]
    assert "paused.mp4" not in recovery[0]["message"]
    assert "Completed stages will be reused" in recovery[0]["message"]
    recovered_rows = {
        row["id"]: row
        for row in operations.db.query_all("SELECT id,status,stage,pause_requested FROM processing_jobs")
    }
    assert recovered_rows["job-running"]["status"] == "queued"
    assert recovered_rows["job-running"]["stage"] == "resuming"
    assert recovered_rows["job-interrupted"]["stage"] == "resuming"
    assert recovered_rows["job-queued"]["stage"] == "Waiting to process"
    assert recovered_rows["job-paused"]["stage"] == "Paused"
    assert submitted.count("job-running") == 2
    assert submitted.count("job-interrupted") == 2
    assert submitted.count("job-queued") == 2
    assert "job-paused" not in submitted


def test_notification_cache_notices_a_retry_written_by_another_worker(tmp_path):
    path = tmp_path / "worker-events.sqlite"
    db = Database(path)
    db.migrate()
    seed_completed_work(db)
    service = NotificationService(db)
    worker = Database(path)
    try:
        service.sync()
        job = db.query_one("SELECT id FROM processing_jobs WHERE kind='process_source' AND status='completed' LIMIT 1")
        assert job
        worker.execute(
            "UPDATE processing_jobs SET status='failed',error='Retry failed',completed_at='2026-01-01' WHERE id=?",
            (job["id"],),
        )
        service.sync()
        service.sync()
        assert db.query_one("SELECT COUNT(*) AS n FROM app_notifications WHERE entity_id=? AND severity='error'",
                            (job["id"],))["n"] == 1
    finally:
        worker.close()
        db.close()
