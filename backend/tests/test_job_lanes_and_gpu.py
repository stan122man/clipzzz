"""Exports do not queue behind episodes; one episode uses the graphics card at a time;
one unhearable stretch does not send the whole episode to the CPU."""
from __future__ import annotations

import sqlite3
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.app.db import Database
from backend.app.services import transcription
from backend.app.services.jobs import JobManager
from backend.app.services.media import CancelledError
from backend.app.services.transcription import FasterWhisperAdapter, _gpu_turn


def test_exports_and_montages_run_on_their_own_lane(tmp_path):
    db = Database(tmp_path / "lanes.sqlite")
    db.migrate()
    manager = JobManager(db, None, None, None, None, max_workers=1)
    release = threading.Event()
    ran: list[tuple[str, str]] = []

    def run(job_id: str) -> None:
        ran.append((job_id, threading.current_thread().name.rsplit("_", 1)[0]))
        if job_id.startswith("episode"):
            release.wait(5)          # a long transcription holding the general lane

    manager._run = run  # type: ignore[method-assign]
    try:
        for job_id, kind in (("episode-1", "process_source"), ("episode-2", "process_source"),
                             ("export-1", "export"), ("montage-1", "montage")):
            db.execute("INSERT INTO processing_jobs(id,kind,status,payload_json) VALUES (?,?,'queued','{}')", (job_id, kind))
            manager._submit(job_id)
        deadline = time.monotonic() + 3
        while len(ran) < 3 and time.monotonic() < deadline:
            time.sleep(0.01)
        # With the first episode still running and the second waiting behind
        # it, the export and the montage have both already run.
        assert ("export-1", "stanley-export") in ran and ("montage-1", "stanley-export") in ran
        assert [job for job, _lane in ran if job.startswith("episode")] == ["episode-1"]
        release.set()
    finally:
        release.set()
        manager.shutdown(timeout_seconds=1.0)


def test_a_busy_database_is_not_a_cancellation(tmp_path):
    db = Database(tmp_path / "busy.sqlite")
    db.migrate()
    manager = JobManager(db, None, None, None, None, max_workers=1)
    try:
        db.execute("INSERT INTO processing_jobs(id,kind,status,payload_json) VALUES ('job-1','process_source','running','{}')")
        assert manager._cancelled("job-1") is False

        def locked(*_args, **_kwargs):
            raise sqlite3.OperationalError("database is locked")

        manager.db = SimpleNamespace(query_one=locked)
        assert manager._cancelled("job-1") is False      # asked again at the next check
        manager.db = db
        db.execute("UPDATE processing_jobs SET cancel_requested=1 WHERE id='job-1'")
        assert manager._cancelled("job-1") is True
    finally:
        manager.shutdown(timeout_seconds=1.0)


def test_only_one_episode_is_on_the_graphics_card_at_a_time():
    order: list[str] = []
    first_in = threading.Event()
    let_first_finish = threading.Event()

    def episode(name: str) -> None:
        with _gpu_turn(lambda: False):
            order.append(f"{name} starts")
            if name == "first":
                first_in.set()
                let_first_finish.wait(5)
            order.append(f"{name} ends")

    first = threading.Thread(target=episode, args=("first",))
    first.start()
    assert first_in.wait(2)
    second = threading.Thread(target=episode, args=("second",))
    second.start()
    time.sleep(0.2)
    assert order == ["first starts"]                     # the second is waiting its turn
    # A job cancelled while waiting gives up instead of waiting for the card.
    with pytest.raises(CancelledError):
        with _gpu_turn(lambda: True):
            pytest.fail("must not get the card")
    let_first_finish.set()
    first.join(3)
    second.join(3)
    assert order == ["first starts", "first ends", "second starts", "second ends"]


def _segment(start: float, end: float, text: str):
    words = [SimpleNamespace(word=f" {word}", start=start, end=end, probability=0.9) for word in text.split()]
    return SimpleNamespace(start=start, end=end, text=text, words=words)


