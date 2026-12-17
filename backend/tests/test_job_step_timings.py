"""A slow run can be explained afterwards, and reads as slow rather than stuck while it runs.

An episode once took nine hours and nothing recorded which step the time went
to; the listening step showed only a percentage, and the word-timing check sat
on one unchanging line for twelve minutes behind a progress print that counted
the wrong loop.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from backend.app.config import AppConfig
from backend.app.db import Database
from backend.app.services import caption_quality, jobs
from backend.app.services.jobs import JobManager, speed_note, step_name
from backend.app.services.operations import StudioOperations
from backend.app.services.transcription import recognition_pace


def _manager(tmp_path, clock):
    db = Database(tmp_path / "steps.sqlite")
    db.migrate()
    manager = JobManager(db, None, None, None, None, max_workers=1)
    db.execute("INSERT INTO processing_jobs(id,kind,status,payload_json) VALUES ('job-1','process_source','queued','{}')")
    return db, manager


def _steps(db):
    return json.loads(db.query_one("SELECT timings_json FROM processing_jobs WHERE id='job-1'")["timings_json"] or "[]")


def test_a_step_is_the_stage_text_without_its_counters():
    assert step_name("Transcribing speech — 41% of episode · 5.8× real time, about 12 min left") == "Transcribing speech"
    assert step_name("Directing cameras and applying the template — clip 3/10") == "Directing cameras and applying the template"
    assert step_name("Claude is creating viral clip 5") == "Claude is creating viral clip"
    assert step_name("Checking word timings — 40%") == "Checking word timings"
    assert step_name("Creating 720p proxy") == "Creating 720p proxy"
    assert step_name("Verifying source unchanged") == "Verifying source unchanged"
    assert step_name("42%") == "42%"                       # never an empty name


def test_each_step_is_timed_and_progress_inside_a_step_writes_nothing(tmp_path, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(jobs.time, "monotonic", lambda: now[0])
    db, manager = _manager(tmp_path, now)
    try:
        manager._set("job-1", status="running", error=None)
        assert _steps(db) == []                           # running, but no step named yet

        manager._set("job-1", stage="Creating 720p proxy", progress=.05)
        now[0] += 2100                                    # 35 minutes
        manager._set("job-1", stage="Transcribing speech — 0% of episode", progress=.45)
        first = _steps(db)
        assert [(item["step"], item.get("seconds")) for item in first] == [("Creating 720p proxy", 2100.0), ("Transcribing speech", None)]

        writes = []
        real_execute = db.execute
        monkeypatch.setattr(db, "execute", lambda sql, params=(): (writes.append(sql), real_execute(sql, params))[1])
        for percent in range(1, 100):
            now[0] += 288                                 # 7 h 55 min in all
            manager._set("job-1", stage=f"Transcribing speech — {percent}% of episode · 0.5× real time, about 3.9 h left", progress=.45)
        assert not any("timings_json" in sql for sql in writes)     # 99 progress ticks, no rewrite of the record
        monkeypatch.setattr(db, "execute", real_execute)

        manager._set("job-1", stage="Checking word timings — 3%", progress=.75)
        now[0] += 706
        manager._set("job-1", stage="Claude is scanning the full episode", progress=.85)
        now[0] += 60
        manager._set("job-1", stage="Claude is creating viral clip 2", progress=.92)
        now[0] += 30
        manager._set("job-1", stage="Claude is creating viral clip 7", progress=.94)
        now[0] += 30
        manager._set("job-1", status="completed", stage="Codex Auto Clip ready — 10 clips", progress=1.0)

        finished = _steps(db)
        assert [(item["step"], item["seconds"]) for item in finished] == [
            ("Creating 720p proxy", 2100.0),
            ("Transcribing speech", 28512.0),             # the answer to "where did nine hours go"
            ("Checking word timings", 706.0),
            ("Claude is scanning the full episode", 60.0),
            ("Claude is creating viral clip", 60.0),      # one step, however many clips
        ]
        assert all(item["started_at"] for item in finished)
        assert "job-1" not in manager._steps              # nothing kept in memory after the job ends
    finally:
        manager.shutdown(timeout_seconds=1.0)


def test_a_failed_or_resumed_job_keeps_what_it_recorded(tmp_path, monkeypatch):
    now = [50.0]
    monkeypatch.setattr(jobs.time, "monotonic", lambda: now[0])
    db, manager = _manager(tmp_path, now)
    try:
        manager._set("job-1", stage="Transcribing speech — 10% of episode")
        now[0] += 90
        manager._set("job-1", status="failed", stage="failed", error="boom")
        assert [(item["step"], item["seconds"]) for item in _steps(db)] == [("Transcribing speech", 90.0)]

        # The app restarts in the middle of a later attempt: the step that was
        # cut off has no known length, and the new attempt adds to the record.
        db.execute("UPDATE processing_jobs SET timings_json=? WHERE id='job-1'",
                   (json.dumps([{"step": "Transcribing speech", "started_at": "2026-11-13 21:55:00", "seconds": 90.0},
                                {"step": "Checking word timings", "started_at": "2026-11-14 05:50:00"}]),))
        restarted = JobManager(db, None, None, None, None, max_workers=1)
        try:
            restarted._set("job-1", stage="Transcribing speech — 0% of episode")
            now[0] += 5
            restarted._set("job-1", status="completed", stage="Transcript ready")
            assert [(item["step"], item["seconds"]) for item in _steps(db)] == [
                ("Transcribing speech", 90.0), ("Checking word timings", None), ("Transcribing speech", 5.0)]
        finally:
            restarted.shutdown(timeout_seconds=1.0)
    finally:
        manager.shutdown(timeout_seconds=1.0)


def test_timing_never_fails_the_job_and_the_record_stays_small(tmp_path, monkeypatch):
    db, manager = _manager(tmp_path, None)
    try:
        monkeypatch.setattr(jobs, "step_name", lambda stage: (_ for _ in ()).throw(RuntimeError("broken")))
        manager._set("job-1", stage="Transcribing speech — 1% of episode", progress=.4)       # must not raise
        assert db.query_one("SELECT stage FROM processing_jobs WHERE id='job-1'")["stage"].startswith("Transcribing speech")
        monkeypatch.undo()
        for index in range(200):
            manager._set("job-1", stage=f"Step number {index} of a runaway job — working")
        assert len(_steps(db)) == jobs.STEP_RECORD_LIMIT
    finally:
        manager.shutdown(timeout_seconds=1.0)


def test_the_window_is_told_each_steps_time(tmp_path):
    row = {"id": "job-1", "kind": "process_source", "status": "running", "stage": "Checking word timings — 40%", "progress": .77,
           "error": None, "created_at": "2026-11-13 21:17:11", "source_id": None, "payload_json": "{}", "result_json": "{}",
           "timings_json": json.dumps([{"step": "Transcribing speech", "started_at": "2026-11-13 21:55:00", "seconds": 28512.0},
                                       {"step": "Cut off by a restart", "started_at": "2026-11-14 05:00:00", "seconds": None},
                                       {"step": "Checking word timings", "started_at": "2026-11-14 05:50:21"}])}
    assert StudioOperations._step_timings(row) == [
        {"step": "Transcribing speech", "started_at": "2026-11-13 21:55:00", "seconds": 28512.0, "running": False},
        {"step": "Cut off by a restart", "started_at": "2026-11-14 05:00:00", "seconds": None, "running": False},
        {"step": "Checking word timings", "started_at": "2026-11-14 05:50:21", "seconds": None, "running": True},
    ]
    assert StudioOperations._step_timings({"timings_json": None}) == []
    assert StudioOperations._step_timings({"timings_json": "not json"}) == []


def test_the_listening_step_says_how_fast_it_is_going_once_it_can_tell():
    assert speed_note(.01, 0, 5, 7200) == ""                                     # five seconds in: too early
    assert speed_note(.5, 0, 600, 7200) == " · 6.0× real time, about 10 min left"
    assert speed_note(.99, 0, 1190, 7200) == " · 6.0× real time, under 2 min left"
    # The nine-hour night: half-way after four hours, and the line says so.
    assert speed_note(.5, 0, 14250, 13290) == " · 0.5× real time, about 4.0 h left"
    # Resumed part-way: speed is measured from where this run started.
    assert speed_note(.75, .5, 300, 7200) == " · 6.0× real time, about 5 min left"
    assert speed_note(.5, 0, 600, 0) == ""


def test_the_transcript_keeps_how_long_the_listening_took():
    assert recognition_pace(28512, 13290) == {"recognition_seconds": 28512.0, "recognition_speed": 0.47}
    assert recognition_pace(1200, 7200) == {"recognition_seconds": 1200.0, "recognition_speed": 6.0}
    assert recognition_pace(12, None) == {"recognition_seconds": 12.0}


WORKER = '''
import json, sys, time
from pathlib import Path
request, output = Path(sys.argv[1]), Path(sys.argv[2])
progress = request.with_name("progress.txt")
for done in (2, 5, 8, 10):
    progress.write_text(f"{done} 10", encoding="utf-8")
    time.sleep(.7)
output.write_text(json.dumps({"word_segments": [{"word": "hello", "start": 0.1, "end": 0.4}]}), encoding="utf-8")
'''


def test_the_word_timing_check_reports_real_progress(tmp_path, monkeypatch):
    """The aligner counts the stretches it has placed; the caller passes that on as it grows."""
    worker = tmp_path / "alignment_worker.py"
    worker.write_text(WORKER, encoding="utf-8")
    real_path = caption_quality.Path

    class WorkerPath(type(real_path())):
        def with_name(self, name):                          # only the worker script is swapped
            return real_path(worker) if name == "alignment_worker.py" else super().with_name(name)

    monkeypatch.setattr(caption_quality, "Path", WorkerPath)
    monkeypatch.setattr(caption_quality, "_alignment_python", lambda: real_path(sys.executable))
    config = AppConfig(data_dir=tmp_path, database_path=tmp_path / "x.sqlite", cache_dir=tmp_path / "cache",
                       output_dir=tmp_path / "out", frontend_dist=tmp_path / "dist")
    audio = tmp_path / "audio.wav"
    audio.write_bytes(b"")
    seen: list[float] = []
    words = caption_quality._run_alignment(audio, "en", [{"start": 0, "end": 1, "text": "hello"}], config, lambda: False, False, seen.append)
    assert words == [{"word": "hello", "start": 0.1, "end": 0.4}]
    assert seen == sorted(seen) and len(seen) >= 2          # it moved, and never backwards
    assert seen[0] <= .5 and max(seen) == .99               # 100% is only said once the result is back
    # No progress callback is still fine (clip polishing calls it that way).
    assert caption_quality._run_alignment(audio, "en", [{"start": 0, "end": 1, "text": "hello"}], config, lambda: False, False)


def test_a_half_written_or_missing_progress_note_is_ignored(tmp_path):
    note = tmp_path / "progress.txt"
    assert caption_quality._alignment_fraction(note) is None
    note.write_text("", encoding="utf-8")
    assert caption_quality._alignment_fraction(note) is None
    note.write_text("393 788", encoding="utf-8")
    assert caption_quality._alignment_fraction(note) == pytest.approx(.4987, abs=1e-3)
    note.write_text("900 788", encoding="utf-8")
    assert caption_quality._alignment_fraction(note) == 1.0
    note.write_text("3 0", encoding="utf-8")
    assert caption_quality._alignment_fraction(note) is None
