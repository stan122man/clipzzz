"""Montages: several moments from many episodes turned into ONE editable clip.

A montage is an ordered list of ordinary clip candidates, usually picked by
the chat agent from different episodes. Building it:

1. cuts every chosen moment (honouring that clip's cuts and scene order) out
   of its episode into a matching intermediate piece;
2. joins the pieces into one local "montage source" video that Clipzzz then
   imports exactly like an episode (proxy, waveform);
3. writes that source's transcript from the original episode transcripts,
   with every word shifted onto the montage timeline (no re-transcription);
4. creates one clip candidate spanning the whole montage and lets the
   deterministic Auto Clip director split it into camera scenes.

The result is a normal clip in the editor: scenes can be reordered, recropped
and recaptioned, and it exports through the ordinary export pipeline. Any
part can later be extended with more of its own episode: the montage source
is rebuilt, the same source row is re-pointed at the new file, and the clip's
timeline is shifted around the inserted footage so edits survive.
"""

from __future__ import annotations

import json
import os
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Optional
from uuid import NAMESPACE_URL, uuid4, uuid5

from ..config import AppConfig
from ..db import Database
from ..domain import SourceFingerprint, canonical_json, ms_to_seconds, seconds_to_ms
from .candidates import CandidateError, CandidateService
from .exports import ExportError, ExportService, _relative_cuts, _sequence_segments, safe_filename, verify_source_for_export
from .media import CancelledError, MediaError, MediaService, audio_stream_index, probe_media, run_cancellable, sha256_file, stat_fingerprint, verify_unchanged, _parse_rate
from .timelines import RevisionConflict, TimelineService


class MontageError(RuntimeError):
    pass


MIN_CLIPS = 2
MAX_CLIPS = 60
MAX_EXTEND_SECONDS = 120.0

ProgressCallback = Callable[[str, float], None]


@dataclass(frozen=True)
class Piece:
    """One continuous stretch of an episode that plays inside the montage."""

    index: int
    candidate_id: str
    source: Mapping[str, Any]
    start_s: float
    end_s: float
    revision: int

    @property
    def duration(self) -> float:
        return self.end_s - self.start_s


@dataclass(frozen=True)
class TargetFormat:
    width: int
    height: int
    fps: int


def _concat_entry(path: Path) -> str:
    # The concat demuxer reads single-quoted paths; a literal quote inside a
    # path must be closed, escaped and reopened.
    escaped = str(path).replace("'", "'\\''")
    return f"file '{escaped}'\n"


def _normalize_word(text: str) -> str:
    return "".join(character for character in text.casefold() if character.isalnum())


def shift_timeline(
    timeline: Mapping[str, Any],
    piece_start: float,
    piece_end: float,
    delta_before: float,
    delta_after: float,
    added_words: list[Mapping[str, Any]],
) -> dict[str, Any]:
    """Re-time a montage clip around footage inserted into one of its parts.

    ``piece_start``/``piece_end`` are the part's current bounds on the clip's
    timeline. ``delta_before`` seconds are inserted at ``piece_start`` and
    ``delta_after`` seconds after ``piece_end``. Everything the human edited —
    camera scenes, cuts, captions, overlays, music — keeps its place relative
    to the footage it was made for; the scenes adjoining the insertions grow
    to cover the new footage, and ``added_words`` join the captions.
    """

    shifted = json.loads(json.dumps(timeline))
    total = delta_before + delta_after
    a, b = float(piece_start), float(piece_end)
    epsilon = 0.0015

    def map_start(value: float) -> float:
        if value >= b - epsilon:
            return value + total
        if value >= a - epsilon:
            return value + delta_before
        return value

    def map_end(value: float) -> float:
        if value > b + epsilon:
            return value + total
        if value > a + epsilon:
            return value + delta_before
        return value

    def map_range(item: dict[str, Any]) -> None:
        if isinstance(item.get("start"), (int, float)) and isinstance(item.get("end"), (int, float)):
            item["start"] = round(map_start(float(item["start"])), 3)
            item["end"] = round(map_end(float(item["end"])), 3)

    clip_start = float(shifted["clip_start"])
    shifted["clip_end"] = round(float(shifted["clip_end"]) + total, 3)
    new_end = float(shifted["clip_end"])

    for key, value in list(shifted.items()):
        if key in {"camera_scenes", "captions"} or not isinstance(value, list):
            continue
        for item in value:
            if isinstance(item, dict):
                map_range(item)
                if isinstance(item.get("time"), (int, float)):
                    item["time"] = round(map_start(float(item["time"])), 3)

    scenes = [scene for scene in shifted.get("camera_scenes") or [] if isinstance(scene, dict)]
    for scene in scenes:
        orig_start = float(scene.get("start", 0.0)) if isinstance(scene.get("start"), (int, float)) else 0.0
        orig_end = float(scene.get("end", orig_start)) if isinstance(scene.get("end"), (int, float)) else orig_start
        if orig_end <= a + epsilon:
            scene_shift = 0.0
        elif orig_start >= b - epsilon:
            scene_shift = total
        else:
            scene_shift = delta_before
        map_range(scene)
        new_scene_start = float(scene.get("start", 0.0)) if isinstance(scene.get("start"), (int, float)) else 0.0
        new_scene_end = float(scene.get("end", new_scene_start)) if isinstance(scene.get("end"), (int, float)) else new_scene_start
        for frame in scene.get("keyframes") or []:
            if isinstance(frame, dict) and isinstance(frame.get("time"), (int, float)):
                shifted_time = float(frame["time"]) + scene_shift
                shifted_time = max(new_scene_start, min(new_scene_end, shifted_time))
                frame["time"] = round(shifted_time, 3)
    scenes.sort(key=lambda scene: (float(scene["start"]), float(scene["end"])))
    if scenes:
        # Close the gaps the insertions opened: footage added before a part
        # belongs to the part's first scene, footage added after it to the
        # part's last scene, so a neighbouring part's framing never bleeds in.
        if float(scenes[0]["start"]) > clip_start + epsilon:
            scenes[0]["start"] = round(clip_start, 3)
        for previous, current in zip(scenes, scenes[1:]):
            gap_start = float(previous["end"])
            gap_end = float(current["start"])
            if gap_end - gap_start <= epsilon:
                continue
            if abs(gap_start - a) <= epsilon and delta_before > 0:
                current["start"] = round(gap_start, 3)
            else:
                previous["end"] = round(gap_end, 3)
        if float(scenes[-1]["end"]) < new_end - epsilon:
            scenes[-1]["end"] = round(new_end, 3)
        shifted["camera_scenes"] = scenes

    captions = shifted.get("captions")
    if isinstance(captions, dict):
        words = [word for word in captions.get("words") or [] if isinstance(word, dict)]
        for word in words:
            map_range(word)
        existing_ids = {str(word.get("id")) for word in words}
        for word in added_words:
            if str(word.get("id")) in existing_ids:
                continue
            entry: dict[str, Any] = {
                "id": str(word["id"]),
                "text": str(word["text"]),
                "originalText": str(word["text"]),
                "start": round(float(word["start"]), 3),
                "end": round(float(word["end"]), 3),
                "lineBreakAfter": False,
            }
            if word.get("confidence") is not None:
                entry["confidence"] = word["confidence"]
            if word.get("speaker"):
                entry["speaker"] = str(word["speaker"])
            words.append(entry)
        words.sort(key=lambda word: (float(word["start"]), float(word["end"])))
        captions["words"] = words
    return shifted