class _Model:
    """Hears every four-minute stretch except the ones it is told to choke on."""

    def __init__(self, fail_on: set[int], always: bool = True) -> None:
        self.fail_on, self.always, self.calls = fail_on, always, []

    def transcribe(self, audio, initial_prompt=None, language=None, **options):
        chunk = int(audio[0])
        self.calls.append((chunk, options.get("condition_on_previous_text")))
        retry = options.get("condition_on_previous_text") is False
        if chunk in self.fail_on and (self.always or not retry):
            raise IndexError("index 448 is out of bounds for axis 0 with size 448")
        return iter([_segment(1.0, 3.0, f"Stretch number {chunk} was heard clearly.")]), SimpleNamespace(language="en", duration=240.0)


def _recognise(monkeypatch, model):
    chunks = [(index * 240.0, (index + 1) * 240.0) for index in range(6)]

    class Samples:
        """Stands in for the decoded audio: slicing gives [chunk number]."""
        def __len__(self): return 6 * 240 * 16000
        def __getitem__(self, item): return [item.start // (240 * 16000)]

    monkeypatch.setattr(FasterWhisperAdapter, "_long_audio", staticmethod(lambda _path: (Samples(), chunks)))
    adapter = FasterWhisperAdapter("large-v3", "cuda")
    options = {"word_timestamps": True, "vad_filter": True, "condition_on_previous_text": True}
    return adapter._recognise(model, Path("episode.wav"), options, "Names: Karin.", "en", lambda: False, lambda _fraction: None)


def test_a_stretch_that_fails_once_is_heard_again_without_carried_context(monkeypatch):
    model = _Model({2}, always=False)
    segments, _info, details = _recognise(monkeypatch, model)
    assert len(segments) == 6 and "skipped_chunks" not in details
    assert (2, True) in model.calls and (2, False) in model.calls


def test_one_unhearable_stretch_is_left_out_and_reported_not_the_whole_episode(monkeypatch):
    segments, _info, details = _recognise(monkeypatch, _Model({2}))
    assert [segment.text for segment in segments] == [f"Stretch number {index} was heard clearly." for index in (0, 1, 3, 4, 5)]
    assert details["skipped_chunks"] == [[480.0, 720.0]]
    assert segments[2].start == 721.0                    # later stretches keep their real times


def test_a_card_that_fails_from_the_start_or_keeps_failing_still_falls_back(monkeypatch):
    # Nothing heard at all: a device problem, so the caller's CPU fallback runs.
    with pytest.raises(IndexError):
        _recognise(monkeypatch, _Model({0}))
    # Failing stretch after stretch is not "one bad stretch" either.
    assert transcription.MAX_SKIPPED_CHUNKS == 3
    with pytest.raises(IndexError):
        _recognise(monkeypatch, _Model({1, 2, 3, 4}))


def test_a_full_graphics_card_is_waited_for_and_never_costs_a_stretch_of_speech(monkeypatch):
    waits: list[float] = []
    monkeypatch.setattr(transcription, "_pause", lambda seconds, cancelled: waits.append(seconds))

    class BusyCard(_Model):
        """Out of memory on stretch 3 for the first two tries: another program is using the card."""
        def __init__(self) -> None:
            super().__init__(set())
            self.memory_failures = 2

        def transcribe(self, audio, initial_prompt=None, language=None, **options):
            if int(audio[0]) == 3 and self.memory_failures:
                self.memory_failures -= 1
                raise RuntimeError("CUDA failed with error out of memory")
            return super().transcribe(audio, initial_prompt, language, **options)

    segments, _info, details = _recognise(monkeypatch, BusyCard())
    assert len(segments) == 6 and "skipped_chunks" not in details      # every stretch was heard
    assert waits == [transcription.DEVICE_RETRY_WAIT_S] * 2            # after waiting for room twice

    class FullCard(_Model):
        def transcribe(self, audio, initial_prompt=None, language=None, **options):
            if int(audio[0]) == 3:
                raise RuntimeError("CUDA failed with error out of memory")
            return super().transcribe(audio, initial_prompt, language, **options)

    # A card that stays full is not papered over with a gap: the caller's fallback runs.
    with pytest.raises(RuntimeError, match="out of memory"):
        _recognise(monkeypatch, FullCard(set()))
    assert transcription._device_error(RuntimeError("cuDNN error")) and not transcription._device_error(IndexError("index 448 is out of bounds"))
