from __future__ import annotations

import json
import subprocess
import threading
import time

import pytest

from backend.app.db import Database
from backend.app.services import media as media_module
from backend.app.services.jobs import JobManager
from backend.app.services.media import CancelledError, run_cancellable


class StubbornProcess:
    def __init__(self) -> None:
        self.returncode = None
        self.terminate_calls = 0
        self.kill_calls = 0

    def poll(self):
        return self.returncode

    def terminate(self) -> None:
        self.terminate_calls += 1

    def kill(self) -> None:
        self.kill_calls += 1
        self.returncode = -9

    def communicate(self, timeout=None):
        if self.returncode is None:
            raise subprocess.TimeoutExpired(["ffmpeg"], timeout)
        return "", "stopped"


def test_run_cancellable_terminates_then_kills_and_reaps(monkeypatch):
    process = StubbornProcess()
    invocation = {}

    def fake_popen(argv, **kwargs):
        invocation["argv"] = argv
        invocation["kwargs"] = kwargs
        return process

    checks = 0

    def cancelled() -> bool:
        nonlocal checks
        checks += 1
        return checks >= 2

    monkeypatch.setattr(media_module.subprocess, "Popen", fake_popen)
    with pytest.raises(CancelledError):
        run_cancellable(["ffmpeg", "-i", "source.mp4"], cancelled, poll_interval=0.001)

    assert invocation["argv"] == ["ffmpeg", "-i", "source.mp4"]
    assert invocation["kwargs"]["shell"] is False
    assert invocation["kwargs"]["encoding"] == "utf-8"
    assert invocation["kwargs"]["errors"] == "replace"
    assert process.terminate_calls == 1
    assert process.kill_calls == 1
    assert process.returncode == -9


class WaitingExportService:
    def __init__(self) -> None:
        self.entered = threading.Event()

    def render(self, export_id, cancelled=lambda: False):
        assert export_id == "export-cancel"
        self.entered.set()
        while not cancelled():
            time.sleep(0.005)
        raise CancelledError("job cancelled")


class ResumableExportService:
    def __init__(self, output) -> None:
        self.output = output
        self.entered = threading.Event()
        self.calls = 0

    def render(self, export_id, cancelled=lambda: False):
        assert export_id == "export-cancel"
        self.calls += 1
        if self.calls == 1:
            self.entered.set()
            while not cancelled():
                time.sleep(0.005)
            raise CancelledError("job paused")
        return self.output


def _export_job_database(tmp_path) -> Database:
    db = Database(tmp_path / "cancel.sqlite")
    db.migrate()
    db.execute(
        """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height)
        VALUES ('src-cancel','C:/fixture.mp4','fixture.mp4','.mp4',10,'cancel-test-sha',60000,1920,1080)"""
    )
    db.execute(
        """INSERT INTO clip_candidates(
        id,source_id,profile_id,start_ms,end_ms,original_start_ms,original_end_ms,title,transcript_excerpt,
        overall_score,hook_score,clarity_score,payoff_score,context_score,relevance_score,rationale,status)
        VALUES ('clip-cancel','src-cancel','profile-comedy',0,10000,0,10000,'Test','Test',
        70,70,70,70,70,70,'rules','approved')"""
    )
    db.execute(
        """INSERT INTO processing_jobs(id,source_id,kind,status,payload_json)
        VALUES ('job-cancel','src-cancel','export','queued',?)""",
        (json.dumps({"export_id": "export-cancel"}),),
    )
    db.execute(
        """INSERT INTO exports(id,candidate_id,job_id,timeline_revision,status,is_draft,output_path,settings_json)
        VALUES ('export-cancel','clip-cancel','job-cancel',1,'queued',0,?,'{}')""",
        (str(tmp_path / "cancelled.mp4"),),
    )
    return db


def test_shutdown_interrupts_running_export_but_leaves_it_resumable(tmp_path):
    db = _export_job_database(tmp_path)
    exports = WaitingExportService()
    manager = JobManager(db, None, None, None, exports, max_workers=1)
    manager._submit("job-cancel")
    assert exports.entered.wait(1.0)

    manager.shutdown(timeout_seconds=1.0)

    job = manager.get_job("job-cancel")
    export = db.query_one("SELECT status FROM exports WHERE id = 'export-cancel'")
    assert job["status"] == "queued"
    assert job["cancel_requested"] == 0
    assert export and export["status"] == "queued"


