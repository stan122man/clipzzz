from __future__ import annotations

import json
import math
import inspect
import queue
import re
import sqlite3
import threading
import time
from datetime import datetime, timezone
from concurrent.futures import Future, wait
from typing import Any, Callable, Mapping, Optional
from uuid import uuid4

from ..db import Database
from .candidates import CandidateService
from .crop_suggestions import CropSuggestionService
from .exports import ExportService
from .media import CancelledError, MediaService
from .montages import MontageService
from .timelines import TimelineService, RevisionConflict
from .transcription import TranscriptionService
from .speakers import SpeakerDiarizationService, can_refine_automatic_speakers
from .speaker_chunking import needs_speaker_chunks


class JobError(RuntimeError):
    pass


class UnreliableSpeakerEvidence(JobError):
    """Voice clustering failed its quality check; visual reframing can continue."""


def _speaker_job_error(job: Mapping[str, Any], message: str) -> JobError:
    error = str(job.get("error") or "")
    # Include the historical error so already-failed imports can recover too.
    unreliable = "voice count is unreliable" in error
    return UnreliableSpeakerEvidence(message) if unreliable else JobError(message)


def _save_auto_reframe(timelines, candidate_id, base, proposed, revision):
    """Rebase camera work over unrelated edits, never over changed framing/timing."""
    guarded = ("clip_start", "clip_end", "cuts", "scene_order", "layout", "crop",
               "secondary_crop", "fit_crop", "extra_crops", "crop_keyframes",
               "camera_scenes", "output", "transition")
    current = proposed
    for attempt in range(3):
        try:
            return timelines.save(candidate_id, current, actor="system", expected_revision=revision,
                                  reason="Automatic 9:16 scene detection and reframing",
                                  crop_keyframe_source="system")
        except RevisionConflict:
            if attempt == 2:
                raise
            latest, revision = timelines.get_or_create(candidate_id)
            if any(latest.get(key) != base.get(key) for key in guarded):
                raise
            # Analysis owns only these fields. Captions, text, music and other
            # independent user edits come from the latest saved version.
            current = {**latest, **{key: proposed[key] for key in
                       ("layout", "output", "camera_scenes", "crop_keyframes")}}


# A job that loops (an agent retrying, hundreds of clips) must not grow its record without limit.
STEP_RECORD_LIMIT = 60


def step_name(stage: str) -> str:
    """A stage text without its counters: 'Transcribing speech — 41% of episode' -> 'Transcribing speech'."""
    text = re.split(r"\s+[—–]\s+|\s+·\s+", str(stage).strip(), maxsplit=1)[0]
    text = re.sub(r"[\s:]*\(?\d[\d/.,%×x]*\)?\s*$", "", text).strip()
    return text or str(stage).strip()


def speed_note(fraction: float, first_fraction: float, elapsed_s: float, audio_s: float) -> str:
    """' · 5.8× real time, about 12 min left' for the listening step, or '' while it is too early to say."""
    heard_s = (fraction - first_fraction) * audio_s
    if elapsed_s < 20 or heard_s < 30 or audio_s <= 0:
        return ""
    speed = heard_s / elapsed_s
    left_s = max(0.0, (1 - fraction) * audio_s / speed)
    if left_s >= 5400:
        left = f"about {left_s / 3600:.1f} h left"
    elif left_s >= 90:
        left = f"about {round(left_s / 60)} min left"
    else:
        left = "under 2 min left"
    return f" · {speed:.1f}× real time, {left}"


PROCESSING_TARGETS = {"proxy", "transcript", "candidates", "caption_clip", "auto_reframe", "codex_auto_clip"}
TEMPLATE_PROCESSING_TARGETS = {"candidates", "caption_clip", "auto_reframe", "codex_auto_clip"}


def _camera_scenes_from_suggestion(suggestion: Mapping[str, Any]) -> list[dict[str, Any]]:
    scenes = [scene for scene in list(suggestion.get("scenes") or []) if isinstance(scene, Mapping)]
    keyframes = [frame for frame in list(suggestion.get("keyframes") or []) if isinstance(frame, Mapping)]
    result: list[dict[str, Any]] = []
    for index, scene in enumerate(scenes):
        start = float(scene["start"])
        end = float(scene["end"])
        contained = [
            dict(frame) for frame in keyframes
            if float(frame.get("time", 0)) >= start - .001
            and (float(frame.get("time", 0)) <= end + .001 if index == len(scenes) - 1 else float(frame.get("time", 0)) < end - .001)
        ]
        crop = scene.get("crop") if isinstance(scene.get("crop"), Mapping) else {"x": .5, "y": .5, "zoom": 1.0}
        result.append({
            "id": str(scene.get("id") or f"scene-{index + 1}-{int(round(start * 1000))}"),
            "start": start,
            "end": end,
            "crop": dict(crop),
            **({"keyframes": contained} if contained else {}),
            "source": "detected",
        })
    return result


class _DaemonJobExecutor:
    """Small daemon worker pool with the subset of Executor used here.

    CPython waits for every ``ThreadPoolExecutor`` thread during interpreter
    teardown, even after ``shutdown(wait=False)``. That can trap Ctrl+C behind a
    native transcription call. These workers are daemon threads, while normal
    application shutdown still gives cooperative jobs a bounded grace period.
    """

    def __init__(self, max_workers: int, thread_name_prefix: str) -> None:
        self._queue: queue.Queue[Optional[tuple[Future[Any], Callable[..., Any], tuple[Any, ...]]]] = queue.Queue()
        self._lock = threading.Lock()
        self._shutdown = False
        self._threads = [
            threading.Thread(target=self._worker, name=f"{thread_name_prefix}_{index}", daemon=True)
            for index in range(max(1, max_workers))
        ]
        for thread in self._threads:
            thread.start()

    def submit(self, function: Callable[..., Any], *args: Any) -> Future[Any]:
        with self._lock:
            if self._shutdown:
                raise RuntimeError("cannot schedule new jobs after shutdown")
            future: Future[Any] = Future()
            self._queue.put((future, function, args))
            return future

    def _worker(self) -> None:
        while True:
            task = self._queue.get()
            try:
                if task is None:
                    return
                future, function, args = task
                if not future.set_running_or_notify_cancel():
                    continue
                try:
                    result = function(*args)
                except BaseException as exc:
                    future.set_exception(exc)
                else:
                    future.set_result(result)
            finally:
                self._queue.task_done()

    def shutdown(self, *, wait_for_threads: bool, cancel_futures: bool) -> None:
        with self._lock:
            if self._shutdown:
                return
            self._shutdown = True
            if cancel_futures:
                while True:
                    try:
                        task = self._queue.get_nowait()
                    except queue.Empty:
                        break
                    try:
                        if task is not None:
                            task[0].cancel()
                    finally:
                        self._queue.task_done()
            for _thread in self._threads:
                self._queue.put(None)
        if wait_for_threads:
            for thread in self._threads:
                thread.join()