class MontageService:
    def __init__(
        self,
        db: Database,
        config: AppConfig,
        exports: ExportService,
        timelines: TimelineService,
        media: MediaService,
        candidates: CandidateService,
    ) -> None:
        self.db = db
        self.config = config
        self.exports = exports
        self.timelines = timelines
        self.media = media
        self.candidates = candidates
        # Deterministic clip finisher (the Auto Clip pipeline). Wired by the
        # application once the agent layer exists; without it the montage
        # clip is created with a single default camera scene.
        self.direct_clip: Optional[Callable[[str], Any]] = None

    # ----------------------------------------------------------------- reads

    def get(self, montage_id: str) -> dict[str, Any]:
        row = self.db.query_one("SELECT * FROM montages WHERE id = ?", (montage_id,))
        if not row:
            raise MontageError("montage not found")
        return dict(row)

    def for_candidate(self, candidate_id: str) -> Optional[dict[str, Any]]:
        row = self.db.query_one(
            "SELECT * FROM montages WHERE candidate_id = ? ORDER BY created_at DESC LIMIT 1", (candidate_id,),
        )
        return dict(row) if row else None

    def list(self, profile_id: Optional[str] = None, limit: int = 100) -> list[dict[str, Any]]:
        bounded = max(1, min(500, int(limit)))
        if profile_id:
            rows = self.db.query_all(
                "SELECT * FROM montages WHERE profile_id = ? ORDER BY created_at DESC, rowid DESC LIMIT ?",
                (profile_id, bounded),
            )
        else:
            rows = self.db.query_all("SELECT * FROM montages ORDER BY created_at DESC, rowid DESC LIMIT ?", (bounded,))
        return [dict(row) for row in rows]

    @staticmethod
    def candidate_ids(row: Mapping[str, Any]) -> list[str]:
        try:
            values = json.loads(row.get("candidate_ids_json") or "[]")
        except (TypeError, json.JSONDecodeError):
            return []
        return [str(item) for item in values if isinstance(item, str)]

    def stored_pieces(self, row: Mapping[str, Any]) -> list[dict[str, Any]]:
        try:
            values = json.loads(row.get("pieces_json") or "[]")
        except (TypeError, json.JSONDecodeError):
            values = []
        pieces = [dict(item) for item in values if isinstance(item, dict)]
        if pieces or not row.get("source_id"):
            return pieces
        # Montages built before their parts were recorded still carry the
        # same facts in the transcript they wrote; adopt them from there.
        transcript = self.db.query_one("SELECT metadata_json FROM transcripts WHERE source_id = ?", (row["source_id"],))
        try:
            metadata = json.loads(transcript["metadata_json"]) if transcript else {}
        except (TypeError, json.JSONDecodeError):
            metadata = {}
        assembled = metadata.get("assembled_from") if isinstance(metadata, Mapping) else None
        recovered = [
            {
                "candidate_id": str(item.get("candidate_id") or ""),
                "source_id": str(item.get("source_id") or ""),
                "start_s": float(item.get("start_s") or 0.0),
                "end_s": float(item.get("end_s") or 0.0),
                "revision": 0,
            }
            for item in (assembled or [])
            if isinstance(item, Mapping) and item.get("source_id")
        ]
        if recovered:
            self.db.execute(
                "UPDATE montages SET pieces_json = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (json.dumps(recovered), row["id"]),
            )
        return recovered

    def clip_duration(self, candidate_id: str) -> float:
        """Seconds the clip occupies in playback: its range minus any cuts."""

        timeline_row = self.db.query_one("SELECT data_json FROM edit_timelines WHERE candidate_id = ?", (candidate_id,))
        if timeline_row:
            try:
                timeline = json.loads(timeline_row["data_json"])
            except (TypeError, json.JSONDecodeError):
                timeline = None
            if isinstance(timeline, Mapping) and "clip_start" in timeline and "clip_end" in timeline:
                total = float(timeline["clip_end"]) - float(timeline["clip_start"])
                removed = sum(end - start for start, end in _relative_cuts(timeline))
                return max(0.0, total - removed)
        candidate = self.db.query_one("SELECT start_ms, end_ms FROM clip_candidates WHERE id = ?", (candidate_id,))
        if not candidate:
            return 0.0
        return max(0.0, (int(candidate["end_ms"]) - int(candidate["start_ms"])) / 1000.0)

    def clip_durations(self, candidate_ids: Iterable[str]) -> dict[str, float]:
        """``clip_duration`` for many clips at once; unknown clips are left out.

        List views poll this, so SQLite hands back only the three timeline
        fields the length depends on instead of one query and one full
        timeline parse per clip.
        """

        unique = list(dict.fromkeys(candidate_ids))
        durations: dict[str, float] = {}
        for offset in range(0, len(unique), 500):
            chunk = unique[offset:offset + 500]
            rows = self.db.query_all(
                f"""SELECT c.id, c.start_ms, c.end_ms, t.id AS timeline_id,
                           json_valid(t.data_json) AS timeline_valid,
                           CASE WHEN json_valid(t.data_json) THEN json_type(t.data_json, '$.clip_start') END AS start_type,
                           CASE WHEN json_valid(t.data_json) THEN json_type(t.data_json, '$.clip_end') END AS end_type,
                           CASE WHEN json_valid(t.data_json)
                                THEN json_extract(t.data_json, '$.clip_start', '$.clip_end', '$.cuts') END AS span_json
                    FROM clip_candidates c
                    LEFT JOIN edit_timelines t ON t.candidate_id = c.id
                    WHERE c.id IN ({','.join('?' for _ in chunk)})""",
                chunk,
            )
            for row in rows:
                if row["timeline_id"] is not None and not row["timeline_valid"]:
                    # Python and SQLite disagree on a few malformed documents;
                    # the single-clip path stays the authority for those.
                    durations[row["id"]] = self.clip_duration(row["id"])
                    continue
                if row["start_type"] is not None and row["end_type"] is not None:
                    clip_start, clip_end, cuts = json.loads(row["span_json"])
                    timeline = {"clip_start": clip_start, "clip_end": clip_end, "cuts": cuts}
                    total = float(clip_end) - float(clip_start)
                    removed = sum(end - start for start, end in _relative_cuts(timeline))
                    durations[row["id"]] = max(0.0, total - removed)
                    continue
                durations[row["id"]] = max(0.0, (int(row["end_ms"]) - int(row["start_ms"])) / 1000.0)
        return durations

    def describe_pieces(self, row: Mapping[str, Any]) -> list[dict[str, Any]]:
        """Parts of a built montage on the clip's timeline, with extension room."""

        described: list[dict[str, Any]] = []
        cursor = 0.0
        for index, piece in enumerate(self.stored_pieces(row)):
            source = self.db.query_one("SELECT id, filename, duration_ms FROM sources WHERE id = ?", (piece.get("source_id"),)) or {}
            candidate = self.db.query_one("SELECT title FROM clip_candidates WHERE id = ?", (piece.get("candidate_id"),)) or {}
            origin_start = float(piece.get("start_s") or 0.0)
            origin_end = float(piece.get("end_s") or 0.0)
            duration = max(0.0, origin_end - origin_start)
            source_duration = float(int(source.get("duration_ms") or 0)) / 1000.0
            described.append({
                "index": index,
                "candidate_id": piece.get("candidate_id"),
                "title": str(candidate.get("title") or f"Part {index + 1}"),
                "source_id": piece.get("source_id"),
                "source_name": str(source.get("filename") or "") or None,
                "origin_start": round(origin_start, 3),
                "origin_end": round(origin_end, 3),
                "start": round(cursor, 3),
                "end": round(cursor + duration, 3),
                "max_before": round(min(MAX_EXTEND_SECONDS, origin_start), 3),
                "max_after": round(min(MAX_EXTEND_SECONDS, max(0.0, source_duration - origin_end)) if source_duration else MAX_EXTEND_SECONDS, 3),
            })
            cursor += duration
        return described

    def piece_context(self, montage_id: str, piece_index: int, before_s: float, after_s: float) -> dict[str, Any]:
        """Episode transcript words just before and after one part (origin times)."""

        row = self.get(montage_id)
        pieces = self.describe_pieces(row)
        if piece_index < 0 or piece_index >= len(pieces):
            raise MontageError("that montage part does not exist")
        piece = pieces[piece_index]
        before = max(0.0, min(float(before_s), float(piece["max_before"])))
        after = max(0.0, min(float(after_s), float(piece["max_after"])))
        transcript = self.db.query_one("SELECT id FROM transcripts WHERE source_id = ?", (piece["source_id"],))
        words_before: list[dict[str, Any]] = []
        words_after: list[dict[str, Any]] = []
        if transcript:
            origin_start_ms = seconds_to_ms(piece["origin_start"])
            origin_end_ms = seconds_to_ms(piece["origin_end"])
            rows = self.db.query_all(
                """SELECT w.id, w.start_ms, w.end_ms, w.text, s.label AS speaker FROM transcript_words w
                   LEFT JOIN speakers s ON s.id = w.speaker_id
                   WHERE w.transcript_id = ? AND w.end_ms > ? AND w.start_ms < ? ORDER BY w.ordinal""",
                (transcript["id"], origin_start_ms - seconds_to_ms(before), origin_end_ms + seconds_to_ms(after)),
            )
            for item in rows:
                midpoint = (int(item["start_ms"]) + int(item["end_ms"])) / 2
                entry = {
                    "id": item["id"],
                    "start": ms_to_seconds(int(item["start_ms"])),
                    "end": ms_to_seconds(int(item["end_ms"])),
                    "text": item["text"],
                    "speaker": item.get("speaker"),
                }
                if midpoint < origin_start_ms:
                    words_before.append(entry)
                elif midpoint > origin_end_ms:
                    words_after.append(entry)
        return {**piece, "before": words_before, "after": words_after, "window_before": before, "window_after": after}

    # ---------------------------------------------------------------- writes

    def _sources_dir(self) -> Path:
        directory = (self.config.data_dir / "montage-sources").resolve()
        directory.mkdir(parents=True, exist_ok=True)
        return directory

    def _reserve_source_path(self, title: str) -> Path:
        directory = self._sources_dir()
        name = safe_filename(title, "Montage")
        output = directory / f"{name}.mp4"
        counter = 2
        while output.exists() or self.db.query_one("SELECT id FROM montages WHERE output_path = ?", (str(output),)):
            output = directory / f"{name}-{counter}.mp4"
            counter += 1
        return output

    def create(
        self,
        profile_id: str,
        title: str,
        candidate_ids: list[str],
        *,
        actor: str = "agent",
        auto_direct: bool = True,
    ) -> tuple[dict[str, Any], str]:
        """Record a montage and its build job. The job is not submitted here."""

        if actor not in {"human_ui", "agent", "system"}:
            raise MontageError("invalid montage actor")
        profile = self.db.query_one("SELECT * FROM page_profiles WHERE id = ?", (profile_id,))
        if not profile:
            raise MontageError("profile not found")
        cleaned_title = " ".join(str(title or "").split()).strip()[:120] or "Montage"
        ordered: list[str] = []
        for value in candidate_ids or []:
            candidate_id = str(value or "").strip()
            if candidate_id and candidate_id not in ordered:
                ordered.append(candidate_id)
        if len(ordered) < MIN_CLIPS:
            raise MontageError(f"a montage needs at least {MIN_CLIPS} different clips")
        if len(ordered) > MAX_CLIPS:
            raise MontageError(f"a montage can join at most {MAX_CLIPS} clips")
        for candidate_id in ordered:
            candidate = self.db.query_one("SELECT id, profile_id FROM clip_candidates WHERE id = ?", (candidate_id,))
            if not candidate:
                raise MontageError(f"clip {candidate_id} was not found")
            if str(candidate["profile_id"]) != profile_id:
                raise MontageError(f"clip {candidate_id} belongs to a different page than {profile_id}")
        output = self._reserve_source_path(cleaned_title)
        montage_id = f"montage-{uuid4().hex}"
        job_id = f"job-{uuid4().hex}"
        settings = {"auto_direct": bool(auto_direct)}
        with self.db.transaction() as connection:
            connection.execute(
                "INSERT INTO processing_jobs(id, source_id, kind, status, stage, payload_json) VALUES (?, NULL, 'montage', 'queued', ?, ?)",
                (job_id, "Waiting to build montage", json.dumps({"montage_id": montage_id, "profile_id": profile_id, "op": "build"})),
            )
            connection.execute(
                """INSERT INTO montages(id, profile_id, title, candidate_ids_json, status, job_id, output_path, settings_json, created_by)
                   VALUES (?, ?, ?, ?, 'queued', ?, ?, ?, ?)""",
                (montage_id, profile_id, cleaned_title, json.dumps(ordered), job_id, str(output), json.dumps(settings), actor),
            )
        return self.get(montage_id), job_id

    def requeue(self, montage_id: str) -> tuple[dict[str, Any], str]:
        """Retry a montage build that failed or was cancelled."""

        row = self.get(montage_id)
        if row["status"] in {"queued", "rendering"}:
            job = self.db.query_one("SELECT status FROM processing_jobs WHERE id = ?", (row["job_id"],)) if row.get("job_id") else None
            if job and job["status"] in {"queued", "running"}:
                return row, str(row["job_id"])
        if row["status"] == "completed":
            raise MontageError("this montage is already a clip; edit it in the editor, or ask for a new montage")
        for candidate_id in self.candidate_ids(row):
            if not self.db.query_one("SELECT id FROM clip_candidates WHERE id = ?", (candidate_id,)):
                raise MontageError(f"clip {candidate_id} no longer exists; make a new montage without it")
        job_id = f"job-{uuid4().hex}"
        with self.db.transaction() as connection:
            connection.execute(
                "INSERT INTO processing_jobs(id, source_id, kind, status, stage, payload_json) VALUES (?, NULL, 'montage', 'queued', ?, ?)",
                (job_id, "Waiting to build montage", json.dumps({"montage_id": montage_id, "profile_id": row["profile_id"], "op": "build"})),
            )
            connection.execute(
                """UPDATE montages SET status = 'queued', job_id = ?, error = NULL,
                   completed_at = NULL, updated_at = CURRENT_TIMESTAMP WHERE id = ?""",
                (job_id, montage_id),
            )
        return self.get(montage_id), job_id

    def queue_extend(self, montage_id: str, piece_index: int, before_s: float, after_s: float) -> tuple[dict[str, Any], str]:
        """Record a job that adds footage to one part of a finished montage."""

        row = self.get(montage_id)
        if row["status"] != "completed" or not row.get("candidate_id"):
            raise MontageError("the montage must finish building before a part can be extended")
        pieces = self.describe_pieces(row)
        if piece_index < 0 or piece_index >= len(pieces):
            raise MontageError("that montage part does not exist")
        piece = pieces[piece_index]
        before = round(max(0.0, min(float(before_s), float(piece["max_before"]))), 3)
        after = round(max(0.0, min(float(after_s), float(piece["max_after"]))), 3)
        if before < 0.1 and after < 0.1:
            raise MontageError("choose at least a tenth of a second to add")
        job = self.db.query_one("SELECT status FROM processing_jobs WHERE id = ?", (row["job_id"],)) if row.get("job_id") else None
        if job and job["status"] in {"queued", "running"}:
            raise MontageError("wait for the current montage job to finish first")
        if self.db.query_one(
            "SELECT id FROM exports WHERE candidate_id = ? AND status IN ('queued','rendering') LIMIT 1", (row["candidate_id"],),
        ):
            raise MontageError("this montage clip is exporting; wait for the export to finish before extending it")
        job_id = f"job-{uuid4().hex}"
        payload = {
            "montage_id": montage_id, "profile_id": row["profile_id"], "op": "extend",
            "piece_index": int(piece_index), "before_s": before, "after_s": after,
        }
        with self.db.transaction() as connection:
            connection.execute(
                "INSERT INTO processing_jobs(id, source_id, kind, status, stage, payload_json) VALUES (?, NULL, 'montage', 'queued', ?, ?)",
                (job_id, f"Waiting to extend part {piece_index + 1}", json.dumps(payload)),
            )
            connection.execute(
                "UPDATE montages SET job_id = ?, error = NULL, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (job_id, montage_id),
            )
        return self.get(montage_id), job_id

    def delete(self, montage_id: str) -> None:
        """Forget a montage record. Its clip and source stay in the library."""

        row = self.get(montage_id)
        if row["status"] in {"queued", "rendering"}:
            raise MontageError("cancel the montage build before removing it")
        self.db.execute("DELETE FROM montages WHERE id = ?", (montage_id,))
        self._clear_pieces(montage_id)

    def set_status(self, montage_id: str, status: str, *, error: Optional[str] = None, duration_ms: Optional[int] = None) -> None:
        if status not in {"queued", "rendering", "completed", "failed", "cancelled"}:
            raise MontageError("invalid montage status")
        completed = "CURRENT_TIMESTAMP" if status == "completed" else "NULL"
        self.db.execute(
            f"""UPDATE montages SET status = ?, error = ?, duration_ms = COALESCE(?, duration_ms),
                completed_at = {completed}, updated_at = CURRENT_TIMESTAMP WHERE id = ?""",
            (status, error, duration_ms, montage_id),
        )

    # ---------------------------------------------------------------- pieces

    def _pieces_dir(self, montage_id: str) -> Path:
        return self.config.cache_dir / "montages" / safe_filename(montage_id, "montage")

    def _clear_pieces(self, montage_id: str) -> None:
        directory = self._pieces_dir(montage_id)
        if not directory.is_dir():
            return
        for item in directory.iterdir():
            try:
                item.unlink()
            except OSError:
                pass
        try:
            directory.rmdir()
        except OSError:
            pass

    def _clip_pieces(self, candidate_ids: list[str]) -> list[Piece]:
        """Every visible stretch of every chosen clip, in montage order."""

        pieces: list[Piece] = []
        for candidate_id in candidate_ids:
            candidate = self.db.query_one("SELECT * FROM clip_candidates WHERE id = ?", (candidate_id,))
            if not candidate:
                raise MontageError(f"clip {candidate_id} no longer exists")
            source = self.db.query_one("SELECT * FROM sources WHERE id = ?", (candidate["source_id"],))
            if not source:
                raise MontageError(f"the episode behind clip {candidate['title']} is missing")
            timeline, revision = self.timelines.get_or_create(candidate_id)
            fps_num = int(source.get("fps_num") or 0)
            fps_den = int(source.get("fps_den") or 1)
            source_fps = fps_num / fps_den if fps_num > 0 and fps_den > 0 else None
            clip_start = float(timeline["clip_start"])
            cuts = _relative_cuts(timeline, source_fps)
            for source_start, source_end, _out_start, _out_end in _sequence_segments(timeline, cuts):
                if source_end - source_start < 0.05:
                    continue
                pieces.append(Piece(
                    index=len(pieces),
                    candidate_id=candidate_id,
                    source=dict(source),
                    start_s=clip_start + source_start,
                    end_s=clip_start + source_end,
                    revision=revision,
                ))
        if not pieces:
            raise MontageError("the chosen clips have no visible footage to join")
        return pieces

    def _stored_to_pieces(self, stored: list[Mapping[str, Any]]) -> list[Piece]:
        pieces: list[Piece] = []
        for index, item in enumerate(stored):
            source = self.db.query_one("SELECT * FROM sources WHERE id = ?", (item.get("source_id"),))
            if not source:
                raise MontageError(f"the episode behind part {index + 1} is missing")
            pieces.append(Piece(
                index=index,
                candidate_id=str(item.get("candidate_id") or ""),
                source=dict(source),
                start_s=float(item.get("start_s") or 0.0),
                end_s=float(item.get("end_s") or 0.0),
                revision=int(item.get("revision") or 0),
            ))
        return pieces

    @staticmethod
    def _pieces_to_stored(pieces: list[Piece]) -> list[dict[str, Any]]:
        return [
            {
                "candidate_id": piece.candidate_id,
                "source_id": str(piece.source["id"]),
                "start_s": round(piece.start_s, 3),
                "end_s": round(piece.end_s, 3),
                "revision": piece.revision,
            }
            for piece in pieces
        ]

    @staticmethod
    def _target_format(pieces: list[Piece]) -> TargetFormat:
        first = pieces[0].source
        width = int(first.get("width") or 0) or 1920
        height = int(first.get("height") or 0) or 1080
        width -= width % 2
        height -= height % 2
        fps_num = int(first.get("fps_num") or 0)
        fps_den = max(1, int(first.get("fps_den") or 1))
        fps = int(round(fps_num / fps_den)) if fps_num > 0 else 30
        return TargetFormat(max(2, width), max(2, height), max(24, min(60, fps)))

    def _probe_video(self, path: Path, cancelled: Callable[[], bool]) -> dict[str, Any]:
        probe = probe_media(path, self.config.ffprobe_path, cancelled)
        video = next((stream for stream in probe.get("streams", []) if stream.get("codec_type") == "video"), None)
        if not video:
            raise MontageError(f"{path.name} has no video stream")
        try:
            duration = float((probe.get("format") or {}).get("duration") or 0.0)
        except (TypeError, ValueError):
            duration = 0.0
        fps_raw = str(video.get("r_frame_rate") or "25/1")
        try:
            numerator, _, denominator = fps_raw.partition("/")
            fps = float(numerator) / float(denominator or 1)
        except (TypeError, ValueError, ZeroDivisionError):
            fps = 25.0
        return {
            "width": int(video.get("width", 0)),
            "height": int(video.get("height", 0)),
            "codec": str(video.get("codec_name") or ""),
            "duration": duration,
            "fps": fps or 25.0,
        }

    def _render_piece(
        self,
        montage_id: str,
        piece: Piece,
        target: TargetFormat,
        source_path: Path,
        cancelled: Callable[[], bool],
    ) -> Path:
        """Cut one piece out of its episode as a near-lossless intermediate."""

        directory = self._pieces_dir(montage_id)
        directory.mkdir(parents=True, exist_ok=True)
        stem = f"{piece.index + 1:02d}-{safe_filename(piece.candidate_id, 'clip')}-{int(round(piece.start_s * 1000))}-{int(round(piece.end_s * 1000))}"
        output = directory / f"{stem}.mp4"
        if output.exists():
            try:
                info = self._probe_video(output, cancelled)
                if info["width"] == target.width and info["height"] == target.height and info["codec"] == "h264":
                    return output
            except (MediaError, MontageError):
                pass
            output.unlink(missing_ok=True)
        temporary = output.with_name(f".{output.stem}-{uuid4().hex}.partial.mp4")
        video_filter = (
            f"scale={target.width}:{target.height}:force_original_aspect_ratio=decrease:force_divisible_by=2,"
            f"pad={target.width}:{target.height}:(ow-iw)/2:(oh-ih)/2,fps={target.fps},format=yuv420p"
        )
        common = [
            self.config.ffmpeg_path, "-hide_banner", "-loglevel", "error", "-y",
            "-ss", f"{piece.start_s:.3f}", "-t", f"{piece.duration:.3f}",
            "-i", str(source_path),
            # A dubbed episode keeps the wanted language on a later audio track.
            "-map", "0:v:0", "-map", f"0:a:{audio_stream_index(piece.source)}?",
            "-vf", video_filter,
            "-c:a", "aac", "-b:a", "256k", "-ar", "48000", "-ac", "2",
            "-af", "aresample=async=1:first_pts=0",
            "-movflags", "+faststart",
        ]
        preferred, fallback = self.exports.encoder_order()

        def encode(encoder: str) -> list[str]:
            if encoder == "h264_nvenc":
                return ["-c:v", "h264_nvenc", "-preset", "p5", "-rc", "vbr", "-cq", "16", "-b:v", "0", "-g", "48", "-bf", "0", "-forced-idr", "1"]
            return ["-c:v", "libx264", "-preset", "medium", "-crf", "16", "-g", "48", "-bf", "0"]

        errors: list[str] = []
        try:
            for encoder in (preferred, fallback):
                if cancelled():
                    raise CancelledError("job cancelled")
                result = run_cancellable(common + encode(encoder) + ["-profile:v", "high", str(temporary)], cancelled)
                if result.returncode == 0:
                    break
                errors.append(result.stderr[-1500:] or f"{encoder} failed")
                temporary.unlink(missing_ok=True)
            else:
                raise MontageError("FFmpeg could not cut a moment out of its episode: " + " | ".join(errors))
            info = self._probe_video(temporary, cancelled)
            if info["width"] != target.width or info["height"] != target.height:
                raise MontageError(f"piece {piece.index + 1} rendered at {info['width']}x{info['height']} instead of {target.width}x{target.height}")
            os.replace(temporary, output)
        finally:
            temporary.unlink(missing_ok=True)
        return output

    def _concat_pieces(self, montage_id: str, piece_paths: list[Path], output: Path, cancelled: Callable[[], bool]) -> Path:
        """Join the pieces into ONE clean constant-frame-rate montage source.

        A stream-copy concat inherits each piece's audio-priming padding as a
        tiny video timestamp gap at every seam. The drift accumulated to
        several frames by the end of a montage, so every chunk boundary and
        export sat 1-3 frames off its real cut. Re-encoding the video once
        with a hard CFR grid (audio copied) keeps content timing while giving
        downstream frame math an honest file.
        """

        list_path = self._pieces_dir(montage_id) / "concat.txt"
        list_path.parent.mkdir(parents=True, exist_ok=True)
        list_path.write_text("".join(_concat_entry(path) for path in piece_paths), encoding="utf-8")
        output.parent.mkdir(parents=True, exist_ok=True)
        fps = self._probe_video(piece_paths[0], cancelled)["fps"]
        temporary = output.with_name(f".{output.stem}-{uuid4().hex}.partial.mp4")
        common = [
            self.config.ffmpeg_path, "-hide_banner", "-loglevel", "error", "-y",
            "-f", "concat", "-safe", "0", "-i", str(list_path),
            "-map", "0:v:0", "-map", "0:a:0?",
            "-fps_mode", "cfr", "-r", f"{fps:g}",
            "-c:a", "copy",
            "-movflags", "+faststart",
        ]
        preferred, fallback = self.exports.encoder_order()

        def encode(encoder: str) -> list[str]:
            if encoder == "h264_nvenc":
                return ["-c:v", "h264_nvenc", "-preset", "p5", "-rc", "vbr", "-cq", "16", "-b:v", "0", "-g", "48", "-bf", "0", "-forced-idr", "1"]
            return ["-c:v", "libx264", "-preset", "medium", "-crf", "16", "-g", "48", "-bf", "0"]

        errors: list[str] = []
        try:
            for encoder in (preferred, fallback):
                if cancelled():
                    raise CancelledError("job cancelled")
                result = run_cancellable(common + encode(encoder) + ["-profile:v", "high", str(temporary)], cancelled)
                if result.returncode == 0:
                    break
                errors.append(result.stderr[-1500:] or f"{encoder} failed")
                temporary.unlink(missing_ok=True)
            else:
                raise MontageError("FFmpeg could not join the moments: " + " | ".join(errors))
            self._probe_video(temporary, cancelled)
            if output.exists():
                raise MontageError("refusing to overwrite an existing montage source")
            if cancelled():
                raise CancelledError("job cancelled")
            os.replace(temporary, output)
        finally:
            temporary.unlink(missing_ok=True)
        return output

    def _locate_origin(self, source: Mapping[str, Any], progress: ProgressCallback) -> Mapping[str, Any]:
        """Find an episode whose file moved inside the episode library.

        When episode folders are reorganised, a saved path can point at
        nothing. When exactly one file with the same name exists under the
        library, relink the source to it (the relink verifies the SHA-256, so
        a different file with the same name is refused) and carry on.
        """

        current_path = Path(str(source.get("original_path") or ""))
        if current_path.is_file():
            return source
        filename = str(source.get("filename") or current_path.name)
        library = getattr(self.config, "episode_library_dir", None)
        matches: list[Path] = []
        if library and Path(library).is_dir():
            wanted = filename.casefold()
            for root, _directories, files in os.walk(library):
                for name in files:
                    if name.casefold() == wanted:
                        matches.append(Path(root) / name)
        if len(matches) != 1:
            hint = (
                "it is not under the episode library" if not matches
                else f"{len(matches)} files with that name exist under the episode library"
            )
            raise MontageError(
                f"{filename} is no longer at {current_path} and {hint}; reconnect it from the episode's Project details, then retry the montage"
            )
        progress(f"Reconnecting {filename}", 0.02)
        try:
            updated, _previous, _changed = self.media.relink_source(str(source["id"]), str(matches[0]))
        except MediaError as exc:
            raise MontageError(f"{filename} moved to {matches[0]} but could not be reconnected: {exc}") from exc
        return updated

    def _build_source_file(
        self,
        montage_id: str,
        pieces: list[Piece],
        output: Path,
        cancelled: Callable[[], bool],
        progress: ProgressCallback,
        *,
        progress_span: tuple[float, float] = (0.02, 0.55),
    ) -> Path:
        """Cut every piece and join them into ``output``."""

        target = self._target_format(pieces)
        total = len(pieces)
        low, high = progress_span
        verified_paths: dict[str, Path] = {}
        piece_paths: list[Path] = []
        for piece in pieces:
            if cancelled():
                raise CancelledError("job cancelled")
            progress(f"Cutting moment {piece.index + 1} of {total}", low + (high - low) * 0.9 * piece.index / total)
            origin_id = str(piece.source["id"])
            if origin_id not in verified_paths:
                origin = self._locate_origin(piece.source, progress)
                try:
                    verified_paths[origin_id], _before = verify_source_for_export(origin, cancelled)
                except ExportError as exc:
                    raise MontageError(f"{origin.get('filename') or origin_id}: {exc}") from exc
            piece_paths.append(self._render_piece(montage_id, piece, target, verified_paths[origin_id], cancelled))
        if output.exists():
            try:
                self._probe_video(output, cancelled)
                return output
            except (MediaError, MontageError):
                output.unlink(missing_ok=True)
        progress(f"Joining {total} moments", high)
        return self._concat_pieces(montage_id, piece_paths, output, cancelled)

    # ------------------------------------------------------------ transcript

    def _piece_speaker_labels(self, piece: Piece) -> tuple[str, dict[tuple[int, int], str]]:
        """Recover range-local evidence which deliberately isn't in source words.

        Scope anonymous labels to the analysis job, never to the whole episode.
        Only fresh, completed evidence covering the entire piece is eligible.
        """
        cached = self.db.query_one(
            """SELECT j.id,j.result_json FROM processing_jobs j JOIN transcripts t ON t.source_id=j.source_id
               WHERE j.source_id=? AND j.kind='identify_speakers' AND j.status='completed'
                 AND json_extract(j.payload_json,'$.scope')='clip'
                 AND json_extract(j.result_json,'$.transcript_id')=t.id
                 AND json_extract(j.result_json,'$.transcript_updated_at')=t.updated_at
                 AND json_extract(j.result_json,'$.clip_start')<=?
                 AND json_extract(j.result_json,'$.clip_end')>=?
               ORDER BY (json_extract(j.result_json,'$.clip_end') - json_extract(j.result_json,'$.clip_start')),
                        j.created_at DESC LIMIT 1""",
            (str(piece.source['id']), piece.start_s, piece.end_s),
        )
        if not cached:
            return '', {}
        words = json.loads(cached['result_json']).get('words') or []
        return str(cached['id']), {
            (seconds_to_ms(word['start']), seconds_to_ms(word['end'])): str(word['speaker'])
            for word in words if word.get('speaker') and word.get('start') is not None and word.get('end') is not None
        }

    def _write_transcript(self, montage_id: str, source_id: str, pieces: list[Piece]) -> list[dict[str, Any]]:
        """Assemble the montage transcript from the episodes' word timings.

        Returns the written words (montage-time seconds, ids, speakers). Word
        ids derive from the origin word, so they stay the same when the
        montage is later extended and the transcript rewritten — the clip's
        caption words keep pointing at the right transcript words.
        """

        transcript_id = f"tr-{source_id[4:]}"
        origin_transcripts: dict[str, Optional[str]] = {}
        origin_language: Optional[str] = None
        speaker_lookup: dict[tuple[str, str], tuple[str, Optional[str]]] = {}
        new_speaker_ids: dict[tuple[str, str], str] = {}
        used_labels: set[str] = set()
        used_word_ids: set[str] = set()
        segments: list[dict[str, Any]] = []
        words: list[dict[str, Any]] = []
        cursor_ms = 0
        for piece in pieces:
            origin_source_id = str(piece.source["id"])
            if origin_source_id not in origin_transcripts:
                row = self.db.query_one("SELECT id, language FROM transcripts WHERE source_id = ?", (origin_source_id,))
                origin_transcripts[origin_source_id] = str(row["id"]) if row else None
                if row and not origin_language:
                    origin_language = row.get("language")
            origin_transcript_id = origin_transcripts[origin_source_id]
            piece_start_ms = seconds_to_ms(piece.start_s)
            piece_end_ms = seconds_to_ms(piece.end_s)
            piece_duration_ms = max(1, piece_end_ms - piece_start_ms)
            piece_words: list[dict[str, Any]] = []
            if origin_transcript_id:
                evidence_scope, evidence_labels = self._piece_speaker_labels(piece)
                rows = self.db.query_all(
                    """SELECT w.id, w.start_ms, w.end_ms, w.text, w.normalized_text, w.confidence, w.speaker_id,
                              s.label AS speaker_label, s.display_name AS speaker_name
                       FROM transcript_words w
                       LEFT JOIN speakers s ON s.id = w.speaker_id
                       WHERE w.transcript_id = ? AND w.end_ms > ? AND w.start_ms < ?
                       ORDER BY w.ordinal""",
                    (origin_transcript_id, piece_start_ms, piece_end_ms),
                )
                for row in rows:
                    speaker_scope = origin_source_id
                    if not row.get('speaker_id'):
                        label = evidence_labels.get((int(row['start_ms']), int(row['end_ms'])))
                        if label:
                            row = {**row, 'speaker_id': label, 'speaker_label': label, 'speaker_name': None}
                            speaker_scope = evidence_scope
                    midpoint = (int(row["start_ms"]) + int(row["end_ms"])) / 2
                    if midpoint < piece_start_ms or midpoint > piece_end_ms:
                        # A word straddling the cut belongs to whichever side
                        # holds most of it; the other side keeps it out.
                        continue
                    speaker_id: Optional[str] = None
                    speaker_label: Optional[str] = None
                    if row.get("speaker_id") and row.get("speaker_label"):
                        origin_label = str(row["speaker_label"])
                        display_name = str(row.get("speaker_name") or "").strip()
                        # A speaker the human has named is the same person in
                        # every episode; automatic labels (SPEAKER_00) are only
                        # meaningful inside their own episode.
                        named = bool(display_name) and display_name.casefold() != origin_label.casefold()
                        key = ("named", display_name.casefold()) if named else (speaker_scope, origin_label)
                        if key not in new_speaker_ids:
                            label = origin_label
                            if label in used_labels:
                                suffix = 2
                                while f"{label}-{suffix}" in used_labels:
                                    suffix += 1
                                label = f"{label}-{suffix}"
                            used_labels.add(label)
                            new_speaker_ids[key] = f"spk-{uuid5(NAMESPACE_URL, f'{source_id}:{label}').hex[:24]}"
                            speaker_lookup[key] = (label, row.get("speaker_name"))
                        speaker_id = new_speaker_ids[key]
                        speaker_label = speaker_lookup[key][0]
                    start_ms = max(0, int(row["start_ms"]) - piece_start_ms)
                    end_ms = max(start_ms, min(piece_duration_ms, int(row["end_ms"]) - piece_start_ms))
                    origin_word_id = str(row["id"])
                    word_id = f"word-{uuid5(NAMESPACE_URL, f'{transcript_id}:{origin_word_id}').hex[:24]}"
                    if word_id in used_word_ids:
                        # The same origin word can appear twice when two chosen
                        # moments overlap; the repeat gets a piece-specific id.
                        word_id = f"word-{uuid5(NAMESPACE_URL, f'{transcript_id}:{origin_word_id}:{piece.index}').hex[:24]}"
                    used_word_ids.add(word_id)
                    piece_words.append({
                        "id": word_id,
                        "start_ms": cursor_ms + start_ms,
                        "end_ms": cursor_ms + end_ms,
                        "text": str(row["text"]),
                        "normalized_text": str(row.get("normalized_text") or _normalize_word(str(row["text"]))),
                        "confidence": row.get("confidence"),
                        "speaker_id": speaker_id,
                        "speaker": speaker_label,
                        "piece_index": piece.index,
                    })
            dominant = Counter(word["speaker_id"] for word in piece_words if word["speaker_id"]).most_common(1)
            segment_id = f"seg-{uuid5(NAMESPACE_URL, f'{transcript_id}:{piece.index}').hex[:24]}"
            segments.append({
                "id": segment_id,
                "ordinal": piece.index,
                "start_ms": cursor_ms,
                "end_ms": cursor_ms + piece_duration_ms,
                "text": " ".join(word["text"] for word in piece_words).strip(),
                "speaker_id": dominant[0][0] if dominant else None,
            })
            for word in piece_words:
                word["segment_id"] = segment_id
            words.extend(piece_words)
            cursor_ms += piece_duration_ms
        metadata = {
            "montage_id": montage_id,
            "assembled_from": [
                {"candidate_id": piece.candidate_id, "source_id": piece.source["id"], "start_s": piece.start_s, "end_s": piece.end_s}
                for piece in pieces
            ],
        }
        with self.db.transaction() as connection:
            connection.execute("DELETE FROM transcripts WHERE source_id = ?", (source_id,))
            connection.execute("DELETE FROM speakers WHERE source_id = ?", (source_id,))
            connection.execute(
                "INSERT INTO transcripts(id, source_id, engine, model, language, text, metadata_json) VALUES (?, ?, 'montage', NULL, ?, ?, ?)",
                (transcript_id, source_id, origin_language, " ".join(segment["text"] for segment in segments if segment["text"]).strip(), json.dumps(metadata)),
            )
            connection.executemany(
                "INSERT OR IGNORE INTO speakers(id, source_id, label, display_name) VALUES (?, ?, ?, ?)",
                [
                    (speaker_id, source_id, speaker_lookup[key][0], speaker_lookup[key][1] or speaker_lookup[key][0])
                    for key, speaker_id in new_speaker_ids.items()
                ],
            )
            connection.executemany(
                "INSERT INTO transcript_segments(id, transcript_id, ordinal, start_ms, end_ms, text, speaker_id) VALUES (?, ?, ?, ?, ?, ?, ?)",
                [
                    (segment["id"], transcript_id, segment["ordinal"], segment["start_ms"], segment["end_ms"], segment["text"], segment["speaker_id"])
                    for segment in segments
                ],
            )
            connection.executemany(
                """INSERT INTO transcript_words(id, transcript_id, segment_id, ordinal, start_ms, end_ms, text, normalized_text, speaker_id, confidence)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                [
                    (
                        word["id"], transcript_id, word["segment_id"], ordinal, word["start_ms"], word["end_ms"],
                        word["text"], word["normalized_text"], word["speaker_id"], word["confidence"],
                    )
                    for ordinal, word in enumerate(words)
                ],
            )
        return [
            {
                "id": word["id"],
                "start": ms_to_seconds(int(word["start_ms"])),
                "end": ms_to_seconds(int(word["end_ms"])),
                "text": word["text"],
                "speaker": word["speaker"],
                "confidence": word["confidence"],
                "piece_index": word["piece_index"],
            }
            for word in words
        ]

    # ---------------------------------------------------------------- source

    def _prepare_source_media(self, source_id: str, cancelled: Callable[[], bool], progress: ProgressCallback, *, low: float, high: float) -> None:
        self.db.execute("UPDATE sources SET status = 'processing', updated_at = CURRENT_TIMESTAMP WHERE id = ?", (source_id,))
        try:
            progress("Building the montage proxy", low)
            self.media.create_proxy(source_id, cancelled, force=True)
            progress("Building the montage waveform", low + (high - low) * 0.6)
            audio = self.media.extract_audio(source_id, cancelled, force=True)
            self.media.create_waveform(source_id, audio, cancelled=cancelled, force=True)
        except Exception:
            self.db.execute("UPDATE sources SET status = 'failed', updated_at = CURRENT_TIMESTAMP WHERE id = ?", (source_id,))
            raise

    def _repoint_source(self, source_id: str, new_path: Path, cancelled: Callable[[], bool]) -> dict[str, Any]:
        """Point a montage source row at a rebuilt file and drop its stale derivatives.

        Only montage sources Clipzzz wrote itself are ever re-pointed; a
        human's episode is never modified.
        """

        source = self.media.read_source(source_id)
        previous_path = Path(str(source["original_path"]))
        initial_stat = new_path.stat()
        digest = sha256_file(new_path, cancelled=cancelled)
        before = SourceFingerprint(initial_stat.st_size, initial_stat.st_mtime_ns, digest)
        probe = probe_media(new_path, self.config.ffprobe_path, cancelled)
        after = stat_fingerprint(new_path, digest)
        verify_unchanged(before, after)
        video = next((stream for stream in probe.get("streams", []) if stream.get("codec_type") == "video"), {})
        audio = next((stream for stream in probe.get("streams", []) if stream.get("codec_type") == "audio"), {})
        duration_value = probe.get("format", {}).get("duration") or video.get("duration") or 0
        fps_num, fps_den = _parse_rate(video.get("avg_frame_rate") or video.get("r_frame_rate"))
        try:
            metadata = json.loads(source.get("metadata_json") or "{}")
        except (TypeError, json.JSONDecodeError):
            metadata = {}
        if not isinstance(metadata, dict):
            metadata = {}
        history = metadata.get("montage_rebuilds")
        if not isinstance(history, list):
            history = []
        history.append({
            "previous_path": str(previous_path),
            "new_path": str(new_path),
            "rebuilt_at": datetime.now(timezone.utc).isoformat(),
        })
        metadata.update({
            "ffprobe": probe,
            "source_safety": {
                "before": {"size_bytes": before.size_bytes, "modified_ns": before.modified_ns, "sha256": before.sha256},
                "after": {"size_bytes": after.size_bytes, "modified_ns": after.modified_ns, "sha256": after.sha256},
                "verified": True,
            },
            "montage_rebuilds": history[-50:],
        })
        # Keep the OLD proxy/audio/waveform pointers and files: the editor may
        # be streaming them right now, and a rebuild takes a while. The stale
        # derivatives keep serving until _prepare_source_media force-rebuilds
        # each one and atomically swaps it in - the preview never goes black.
        self.db.execute(
            """UPDATE sources SET original_path = ?, filename = ?, extension = ?, size_bytes = ?, sha256 = ?, duration_ms = ?,
               width = ?, height = ?, fps_num = ?, fps_den = ?, video_codec = ?, audio_codec = ?, metadata_json = ?,
               status = 'processing', updated_at = CURRENT_TIMESTAMP
               WHERE id = ?""",
            (
                str(new_path), new_path.name, new_path.suffix.lower(), before.size_bytes, before.sha256, seconds_to_ms(duration_value),
                int(video.get("width") or 0), int(video.get("height") or 0), fps_num, fps_den,
                video.get("codec_name"), audio.get("codec_name"), canonical_json(metadata), source_id,
            ),
        )
        return self.media.read_source(source_id)

    # ---------------------------------------------------------------- build

    def render(
        self,
        montage_id: str,
        cancelled: Callable[[], bool] = lambda: False,
        progress: ProgressCallback = lambda _stage, _value: None,
    ) -> Path:
        """Build the montage source, import it and turn it into one clip.

        Returns the montage source file. The montage row records the imported
        source, the created candidate and the pieces it was assembled from.
        """

        row = self.get(montage_id)
        existing_candidate = row.get("candidate_id")
        if existing_candidate and self.db.query_one("SELECT id FROM clip_candidates WHERE id = ?", (existing_candidate,)):
            # A previous run finished the clip but the job never recorded it.
            return Path(row["output_path"])
        candidate_ids = self.candidate_ids(row)
        if len(candidate_ids) < MIN_CLIPS:
            raise MontageError("the montage has too few clips to build")
        try:
            settings = json.loads(row.get("settings_json") or "{}")
        except (TypeError, json.JSONDecodeError):
            settings = {}
        auto_direct = bool(settings.get("auto_direct", True)) if isinstance(settings, Mapping) else True
        profile_id = str(row["profile_id"])
        title = str(row["title"])

        pieces = self._clip_pieces(candidate_ids)
        output = Path(row["output_path"])
        self._build_source_file(montage_id, pieces, output, cancelled, progress)

        progress("Importing the montage as a source", 0.62)
        source, _duplicate = self.media.import_local_media(str(output))
        source_id = str(source["id"])
        self._prepare_source_media(source_id, cancelled, progress, low=0.66, high=0.78)
        progress("Writing the montage transcript", 0.8)
        try:
            words = self._write_transcript(montage_id, source_id, pieces)
            self.db.execute("UPDATE sources SET status = 'ready', updated_at = CURRENT_TIMESTAMP WHERE id = ?", (source_id,))
        except Exception:
            self.db.execute("UPDATE sources SET status = 'failed', updated_at = CURRENT_TIMESTAMP WHERE id = ?", (source_id,))
            raise
        if not words:
            raise MontageError("none of the chosen clips carry transcript words, so the montage clip cannot be captioned")

        progress("Creating the montage clip", 0.84)
        first = self.db.query_one("SELECT template_id FROM clip_candidates WHERE id = ?", (candidate_ids[0],)) or {}
        template_id = str(first.get("template_id") or "").strip() or None
        imported = self.media.read_source(source_id)
        duration_ms = int(imported.get("duration_ms") or 0)
        try:
            candidate = self.candidates.create_from_transcript_range(source_id, profile_id, 0, duration_ms, template_id)
        except CandidateError as exc:
            raise MontageError(f"the montage clip could not be created: {exc}") from exc
        candidate_id = str(candidate["id"])
        already_edited = bool(self.db.query_one("SELECT id FROM edit_timelines WHERE candidate_id = ?", (candidate_id,)))
        self.db.execute(
            """UPDATE clip_candidates SET title = ?, rationale = ?, keep_title=1, keep_rationale=1,
               updated_at = CURRENT_TIMESTAMP WHERE id = ?""",
            (title, f"Montage of {len(candidate_ids)} moments from {len({str(piece.source['id']) for piece in pieces})} episode(s). Reorder, reframe or recaption any scene in the editor.", candidate_id),
        )
        self.timelines.get_or_create(candidate_id)
        if auto_direct and self.direct_clip is not None and not already_edited:
            progress("Directing the montage cameras", 0.88)
            try:
                self.direct_clip(candidate_id)
            except CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - the director is best effort here
                progress(f"Montage keeps default framing ({type(exc).__name__})", 0.95)
        if not already_edited:
            progress("Matching sound levels between parts", 0.97)
            try:
                self._match_part_levels(candidate_id, output, pieces)
            except CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - levels are a finishing touch
                progress(f"Montage keeps its original sound levels ({type(exc).__name__})", 0.98)
        self.db.execute(
            """UPDATE montages SET source_id = ?, candidate_id = ?, duration_ms = ?, pieces_json = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?""",
            (source_id, candidate_id, duration_ms, json.dumps(self._pieces_to_stored(pieces)), montage_id),
        )
        return output

    def _match_part_levels(self, candidate_id: str, media_path: Path, pieces: list[Piece]) -> None:
        """Even out parts cut from differently mixed episodes.

        Saved as an ordinary reversible revision: the human can adjust or
        clear the levels in the editor's Audio panel.
        """

        import shutil

        from . import audio_levels

        timeline, revision = self.timelines.get_or_create(candidate_id)
        if timeline.get("audio_levels"):
            return
        described: list[dict[str, Any]] = []
        cursor = 0.0
        for piece in pieces:
            described.append({
                "start": cursor, "end": cursor + piece.duration,
                "source_id": str(piece.source["id"]), "title": f"Part {len(described) + 1}",
            })
            cursor += piece.duration
        groups = audio_levels.default_ranges(float(timeline["clip_start"]), float(timeline["clip_end"]), described)
        if len(groups) < 2:
            return
        ffmpeg = shutil.which(self.config.ffmpeg_path) or str(self.config.ffmpeg_path)
        measurements = audio_levels.measure_ranges(ffmpeg, media_path, [(group["start"], group["end"]) for group in groups])
        suggestion = audio_levels.suggest_levels(measurements, clip_volume=float(timeline.get("volume", 1)) or 1.0)
        if suggestion["audio_levels"]:
            self.timelines.save(
                candidate_id, {**timeline, "audio_levels": suggestion["audio_levels"]}, "system", revision,
                "Matched sound levels between montage parts",
            )

    # --------------------------------------------------------------- extend

    def extend(
        self,
        montage_id: str,
        piece_index: int,
        before_s: float,
        after_s: float,
        cancelled: Callable[[], bool] = lambda: False,
        progress: ProgressCallback = lambda _stage, _value: None,
    ) -> dict[str, Any]:
        """Add footage from a part's own episode, keeping the clip's edits."""

        row = self.get(montage_id)
        candidate_id = str(row.get("candidate_id") or "")
        source_id = str(row.get("source_id") or "")
        if not candidate_id or not source_id:
            raise MontageError("the montage has not become a clip yet")
        if not self.db.query_one("SELECT id FROM clip_candidates WHERE id = ?", (candidate_id,)):
            raise MontageError("the montage clip was deleted; make a new montage")
        stored = self.stored_pieces(row)
        if piece_index < 0 or piece_index >= len(stored):
            raise MontageError("that montage part does not exist")
        described = self.describe_pieces(row)[piece_index]
        before = round(max(0.0, min(float(before_s), float(described["max_before"]))), 3)
        after = round(max(0.0, min(float(after_s), float(described["max_after"]))), 3)
        if before < 0.1 and after < 0.1:
            raise MontageError("choose at least a tenth of a second to add")

        old_pieces = self._stored_to_pieces(stored)
        target = old_pieces[piece_index]
        new_pieces = [
            Piece(
                index=piece.index,
                candidate_id=piece.candidate_id,
                source=piece.source,
                start_s=round(piece.start_s - before, 3) if piece.index == piece_index else piece.start_s,
                end_s=round(piece.end_s + after, 3) if piece.index == piece_index else piece.end_s,
                revision=piece.revision,
            )
            for piece in old_pieces
        ]
        piece_start = float(described["start"])
        piece_end = float(described["end"])

        # Rebuild the montage file with the longer part.
        previous_path = Path(row["output_path"])
        stem = safe_filename(str(row["title"]), "Montage")
        version = 2
        new_path = self._sources_dir() / f"{stem}-v{version}.mp4"
        while new_path.exists() or new_path == previous_path:
            version += 1
            new_path = self._sources_dir() / f"{stem}-v{version}.mp4"
        self._build_source_file(montage_id, new_pieces, new_path, cancelled, progress, progress_span=(0.02, 0.5))

        old_source = self.media.read_source(source_id)
        repointed = False
        transcript_rewritten = False
        try:
            progress("Swapping in the longer montage", 0.55)
            self._repoint_source(source_id, new_path, cancelled)
            repointed = True
            self._prepare_source_media(source_id, cancelled, progress, low=0.6, high=0.74)
            progress("Rewriting the montage transcript", 0.76)
            words = self._write_transcript(montage_id, source_id, new_pieces)
            transcript_rewritten = True
            self.db.execute("UPDATE sources SET status = 'ready', updated_at = CURRENT_TIMESTAMP WHERE id = ?", (source_id,))

            progress("Re-timing the clip around the new footage", 0.86)
            imported = self.media.read_source(source_id)
            duration_ms = int(imported.get("duration_ms") or 0)
            added_start = piece_start
            added_end = piece_end + before + after
            added_words = [
                word for word in words
                if word["piece_index"] == piece_index and (
                    word["start"] < piece_start + before - 0.0005 or word["start"] >= piece_end + before - 0.0005
                ) and added_start - 0.0005 <= word["start"] <= added_end + 0.0005
            ]
            new_by_key = {(int(round(word["start"] * 1000)), int(round(word["end"] * 1000)), word["text"]): word["id"] for word in words}
            new_ids = {word["id"] for word in words}
            shifted: dict[str, Any] = {}
            for attempt in range(3):
                timeline, revision = self.timelines.get_or_create(candidate_id)
                shifted = shift_timeline(timeline, piece_start, piece_end, before, after, added_words)
                # Caption words may still carry ids from an older transcript scheme;
                # match them by their (shifted) timing and text so they stay linked.
                captions = shifted.get("captions")
                if isinstance(captions, dict):
                    for word in captions.get("words") or []:
                        if not isinstance(word, dict) or str(word.get("id")) in new_ids:
                            continue
                        key = (int(round(float(word["start"]) * 1000)), int(round(float(word["end"]) * 1000)), str(word.get("originalText") or word.get("text") or ""))
                        if key in new_by_key:
                            word["id"] = new_by_key[key]
                if piece_index == 0 and before > 0:
                    shifted["clip_start"] = 0.0
                    scenes = shifted.get("camera_scenes") or []
                    if scenes:
                        scenes[0]["start"] = 0.0
                shifted["clip_end"] = round(max(float(shifted["clip_end"]), ms_to_seconds(duration_ms)) if duration_ms else float(shifted["clip_end"]), 3)
                scenes = shifted.get("camera_scenes") or []
                if scenes:
                    scenes[-1]["end"] = shifted["clip_end"]
                try:
                    self.timelines.save(
                        candidate_id,
                        shifted,
                        actor="system",
                        expected_revision=revision,
                        reason=f"Montage part {piece_index + 1} extended by {before:.1f}s before and {after:.1f}s after",
                    )
                    break
                except RevisionConflict:
                    if attempt == 2:
                        raise
            with self.db.transaction() as connection:
                connection.execute(
                    "UPDATE clip_candidates SET end_ms = ?, original_end_ms = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                    (seconds_to_ms(shifted["clip_end"]), seconds_to_ms(shifted["clip_end"]), candidate_id),
                )
                connection.execute(
                    """UPDATE montages SET output_path = ?, duration_ms = ?, pieces_json = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?""",
                    (str(new_path), duration_ms, json.dumps(self._pieces_to_stored(new_pieces)), montage_id),
                )
        except BaseException:
            if repointed:
                try:
                    self.db.execute(
                        """UPDATE sources
                        SET original_path=?, filename=?, extension=?, size_bytes=?, sha256=?, duration_ms=?,
                            fps_num=?, fps_den=?, width=?, height=?, video_codec=?, audio_codec=?,
                            proxy_path=?, audio_path=?, waveform_path=?, metadata_json=?, status=?,
                            updated_at=CURRENT_TIMESTAMP
                        WHERE id=?""",
                        (
                            old_source["original_path"],
                            old_source["filename"],
                            old_source["extension"],
                            old_source["size_bytes"],
                            old_source["sha256"],
                            old_source["duration_ms"],
                            old_source["fps_num"],
                            old_source["fps_den"],
                            old_source["width"],
                            old_source["height"],
                            old_source["video_codec"],
                            old_source["audio_codec"],
                            old_source["proxy_path"],
                            old_source["audio_path"],
                            old_source["waveform_path"],
                            old_source["metadata_json"],
                            old_source["status"] or "ready",
                            source_id,
                        ),
                    )
                except Exception:
                    pass
            if transcript_rewritten:
                try:
                    self._write_transcript(montage_id, source_id, old_pieces)
                except Exception:
                    pass
            try:
                if new_path != previous_path and new_path.is_file():
                    new_path.unlink()
            except OSError:
                pass
            raise
        try:
            if previous_path != new_path and previous_path.is_file():
                previous_path.unlink()
        except OSError:
            pass
        return {
            "montage_id": montage_id,
            "candidate_id": candidate_id,
            "piece_index": piece_index,
            "added_before": before,
            "added_after": after,
            "clip_end": shifted["clip_end"],
        }