def test_user_cancel_propagates_to_running_export(tmp_path):
    db = _export_job_database(tmp_path)
    exports = WaitingExportService()
    manager = JobManager(db, None, None, None, exports, max_workers=1)
    try:
        manager._submit("job-cancel")
        assert exports.entered.wait(1.0)
        manager.cancel("job-cancel")
        deadline = time.monotonic() + 1.0
        while manager.get_job("job-cancel")["status"] != "cancelled" and time.monotonic() < deadline:
            time.sleep(0.01)

        job = manager.get_job("job-cancel")
        export = db.query_one("SELECT status FROM exports WHERE id = 'export-cancel'")
        assert job["status"] == "cancelled"
        assert job["cancel_requested"] == 1
        assert export and export["status"] == "cancelled"
    finally:
        manager.shutdown(timeout_seconds=1.0)


def test_running_export_pauses_durably_and_resumes_without_becoming_cancelled(tmp_path):
    db = _export_job_database(tmp_path)
    exports = ResumableExportService(tmp_path / "resumed.mp4")
    manager = JobManager(db, None, None, None, exports, max_workers=1)
    try:
        manager._submit("job-cancel")
        assert exports.entered.wait(1.0)
        manager.pause("job-cancel")
        deadline = time.monotonic() + 1.5
        while manager.get_job("job-cancel")["stage"] != "Paused" and time.monotonic() < deadline:
            time.sleep(0.01)
        paused = manager.get_job("job-cancel")
        assert paused["status"] == "queued"
        assert paused["pause_requested"] == 1
        assert paused["cancel_requested"] == 0
        assert db.query_one("SELECT status FROM exports WHERE id='export-cancel'")["status"] == "queued"

        manager.resume("job-cancel")
        deadline = time.monotonic() + 1.5
        while manager.get_job("job-cancel")["status"] != "completed" and time.monotonic() < deadline:
            time.sleep(0.01)
        resumed = manager.get_job("job-cancel")
        assert resumed["status"] == "completed"
        assert resumed["pause_requested"] == 0
        assert exports.calls == 2
    finally:
        manager.shutdown(timeout_seconds=1.0)


def test_paused_queued_job_can_be_cancelled_and_is_not_recovered(tmp_path):
    db = _export_job_database(tmp_path)
    manager = JobManager(db, None, None, None, WaitingExportService(), max_workers=1)
    try:
        paused = manager.pause("job-cancel")
        assert paused["stage"] == "Paused"
        assert manager.recover_pending() == 0
        cancelled = manager.cancel("job-cancel")
        assert cancelled["status"] == "cancelled"
        assert cancelled["pause_requested"] == 0
        assert db.query_one("SELECT status FROM exports WHERE id='export-cancel'")["status"] == "cancelled"
    finally:
        manager.shutdown(timeout_seconds=1.0)


def test_startup_recovery_pauses_speaker_analysis_so_the_ui_can_open(tmp_path):
    db = _export_job_database(tmp_path)
    db.execute(
        """INSERT INTO processing_jobs(id,source_id,kind,status,stage,payload_json)
        VALUES ('job-speakers','src-cancel','identify_speakers','running','Identifying speakers locally','{}')"""
    )
    manager = JobManager(db, None, None, None, WaitingExportService(), max_workers=1)
    submitted: list[str] = []
    manager._submit = submitted.append  # type: ignore[method-assign]
    try:
        recovered = manager.recover_pending()
        speaker_job = manager.get_job("job-speakers")

        assert recovered == 1
        assert submitted == ["job-cancel"]
        assert speaker_job["status"] == "queued"
        assert speaker_job["pause_requested"] == 1
        assert speaker_job["stage"] == "Paused — resume speaker analysis after Clipzzz opens"
    finally:
        manager.shutdown(timeout_seconds=1.0)