class JobManager:
    """Durable SQLite job queue executed by a small in-process worker pool.

    Stages are idempotent and their outputs are atomically published. Jobs left in
    queued/running state by a process exit are submitted again on startup.
    """

    def __init__(
        self,
        db: Database,
        media: MediaService,
        transcription: TranscriptionService,
        candidates: CandidateService,
        exports: ExportService,
        max_workers: int = 2,
        speakers: Optional[SpeakerDiarizationService] = None,
        timelines: Optional[TimelineService] = None,
        crop_suggestions: Optional[CropSuggestionService] = None,
        codex_auto_clip_runner: Optional[Callable[..., dict[str, Any]]] = None,
        montages: Optional[MontageService] = None,
    ) -> None:
        self.db = db
        self.media = media
        self.transcription = transcription
        self.candidates = candidates
        self.exports = exports
        self.speakers = speakers
        self.timelines = timelines
        self.crop_suggestions = crop_suggestions
        self.codex_auto_clip_runner = codex_auto_clip_runner
        # Full-read AI indexing of an episode's moments (set by the app at start-up).
        self.moment_index_runner: Optional[Callable[..., dict[str, Any]]] = None
        # Auto Clip's per-clip finisher (speaker turns, camera scenes, template).
        self.clip_finisher: Optional[Callable[..., dict[str, Any]]] = None
        self.montages = montages
        self.executor = _DaemonJobExecutor(max_workers=max_workers, thread_name_prefix="stanley-job")
        # Diarisation loads a large native ONNX stack. Keep it on its own
        # single worker so simultaneous Codex chats cannot starve imports,
        # exports, or the desktop interface.
        self.caption_executor = _DaemonJobExecutor(max_workers=1, thread_name_prefix="stanley-captions")
        self.speaker_executor = _DaemonJobExecutor(max_workers=1, thread_name_prefix="stanley-speaker")
        # Indexing waits on the AI, not the GPU: its own lane, so it never queues
        # behind a library re-transcription and never blocks one.
        self.index_executor = _DaemonJobExecutor(max_workers=1, thread_name_prefix="stanley-moments")
        # Finishing one clip the user asked for must not wait behind a batch.
        self.finish_executor = _DaemonJobExecutor(max_workers=1, thread_name_prefix="stanley-finish")
        # Exports and montage builds are what the user is waiting on. On the
        # shared lane an export queued behind every waiting episode (an hour
        # or two of transcription each); here it starts as soon as the export
        # before it finishes.
        self.export_executor = _DaemonJobExecutor(max_workers=1, thread_name_prefix="stanley-export")
        self._futures: dict[str, Future[None]] = {}
        self._lock = threading.Lock()
        self._closing = threading.Event()
        self._speaker_request_lock = threading.Lock()
        # job id -> its steps so far and when the current one began (see _note_step).
        self._steps: dict[str, tuple[list[dict[str, Any]], float]] = {}
        self._steps_lock = threading.Lock()

    def create_processing_job(
        self,
        source_id: str,
        profile_id: str = "profile-comedy",
        target_stage: str = "candidates",
        template_id: str | None = None,
        model: str | None = None,
    ) -> dict[str, Any]:
        if not self.db.query_one("SELECT id FROM sources WHERE id = ?", (source_id,)):
            raise JobError("source not found")
        if target_stage not in PROCESSING_TARGETS:
            raise JobError(f"processing target must be one of {sorted(PROCESSING_TARGETS)}")
        job_id = f"job-{uuid4().hex}"
        waiting_stage = {
            "proxy": "Waiting to create proxy",
            "transcript": "Waiting to transcribe",
            "candidates": "Waiting to analyse source",
            "caption_clip": "Waiting to add speech captions",
            "auto_reframe": "Waiting to caption and reframe",
            "codex_auto_clip": "Waiting for Codex Auto Clip",
        }[target_stage]
        payload: dict[str, Any] = {"profile_id": profile_id, "target_stage": target_stage}
        if model and target_stage == "codex_auto_clip":
            payload["model"] = str(model)
        if target_stage in TEMPLATE_PROCESSING_TARGETS:
            try:
                payload["template_snapshot"] = self.candidates.resolve_template_snapshot(profile_id, template_id)
            except Exception as exc:
                raise JobError(str(exc)) from exc
        self.db.execute(
            "INSERT INTO processing_jobs(id,source_id,kind,status,stage,payload_json) VALUES (?,?,'process_source','queued',?,?)",
            (job_id, source_id, waiting_stage, json.dumps(payload)),
        )
        self.db.execute("UPDATE sources SET status = 'processing', updated_at = CURRENT_TIMESTAMP WHERE id = ?", (source_id,))
        self._submit(job_id)
        return self.get_job(job_id)

    def submit_export(self, export_id: str, job_id: str) -> None:
        del export_id
        self._submit(job_id)

    def submit_job(self, job_id: str) -> None:
        """Run an already-recorded queued job (montage renders use this)."""

        self._submit(job_id)

    def _montage_id(self, job: Mapping[str, Any]) -> Optional[str]:
        try:
            payload = json.loads(job.get("payload_json") or "{}")
        except (TypeError, json.JSONDecodeError):
            return None
        value = payload.get("montage_id") if isinstance(payload, Mapping) else None
        return str(value) if value else None

    def _mark_montage(self, job: Mapping[str, Any], status: str, error: Optional[str] = None) -> None:
        montage_id = self._montage_id(job)
        if not montage_id:
            return
        try:
            payload = json.loads(job.get("payload_json") or "{}")
        except (TypeError, json.JSONDecodeError):
            payload = {}
        if isinstance(payload, Mapping) and payload.get("op") == "extend":
            # Extending a part never un-builds the montage: whatever happened,
            # the clip still exists. Keep it completed and surface the error.
            if status == "rendering":
                self.db.execute(
                    "UPDATE montages SET status = 'rendering', error = NULL, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                    (montage_id,),
                )
                return
            self.db.execute(
                "UPDATE montages SET status = 'completed', error = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (error, montage_id),
            )
            return
        completed = "CURRENT_TIMESTAMP" if status == "completed" else "NULL"
        self.db.execute(
            f"UPDATE montages SET status = ?, error = ?, completed_at = {completed}, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (status, error, montage_id),
        )

    def create_speaker_job(self, source_id: str, expected_speakers: Optional[int] = None) -> dict[str, Any]:
        # Two Auto Clip/chat requests must join one durable analysis, not both
        # pass the existence check before either has inserted its job.
        with self._speaker_request_lock:
            return self._create_speaker_job(source_id, expected_speakers)

    def _create_speaker_job(self, source_id: str, expected_speakers: Optional[int] = None) -> dict[str, Any]:
        if not self.db.query_one("SELECT id FROM sources WHERE id=?", (source_id,)):
            raise JobError("source not found")
        if not self.db.query_one("SELECT id FROM transcripts WHERE source_id=?", (source_id,)):
            raise JobError("a saved transcript is required before identifying speakers")
        existing = self.db.query_all("SELECT * FROM speakers WHERE source_id=? ORDER BY id", (source_id,))
        if existing and not can_refine_automatic_speakers(existing, expected_speakers):
            raise JobError("this project already has speaker evidence")
        if expected_speakers is not None and not 2 <= expected_speakers <= 12:
            raise JobError("expected speaker count must be between 2 and 12")
        active = self.db.query_one(
            "SELECT * FROM processing_jobs WHERE source_id=? AND kind='identify_speakers' AND COALESCE(json_extract(payload_json,'$.scope'),'source')<>'clip' AND status IN ('queued','running') ORDER BY created_at DESC LIMIT 1",
            (source_id,),
        )
        if active:
            return active
        job_id = f"job-{uuid4().hex}"
        self.db.execute(
            "INSERT INTO processing_jobs(id,source_id,kind,status,stage,payload_json) VALUES (?,?,'identify_speakers','queued','Waiting to identify speakers',?)",
            (job_id, source_id, json.dumps({"expected_speakers": expected_speakers})),
        )
        self._submit(job_id)
        return self.get_job(job_id)

    def ensure_speaker_evidence(
        self, source_id: str, *, cancelled: Callable[[], bool] = lambda: False,
        progress: Callable[[str, float], None] = lambda _stage, _value: None,
    ) -> None:
        """Wait on the separate speaker worker before directing a podcast.

        Do not cancel a shared analysis when one Auto Clip run is cancelled.
        Paused jobs stay paused; never silently resume the user's imports.
        """
        def has_evidence() -> bool:
            return bool(self.db.query_one(
                """SELECT w.id FROM transcript_words w
                   JOIN transcripts t ON t.id=w.transcript_id
                   JOIN speakers s ON s.id=w.speaker_id AND s.source_id=t.source_id
                   WHERE t.source_id=? LIMIT 1""", (source_id,),
            ))

        if cancelled() or self._closing.is_set():
            raise CancelledError("Auto Clip cancelled")
        count = self.db.query_one("SELECT COUNT(*) AS count FROM speakers WHERE source_id=?", (source_id,))
        if count and int(count.get("count") or 0) > 12:
            raise UnreliableSpeakerEvidence("The saved voice count is unreliable. Identify speakers with the actual speaker count before Auto Clip.")
        if has_evidence():
            return
        progress("Identifying speakers before splitting podcast clips", 0.0)
        try:
            job = self.create_speaker_job(source_id)
        except JobError:
            # Another request may have completed between the first read and
            # the serialized request. Only real word labels count as ready.
            if has_evidence():
                return
            raise
        while True:
            if cancelled() or self._closing.is_set():
                raise CancelledError("Auto Clip cancelled")
            job = self.get_job(str(job["id"]))
            if job.get("pause_requested"):
                raise JobError("Speaker analysis is paused. Resume it in Activity, then retry Auto Clip.")
            if job["status"] == "completed":
                if not has_evidence():
                    raise JobError("Speaker analysis finished without word labels; clips have not been directed.")
                return
            if job["status"] not in {"queued", "running"}:
                raise _speaker_job_error(job, f"Speaker analysis did not finish: {job.get('error') or job['status']}. Retry it before Auto Clip.")
            progress("Identifying speakers before splitting podcast clips", float(job.get("progress") or 0))
            self._closing.wait(.5)

    def create_clip_speaker_job(self, source_id: str, start: float, end: float) -> dict[str, Any]:
        """Queue bounded speaker evidence without blocking the chat tool call."""
        start, end = float(start), float(end)
        source = self.db.query_one('SELECT duration_ms FROM sources WHERE id=?', (source_id,))
        if not source:
            raise JobError('source not found')
        if not math.isfinite(start) or not math.isfinite(end) or start < 0 or not 0 < end-start <= 900 or end > float(source['duration_ms'])/1000 + .001:
            raise JobError('Choose a speaker-analysis range within the source, up to 15 minutes long.')
        transcript = self.db.query_one('SELECT id,updated_at FROM transcripts WHERE source_id=?', (source_id,))
        if not transcript:
            raise JobError('A saved transcript is required before identifying speakers.')
        payload = json.dumps({'scope': 'clip', 'clip_start': start, 'clip_end': end,
                              'transcript_id': transcript['id'], 'transcript_updated_at': transcript['updated_at']}, sort_keys=True)
        with self._speaker_request_lock:
            job = self.db.query_one("""SELECT * FROM processing_jobs WHERE source_id=? AND kind='identify_speakers'
                AND payload_json=? AND status IN ('queued','running','completed','failed') ORDER BY created_at DESC LIMIT 1""", (source_id, payload))
            if not job:
                job_id = f'job-{uuid4().hex}'
                self.db.execute("""INSERT INTO processing_jobs(id,source_id,kind,status,stage,payload_json)
                    VALUES (?,?,'identify_speakers','queued','Waiting to identify clip speakers',?)""", (job_id, source_id, payload))
                self._submit(job_id)
                job = self.get_job(job_id)
        return job

    def ensure_clip_speaker_evidence(self, source_id: str, start: float, end: float, *,
                                     cancelled: Callable[[], bool] = lambda: False,
                                     progress: Callable[[str, float], None] = lambda _stage, _value: None) -> None:
        """One cached, serial-worker analysis for this chosen podcast clip."""
        if cancelled() or self._closing.is_set():
            raise CancelledError("Auto Clip cancelled")
        job = self.create_clip_speaker_job(source_id, start, end)
        while True:
            if cancelled() or self._closing.is_set():
                raise CancelledError('Auto Clip cancelled')
            job = self.get_job(str(job['id']))
            if job.get('pause_requested'):
                raise JobError('Clip speaker analysis is paused. Resume it in Activity before continuing.')
            if job['status'] == 'completed':
                result = json.loads(job.get('result_json') or '{}')
                if not result.get('words'):
                    raise JobError('Clip speaker analysis finished without word labels.')
                return
            if job['status'] not in {'queued', 'running'}:
                raise _speaker_job_error(job, f"Clip speaker analysis did not finish: {job.get('error') or job['status']}")
            progress('Identifying speakers in the chosen clip', float(job.get('progress') or 0))
            self._closing.wait(.5)

    # An episode is 'processing' only while a process_source job is waiting or
    # running for it. Cancelling used to leave the flag set for good.
    _IDLE_SOURCE_STATUS = """CASE WHEN EXISTS (SELECT 1 FROM transcripts t WHERE t.source_id = sources.id)
                                  THEN 'ready' ELSE 'imported' END"""
    _NO_ACTIVE_SOURCE_JOB = """NOT EXISTS (SELECT 1 FROM processing_jobs j
                                           WHERE j.source_id = sources.id AND j.kind = 'process_source'
                                             AND j.status IN ('queued','running'))"""

    def _settle_source_status(self, source_id: str) -> None:
        """After a cancelled job: show the episode as ready (or imported) again."""
        self.db.execute(
            f"""UPDATE sources SET status = {self._IDLE_SOURCE_STATUS}, updated_at = CURRENT_TIMESTAMP
                WHERE id = ? AND status = 'processing' AND {self._NO_ACTIVE_SOURCE_JOB}""",
            (source_id,),
        )

    def recover_pending(self) -> int:
        # Episodes left 'processing' by an earlier cancel (or a crash) with no
        # job behind them. updated_at is left alone so library order is kept.
        self.db.execute(
            f"UPDATE sources SET status = {self._IDLE_SOURCE_STATUS} WHERE status = 'processing' AND {self._NO_ACTIVE_SOURCE_JOB}"
        )
        # Speaker diarization runs a large native ONNX model. Resuming several
        # interrupted analyses while the desktop shell is starting can consume
        # all CPU/RAM before the first screen is served. Keep those durable jobs
        # paused; the user can resume one deliberately from Activity after the app
        # is open. Normal imports and exports still recover automatically.
        self.db.execute(
            """UPDATE processing_jobs
               SET status='queued', stage='Paused — resume speaker analysis after Clipzzz opens',
                   pause_requested=1, completed_at=NULL, updated_at=CURRENT_TIMESTAMP
               WHERE kind='identify_speakers'
                 AND status IN ('queued','running')
                 AND pause_requested=0"""
        )
        self.db.execute(
            """UPDATE processing_jobs
               SET status='queued', stage='resuming', updated_at=CURRENT_TIMESTAMP
               WHERE pause_requested=0 AND (
                   status='running'
                   OR (status='queued' AND stage='Interrupted — will resume')
               )"""
        )
        self.db.execute(
            """UPDATE clip_candidates SET building = 0, updated_at = CURRENT_TIMESTAMP
               WHERE building = 1
                 AND NOT EXISTS (
                     SELECT 1 FROM processing_jobs j
                     WHERE j.status IN ('queued','running','paused')
                       AND (
                           (j.kind = 'process_source' AND j.source_id = clip_candidates.source_id)
                           OR (j.kind = 'finish_clip' AND json_valid(j.payload_json)
                               AND json_extract(j.payload_json, '$.candidate_id') = clip_candidates.id)
                       )
                 )"""
        )
        rows = self.db.query_all("SELECT id FROM processing_jobs WHERE status = 'queued' AND pause_requested = 0 ORDER BY created_at")
        for row in rows:
            self._submit(row["id"])
        return len(rows)

    def _submit(self, job_id: str) -> None:
        with self._lock:
            existing = self._futures.get(job_id)
            if existing and not existing.done():
                return
            job = self.db.query_one("SELECT kind FROM processing_jobs WHERE id = ?", (job_id,))
            kind = job.get("kind") if job else None
            executor = (self.caption_executor if kind == "polish_captions" else self.speaker_executor if kind == "identify_speakers"
                        else self.index_executor if kind == "moment_index" else self.finish_executor if kind == "finish_clip"
                        else self.export_executor if kind in {"export", "montage"}
                        else self.executor)
            self._futures[job_id] = executor.submit(self._run, job_id)

    def _set(self, job_id: str, *, status: Optional[str] = None, stage: Optional[str] = None, progress: Optional[float] = None, error: Any = ...) -> None:
        assignments = ["updated_at = CURRENT_TIMESTAMP"]
        params: list[Any] = []
        if status is not None:
            assignments.append("status = ?")
            params.append(status)
            if status == "running":
                assignments.append("started_at = COALESCE(started_at, CURRENT_TIMESTAMP)")
                assignments.append("attempts = attempts + 1")
            if status in {"completed", "failed", "cancelled"}:
                assignments.append("completed_at = CURRENT_TIMESTAMP")
        if stage is not None:
            assignments.append("stage = ?")
            params.append(stage)
        if progress is not None:
            assignments.append("progress = ?")
            params.append(max(0.0, min(1.0, progress)))
        if error is not ...:
            assignments.append("error = ?")
            params.append(error)
        timings = self._note_step(job_id, stage, finished=status in {"completed", "failed", "cancelled", "queued"})
        if timings is not None:
            assignments.append("timings_json = ?")
            params.append(timings)
        params.append(job_id)
        self.db.execute(f"UPDATE processing_jobs SET {', '.join(assignments)} WHERE id = ?", tuple(params))

    def _note_step(self, job_id: str, stage: Optional[str], *, finished: bool) -> Optional[str]:
        """Keep the record of how long each step of a job takes.

        A job's stage text changes constantly ("Transcribing speech — 41% of
        episode"); a step is that text without its counters. When the step
        changes, the one before is closed with its duration. Returns the
        record as JSON when it changed, else None, so progress ticks inside
        one step cost nothing. Never raises: timing must not fail a job.
        """
        try:
            step = step_name(stage) if stage and not finished else None
            now = time.monotonic()
            with self._steps_lock:
                known = self._steps.get(job_id)
                if known is None:
                    if step is None:
                        return None
                    steps, began = self._saved_steps(job_id), now
                else:
                    steps, began = known
                current = steps[-1] if steps and "seconds" not in steps[-1] else None
                if current is not None and step == current["step"]:
                    return None
                if current is not None:
                    current["seconds"] = round(now - began, 1)
                if step is not None:
                    steps.append({"step": step, "started_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")})
                    self._steps[job_id] = (steps, now)
                else:
                    self._steps.pop(job_id, None)
                    if current is None:
                        return None
                return json.dumps(steps[-STEP_RECORD_LIMIT:])
        except Exception:  # noqa: BLE001 - a diagnostic record, never a reason to stop work
            return None

    def _saved_steps(self, job_id: str) -> list[dict[str, Any]]:
        """Steps recorded before a restart or a pause, so a resumed job adds to them."""
        row = self.db.query_one("SELECT timings_json FROM processing_jobs WHERE id = ?", (job_id,))
        try:
            steps = json.loads((row or {}).get("timings_json") or "[]")
        except (TypeError, ValueError):
            return []
        steps = [dict(item) for item in steps if isinstance(item, Mapping) and item.get("step")] if isinstance(steps, list) else []
        for item in steps:
            # A step cut off by a restart has no end; its real length is unknown.
            item.setdefault("seconds", None)
        return steps

    def _cancelled(self, job_id: str) -> bool:
        if self._closing.is_set():
            return True
        try:
            row = self.db.query_one(
                "SELECT cancel_requested, pause_requested FROM processing_jobs WHERE id = ?",
                (job_id,),
            )
            return not row or bool(row["cancel_requested"]) or bool(row["pause_requested"])
        except sqlite3.Error:
            # Long stages ask this constantly. A momentarily busy database is
            # not a cancellation and must not fail the stage that asked (it
            # once sent a GPU transcription to the CPU); the next check sees
            # a real request.
            return False

    def _user_cancelled(self, job_id: str) -> bool:
        row = self.db.query_one("SELECT cancel_requested FROM processing_jobs WHERE id = ?", (job_id,))
        return not row or bool(row["cancel_requested"])

    def _pause_requested(self, job_id: str) -> bool:
        row = self.db.query_one("SELECT pause_requested FROM processing_jobs WHERE id = ?", (job_id,))
        return bool(row and row["pause_requested"])

    def _submit_after_current(self, job_id: str) -> None:
        with self._lock:
            existing = self._futures.get(job_id)
        if existing and not existing.done():
            def _resubmit(_future: Any) -> None:
                if not self._closing.is_set():
                    try:
                        self._submit(job_id)
                    except RuntimeError:
                        pass
            existing.add_done_callback(_resubmit)
        else:
            self._submit(job_id)

    def _clear_step(self, job_id: str) -> None:
        with self._steps_lock:
            self._steps.pop(job_id, None)

    def _release_building_for_job(self, job: Mapping[str, Any]) -> None:
        kind = job.get("kind")
        if kind == "process_source" and job.get("source_id"):
            self.db.execute(
                "UPDATE clip_candidates SET building = 0, updated_at = CURRENT_TIMESTAMP WHERE source_id = ? AND building = 1",
                (str(job["source_id"]),),
            )
        elif kind == "finish_clip":
            try:
                payload = json.loads(job.get("payload_json") or "{}")
                cid = str(payload.get("candidate_id") or "")
                if cid:
                    self.db.execute(
                        "UPDATE clip_candidates SET building = 0, updated_at = CURRENT_TIMESTAMP WHERE id = ? AND building = 1",
                        (cid,),
                    )
            except (ValueError, TypeError):
                pass

    def _check_cancelled(self, job_id: str) -> None:
        if self._cancelled(job_id):
            raise CancelledError("job cancelled")

    def _run(self, job_id: str) -> None:
        job = self.db.query_one("SELECT * FROM processing_jobs WHERE id = ?", (job_id,))
        if not job or job["status"] not in {"queued", "running"}:
            return
        if job.get("cancel_requested"):
            self._set(job_id, status="cancelled", stage="cancelled")
            if job["kind"] == "montage":
                self._mark_montage(job, "cancelled")
            elif job["kind"] == "export":
                payload = json.loads(job["payload_json"])
                self.db.execute("UPDATE exports SET status = 'cancelled' WHERE id = ?", (payload["export_id"],))
            elif job["kind"] == "process_source" and job["source_id"]:
                self._settle_source_status(str(job["source_id"]))
            self._release_building_for_job(job)
            return
        if job.get("pause_requested"):
            self._set(job_id, status="queued", stage="Paused", error=None)
            return
        claimed = self.db.execute(
            """UPDATE processing_jobs
               SET status = 'running',
                   started_at = COALESCE(started_at, CURRENT_TIMESTAMP),
                   attempts = attempts + 1,
                   error = NULL,
                   updated_at = CURRENT_TIMESTAMP
               WHERE id = ?
                 AND status IN ('queued', 'running')
                 AND cancel_requested = 0
                 AND pause_requested = 0""",
            (job_id,),
        )
        if claimed == 0:
            return
        try:
            if job["kind"] == "process_source":
                self._run_pipeline(job_id, job)
            elif job["kind"] == "polish_captions":
                from .caption_polish import CaptionPolishService
                if self.timelines is None:
                    raise JobError("Caption polishing is unavailable")
                payload = json.loads(job["payload_json"])
                result = CaptionPolishService(self.db, self.media, self.transcription, self.timelines).prepare(
                    payload["candidate_id"], lambda: self._cancelled(job_id),
                    lambda stage, progress: self._set(job_id, stage=stage, progress=progress), timing_only=bool(payload.get("timing_only")))
                self._check_cancelled(job_id)
                self.db.execute("UPDATE processing_jobs SET result_json=? WHERE id=?", (json.dumps(result), job_id))
                self._set(job_id, status="completed", stage="Polished subtitles ready to review", progress=1)
            elif job["kind"] == "identify_speakers":
                self._run_speaker_pipeline(job_id, job)
            elif job["kind"] == "export":
                self._run_export(job_id, job)
            elif job["kind"] == "montage":
                self._run_montage(job_id, job)
            elif job["kind"] == "moment_index":
                self._run_moment_index(job_id, job)
            elif job["kind"] == "finish_clip":
                self._run_finish_clip(job_id, job)
            else:
                raise JobError(f"unsupported job kind: {job['kind']}")
        except CancelledError:
            self._clear_step(job_id)
            if self._closing.is_set() and not self._user_cancelled(job_id):
                # An application close is not a user cancellation. Leave the
                # durable job resumable on the next launch.
                if job["kind"] == "montage":
                    self._mark_montage(job, "queued")
                if job["kind"] == "export":
                    payload = json.loads(job["payload_json"])
                    with self.db.transaction() as connection:
                        connection.execute(
                            "UPDATE exports SET status = 'queued', error = NULL WHERE id = ?",
                            (payload["export_id"],),
                        )
                        connection.execute(
                            """UPDATE processing_jobs
                            SET status = 'queued', stage = 'Interrupted — will resume',
                                completed_at = NULL, error = NULL, updated_at = CURRENT_TIMESTAMP
                            WHERE id = ?""",
                            (job_id,),
                        )
                else:
                    self.db.execute(
                        """UPDATE processing_jobs
                        SET status = 'queued', stage = 'Interrupted — will resume',
                            completed_at = NULL, error = NULL, updated_at = CURRENT_TIMESTAMP
                        WHERE id = ?""",
                        (job_id,),
                    )
            elif self._pause_requested(job_id) and not self._user_cancelled(job_id):
                if job["kind"] == "montage":
                    self._mark_montage(job, "queued")
                if job["kind"] == "export":
                    payload = json.loads(job["payload_json"])
                    self.db.execute("UPDATE exports SET status = 'queued', error = NULL WHERE id = ?", (payload["export_id"],))
                self.db.execute(
                    """UPDATE processing_jobs
                    SET status='queued', stage='Paused', completed_at=NULL, error=NULL, updated_at=CURRENT_TIMESTAMP
                    WHERE id=?""",
                    (job_id,),
                )
            else:
                if job["kind"] == "montage":
                    self._mark_montage(job, "cancelled")
                if job["kind"] == "export":
                    payload = json.loads(job["payload_json"])
                    with self.db.transaction() as connection:
                        connection.execute(
                            "UPDATE exports SET status = 'cancelled' WHERE id = ?",
                            (payload["export_id"],),
                        )
                        connection.execute(
                            """UPDATE processing_jobs
                            SET status = 'cancelled', stage = 'cancelled', completed_at = CURRENT_TIMESTAMP,
                                updated_at = CURRENT_TIMESTAMP
                            WHERE id = ?""",
                            (job_id,),
                        )
                else:
                    self._set(job_id, status="cancelled", stage="cancelled")
                    if job["kind"] == "process_source" and job["source_id"]:
                        self._settle_source_status(str(job["source_id"]))
        except Exception as exc:
            message = f"{type(exc).__name__}: {exc}"
            self._set(job_id, status="failed", stage="failed", error=message)
            if job["kind"] == "process_source" and job["source_id"]:
                self.db.execute("UPDATE sources SET status = 'failed', updated_at = CURRENT_TIMESTAMP WHERE id = ?", (job["source_id"],))
            if job["kind"] == "export":
                payload = json.loads(job["payload_json"])
                self.db.execute("UPDATE exports SET status = 'failed', error = ? WHERE id = ?", (message, payload["export_id"]))
            if job["kind"] == "montage":
                self._mark_montage(job, "failed", message)

    def _run_pipeline(self, job_id: str, job: dict[str, Any]) -> None:
        source_id = str(job["source_id"])
        payload = json.loads(job["payload_json"])
        profile_id = str(payload.get("profile_id") or "profile-comedy")
        target_stage = str(payload.get("target_stage") or "candidates")
        if target_stage not in PROCESSING_TARGETS:
            raise JobError(f"unsupported processing target: {target_stage}")
        self._check_cancelled(job_id)
        # Re-hearing an already transcribed episode needs only its audio. Building
        # a missing 720p preview first would have cost ~140 GB of C: for the old
        # library (1.3 GB per hour of video); the editor plays the original or
        # builds the preview when the episode is next opened.
        retranscribe = target_stage == "transcript" and bool(
            self.db.query_one("SELECT id FROM transcripts WHERE source_id=?", (source_id,)))
        if not retranscribe:
            self._set(job_id, stage="Creating 720p proxy", progress=0.05)
            self.media.create_proxy(source_id, lambda: self._cancelled(job_id), upgrade=target_stage == "proxy")
        if target_stage == "proxy":
            # A proxy repair should restore every cheap media derivative the
            # editor needs (playback, waveform lane) without re-transcribing.
            self._check_cancelled(job_id)
            self._set(job_id, stage="Extracting audio", progress=0.55)
            audio = self.media.extract_audio(source_id, lambda: self._cancelled(job_id))
            self._check_cancelled(job_id)
            self._set(job_id, stage="Building waveform", progress=0.78)
            self.media.create_waveform(source_id, audio, cancelled=lambda: self._cancelled(job_id))
            self._check_cancelled(job_id)
            self._set(job_id, stage="Verifying source unchanged", progress=0.94)
            self.media.verify_source_sha(source_id, lambda: self._cancelled(job_id))
            transcript_exists = bool(self.db.query_one("SELECT id FROM transcripts WHERE source_id=?", (source_id,)))
            self.db.execute(
                "UPDATE sources SET status=?,updated_at=CURRENT_TIMESTAMP WHERE id=?",
                ("ready" if transcript_exists else "imported", source_id),
            )
            source = self.media.read_source(source_id)
            self.db.execute(
                "UPDATE processing_jobs SET result_json=? WHERE id=?",
                (json.dumps({"target_stage": "proxy", "proxy_path": source.get("proxy_path")}), job_id),
            )
            self._set(job_id, status="completed", stage="Proxy ready", progress=1.0)
            return
        self._check_cancelled(job_id)
        self._set(job_id, stage="Extracting transcription audio", progress=0.25)
        audio = self.media.extract_audio(source_id, lambda: self._cancelled(job_id))
        self._check_cancelled(job_id)
        self._set(job_id, stage="Building waveform", progress=0.38)
        self.media.create_waveform(source_id, audio, cancelled=lambda: self._cancelled(job_id))
        self._check_cancelled(job_id)
        # Making clips from an episode that already has a transcript must not
        # hear it again: that cost a full Whisper pass per run, replaced every
        # word id and wiped the speaker labels. Only an explicit re-transcribe
        # (target "transcript") or an empty transcript runs recognition.
        saved_transcript = None if target_stage == "transcript" else self.db.query_one(
            """SELECT * FROM transcripts t WHERE t.source_id=?
               AND EXISTS (SELECT 1 FROM transcript_words w WHERE w.transcript_id=t.id)""",
            (source_id,),
        )
        if not saved_transcript:
            self._set(job_id, stage="Transcribing with word timestamps", progress=0.45)
        last_speech_percent = -1
        speech_clock: list[float] = []       # [when the first progress arrived, how far in it was]
        audio_seconds = 0.0
        try:
            audio_seconds = float(self.media.read_source(source_id).get("duration_ms") or 0) / 1000
        except Exception:  # noqa: BLE001 - only the speed read-out needs it
            pass

        def speech_progress(fraction: float) -> None:
            nonlocal last_speech_percent
            # Progress is cosmetic. Any error escaping this callback makes the
            # recogniser retry the whole episode on the CPU, so a briefly busy
            # database once turned a GPU job into a 3.6-hour CPU run. Only a
            # real cancellation may leave here.
            try:
                cancelled = self._cancelled(job_id)
            except sqlite3.Error:
                cancelled = False  # Checked again on the next update.
            if cancelled:
                raise CancelledError("job cancelled")
            if not math.isfinite(fraction):
                return
            percent = max(0, min(100, int(fraction * 100)))
            if not speech_clock:
                speech_clock.extend((time.monotonic(), fraction))
            # Report real audio coverage without writing the database for every
            # word/segment. Recognition is only part of the complete clip job.
            if percent <= last_speech_percent:
                return
            # How fast it is going, so a slow run reads as slow rather than stuck.
            pace = speed_note(fraction, speech_clock[1], time.monotonic() - speech_clock[0], audio_seconds)
            try:
                self._set(
                    job_id,
                    stage=("Checking word timings and saving transcript" if percent == 100
                           else f"Transcribing speech — {percent}% of episode{pace}"),
                    progress=0.45 + percent * 0.003,
                )
            except sqlite3.Error:
                return  # Retried with the next percent.
            last_speech_percent = percent

        if saved_transcript:
            transcript = saved_transcript
            stage = "Using the saved transcript"
        else:
            last_timing_percent = -1

            def timing_progress(fraction: float) -> None:
                # The word-timing check runs for minutes on a long episode and
                # used to sit on one unchanging line the whole time.
                nonlocal last_timing_percent
                if not math.isfinite(fraction):
                    return
                percent = max(0, min(100, int(fraction * 100)))
                if percent <= last_timing_percent:
                    return
                try:
                    self._set(job_id, stage=("Saving the transcript" if percent == 100 else f"Checking word timings — {percent}%"),
                              progress=0.75 + percent * 0.0006)
                except sqlite3.Error:
                    return
                last_timing_percent = percent

            transcribe_kwargs: dict[str, Any] = {"cancelled": lambda: self._cancelled(job_id), "progress": speech_progress}
            if "timing_progress" in inspect.signature(self.transcription.transcribe_source).parameters:
                transcribe_kwargs["timing_progress"] = timing_progress
            transcript = self.transcription.transcribe_source(source_id, audio, profile_id, **transcribe_kwargs)
            metadata = json.loads(transcript.get("metadata_json") or "{}")
            stage = "Transcription complete"
            if metadata.get("device_fallback"):
                stage += " (CUDA unavailable; used CPU fallback)"
        # This is also the speaker track and the precise waveform for cuts.
        # PlaybackStorage reclaims it with other cold, recoverable cache files.
        self._set(job_id, stage=stage, progress=0.82)
        if target_stage == "codex_auto_clip":
            if self.codex_auto_clip_runner is None:
                raise JobError("Codex Auto Clip is not configured")
            self._check_cancelled(job_id)

            def report(stage_text: str, progress: float) -> None:
                self._check_cancelled(job_id)
                self._set(job_id, stage=stage_text, progress=max(0.83, min(0.97, progress)))

            def remember_session(session_id: str) -> None:
                latest = self.db.query_one("SELECT payload_json FROM processing_jobs WHERE id=?", (job_id,)) or {}
                try:
                    latest_payload = json.loads(latest.get("payload_json") or "{}")
                except (TypeError, json.JSONDecodeError):
                    latest_payload = dict(payload)
                latest_payload["codex_session_id"] = session_id
                self.db.execute(
                    "UPDATE processing_jobs SET payload_json=?,updated_at=CURRENT_TIMESTAMP WHERE id=?",
                    (json.dumps(latest_payload), job_id),
                )

            template_snapshot = payload.get("template_snapshot") or {}
            try:
                result = self.codex_auto_clip_runner(
                    source_id=source_id,
                    run_id=job_id,
                    profile_id=profile_id,
                    template_id=str(template_snapshot.get("id") or ""),
                    model=str(payload.get("model") or "gpt-sol"),
                    session_id=payload.get("codex_session_id"),
                    cancelled=lambda: self._cancelled(job_id),
                    progress=report,
                    on_session=remember_session,
                )
            finally:
                # Never leave clips hidden: whatever happened to the run,
                # anything it created becomes visible. Finished clips were
                # already released one by one; stragglers appear un-directed
                # rather than vanishing.
                self.db.execute("UPDATE clip_candidates SET building=0 WHERE run_id=?", (job_id,))
            self._check_cancelled(job_id)
            self._set(job_id, stage="Verifying source unchanged", progress=0.98)
            self.media.verify_source_sha(source_id, lambda: self._cancelled(job_id))
            self.db.execute("UPDATE sources SET status='ready',updated_at=CURRENT_TIMESTAMP WHERE id=?", (source_id,))
            final_result = {
                "target_stage": target_stage,
                "transcript_id": transcript["id"],
                **dict(result or {}),
            }
            # candidate_count includes previous runs. A completed job can
            # have nothing new, or produce clips that still need framing.
            stage = "Auto Clip finished"
            if "created_count" in final_result:
                created = int(final_result["created_count"] or 0)
                failures = len(final_result.get("direct_failures") or [])
                directed = int(final_result.get("directed_count", max(0, created - failures)) or 0)
                needs_review = max(created - directed, failures)
                if needs_review:
                    final_result["auto_clip_outcome"] = "partial"
                    stage = f"Auto Clip — {created} new, {directed} framed, {needs_review} to review"
                elif created:
                    final_result["auto_clip_outcome"] = "ready"
                    stage = f"Auto Clip ready — {created} new clip{'s' if created != 1 else ''}"
                else:
                    final_result["auto_clip_outcome"] = "empty"
                    stage = "Auto Clip finished — no new clips"
            self.db.execute(
                "UPDATE processing_jobs SET result_json=? WHERE id=?",
                (json.dumps(final_result), job_id),
            )
            self._set(job_id, status="completed", stage=stage, progress=1.0)
            return
        if target_stage in {"caption_clip", "auto_reframe"}:
            self._check_cancelled(job_id)
            auto_reframe = target_stage == "auto_reframe"
            source = self.media.read_source(source_id)
            speaker_warning = None
            if auto_reframe and needs_speaker_chunks(profile_id, self.db):
                report_speakers = lambda stage, value: self._set(job_id, stage=stage, progress=.80 + .025 * value)
                try:
                    if int(source['duration_ms']) <= 900_000:
                        self.ensure_clip_speaker_evidence(source_id, 0.0, int(source['duration_ms']) / 1000,
                            cancelled=lambda: self._cancelled(job_id), progress=report_speakers)
                    else:
                        self.ensure_speaker_evidence(source_id, cancelled=lambda: self._cancelled(job_id), progress=report_speakers)
                except UnreliableSpeakerEvidence:
                    self._check_cancelled(job_id)
                    speaker_warning = "Voice detection was unreliable. Used visual camera scenes and tracking; review speaker changes."
            self._set(
                job_id,
                stage="Building 9:16 camera scenes" if auto_reframe else "Preparing the captioned clip",
                progress=0.86 if auto_reframe else 0.88,
            )
            candidate = self.candidates.create_from_transcript_range(
                source_id,
                profile_id,
                0,
                int(source["duration_ms"]),
                template_snapshot=payload.get("template_snapshot"),
                caption_only=not auto_reframe,
                auto_reframe=auto_reframe,
            )
            tracking: dict[str, Any] | None = None
            scene_count = 0
            keyframe_count = 0
            if auto_reframe:
                if self.timelines is None or self.crop_suggestions is None:
                    raise JobError("automatic reframing is not configured")
                self._check_cancelled(job_id)
                timeline, revision = self.timelines.get_or_create(str(candidate["id"]))
                tracking_timeline = {
                    **timeline,
                    "layout": "center",
                    "output": {
                        **dict(timeline.get("output") or {}),
                        "format": "portrait_9_16",
                        "width": 1080,
                        "height": 1920,
                    },
                }
                tracking = self.crop_suggestions.suggest(
                    str(candidate["id"]), tracking_timeline, focus="auto", movement_speed="smooth",
                    **({"use_speaker_evidence": False} if speaker_warning else {}),
                )
                camera_scenes = _camera_scenes_from_suggestion(tracking)
                clip_start_s = float(timeline["clip_start"])
                clip_end_s = float(timeline["clip_end"])
                if clip_end_s - clip_start_s >= 12.0 and len(camera_scenes) <= 1:
                    # Same rule as Auto Clip's finisher: a long import must not
                    # come back as one solid chunk just because the analyser
                    # found no cuts or faces - chunk it at transcript speaker
                    # turns, or even ~7s beats.
                    from .codex_agent import CodexAgent

                    base_crop = dict(
                        camera_scenes[0]["crop"] if camera_scenes
                        else timeline.get("crop") or {"x": .5, "y": .5, "zoom": 1.0}
                    )
                    boundaries = CodexAgent._fallback_scene_boundaries(timeline, clip_start_s, clip_end_s)
                    camera_scenes = [
                        {
                            "id": f"scene-{index + 1}-{int(round(start * 1000))}",
                            "start": start,
                            "end": end,
                            "crop": dict(base_crop),
                            "source": "detected",
                        }
                        for index, (start, end) in enumerate(zip(boundaries, boundaries[1:]))
                    ]
                if camera_scenes:
                    from .codex_agent import CodexAgent

                    CodexAgent._punch_in_same_shot_reframes(camera_scenes, tracking)
                else:
                    camera_scenes = [{
                        "id": "scene-1-auto",
                        "start": clip_start_s,
                        "end": clip_end_s,
                        "crop": dict(timeline.get("crop") or {"x": .5, "y": .5, "zoom": 1.0}),
                        "source": "detected",
                    }]
                scene_count = len(camera_scenes)
                keyframe_count = sum(len(scene.get("keyframes") or []) for scene in camera_scenes)
                self._check_cancelled(job_id)
                _save_auto_reframe(
                    self.timelines, str(candidate["id"]), timeline,
                    {**tracking_timeline, "crop_keyframes": [], "camera_scenes": camera_scenes},
                    revision,
                )
            self._set(job_id, stage="Verifying source unchanged", progress=0.97)
            self.media.verify_source_sha(source_id, lambda: self._cancelled(job_id))
            self.db.execute("UPDATE sources SET status = 'ready', updated_at = CURRENT_TIMESTAMP WHERE id = ?", (source_id,))
            self.db.execute(
                "UPDATE processing_jobs SET result_json = ? WHERE id = ?",
                (json.dumps({
                    "target_stage": target_stage,
                    "candidate_count": 1,
                    "candidate_id": candidate["id"],
                    "transcript_id": transcript["id"],
                    **({
                        "scene_count": scene_count,
                        "keyframe_count": keyframe_count,
                        "tracking_usable": bool((tracking or {}).get("tracking_usable")),
                        **({"warnings": [speaker_warning]} if speaker_warning else {}),
                    } if auto_reframe else {}),
                }), job_id),
            )
            self._set(
                job_id,
                status="completed",
                stage=(f"Auto reframe ready — {scene_count} scene{'s' if scene_count != 1 else ''}"
                       + (" — review speaker changes" if speaker_warning else "")) if auto_reframe else "Captioned clip ready",
                progress=1.0,
            )
            return
        if target_stage == "transcript":
            self._check_cancelled(job_id)
            self._set(job_id, stage="Verifying source unchanged", progress=0.96)
            self.media.verify_source_sha(source_id, lambda: self._cancelled(job_id))
            self.db.execute("UPDATE sources SET status='ready',updated_at=CURRENT_TIMESTAMP WHERE id=?", (source_id,))
            self.db.execute(
                "UPDATE processing_jobs SET result_json=? WHERE id=?",
                (json.dumps({"target_stage": "transcript", "transcript_id": transcript["id"], "candidate_count": 0}), job_id),
            )
            self._set(job_id, status="completed", stage="Transcript ready", progress=1.0)
            return
        self._check_cancelled(job_id)
        self._set(job_id, stage="Ranking clip candidates", progress=0.86)
        candidates = self.candidates.generate_clip_candidates(
            source_id,
            profile_id,
            template_snapshot=payload.get("template_snapshot"),
        )
        self._set(job_id, stage="Verifying source unchanged", progress=0.97)
        self.media.verify_source_sha(source_id, lambda: self._cancelled(job_id))
        self.db.execute("UPDATE sources SET status = 'ready', updated_at = CURRENT_TIMESTAMP WHERE id = ?", (source_id,))
        self.db.execute(
            "UPDATE processing_jobs SET result_json = ? WHERE id = ?",
            (json.dumps({"target_stage": "candidates", "candidate_count": len(candidates), "transcript_id": transcript["id"]}), job_id),
        )
        self._set(job_id, status="completed", stage=f"Ready — {len(candidates)} candidates", progress=1.0)

    def _run_speaker_pipeline(self, job_id: str, job: dict[str, Any]) -> None:
        if self.speakers is None:
            raise JobError("local speaker identification is unavailable; rerun setup.ps1")
        payload = json.loads(job["payload_json"] or "{}")
        expected = payload.get("expected_speakers")
        expected_speakers = int(expected) if expected is not None else None
        self._check_cancelled(job_id)
        self._set(job_id, stage="Preparing local speaker models", progress=0.01)

        reported = [-1.0]
        def report(value: float) -> None:
            normalized = max(0.0, min(1.0, value))
            if normalized < 1 and normalized - reported[0] < .005:
                return
            reported[0] = normalized
            self._set(job_id, stage="Identifying speakers locally", progress=0.03 + 0.91 * normalized)

        if payload.get('scope') == 'clip':
            result = self.speakers.identify_range(
                str(job['source_id']), float(payload['clip_start']), float(payload['clip_end']),
                cancelled=lambda: self._cancelled(job_id), progress=report,
            )
        else:
            result = self.speakers.identify(
                str(job["source_id"]), expected_speakers,
                cancelled=lambda: self._cancelled(job_id), progress=report,
            )
        self._check_cancelled(job_id)
        self.db.execute("UPDATE processing_jobs SET result_json=? WHERE id=?", (json.dumps(result), job_id))
        self._set(job_id, status="completed", stage=f"Speakers ready — {result['speaker_count']} identified", progress=1.0)

    def _run_export(self, job_id: str, job: dict[str, Any]) -> None:
        payload = json.loads(job["payload_json"])
        export_id = str(payload["export_id"])
        self._check_cancelled(job_id)
        self.db.execute("UPDATE exports SET status = 'rendering', error = NULL WHERE id = ?", (export_id,))
        self._set(job_id, stage="Rendering 1080x1920 captions", progress=0.1)
        render = self.exports.render
        if "cancelled" in inspect.signature(render).parameters:
            output = render(export_id, cancelled=lambda: self._cancelled(job_id))
        else:
            # Preserve compatibility with small adapters used by integrations
            # that implemented the original one-argument render contract.
            output = render(export_id)
        self._check_cancelled(job_id)
        export = self.db.query_one("SELECT * FROM exports WHERE id = ?", (export_id,))
        self.db.execute("UPDATE exports SET status = 'completed', completed_at = CURRENT_TIMESTAMP WHERE id = ?", (export_id,))
        if export and not export["is_draft"]:
            self.db.execute(
                """UPDATE clip_candidates
                SET status = 'exported', updated_at = CURRENT_TIMESTAMP
                WHERE id = ? AND status IN ('new','reviewing','approved')""",
                (export["candidate_id"],),
            )
        self.db.execute("UPDATE processing_jobs SET result_json = ? WHERE id = ?", (json.dumps({"output_path": str(output)}), job_id))
        self._set(job_id, status="completed", stage="Export complete", progress=1.0)

    def _run_moment_index(self, job_id: str, job: dict[str, Any]) -> None:
        if self.moment_index_runner is None:
            raise JobError("moment indexing is not available")
        payload = json.loads(job["payload_json"] or "{}")
        self._check_cancelled(job_id)
        self._set(job_id, stage="Starting a full read of the episode", progress=0.02)

        def report(stage: str, progress: float) -> None:
            self._check_cancelled(job_id)
            self._set(job_id, stage=stage, progress=max(0.0, min(0.99, float(progress))))

        result = self.moment_index_runner(
            source_id=str(job["source_id"]),
            profile_id=str(payload.get("profile_id") or ""),
            model=str(payload.get("model") or "claude-opus"),
            cancelled=lambda: self._cancelled(job_id),
            progress=report,
        )
        self._check_cancelled(job_id)
        self.db.execute("UPDATE processing_jobs SET result_json = ? WHERE id = ?", (json.dumps(result), job_id))
        self._set(job_id, status="completed", stage=f"Moment index ready — {int(result.get('moment_count') or 0)} moments", progress=1.0)

    def _run_finish_clip(self, job_id: str, job: dict[str, Any]) -> None:
        payload = json.loads(job["payload_json"] or "{}")
        candidate_id = str(payload.get("candidate_id") or "")
        if not candidate_id:
            raise JobError("finish job is missing its clip")

        def report(stage: str, progress: float) -> None:
            self._check_cancelled(job_id)
            self._set(job_id, stage=stage, progress=max(0.0, min(0.99, float(progress))))

        try:
            self._check_cancelled(job_id)
            if self.clip_finisher is None:
                result: dict[str, Any] = {"directed": False, "warning": "camera direction is unavailable; the clip keeps its template framing"}
            else:
                self._set(job_id, stage="Framing the clip", progress=0.05)
                result = self.clip_finisher(candidate_id=candidate_id, profile_id=str(payload.get("profile_id") or ""),
                                            cancelled=lambda: self._cancelled(job_id), progress=report)
            self._check_cancelled(job_id)
        finally:
            # Finished, failed or interrupted: the clip must never stay hidden.
            self.db.execute("UPDATE clip_candidates SET building=0, updated_at=CURRENT_TIMESTAMP WHERE id=?", (candidate_id,))
        self.db.execute("UPDATE processing_jobs SET result_json = ? WHERE id = ?", (json.dumps({"candidate_id": candidate_id, **result}), job_id))
        self._set(job_id, status="completed", stage="Clip ready", progress=1.0)

    def _run_montage(self, job_id: str, job: dict[str, Any]) -> None:
        if self.montages is None:
            raise JobError("montage rendering is not available")
        montage_id = self._montage_id(job)
        if not montage_id:
            raise JobError("montage job is missing its montage id")
        self._check_cancelled(job_id)
        payload = json.loads(job["payload_json"])
        self._mark_montage(job, "rendering")
        self._set(job_id, stage="Preparing montage", progress=0.02)

        def report(stage: str, progress: float) -> None:
            self._check_cancelled(job_id)
            self._set(job_id, stage=stage, progress=max(0.0, min(0.99, float(progress))))

        if payload.get("op") == "extend":
            result = self.montages.extend(
                montage_id,
                int(payload.get("piece_index") or 0),
                float(payload.get("before_s") or 0.0),
                float(payload.get("after_s") or 0.0),
                cancelled=lambda: self._cancelled(job_id),
                progress=report,
            )
            self._check_cancelled(job_id)
            self.db.execute("UPDATE processing_jobs SET result_json = ? WHERE id = ?", (json.dumps(result), job_id))
            self._set(job_id, status="completed", stage=f"Part {int(payload.get('piece_index') or 0) + 1} extended", progress=1.0)
            self._mark_montage(job, "completed")
            return
        output = self.montages.render(montage_id, cancelled=lambda: self._cancelled(job_id), progress=report)
        self._check_cancelled(job_id)
        self.db.execute("UPDATE processing_jobs SET result_json = ? WHERE id = ?", (json.dumps({"output_path": str(output)}), job_id))
        # Finish the job first so a reader that sees the montage completed
        # never sees a stale in-progress percentage beside it.
        self._set(job_id, status="completed", stage="Montage complete", progress=1.0)
        self._mark_montage(job, "completed")

    def get_job(self, job_id: str) -> dict[str, Any]:
        job = self.db.query_one("SELECT * FROM processing_jobs WHERE id = ?", (job_id,))
        if not job:
            raise JobError("job not found")
        return job

    def list_jobs(self, *, bounded_recent: Optional[int] = None) -> list[dict[str, Any]]:
        # Export progress is exposed through the exports collection. Returning
        # the backing processing job here as well produces duplicate UI cards.
        if bounded_recent is not None:
            limit = max(1, int(bounded_recent))
            return self.db.query_all(
                """SELECT * FROM (
                     SELECT * FROM processing_jobs
                     WHERE kind <> 'export' AND status IN ('queued','running','paused','failed')
                     UNION ALL
                     SELECT * FROM (
                       SELECT * FROM processing_jobs
                       WHERE kind <> 'export' AND status NOT IN ('queued','running','paused','failed')
                       ORDER BY created_at DESC LIMIT ?
                     )
                   ) ORDER BY created_at DESC""",
                (limit,),
            )
        return self.db.query_all("SELECT * FROM processing_jobs WHERE kind <> 'export' ORDER BY created_at DESC")

    def cancel(self, job_id: str) -> dict[str, Any]:
        job = self.get_job(job_id)
        if job["status"] in {"completed", "failed", "cancelled"}:
            return job
        if job.get("pause_requested") and job["status"] == "queued":
            self._clear_step(job_id)
            with self.db.transaction() as connection:
                connection.execute(
                    """UPDATE processing_jobs SET status='cancelled', stage='cancelled', cancel_requested=1,
                    pause_requested=0, completed_at=CURRENT_TIMESTAMP, updated_at=CURRENT_TIMESTAMP WHERE id=?""",
                    (job_id,),
                )
                if job["kind"] == "export":
                    payload = json.loads(job["payload_json"])
                    connection.execute("UPDATE exports SET status='cancelled' WHERE id=?", (payload["export_id"],))
            if job["kind"] == "montage":
                self._mark_montage(job, "cancelled")
            if job["kind"] == "process_source" and job["source_id"]:
                self._settle_source_status(str(job["source_id"]))
            self._release_building_for_job(job)
            return self.get_job(job_id)
        self.db.execute("UPDATE processing_jobs SET cancel_requested = 1, pause_requested = 0, updated_at = CURRENT_TIMESTAMP WHERE id = ?", (job_id,))
        return self.get_job(job_id)

    def pause(self, job_id: str) -> dict[str, Any]:
        job = self.get_job(job_id)
        if job["status"] in {"completed", "failed", "cancelled"}:
            raise JobError("completed, failed or cancelled jobs cannot be paused")
        if job.get("pause_requested"):
            return job
        with self.db.transaction() as connection:
            cur = connection.execute(
                "UPDATE processing_jobs SET pause_requested=1, stage='Paused', updated_at=CURRENT_TIMESTAMP WHERE id=? AND status='queued'",
                (job_id,),
            )
            if cur.rowcount == 0:
                connection.execute(
                    "UPDATE processing_jobs SET pause_requested=1, stage='Pausing at a safe checkpoint', updated_at=CURRENT_TIMESTAMP WHERE id=? AND status='running'",
                    (job_id,),
                )
        return self.get_job(job_id)

    def resume(self, job_id: str) -> dict[str, Any]:
        job = self.get_job(job_id)
        if not job.get("pause_requested"):
            raise JobError("job is not paused")
        if not str(job.get("stage") or "").startswith("Paused") or job["status"] != "queued":
            raise JobError("job is still pausing; wait for the safe checkpoint")
        self.db.execute(
            """UPDATE processing_jobs SET status='queued', stage='resuming', pause_requested=0,
            cancel_requested=0, error=NULL, completed_at=NULL, updated_at=CURRENT_TIMESTAMP WHERE id=?""",
            (job_id,),
        )
        if job["kind"] == "export":
            payload = json.loads(job["payload_json"])
            self.db.execute("UPDATE exports SET status='queued', error=NULL WHERE id=?", (payload["export_id"],))
        self._submit_after_current(job_id)
        return self.get_job(job_id)

    def retry(self, job_id: str) -> dict[str, Any]:
        job = self.get_job(job_id)
        if job["status"] not in {"failed", "cancelled"}:
            raise JobError("only failed or cancelled jobs can be retried")
        self.db.execute(
            "UPDATE processing_jobs SET status = 'queued', stage = 'resuming', cancel_requested = 0, pause_requested = 0, error = NULL, completed_at = NULL, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (job_id,),
        )
        if job["kind"] == "process_source" and job["source_id"]:
            self.db.execute("UPDATE sources SET status = 'processing', updated_at = CURRENT_TIMESTAMP WHERE id = ?", (job["source_id"],))
        if job["kind"] == "export":
            payload = json.loads(job["payload_json"])
            self.db.execute("UPDATE exports SET status = 'queued', error = NULL WHERE id = ?", (payload["export_id"],))
        if job["kind"] == "montage":
            self._mark_montage(job, "queued")
        self._submit(job_id)
        return self.get_job(job_id)

    def shutdown(self, timeout_seconds: float = 3.0) -> None:
        if self._closing.is_set():
            return
        self._closing.set()
        with self._lock:
            futures = list(self._futures.values())
        self.executor.shutdown(wait_for_threads=False, cancel_futures=True)
        self.caption_executor.shutdown(wait_for_threads=False, cancel_futures=True)
        self.speaker_executor.shutdown(wait_for_threads=False, cancel_futures=True)
        self.index_executor.shutdown(wait_for_threads=False, cancel_futures=True)
        self.finish_executor.shutdown(wait_for_threads=False, cancel_futures=True)
        self.export_executor.shutdown(wait_for_threads=False, cancel_futures=True)
        # FFmpeg jobs normally acknowledge the event within the 100 ms polling
        # interval. Native work that cannot cooperate must not hold up process
        # exit; daemon workers are safe to abandon during interpreter teardown.
        wait([future for future in futures if not future.done()], timeout=max(0.0, timeout_seconds))
