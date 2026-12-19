from __future__ import annotations

import json
import hashlib
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Optional
from uuid import uuid4

from .. import __version__
from ..version_info import app_version
from ..config import AppConfig
from ..db import Database
from ..domain import ValidationError, canonical_json, ms_to_seconds, seconds_to_ms, validate_timeline
from .candidates import CandidateError, CandidateService
from .crop_suggestions import CropSuggestionError, CropSuggestionService
from .dead_air import DeadAirSuggestionError, DeadAirSuggestionService
from .reaction_tail import ReactionTailSuggestionError, ReactionTailSuggestionService
from .setup_suggestion import SetupSuggestionError, SetupSuggestionService
from .hook_suggestion import HookSuggestionError, HookSuggestionService
from .batches import BatchService
from . import clip_activity
from .agent import AgentPlannerError, OllamaPlanner
from .analytics import AnalyticsService
from .discovery import DiscoveryService
from .notifications import NotificationService
from .voice import VoiceCommandService
from .exports import (
    ExportError,
    ExportService,
    is_auto_reframe_candidate,
    is_caption_only_candidate,
)
from .fonts import FontService
from .jobs import JobManager, JobError
from .speaker_chunking import needs_speaker_chunks
from .media import MediaService, audio_stream_index
from .montages import MontageError, MontageService
from .timelines import TimelineError, TimelineService, RevisionConflict, cut_summary
from .templates import TemplateError, TemplateService, validate_profile_config, validate_template_config
from .template_backups import TemplateBackupService
from .library_backups import LibraryBackupError, LibraryBackupService
from .template_verification import TemplateVerificationService
from .transcription import TranscriptionService
from .speakers import SpeakerDiarizationService


class OperationError(RuntimeError):
    pass


class SourceBusyError(OperationError):
    """A different edit is already using this video. Safe to show in the importer."""


EPISODE_LIBRARY_EXTENSIONS = {".mp4", ".mov", ".mkv", ".webm", ".m4v"}


def _episode_category_key(value: str) -> str:
    """Match a content page to its human-named folder without hard-coding shows."""

    cleaned = value.casefold().replace("'", "").replace("’", "")
    ignored = {"clip", "clips", "video", "videos", "show"}
    return " ".join(token for token in re.findall(r"[a-z0-9]+", cleaned) if token not in ignored)


class StudioOperations:
    """Stable, typed application tool layer.

    HTTP, MCP, typed chat, and future model adapters call this facade. It accepts
    structured values only; it does not expose shell or raw FFmpeg construction.
    """

    def __init__(self, config: AppConfig) -> None:
        self.config = config
        self.config.ensure_directories()
        self.db = Database(config.database_path)
        self.db.migrate()
        # Small in-memory answers reused between status polls (see list_candidates).
        self._cache_lock = threading.Lock()
        self._shingle_cache: dict[Any, tuple[str, frozenset[int]]] = {}
        self._prior_use_cache: Optional[tuple[tuple, dict[int, list[int]], list[int]]] = None
        self._prior_use_lock = threading.Lock()
        self._timeline_card_cache: dict[str, tuple[int, str, Any, tuple[int, float]]] = {}
        self._legacy_export_style_cache: dict[tuple[str, int], dict[str, Any]] = {}
        self._source_availability_cache: dict[str, tuple[float, bool]] = {}
        self._watch_scan_lock = threading.Lock()
        self._watch_scan_thread: Optional[threading.Thread] = None
        self._history_tidy_thread: Optional[threading.Thread] = None
        self._closing = threading.Event()
        self.media = MediaService(self.db, config)
        self.transcription = TranscriptionService(self.db, config)
        self.speakers = SpeakerDiarizationService(self.db, config)
        self.candidate_service = CandidateService(self.db)
        self.timeline_service = TimelineService(self.db)
        self.crop_suggestions = CropSuggestionService(self.db)
        self.dead_air_suggestions = DeadAirSuggestionService(self.db)
        self.reaction_tail_suggestions = ReactionTailSuggestionService(self.db)
        self.setup_suggestions = SetupSuggestionService(self.db)
        self.hook_suggestions = HookSuggestionService(self.db)
        self.template_service = TemplateService(self.db)
        self.template_backups = TemplateBackupService(
            self.db, self.template_service, config.data_dir / "template-backups",
        )
        self.library_backups = LibraryBackupService(self.db, config.data_dir / "library-backups")
        from .episode_signals import EpisodeSignalService
        from .moment_index import MomentIndexService
        self.episode_signals = EpisodeSignalService(self.db, config, self.media.source_cache_dir)
        self.moment_index = MomentIndexService(self.db, self.episode_signals)
        self.fonts = FontService(config.data_dir / "custom-fonts")
        self.template_verification = TemplateVerificationService(
            config, self.template_service, self.timeline_service, self.fonts,
        )
        self.export_service = ExportService(self.db, config)
        self.montages = MontageService(
            self.db, config, self.export_service, self.timeline_service, self.media, self.candidate_service,
        )
        self.jobs = JobManager(
            self.db,
            self.media,
            self.transcription,
            self.candidate_service,
            self.export_service,
            max_workers=config.max_workers,
            speakers=self.speakers,
            timelines=self.timeline_service,
            crop_suggestions=self.crop_suggestions,
            montages=self.montages,
        )
        self.batches = BatchService(self.db, self.jobs)
        self.agent_planner = OllamaPlanner(config)
        self.analytics = AnalyticsService(self.db)
        self.notifications = NotificationService(self.db)
        self.discovery = DiscoveryService(self.db, self.notifications)
        self.voice = VoiceCommandService(config)
        self.automatic_library_backup: Optional[dict[str, Any]] = None
        self.automatic_library_backup_thread: Optional[threading.Thread] = None
        from .portrait import PortraitService
        self.portrait = PortraitService(self)
        from .edit_preview import EditPreviewService
        self.edit_previews = EditPreviewService(self)
        from .playback_storage import PlaybackStorage
        self.playback_storage = PlaybackStorage(self)

    def start(self) -> None:
        if self.config.retire_demo_content:
            from .show_seed import ensure_starter_shows

            ensure_starter_shows(self.db, self.config.episode_library_dir)
        if self.config.automatic_library_backup_hours > 0 and not (
            self.automatic_library_backup_thread and self.automatic_library_backup_thread.is_alive()
        ):
            # Verifying a large snapshot takes many seconds of hashing and
            # integrity checking; the library opens first and this catches up.
            self.automatic_library_backup_thread = threading.Thread(
                target=self.ensure_automatic_library_backup, name="stanley-library-backup", daemon=True,
            )
            self.automatic_library_backup_thread.start()
        interrupted_jobs = self.db.query_all(
            """SELECT j.*,s.filename
               FROM processing_jobs j
               LEFT JOIN sources s ON s.id=j.source_id
               WHERE j.pause_requested=0 AND (
                   j.status='running'
                   OR (j.status='queued' AND j.stage='Interrupted — will resume')
               ) AND j.kind <> 'identify_speakers'
               ORDER BY j.created_at,j.id"""
        )
        self.jobs.recover_pending()
        if interrupted_jobs:
            evidence = [
                {"id": row["id"], "interrupted_at": row.get("updated_at")}
                for row in interrupted_jobs
            ]
            event_hash = hashlib.sha256(canonical_json(evidence).encode("utf-8")).hexdigest()
            labels = [
                str(row.get("filename") or row.get("kind") or "Local work").replace("_", " ")
                for row in interrupted_jobs
            ]
            visible_labels = ", ".join(labels[:3])
            if len(labels) > 3:
                visible_labels += f" and {len(labels) - 3} more"
            projected_jobs = [self._job(row) for row in interrupted_jobs]
            profile_ids = {job.get("profile_id") for job in projected_jobs if job.get("profile_id")}
            count = len(interrupted_jobs)
            self.notifications.record(
                f"recovery:{event_hash}",
                "system",
                "info",
                "Work resumed after restart" if count == 1 else f"{count} tasks resumed after restart",
                f"{visible_labels} {'is' if count == 1 else 'are'} continuing from saved progress. Completed stages will be reused.",
                entity_id=interrupted_jobs[0]["id"] if count == 1 else None,
                profile_id=next(iter(profile_ids)) if len(profile_ids) == 1 else None,
                action_view="activity",
            )
        self.discovery.start_scheduler()
        self.playback_storage.start()
        if self.config.autosave_history_days > 0:
            self._history_tidy_thread = threading.Thread(target=self._tidy_autosave_history, name="stanley-history-tidy", daemon=True)
            self._history_tidy_thread.start()

    def _tidy_autosave_history(self) -> None:
        """Once per launch, well after the library has opened; never raises."""
        if self._closing.wait(120):
            return
        try:
            result = self.timeline_service.prune_autosaves(
                self.config.autosave_history_days, should_stop=self._closing.is_set)
            if result["removed"]:
                logging.getLogger(__name__).info(
                    "Removed %s old intermediate autosaves (%.0f MB of undo history older than %s days)",
                    result["removed"], result["bytes"] / 1_048_576, self.config.autosave_history_days)
        except Exception:  # noqa: BLE001 - housekeeping must never disturb the app
            logging.getLogger(__name__).exception("Autosave history tidy-up failed")

    def ensure_automatic_library_backup(self) -> Optional[dict[str, Any]]:
        """Reuse or create the automatic safety copy and record the outcome; never raises."""

        if self.config.automatic_library_backup_hours <= 0:
            return None
        try:
            self.automatic_library_backup = self.library_backups.ensure_recent(
                self.config.automatic_library_backup_hours,
            )
        except Exception as exc:
            # A safety-copy problem must never prevent someone from opening their library.
            self.automatic_library_backup = {
                "created": False,
                "error": str(exc),
                "message": "Clipzzz opened normally, but today's automatic library safety copy could not be verified.",
            }
        return self.automatic_library_backup

    def shutdown(self) -> None:
        self._closing.set()
        self.playback_storage.shutdown()
        self.edit_previews.shutdown()
        self.portrait.shutdown()
        self.discovery.stop_scheduler()
        self.jobs.shutdown()
        for thread in (self.automatic_library_backup_thread, self._history_tidy_thread, self._watch_scan_thread):
            if thread and thread.is_alive() and thread is not threading.current_thread():
                thread.join(timeout=5.0)
        self.db.close()

    def _profile(self, row: Mapping[str, Any]) -> dict[str, Any]:
        config = json.loads(row["config_json"])
        config["speaker_chunks"] = needs_speaker_chunks(row["id"], config=config)
        return {
            "id": row["id"],
            "slug": row["slug"],
            "name": row["name"],
            "caption_theme": config.get("caption_theme", {}).get("id"),
            "default_template_id": row.get("default_template_id"),
            "config": config,
        }

    def _source(
        self,
        row: Mapping[str, Any],
        *,
        include_display_ratio: bool = False,
        cached_availability: bool = False,
    ) -> dict[str, Any]:
        source_id = str(row["id"])
        display_ratio = float(row["width"] or 16) / max(1, float(row["height"] or 9))
        try:
            metadata = json.loads(row.get("metadata_json") or "{}") if include_display_ratio else {}
            video = next(s for s in metadata.get("ffprobe", {}).get("streams", []) if s.get("codec_type") == "video")
            numerator, denominator = str(video.get("sample_aspect_ratio", "1:1")).split(":")
            sar = float(numerator) / float(denominator)
            if .1 <= sar <= 10:
                display_ratio *= sar
        except (ValueError, TypeError, ZeroDivisionError, StopIteration):
            pass
        return {
            "id": source_id,
            "name": row["filename"],
            "filename": row["filename"],
            "path": row["original_path"],
            "duration": ms_to_seconds(int(row["duration_ms"])),
            "width": row["width"],
            "height": row["height"],
            **({"display_ratio": display_ratio} if include_display_ratio else {}),
            "fps": (row["fps_num"] / row["fps_den"]) if row["fps_den"] else 0,
            "status": row["status"],
            "proxy_url": f"/api/sources/{source_id}/media?proxy=true",
            "thumbnail_url": f"/api/sources/{source_id}/thumbnail",
            "waveform_url": f"/api/sources/{source_id}/waveform",
            "original_available": self._source_is_available(str(row["original_path"]), cached=cached_availability),
            "created_at": row["created_at"],
        }

    def _candidate(self, row: Mapping[str, Any], template_names: Optional[Mapping[str, str]] = None) -> dict[str, Any]:
        # List views preload these relations in one query instead of opening
        # three database connections for every card on every background poll.
        source = ({"filename": row["_source_name"]} if "_source_name" in row else
                  self.db.query_one("SELECT filename FROM sources WHERE id = ?", (row["source_id"],)) or {})
        warnings = json.loads(row["warnings_json"] or "[]")
        template_id = str(row.get("template_id") or "").strip()
        template_name: Optional[str] = None
        try:
            template_snapshot = json.loads(row.get("template_snapshot_json") or "null")
        except (TypeError, json.JSONDecodeError):
            template_snapshot = None
        if isinstance(template_snapshot, Mapping):
            template_id = str(template_snapshot.get("id") or template_id).strip()
            template_name = str(template_snapshot.get("name") or "").strip() or None
        caption_only = is_caption_only_candidate(row)
        auto_reframe = is_auto_reframe_candidate(row)
        timeline_template_id = ""
        revision = row.get("_timeline_revision") or 0
        cut_count, removed = row.get("_cut_summary", (0, 0.0))
        if "_timeline_template_id" in row:
            timeline_template_id = str(row["_timeline_template_id"] or "").strip()
        else:
            timeline_row = self.db.query_one(
                "SELECT data_json, current_revision FROM edit_timelines WHERE candidate_id=?", (row["id"],))
            if timeline_row:
                revision = timeline_row["current_revision"]
                try:
                    timeline = json.loads(timeline_row.get("data_json") or "{}")
                except (TypeError, json.JSONDecodeError):
                    timeline = None
                if isinstance(timeline, Mapping):
                    timeline_template_id = str(timeline.get("template_id") or "").strip()
                    cut_count, removed = cut_summary(timeline.get("cuts"))
        if timeline_template_id:
            template_id = timeline_template_id
            template_name = None
        if template_id and not template_name:
            if template_names is not None:
                template_name = str(template_names.get(template_id) or "").strip() or None
            else:
                template_row = self.db.query_one("SELECT name FROM clip_templates WHERE id=?", (template_id,)) or {}
                template_name = str(template_row.get("name") or "").strip() or None
        start = ms_to_seconds(int(row["start_ms"]))
        end = ms_to_seconds(int(row["end_ms"]))
        return {
            "id": row["id"],
            "source_id": row["source_id"],
            "source_name": source.get("filename", "Source"),
            "profile_id": row["profile_id"],
            "template_id": template_id or None,
            "template_name": template_name,
            "caption_only": caption_only,
            "auto_reframe": auto_reframe,
            "title": row["title"],
            # A small still for the clip's card; ?t= changes when the clip's
            # start does, so the picture follows a trim.
            "thumbnail_url": f"/api/candidates/{row['id']}/thumbnail?t={int(row['start_ms'])}",
            "start": start,
            "end": end,
            "source_span": round(end - start, 3),
            "duration": round(max(0.0, end - start - removed), 3),
            "cut_count": cut_count,
            "timeline_revision": revision,
            "transcript_excerpt": row["transcript_excerpt"],
            "status": row["status"],
            "scores": {
                "overall": row["overall_score"],
                "hook": row["hook_score"],
                "clarity": row["clarity_score"],
                "payoff": row["payoff_score"],
                "context": row["context_score"],
                "relevance": row["relevance_score"],
            },
            "overall_score": row["overall_score"],
            "selection_reason": row["rationale"],
            "warning": warnings[0] if warnings else None,
            "warnings": warnings,
            "run_id": str(row.get("run_id") or "") or None,
            "request_id": row.get("request_id"),
            **({"creation_order": row["_creation_order"]} if "_creation_order" in row else {}),
            # When the clip was made; unlike updated_at it never moves when the clip is edited.
            "created_at": row.get("created_at"),
            "updated_at": row["updated_at"],
        }

    @staticmethod
    def _annotate_overlap_groups(candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Describe near-duplicate passages without deleting or changing a candidate."""
        # Only clips of the same episode and page can overlap, so compare
        # within those groups (in list order, which decides the primary).
        # Comparing every clip with every other was 670,000 checks per poll.
        buckets: dict[tuple[Any, Any], list[int]] = {}
        for index, candidate in enumerate(candidates):
            buckets.setdefault((candidate["source_id"], candidate.get("profile_id")), []).append(index)
        for members in buckets.values():
            assigned: set[int] = set()
            for position, index in enumerate(members):
                if index in assigned:
                    continue
                primary = candidates[index]
                group = [index]
                assigned.add(index)
                primary_duration = max(0.001, float(primary["end"]) - float(primary["start"]))
                for other_index in members[position + 1:]:
                    if other_index in assigned:
                        continue
                    other = candidates[other_index]
                    overlap = max(0.0, min(float(primary["end"]), float(other["end"])) - max(float(primary["start"]), float(other["start"])))
                    other_duration = max(0.001, float(other["end"]) - float(other["start"]))
                    if overlap / min(primary_duration, other_duration) >= 0.5:
                        group.append(other_index)
                        assigned.add(other_index)
                group_id = str(primary["id"])
                for member_index in group:
                    candidates[member_index]["overlap_group_id"] = group_id
                    candidates[member_index]["overlap_group_size"] = len(group)
                    candidates[member_index]["overlap_primary"] = member_index == index
        return candidates

    @staticmethod
    def _transcript_shingles(value: str, size: int = 4) -> set[tuple[str, ...]]:
        tokens = re.findall(r"[a-z0-9]+(?:'[a-z0-9]+)?", str(value).lower())
        if len(tokens) < 12:
            return set()
        return {tuple(tokens[index:index + size]) for index in range(len(tokens) - size + 1)}

    def _shingle_keys(self, row_id: Any, excerpt: Any) -> frozenset[int]:
        """A clip's four-word runs as numbers, remembered until its excerpt changes."""
        text = str(excerpt or "")
        with self._cache_lock:
            cached = self._shingle_cache.get(row_id)
        if cached and cached[0] == text:
            return cached[1]
        keys = frozenset(hash(shingle) for shingle in self._transcript_shingles(text))
        if row_id is not None:
            with self._cache_lock:
                if len(self._shingle_cache) >= 4000:
                    self._shingle_cache.clear()
                self._shingle_cache[row_id] = (text, keys)
        return keys

    def _prior_use_index(self, references: list[dict[str, Any]]) -> tuple[dict[int, list[int]], list[int]]:
        """Which already-used clips contain each four-word run.

        Looking a clip's runs up here finds the used clips it shares words
        with directly, instead of intersecting it with every used clip (270,000
        set intersections per poll). Rebuilt only when the set of used clips,
        or one of their excerpts, changes.
        """
        signature = tuple((row["id"], row.get("transcript_excerpt")) for row in references)
        with self._prior_use_lock:
            cached = self._prior_use_cache
            if cached and cached[0] == signature:
                return cached[1], cached[2]
            index: dict[int, list[int]] = {}
            sizes: list[int] = []
            for position, row in enumerate(references):
                keys = self._shingle_keys(("reference", row["id"]), row.get("transcript_excerpt"))
                sizes.append(len(keys))
                for key in keys:
                    index.setdefault(key, []).append(position)
            self._prior_use_cache = (signature, index, sizes)
            return index, sizes

    def _prior_use_reference_rows(self, profile_ids: set[str]) -> list[dict[str, Any]]:
        if not profile_ids:
            return []
        placeholders = ",".join("?" for _ in profile_ids)
        return self.db.query_all(
            f"""SELECT c.*,s.filename AS matched_source_name,
                       CASE WHEN EXISTS(
                         SELECT 1 FROM review_decisions d
                         WHERE d.candidate_id=c.id AND d.decision='rejected'
                           AND LOWER(TRIM(COALESCE(d.reason,'')))='already used'
                       ) THEN 1 ELSE 0 END AS rejected_already_used
                FROM clip_candidates c JOIN sources s ON s.id=c.source_id
                WHERE c.profile_id IN ({placeholders}) AND (
                  c.status IN ('approved','exported') OR EXISTS(
                    SELECT 1 FROM review_decisions d
                    WHERE d.candidate_id=c.id AND d.decision='rejected'
                      AND LOWER(TRIM(COALESCE(d.reason,'')))='already used'
                  )
                )""",
            tuple(sorted(profile_ids)),
        )

    def _prior_use_matches(
        self,
        candidate: Mapping[str, Any],
        references: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        candidate_shingles = self._shingle_keys(candidate.get("id"), candidate.get("transcript_excerpt"))
        if not candidate_shingles:
            return []
        index, sizes = self._prior_use_index(references)
        shared_with: dict[int, int] = {}
        for key in candidate_shingles:
            for position in index.get(key, ()):
                shared_with[position] = shared_with.get(position, 0) + 1
        matches: list[dict[str, Any]] = []
        for position in sorted(shared_with):  # the references' own order, as before
            reference = references[position]
            if (
                reference["id"] == candidate.get("id")
                or reference["source_id"] == candidate.get("source_id")
                or reference.get("profile_id") != candidate.get("profile_id")
            ):
                continue
            shared = shared_with[position]
            similarity = shared / min(len(candidate_shingles), sizes[position])
            if shared < 6 or similarity < 0.72:
                continue
            basis = "exported" if reference["status"] == "exported" else "approved" if reference["status"] == "approved" else "already_used"
            matches.append({
                "candidate_id": reference["id"],
                "title": reference["title"],
                "source_id": reference["source_id"],
                "source_name": reference["matched_source_name"],
                "status": reference["status"],
                "match_basis": basis,
                "similarity": round(similarity * 100),
            })
        return sorted(matches, key=lambda item: (-int(item["similarity"]), 0 if item["match_basis"] == "exported" else 1, str(item["title"])))

    def candidate_prior_use(self, candidate_id: str) -> dict[str, Any]:
        row = self.db.query_one("SELECT * FROM clip_candidates WHERE id=?", (candidate_id,))
        if not row:
            raise OperationError("candidate not found")
        matches = self._prior_use_matches(row, self._prior_use_reference_rows({str(row["profile_id"])}))
        title = str(row["title"])
        return {
            "candidate_id": candidate_id,
            "candidate_title": title,
            "profile_id": row["profile_id"],
            "matches": matches[:20],
            "count": len(matches),
            "threshold_percent": 72,
            "read_only": True,
            "automatic_decision": False,
            "message": (
                f"Found {len(matches)} strong prior-use match{'es' if len(matches) != 1 else ''} for {title}. "
                "This is a read-only transcript warning; you still make the review decision."
                if matches else
                f"Found no strong cross-source prior-use match for {title}. This does not prove the material is unique."
            ),
        }

    def _job_profile_lookups(self) -> dict[str, dict[str, str]]:
        """The two profile fallbacks ``_job`` needs, loaded once for a whole job list."""

        export_profiles: dict[str, str] = {}
        for item in self.db.query_all(
            """SELECT e.job_id,c.profile_id
               FROM exports e
               JOIN clip_candidates c ON c.id=e.candidate_id
               WHERE e.job_id IS NOT NULL
               ORDER BY e.rowid"""
        ):
            export_profiles.setdefault(item["job_id"], str(item["profile_id"]))
        source_profiles = {
            item["source_id"]: str(item["profile_id"])
            for item in self.db.query_all(
                """SELECT source_id,MIN(profile_id) AS profile_id
                   FROM clip_candidates
                   GROUP BY source_id
                   HAVING COUNT(DISTINCT profile_id)=1"""
            )
        }
        return {"exports": export_profiles, "sources": source_profiles}

    def _job(
        self, row: Mapping[str, Any], profile_lookups: Optional[Mapping[str, Mapping[str, str]]] = None,
    ) -> dict[str, Any]:
        status = "paused" if row.get("pause_requested") and row["status"] in {"queued", "running"} else row["status"]
        try:
            payload = json.loads(row.get("payload_json") or "{}")
        except (TypeError, json.JSONDecodeError):
            payload = {}
        if not isinstance(payload, Mapping):
            payload = {}
        try:
            result = json.loads(row.get("result_json") or "{}")
        except (TypeError, json.JSONDecodeError):
            result = {}
        if not isinstance(result, Mapping):
            result = {}
        profile_id = str(payload.get("profile_id") or "").strip() or None
        target_stage: Optional[str] = None
        if row.get("kind") == "process_source":
            target_stage = str(payload.get("target_stage") or "candidates")
        if profile_id is None and row.get("kind") in {"export", "export_candidate"}:
            if profile_lookups is not None:
                profile_id = profile_lookups["exports"].get(row["id"])
            else:
                export_profile = self.db.query_one(
                    """SELECT c.profile_id
                       FROM exports e
                       JOIN clip_candidates c ON c.id=e.candidate_id
                       WHERE e.job_id=?""",
                    (row["id"],),
                )
                profile_id = str(export_profile["profile_id"]) if export_profile else None
        if profile_id is None and row.get("source_id"):
            if profile_lookups is not None:
                profile_id = profile_lookups["sources"].get(row["source_id"])
            else:
                source_profiles = self.db.query_all(
                    "SELECT DISTINCT profile_id FROM clip_candidates WHERE source_id=? LIMIT 2",
                    (row["source_id"],),
                )
                if len(source_profiles) == 1:
                    profile_id = str(source_profiles[0]["profile_id"])
        # Keep job payloads, model replies and raw per-clip errors private.
        # The review rail only needs the returned order and which clips to check.
        batch = {}
        if target_stage == "codex_auto_clip" and "created_count" in result:
            batch = {
                "created_count": result["created_count"],
                "created_candidate_ids": result.get("created_candidate_ids") or [],
                "directed_count": result.get("directed_count"),
                "framing_review_ids": [
                    failure["candidate_id"] for failure in (result.get("direct_failures") or [])
                    if isinstance(failure, Mapping) and failure.get("candidate_id")
                ],
            }
        return {
            "id": row["id"],
            "type": row["kind"],
            **batch,
            "label": row["stage"].replace("_", " ").title() if row["stage"] else row["kind"],
            "profile_id": profile_id,
            "source_id": row["source_id"],
            "status": status,
            "progress": row["progress"],
            "message": row["stage"],
            "error": row["error"],
            "created_at": row["created_at"],
            "target_stage": target_stage,
            "candidate_id": str(result.get("candidate_id") or "").strip() or None,
            # How long each step took; only jobs run since this was recorded have it.
            **({"step_timings": timings} if (timings := self._step_timings(row)) else {}),
        }

    @staticmethod
    def _step_timings(row: Mapping[str, Any]) -> list[dict[str, Any]]:
        try:
            steps = json.loads(row.get("timings_json") or "[]")
        except (TypeError, ValueError):
            return []
        return [
            {"step": str(item["step"]), "started_at": item.get("started_at"),
             "seconds": item["seconds"] if isinstance(item.get("seconds"), (int, float)) else None,
             "running": "seconds" not in item}
            for item in steps if isinstance(item, Mapping) and item.get("step")
        ] if isinstance(steps, list) else []

    def _export(
        self, row: Mapping[str, Any], *,
        jobs: Optional[Mapping[str, Mapping[str, Any]]] = None,
        candidates: Optional[Mapping[str, Mapping[str, Any]]] = None,
    ) -> dict[str, Any]:
        status = "running" if row["status"] == "rendering" else row["status"]
        job = (jobs.get(row["job_id"]) if jobs is not None else
               self.db.query_one("SELECT * FROM processing_jobs WHERE id = ?", (row["job_id"],)))
        if job and job.get("pause_requested") and job["status"] in {"queued", "running"}:
            status = "paused"
        candidate = (candidates.get(row["candidate_id"]) if candidates is not None else self.db.query_one(
            """SELECT c.title,c.source_id,c.profile_id,c.template_id,c.template_snapshot_json,
                      p.name AS profile_name,s.filename AS source_name
               FROM clip_candidates c
               JOIN page_profiles p ON p.id=c.profile_id
               JOIN sources s ON s.id=c.source_id
               WHERE c.id=?""",
            (row["candidate_id"],),
        )) or {}
        try:
            settings = json.loads(row.get("settings_json") or "{}")
        except (TypeError, json.JSONDecodeError):
            settings = {}
        stored_style = settings.get("render_style") if isinstance(settings, Mapping) else None
        render_style = dict(stored_style) if isinstance(stored_style, Mapping) else {}
        style_source = "export_snapshot" if render_style else None
        if not render_style:
            cache_key = (str(row["candidate_id"]), int(row.get("timeline_revision") or 0))
            with self._cache_lock:
                cached_style = self._legacy_export_style_cache.get(cache_key)
            if cached_style is not None:
                if cached_style:
                    render_style = dict(cached_style)
                    style_source = "timeline_revision"
            else:
                timeline_row = self.db.query_one("SELECT id FROM edit_timelines WHERE candidate_id=?", (row["candidate_id"],))
                revision_row = self.db.query_one(
                    "SELECT data_json FROM timeline_revisions WHERE timeline_id=? AND revision=?",
                    (timeline_row["id"], row.get("timeline_revision")),
                ) if timeline_row else None
                try:
                    timeline = json.loads(revision_row["data_json"]) if revision_row else {}
                except (TypeError, json.JSONDecodeError):
                    timeline = {}
                if isinstance(timeline, Mapping) and timeline:
                    captions = timeline.get("captions", {})
                    caption_style = captions.get("style", {}) if isinstance(captions, Mapping) else {}
                    output = timeline.get("output", {})
                    timeline_template_id = str(timeline.get("template_id") or "").strip()
                    template_name = None
                    if timeline_template_id and timeline_template_id == str(candidate.get("template_id") or "").strip():
                        try:
                            assigned_snapshot = json.loads(candidate.get("template_snapshot_json") or "null")
                        except (TypeError, json.JSONDecodeError):
                            assigned_snapshot = None
                        if isinstance(assigned_snapshot, Mapping) and str(assigned_snapshot.get("id") or "") == timeline_template_id:
                            template_name = str(assigned_snapshot.get("name") or "").strip() or None
                    render_style = {
                        "template_id": timeline_template_id or None,
                        "template_name": template_name,
                        "font_family": str(caption_style.get("fontFamily") or "").strip() or None if isinstance(caption_style, Mapping) else None,
                        "animation": str(caption_style.get("animation") or "").strip() or None if isinstance(caption_style, Mapping) else None,
                        "format": str(output.get("format") or "").strip() or None if isinstance(output, Mapping) else None,
                        "layout": str(timeline.get("layout") or "").strip() or None,
                    }
                    style_source = "timeline_revision"
                with self._cache_lock:
                    if len(self._legacy_export_style_cache) >= 2000:
                        self._legacy_export_style_cache.clear()
                    self._legacy_export_style_cache[cache_key] = dict(render_style)
        return {
            "id": row["id"],
            "job_id": row["job_id"],
            "candidate_id": row["candidate_id"],
            "candidate_title": candidate.get("title", "Clip"),
            "source_id": candidate.get("source_id"),
            "source_name": candidate.get("source_name"),
            "profile_id": candidate.get("profile_id"),
            "profile_name": candidate.get("profile_name"),
            "is_draft": bool(row["is_draft"]),
            "type": "export",
            "label": "Draft export" if row["is_draft"] else "Final export",
            "status": status,
            "progress": job["progress"] if job else (1 if status == "completed" else 0),
            "message": job["stage"] if job else row["status"],
            "error": row["error"],
            "output_path": row["output_path"],
            "created_at": row["created_at"],
            "completed_at": row.get("completed_at"),
            "timeline_revision": row.get("timeline_revision"),
            "template_id": render_style.get("template_id"),
            "template_name": render_style.get("template_name"),
            "render_style": render_style or None,
            "style_source": style_source,
        }

    def health(self) -> dict[str, Any]:
        return {
            "status": "ok",
            "version": app_version(),
            "database": str(self.config.database_path),
            "ffmpeg": shutil.which(self.config.ffmpeg_path) or self.config.ffmpeg_path,
        }

    def resolve_default_profile_id(self, requested: Optional[str] = None) -> str:
        if requested and requested.strip():
            return requested.strip()
        pref = self.db.query_one("SELECT value FROM app_preferences WHERE key='active_profile_id'")
        if pref and pref.get("value"):
            exists = self.db.query_one("SELECT id FROM page_profiles WHERE id=?", (pref["value"],))
            if exists:
                return str(exists["id"])
        first = self.db.query_one("SELECT id FROM page_profiles ORDER BY rowid ASC LIMIT 1")
        if first:
            return str(first["id"])
        raise OperationError("page profile not found")

    def system_readiness(self, profile_id: Optional[str] = None) -> dict[str, Any]:
        """Run bounded local diagnostics without repairing or mutating anything."""

        resolved_profile_id = self.resolve_default_profile_id(profile_id)
        profile = self.db.query_one("SELECT id,name FROM page_profiles WHERE id=?", (resolved_profile_id,))
        if not profile:
            raise OperationError("page profile not found")
        profile_id = str(profile["id"])
        checks: list[dict[str, Any]] = []

        def add(key: str, label: str, status: str, detail: str, **evidence: Any) -> None:
            checks.append({"key": key, "label": label, "status": status, "detail": detail, **evidence})

        try:
            quick_rows = self.db.query_all("PRAGMA quick_check")
            quick_values = [str(next(iter(row.values()), "")) for row in quick_rows]
            database_ok = quick_values == ["ok"]
            add(
                "database", "Project library", "ready" if database_ok else "blocked",
                "SQLite quick check passed." if database_ok else "SQLite reported an integrity problem; stop using the library and restore a verified snapshot.",
                result=quick_values,
            )
        except Exception as exc:
            add("database", "Project library", "blocked", f"SQLite could not complete its quick check: {exc}")

        try:
            expected_versions = {
                int(path.name.split("_", 1)[0])
                for path in self.db.migrations_dir.glob("[0-9][0-9][0-9][0-9]_*.sql")
            }
            applied_versions = {
                int(row["version"]) for row in self.db.query_all("SELECT version FROM schema_migrations")
            }
            missing_versions = sorted(expected_versions - applied_versions)
            add(
                "schema", "Database schema", "ready" if not missing_versions else "blocked",
                f"All {len(expected_versions)} database migrations are applied."
                if not missing_versions else f"Missing database migration versions: {', '.join(map(str, missing_versions))}.",
                applied_count=len(applied_versions), expected_count=len(expected_versions),
            )
        except (OSError, TypeError, ValueError) as exc:
            add("schema", "Database schema", "blocked", f"Schema versions could not be checked: {exc}")

        def executable_check(key: str, label: str, configured: str) -> None:
            resolved = shutil.which(configured)
            if not resolved:
                configured_path = Path(configured)
                if configured_path.is_file():
                    resolved = str(configured_path.resolve())
            if not resolved:
                add(key, label, "blocked", f"{label} is not available on the configured local path.")
                return
            try:
                kwargs: dict[str, Any] = {
                    "capture_output": True, "text": True, "timeout": 5, "check": False,
                }
                if sys.platform == "win32":
                    kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
                result = subprocess.run([resolved, "-version"], **kwargs)
                first_line = (result.stdout or result.stderr or "").splitlines()
                version = first_line[0].strip() if first_line else label
                add(
                    key, label, "ready" if result.returncode == 0 else "blocked",
                    f"Available locally · {version}" if result.returncode == 0 else f"{label} was found but its version check failed.",
                    path=resolved,
                )
            except (OSError, subprocess.SubprocessError) as exc:
                add(key, label, "blocked", f"{label} could not start safely: {exc}", path=resolved)

        executable_check("ffmpeg", "FFmpeg renderer", self.config.ffmpeg_path)
        executable_check("ffprobe", "FFprobe inspector", self.config.ffprobe_path)

        def storage_check(key: str, label: str, path: Path) -> None:
            try:
                usage = shutil.disk_usage(path)
                free_gib = usage.free / (1024 ** 3)
                status = "blocked" if free_gib < 1 else "attention" if free_gib < 10 else "ready"
                detail = (
                    f"{free_gib:.1f} GB free · rendering is blocked below 1 GB."
                    if status == "blocked" else
                    f"{free_gib:.1f} GB free · consider clearing managed cache or moving the data directory."
                    if status == "attention" else
                    f"{free_gib:.1f} GB free on {path.drive or path}."
                )
                add(key, label, status, detail, free_bytes=usage.free, path=str(path))
            except OSError as exc:
                add(key, label, "blocked", f"Storage could not be checked: {exc}", path=str(path))

        storage_check("working_storage", "Working storage", self.config.data_dir)
        storage_check("export_storage", "Export storage", self.config.output_dir)

        automatic_backup_hours = self.config.automatic_library_backup_hours
        backup_runtime_error = (
            str(self.automatic_library_backup.get("error") or "").strip()
            if isinstance(self.automatic_library_backup, Mapping) else ""
        )
        try:
            backup_state = self.library_backups.latest_status()
            latest_backup = backup_state.get("backup")
            invalid_backups = int(backup_state.get("invalid_count") or 0)
            if automatic_backup_hours <= 0:
                add(
                    "library_backup", "Library safety copy", "optional",
                    "Automatic project-library snapshots are disabled; manual verified backups remain available in Page Setup.",
                    automatic=False, invalid_count=invalid_backups,
                )
            elif backup_runtime_error:
                add(
                    "library_backup", "Library safety copy", "attention",
                    f"Today's automatic safety copy could not be verified: {backup_runtime_error}",
                    automatic=True, invalid_count=invalid_backups,
                )
            elif not isinstance(latest_backup, Mapping):
                add(
                    "library_backup", "Library safety copy", "attention",
                    "No verified project-library snapshot is currently available. Clipzzz will try again on the next launch.",
                    automatic=True, invalid_count=invalid_backups,
                )
            else:
                created_at = datetime.fromisoformat(str(latest_backup.get("created_at") or "").replace("Z", "+00:00"))
                if created_at.tzinfo is None:
                    created_at = created_at.replace(tzinfo=timezone.utc)
                age_hours = max(0.0, (datetime.now(timezone.utc) - created_at.astimezone(timezone.utc)).total_seconds() / 3600)
                status = "ready" if age_hours <= automatic_backup_hours else "attention"
                origin = "Automatic" if latest_backup.get("origin") == "automatic" else "Manual"
                add(
                    "library_backup", "Library safety copy", status,
                    f"{origin} verified snapshot is {age_hours:.1f} hours old and contains project records only."
                    if status == "ready" else
                    f"The newest verified snapshot is {age_hours:.1f} hours old. Clipzzz will refresh it on the next launch.",
                    automatic=True, origin=latest_backup.get("origin"), age_hours=round(age_hours, 2),
                    created_at=latest_backup.get("created_at"), invalid_count=invalid_backups,
                )
        except (LibraryBackupError, OSError, TypeError, ValueError) as exc:
            add(
                "library_backup", "Library safety copy", "attention",
                f"Library safety copies could not be inspected: {exc}", automatic=automatic_backup_hours > 0,
            )

        templates = self.db.query_all(
            "SELECT id,name FROM clip_templates WHERE profile_id=? AND archived_at IS NULL ORDER BY created_at",
            (profile_id,),
        )
        verified_templates = 0
        for template in templates:
            try:
                if self.template_verification.current_status(str(template["id"])):
                    verified_templates += 1
            except (TemplateError, OSError, ValueError):
                continue
        template_status = "blocked" if not templates else "ready" if verified_templates == len(templates) else "attention"
        add(
            "templates", "Page clip styles", template_status,
            "This page has no active reusable clip template."
            if not templates else
            ("The active style has current real-render evidence." if len(templates) == 1 else f"All {len(templates)} active styles have current real-render evidence.")
            if verified_templates == len(templates) else
            f"{verified_templates} of {len(templates)} active style{'s' if len(templates) != 1 else ''} have current real-render evidence.",
            active_count=len(templates), verified_count=verified_templates,
        )

        source_rows = self.db.query_all("SELECT id,original_path FROM sources")
        missing_sources = [row for row in source_rows if not Path(str(row["original_path"])).is_file()]
        add(
            "originals", "Imported originals", "attention" if missing_sources else "ready",
            f"{len(missing_sources)} of {len(source_rows)} original file{'s' if len(source_rows) != 1 else ''} need reconnecting. Existing project data remains safe."
            if missing_sources else
            ("The recorded original file is currently available." if len(source_rows) == 1 else f"All {len(source_rows)} recorded original files are currently available."),
            source_count=len(source_rows), missing_count=len(missing_sources),
        )

        runtime = self.agent_runtime_status(refresh=True)
        ollama = runtime["ollama"]
        add(
            "local_ai", "Optional local planner", "ready" if ollama["available"] else "optional",
            f"Ollama model {ollama['model']} is reachable for opt-in command interpretation."
            if ollama["available"] else f"Ollama is optional and currently unavailable. Deterministic clip tools remain fully active. {ollama.get('reason') or ''}".strip(),
            model=ollama["model"], available=ollama["available"],
        )
        transcription = runtime["transcription"]
        add(
            "voice", "Local voice drafting", "optional",
            f"Configured for {transcription['model']} on {str(transcription['device_preference']).upper()} preference; the model may download on first use and no audio is sent to cloud services.",
            model=transcription["model"], device_preference=transcription["device_preference"],
        )

        blocked_count = sum(check["status"] == "blocked" for check in checks)
        attention_count = sum(check["status"] == "attention" for check in checks)
        optional_count = sum(check["status"] == "optional" for check in checks)
        overall = "blocked" if blocked_count else "attention" if attention_count else "ready"
        message = (
            f"Clipzzz has {blocked_count} blocking local setup problem{'s' if blocked_count != 1 else ''}. I changed nothing."
            if blocked_count else
            f"Clipzzz is ready, with {attention_count} item{'s' if attention_count != 1 else ''} worth attention. I changed nothing."
            if attention_count else
            "Clipzzz's required local systems are ready. I changed nothing."
        )
        return {
            "profile_id": profile["id"], "profile_name": profile["name"],
            "overall": overall, "blocked_count": blocked_count,
            "attention_count": attention_count, "optional_count": optional_count,
            "checks": checks, "checked_at": datetime.now(timezone.utc).isoformat(),
            "read_only": True, "message": message,
        }

    def scan_watch_folders(self) -> list[dict[str, Any]]:
        """Auto-import new videos dropped into each show's watch folder.

        Throttled and lock-guarded; skips files still being written (modified
        within the last 3 seconds). Imports stop at the transcript stage.
        """
        if self._closing.is_set() or not self._watch_scan_lock.acquire(blocking=False):
            return []
        try:
            now = time.monotonic()
            last = getattr(self, "_watch_scan_at", 0.0)
            if now - last < 45.0:
                return []
            self._watch_scan_at = now
            imported: list[dict[str, Any]] = []
            video_exts = {".mp4", ".mov", ".mkv", ".webm"}
            now_wall = time.time()
            for row in self.db.query_all("SELECT id, config_json FROM page_profiles"):
                if self._closing.is_set():
                    break
                try:
                    config = json.loads(row.get("config_json") or "{}")
                except (TypeError, json.JSONDecodeError):
                    continue
                folder = str(config.get("watch_folder") or "").strip()
                if not folder:
                    continue
                root = Path(folder)
                if not root.is_dir():
                    continue
                for path in sorted(root.iterdir()):
                    if self._closing.is_set():
                        break
                    if not path.is_file() or path.suffix.lower() not in video_exts:
                        continue
                    try:
                        st = path.stat()
                        if st.st_size <= 0 or (now_wall - st.st_mtime) < 3.0:
                            continue
                    except OSError:
                        continue
                    if self.db.query_one("SELECT id FROM sources WHERE original_path = ?", (str(path),)):
                        continue
                    try:
                        result = self.import_local_media(str(path), row["id"])
                        imported.append({"profile_id": row["id"], "source": result["source"]})
                    except Exception:
                        continue
            return imported
        finally:
            self._watch_scan_lock.release()

    def _trigger_watch_folder_scan_async(self) -> None:
        if self._closing.is_set():
            return
        if self._watch_scan_thread and self._watch_scan_thread.is_alive():
            return
        now = time.monotonic()
        if now - getattr(self, "_watch_scan_at", 0.0) < 45.0:
            return
        self._watch_scan_thread = threading.Thread(
            target=self.scan_watch_folders,
            name="stanley-watch-scan",
            daemon=True,
        )
        self._watch_scan_thread.start()

    def auto_identify_speakers(self) -> None:
        """Queue diarization once for any transcribed source that has no speaker evidence.

        create_speaker_job already refuses duplicates and sources with existing
        speakers; we additionally only auto-queue when no identify job has ever
        run, so a failed run never loops (manual retry stays available).
        """

        rows = self.db.query_all(
            """SELECT t.source_id FROM transcripts t
               WHERE NOT EXISTS (SELECT 1 FROM speakers s WHERE s.source_id = t.source_id)
                 AND NOT EXISTS (SELECT 1 FROM processing_jobs j
                                 WHERE j.source_id = t.source_id AND j.kind = 'identify_speakers')"""
        )
        for row in rows:
            try:
                self.jobs.create_speaker_job(row["source_id"], None)
            except Exception:
                continue

    def bootstrap(self) -> dict[str, Any]:
        # Throttle episode/watch folder filesystem scans on live installs so
        # background polls don't re-walk disk every few seconds.
        now_mono = time.monotonic()
        last_scan = getattr(self, "_last_bootstrap_fs_scan", 0.0)
        if self.config.allow_fixture_sidecars or (now_mono - last_scan) >= 30.0:
            self._last_bootstrap_fs_scan = now_mono
            if self.config.retire_demo_content:
                try:
                    from .show_seed import ensure_episode_folder_shows

                    ensure_episode_folder_shows(self.db, self.config.episode_library_dir)
                except Exception:
                    # A missing, temporarily unavailable, or unusual folder must
                    # never stop Clipzzz from opening its existing shows.
                    pass
            try:
                self._trigger_watch_folder_scan_async()
            except Exception:
                pass
        # Speaker analysis is intentionally explicit. Starting it for every
        # transcript while the first screen loads can starve the desktop UI on
        # long episodes; the Agent/Activity controls can queue it when needed.
        profiles = [self._profile(row) for row in self.db.query_all("SELECT * FROM page_profiles ORDER BY created_at")]
        batches = self.list_batches()
        notifications = self.notifications.list()
        runtime = self.agent_runtime_status()
        preferred_profile = self.db.query_one(
            "SELECT value FROM app_preferences WHERE key='active_profile_id'"
        )
        preferred_source = self.db.query_one(
            "SELECT value FROM app_preferences WHERE key='active_source_id'"
        )
        profile_ids = {profile["id"] for profile in profiles}
        active_profile_id = str(preferred_profile["value"]) if preferred_profile else None
        if active_profile_id not in profile_ids:
            active_profile_id = profiles[0]["id"] if profiles else None
        sources = self.list_sources(cached_availability=True)
        source_ids = {source["id"] for source in sources}
        active_source_id = str(preferred_source["value"]) if preferred_source else None
        if active_source_id not in source_ids:
            active_source_id = None
        candidates = self.list_candidates()
        for item in candidates:
            excerpt = item.get("transcript_excerpt")
            if isinstance(excerpt, str) and len(excerpt) > 240:
                item["transcript_excerpt"] = excerpt[:237].rstrip() + "..."
        jobs = self.list_jobs(bounded_recent=150)
        return {
            "api_version": "1",
            "app_version": app_version(),
            "profiles": profiles,
            "active_profile_id": active_profile_id,
            "active_source_id": active_source_id,
            "templates": self.list_templates(),
            "sources": sources,
            "candidates": candidates,
            "jobs": jobs,
            "batches": batches,
            "exports": self.list_exports(),
            "montages": self.list_montages(),
            "notifications": notifications,
            "unread_notifications": self.notifications.unread_count(),
            "capabilities": {
                "ollama_available": runtime["ollama"]["available"],
                "ollama_detected": runtime["ollama"]["detected"],
                "ollama_model": runtime["ollama"]["model"],
                "ollama_reason": runtime["ollama"]["reason"],
                "agent_enabled": True,
                "hardware_acceleration": "NVIDIA CUDA transcription / NVENC preferred; CPU / libx264 fallback",
                "fixture_sidecars": self.config.allow_fixture_sidecars,
                "channel": self.config.channel,
            },
        }

    def remember_active_profile(self, profile_id: str) -> dict[str, Any]:
        clean_profile_id = str(profile_id or "").strip()
        if not clean_profile_id or not self.db.query_one(
            "SELECT id FROM page_profiles WHERE id=?", (clean_profile_id,)
        ):
            raise OperationError("profile not found")
        with self.db.transaction() as connection:
            connection.execute(
                """INSERT INTO app_preferences(key,value,updated_at)
                   VALUES ('active_profile_id',?,CURRENT_TIMESTAMP)
                   ON CONFLICT(key) DO UPDATE SET
                       value=excluded.value,
                       updated_at=CURRENT_TIMESTAMP""",
                (clean_profile_id,),
            )
        return {"active_profile_id": clean_profile_id, "remembered": True}

    def remember_active_source(self, source_id: str) -> dict[str, Any]:
        clean_source_id = str(source_id or "").strip()
        if not clean_source_id or not self.db.query_one(
            "SELECT id FROM sources WHERE id=?", (clean_source_id,)
        ):
            raise OperationError("source not found")
        with self.db.transaction() as connection:
            connection.execute(
                """INSERT INTO app_preferences(key,value,updated_at)
                   VALUES ('active_source_id',?,CURRENT_TIMESTAMP)
                   ON CONFLICT(key) DO UPDATE SET
                       value=excluded.value,
                       updated_at=CURRENT_TIMESTAMP""",
                (clean_source_id,),
            )
        return {"active_source_id": clean_source_id, "remembered": True}

    def agent_draft(self, profile_id: str) -> dict[str, Any]:
        clean_profile_id = str(profile_id or "").strip()
        if not clean_profile_id or not self.db.query_one(
            "SELECT id FROM page_profiles WHERE id=?", (clean_profile_id,)
        ):
            raise OperationError("profile not found")
        row = self.db.query_one(
            "SELECT value,updated_at FROM app_preferences WHERE key=?",
            (f"agent_draft:{clean_profile_id}",),
        )
        return {
            "profile_id": clean_profile_id,
            "text": str(row["value"]) if row else "",
            "updated_at": row["updated_at"] if row else None,
        }

    def remember_agent_draft(self, profile_id: str, text: str) -> dict[str, Any]:
        clean_profile_id = str(profile_id or "").strip()
        if not clean_profile_id or not self.db.query_one(
            "SELECT id FROM page_profiles WHERE id=?", (clean_profile_id,)
        ):
            raise OperationError("profile not found")
        draft_text = str(text or "")
        key = f"agent_draft:{clean_profile_id}"
        with self.db.transaction() as connection:
            if draft_text.strip():
                connection.execute(
                    """INSERT INTO app_preferences(key,value,updated_at)
                       VALUES (?,?,CURRENT_TIMESTAMP)
                       ON CONFLICT(key) DO UPDATE SET
                           value=excluded.value,
                           updated_at=CURRENT_TIMESTAMP""",
                    (key, draft_text),
                )
            else:
                connection.execute("DELETE FROM app_preferences WHERE key=?", (key,))
        return {"profile_id": clean_profile_id, "text": draft_text if draft_text.strip() else "", "remembered": bool(draft_text.strip())}

    def agent_template_preference(self, profile_id: str) -> dict[str, Any]:
        clean_profile_id = str(profile_id or "").strip()
        if not clean_profile_id or not self.db.query_one(
            "SELECT id FROM page_profiles WHERE id=?", (clean_profile_id,)
        ):
            raise OperationError("profile not found")
        preference = self.db.query_one(
            "SELECT value,updated_at FROM app_preferences WHERE key=?",
            (f"agent_template:{clean_profile_id}",),
        )
        template_id = str(preference["value"]) if preference else ""
        active_template = self.db.query_one(
            "SELECT id FROM clip_templates WHERE id=? AND profile_id=? AND archived_at IS NULL",
            (template_id, clean_profile_id),
        ) if template_id else None
        return {
            "profile_id": clean_profile_id,
            "template_id": template_id if active_template else None,
            "updated_at": preference["updated_at"] if preference and active_template else None,
        }

    def remember_agent_template(self, profile_id: str, template_id: str) -> dict[str, Any]:
        clean_profile_id = str(profile_id or "").strip()
        clean_template_id = str(template_id or "").strip()
        if not clean_profile_id or not self.db.query_one(
            "SELECT id FROM page_profiles WHERE id=?", (clean_profile_id,)
        ):
            raise OperationError("profile not found")
        if not clean_template_id or not self.db.query_one(
            "SELECT id FROM clip_templates WHERE id=? AND profile_id=? AND archived_at IS NULL",
            (clean_template_id, clean_profile_id),
        ):
            raise OperationError("template is not active on this profile")
        with self.db.transaction() as connection:
            connection.execute(
                """INSERT INTO app_preferences(key,value,updated_at)
                   VALUES (?,?,CURRENT_TIMESTAMP)
                   ON CONFLICT(key) DO UPDATE SET
                       value=excluded.value,
                       updated_at=CURRENT_TIMESTAMP""",
                (f"agent_template:{clean_profile_id}", clean_template_id),
            )
        return {
            "profile_id": clean_profile_id,
            "template_id": clean_template_id,
            "remembered": True,
        }

    def agent_runtime_status(self, refresh: bool = False) -> dict[str, Any]:
        ollama = self.agent_planner.status(max_age_seconds=0.0 if refresh else 30.0)
        return {
            "default_planner": "deterministic",
            "deterministic_tools_active": True,
            "candidate_ranking": {
                "engine": "transparent deterministic page rules",
                "uses_language_model": False,
            },
            "ollama": {
                "detected": bool(ollama.get("detected")),
                "available": bool(ollama.get("available")),
                "model": str(ollama.get("model") or self.config.ollama_model),
                "reason": ollama.get("reason"),
                "opt_in_per_request": True,
                "role": "structured command interpretation only",
            },
            "transcription": {
                "engine": "faster-whisper",
                "model": self.config.voice_whisper_model,
                "device_preference": self.config.whisper_device,
                "local_only": True,
            },
            "privacy": "local_only",
        }

    def _source_is_available(self, original_path: str, *, cached: bool = False) -> bool:
        if not original_path:
            return False
        cache = getattr(self, "_source_availability_cache", None)
        now = time.monotonic()
        if cached and cache is not None:
            with self._cache_lock:
                entry = cache.get(original_path)
            if entry is not None and now - entry[0] < 10.0:
                return entry[1]
        available = Path(original_path).is_file()
        if cache is not None:
            with self._cache_lock:
                if len(cache) >= 2000:
                    cache.clear()
                cache[original_path] = (now, available)
        return available

    def list_sources(self, *, cached_availability: bool = False) -> list[dict[str, Any]]:
        rows = self.db.query_all("SELECT * FROM sources ORDER BY created_at DESC")
        return [self._source(row, cached_availability=cached_availability) for row in rows]

    def list_episode_library(self, profile_id: Optional[str] = None) -> dict[str, Any]:
        """List the bounded read-only episode folders, including unimported files.

        Unlike ``list_sources``, this never hashes, probes, imports, transcribes, or
        writes anything. It gives the in-app editor exact authorised paths so it
        can see the complete show library before choosing an episode to import.
        """

        configured_root = self.config.episode_library_dir
        root = configured_root.resolve() if configured_root else None
        base = {
            "root": str(root) if root else None,
            "profile_id": profile_id,
            "read_only": True,
            "categories": [],
            "episodes": [],
            "episode_count": 0,
            "imported_count": 0,
        }
        if root is None:
            return {**base, "available": False, "reason": "episode library folder is not configured"}
        if not root.is_dir():
            return {**base, "available": False, "reason": "episode library folder is unavailable"}

        profiles = self.db.query_all("SELECT id,slug,name FROM page_profiles ORDER BY created_at,id")
        profile_by_key: dict[str, dict[str, Any]] = {}
        for profile in profiles:
            for value in (profile.get("name"), profile.get("slug"), profile.get("id")):
                key = _episode_category_key(str(value or ""))
                if key:
                    profile_by_key.setdefault(key, profile)
        requested_profile = next((row for row in profiles if row["id"] == profile_id), None) if profile_id else None
        if profile_id and requested_profile is None:
            raise OperationError("profile not found")
        requested_keys = {
            _episode_category_key(str(value or ""))
            for value in ((requested_profile or {}).get("name"), (requested_profile or {}).get("slug"), profile_id)
            if value
        }

        imported_rows = self.db.query_all(
            """SELECT s.id,s.original_path,s.status,
                      EXISTS(SELECT 1 FROM transcripts t WHERE t.source_id=s.id) AS transcript_ready
               FROM sources s"""
        )
        imported_by_path = {
            os.path.normcase(os.path.abspath(str(row["original_path"]))): row
            for row in imported_rows
        }

        categories: list[dict[str, Any]] = []
        episodes: list[dict[str, Any]] = []
        for category_path in sorted((path for path in root.iterdir() if path.is_dir()), key=lambda path: path.name.casefold()):
            try:
                category_resolved = category_path.resolve(strict=True)
                if not category_resolved.is_relative_to(root):
                    continue
            except (OSError, RuntimeError):
                continue
            category_key = _episode_category_key(category_path.name)
            matched_profile = profile_by_key.get(category_key)
            matches_requested = not requested_profile or category_key in requested_keys
            if requested_profile and not matches_requested:
                continue
            category_episodes: list[dict[str, Any]] = []
            for candidate in sorted(category_path.rglob("*"), key=lambda path: str(path).casefold()):
                if not candidate.is_file() or candidate.suffix.casefold() not in EPISODE_LIBRARY_EXTENSIONS:
                    continue
                try:
                    resolved = candidate.resolve(strict=True)
                    if not resolved.is_relative_to(root):
                        continue
                except (OSError, RuntimeError):
                    continue
                imported = imported_by_path.get(os.path.normcase(os.path.abspath(str(resolved))))
                item = {
                    "name": resolved.name,
                    "path": str(resolved),
                    "category": category_path.name,
                    "extension": resolved.suffix.casefold(),
                    "size_bytes": resolved.stat().st_size,
                    "imported": imported is not None,
                    "source_id": imported.get("id") if imported else None,
                    "status": imported.get("status") if imported else "not_imported",
                    "transcript_ready": bool(imported and imported.get("transcript_ready")),
                }
                category_episodes.append(item)
                episodes.append(item)
            categories.append({
                "name": category_path.name,
                "path": str(category_resolved),
                "profile_id": matched_profile.get("id") if matched_profile else None,
                "episode_count": len(category_episodes),
            })

        return {
            **base,
            "available": True,
            "categories": categories,
            "episodes": episodes,
            "episode_count": len(episodes),
            "imported_count": sum(1 for item in episodes if item["imported"]),
        }

    def list_notifications(self, limit: int = 100) -> list[dict[str, Any]]:
        return self.notifications.list(limit)

    def mark_notifications_read(self, notification_ids: Optional[list[str]] = None) -> dict[str, int]:
        updated = self.notifications.mark_read(notification_ids)
        return {"updated": updated, "unread": self.notifications.unread_count()}

    def list_new_sources(self, created_after: Optional[str] = None, limit: int = 20) -> list[dict[str, Any]]:
        safe_limit = max(1, min(100, int(limit)))
        if not created_after:
            rows = self.db.query_all("SELECT * FROM sources ORDER BY created_at DESC LIMIT ?", (safe_limit,))
            return [self._source(row) for row in rows]
        try:
            parsed = datetime.fromisoformat(created_after.strip().replace("Z", "+00:00"))
        except (TypeError, ValueError) as exc:
            raise OperationError("created_after must be an ISO date/time") from exc
        if parsed.tzinfo is not None:
            parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
        rows = self.db.query_all(
            "SELECT * FROM sources WHERE created_at > ? ORDER BY created_at DESC LIMIT ?",
            (parsed.strftime("%Y-%m-%d %H:%M:%S"), safe_limit),
        )
        return [self._source(row) for row in rows]

    def search_library(
        self,
        query: str,
        profile_id: Optional[str] = None,
        status: Optional[str] = None,
        limit: int = 50,
    ) -> dict[str, Any]:
        normalized = " ".join(query.split()).strip()
        if not normalized:
            raise OperationError("library search query cannot be blank")
        if len(normalized) > 200:
            raise OperationError("library search query is too long")
        if profile_id and not self.db.query_one("SELECT id FROM page_profiles WHERE id = ?", (profile_id,)):
            raise OperationError("profile not found")
        if status and status not in {"new", "reviewing", "approved", "rejected", "exported"}:
            raise OperationError("invalid candidate status filter")
        safe_limit = max(1, min(100, int(limit)))
        escaped = normalized.casefold().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pattern = f"%{escaped}%"

        source_rows = self.db.query_all(
            "SELECT * FROM sources WHERE LOWER(filename) LIKE ? ESCAPE '\\' ORDER BY created_at DESC LIMIT ?",
            (pattern, safe_limit),
        )
        clauses = [
            "(LOWER(c.title) LIKE ? ESCAPE '\\' OR LOWER(c.transcript_excerpt) LIKE ? ESCAPE '\\' OR LOWER(s.filename) LIKE ? ESCAPE '\\')"
        ]
        params: list[Any] = [pattern, pattern, pattern]
        if profile_id:
            clauses.append("c.profile_id = ?")
            params.append(profile_id)
        if status:
            clauses.append("c.status = ?")
            params.append(status)
        params.append(safe_limit)
        candidate_rows = self.db.query_all(
            f"""SELECT c.*, s.filename AS _source_name, t.current_revision AS _timeline_revision,
                       CASE WHEN t.id IS NOT NULL AND json_valid(t.data_json)
                            THEN json_extract(t.data_json, '$.template_id') END AS _timeline_template_id
            FROM clip_candidates c
            JOIN sources s ON s.id = c.source_id
            LEFT JOIN edit_timelines t ON t.candidate_id = c.id
            WHERE {' AND '.join(clauses)}
            ORDER BY c.overall_score DESC, c.created_at DESC LIMIT ?""",
            tuple(params),
        )
        template_names = {row["id"]: row["name"] for row in self.db.query_all("SELECT id,name FROM clip_templates")} if candidate_rows else {}
        return {
            "query": normalized,
            "profile_id": profile_id,
            "status": status,
            "sources": [self._source(row) for row in source_rows],
            "candidates": [self._candidate(row, template_names) for row in candidate_rows],
        }

    def check_duplicate_source(self, path: str) -> dict[str, Any]:
        result = self.media.check_duplicate(path)
        if result["source_id"]:
            source = self.db.query_one("SELECT * FROM sources WHERE id = ?", (result["source_id"],))
            result["source"] = self._source(source) if source else None
        else:
            result["source"] = None
        return result

    def create_monitor(self, profile_id: str, name: str, kind: str, locator: str, permission_basis: str, check_interval_minutes: int = 360) -> dict[str, Any]:
        return self.discovery.create(profile_id, name, kind, locator, permission_basis, check_interval_minutes)

    def list_monitors(self, profile_id: Optional[str] = None) -> list[dict[str, Any]]:
        return self.discovery.list(profile_id)

    def set_monitor_enabled(self, monitor_id: str, enabled: bool) -> dict[str, Any]:
        return self.discovery.set_enabled(monitor_id, enabled)

    def set_monitor_schedule_enabled(self, monitor_id: str, enabled: bool) -> dict[str, Any]:
        return self.discovery.set_schedule_enabled(monitor_id, enabled)

    def check_monitor(self, monitor_id: str) -> dict[str, Any]:
        return self.discovery.check(monitor_id)

    def list_discovered_items(self, monitor_id: Optional[str] = None, profile_id: Optional[str] = None, query: Optional[str] = None, limit: int = 100) -> list[dict[str, Any]]:
        return self.discovery.list_items(monitor_id, profile_id, query, limit)

    def link_discovered_source(self, item_id: str, source_id: str) -> dict[str, Any]:
        return self.discovery.link_local_source(item_id, source_id)

    def unlink_discovered_source(self, item_id: str) -> dict[str, Any]:
        return self.discovery.unlink_local_source(item_id)

    def list_templates(self, profile_id: Optional[str] = None, include_archived: bool = False) -> list[dict[str, Any]]:
        return self.template_service.list(profile_id, include_archived)

    def archive_template(self, template_id: str) -> dict[str, Any]:
        return self.template_service.archive(template_id)

    def unarchive_template(self, template_id: str) -> dict[str, Any]:
        return self.template_service.unarchive(template_id)

    def list_fonts(self) -> dict[str, Any]:
        return self.fonts.list()

    def import_font(self, filename: str, data: bytes) -> dict[str, Any]:
        return self.fonts.import_bytes(filename, data)

    def list_template_revisions(self, template_id: str) -> list[dict[str, Any]]:
        return self.template_service.list_revisions(template_id)

    def restore_template_revision(self, template_id: str, revision: int) -> dict[str, Any]:
        return self.template_service.restore(template_id, revision, actor="human_ui")

    def list_profile_presets(self) -> list[dict[str, Any]]:
        return self.template_service.list_profile_presets()

    def create_profile(self, name: str, base_profile_id: Optional[str], preset_id: Optional[str] = None) -> dict[str, Any]:
        if preset_id:
            return self._profile(self.template_service.create_profile_from_preset(name, preset_id))
        if not base_profile_id:
            return self._profile(self.template_service.create_profile_from_preset(name, "comedy"))
        return self._profile(self.template_service.create_profile(name, base_profile_id))

    def update_profile_config(self, profile_id: str, config: Mapping[str, Any]) -> dict[str, Any]:
        return self._profile(self.template_service.update_profile_config(profile_id, config))

    def apply_learning_proposal(self, profile_id: str, proposal_id: str) -> dict[str, Any]:
        insights = self.analytics.profile_insights(profile_id)
        proposal = insights["ranking_weight_proposal"]
        if not proposal.get("eligible") or not proposal.get("proposal_id"):
            raise OperationError(str(proposal.get("reason") or "ranking suggestion is not available"))
        if proposal["proposal_id"] != proposal_id:
            raise OperationError("ranking suggestion is stale; refresh Learning and review the latest evidence")
        row = self.db.query_one("SELECT * FROM page_profiles WHERE id=?", (profile_id,))
        if not row:
            raise OperationError("profile not found")
        config = json.loads(row["config_json"])
        ranking = dict(config.get("ranking") or {})
        ranking["weights"] = dict(proposal["suggested_weights"])
        config["ranking"] = ranking
        updated = self.template_service.update_profile_config(profile_id, config)
        return {
            "applied": True,
            "profile": self._profile(updated),
            "proposal": proposal,
            "message": "Ranking balance updated for future candidate generation. Existing clips were not rescored or changed.",
        }

    def apply_timing_learning_proposal(self, profile_id: str, proposal_id: str) -> dict[str, Any]:
        insights = self.analytics.profile_insights(profile_id)
        proposal = insights["timing_preference_proposal"]
        if not proposal.get("eligible") or not proposal.get("proposal_id"):
            raise OperationError(str(proposal.get("reason") or "timing suggestion is not available"))
        if proposal["proposal_id"] != proposal_id:
            raise OperationError("timing suggestion is stale; refresh Learning and review the latest human edits")
        row = self.db.query_one("SELECT * FROM page_profiles WHERE id=?", (profile_id,))
        if not row:
            raise OperationError("profile not found")
        config = json.loads(row["config_json"])
        timing = dict(config.get("timing") or {})
        suggested = proposal["suggested_timing"]
        timing["setup_padding_ms"] = int(suggested["setup_padding_ms"])
        timing["ending_padding_ms"] = int(suggested["ending_padding_ms"])
        timing["preserve_reaction"] = bool(suggested["preserve_reaction"])
        config["timing"] = timing
        updated = self.template_service.update_profile_config(profile_id, config)
        return {
            "applied": True,
            "profile": self._profile(updated),
            "proposal": proposal,
            "message": "Future clip padding updated from your confirmed human-edit pattern. Existing clips and timelines were not changed.",
        }

    def apply_caption_dictionary_proposal(self, profile_id: str, proposal_id: str) -> dict[str, Any]:
        insights = self.analytics.profile_insights(profile_id)
        proposal = insights["caption_dictionary_proposal"]
        if not proposal.get("eligible") or not proposal.get("proposal_id"):
            raise OperationError(str(proposal.get("reason") or "caption spelling suggestion is not available"))
        if proposal["proposal_id"] != proposal_id:
            raise OperationError("caption spelling suggestion is stale; refresh Learning and review the latest human corrections")
        original = str(proposal.get("original") or "").strip()
        corrected = str(proposal.get("corrected") or "").strip()
        if not original or not corrected:
            raise OperationError("caption spelling suggestion is incomplete")
        entry = self.remember_spelling(profile_id, original, corrected)
        return {
            "applied": True,
            "entry": entry,
            "proposal": proposal,
            "message": (
                f"Remembered ‘{original}’ → ‘{corrected}’ for future transcriptions on this page. "
                "Existing transcripts, captions, clips and exports were not changed."
            ),
        }

    def apply_performance_ranking_proposal(self, profile_id: str, proposal_id: str) -> dict[str, Any]:
        insights = self.analytics.profile_insights(profile_id)
        proposal = insights["performance_ranking_proposal"]
        if not proposal.get("eligible") or not proposal.get("proposal_id"):
            raise OperationError(str(proposal.get("reason") or "performance ranking suggestion is not available"))
        if proposal["proposal_id"] != proposal_id:
            raise OperationError("performance ranking suggestion is stale; refresh Learning and review the latest published results")
        row = self.db.query_one("SELECT * FROM page_profiles WHERE id=?", (profile_id,))
        if not row:
            raise OperationError("profile not found")
        config = json.loads(row["config_json"])
        ranking = dict(config.get("ranking") or {})
        ranking["weights"] = dict(proposal["suggested_weights"])
        config["ranking"] = ranking
        updated = self.template_service.update_profile_config(profile_id, config)
        return {
            "applied": True,
            "profile": self._profile(updated),
            "proposal": proposal,
            "message": (
                "Ranking balance updated for future candidate generation from your confirmed published-result pattern. "
                "Existing clips, scores, timelines, approvals and exports were not changed."
            ),
        }

    def create_template(self, profile_id: str, name: str, config: Mapping[str, Any], make_default: bool = False) -> dict[str, Any]:
        return self.template_service.create(profile_id, name, config, make_default)

    def update_template(self, template_id: str, name: str, config: Mapping[str, Any]) -> dict[str, Any]:
        return self.template_service.update(template_id, name, config)

    def duplicate_template(self, template_id: str, name: Optional[str] = None, make_default: bool = False) -> dict[str, Any]:
        return self.template_service.duplicate(template_id, name, make_default)

    def copy_template_to_profile(self, template_id: str, target_profile_id: str, name: Optional[str] = None, make_default: bool = False) -> dict[str, Any]:
        return self.template_service.copy_to_profile(template_id, target_profile_id, name, make_default)

    def set_default_template(self, profile_id: str, template_id: str) -> dict[str, Any]:
        return self.template_service.set_default(profile_id, template_id)

    def backup_template(self, template_id: str) -> dict[str, Any]:
        return self.template_backups.backup(template_id)

    def list_template_backups(self) -> list[dict[str, Any]]:
        return self.template_backups.list()

    def restore_template_backup(self, file_name: str, target_profile_id: str, make_default: bool = False) -> dict[str, Any]:
        return self.template_backups.restore(file_name, target_profile_id, make_default)

    def open_template_backup_folder(self) -> None:
        self._open(self.template_backups.ensure_folder())

    def backup_library(self) -> dict[str, Any]:
        return self.library_backups.create()

    def list_library_backups(self) -> list[dict[str, Any]]:
        return self.library_backups.list()

    def source_highlights(self, source_id: str, *, refresh: bool = False, cached_only: bool = False) -> dict[str, Any]:
        """YouTube replay peaks/chapters and subtitle speaker/laugh tags for one source."""
        return self.episode_signals.highlights(source_id, refresh=refresh, cached_only=cached_only)

    def list_moments(self, *, profile_id: Optional[str] = None, source_id: Optional[str] = None,
                     statuses: Iterable[str] = ("available",), limit: int = 20) -> dict[str, Any]:
        return self.moment_index.list(profile_id=profile_id, source_id=source_id, statuses=statuses, limit=limit)

    def save_moment_index(self, source_id: str, profile_id: str, moments: list[dict[str, Any]], model: Optional[str] = None) -> dict[str, Any]:
        return self.moment_index.save(source_id, profile_id, moments, model=model)

    def mark_moment(self, moment_id: str, status: str, reason: str = "") -> dict[str, Any]:
        return self.moment_index.mark(moment_id, status, reason)

    def make_moment_clip(self, moment_id: str, template_id: Optional[str] = None) -> dict[str, Any]:
        """Turn an indexed moment into a clip, finished in the background like an Auto Clip clip.

        The clip is created now (show template, the moment's range and title) and
        stays hidden from the library (`building`) until its speaker turns and
        camera scenes are done, so nobody opens it mid-direction.
        """
        moment = self.db.query_one("SELECT * FROM moments WHERE id=?", (moment_id,))
        if not moment:
            raise OperationError("moment not found")
        if moment["status"] == "rejected":
            raise OperationError("this moment is marked not funny; restore it before clipping it")
        # Moments indexed before boundaries were snapped at save time sit on
        # whole seconds (mid-word). Snapping is a no-op for the rest.
        start, end = self.moment_index.snap(moment["source_id"], moment["start_ms"] / 1000, moment["end_ms"] / 1000)
        clip = self.create_candidate_from_transcript(moment["source_id"], moment["profile_id"], start, end, template_id)
        candidate_id = str(clip["id"])
        self.db.execute(
            """UPDATE clip_candidates SET title=?, rationale=?, keep_title=1, keep_rationale=1,
               building=1, updated_at=CURRENT_TIMESTAMP WHERE id=?""",
            (moment["title"], moment["why"] or "", candidate_id))
        job_id = f"job-{uuid4().hex}"
        self.db.execute(
            "INSERT INTO processing_jobs(id,source_id,kind,status,stage,payload_json) VALUES (?,?,'finish_clip','queued','Waiting to frame the clip',?)",
            (job_id, moment["source_id"], json.dumps({"candidate_id": candidate_id, "profile_id": moment["profile_id"], "moment_id": moment_id})))
        self.jobs.submit_job(job_id)
        return {"moment_id": moment_id, "candidate_id": candidate_id, "job_id": job_id}

    def queue_moment_index(self, profile_id: str, source_ids: Optional[list[str]] = None, model: Optional[str] = None) -> list[dict[str, Any]]:
        """Background full-read indexing, one AI job per episode (its own single lane)."""
        if source_ids is None:
            coverage = self.moment_index.coverage(profile_id)
            source_ids = [c["source_id"] for c in coverage if not c["indexed"] or c["stale"]]
        jobs = []
        for source_id in list(dict.fromkeys(source_ids))[:50]:
            # A transcript row with no words (a damaged or wrong-language first
            # pass) gives the reader nothing: the run ended "finished without
            # saving" after spending a full AI read.
            if not self.db.query_one(
                """SELECT 1 FROM transcripts t WHERE t.source_id=?
                   AND EXISTS (SELECT 1 FROM transcript_words w WHERE w.transcript_id=t.id)""", (source_id,)):
                continue
            active = self.db.query_one(
                """SELECT id FROM processing_jobs WHERE kind='moment_index' AND source_id=? AND status IN ('queued','running')
                AND json_extract(payload_json,'$.profile_id')=?""", (source_id, profile_id))
            if active:
                jobs.append(self.jobs.get_job(active["id"]))
                continue
            job_id = f"job-{uuid4().hex}"
            self.db.execute(
                "INSERT INTO processing_jobs(id,source_id,kind,status,stage,payload_json) VALUES (?,?,'moment_index','queued','Waiting to index moments',?)",
                (job_id, source_id, json.dumps({"profile_id": profile_id, "model": model or "claude-opus"})))
            self.jobs.submit_job(job_id)
            jobs.append(self.jobs.get_job(job_id))
        return jobs

    def verify_library_backup(self, file_name: str) -> dict[str, Any]:
        return self.library_backups.verify(file_name)

    def open_library_backup_folder(self) -> None:
        self._open(self.library_backups.ensure_folder())

    @staticmethod
    def _template_rollout_statuses(statuses: list[str]) -> list[str]:
        allowed = ("new", "reviewing", "approved")
        normalized = [status for status in allowed if status in statuses]
        if not normalized or any(status not in allowed for status in statuses):
            raise OperationError("template rollout statuses must be new, reviewing, or approved")
        return normalized

    def preview_template_rollout(
        self,
        template_id: str,
        statuses: list[str],
        candidate_ids: Optional[list[str]] = None,
    ) -> dict[str, Any]:
        template = self.template_service.get(template_id)
        selected = self._template_rollout_statuses(statuses)
        placeholders = ",".join("?" for _ in selected)
        candidate_clause = ""
        candidate_params: list[str] = []
        if candidate_ids is not None:
            frozen_ids = list(dict.fromkeys(str(value).strip() for value in candidate_ids if str(value).strip()))
            if len(frozen_ids) > 500:
                raise OperationError("template rollout can contain at most 500 clips")
            if not frozen_ids:
                return {
                    "template": template,
                    "statuses": selected,
                    "candidate_count": 0,
                    "status_counts": {status: 0 for status in selected},
                    "already_applied": 0,
                    "candidate_ids": [],
                    "changes": ["caption_style", "screen_format", "video_layout", "export_defaults"],
                    "preserves": ["trim", "caption_text", "line_breaks", "crop_keyframes", "cuts", "volume", "pause_choices"],
                    "approved_return_to_review": 0,
                }
            candidate_clause = f" AND c.id IN ({','.join('?' for _ in frozen_ids)})"
            candidate_params = frozen_ids
        rows = self.db.query_all(
            f"""SELECT c.id,c.status,t.data_json FROM clip_candidates c
            LEFT JOIN edit_timelines t ON t.candidate_id=c.id
            WHERE c.profile_id=? AND c.status IN ({placeholders})
            {candidate_clause}
            ORDER BY c.created_at,c.id""",
            (template["profile_id"], *selected, *candidate_params),
        )
        counts = {status: 0 for status in selected}
        already_applied = 0
        for row in rows:
            counts[row["status"]] += 1
            try:
                timeline = json.loads(row["data_json"]) if row.get("data_json") else {}
            except (TypeError, json.JSONDecodeError):
                timeline = {}
            if timeline:
                try:
                    already_applied += int(self.timeline_service.template_matches(timeline, template))
                except (KeyError, TypeError, TimelineError):
                    # Invalid/legacy timelines are never treated as a verified no-op.
                    pass
        return {
            "template": template,
            "statuses": selected,
            "candidate_count": len(rows),
            "status_counts": counts,
            "already_applied": already_applied,
            "candidate_ids": [row["id"] for row in rows],
            "changes": ["caption_style", "screen_format", "video_layout", "export_defaults"],
            "preserves": ["trim", "caption_text", "line_breaks", "crop_keyframes", "cuts", "volume", "pause_choices"],
            # Legacy response field retained for API compatibility. Editing a
            # clip never moves it into a review queue now.
            "approved_return_to_review": 0,
        }

    def apply_template_rollout(
        self,
        template_id: str,
        statuses: list[str],
        actor: str = "human_ui",
        candidate_ids: Optional[list[str]] = None,
    ) -> dict[str, Any]:
        if actor not in {"human_ui", "agent"}:
            raise OperationError("template rollout actor is invalid")
        if actor == "agent" and candidate_ids is None:
            raise OperationError("agent template rollout requires a confirmed clip scope")
        preview = self.preview_template_rollout(template_id, statuses, candidate_ids)
        template = preview["template"]
        updated = 0
        unchanged = 0
        revisions: list[dict[str, Any]] = []
        for candidate_id in preview["candidate_ids"]:
            _timeline, revision, changed = self.timeline_service.apply_template(candidate_id, template, actor=actor)
            if changed:
                updated += 1
            else:
                unchanged += 1
            revisions.append({"candidate_id": candidate_id, "revision": revision, "changed": changed})
        return {
            **preview,
            "updated": updated,
            "unchanged": unchanged,
            "returned_to_review": 0,
            "revisions": revisions,
            "message": (
                f"Applied {template['name']} to {updated} clip{'s' if updated != 1 else ''}. "
                "All clips remain in the library and can be exported directly."
            ),
        }

    def _agent_template_rollout_summary(self, rollout: Mapping[str, Any], phase: str) -> dict[str, Any]:
        template = rollout.get("template", {})
        profile_id = str(template.get("profile_id", "")) if isinstance(template, Mapping) else ""
        profile = self.db.query_one("SELECT name FROM page_profiles WHERE id=?", (profile_id,))
        return {
            "phase": phase,
            "template": dict(template) if isinstance(template, Mapping) else {},
            "profile_name": profile["name"] if profile else "",
            "statuses": list(rollout.get("statuses") or []),
            "candidate_count": int(rollout.get("candidate_count") or 0),
            "status_counts": dict(rollout.get("status_counts") or {}),
            "already_applied": int(rollout.get("already_applied") or 0),
            "approved_return_to_review": int(rollout.get("approved_return_to_review") or 0),
            "changes": list(rollout.get("changes") or []),
            "preserves": list(rollout.get("preserves") or []),
            "scope": str(rollout.get("scope") or "page"),
            **({"candidate_id": str(rollout["candidate_id"])} if rollout.get("candidate_id") else {}),
            **({"candidate_title": str(rollout["candidate_title"])} if rollout.get("candidate_title") else {}),
            **({"updated": int(rollout.get("updated") or 0)} if "updated" in rollout else {}),
            **({"unchanged": int(rollout.get("unchanged") or 0)} if "unchanged" in rollout else {}),
            **({"returned_to_review": int(rollout.get("returned_to_review") or 0)} if "returned_to_review" in rollout else {}),
        }

    @staticmethod
    def _agent_template_statuses(command: str) -> list[str]:
        explicit: list[str] = []
        if "approved" in command:
            explicit.append("approved")
        if "new clip" in command or "new candidate" in command:
            explicit.append("new")
        if "reviewing" in command or "under review" in command:
            explicit.append("reviewing")
        if explicit:
            return [status for status in ("new", "reviewing", "approved") if status in explicit]
        if any(term in command for term in ("all clips", "every clip", "existing clips", "all existing")):
            return ["new", "reviewing", "approved"]
        return ["new", "reviewing"]

    @staticmethod
    def _agent_template_hash(template: Mapping[str, Any]) -> str:
        reviewed = {
            "id": str(template.get("id", "")),
            "profile_id": str(template.get("profile_id", "")),
            "name": str(template.get("name", "")),
            "config": template.get("config", {}),
        }
        return hashlib.sha256(canonical_json(reviewed).encode("utf-8")).hexdigest()

    @staticmethod
    def _agent_template_default_summary(
        profile: Mapping[str, Any],
        template: Mapping[str, Any],
        previous_template: Optional[Mapping[str, Any]],
        phase: str,
        changed: bool,
    ) -> dict[str, Any]:
        return {
            "phase": phase,
            "profile_id": str(profile.get("id", "")),
            "profile_name": str(profile.get("name", "")),
            "template": dict(template),
            "previous_template": dict(previous_template) if previous_template else None,
            "changed": changed,
            "future_clips_only": True,
            "existing_clips_changed": 0,
        }

    def _preview_agent_default_template(self, profile_id: str, requested_template_id: Optional[str]) -> dict[str, Any]:
        profile = self.db.query_one("SELECT id,name,default_template_id FROM page_profiles WHERE id=?", (profile_id,))
        if not profile:
            raise OperationError("profile not found")
        template_id = str(requested_template_id or "").strip()
        if not template_id:
            return {
                "message": "Choose a saved clip template first, then ask me to use it for future clips.",
                "requires_confirmation": False,
            }
        owner = self.db.query_one(
            "SELECT profile_id,name,archived_at FROM clip_templates WHERE id=?",
            (template_id,),
        )
        if not owner:
            return {
                "message": "That saved clip template no longer exists. Refresh Clipzzz and choose another template.",
                "requires_confirmation": False,
            }
        if owner["profile_id"] != profile_id:
            return {
                "message": f"{owner['name']} belongs to another page. Copy it into {profile['name']} in Page setup before making it the default.",
                "requires_confirmation": False,
            }
        if owner.get("archived_at"):
            return {
                "message": f"{owner['name']} is archived. Restore it in Page setup before making it the default.",
                "requires_confirmation": False,
            }
        template = self.template_service.get(template_id)
        previous_template: Optional[dict[str, Any]] = None
        previous_id = str(profile.get("default_template_id") or "")
        if previous_id:
            try:
                previous_template = self.template_service.get(previous_id, include_archived=True)
            except TemplateError:
                previous_template = None
        summary = self._agent_template_default_summary(
            profile, template, previous_template, phase="preview", changed=previous_id != template_id,
        )
        if previous_id == template_id:
            return {
                "message": f"{template['name']} is already the default for future {profile['name']} clips. I changed nothing.",
                "template_default_change": summary,
                "requires_confirmation": False,
            }
        plan_id = f"plan-{uuid4().hex}"
        payload = {
            "template_id": template_id,
            "template_hash": self._agent_template_hash(template),
            "previous_default_template_id": previous_id or None,
        }
        self.db.execute(
            "INSERT INTO agent_plans(id,request_text,action,profile_id,payload_json,preview_json) VALUES (?,?,?,?,?,?)",
            (
                plan_id,
                f"Use {template['name']} as the default template for future clips",
                "set_default_template",
                profile_id,
                canonical_json(payload),
                canonical_json(summary),
            ),
        )
        return {
            "plan_id": plan_id,
            "message": "Review this page default change. Existing clips and timelines will stay unchanged.",
            "template_default_change": summary,
            "requires_confirmation": True,
        }

    def _confirm_agent_default_template(self, plan: Mapping[str, Any]) -> dict[str, Any]:
        if plan.get("status") != "preview":
            raise OperationError("only a preview plan can be confirmed")
        payload = plan.get("payload") or {}
        profile_id = str(plan.get("profile_id") or "")
        template_id = str(payload.get("template_id") or "")
        previous_id = str(payload.get("previous_default_template_id") or "")
        reviewed_hash = str(payload.get("template_hash") or "")
        with self.db.transaction() as connection:
            current_plan = connection.execute(
                "SELECT status FROM agent_plans WHERE id=?", (str(plan.get("id") or ""),)
            ).fetchone()
            if not current_plan or current_plan["status"] != "preview":
                raise OperationError("only a preview plan can be confirmed")
            profile_row = connection.execute(
                "SELECT id,name,default_template_id FROM page_profiles WHERE id=?", (profile_id,)
            ).fetchone()
            if not profile_row:
                raise OperationError("the reviewed page no longer exists; create a new preview")
            if str(profile_row["default_template_id"] or "") != previous_id:
                raise OperationError("the page default changed after this preview; review the default-template change again")
            template_row = connection.execute(
                "SELECT id,profile_id,slug,name,config_json,archived_at FROM clip_templates WHERE id=?",
                (template_id,),
            ).fetchone()
            if not template_row or template_row["profile_id"] != profile_id or template_row["archived_at"] is not None:
                raise OperationError("the reviewed template is no longer available on this page; create a new preview")
            current_hash = self._agent_template_hash({
                "id": template_row["id"],
                "profile_id": template_row["profile_id"],
                "name": template_row["name"],
                "config": json.loads(template_row["config_json"]),
            })
            if current_hash != reviewed_hash:
                raise OperationError("the saved template changed after this preview; review the default-template change again")
            connection.execute(
                "UPDATE page_profiles SET default_template_id=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                (template_id, profile_id),
            )
            connection.execute(
                "UPDATE agent_plans SET status='executed', confirmed_at=CURRENT_TIMESTAMP, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                (str(plan.get("id") or ""),),
            )
        template = self.template_service.get(template_id)
        previous_template: Optional[dict[str, Any]] = None
        if previous_id:
            try:
                previous_template = self.template_service.get(previous_id, include_archived=True)
            except TemplateError:
                previous_template = None
        profile = self.db.query_one("SELECT id,name,default_template_id FROM page_profiles WHERE id=?", (profile_id,)) or {}
        summary = self._agent_template_default_summary(
            profile, template, previous_template, phase="applied", changed=True,
        )
        return {
            "plan": self.batches.get_agent_plan(str(plan.get("id") or "")),
            "message": f"{template['name']} is now the default for future {profile.get('name', '')} clips. Existing clips were not changed.",
            "template_default_change": summary,
            "requires_confirmation": False,
        }

    @staticmethod
    def _agent_template_setting_text(value: Any) -> str:
        labels = {
            "portrait_9_16": "Vertical 9:16",
            "portrait_4_5": "Portrait 4:5",
            "square_1_1": "Square 1:1",
            "landscape_16_9": "Landscape 16:9",
            "center": "Centre crop",
            "background": "Wide with background",
            "top_bottom": "Top / bottom",
            "lotr_story": "Story split",
            "none": "Static",
            "highlight": "Word highlight",
            "pop": "Word pop",
            "fade": "Word fade",
        }
        if isinstance(value, bool):
            return "On" if value else "Off"
        if value in labels:
            return labels[value]
        if isinstance(value, float):
            return f"{value:g}"
        return str(value)

    def compare_clip_templates(self, left_template_id: str, right_template_id: str) -> dict[str, Any]:
        if left_template_id == right_template_id:
            raise OperationError("choose two different saved templates to compare")
        try:
            left = self.template_service.get(left_template_id, include_archived=True)
            right = self.template_service.get(right_template_id, include_archived=True)
            left_config = validate_template_config(left["config"])
            right_config = validate_template_config(right["config"])
        except TemplateError as exc:
            raise OperationError(str(exc)) from exc
        profiles = {
            row["id"]: row for row in self.db.query_all(
                "SELECT id,name,default_template_id FROM page_profiles WHERE id IN (?,?)",
                (left["profile_id"], right["profile_id"]),
            )
        }
        fields = (
            ("output", "format", "Screen format"), ("output", "fps", "Frame rate"),
            ("captions", "font_family", "Font"), ("captions", "font_size", "Font size"),
            ("captions", "primary_color", "Text colour"), ("captions", "highlight_color", "Highlight colour"),
            ("captions", "outline_color", "Outline colour"), ("captions", "outline_width", "Outline width"),
            ("captions", "vertical_position", "Caption position"), ("captions", "uppercase", "Uppercase captions"),
            ("captions", "max_words_per_card", "Words per card"), ("captions", "animation", "Subtitle animation"),
            ("captions", "animation_duration_ms", "Animation speed"), ("captions", "animation_intensity", "Animation intensity"),
            ("layout", "mode", "Video layout"), ("layout", "x", "Horizontal crop"),
            ("layout", "y", "Vertical crop"), ("layout", "zoom", "Default zoom"),
            ("export", "quality_crf", "Export quality"), ("export", "folder_template", "Export folders"),
            ("export", "filename_template", "File naming"),
        )
        changes = []
        for section, key, label in fields:
            left_value = left_config[section][key]
            right_value = right_config[section][key]
            if left_value == right_value:
                continue
            changes.append({
                "key": f"{section}.{key}", "section": section, "label": label,
                "left": self._agent_template_setting_text(left_value),
                "right": self._agent_template_setting_text(right_value),
            })

        def summary(template: Mapping[str, Any]) -> dict[str, Any]:
            profile = profiles.get(template["profile_id"], {})
            return {
                "id": template["id"], "name": template["name"], "profile_id": template["profile_id"],
                "profile_name": profile.get("name", "Unknown page"),
                "is_default": profile.get("default_template_id") == template["id"],
                "archived": bool(template.get("archived")),
            }

        return {
            "left": summary(left), "right": summary(right), "same": not changes,
            "difference_count": len(changes), "changes": changes, "read_only": True,
            "message": (
                "These saved templates have identical reusable settings."
                if not changes else f"Found {len(changes)} saved setting differences. Nothing was changed."
            ),
        }

    def verify_clip_template(self, template_id: str) -> dict[str, Any]:
        return self.template_verification.verify(template_id)

    def get_clip_template_verification(self, template_id: str) -> dict[str, Any]:
        template = self.template_service.get(template_id, include_archived=True)
        status = self.template_verification.current_status(template_id)
        if status:
            return {**status, "read_only": True}
        return {
            "template_id": template["id"], "template_name": template["name"],
            "profile_id": template["profile_id"], "archived": bool(template.get("archived")),
            "verified": False, "cached": False, "read_only": True,
            "personal_media_used": False, "project_data_changed": False,
            "message": "This saved template has no current real-render verification evidence.",
        }

    def list_clip_template_verifications(self, profile_id: str) -> dict[str, Any]:
        profile = self.db.query_one("SELECT id,name FROM page_profiles WHERE id=?", (profile_id,))
        if not profile:
            raise OperationError("page profile not found")
        verified = []
        for template in self.template_service.list(profile_id, include_archived=True):
            status = self.template_verification.current_status(template["id"])
            if status:
                verified.append(status)
        return {
            "profile": {"id": profile["id"], "name": profile["name"]},
            "verifications": verified,
            "verified_count": len(verified),
            "read_only": True,
        }

    def template_verification_frame(self, template_id: str, fingerprint: str) -> Path:
        return self.template_verification.frame_path(template_id, fingerprint)

    def template_verification_video(self, template_id: str, fingerprint: str) -> Path:
        return self.template_verification.video_path(template_id, fingerprint)

    def get_clip_template_usage(
        self, profile_id: str, template_id: Optional[str] = None,
    ) -> dict[str, Any]:
        """Describe stored template references without creating or updating timelines.

        A candidate's frozen assignment is authoritative until a timeline exists.
        Once saved, the current timeline's template_id is authoritative, with the
        frozen assignment retained as a compatibility fallback for legacy timelines.
        """
        profile = self.db.query_one(
            "SELECT id,name,default_template_id FROM page_profiles WHERE id=?", (profile_id,),
        )
        if not profile:
            raise OperationError("page profile not found")
        templates = self.db.query_all(
            "SELECT id,name,archived_at FROM clip_templates WHERE profile_id=? ORDER BY created_at,id",
            (profile_id,),
        )
        known_ids = {str(row["id"]) for row in templates}
        if template_id and template_id not in known_ids:
            raise OperationError("template does not belong to the page")
        statuses = ("new", "reviewing", "approved", "rejected", "exported")
        usage = {
            str(row["id"]): {
                "template_id": str(row["id"]),
                "name": str(row["name"]),
                "archived": bool(row.get("archived_at")),
                "is_default": str(profile.get("default_template_id") or "") == str(row["id"]),
                "effective_clip_count": 0,
                "assigned_only_count": 0,
                "saved_timeline_count": 0,
                "status_counts": {status: 0 for status in statuses},
            }
            for row in templates
        }
        rows = self.db.query_all(
            """SELECT c.template_id AS assigned_template_id,c.status,t.data_json
            FROM clip_candidates c
            LEFT JOIN edit_timelines t ON t.candidate_id=c.id
            WHERE c.profile_id=? ORDER BY c.created_at,c.id""",
            (profile_id,),
        )
        unassigned = 0
        unknown_references = 0
        saved_timelines = 0
        for row in rows:
            has_timeline = bool(row.get("data_json"))
            saved_timelines += int(has_timeline)
            effective_id = str(row.get("assigned_template_id") or "").strip()
            if has_timeline:
                try:
                    timeline = json.loads(row["data_json"])
                except (TypeError, json.JSONDecodeError):
                    timeline = {}
                if isinstance(timeline, Mapping):
                    effective_id = str(timeline.get("template_id") or effective_id).strip()
            if not effective_id:
                unassigned += 1
                continue
            if effective_id not in usage:
                unknown_references += 1
                continue
            item = usage[effective_id]
            item["effective_clip_count"] += 1
            item["saved_timeline_count" if has_timeline else "assigned_only_count"] += 1
            status = str(row.get("status") or "")
            if status in item["status_counts"]:
                item["status_counts"][status] += 1
        items = list(usage.values())
        if template_id:
            items = [usage[template_id]]
        return {
            "profile": {"id": profile["id"], "name": profile["name"]},
            "templates": items,
            "totals": {
                "candidate_count": len(rows),
                "assigned_only_count": len(rows) - saved_timelines,
                "saved_timeline_count": saved_timelines,
                "unassigned_count": unassigned,
                "unknown_reference_count": unknown_references,
            },
            "read_only": True,
        }

    def _parse_agent_template_settings(
        self, command: str, config: Mapping[str, Any],
    ) -> tuple[dict[str, Any], list[dict[str, str]], int]:
        draft = json.loads(json.dumps(config))
        lower = command.casefold()
        requested: dict[tuple[str, str], str] = {}

        def assign(section: str, key: str, value: Any, label: str) -> None:
            section_value = draft.setdefault(section, {})
            if not isinstance(section_value, dict):
                raise OperationError(f"selected template {section} settings are invalid")
            section_value[key] = value
            requested[(section, key)] = label

        if "font" in lower:
            installed = sorted(self.fonts.list()["fonts"], key=len, reverse=True)
            font = next((name for name in installed if name.casefold() in lower), None)
            if not font:
                custom = re.search(
                    r"(?:font(?: family)?\s+(?:to|=)|use)\s*[\"'`](.{1,100}?)[\"'`]\s*(?:font)?",
                    command,
                    flags=re.IGNORECASE,
                )
                if custom:
                    font = " ".join(custom.group(1).split())
            if font:
                assign("captions", "font_family", font, "Font")

        animation: Optional[str] = None
        if re.search(r"\b(?:static captions?|no (?:caption )?animation)\b", lower):
            animation = "none"
        elif re.search(r"\b(?:pop captions?|captions? pop|word pop)\b", lower):
            animation = "pop"
        elif re.search(r"\b(?:fade captions?|captions? fade|word fade)\b", lower):
            animation = "fade"
        elif re.search(r"\b(?:highlight captions?|captions? highlight|word highlight|highlight animation)\b", lower):
            animation = "highlight"
        if animation:
            assign("captions", "animation", animation, "Subtitle animation")

        output_format: Optional[str] = None
        if re.search(r"\b16\s*[:x]\s*9\b|\blandscape(?: format)?\b", lower):
            output_format = "landscape_16_9"
        elif re.search(r"\b4\s*[:x]\s*5\b", lower):
            output_format = "portrait_4_5"
        elif re.search(r"\b1\s*[:x]\s*1\b|\bsquare(?: format)?\b", lower):
            output_format = "square_1_1"
        elif re.search(r"\b9\s*[:x]\s*16\b|\bvertical format\b", lower):
            output_format = "portrait_9_16"
        if output_format:
            assign("output", "format", output_format, "Screen format")

        layout: Optional[str] = None
        if re.search(r"\b(?:wide with|blurred?) background\b|\bbackground layout\b", lower):
            layout = "background"
        elif re.search(r"\btop\s*(?:/|and|&)\s*bottom\b|\btop bottom layout\b", lower):
            layout = "top_bottom"
        elif re.search(r"\bcent(?:er|re) crop\b|\bcent(?:er|re) layout\b", lower):
            layout = "center"
        if layout:
            assign("layout", "mode", layout, "Video layout")

        number_fields = (
            (r"\bfont size(?:\s+(?:to|of))?\s*(\d+(?:\.\d+)?)", "captions", "font_size", "Font size", float),
            (r"\b(?:caption|subtitle) position(?:\s+(?:to|of))?\s*(\d+(?:\.\d+)?)", "captions", "vertical_position", "Caption position", float),
            (r"\b(?:words per (?:caption )?card|max words)(?:\s+(?:to|of))?\s*(\d+)", "captions", "max_words_per_card", "Words per card", int),
            (r"\boutline width(?:\s+(?:to|of))?\s*(\d+(?:\.\d+)?)", "captions", "outline_width", "Outline width", float),
            (r"\banimation (?:speed|duration)(?:\s+(?:to|of))?\s*(\d+)\s*(?:ms|milliseconds?)?", "captions", "animation_duration_ms", "Animation speed", int),
            (r"\banimation intensity(?:\s+(?:to|of))?\s*(\d+(?:\.\d+)?)", "captions", "animation_intensity", "Animation intensity", float),
            (r"\b(?:crop x|horizontal crop)(?:\s+(?:to|of))?\s*(\d+(?:\.\d+)?)", "layout", "x", "Horizontal crop", float),
            (r"\b(?:crop y|vertical crop)(?:\s+(?:to|of))?\s*(\d+(?:\.\d+)?)", "layout", "y", "Vertical crop", float),
            (r"\b(?:default )?zoom(?:\s+(?:to|of))?\s*(\d+(?:\.\d+)?)", "layout", "zoom", "Default zoom", float),
            (r"\b(?:frame rate|fps)(?:\s+(?:to|of))?\s*(\d+)", "output", "fps", "Frame rate", int),
            (r"\b(\d+)\s*fps\b", "output", "fps", "Frame rate", int),
            (r"\b(?:export quality|quality|crf|cq)(?:\s+(?:to|of))?\s*(\d+)", "export", "quality_crf", "Export quality", int),
        )
        for pattern, section, key, label, caster in number_fields:
            match = re.search(pattern, lower)
            if match:
                assign(section, key, caster(match.group(1)), label)

        colour_fields = (
            (r"\b(?:text|primary) colou?r(?:\s+to)?\s*(#[0-9a-f]{6})\b", "primary_color", "Text colour"),
            (r"\bhighlight colou?r(?:\s+to)?\s*(#[0-9a-f]{6})\b", "highlight_color", "Highlight colour"),
            (r"\boutline colou?r(?:\s+to)?\s*(#[0-9a-f]{6})\b", "outline_color", "Outline colour"),
        )
        for pattern, key, label in colour_fields:
            match = re.search(pattern, lower)
            if match:
                assign("captions", key, match.group(1).upper(), label)

        if re.search(r"\b(?:lowercase|normal case) captions?\b", lower):
            assign("captions", "uppercase", False, "Uppercase captions")
        elif re.search(r"\buppercase captions?\b|\bcaptions? uppercase\b", lower):
            assign("captions", "uppercase", True, "Uppercase captions")

        path_fields = (
            (r"\bexport folder(?: pattern)?(?:\s+to)?\s*([\"'`])(.+?)\1", "folder_template", "Export folders"),
            (r"\b(?:export )?filename(?: pattern)?(?:\s+to)?\s*([\"'`])(.+?)\1", "filename_template", "File naming"),
        )
        for pattern, key, label in path_fields:
            match = re.search(pattern, command, flags=re.IGNORECASE)
            if match:
                assign("export", key, match.group(2).strip(), label)

        try:
            normalized = validate_template_config(draft)
        except TemplateError as exc:
            raise OperationError(f"The requested template settings are invalid: {exc}") from exc
        changes: list[dict[str, str]] = []
        for (section, key), label in requested.items():
            before = config.get(section, {}).get(key) if isinstance(config.get(section), Mapping) else None
            after = normalized[section][key]
            if before != after:
                changes.append({
                    "key": f"{section}.{key}",
                    "label": label,
                    "before": self._agent_template_setting_text(before),
                    "after": self._agent_template_setting_text(after),
                })
        return normalized, changes, len(requested)

    @staticmethod
    def _agent_template_update_summary(
        profile: Mapping[str, Any],
        previous_template: Mapping[str, Any],
        template: Mapping[str, Any],
        changes: list[Mapping[str, Any]],
        phase: str,
        created_revision: Optional[int] = None,
    ) -> dict[str, Any]:
        is_default = str(profile.get("default_template_id") or "") == str(template.get("id") or "")
        return {
            "phase": phase,
            "profile_id": str(profile.get("id", "")),
            "profile_name": str(profile.get("name", "")),
            "previous_template": dict(previous_template),
            "template": dict(template),
            "changes": [dict(change) for change in changes],
            "change_count": len(changes),
            "changed": bool(changes),
            "is_default": is_default,
            "affects_future_clips": is_default,
            "existing_clips_changed": 0,
            **({"created_revision": created_revision} if created_revision is not None else {}),
        }

    def _preview_agent_template_update(
        self, command: str, profile_id: str, requested_template_id: Optional[str],
    ) -> dict[str, Any]:
        profile = self.db.query_one("SELECT id,name,default_template_id FROM page_profiles WHERE id=?", (profile_id,))
        if not profile:
            raise OperationError("profile not found")
        template_id = str(requested_template_id or "").strip()
        if not template_id:
            return {
                "message": "Choose a saved clip template first, then describe the settings to change.",
                "requires_confirmation": False,
            }
        owner = self.db.query_one("SELECT profile_id,name,archived_at FROM clip_templates WHERE id=?", (template_id,))
        if not owner:
            return {"message": "That saved clip template no longer exists. Refresh Clipzzz and choose another template.", "requires_confirmation": False}
        if owner["profile_id"] != profile_id:
            return {
                "message": f"{owner['name']} belongs to another page. Copy it into {profile['name']} before editing it.",
                "requires_confirmation": False,
            }
        if owner.get("archived_at"):
            return {"message": f"{owner['name']} is archived. Restore it in Page setup before editing it.", "requires_confirmation": False}
        template = self.template_service.get(template_id)
        proposed_config, changes, requested_count = self._parse_agent_template_settings(command, template["config"])
        if requested_count == 0:
            return {
                "message": "I could not find a supported template setting. Try font, font size, caption animation, colours, format, layout, crop, zoom, frame rate, export quality, or quoted export patterns.",
                "requires_confirmation": False,
            }
        proposed_template = {**template, "config": proposed_config}
        summary = self._agent_template_update_summary(profile, template, proposed_template, changes, phase="preview")
        if not changes:
            return {
                "message": f"{template['name']} already has those settings. I changed nothing.",
                "template_update": summary,
                "requires_confirmation": False,
            }
        plan_id = f"plan-{uuid4().hex}"
        payload = {
            "template_id": template_id,
            "template_hash": self._agent_template_hash(template),
            "before_name": template["name"],
            "before_config": template["config"],
            "proposed_config": proposed_config,
            "changes": changes,
        }
        self.db.execute(
            "INSERT INTO agent_plans(id,request_text,action,profile_id,payload_json,preview_json) VALUES (?,?,?,?,?,?)",
            (plan_id, command, "update_template_settings", profile_id, canonical_json(payload), canonical_json(summary)),
        )
        return {
            "plan_id": plan_id,
            "message": "Review these reusable template changes. Existing clips and timelines will stay unchanged.",
            "template_update": summary,
            "requires_confirmation": True,
        }

    def _confirm_agent_template_update(self, plan: Mapping[str, Any]) -> dict[str, Any]:
        if plan.get("status") != "preview":
            raise OperationError("only a preview plan can be confirmed")
        payload = plan.get("payload") or {}
        template_id = str(payload.get("template_id") or "")
        profile_id = str(plan.get("profile_id") or "")
        try:
            current = self.template_service.get(template_id)
        except TemplateError as exc:
            raise OperationError("the reviewed template is no longer available; create a new preview") from exc
        if current["profile_id"] != profile_id:
            raise OperationError("the reviewed template is no longer owned by this page; create a new preview")
        if self._agent_template_hash(current) != str(payload.get("template_hash") or ""):
            raise OperationError("the saved template changed after this preview; review the settings again")
        changes = list(payload.get("changes") or [])
        reason = "Agent changed " + ", ".join(str(change.get("label") or change.get("key") or "setting") for change in changes)
        plan_id = str(plan.get("id") or "")
        if self.db.execute(
            "UPDATE agent_plans SET status='confirmed', confirmed_at=CURRENT_TIMESTAMP, updated_at=CURRENT_TIMESTAMP WHERE id=? AND status='preview'",
            (plan_id,),
        ) != 1:
            raise OperationError("only a preview plan can be confirmed")
        try:
            updated = self.template_service.update(
                template_id,
                str(payload.get("before_name") or current["name"]),
                payload.get("proposed_config") or {},
                actor="agent",
                reason=reason,
                expected_name=str(payload.get("before_name") or ""),
                expected_config=payload.get("before_config") or {},
            )
        except TemplateError as exc:
            self.db.execute("UPDATE agent_plans SET status='failed', updated_at=CURRENT_TIMESTAMP WHERE id=?", (plan_id,))
            raise OperationError(f"the reviewed template could not be updated: {exc}") from exc
        self.db.execute(
            "UPDATE agent_plans SET status='executed', updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (plan_id,),
        )
        latest = self.template_service.list_revisions(template_id)[0]
        profile = self.db.query_one("SELECT id,name,default_template_id FROM page_profiles WHERE id=?", (profile_id,)) or {}
        summary = self._agent_template_update_summary(
            profile, current, updated, changes, phase="applied", created_revision=int(latest["revision"]),
        )
        return {
            "plan": self.batches.get_agent_plan(str(plan.get("id") or "")),
            "message": f"Saved {len(changes)} setting change{'s' if len(changes) != 1 else ''} to {updated['name']} as template version {latest['revision']}. Existing clips were not changed.",
            "template_update": summary,
            "requires_confirmation": False,
        }

    @staticmethod
    def _agent_captured_template_name(command: str) -> str:
        quoted = re.search(r"\b(?:named|as)\s*([\"'`])(.+?)\1", command, flags=re.IGNORECASE)
        if quoted:
            return " ".join(quoted.group(2).split()).strip()[:100]
        unquoted = re.search(r"\bnamed\s+(.+?)\s*$", command, flags=re.IGNORECASE)
        if not unquoted:
            return ""
        name = re.sub(r"\s+template\s*$", "", unquoted.group(1), flags=re.IGNORECASE)
        return " ".join(name.split()).strip()[:100]

    def _agent_clip_style_capture_summary(
        self,
        profile: Mapping[str, Any],
        candidate: Mapping[str, Any],
        name: str,
        config: Mapping[str, Any],
        source_revision: int,
        phase: str,
        matched_template: Optional[Mapping[str, Any]] = None,
        template: Optional[Mapping[str, Any]] = None,
    ) -> dict[str, Any]:
        output = config.get("output", {}) if isinstance(config.get("output"), Mapping) else {}
        captions = config.get("captions", {}) if isinstance(config.get("captions"), Mapping) else {}
        layout = config.get("layout", {}) if isinstance(config.get("layout"), Mapping) else {}
        export = config.get("export", {}) if isinstance(config.get("export"), Mapping) else {}
        settings = [
            {"key": "font", "label": "Font", "value": f"{captions.get('font_family', '')} · {self._agent_template_setting_text(captions.get('font_size', ''))}"},
            {"key": "captions", "label": "Captions", "value": f"{self._agent_template_setting_text(captions.get('animation', ''))} · {captions.get('max_words_per_card', '')} words"},
            {"key": "colours", "label": "Colours", "value": f"{captions.get('primary_color', '')} · {captions.get('highlight_color', '')} · {captions.get('outline_color', '')}"},
            {"key": "output", "label": "Format", "value": f"{self._agent_template_setting_text(output.get('format', ''))} · {output.get('fps', '')} fps"},
            {"key": "layout", "label": "Layout", "value": f"{self._agent_template_setting_text(layout.get('mode', ''))} · x {layout.get('x', '')} · y {layout.get('y', '')} · {layout.get('zoom', '')}×"},
            {"key": "quality", "label": "Export", "value": f"Quality {export.get('quality_crf', '')}"},
            {"key": "paths", "label": "Naming", "value": f"{export.get('folder_template', '')} / {export.get('filename_template', '')}"},
        ]
        return {
            "phase": phase,
            "candidate_id": str(candidate.get("id", "")),
            "candidate_title": str(candidate.get("title", "")),
            "profile_id": str(profile.get("id", "")),
            "profile_name": str(profile.get("name", "")),
            "name": name,
            "config": dict(config),
            "settings": settings,
            "source_revision": source_revision,
            "will_create": matched_template is None and template is None,
            "existing_clip_changed": False,
            "page_default_changed": False,
            **({"matched_template": dict(matched_template)} if matched_template else {}),
            **({"template": dict(template), "created_revision": 1} if template else {}),
        }

    def _preview_agent_clip_style_capture(
        self, command: str, profile_id: str, candidate_id: Optional[str],
    ) -> dict[str, Any]:
        if not candidate_id:
            return {
                "message": "Open a clip first, then ask me to save its current look as a reusable template.",
                "requires_confirmation": False,
            }
        name = self._agent_captured_template_name(command)
        if not name:
            return {
                "message": "Give the new template a name, for example: save this clip's style as a template named ‘Podcast Pop’.",
                "requires_confirmation": False,
            }
        candidate = self.db.query_one(
            """SELECT c.id,c.title,c.profile_id,c.status,p.name AS profile_name
            FROM clip_candidates c JOIN page_profiles p ON p.id=c.profile_id WHERE c.id=?""",
            (candidate_id,),
        )
        if not candidate or candidate["profile_id"] != profile_id:
            return {"message": "That clip is not available in the selected page profile.", "requires_confirmation": False}
        timeline_row = self.db.query_one(
            "SELECT current_revision,data_json FROM edit_timelines WHERE candidate_id=?", (candidate_id,)
        )
        if not timeline_row:
            return {
                "message": "This clip has no saved timeline yet. Open it once and save an edit before capturing its style.",
                "requires_confirmation": False,
            }
        try:
            timeline = json.loads(timeline_row["data_json"])
            config = self.template_service.config_from_timeline(timeline)
        except (TypeError, json.JSONDecodeError, TemplateError) as exc:
            raise OperationError(f"the clip's saved presentation settings are invalid: {exc}") from exc
        profile = {"id": profile_id, "name": candidate["profile_name"]}
        serialized = canonical_json(config)
        matched = next(
            (
                template for template in self.template_service.list(profile_id)
                if canonical_json(validate_template_config(template["config"])) == serialized
            ),
            None,
        )
        summary = self._agent_clip_style_capture_summary(
            profile, candidate, name, config, int(timeline_row["current_revision"]), phase="preview", matched_template=matched,
        )
        if matched:
            return {
                "message": f"This clip already matches {matched['name']}. I did not create a duplicate template.",
                "template_capture": summary,
                "requires_confirmation": False,
            }
        plan_id = f"plan-{uuid4().hex}"
        payload = {
            "candidate_id": candidate_id,
            "candidate_title": candidate["title"],
            "name": name,
            "config": config,
            "base_revision": int(timeline_row["current_revision"]),
            "base_hash": hashlib.sha256(canonical_json(timeline).encode("utf-8")).hexdigest(),
        }
        self.db.execute(
            "INSERT INTO agent_plans(id,request_text,action,profile_id,payload_json,preview_json) VALUES (?,?,?,?,?,?)",
            (plan_id, command, "create_template_from_clip", profile_id, canonical_json(payload), canonical_json(summary)),
        )
        return {
            "plan_id": plan_id,
            "message": "Review this independent reusable-template snapshot. The clip and page default will stay unchanged.",
            "template_capture": summary,
            "requires_confirmation": True,
        }

    def _confirm_agent_clip_style_capture(self, plan: Mapping[str, Any]) -> dict[str, Any]:
        if plan.get("status") != "preview":
            raise OperationError("only a preview plan can be confirmed")
        payload = plan.get("payload") or {}
        plan_id = str(plan.get("id") or "")
        profile_id = str(plan.get("profile_id") or "")
        candidate_id = str(payload.get("candidate_id") or "")
        reviewed_config = validate_template_config(payload.get("config") or {})
        reviewed_serialized = canonical_json(reviewed_config)
        with self.db.transaction() as connection:
            plan_row = connection.execute("SELECT status FROM agent_plans WHERE id=?", (plan_id,)).fetchone()
            if not plan_row or plan_row["status"] != "preview":
                raise OperationError("only a preview plan can be confirmed")
            candidate_row = connection.execute(
                """SELECT c.id,c.title,c.profile_id,p.name AS profile_name,t.current_revision,t.data_json
                FROM clip_candidates c JOIN page_profiles p ON p.id=c.profile_id
                JOIN edit_timelines t ON t.candidate_id=c.id WHERE c.id=?""",
                (candidate_id,),
            ).fetchone()
            if not candidate_row or candidate_row["profile_id"] != profile_id:
                raise OperationError("the reviewed clip or page is no longer available; create a new preview")
            timeline = json.loads(candidate_row["data_json"])
            current_hash = hashlib.sha256(canonical_json(timeline).encode("utf-8")).hexdigest()
            if int(candidate_row["current_revision"]) != int(payload.get("base_revision") or 0) or current_hash != str(payload.get("base_hash") or ""):
                raise OperationError("the clip timeline changed after this preview; capture its style again")
            current_config = self.template_service.config_from_timeline(timeline)
            if canonical_json(current_config) != reviewed_serialized:
                raise OperationError("the clip presentation changed after this preview; capture its style again")
            active_rows = connection.execute(
                "SELECT * FROM clip_templates WHERE profile_id=? AND archived_at IS NULL", (profile_id,)
            ).fetchall()
            for row in active_rows:
                if canonical_json(validate_template_config(json.loads(row["config_json"]))) == reviewed_serialized:
                    raise OperationError("a matching reusable template now exists on this page; review the capture again")
            created = self.template_service.create_in_transaction(
                connection,
                profile_id,
                str(payload.get("name") or ""),
                reviewed_config,
                False,
                actor="agent",
                reason=f"Captured from clip: {str(candidate_row['title'])[:180]}",
            )
            connection.execute(
                "UPDATE agent_plans SET status='executed', confirmed_at=CURRENT_TIMESTAMP, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                (plan_id,),
            )
        profile = {"id": profile_id, "name": candidate_row["profile_name"]}
        candidate = {"id": candidate_id, "title": candidate_row["title"]}
        summary = self._agent_clip_style_capture_summary(
            profile, candidate, created["name"], reviewed_config, int(payload.get("base_revision") or 0),
            phase="created", template=created,
        )
        return {
            "plan": self.batches.get_agent_plan(plan_id),
            "message": f"Created {created['name']} as an independent reusable template. The clip and page default were not changed.",
            "template_capture": summary,
            "requires_confirmation": False,
        }

    def _preview_agent_template_rollout(
        self,
        command: str,
        profile_id: str,
        candidate_id: Optional[str] = None,
        requested_template_id: Optional[str] = None,
    ) -> dict[str, Any]:
        profile = self.db.query_one("SELECT id,slug,name,default_template_id FROM page_profiles WHERE id=?", (profile_id,))
        if not profile:
            raise OperationError("profile not found")
        lower = command.casefold()
        for other in self.db.query_all("SELECT id,slug,name FROM page_profiles WHERE id<>?", (profile_id,)):
            aliases = {str(other["slug"]).casefold(), str(other["name"]).casefold()}
            if any(alias and alias in lower for alias in aliases):
                return {
                    "message": f"The selected page is {profile['name']}. Switch the Page control to {other['name']} and send the template request again.",
                    "requires_confirmation": False,
                }
        template_id = str(requested_template_id or profile.get("default_template_id") or "").strip()
        if not template_id:
            return {
                "message": f"{profile['name']} has no default clip template. Choose one in Page setup first.",
                "requires_confirmation": False,
            }
        template_owner = self.db.query_one("SELECT profile_id,name,archived_at FROM clip_templates WHERE id=?", (template_id,))
        if not template_owner:
            return {
                "message": "That saved clip template no longer exists. Refresh Clipzzz and choose another template.",
                "requires_confirmation": False,
            }
        if template_owner["profile_id"] != profile_id:
            return {
                "message": f"{template_owner['name']} belongs to another page. Copy it into {profile['name']} in Page setup before applying it here.",
                "requires_confirmation": False,
            }
        if template_owner.get("archived_at"):
            return {
                "message": f"{template_owner['name']} is archived. Restore it in Page setup before applying it.",
                "requires_confirmation": False,
            }
        current_clip_scope = any(term in lower for term in ("this clip", "current clip", "open clip", "only this clip", "just this clip"))
        scoped_candidate: Mapping[str, Any] | None = None
        if current_clip_scope:
            if not candidate_id:
                return {
                    "message": "Open a clip first, then ask me to apply this page's template to the current clip.",
                    "requires_confirmation": False,
                }
            scoped_candidate = self.db.query_one("SELECT id,title,status,profile_id FROM clip_candidates WHERE id=?", (candidate_id,))
            if not scoped_candidate or scoped_candidate["profile_id"] != profile_id:
                return {
                    "message": "That clip is not available in the selected page profile.",
                    "requires_confirmation": False,
                }
            if scoped_candidate["status"] not in {"new", "reviewing", "approved"}:
                return {
                    "message": "Only new, reviewing, or approved clips can receive a template from the agent. Reopen this clip for review first.",
                    "requires_confirmation": False,
                }
            statuses = [str(scoped_candidate["status"])]
            rollout = self.preview_template_rollout(template_id, statuses, [candidate_id])
            rollout.update({"scope": "current_clip", "candidate_id": candidate_id, "candidate_title": scoped_candidate["title"]})
        else:
            statuses = self._agent_template_statuses(lower)
            rollout = self.preview_template_rollout(template_id, statuses)
            rollout["scope"] = "page"
        summary = self._agent_template_rollout_summary(rollout, phase="preview")
        if rollout["candidate_count"] == 0:
            return {
                "message": f"There are no eligible {', '.join(statuses)} clips on {profile['name']}. I changed nothing.",
                "template_rollout": summary,
                "requires_confirmation": False,
            }
        if current_clip_scope and rollout["already_applied"] == rollout["candidate_count"]:
            return {
                "message": f"{scoped_candidate['title']} already matches {rollout['template']['name']}. I changed nothing.",
                "template_rollout": summary,
                "requires_confirmation": False,
            }
        if rollout["candidate_count"] > 500:
            return {
                "message": "That rollout contains more than 500 clips. Narrow the request to approved, reviewing, or new clips before confirming it.",
                "template_rollout": summary,
                "requires_confirmation": False,
            }
        plan_id = f"plan-{uuid4().hex}"
        payload = {
            "template_id": template_id,
            "template_hash": self._agent_template_hash(rollout["template"]),
            "statuses": statuses,
            # Freeze the reviewed scope. Confirmation may shrink if a clip leaves
            # these statuses, but it can never expand to clips added afterwards.
            "candidate_ids": rollout["candidate_ids"],
            "scope": rollout["scope"],
            **({"candidate_id": candidate_id, "candidate_title": scoped_candidate["title"]} if current_clip_scope and scoped_candidate else {}),
        }
        self.db.execute(
            "INSERT INTO agent_plans(id,request_text,action,profile_id,payload_json,preview_json) VALUES (?,?,?,?,?,?)",
            (plan_id, command, "apply_template_rollout", profile_id, canonical_json(payload), canonical_json(summary)),
        )
        return {
            "plan_id": plan_id,
            "message": "Review this reversible template rollout. Nothing has changed yet.",
            "template_rollout": summary,
            "requires_confirmation": True,
        }

    @staticmethod
    def _agent_clip_timing_flags(command: str) -> tuple[bool, bool]:
        lower = command.casefold()
        setup_terms = (
            "more setup", "add setup", "extend the start", "start earlier", "earlier start",
            "more context before", "include previous exchange", "include the previous exchange",
        )
        reaction_terms = (
            "longer reaction", "more reaction", "keep the reaction", "keep reaction",
            "keep laughter", "more laughter", "extend the end", "end later", "later ending",
            "longer ending", "audience reaction",
        )
        return any(term in lower for term in setup_terms), any(term in lower for term in reaction_terms)

    @staticmethod
    def _agent_timing_seconds(command: str, keywords: tuple[str, ...], default: float) -> float:
        keyword_pattern = "|".join(re.escape(term) for term in keywords)
        patterns = (
            rf"(\d+(?:\.\d+)?)\s*(?:seconds?|secs?|s)\s*(?:of\s+)?(?:(?:more|longer)\s+)?(?:{keyword_pattern})",
            rf"(?:{keyword_pattern})[^.!?]{{0,32}}?(?:by|for|of)?\s*(\d+(?:\.\d+)?)\s*(?:seconds?|secs?|s)\b",
        )
        for pattern in patterns:
            match = re.search(pattern, command, flags=re.IGNORECASE)
            if match:
                seconds = float(match.group(1))
                if not .1 <= seconds <= 15:
                    raise OperationError("clip timing adjustments must be between 0.1 and 15 seconds")
                return round(seconds, 3)
        return round(default, 3)

    def _preview_agent_clip_adjustment(self, command: str, profile_id: str, candidate_id: Optional[str]) -> dict[str, Any]:
        if not candidate_id:
            return {"message": "Open a clip first, then ask for more setup or a longer reaction.", "requires_confirmation": False}
        candidate = self.db.query_one("SELECT * FROM clip_candidates WHERE id=?", (candidate_id,))
        if not candidate or candidate["profile_id"] != profile_id:
            return {"message": "That clip is not available in the selected page profile.", "requires_confirmation": False}
        if candidate["status"] == "rejected":
            return {"message": "This clip is rejected. Reopen it for review before asking the agent to edit it.", "requires_confirmation": False}
        add_setup, add_reaction = self._agent_clip_timing_flags(command)
        if not add_setup and not add_reaction:
            return {"message": "Say whether this clip needs more setup, a longer reaction, or both.", "requires_confirmation": False}

        profile = self.db.query_one("SELECT name,config_json FROM page_profiles WHERE id=?", (profile_id,))
        if not profile:
            raise OperationError("profile not found")
        try:
            profile_config = json.loads(profile["config_json"])
        except (TypeError, json.JSONDecodeError):
            profile_config = {}
        timing = profile_config.get("timing", {}) if isinstance(profile_config, dict) else {}
        setup_default = max(.5, min(5.0, float(timing.get("setup_padding_ms", 1000)) / 1000))
        reaction_default = max(.5, min(5.0, float(timing.get("ending_padding_ms", 1500)) / 1000))
        setup_terms = ("setup", "start", "context", "previous exchange")
        reaction_terms = ("reaction", "laughter", "ending", "end")
        requested_setup = self._agent_timing_seconds(command, setup_terms, setup_default) if add_setup else 0.0
        requested_reaction = self._agent_timing_seconds(command, reaction_terms, reaction_default) if add_reaction else 0.0

        timeline_row = self.db.query_one("SELECT current_revision,data_json FROM edit_timelines WHERE candidate_id=?", (candidate_id,))
        if timeline_row:
            timeline = json.loads(timeline_row["data_json"])
            revision = int(timeline_row["current_revision"])
        else:
            timeline = self.timeline_service.default_timeline(candidate_id)
            revision = 0
        source = self.db.query_one("SELECT duration_ms FROM sources WHERE id=?", (candidate["source_id"],))
        if not source:
            raise OperationError("candidate source not found")
        source_duration = ms_to_seconds(int(source["duration_ms"]))
        current_start = float(timeline["clip_start"])
        current_end = float(timeline["clip_end"])
        target_start = round(max(0.0, current_start - requested_setup), 3)
        target_end = round(min(source_duration, current_end + requested_reaction), 3)
        actual_setup = round(current_start - target_start, 3)
        actual_reaction = round(target_end - current_end, 3)
        if actual_setup <= 0 and actual_reaction <= 0:
            return {
                "message": "This clip already reaches the available source boundary, so I cannot extend it in that direction.",
                "requires_confirmation": False,
            }
        limited = actual_setup + .001 < requested_setup or actual_reaction + .001 < requested_reaction
        summary = {
            "phase": "preview",
            "candidate_id": candidate_id,
            "candidate_title": candidate["title"],
            "profile_name": profile["name"],
            "status_before": candidate["status"],
            "before": {"start": current_start, "end": current_end, "duration": round(current_end - current_start, 3)},
            "after": {"start": target_start, "end": target_end, "duration": round(target_end - target_start, 3)},
            "setup_added_seconds": actual_setup,
            "reaction_added_seconds": actual_reaction,
            "source_boundary_limited": limited,
            "returns_to_review": False,
            "preserves": ["caption_text", "line_breaks", "crop", "crop_keyframes", "cuts", "volume", "layout", "template", "export_defaults"],
        }
        plan_id = f"plan-{uuid4().hex}"
        payload = {
            "candidate_id": candidate_id,
            "expected_revision": revision,
            "base_hash": hashlib.sha256(canonical_json(timeline).encode("utf-8")).hexdigest(),
            "status_before": candidate["status"],
            "target_start": target_start,
            "target_end": target_end,
        }
        self.db.execute(
            "INSERT INTO agent_plans(id,request_text,action,profile_id,payload_json,preview_json) VALUES (?,?,?,?,?,?)",
            (plan_id, command, "adjust_clip_timing", profile_id, canonical_json(payload), canonical_json(summary)),
        )
        return {
            "plan_id": plan_id,
            "message": "Review this reversible timing adjustment. Nothing has changed yet.",
            "clip_adjustment": summary,
            "requires_confirmation": True,
        }

    def _confirm_agent_clip_adjustment(self, plan: Mapping[str, Any]) -> dict[str, Any]:
        if plan["status"] != "preview":
            raise OperationError("only a preview plan can be confirmed")
        payload = plan["payload"]
        candidate_id = str(payload.get("candidate_id") or "")
        candidate = self.db.query_one("SELECT * FROM clip_candidates WHERE id=?", (candidate_id,))
        if not candidate or candidate["profile_id"] != plan["profile_id"]:
            raise OperationError("clip adjustment candidate is no longer available on this page")
        if candidate["status"] != payload.get("status_before"):
            raise OperationError("clip review status changed; preview the timing adjustment again")
        timeline_row = self.db.query_one("SELECT current_revision,data_json FROM edit_timelines WHERE candidate_id=?", (candidate_id,))
        if timeline_row:
            timeline = json.loads(timeline_row["data_json"])
            revision = int(timeline_row["current_revision"])
        else:
            timeline = self.timeline_service.default_timeline(candidate_id)
            revision = 0
        expected_revision = int(payload.get("expected_revision", -1))
        current_hash = hashlib.sha256(canonical_json(timeline).encode("utf-8")).hexdigest()
        if revision != expected_revision or current_hash != payload.get("base_hash"):
            raise OperationError("clip timeline changed; preview the timing adjustment again")
        if self.db.execute(
            "UPDATE agent_plans SET status='confirmed', confirmed_at=CURRENT_TIMESTAMP, updated_at=CURRENT_TIMESTAMP WHERE id=? AND status='preview'",
            (plan["id"],),
        ) != 1:
            raise OperationError("only a preview plan can be confirmed")
        updated = json.loads(json.dumps(timeline))
        updated["clip_start"] = float(payload["target_start"])
        updated["clip_end"] = float(payload["target_end"])
        try:
            saved, saved_revision = self.timeline_service.save(
                candidate_id,
                updated,
                actor="agent",
                expected_revision=expected_revision,
                reason="Confirmed agent timing adjustment: more setup/reaction",
            )
        except Exception as exc:
            self.db.execute("UPDATE agent_plans SET status='failed', updated_at=CURRENT_TIMESTAMP WHERE id=?", (plan["id"],))
            raise OperationError(f"agent timing adjustment could not be applied: {exc}") from exc
        self.db.execute("UPDATE agent_plans SET status='executed', updated_at=CURRENT_TIMESTAMP WHERE id=?", (plan["id"],))
        status_after = self.db.query_one("SELECT status FROM clip_candidates WHERE id=?", (candidate_id,))["status"]
        preview = dict(plan["job_preview"])
        preview.update({"phase": "applied", "revision": saved_revision, "status_after": status_after})
        return {
            "plan": self.batches.get_agent_plan(str(plan["id"])),
            "message": (
                f"Updated {candidate['title']} to {saved['clip_end'] - saved['clip_start']:.1f} seconds as a reversible agent revision. "
                "No approval or export was created."
            ),
            "clip_adjustment": preview,
            "requires_confirmation": False,
        }

    @staticmethod
    def _crop_keyframe_signature(frames: Any) -> list[tuple[float, float, float, float]]:
        if not isinstance(frames, list):
            return []
        return [
            (
                round(float(frame.get("time", 0)), 3),
                round(float(frame.get("x", .5)), 4),
                round(float(frame.get("y", .5)), 4),
                round(float(frame.get("zoom", 1)), 4),
            )
            for frame in frames if isinstance(frame, Mapping)
        ]

    @staticmethod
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
                "source": "agent",
            })
        return result

    def analyse_candidate_camera_tracking(
        self,
        candidate_id: str,
        timeline: Mapping[str, Any],
        focus: str | None = None,
        movement_speed: str | None = None,
    ) -> dict[str, Any]:
        candidate = self.db.query_one(
            """SELECT c.id,c.profile_id,c.source_id,s.duration_ms
               FROM clip_candidates c JOIN sources s ON s.id=c.source_id WHERE c.id=?""",
            (candidate_id,),
        )
        if not candidate:
            raise OperationError("candidate not found")
        try:
            validated = validate_timeline({key: value for key, value in timeline.items() if key not in {"music", "music_tracks", "voiceover", "sound_effects", "overlays", "text_overlays"}}, ms_to_seconds(int(candidate["duration_ms"])))
            if needs_speaker_chunks(str(candidate['profile_id']), self.db) and float(validated['clip_end']) - float(validated['clip_start']) <= 900:
                self.jobs.ensure_clip_speaker_evidence(
                    str(candidate['source_id']), float(validated['clip_start']), float(validated['clip_end']),
                )
            # Camera analysis is layout-independent. Applying the result is the
            # separate, explicit action that changes the editor to Centre crop.
            tracking_timeline = {**validated, "layout": "center"}
            result = self.crop_suggestions.suggest(
                candidate_id, tracking_timeline, focus=focus, movement_speed=movement_speed,
            )
        except (ValidationError, CropSuggestionError, JobError) as exc:
            raise OperationError(str(exc)) from exc
        return {
            **result,
            "profile_id": candidate["profile_id"],
            "replaces_existing_keyframes": bool(validated.get("crop_keyframes")),
            "existing_keyframe_count": len(validated.get("crop_keyframes") or []),
        }

    def track_candidate_camera_subject(
        self,
        candidate_id: str,
        timeline: Mapping[str, Any],
        scene_start: float,
        scene_end: float,
        seed: Mapping[str, Any],
        movement_speed: str | None = None,
        seed_time: float | None = None,
    ) -> dict[str, Any]:
        candidate = self.db.query_one(
            """SELECT c.id,c.profile_id,s.duration_ms
               FROM clip_candidates c JOIN sources s ON s.id=c.source_id WHERE c.id=?""",
            (candidate_id,),
        )
        if not candidate:
            raise OperationError("candidate not found")
        try:
            validated = validate_timeline({key: value for key, value in timeline.items() if key not in {"music", "music_tracks", "voiceover", "sound_effects", "overlays", "text_overlays"}}, ms_to_seconds(int(candidate["duration_ms"])))
            result = self.crop_suggestions.track_subject(
                candidate_id,
                validated,
                scene_start=scene_start,
                scene_end=scene_end,
                seed=seed,
                movement_speed=movement_speed,
                seed_time=seed_time,
            )
        except (ValidationError, CropSuggestionError) as exc:
            raise OperationError(str(exc)) from exc
        return {**result, "profile_id": candidate["profile_id"]}

    def preview_candidate_crop_suggestion(
        self,
        candidate_id: str,
        profile_id: str,
        command: str = "Suggest a smooth face-aware crop for this clip",
    ) -> dict[str, Any]:
        candidate = self.db.query_one("SELECT * FROM clip_candidates WHERE id=?", (candidate_id,))
        if not candidate or candidate["profile_id"] != profile_id:
            raise OperationError("that clip is not available in the selected page profile")
        if candidate["status"] == "rejected":
            return {
                "message": "This clip is rejected. Reopen it for review before asking Clipzzz to change its framing.",
                "requires_confirmation": False,
            }
        profile = self.db.query_one("SELECT name FROM page_profiles WHERE id=?", (profile_id,))
        if not profile:
            raise OperationError("profile not found")
        timeline_row = self.db.query_one(
            "SELECT current_revision,data_json FROM edit_timelines WHERE candidate_id=?", (candidate_id,),
        )
        if timeline_row:
            timeline = json.loads(timeline_row["data_json"])
            revision = int(timeline_row["current_revision"])
        else:
            timeline = self.timeline_service.default_timeline(candidate_id)
            revision = 0
        try:
            suggestion = self.crop_suggestions.suggest(candidate_id, timeline)
        except CropSuggestionError as exc:
            raise OperationError(str(exc)) from exc
        summary = {
            "phase": "preview",
            "candidate_id": candidate_id,
            "candidate_title": candidate["title"],
            "profile_name": profile["name"],
            "analyzer_version": suggestion.get("analyzer_version"),
            "media_kind": suggestion.get("media_kind"),
            "confidence": suggestion.get("confidence"),
            "sample_count": int(suggestion.get("sample_count") or 0),
            "face_samples": int(suggestion.get("face_samples") or 0),
            "face_coverage": float(suggestion.get("face_coverage") or 0),
            "multiple_face_samples": int(suggestion.get("multiple_face_samples") or 0),
            "scene_changes": int(suggestion.get("scene_changes") or 0),
            "scene_markers": [
                {
                    "time": float(marker.get("time") or 0),
                    "visual_distance": float(marker.get("visual_distance") or 0),
                }
                for marker in list(suggestion.get("scene_markers") or [])[:480]
                if isinstance(marker, Mapping)
            ],
            "keyframes": list(suggestion.get("keyframes") or []),
            "scenes": list(suggestion.get("scenes") or []),
            "keyframe_count": int(suggestion.get("keyframe_count") or 0),
            "existing_keyframe_count": len(timeline.get("crop_keyframes", []) or []),
            "replaces_existing_keyframes": bool(timeline.get("crop_keyframes")),
            "usable": bool(suggestion.get("usable")),
            "changed": False,
            "returns_to_review": False,
            "warnings": list(suggestion.get("warnings") or []),
            "preserves": [
                "trim", "caption_text", "line_breaks", "base_crop", "cuts", "volume",
                "pause_choices", "layout", "template", "export_defaults",
            ],
            "read_only": True,
        }
        if not suggestion.get("usable"):
            return {
                "message": str(suggestion.get("message") or "No reliable crop path was found. Nothing changed."),
                "crop_suggestion": summary,
                "requires_confirmation": False,
            }
        proposed = list(suggestion.get("keyframes") or [])
        proposed_scenes = self._camera_scenes_from_suggestion(suggestion)
        if proposed_scenes == list(timeline.get("camera_scenes") or []):
            return {
                "message": "This clip already has the same verified crop path. No plan or revision was created.",
                "crop_suggestion": summary,
                "requires_confirmation": False,
            }
        summary["changed"] = True
        plan_id = f"plan-{uuid4().hex}"
        payload = {
            "candidate_id": candidate_id,
            "expected_revision": revision,
            "base_hash": hashlib.sha256(canonical_json(timeline).encode("utf-8")).hexdigest(),
            "status_before": candidate["status"],
            "media_fingerprint": suggestion.get("media_fingerprint"),
            "analyzer_version": suggestion.get("analyzer_version"),
            "proposed_keyframes": proposed,
            "proposed_camera_scenes": proposed_scenes,
        }
        self.db.execute(
            "INSERT INTO agent_plans(id,request_text,action,profile_id,payload_json,preview_json) VALUES (?,?,?,?,?,?)",
            (plan_id, command, "apply_crop_suggestion", profile_id, canonical_json(payload), canonical_json(summary)),
        )
        return {
            "plan_id": plan_id,
            "message": "Review this locally analysed crop path. Nothing has changed until you confirm it.",
            "crop_suggestion": summary,
            "requires_confirmation": True,
        }

    def _confirm_candidate_crop_suggestion(self, plan: Mapping[str, Any]) -> dict[str, Any]:
        if plan.get("status") != "preview":
            raise OperationError("only a preview plan can be confirmed")
        payload = plan.get("payload") or {}
        candidate_id = str(payload.get("candidate_id") or "")
        candidate = self.db.query_one("SELECT * FROM clip_candidates WHERE id=?", (candidate_id,))
        if not candidate or candidate["profile_id"] != plan.get("profile_id"):
            raise OperationError("crop suggestion candidate is no longer available on this page")
        if candidate["status"] != payload.get("status_before"):
            raise OperationError("clip review status changed; analyse the crop again")
        timeline_row = self.db.query_one(
            "SELECT current_revision,data_json FROM edit_timelines WHERE candidate_id=?", (candidate_id,),
        )
        if timeline_row:
            timeline = json.loads(timeline_row["data_json"])
            revision = int(timeline_row["current_revision"])
        else:
            timeline = self.timeline_service.default_timeline(candidate_id)
            revision = 0
        expected_revision = int(payload.get("expected_revision", -1))
        current_hash = hashlib.sha256(canonical_json(timeline).encode("utf-8")).hexdigest()
        if revision != expected_revision or current_hash != payload.get("base_hash"):
            raise OperationError("clip timeline changed; analyse the crop again")
        try:
            self.crop_suggestions.verify_media_fingerprint(candidate_id, payload.get("media_fingerprint") or {})
        except CropSuggestionError as exc:
            raise OperationError(str(exc)) from exc
        if self.db.execute(
            "UPDATE agent_plans SET status='confirmed', confirmed_at=CURRENT_TIMESTAMP, updated_at=CURRENT_TIMESTAMP WHERE id=? AND status='preview'",
            (plan["id"],),
        ) != 1:
            raise OperationError("only a preview plan can be confirmed")
        updated = json.loads(json.dumps(timeline))
        updated["crop_keyframes"] = []
        updated["camera_scenes"] = list(payload.get("proposed_camera_scenes") or [])
        try:
            _saved, saved_revision = self.timeline_service.save(
                candidate_id,
                updated,
                actor="agent",
                expected_revision=expected_revision,
                reason=f"Confirmed local face/scene crop suggestion ({payload.get('analyzer_version')})",
                crop_keyframe_source="agent",
            )
        except Exception as exc:
            self.db.execute("UPDATE agent_plans SET status='failed', updated_at=CURRENT_TIMESTAMP WHERE id=?", (plan["id"],))
            raise OperationError(f"crop suggestion could not be applied: {exc}") from exc
        self.db.execute("UPDATE agent_plans SET status='executed', updated_at=CURRENT_TIMESTAMP WHERE id=?", (plan["id"],))
        status_after = self.db.query_one("SELECT status FROM clip_candidates WHERE id=?", (candidate_id,))["status"]
        summary = dict(plan["job_preview"])
        summary.update({
            "phase": "applied",
            "revision": saved_revision,
            "status_after": status_after,
            "read_only": False,
        })
        return {
            "plan": self.batches.get_agent_plan(str(plan["id"])),
            "message": (
                f"Applied {len(summary.get('scenes', []) or [])} camera scenes with {summary.get('keyframe_count', 0)} contained keyframes to {candidate['title']} as reversible revision {saved_revision}. "
                "No approval or export was created."
            ),
            "crop_suggestion": summary,
            "requires_confirmation": False,
        }

    def preview_candidate_dead_air_suggestion(
        self,
        candidate_id: str,
        profile_id: str,
        command: str = "Suggest conservative dead-air cuts for this clip",
    ) -> dict[str, Any]:
        candidate = self.db.query_one("SELECT * FROM clip_candidates WHERE id=?", (candidate_id,))
        if not candidate or candidate["profile_id"] != profile_id:
            raise OperationError("that clip is not available in the selected page profile")
        if candidate["status"] == "rejected":
            return {
                "message": "This clip is rejected. Reopen it for review before asking Clipzzz to remove dead air.",
                "requires_confirmation": False,
            }
        profile = self.db.query_one("SELECT name FROM page_profiles WHERE id=?", (profile_id,))
        if not profile:
            raise OperationError("profile not found")
        timeline_row = self.db.query_one(
            "SELECT current_revision,data_json FROM edit_timelines WHERE candidate_id=?", (candidate_id,),
        )
        if timeline_row:
            timeline = json.loads(timeline_row["data_json"])
            revision = int(timeline_row["current_revision"])
        else:
            timeline = self.timeline_service.default_timeline(candidate_id)
            revision = 0
        try:
            suggestion = self.dead_air_suggestions.suggest(candidate_id, timeline)
        except DeadAirSuggestionError as exc:
            raise OperationError(str(exc)) from exc
        summary = {
            "phase": "preview",
            "candidate_id": candidate_id,
            "candidate_title": candidate["title"],
            "profile_name": profile["name"],
            "analyzer_version": suggestion.get("analyzer_version"),
            "existing_cut_count": int(suggestion.get("existing_cut_count") or len(timeline.get("cuts", []) or [])),
            "new_cut_count": int(suggestion.get("new_cut_count") or 0),
            "examined_gap_count": int(suggestion.get("examined_gap_count") or 0),
            "audible_gap_count": int(suggestion.get("audible_gap_count") or 0),
            "removed_seconds": float(suggestion.get("removed_seconds") or 0),
            "duration_before": float(suggestion.get("duration_before") or (float(timeline["clip_end"]) - float(timeline["clip_start"]))),
            "duration_after": float(suggestion.get("duration_after") or (float(timeline["clip_end"]) - float(timeline["clip_start"]))),
            "new_cuts": list(suggestion.get("new_cuts") or []),
            "usable": bool(suggestion.get("usable")),
            "changed": bool(suggestion.get("changed")),
            "returns_to_review": False,
            "warnings": list(suggestion.get("warnings") or []),
            "preserves": [
                "trim", "caption_text", "line_breaks", "crop", "crop_keyframes", "existing_cuts",
                "volume", "layout", "template", "export_defaults",
            ],
            "read_only": True,
        }
        if not suggestion.get("usable") or not suggestion.get("changed"):
            return {
                "message": str(suggestion.get("message") or "No additional low-energy dead air was found. Nothing changed."),
                "dead_air_suggestion": summary,
                "requires_confirmation": False,
            }
        plan_id = f"plan-{uuid4().hex}"
        payload = {
            "candidate_id": candidate_id,
            "expected_revision": revision,
            "base_hash": hashlib.sha256(canonical_json(timeline).encode("utf-8")).hexdigest(),
            "status_before": candidate["status"],
            "waveform_fingerprint": suggestion.get("waveform_fingerprint"),
            "analyzer_version": suggestion.get("analyzer_version"),
            "proposed_cuts": list(suggestion.get("proposed_cuts") or []),
        }
        self.db.execute(
            "INSERT INTO agent_plans(id,request_text,action,profile_id,payload_json,preview_json) VALUES (?,?,?,?,?,?)",
            (plan_id, command, "apply_dead_air_suggestion", profile_id, canonical_json(payload), canonical_json(summary)),
        )
        return {
            "plan_id": plan_id,
            "message": "Review these locally verified low-energy pause cuts. Nothing has changed until you confirm them.",
            "dead_air_suggestion": summary,
            "requires_confirmation": True,
        }

    def _confirm_candidate_dead_air_suggestion(self, plan: Mapping[str, Any]) -> dict[str, Any]:
        if plan.get("status") != "preview":
            raise OperationError("only a preview plan can be confirmed")
        payload = plan.get("payload") or {}
        candidate_id = str(payload.get("candidate_id") or "")
        candidate = self.db.query_one("SELECT * FROM clip_candidates WHERE id=?", (candidate_id,))
        if not candidate or candidate["profile_id"] != plan.get("profile_id"):
            raise OperationError("dead-air suggestion candidate is no longer available on this page")
        if candidate["status"] != payload.get("status_before"):
            raise OperationError("clip review status changed; analyse dead air again")
        timeline_row = self.db.query_one(
            "SELECT current_revision,data_json FROM edit_timelines WHERE candidate_id=?", (candidate_id,),
        )
        if timeline_row:
            timeline = json.loads(timeline_row["data_json"])
            revision = int(timeline_row["current_revision"])
        else:
            timeline = self.timeline_service.default_timeline(candidate_id)
            revision = 0
        expected_revision = int(payload.get("expected_revision", -1))
        current_hash = hashlib.sha256(canonical_json(timeline).encode("utf-8")).hexdigest()
        if revision != expected_revision or current_hash != payload.get("base_hash"):
            raise OperationError("clip timeline changed; analyse dead air again")
        try:
            self.dead_air_suggestions.verify_waveform_fingerprint(
                candidate_id, payload.get("waveform_fingerprint") or {},
            )
        except DeadAirSuggestionError as exc:
            raise OperationError(str(exc)) from exc
        if self.db.execute(
            "UPDATE agent_plans SET status='confirmed', confirmed_at=CURRENT_TIMESTAMP, updated_at=CURRENT_TIMESTAMP WHERE id=? AND status='preview'",
            (plan["id"],),
        ) != 1:
            raise OperationError("only a preview plan can be confirmed")
        updated = json.loads(json.dumps(timeline))
        updated["cuts"] = list(payload.get("proposed_cuts") or [])
        updated["keep_pauses"] = False
        try:
            _saved, saved_revision = self.timeline_service.save(
                candidate_id,
                updated,
                actor="agent",
                expected_revision=expected_revision,
                reason=f"Confirmed local transcript/waveform dead-air suggestion ({payload.get('analyzer_version')})",
            )
        except Exception as exc:
            self.db.execute("UPDATE agent_plans SET status='failed', updated_at=CURRENT_TIMESTAMP WHERE id=?", (plan["id"],))
            raise OperationError(f"dead-air suggestion could not be applied: {exc}") from exc
        self.db.execute("UPDATE agent_plans SET status='executed', updated_at=CURRENT_TIMESTAMP WHERE id=?", (plan["id"],))
        status_after = self.db.query_one("SELECT status FROM clip_candidates WHERE id=?", (candidate_id,))["status"]
        summary = dict(plan["job_preview"])
        summary.update({"phase": "applied", "revision": saved_revision, "status_after": status_after, "read_only": False})
        return {
            "plan": self.batches.get_agent_plan(str(plan["id"])),
            "message": (
                f"Applied {summary.get('new_cut_count', 0)} low-energy pause cuts to {candidate['title']} as reversible revision {saved_revision}, "
                f"removing {float(summary.get('removed_seconds') or 0):.1f} seconds. No approval or export was created."
            ),
            "dead_air_suggestion": summary,
            "requires_confirmation": False,
        }

    def preview_candidate_reaction_tail_suggestion(
        self,
        candidate_id: str,
        profile_id: str,
        command: str = "Suggest a safe audible reaction ending for this clip",
    ) -> dict[str, Any]:
        candidate = self.db.query_one("SELECT * FROM clip_candidates WHERE id=?", (candidate_id,))
        if not candidate or candidate["profile_id"] != profile_id:
            raise OperationError("that clip is not available in the selected page profile")
        if candidate["status"] == "rejected":
            return {
                "message": "This clip is rejected. Reopen it for review before asking Clipzzz to extend its ending.",
                "requires_confirmation": False,
            }
        profile = self.db.query_one("SELECT name FROM page_profiles WHERE id=?", (profile_id,))
        if not profile:
            raise OperationError("profile not found")
        timeline_row = self.db.query_one(
            "SELECT current_revision,data_json FROM edit_timelines WHERE candidate_id=?", (candidate_id,),
        )
        if timeline_row:
            timeline = json.loads(timeline_row["data_json"])
            revision = int(timeline_row["current_revision"])
        else:
            timeline = self.timeline_service.default_timeline(candidate_id)
            revision = 0
        try:
            suggestion = self.reaction_tail_suggestions.suggest(candidate_id, timeline)
        except ReactionTailSuggestionError as exc:
            raise OperationError(str(exc)) from exc
        before_end = float(timeline["clip_end"])
        proposed_end = float(suggestion.get("proposed_end") or before_end)
        summary = {
            "phase": "preview",
            "candidate_id": candidate_id,
            "candidate_title": candidate["title"],
            "profile_name": profile["name"],
            "analyzer_version": suggestion.get("analyzer_version"),
            "before_end": before_end,
            "proposed_end": proposed_end,
            "extension_seconds": float(suggestion.get("extension_seconds") or 0),
            "audible_seconds": float(suggestion.get("audible_seconds") or 0),
            "inspected_seconds": float(suggestion.get("inspected_seconds") or 0),
            "next_speech_seconds": suggestion.get("next_speech_seconds"),
            "speech_boundary_limited": bool(suggestion.get("speech_boundary_limited")),
            "source_boundary_limited": bool(suggestion.get("source_boundary_limited")),
            "usable": bool(suggestion.get("usable")),
            "changed": bool(suggestion.get("changed")),
            "returns_to_review": False,
            "warnings": list(suggestion.get("warnings") or []),
            "preserves": [
                "start", "caption_text", "line_breaks", "crop", "crop_keyframes", "cuts",
                "volume", "layout", "template", "export_defaults",
            ],
            "read_only": True,
        }
        if not suggestion.get("usable") or not suggestion.get("changed"):
            return {
                "message": str(suggestion.get("message") or "No safe audible ending extension was found. Nothing changed."),
                "reaction_tail_suggestion": summary,
                "requires_confirmation": False,
            }
        plan_id = f"plan-{uuid4().hex}"
        payload = {
            "candidate_id": candidate_id,
            "expected_revision": revision,
            "base_hash": hashlib.sha256(canonical_json(timeline).encode("utf-8")).hexdigest(),
            "status_before": candidate["status"],
            "waveform_fingerprint": suggestion.get("waveform_fingerprint"),
            "analyzer_version": suggestion.get("analyzer_version"),
            "proposed_end": proposed_end,
        }
        self.db.execute(
            "INSERT INTO agent_plans(id,request_text,action,profile_id,payload_json,preview_json) VALUES (?,?,?,?,?,?)",
            (plan_id, command, "apply_reaction_tail_suggestion", profile_id, canonical_json(payload), canonical_json(summary)),
        )
        return {
            "plan_id": plan_id,
            "message": "Review this waveform-evidenced ending extension. Nothing has changed until you confirm it.",
            "reaction_tail_suggestion": summary,
            "requires_confirmation": True,
        }

    def _confirm_candidate_reaction_tail_suggestion(self, plan: Mapping[str, Any]) -> dict[str, Any]:
        if plan.get("status") != "preview":
            raise OperationError("only a preview plan can be confirmed")
        payload = plan.get("payload") or {}
        candidate_id = str(payload.get("candidate_id") or "")
        candidate = self.db.query_one("SELECT * FROM clip_candidates WHERE id=?", (candidate_id,))
        if not candidate or candidate["profile_id"] != plan.get("profile_id"):
            raise OperationError("reaction-tail suggestion candidate is no longer available on this page")
        if candidate["status"] != payload.get("status_before"):
            raise OperationError("clip review status changed; analyse the ending again")
        timeline_row = self.db.query_one(
            "SELECT current_revision,data_json FROM edit_timelines WHERE candidate_id=?", (candidate_id,),
        )
        if timeline_row:
            timeline = json.loads(timeline_row["data_json"])
            revision = int(timeline_row["current_revision"])
        else:
            timeline = self.timeline_service.default_timeline(candidate_id)
            revision = 0
        expected_revision = int(payload.get("expected_revision", -1))
        current_hash = hashlib.sha256(canonical_json(timeline).encode("utf-8")).hexdigest()
        if revision != expected_revision or current_hash != payload.get("base_hash"):
            raise OperationError("clip timeline changed; analyse the ending again")
        try:
            self.reaction_tail_suggestions.verify_waveform_fingerprint(
                candidate_id, payload.get("waveform_fingerprint") or {},
            )
        except ReactionTailSuggestionError as exc:
            raise OperationError(str(exc)) from exc
        if self.db.execute(
            "UPDATE agent_plans SET status='confirmed', confirmed_at=CURRENT_TIMESTAMP, updated_at=CURRENT_TIMESTAMP WHERE id=? AND status='preview'",
            (plan["id"],),
        ) != 1:
            raise OperationError("only a preview plan can be confirmed")
        updated = json.loads(json.dumps(timeline))
        updated["clip_end"] = float(payload["proposed_end"])
        try:
            _saved, saved_revision = self.timeline_service.save(
                candidate_id,
                updated,
                actor="agent",
                expected_revision=expected_revision,
                reason=f"Confirmed local waveform reaction-tail suggestion ({payload.get('analyzer_version')})",
            )
        except Exception as exc:
            self.db.execute("UPDATE agent_plans SET status='failed', updated_at=CURRENT_TIMESTAMP WHERE id=?", (plan["id"],))
            raise OperationError(f"reaction-tail suggestion could not be applied: {exc}") from exc
        self.db.execute("UPDATE agent_plans SET status='executed', updated_at=CURRENT_TIMESTAMP WHERE id=?", (plan["id"],))
        status_after = self.db.query_one("SELECT status FROM clip_candidates WHERE id=?", (candidate_id,))["status"]
        summary = dict(plan["job_preview"])
        summary.update({"phase": "applied", "revision": saved_revision, "status_after": status_after, "read_only": False})
        return {
            "plan": self.batches.get_agent_plan(str(plan["id"])),
            "message": (
                f"Extended {candidate['title']} by {float(summary.get('extension_seconds') or 0):.1f} seconds into the audible tail "
                f"as reversible revision {saved_revision}. No approval or export was created."
            ),
            "reaction_tail_suggestion": summary,
            "requires_confirmation": False,
        }

    def preview_candidate_setup_suggestion(
        self,
        candidate_id: str,
        profile_id: str,
        command: str = "Suggest the previous transcript exchange as setup for this clip",
    ) -> dict[str, Any]:
        candidate = self.db.query_one("SELECT * FROM clip_candidates WHERE id=?", (candidate_id,))
        if not candidate or candidate["profile_id"] != profile_id:
            raise OperationError("that clip is not available in the selected page profile")
        if candidate["status"] == "rejected":
            return {
                "message": "This clip is rejected. Reopen it for review before asking Clipzzz to add setup.",
                "requires_confirmation": False,
            }
        profile = self.db.query_one("SELECT name FROM page_profiles WHERE id=?", (profile_id,))
        if not profile:
            raise OperationError("profile not found")
        timeline_row = self.db.query_one(
            "SELECT current_revision,data_json FROM edit_timelines WHERE candidate_id=?", (candidate_id,),
        )
        if timeline_row:
            timeline = json.loads(timeline_row["data_json"])
            revision = int(timeline_row["current_revision"])
        else:
            timeline = self.timeline_service.default_timeline(candidate_id)
            revision = 0
        try:
            suggestion = self.setup_suggestions.suggest(candidate_id, timeline)
        except SetupSuggestionError as exc:
            raise OperationError(str(exc)) from exc
        current_start = float(timeline["clip_start"])
        proposed_start = float(suggestion.get("proposed_start") if suggestion.get("proposed_start") is not None else current_start)
        summary = {
            "phase": "preview",
            "candidate_id": candidate_id,
            "candidate_title": candidate["title"],
            "profile_name": profile["name"],
            "analyzer_version": suggestion.get("analyzer_version"),
            "current_start": current_start,
            "proposed_start": proposed_start,
            "extension_seconds": float(suggestion.get("extension_seconds") or 0),
            "gap_seconds": float(suggestion.get("gap_seconds") or 0),
            "segment_start": suggestion.get("segment_start"),
            "segment_end": suggestion.get("segment_end"),
            "speaker": suggestion.get("speaker"),
            "excerpt": suggestion.get("excerpt"),
            "added_word_count": int(suggestion.get("added_word_count") or 0),
            "usable": bool(suggestion.get("usable")),
            "changed": bool(suggestion.get("changed")),
            "returns_to_review": False,
            "warnings": list(suggestion.get("warnings") or []),
            "preserves": [
                "end", "caption_text", "line_breaks", "crop", "crop_keyframes", "cuts",
                "volume", "layout", "template", "export_defaults",
            ],
            "read_only": True,
        }
        if not suggestion.get("usable") or not suggestion.get("changed"):
            return {
                "message": str(suggestion.get("message") or "No safe preceding setup segment was found. Nothing changed."),
                "setup_suggestion": summary,
                "requires_confirmation": False,
            }
        plan_id = f"plan-{uuid4().hex}"
        payload = {
            "candidate_id": candidate_id,
            "expected_revision": revision,
            "base_hash": hashlib.sha256(canonical_json(timeline).encode("utf-8")).hexdigest(),
            "status_before": candidate["status"],
            "current_start": current_start,
            "transcript_fingerprint": suggestion.get("transcript_fingerprint"),
            "analyzer_version": suggestion.get("analyzer_version"),
            "proposed_start": proposed_start,
        }
        self.db.execute(
            "INSERT INTO agent_plans(id,request_text,action,profile_id,payload_json,preview_json) VALUES (?,?,?,?,?,?)",
            (plan_id, command, "apply_setup_suggestion", profile_id, canonical_json(payload), canonical_json(summary)),
        )
        return {
            "plan_id": plan_id,
            "message": "Review this transcript-boundary setup extension. Nothing has changed until you confirm it.",
            "setup_suggestion": summary,
            "requires_confirmation": True,
        }

    def _confirm_candidate_setup_suggestion(self, plan: Mapping[str, Any]) -> dict[str, Any]:
        if plan.get("status") != "preview":
            raise OperationError("only a preview plan can be confirmed")
        payload = plan.get("payload") or {}
        candidate_id = str(payload.get("candidate_id") or "")
        candidate = self.db.query_one("SELECT * FROM clip_candidates WHERE id=?", (candidate_id,))
        if not candidate or candidate["profile_id"] != plan.get("profile_id"):
            raise OperationError("setup suggestion candidate is no longer available on this page")
        if candidate["status"] != payload.get("status_before"):
            raise OperationError("clip review status changed; analyse the setup again")
        timeline_row = self.db.query_one(
            "SELECT current_revision,data_json FROM edit_timelines WHERE candidate_id=?", (candidate_id,),
        )
        if timeline_row:
            timeline = json.loads(timeline_row["data_json"])
            revision = int(timeline_row["current_revision"])
        else:
            timeline = self.timeline_service.default_timeline(candidate_id)
            revision = 0
        expected_revision = int(payload.get("expected_revision", -1))
        current_hash = hashlib.sha256(canonical_json(timeline).encode("utf-8")).hexdigest()
        if revision != expected_revision or current_hash != payload.get("base_hash"):
            raise OperationError("clip timeline changed; analyse the setup again")
        try:
            self.setup_suggestions.verify_transcript_fingerprint(
                candidate_id, float(payload["current_start"]), str(payload.get("transcript_fingerprint") or ""),
            )
        except SetupSuggestionError as exc:
            raise OperationError(str(exc)) from exc
        if self.db.execute(
            "UPDATE agent_plans SET status='confirmed', confirmed_at=CURRENT_TIMESTAMP, updated_at=CURRENT_TIMESTAMP WHERE id=? AND status='preview'",
            (plan["id"],),
        ) != 1:
            raise OperationError("only a preview plan can be confirmed")
        updated = json.loads(json.dumps(timeline))
        updated["clip_start"] = float(payload["proposed_start"])
        try:
            _saved, saved_revision = self.timeline_service.save(
                candidate_id,
                updated,
                actor="agent",
                expected_revision=expected_revision,
                reason=f"Confirmed transcript previous-exchange setup suggestion ({payload.get('analyzer_version')})",
            )
        except Exception as exc:
            self.db.execute("UPDATE agent_plans SET status='failed', updated_at=CURRENT_TIMESTAMP WHERE id=?", (plan["id"],))
            raise OperationError(f"setup suggestion could not be applied: {exc}") from exc
        self.db.execute("UPDATE agent_plans SET status='executed', updated_at=CURRENT_TIMESTAMP WHERE id=?", (plan["id"],))
        status_after = self.db.query_one("SELECT status FROM clip_candidates WHERE id=?", (candidate_id,))["status"]
        summary = dict(plan["job_preview"])
        summary.update({"phase": "applied", "revision": saved_revision, "status_after": status_after, "read_only": False})
        return {
            "plan": self.batches.get_agent_plan(str(plan["id"])),
            "message": (
                f"Added {float(summary.get('extension_seconds') or 0):.1f} seconds of preceding transcript setup to {candidate['title']} "
                f"as reversible revision {saved_revision}. No approval or export was created."
            ),
            "setup_suggestion": summary,
            "requires_confirmation": False,
        }

    def preview_candidate_hook_suggestion(
        self,
        candidate_id: str,
        profile_id: str,
        command: str = "Start this clip on a stronger deterministic hook",
    ) -> dict[str, Any]:
        candidate = self.db.query_one("SELECT * FROM clip_candidates WHERE id=?", (candidate_id,))
        if not candidate or candidate["profile_id"] != profile_id:
            raise OperationError("that clip is not available in the selected page profile")
        if candidate["status"] == "rejected":
            return {
                "message": "This clip is rejected. Reopen it for review before asking Clipzzz to trim its opening.",
                "requires_confirmation": False,
            }
        profile = self.db.query_one("SELECT name FROM page_profiles WHERE id=?", (profile_id,))
        if not profile:
            raise OperationError("profile not found")
        timeline_row = self.db.query_one(
            "SELECT current_revision,data_json FROM edit_timelines WHERE candidate_id=?", (candidate_id,),
        )
        if timeline_row:
            timeline = json.loads(timeline_row["data_json"])
            revision = int(timeline_row["current_revision"])
        else:
            timeline = self.timeline_service.default_timeline(candidate_id)
            revision = 0
        try:
            suggestion = self.hook_suggestions.suggest(candidate_id, timeline)
        except HookSuggestionError as exc:
            raise OperationError(str(exc)) from exc
        current_start = float(timeline["clip_start"])
        proposed_start = float(suggestion.get("proposed_start") if suggestion.get("proposed_start") is not None else current_start)
        summary = {
            "phase": "preview", "candidate_id": candidate_id, "candidate_title": candidate["title"],
            "profile_name": profile["name"], "analyzer_version": suggestion.get("analyzer_version"),
            "current_start": current_start, "proposed_start": proposed_start,
            "trimmed_seconds": float(suggestion.get("trimmed_seconds") or 0),
            "removed_word_count": int(suggestion.get("removed_word_count") or 0),
            "current_hook_score": int(suggestion.get("current_hook_score") or 0),
            "proposed_hook_score": int(suggestion.get("proposed_hook_score") or 0),
            "score_improvement": int(suggestion.get("score_improvement") or 0),
            "current_reasons": list(suggestion.get("current_reasons") or []),
            "proposed_reasons": list(suggestion.get("proposed_reasons") or []),
            "segment_start": suggestion.get("segment_start"), "speaker": suggestion.get("speaker"),
            "excerpt": suggestion.get("excerpt"), "usable": bool(suggestion.get("usable")),
            "changed": bool(suggestion.get("changed")),
            "returns_to_review": False,
            "warnings": list(suggestion.get("warnings") or []),
            "preserves": [
                "end", "caption_text", "line_breaks", "crop", "crop_keyframes", "cuts",
                "volume", "layout", "template", "export_defaults",
            ],
            "read_only": True,
        }
        if not suggestion.get("usable") or not suggestion.get("changed"):
            return {
                "message": str(suggestion.get("message") or "No materially stronger deterministic hook opening was found. Nothing changed."),
                "hook_suggestion": summary, "requires_confirmation": False,
            }
        plan_id = f"plan-{uuid4().hex}"
        payload = {
            "candidate_id": candidate_id, "expected_revision": revision,
            "base_hash": hashlib.sha256(canonical_json(timeline).encode("utf-8")).hexdigest(),
            "status_before": candidate["status"], "current_start": current_start,
            "clip_end": float(timeline["clip_end"]),
            "transcript_fingerprint": suggestion.get("transcript_fingerprint"),
            "analyzer_version": suggestion.get("analyzer_version"), "proposed_start": proposed_start,
        }
        self.db.execute(
            "INSERT INTO agent_plans(id,request_text,action,profile_id,payload_json,preview_json) VALUES (?,?,?,?,?,?)",
            (plan_id, command, "apply_hook_suggestion", profile_id, canonical_json(payload), canonical_json(summary)),
        )
        return {
            "plan_id": plan_id,
            "message": "Review this deterministic hook-boundary comparison. Nothing has changed until you confirm it.",
            "hook_suggestion": summary, "requires_confirmation": True,
        }

    def _confirm_candidate_hook_suggestion(self, plan: Mapping[str, Any]) -> dict[str, Any]:
        if plan.get("status") != "preview":
            raise OperationError("only a preview plan can be confirmed")
        payload = plan.get("payload") or {}
        candidate_id = str(payload.get("candidate_id") or "")
        candidate = self.db.query_one("SELECT * FROM clip_candidates WHERE id=?", (candidate_id,))
        if not candidate or candidate["profile_id"] != plan.get("profile_id"):
            raise OperationError("hook suggestion candidate is no longer available on this page")
        if candidate["status"] != payload.get("status_before"):
            raise OperationError("clip review status changed; analyse the hook again")
        timeline_row = self.db.query_one(
            "SELECT current_revision,data_json FROM edit_timelines WHERE candidate_id=?", (candidate_id,),
        )
        if timeline_row:
            timeline = json.loads(timeline_row["data_json"])
            revision = int(timeline_row["current_revision"])
        else:
            timeline = self.timeline_service.default_timeline(candidate_id)
            revision = 0
        expected_revision = int(payload.get("expected_revision", -1))
        current_hash = hashlib.sha256(canonical_json(timeline).encode("utf-8")).hexdigest()
        if revision != expected_revision or current_hash != payload.get("base_hash"):
            raise OperationError("clip timeline changed; analyse the hook again")
        try:
            self.hook_suggestions.verify_transcript_fingerprint(
                candidate_id, float(payload["current_start"]), float(payload["clip_end"]),
                str(payload.get("transcript_fingerprint") or ""),
            )
        except HookSuggestionError as exc:
            raise OperationError(str(exc)) from exc
        if self.db.execute(
            "UPDATE agent_plans SET status='confirmed', confirmed_at=CURRENT_TIMESTAMP, updated_at=CURRENT_TIMESTAMP WHERE id=? AND status='preview'",
            (plan["id"],),
        ) != 1:
            raise OperationError("only a preview plan can be confirmed")
        updated = json.loads(json.dumps(timeline))
        updated["clip_start"] = float(payload["proposed_start"])
        try:
            _saved, saved_revision = self.timeline_service.save(
                candidate_id, updated, actor="agent", expected_revision=expected_revision,
                reason=f"Confirmed deterministic transcript hook suggestion ({payload.get('analyzer_version')})",
            )
        except Exception as exc:
            self.db.execute("UPDATE agent_plans SET status='failed', updated_at=CURRENT_TIMESTAMP WHERE id=?", (plan["id"],))
            raise OperationError(f"hook suggestion could not be applied: {exc}") from exc
        self.db.execute("UPDATE agent_plans SET status='executed', updated_at=CURRENT_TIMESTAMP WHERE id=?", (plan["id"],))
        status_after = self.db.query_one("SELECT status FROM clip_candidates WHERE id=?", (candidate_id,))["status"]
        summary = dict(plan["job_preview"])
        summary.update({"phase": "applied", "revision": saved_revision, "status_after": status_after, "read_only": False})
        return {
            "plan": self.batches.get_agent_plan(str(plan["id"])),
            "message": (
                f"Trimmed {float(summary.get('trimmed_seconds') or 0):.1f} seconds from {candidate['title']} to the reviewed hook boundary "
                f"as reversible revision {saved_revision}. No approval or export was created."
            ),
            "hook_suggestion": summary, "requires_confirmation": False,
        }

    def list_spelling_dictionary(self, profile_id: str) -> list[dict[str, Any]]:
        if not self.db.query_one("SELECT id FROM page_profiles WHERE id = ?", (profile_id,)):
            raise OperationError("profile not found")
        return self.db.query_all(
            """SELECT id, incorrect, replacement, use_count
            FROM spelling_dictionary WHERE profile_id = ?
            ORDER BY use_count DESC, incorrect COLLATE NOCASE""",
            (profile_id,),
        )

    def profile_insights(self, profile_id: str) -> dict[str, Any]:
        return self.analytics.profile_insights(profile_id)

    def record_performance(self, candidate_id: str, platform: str, metrics: Mapping[str, Any], observed_at: Optional[str] = None) -> dict[str, Any]:
        return self.analytics.record_performance(candidate_id, platform, metrics, observed_at)

    def remember_spelling(self, profile_id: str, incorrect: str, replacement: str) -> dict[str, Any]:
        if not self.db.query_one("SELECT id FROM page_profiles WHERE id = ?", (profile_id,)):
            raise OperationError("profile not found")
        normalized_incorrect = " ".join(incorrect.split()).strip().lower()
        normalized_replacement = " ".join(replacement.split()).strip()
        if not normalized_incorrect or not normalized_replacement:
            raise OperationError("spelling correction cannot be blank")
        if len(normalized_incorrect) > 160 or len(normalized_replacement) > 160:
            raise OperationError("spelling correction is too long")
        self.db.execute(
            """INSERT INTO spelling_dictionary(profile_id, incorrect, replacement)
            VALUES (?, ?, ?)
            ON CONFLICT(profile_id, incorrect) DO UPDATE SET replacement = excluded.replacement""",
            (profile_id, normalized_incorrect, normalized_replacement),
        )
        row = self.db.query_one(
            """SELECT id, incorrect, replacement, use_count FROM spelling_dictionary
            WHERE profile_id = ? AND incorrect = ?""",
            (profile_id, normalized_incorrect),
        )
        if not row:
            raise OperationError("spelling correction did not persist")
        return row

    def forget_spelling(self, profile_id: str, entry_id: int) -> None:
        existing = self.db.query_one(
            "SELECT id FROM spelling_dictionary WHERE id = ? AND profile_id = ?",
            (entry_id, profile_id),
        )
        if not existing:
            raise OperationError("spelling correction not found")
        self.db.execute("DELETE FROM spelling_dictionary WHERE id = ? AND profile_id = ?", (entry_id, profile_id))

    def get_source_details(self, source_id: str) -> dict[str, Any]:
        source = self.media.read_source(source_id)
        result = self._source(source)
        try:
            source_metadata = json.loads(source.get("metadata_json") or "{}")
        except (TypeError, json.JSONDecodeError):
            source_metadata = {}
        result["technical"] = {
            "extension": source.get("extension"),
            "size_bytes": int(source.get("size_bytes") or 0),
            "sha256": source.get("sha256"),
            "duration": ms_to_seconds(int(source.get("duration_ms") or 0)),
            "width": int(source.get("width") or 0),
            "height": int(source.get("height") or 0),
            "fps": (source.get("fps_num", 0) / source.get("fps_den", 1)) if source.get("fps_den") else 0,
            "video_codec": source.get("video_codec"),
            "audio_codec": source.get("audio_codec"),
            "status": source.get("status"),
            "proxy_ready": bool(source.get("proxy_path") and Path(str(source["proxy_path"])).is_file()),
            "audio_ready": bool(source.get("audio_path") and Path(str(source["audio_path"])).is_file()),
            "waveform_ready": bool(source.get("waveform_path") and Path(str(source["waveform_path"])).is_file()),
            "original_available": Path(str(source["original_path"])).is_file(),
            "source_relink_count": len(source_metadata.get("source_relinks", [])) if isinstance(source_metadata.get("source_relinks"), list) else 0,
            "source_safety": source_metadata.get("source_safety", {}) if isinstance(source_metadata, Mapping) else {},
        }
        transcript = self.db.query_one("SELECT * FROM transcripts WHERE source_id = ?", (source_id,))
        if transcript:
            word_rows = self.db.query_all(
                """SELECT w.*, COALESCE(s.display_name,s.label) AS speaker
                FROM transcript_words w LEFT JOIN speakers s ON s.id=w.speaker_id
                WHERE w.transcript_id=? ORDER BY w.ordinal""",
                (transcript["id"],),
            )
            words_by_segment: dict[str, list[dict[str, Any]]] = {}
            ungrouped_words: list[dict[str, Any]] = []
            for word in word_rows:
                normalized = {
                    "id": word["id"],
                    "ordinal": int(word["ordinal"]),
                    "segment_id": word.get("segment_id"),
                    "text": word["text"],
                    "normalized_text": word.get("normalized_text"),
                    "start": ms_to_seconds(int(word["start_ms"])),
                    "end": ms_to_seconds(int(word["end_ms"])),
                    "confidence": word.get("confidence"),
                    "speaker": word.get("speaker"),
                }
                segment_id = str(word.get("segment_id") or "")
                if segment_id:
                    words_by_segment.setdefault(segment_id, []).append(normalized)
                else:
                    ungrouped_words.append(normalized)
            segment_rows = self.db.query_all(
                """SELECT sg.*, COALESCE(s.display_name,s.label) AS speaker
                FROM transcript_segments sg LEFT JOIN speakers s ON s.id=sg.speaker_id
                WHERE sg.transcript_id=? ORDER BY sg.ordinal""",
                (transcript["id"],),
            )
            segments = [
                {
                    "id": segment["id"],
                    "ordinal": int(segment["ordinal"]),
                    "text": segment["text"],
                    "start": ms_to_seconds(int(segment["start_ms"])),
                    "end": ms_to_seconds(int(segment["end_ms"])),
                    "confidence": segment.get("confidence"),
                    "speaker": segment.get("speaker"),
                    "words": words_by_segment.get(str(segment["id"]), []),
                }
                for segment in segment_rows
            ]
            speakers = self.db.query_all(
                "SELECT id,label,display_name,confidence FROM speakers WHERE source_id=? ORDER BY label",
                (source_id,),
            )
            result["transcript"] = {
                "id": transcript["id"],
                "engine": transcript["engine"],
                "model": transcript.get("model"),
                "language": transcript["language"],
                "text": transcript["text"],
                "confidence": transcript.get("confidence"),
                "segments": segments,
                "ungrouped_words": ungrouped_words,
                "segment_count": len(segments),
                "word_count": len(word_rows),
                "speakers": speakers,
                "created_at": transcript.get("created_at"),
            }
        discovery = self.db.query_one(
            """SELECT i.id,i.external_id,i.title,i.author,i.published_at,i.source_url,
            i.discovered_at,m.id AS monitor_id,m.name AS monitor_name,m.profile_id
            FROM discovered_items i JOIN discovery_monitors m ON m.id=i.monitor_id
            WHERE i.local_source_id=? LIMIT 1""", (source_id,)
        )
        if discovery:
            result["discovery"] = discovery
        return result

    def relink_source(self, source_id: str, path: str) -> dict[str, Any]:
        source, previous_path, changed = self.media.relink_source(source_id, path)
        self._source_availability_cache.pop(str(previous_path or ""), None)
        self._source_availability_cache.pop(str(source.get("original_path") or ""), None)
        return {
            "source": self._source(source),
            "previous_path": previous_path,
            "new_path": source["original_path"],
            "sha256": source["sha256"],
            "changed": changed,
            "project_data_changed": False,
        }

    def name_source_speaker(
        self,
        source_id: str,
        speaker_id: str,
        display_name: Optional[str],
        profile_id: Optional[str] = None,
        remember_for_profile: bool = False,
    ) -> dict[str, Any]:
        source = self.db.query_one("SELECT id FROM sources WHERE id=?", (source_id,))
        if not source:
            raise OperationError("source not found")
        speaker = self.db.query_one(
            "SELECT id,source_id,label,display_name,confidence FROM speakers WHERE id=? AND source_id=?",
            (speaker_id, source_id),
        )
        if not speaker:
            raise OperationError("speaker not found for this source")
        cleaned = " ".join(str(display_name or "").split()).strip()
        if len(cleaned) > 100:
            raise OperationError("speaker name is too long")
        if any(ord(character) < 32 for character in cleaned):
            raise OperationError("speaker name contains unsupported characters")
        stored_name = cleaned or None
        remembered = False
        updated_profile_config: Optional[dict[str, Any]] = None
        if remember_for_profile:
            if not stored_name:
                raise OperationError("an automatic speaker label cannot be remembered as a page name")
            if not profile_id:
                raise OperationError("a page profile is required to remember this speaker name")
            profile = self.db.query_one("SELECT config_json FROM page_profiles WHERE id=?", (profile_id,))
            if not profile:
                raise OperationError("profile not found")
            try:
                profile_config = json.loads(profile["config_json"])
            except (TypeError, json.JSONDecodeError) as exc:
                raise OperationError("profile configuration is invalid") from exc
            names = list(profile_config.get("known_names", []))
            remembered = not any(str(value).casefold() == stored_name.casefold() for value in names)
            if remembered:
                profile_config["known_names"] = [*names, stored_name]
                updated_profile_config = validate_profile_config(profile_config)
        with self.db.transaction() as connection:
            connection.execute(
                "UPDATE speakers SET display_name=? WHERE id=? AND source_id=?",
                (stored_name, speaker_id, source_id),
            )
            if updated_profile_config is not None and profile_id:
                connection.execute(
                    "UPDATE page_profiles SET config_json=?,updated_at=CURRENT_TIMESTAMP WHERE id=?",
                    (canonical_json(updated_profile_config), profile_id),
                )
        updated = self.db.query_one(
            "SELECT id,source_id,label,display_name,confidence FROM speakers WHERE id=? AND source_id=?",
            (speaker_id, source_id),
        )
        if not updated:
            raise OperationError("speaker name did not persist")
        return {
            "id": updated["id"],
            "source_id": updated["source_id"],
            "label": updated["label"],
            "display_name": updated.get("display_name"),
            "confidence": updated.get("confidence"),
            "profile_id": profile_id if remember_for_profile else None,
            "remembered_for_profile": remembered,
        }

    def identify_source_speakers(self, source_id: str, expected_speakers: Optional[int] = None) -> dict[str, Any]:
        job = self.jobs.create_speaker_job(source_id, expected_speakers)
        if job.get("pause_requested") and str(job.get("stage") or "").startswith("Paused"):
            job = self.jobs.resume(str(job["id"]))
        return self._job(job)

    def identify_range_speakers(self, source_id: str, start: float, end: float) -> dict[str, Any]:
        job = self.jobs.create_clip_speaker_job(source_id, start, end)
        status = self._job(job)
        status.update(scope='clip', clip_start=start, clip_end=end,
                      identity_warning='Anonymous voice labels are local to this range, not human identities. Do not match label numbers across ranges.')
        if job['status'] == 'completed':
            status['analysis'] = json.loads(job.get('result_json') or '{}')
        return status

    def _request_processing_job(
        self,
        source_id: str,
        profile_id: str,
        target_stage: str,
        template_id: Optional[str] = None,
        model: Optional[str] = None,
    ) -> dict[str, Any]:
        if not self.db.query_one("SELECT id FROM page_profiles WHERE id = ?", (profile_id,)):
            raise OperationError("profile not found")
        active = self.db.query_one(
            """SELECT * FROM processing_jobs
            WHERE source_id=? AND kind='process_source' AND status IN ('queued','running')
            ORDER BY created_at DESC LIMIT 1""",
            (source_id,),
        )
        if active and bool(active.get("pause_requested")):
            # A paused or startup-parked job must never block a fresh explicit
            # request for the same source — rerunning an episode
            # supersedes whatever was left waiting.
            self.jobs.cancel(str(active["id"]))
            active = None
        if active:
            try:
                payload = json.loads(active.get("payload_json") or "{}")
            except (TypeError, json.JSONDecodeError):
                payload = {}
            active_target = str(payload.get("target_stage") or "candidates")
            active_profile = str(payload.get("profile_id") or "profile-comedy")
            active_template = payload.get("template_snapshot")
            active_template_id = str(active_template.get("id") or "") if isinstance(active_template, Mapping) else ""
            explicit_template_requested = bool(str(template_id or "").strip())
            requested_template_id = str(template_id or "")
            if not requested_template_id and target_stage in {"candidates", "caption_clip", "auto_reframe", "codex_auto_clip"}:
                profile = self.db.query_one("SELECT default_template_id FROM page_profiles WHERE id=?", (profile_id,))
                requested_template_id = str((profile or {}).get("default_template_id") or "")
            template_matches = (
                target_stage not in {"candidates", "caption_clip", "auto_reframe", "codex_auto_clip"}
                or (active_template_id == requested_template_id if active_template_id else not explicit_template_requested)
            )
            if active_target == target_stage and active_profile == profile_id and template_matches:
                return active
            # Keep the task identifiable in Activity without exposing an
            # internal stage name or a show/profile ID in the dialog.
            task = {
                "proxy": "proxy", "transcript": "transcription", "candidates": "clip search",
                "codex_auto_clip": "Auto Clip", "auto_reframe": "Auto Reframe", "caption_clip": "captioning",
            }.get(active_target, "processing")
            raise SourceBusyError(
                f"Clipzzz is already working on this video. Let the active {task} job finish or cancel it in Activity."
            )
        return self.jobs.create_processing_job(source_id, profile_id, target_stage, template_id=template_id, model=model)

    def import_local_media(
        self,
        path: str,
        profile_id: str = "profile-comedy",
        template_id: Optional[str] = None,
        auto_clip: bool = False,
        model: Optional[str] = None,
    ) -> dict[str, Any]:
        if not self.db.query_one("SELECT id FROM page_profiles WHERE id = ?", (profile_id,)):
            raise OperationError("profile not found")
        source, duplicate = self.media.import_local_media(path)
        # MCP imports stop after transcription so a specific chat request stays
        # in control. The Auto Clip UI explicitly opts into the full Codex pass.
        target = "codex_auto_clip" if auto_clip else "transcript"
        job = self._request_processing_job(source["id"], profile_id, target, template_id, model=model)
        return {"source": self._source(source), "job": self._job(job), "duplicate": duplicate}

    def import_caption_clip(
        self,
        path: str,
        profile_id: str = "profile-comedy",
        template_id: Optional[str] = None,
    ) -> dict[str, Any]:
        """Import a finished edit as one continuous clip and add captions only."""
        if not self.db.query_one("SELECT id FROM page_profiles WHERE id = ?", (profile_id,)):
            raise OperationError("profile not found")
        source, duplicate = self.media.import_local_media(path)
        job = self._request_processing_job(source["id"], profile_id, "caption_clip", template_id)
        return {"source": self._source(source), "job": self._job(job), "duplicate": duplicate}

    def import_auto_reframe_clip(
        self,
        path: str,
        profile_id: str = "profile-comedy",
        template_id: Optional[str] = None,
    ) -> dict[str, Any]:
        """Import a finished 16:9 edit, caption it and direct its camera scenes for 9:16."""
        if not self.db.query_one("SELECT id FROM page_profiles WHERE id = ?", (profile_id,)):
            raise OperationError("profile not found")
        source, duplicate = self.media.import_local_media(path)
        job = self._request_processing_job(source["id"], profile_id, "auto_reframe", template_id)
        return {"source": self._source(source), "job": self._job(job), "duplicate": duplicate}

    def process_source(
        self,
        source_id: str,
        profile_id: str = "profile-comedy",
        template_id: Optional[str] = None,
    ) -> dict[str, Any]:
        job = self._request_processing_job(source_id, profile_id, "candidates", template_id)
        return self.get_job_status(job["id"])

    def auto_clip_source(
        self,
        source_id: str,
        profile_id: str = "profile-comedy",
        template_id: Optional[str] = None,
        model: Optional[str] = None,
    ) -> dict[str, Any]:
        job = self._request_processing_job(source_id, profile_id, "codex_auto_clip", template_id, model=model)
        return self.get_job_status(job["id"])

    def create_source_proxy(self, source_id: str) -> dict[str, Any]:
        job = self._request_processing_job(source_id, self._profile_for_source(source_id), "proxy")
        return self.get_job_status(job["id"])

    def _profile_for_source(self, source_id: str) -> str:
        """Resolve a valid profile for source-level media work.

        The proxy stage does not depend on profile settings, but the job request
        validates the id, and the legacy hardcoded default no longer exists in
        databases created after the show-profile revamp.
        """

        owner = self.db.query_one(
            "SELECT profile_id FROM clip_candidates WHERE source_id = ? ORDER BY updated_at DESC LIMIT 1",
            (source_id,),
        )
        if owner and owner.get("profile_id"):
            return str(owner["profile_id"])
        job = self.db.query_one(
            "SELECT payload_json FROM processing_jobs WHERE source_id = ? AND kind='process_source' ORDER BY created_at DESC LIMIT 1",
            (source_id,),
        )
        if job:
            try:
                profile_id = str(json.loads(job.get("payload_json") or "{}").get("profile_id") or "")
                if profile_id and self.db.query_one("SELECT id FROM page_profiles WHERE id = ?", (profile_id,)):
                    return profile_id
            except (TypeError, json.JSONDecodeError):
                pass
        fallback = self.db.query_one("SELECT id FROM page_profiles ORDER BY created_at LIMIT 1")
        if not fallback:
            raise OperationError("no page profiles exist yet")
        return str(fallback["id"])

    def polish_captions(self, candidate_id: str, *, timing_only: bool = False) -> dict[str, Any]:
        candidate = self.db.query_one("SELECT * FROM clip_candidates WHERE id=?", (candidate_id,))
        if not candidate:
            raise OperationError("Clip not found")
        job_id = f"job-{uuid4().hex}"
        with self.db.transaction() as connection:
            rows = connection.execute("SELECT id,payload_json FROM processing_jobs WHERE source_id=? AND kind='polish_captions' AND status IN ('queued','running')", (candidate["source_id"],)).fetchall()
            for row in rows:
                if json.loads(row["payload_json"]).get("candidate_id") == candidate_id:
                    if bool(json.loads(row["payload_json"]).get("timing_only")) != timing_only:
                        raise OperationError("A subtitle check is already running for this clip; let it finish first")
                    job_id = row["id"]
                    break
            else:
                connection.execute("INSERT INTO processing_jobs(id,source_id,kind,status,stage,payload_json) VALUES (?,?,'polish_captions','queued','Waiting to check subtitles',?)", (job_id, candidate["source_id"], json.dumps({"candidate_id": candidate_id, "profile_id": candidate["profile_id"], "timing_only": timing_only})))
        self.jobs.submit_job(job_id)
        return self.get_job_status(job_id)

    def caption_polish_result(self, candidate_id: str, job_id: str) -> dict[str, Any]:
        job = self.db.query_one("SELECT * FROM processing_jobs WHERE id=? AND kind='polish_captions'", (job_id,))
        if not job or json.loads(job["payload_json"]).get("candidate_id") != candidate_id:
            raise OperationError("Caption polish not found")
        return {"status": job["status"], "stage": job["stage"], "error": job["error"], "result": json.loads(job["result_json"] or "null")}

    def apply_caption_polish(self, candidate_id: str, job_id: str) -> dict[str, Any]:
        from .caption_polish import CaptionPolishService
        return CaptionPolishService(self.db, self.media, self.transcription, self.timeline_service).apply(candidate_id, job_id)

    def suggest_audio_levels(
        self,
        candidate_id: str,
        timeline: Optional[Mapping[str, Any]] = None,
        target_lufs: Optional[float] = None,
        ranges: Optional[list[Mapping[str, Any]]] = None,
    ) -> dict[str, Any]:
        """Measure how loud each part of a clip is and propose matching levels.

        Read-only: nothing is saved. ``timeline`` lets the open editor measure
        its current, not yet saved, trim and volume.
        """

        from . import audio_levels

        row = self.db.query_one("SELECT * FROM clip_candidates WHERE id = ?", (candidate_id,))
        if not row:
            raise OperationError("candidate not found")
        source_row = self.media.read_source(row["source_id"])
        media_path = Path(str(source_row["original_path"]))
        if not media_path.is_file():
            raise OperationError("The original video for this clip is not available, so its sound cannot be measured")
        saved, revision = self.timeline_service.get_or_create(candidate_id)
        current = timeline if isinstance(timeline, Mapping) else saved
        try:
            clip_start = float(current.get("clip_start", saved["clip_start"]))
            clip_end = float(current.get("clip_end", saved["clip_end"]))
            volume = float(current.get("volume", saved.get("volume", 1)))
        except (TypeError, ValueError) as exc:
            raise OperationError("timeline clip_start, clip_end and volume must be numbers") from exc
        source_duration = ms_to_seconds(source_row["duration_ms"])
        clip_start = max(0.0, clip_start)
        clip_end = min(source_duration, clip_end) if source_duration else clip_end
        if clip_end - clip_start < audio_levels.MIN_MEASURABLE_SECONDS:
            raise OperationError("The clip is too short to measure")
        try:
            if ranges:
                groups = [
                    {"start": start, "end": end, "label": f"Range {index + 1}"}
                    for index, (start, end) in enumerate(audio_levels.normalize_ranges(ranges, clip_start, clip_end))
                ]
            else:
                montage_row = self.montages.for_candidate(candidate_id)
                pieces = self.montages.describe_pieces(montage_row) if montage_row and montage_row.get("status") == "completed" else []
                groups = audio_levels.default_ranges(clip_start, clip_end, pieces)
            ffmpeg = shutil.which(self.config.ffmpeg_path) or str(self.config.ffmpeg_path)
            measurements = audio_levels.measure_ranges(
                ffmpeg, media_path, [(group["start"], group["end"]) for group in groups],
                audio_stream=audio_stream_index(source_row))
            for measurement, group in zip(measurements, groups):
                measurement["label"] = group["label"]
            result = audio_levels.suggest_levels(
                measurements,
                clip_volume=volume,
                target_lufs=audio_levels.DEFAULT_TARGET_LUFS if target_lufs is None else float(target_lufs),
            )
        except audio_levels.AudioLevelError as exc:
            raise OperationError(str(exc)) from exc
        return {"candidate_id": candidate_id, "timeline_revision": revision, **result}

    def transcribe_source(self, source_id: str, profile_id: str = "profile-comedy") -> dict[str, Any]:
        job = self._request_processing_job(source_id, profile_id, "transcript")
        return self.get_job_status(job["id"])

    def analyze_source(
        self,
        source_id: str,
        profile_id: str = "profile-comedy",
        template_id: Optional[str] = None,
    ) -> dict[str, Any]:
        job = self._request_processing_job(source_id, profile_id, "candidates", template_id)
        return self.get_job_status(job["id"])

    def generate_candidates(
        self,
        source_id: str,
        profile_id: str = "profile-comedy",
        template_id: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        snapshot = self.candidate_service.resolve_template_snapshot(profile_id, template_id)
        self.candidate_service.generate_clip_candidates(source_id, profile_id, template_snapshot=snapshot)
        return self.list_candidates(source_id=source_id)

    def create_candidate_from_transcript(
        self,
        source_id: str,
        profile_id: str,
        start: float,
        end: float,
        template_id: Optional[str] = None,
        *,
        title: Optional[str] = None,
        why: Optional[str] = None,
        respect_rejections: bool = False,
        request_id: Optional[str] = None,
        run_id: Optional[str] = None,
    ) -> dict[str, Any]:
        if run_id and (request_id or not respect_rejections):
            raise OperationError("A clip must belong to one request.")
        if request_id and not self.db.query_one(
            """SELECT 1 FROM agent_chat_messages m JOIN agent_chat_sessions s ON s.id=m.session_id
               WHERE m.id=? AND m.role='user' AND s.profile_id=?""", (request_id, profile_id),
        ):
            raise OperationError("This request does not belong to the selected show.")
        if respect_rejections:
            # The AI editor must not bring back a moment the user marked not
            # funny or already posted. The person can still clip it by hand.
            for rejected in self.db.query_all(
                "SELECT id, title, start_ms, end_ms FROM moments WHERE source_id=? AND profile_id=? AND status='rejected'",
                (source_id, profile_id),
            ):
                overlap = min(end, rejected["end_ms"] / 1000) - max(start, rejected["start_ms"] / 1000)
                shorter = min(end - start, (rejected["end_ms"] - rejected["start_ms"]) / 1000)
                if shorter > 0 and overlap / shorter >= 0.5:
                    raise OperationError(
                        f"This range covers a moment the user marked not good enough (\"{rejected['title']}\", "
                        f"moment {rejected['id']}). Pick a different moment. Only if the user now asks for this one, "
                        "restore it with mark_moment status='available' first."
                    )
        # Whisper word ends land early, so a clip ending exactly on its last
        # word clips the final syllable. Breathe up to 0.3s past the requested
        # end, stopping short of the next spoken word and the source's end.
        end_ms = seconds_to_ms(end)
        source = self.db.query_one("SELECT duration_ms FROM sources WHERE id=?", (source_id,))
        transcript = self.db.query_one("SELECT id FROM transcripts WHERE source_id=?", (source_id,))
        pad_limit_ms = 300
        if source:
            pad_limit_ms = min(pad_limit_ms, max(0, int(source["duration_ms"]) - end_ms))
        if transcript:
            next_word = self.db.query_one(
                "SELECT MIN(start_ms) AS next_start FROM transcript_words WHERE transcript_id=? AND start_ms >= ?",
                (transcript["id"], end_ms + 50),
            )
            if next_word and next_word["next_start"] is not None:
                pad_limit_ms = min(pad_limit_ms, max(0, int(next_word["next_start"]) - 60 - end_ms))
        row = self.candidate_service.create_from_transcript_range(
            source_id,
            profile_id,
            seconds_to_ms(start),
            end_ms + pad_limit_ms,
            template_id,
            title=title,
            why=why,
            request_id=request_id,
            run_id=run_id,
            associate_run=respect_rejections,
        )
        if respect_rejections:
            # An AI chat made this clip and will go on editing it; it is in
            # the library already, so mark it as not ready to open yet.
            clip_activity.note(self.db.path, str(row["id"]))
        return self._candidate(row)

    def list_jobs(self, *, bounded_recent: Optional[int] = None) -> list[dict[str, Any]]:
        rows = self.jobs.list_jobs(bounded_recent=bounded_recent)
        profile_lookups = self._job_profile_lookups() if rows else None
        return [self._job(row, profile_lookups) for row in rows]

    def get_job_status(self, job_id: str) -> dict[str, Any]:
        return self._job(self.jobs.get_job(job_id))

    def cancel_job(self, job_id: str) -> dict[str, Any]:
        return self._job(self.jobs.cancel(job_id))

    def retry_job(self, job_id: str) -> dict[str, Any]:
        return self._job(self.jobs.retry(job_id))

    def pause_job(self, job_id: str) -> dict[str, Any]:
        return self._job(self.jobs.pause(job_id))

    def resume_job(self, job_id: str) -> dict[str, Any]:
        return self._job(self.jobs.resume(job_id))

    def create_batch(
        self,
        source_ids: list[str],
        profile_id: str,
        name: Optional[str] = None,
        actor: str = "human_ui",
        target_stage: str = "candidates",
    ) -> dict[str, Any]:
        return self.batches.create(source_ids, profile_id, name, actor, target_stage)

    def list_batches(self) -> list[dict[str, Any]]:
        return self.batches.list()

    def get_batch(self, batch_id: str) -> dict[str, Any]:
        return self.batches.get(batch_id)

    def cancel_batch(self, batch_id: str) -> dict[str, Any]:
        return self.batches.cancel(batch_id)

    def retry_batch(self, batch_id: str) -> dict[str, Any]:
        return self.batches.retry(batch_id)

    def pause_batch(self, batch_id: str) -> dict[str, Any]:
        return self.batches.pause(batch_id)

    def resume_batch(self, batch_id: str) -> dict[str, Any]:
        return self.batches.resume(batch_id)

    def _candidate_reprocessing_summary(self, result: Mapping[str, Any], phase: str) -> dict[str, Any]:
        profile_id = str(result.get("profile_id") or "")
        default_row = self.db.query_one(
            """SELECT t.name FROM page_profiles p
               LEFT JOIN clip_templates t ON t.id=p.default_template_id
               WHERE p.id=?""",
            (profile_id,),
        ) or {}
        return {
            "phase": phase,
            "profile_id": profile_id,
            "profile_name": str(result.get("profile_name") or ""),
            "default_template_name": str(default_row.get("name") or "Page default"),
            "sources": [
                {
                    "source_id": str(item.get("source_id") or ""),
                    "filename": str(item.get("filename") or ""),
                    "proposed_count": int(item.get("proposed_count") or 0),
                    "new_count": int(item.get("new_count") or 0),
                    "existing_count": int(item.get("existing_count") or 0),
                }
                for item in list(result.get("sources") or [])
            ],
            "proposed_count": int(result.get("proposed_count") or 0),
            "new_count": int(result.get("new_count") or 0),
            "existing_count": int(result.get("existing_count") or 0),
            "transcript_reused": True,
            "local_only": True,
            "preserves": [
                "existing_candidates", "timelines", "review_decisions", "exports",
                "processing_jobs", "templates", "page_default",
            ],
        }

    def _preview_agent_candidate_reprocessing(
        self, command: str, source_ids: list[str], profile_id: str,
    ) -> dict[str, Any]:
        if not source_ids:
            profile = self.db.query_one("SELECT name FROM page_profiles WHERE id=?", (profile_id,))
            if not profile:
                raise OperationError("profile not found")
            return {
                "message": "Select one or more authorised sources with saved transcripts, then send the reprocessing request again.",
                "job_preview": {
                    "goal": command,
                    "profile": profile["name"],
                    "sources": [],
                    "expected_videos": 0,
                    "processing": "Reuse saved local transcripts; no transcription or API spend",
                    "output": "New target-page suggestions waiting for human review",
                    "ambiguity": "No authorised local sources were selected",
                },
                "requires_confirmation": True,
            }
        reviewed = self.candidate_service.preview_reprocessing(source_ids, profile_id)
        summary = self._candidate_reprocessing_summary(reviewed, "preview")
        if not reviewed["new_count"]:
            return {
                "message": (
                    f"The selected source{'s' if len(reviewed['sources']) != 1 else ''} already contain all "
                    f"{reviewed['proposed_count']} matching {reviewed['profile_name']} suggestions. I changed nothing."
                ),
                "candidate_reprocessing": summary,
                "requires_confirmation": False,
            }
        job_preview = {
            "goal": command,
            "profile": reviewed["profile_name"],
            "sources": [item["filename"] for item in reviewed["sources"]],
            "expected_videos": len(reviewed["sources"]),
            "estimated_storage": "No new proxy, audio, transcript, or render storage",
            "processing": "Reuse saved local transcripts and deterministic page ranking",
            "output": f"{reviewed['new_count']} new suggestions waiting for human review",
            "ambiguity": None,
        }
        plan_id = f"plan-{uuid4().hex}"
        self.db.execute(
            "INSERT INTO agent_plans(id,request_text,action,profile_id,payload_json,preview_json) VALUES (?,?,?,?,?,?)",
            (plan_id, command, "reprocess_candidates", profile_id, canonical_json(reviewed), canonical_json(job_preview)),
        )
        return {
            "plan_id": plan_id,
            "message": "Review this transcript-reuse candidate reprocessing plan. Nothing has changed yet.",
            "job_preview": job_preview,
            "candidate_reprocessing": summary,
            "requires_confirmation": True,
        }

    def _confirm_agent_candidate_reprocessing(self, plan: Mapping[str, Any]) -> dict[str, Any]:
        if plan.get("status") != "preview":
            raise OperationError("only a preview plan can be confirmed")
        plan_id = str(plan.get("id") or "")
        if self.db.execute(
            "UPDATE agent_plans SET status='confirmed', confirmed_at=CURRENT_TIMESTAMP, updated_at=CURRENT_TIMESTAMP WHERE id=? AND status='preview'",
            (plan_id,),
        ) != 1:
            raise OperationError("only a preview plan can be confirmed")
        try:
            result = self.candidate_service.apply_reprocessing(plan.get("payload") or {})
        except CandidateError as exc:
            self.db.execute(
                "UPDATE agent_plans SET status='preview', confirmed_at=NULL, updated_at=CURRENT_TIMESTAMP WHERE id=? AND status='confirmed'",
                (plan_id,),
            )
            raise OperationError(str(exc)) from exc
        except Exception as exc:
            self.db.execute("UPDATE agent_plans SET status='failed', updated_at=CURRENT_TIMESTAMP WHERE id=?", (plan_id,))
            raise OperationError(f"candidate reprocessing could not be applied: {exc}") from exc
        self.db.execute("UPDATE agent_plans SET status='executed', updated_at=CURRENT_TIMESTAMP WHERE id=?", (plan_id,))
        summary = self._candidate_reprocessing_summary(result, "applied")
        return {
            "plan": self.batches.get_agent_plan(plan_id),
            "message": (
                f"Created {result['new_count']} new {result['profile_name']} suggestion"
                f"{'s' if result['new_count'] != 1 else ''} from saved transcripts. Existing work was unchanged."
            ),
            "candidate_reprocessing": summary,
            "requires_confirmation": False,
        }

    def list_pending_agent_plans(self, profile_id: str, limit: int = 10) -> list[dict[str, Any]]:
        """Recover recent, page-scoped previews without executing or changing them."""
        profile_id = str(profile_id or "").strip()
        if not profile_id or not self.db.query_one("SELECT id FROM page_profiles WHERE id=?", (profile_id,)):
            raise OperationError("profile not found")
        rows = self.db.query_all(
            """SELECT id,request_text,action,profile_id,payload_json,preview_json,created_at
               FROM agent_plans
               WHERE status='preview' AND profile_id=?
                 AND created_at >= datetime('now','-24 hours')
               ORDER BY created_at DESC, id DESC
               LIMIT ?""",
            (profile_id, max(1, min(int(limit), 10))),
        )
        preview_keys = {
            "process_sources": "job_preview",
            "adjust_clip_timing": "clip_adjustment",
            "apply_crop_suggestion": "crop_suggestion",
            "apply_dead_air_suggestion": "dead_air_suggestion",
            "apply_reaction_tail_suggestion": "reaction_tail_suggestion",
            "apply_setup_suggestion": "setup_suggestion",
            "apply_hook_suggestion": "hook_suggestion",
            "set_default_template": "template_default_change",
            "update_template_settings": "template_update",
            "create_template_from_clip": "template_capture",
            "apply_template_rollout": "template_rollout",
        }
        recovered: list[dict[str, Any]] = []
        for row in reversed(rows):
            try:
                preview = json.loads(row["preview_json"] or "{}")
                payload = json.loads(row["payload_json"] or "{}")
            except (TypeError, json.JSONDecodeError):
                continue
            if not isinstance(preview, Mapping) or not isinstance(payload, Mapping):
                continue
            action = str(row["action"])
            item: dict[str, Any] = {
                "plan_id": row["id"],
                "message": f"Recovered your recent plan: {str(row['request_text'])[:180]}",
                "request_text": row["request_text"],
                "created_at": row["created_at"],
                "recovered": True,
                "requires_confirmation": True,
            }
            if action == "reprocess_candidates":
                item["job_preview"] = dict(preview)
                item["candidate_reprocessing"] = self._candidate_reprocessing_summary(payload, "preview")
            else:
                response_key = preview_keys.get(action)
                if not response_key:
                    continue
                item[response_key] = dict(preview)
            recovered.append(item)
        return recovered

    def dismiss_agent_plan(self, plan_id: str) -> dict[str, Any]:
        """Cancel an unconfirmed preview. No planned operation is executed."""
        plan_id = str(plan_id or "").strip()
        if self.db.execute(
            "UPDATE agent_plans SET status='cancelled', updated_at=CURRENT_TIMESTAMP WHERE id=? AND status='preview'",
            (plan_id,),
        ) != 1:
            row = self.db.query_one("SELECT status FROM agent_plans WHERE id=?", (plan_id,))
            if not row:
                raise OperationError("agent plan not found")
            raise OperationError("only a preview plan can be dismissed")
        return {"plan_id": plan_id, "status": "cancelled", "dismissed": True}

    def confirm_agent_plan(self, plan_id: str) -> dict[str, Any]:
        plan = self.batches.get_agent_plan(plan_id)
        if plan["action"] == "process_sources":
            return self.batches.confirm_agent_plan(plan_id)
        if plan["action"] == "reprocess_candidates":
            return self._confirm_agent_candidate_reprocessing(plan)
        if plan["action"] == "adjust_clip_timing":
            return self._confirm_agent_clip_adjustment(plan)
        if plan["action"] == "apply_crop_suggestion":
            return self._confirm_candidate_crop_suggestion(plan)
        if plan["action"] == "apply_dead_air_suggestion":
            return self._confirm_candidate_dead_air_suggestion(plan)
        if plan["action"] == "apply_reaction_tail_suggestion":
            return self._confirm_candidate_reaction_tail_suggestion(plan)
        if plan["action"] == "apply_setup_suggestion":
            return self._confirm_candidate_setup_suggestion(plan)
        if plan["action"] == "apply_hook_suggestion":
            return self._confirm_candidate_hook_suggestion(plan)
        if plan["action"] == "set_default_template":
            return self._confirm_agent_default_template(plan)
        if plan["action"] == "update_template_settings":
            return self._confirm_agent_template_update(plan)
        if plan["action"] == "create_template_from_clip":
            return self._confirm_agent_clip_style_capture(plan)
        if plan["action"] != "apply_template_rollout":
            raise OperationError("agent plan action is not supported")
        if plan["status"] != "preview":
            raise OperationError("only a preview plan can be confirmed")
        payload = plan["payload"]
        reviewed_template_hash = str(payload.get("template_hash") or "")
        if reviewed_template_hash:
            try:
                current_template = self.template_service.get(str(payload.get("template_id", "")))
            except TemplateError as exc:
                raise OperationError("the reviewed template no longer exists; create a new preview") from exc
            if self._agent_template_hash(current_template) != reviewed_template_hash:
                raise OperationError("the saved template changed after this preview; review the template rollout again")
        if self.db.execute(
            "UPDATE agent_plans SET status='confirmed', confirmed_at=CURRENT_TIMESTAMP, updated_at=CURRENT_TIMESTAMP WHERE id=? AND status='preview'",
            (plan_id,),
        ) != 1:
            raise OperationError("only a preview plan can be confirmed")
        try:
            result = self.apply_template_rollout(
                str(payload.get("template_id", "")),
                list(payload.get("statuses") or []),
                actor="agent",
                candidate_ids=list(payload.get("candidate_ids") or []),
            )
            result.update({
                "scope": str(payload.get("scope") or "page"),
                **({"candidate_id": str(payload["candidate_id"])} if payload.get("candidate_id") else {}),
                **({"candidate_title": str(payload["candidate_title"])} if payload.get("candidate_title") else {}),
            })
        except Exception as exc:
            self.db.execute("UPDATE agent_plans SET status='failed', updated_at=CURRENT_TIMESTAMP WHERE id=?", (plan_id,))
            raise OperationError(f"agent template rollout could not be applied: {exc}") from exc
        self.db.execute("UPDATE agent_plans SET status='executed', updated_at=CURRENT_TIMESTAMP WHERE id=?", (plan_id,))
        summary = self._agent_template_rollout_summary(result, phase="applied")
        return {
            "plan": self.batches.get_agent_plan(plan_id),
            "message": result["message"],
            "template_rollout": summary,
            "requires_confirmation": False,
        }

    def transcribe_voice_command(self, audio: bytes, content_type: str) -> dict[str, Any]:
        return self.voice.transcribe(audio, content_type)

    def list_candidates(
        self,
        status: Optional[str] = None,
        source_id: Optional[str] = None,
        profile_id: Optional[str] = None,
        template_id: Optional[str] = None,
        include_building: bool = False,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if not include_building:
            # Auto Clip works on hidden drafts; a clip only shows once the
            # deterministic pipeline has finished template + cameras for it.
            clauses.append("c.building = 0")
        if status:
            clauses.append("c.status = ?")
            params.append(status)
        if source_id:
            clauses.append("c.source_id = ?")
            params.append(source_id)
        if profile_id:
            clauses.append("c.profile_id = ?")
            params.append(profile_id)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        rows = self.db.query_all(
            f"""SELECT c.*, c.rowid AS _creation_order, s.filename AS _source_name, r.signatures AS _attention,
                       t.id AS _timeline_id, t.current_revision AS _timeline_revision
                FROM clip_candidates c
                LEFT JOIN sources s ON s.id=c.source_id
                LEFT JOIN edit_timelines t ON t.candidate_id=c.id
                LEFT JOIN (SELECT candidate_id, json_group_object(scene_id, signature) AS signatures
                           FROM portrait_reviews WHERE status='attention' GROUP BY candidate_id) r ON r.candidate_id=c.id
                {where} ORDER BY CASE c.status WHEN 'reviewing' THEN 0 WHEN 'new' THEN 1 ELSE 2 END,
                c.overall_score DESC, c.created_at""",
            tuple(params),
        )
        # A card only needs the template and a summary of its cuts. Reading
        # with SQLite beats parsing each timeline in Python, but it still had
        # SQLite scan every saved timeline (58 MB) on every poll. A timeline
        # only changes with a new revision, so remember the answer per revision
        # and ask only about timelines saved since the last poll.
        with self._cache_lock:
            unknown = [row["id"] for row in rows if row["_timeline_id"] is not None
                       and self._timeline_card_cache.get(row["id"], (None,))[0] != row["_timeline_revision"]]
        for offset in range(0, len(unknown), 400):
            chunk = unknown[offset:offset + 400]
            fetched = self.db.query_all(
                f"""SELECT t.candidate_id, t.current_revision,
                           CASE WHEN json_valid(t.data_json) THEN COALESCE(json_type(t.data_json, '$.template_id'), 'missing')
                                ELSE 'unreadable' END AS template_type,
                           CASE WHEN json_valid(t.data_json) THEN json_extract(t.data_json, '$.template_id') END AS template_id,
                           CASE WHEN json_valid(t.data_json) THEN CASE WHEN json_type(t.data_json, '$.cuts')='array'
                                THEN json_extract(t.data_json, '$.cuts') END END AS cuts_json
                    FROM edit_timelines t WHERE t.candidate_id IN ({','.join('?' for _ in chunk)})""",
                tuple(chunk),
            )
            with self._cache_lock:
                if len(self._timeline_card_cache) >= 4000:
                    self._timeline_card_cache.clear()
                for item in fetched:
                    self._timeline_card_cache[item["candidate_id"]] = (
                        item["current_revision"], item["template_type"], item["template_id"],
                        cut_summary(json.loads(item["cuts_json"])) if item["cuts_json"] else (0, 0.0))
        with self._cache_lock:
            card_snapshot = {row["id"]: self._timeline_card_cache.get(row["id"]) for row in rows if row["_timeline_id"] is not None}
        for row in rows:
            has_timeline = row.pop("_timeline_id") is not None
            revision = row["_timeline_revision"]
            cached = card_snapshot.get(row["id"]) if has_timeline else None
            if not has_timeline:
                row["_timeline_template_id"] = None
            elif cached and cached[0] == revision and cached[1] in {"text", "null", "missing"}:
                row["_timeline_template_id"] = cached[2]
                row["_cut_summary"] = cached[3]
            # Otherwise (an unusual value, or saved again mid-poll) the key is
            # left out and _candidate falls back to parsing that one timeline.
        template_names = {row["id"]: row["name"] for row in self.db.query_all("SELECT id,name FROM clip_templates")}
        candidates = [self._candidate(row, template_names) for row in rows]
        if template_id:
            candidates = [
                item for item in candidates
                if (not item.get("template_id") if template_id == "unassigned" else item.get("template_id") == template_id)
            ]
        flagged = self.portrait.flagged_candidates(rows)
        processing = self.clips_still_processing()
        for item in candidates:
            if item["id"] in flagged:
                item["framing_attention"] = True
            if str(item.get("id")) in processing:
                item["processing"] = processing[str(item["id"])]
        candidates = self._annotate_overlap_groups(candidates)
        references = self._prior_use_reference_rows({str(item.get("profile_id")) for item in candidates if item.get("profile_id")})
        for item in candidates:
            matches = self._prior_use_matches(item, references)
            item["prior_use_matches"] = matches[:3]
            item["prior_use_count"] = len(matches)
        return candidates

    def clips_still_processing(self) -> dict[str, str]:
        """Clips an AI is still working on, with what to tell the person waiting.

        A clip is in the library as soon as it is made, but a chat keeps
        editing it and a visual framing pass can run for minutes after that.
        The editor already refuses edits during the pass; this lets the clip
        list say so before anyone opens it. Almost always empty.
        """
        busy = {clip: "The AI is still editing this clip" for clip in clip_activity.busy(self.db.path)}
        try:
            rows = self.db.query_all(
                "SELECT candidate_id, payload_json FROM portrait_jobs WHERE kind='direct' AND status IN ('queued','running')")
        except Exception:  # noqa: BLE001 - a status hint must never break the clip list
            return busy
        if rows:
            from .codex_agent import editor_name

            for row in rows:
                try:
                    model = json.loads(row["payload_json"] or "{}").get("model")
                except (TypeError, ValueError):
                    model = None
                busy[str(row["candidate_id"])] = f"{editor_name(model)} is still framing this clip"
        return busy

    def compare_candidate_versions(
        self,
        candidate_id: str,
        from_revision: Optional[int] = None,
        to_revision: Optional[int] = None,
    ) -> dict[str, Any]:
        """Compare immutable timeline revisions without creating or changing state."""

        candidate = self.db.query_one(
            """SELECT c.id,c.title,c.profile_id,p.name AS profile_name
            FROM clip_candidates c JOIN page_profiles p ON p.id=c.profile_id WHERE c.id=?""",
            (candidate_id,),
        )
        if not candidate:
            raise OperationError("candidate not found")
        timeline = self.db.query_one("SELECT id,current_revision FROM edit_timelines WHERE candidate_id=?", (candidate_id,))
        if not timeline:
            return {
                "candidate_id": candidate_id,
                "candidate_title": candidate["title"],
                "profile_id": candidate["profile_id"],
                "profile_name": candidate["profile_name"],
                "revision_count": 0,
                "from_version": None,
                "to_version": None,
                "changes": [],
                "change_count": 0,
                "read_only": True,
                "message": "This clip has no saved timeline versions yet. I changed nothing.",
            }
        rows = self.db.query_all(
            """SELECT revision,data_json,author,reason,created_at FROM timeline_revisions
            WHERE timeline_id=? ORDER BY revision""",
            (timeline["id"],),
        )
        if not rows:
            raise OperationError("candidate timeline history is missing")
        by_revision = {int(row["revision"]): row for row in rows}
        first_revision = min(by_revision)
        latest_revision = max(by_revision)
        selected_from = int(from_revision if from_revision is not None else first_revision)
        selected_to = int(to_revision if to_revision is not None else latest_revision)
        if selected_from not in by_revision or selected_to not in by_revision:
            raise OperationError("requested timeline revision was not found")
        if selected_from > selected_to:
            raise OperationError("from revision must not be later than to revision")
        before_row = by_revision[selected_from]
        after_row = by_revision[selected_to]
        try:
            before = json.loads(before_row["data_json"])
            after = json.loads(after_row["data_json"])
        except (TypeError, json.JSONDecodeError) as exc:
            raise OperationError("saved timeline revision is invalid") from exc

        def version(row: Mapping[str, Any]) -> dict[str, Any]:
            return {
                "revision": int(row["revision"]),
                "author": row["author"],
                "reason": row["reason"],
                "created_at": row["created_at"],
            }

        def seconds(value: Any) -> str:
            return f"{float(value):.1f}s"

        def framing(value: Mapping[str, Any]) -> str:
            crop = value.get("crop", {}) if isinstance(value.get("crop"), Mapping) else {}
            return (
                f"{str(value.get('layout', 'center')).replace('_', ' ')} · "
                f"x {float(crop.get('x', .5)):.2f}, y {float(crop.get('y', .5)):.2f}, zoom {float(crop.get('zoom', 1)):.2f}×"
            )

        changes: list[dict[str, Any]] = []

        def add(kind: str, label: str, before_text: str, after_text: str, details: Optional[list[str]] = None) -> None:
            changes.append({
                "kind": kind,
                "label": label,
                "before": before_text,
                "after": after_text,
                "details": list(details or []),
            })

        before_start, before_end = float(before.get("clip_start", 0)), float(before.get("clip_end", 0))
        after_start, after_end = float(after.get("clip_start", 0)), float(after.get("clip_end", 0))
        if abs(before_start - after_start) >= .001 or abs(before_end - after_end) >= .001:
            add(
                "timing", "Timing",
                f"{seconds(before_start)}–{seconds(before_end)} · {seconds(before_end - before_start)}",
                f"{seconds(after_start)}–{seconds(after_end)} · {seconds(after_end - after_start)}",
                [f"Start {after_start - before_start:+.1f}s", f"End {after_end - before_end:+.1f}s"],
            )

        before_captions = before.get("captions", {}) if isinstance(before.get("captions"), Mapping) else {}
        after_captions = after.get("captions", {}) if isinstance(after.get("captions"), Mapping) else {}
        before_words = {str(word.get("id")): word for word in before_captions.get("words", []) if isinstance(word, Mapping)}
        after_words = {str(word.get("id")): word for word in after_captions.get("words", []) if isinstance(word, Mapping)}
        text_details: list[str] = []
        line_break_changes = 0
        for word_id in sorted(set(before_words) | set(after_words)):
            old_word, new_word = before_words.get(word_id), after_words.get(word_id)
            if old_word is None:
                text_details.append(f"Added “{new_word.get('text', '')}”")
                continue
            if new_word is None:
                text_details.append(f"Removed “{old_word.get('text', '')}”")
                continue
            if str(old_word.get("text", "")) != str(new_word.get("text", "")):
                text_details.append(f"“{old_word.get('text', '')}” → “{new_word.get('text', '')}”")
            if bool(old_word.get("lineBreakAfter")) != bool(new_word.get("lineBreakAfter")):
                line_break_changes += 1
        if text_details or line_break_changes:
            detail = text_details[:8]
            if len(text_details) > 8:
                detail.append(f"+{len(text_details) - 8} more caption text changes")
            if line_break_changes:
                detail.append(f"{line_break_changes} line break change{'s' if line_break_changes != 1 else ''}")
            add(
                "captions", "Caption text",
                f"{len(before_words)} timed words", f"{len(after_words)} timed words",
                detail,
            )
        if before_captions.get("style") != after_captions.get("style"):
            old_style = before_captions.get("style", {}) if isinstance(before_captions.get("style"), Mapping) else {}
            new_style = after_captions.get("style", {}) if isinstance(after_captions.get("style"), Mapping) else {}
            add(
                "caption_style", "Caption style",
                f"{old_style.get('fontFamily', 'Unknown')} · {old_style.get('animation', 'none')}",
                f"{new_style.get('fontFamily', 'Unknown')} · {new_style.get('animation', 'none')}",
            )

        if (
            before.get("layout") != after.get("layout")
            or before.get("crop") != after.get("crop")
            or before.get("crop_keyframes", []) != after.get("crop_keyframes", [])
            or before.get("camera_scenes", []) != after.get("camera_scenes", [])
        ):
            add(
                "framing", "Framing", framing(before), framing(after),
                [
                    f"Camera scenes {len(before.get('camera_scenes', []) or [])} → {len(after.get('camera_scenes', []) or [])}; "
                    f"legacy keyframes {len(before.get('crop_keyframes', []) or [])} → {len(after.get('crop_keyframes', []) or [])}"
                ],
            )
        if before.get("cuts", []) != after.get("cuts", []):
            add("cuts", "Manual cuts", str(len(before.get("cuts", []) or [])), str(len(after.get("cuts", []) or [])))
        if abs(float(before.get("volume", 1)) - float(after.get("volume", 1))) >= .001:
            add("audio", "Audio level", f"{float(before.get('volume', 1)):.2f}×", f"{float(after.get('volume', 1)):.2f}×")
        if before.get("audio_levels", []) != after.get("audio_levels", []):
            add("audio", "Part sound levels", str(len(before.get("audio_levels", []) or [])), str(len(after.get("audio_levels", []) or [])))
        if bool(before.get("keep_pauses", True)) != bool(after.get("keep_pauses", True)):
            add("pauses", "Pause preference", "Keep" if before.get("keep_pauses", True) else "Remove", "Keep" if after.get("keep_pauses", True) else "Remove")
        if before.get("output") != after.get("output"):
            old_output = before.get("output", {}) if isinstance(before.get("output"), Mapping) else {}
            new_output = after.get("output", {}) if isinstance(after.get("output"), Mapping) else {}
            add(
                "output", "Output format",
                f"{old_output.get('format', 'unknown')} · {old_output.get('fps', 30)} fps",
                f"{new_output.get('format', 'unknown')} · {new_output.get('fps', 30)} fps",
            )
        if before.get("export") != after.get("export"):
            old_export = before.get("export", {}) if isinstance(before.get("export"), Mapping) else {}
            new_export = after.get("export", {}) if isinstance(after.get("export"), Mapping) else {}
            add(
                "export", "Export defaults",
                f"Quality {old_export.get('quality', 19)} · {old_export.get('filenameTemplate', '{candidate}.mp4')}",
                f"Quality {new_export.get('quality', 19)} · {new_export.get('filenameTemplate', '{candidate}.mp4')}",
            )
        if before.get("template_id") != after.get("template_id"):
            template_ids = [value for value in (before.get("template_id"), after.get("template_id")) if value]
            template_rows = self.db.query_all(
                f"SELECT id,name FROM clip_templates WHERE id IN ({','.join('?' for _ in template_ids)})",
                tuple(template_ids),
            ) if template_ids else []
            names = {row["id"]: row["name"] for row in template_rows}
            before_template = before.get("template_id")
            after_template = after.get("template_id")
            add(
                "template", "Clip template",
                names.get(before_template, "No saved template" if not before_template else str(before_template)),
                names.get(after_template, "No saved template" if not after_template else str(after_template)),
            )

        return {
            "candidate_id": candidate_id,
            "candidate_title": candidate["title"],
            "profile_id": candidate["profile_id"],
            "profile_name": candidate["profile_name"],
            "revision_count": len(rows),
            "from_version": version(before_row),
            "to_version": version(after_row),
            "changes": changes,
            "change_count": len(changes),
            "read_only": True,
            "message": (
                f"Compared version {selected_from} with version {selected_to} for {candidate['title']}. "
                f"Found {len(changes)} change group{'s' if len(changes) != 1 else ''}. I changed nothing."
            ),
        }

    def candidate_review_history(self, candidate_id: str) -> dict[str, Any]:
        candidate = self.db.query_one(
            """SELECT c.id,c.title,c.status,c.profile_id,s.filename AS source_name,p.name AS profile_name
               FROM clip_candidates c
               JOIN sources s ON s.id=c.source_id
               JOIN page_profiles p ON p.id=c.profile_id
               WHERE c.id=?""",
            (candidate_id,),
        )
        if not candidate:
            raise OperationError("candidate not found")
        rows = self.db.query_all(
            """SELECT id,actor_type,decision,reason,time_spent_ms,created_at
               FROM review_decisions WHERE candidate_id=?
               ORDER BY created_at DESC,rowid DESC LIMIT 50""",
            (candidate_id,),
        )
        decisions = [
            {
                "id": row["id"],
                "actor": row["actor_type"],
                "decision": row["decision"],
                "reason": row["reason"],
                "time_spent_ms": row["time_spent_ms"],
                "created_at": row["created_at"],
            }
            for row in rows
        ]
        latest = decisions[0] if decisions else None
        if not latest:
            message = f"{candidate['title']} has no recorded review decision yet. I changed nothing."
        elif latest["decision"] == "rejected":
            reason = latest.get("reason") or "no rejection reason was recorded"
            owner = "You" if latest["actor"] == "human_ui" else "The recorded agent action"
            message = f"{owner} rejected {candidate['title']} because: {reason}. I changed nothing."
        elif latest["decision"] == "approved":
            owner = "Your" if latest["actor"] == "human_ui" else "The recorded"
            message = f"{owner} latest review decision approved {candidate['title']}. I changed nothing."
        else:
            message = f"The latest review decision returned {candidate['title']} to review. I changed nothing."
        return {
            "candidate_id": candidate["id"],
            "candidate_title": candidate["title"],
            "source_name": candidate["source_name"],
            "profile_id": candidate["profile_id"],
            "profile_name": candidate["profile_name"],
            "current_status": candidate["status"],
            "latest_decision": latest,
            "decisions": decisions,
            "decision_count": len(decisions),
            "read_only": True,
            "human_approval_required": True,
            "message": message,
        }

    def _saved_clip_script(self, source_id: str, timeline: dict[str, Any], words: list[dict[str, Any]]) -> list[dict[str, Any]]:
        captions = timeline.get("captions", {})
        if "scriptWords" in captions:
            return words  # The frontend reads this explicit polished snapshot.
        caption_ids = {w["id"] for w in captions.get("words", [])}
        if not caption_ids or caption_ids.intersection(w["id"] for w in words):
            return words
        # Source replacement must not make existing corrected captions look
        # deleted in the editor. Recover their original script by word identity,
        # without modifying the saved timeline or the new episode transcript.
        for archive in self.db.query_all("SELECT snapshot_json FROM transcript_history WHERE source_id=? ORDER BY rowid DESC LIMIT 20", (source_id,)):
            snapshot = json.loads(archive["snapshot_json"])
            original = snapshot.get("transcript_words", [])
            if not caption_ids.intersection(w["id"] for w in original):
                continue
            speakers = {s["id"]: s["label"] for s in self.db.query_all("SELECT id,label FROM speakers WHERE source_id=?", (source_id,))}
            return [{"id": w["id"], "text": w["text"], "start": ms_to_seconds(w["start_ms"]), "end": ms_to_seconds(w["end_ms"]), "confidence": w.get("confidence"), "speaker": speakers.get(w.get("speaker_id"))} for w in original]
        return words

    def get_candidate(self, candidate_id: str, *, preview_only: bool = False) -> dict[str, Any]:
        row = self.db.query_one("SELECT *, rowid AS _creation_order FROM clip_candidates WHERE id = ?", (candidate_id,))
        if not row:
            raise OperationError("candidate not found")
        source_row = self.media.read_source(row["source_id"])
        # Reviewing a short cut should not read/send the whole episode script or
        # create a timeline. The preview uses the saved clip's own caption track.
        transcript = None if preview_only else self.db.query_one(
            "SELECT id FROM transcripts WHERE source_id = ?", (row["source_id"],))
        words: list[dict[str, Any]] = []
        segments: list[dict[str, Any]] = []
        if transcript:
            words = [
                {
                    "id": item["id"],
                    "text": item["text"],
                    "start": ms_to_seconds(item["start_ms"]),
                    "end": ms_to_seconds(item["end_ms"]),
                    "confidence": item["confidence"],
                    "speaker": item["speaker"],
                }
                for item in self.db.query_all(
                    """SELECT w.*, s.label AS speaker FROM transcript_words w LEFT JOIN speakers s ON s.id=w.speaker_id
                    WHERE w.transcript_id=? ORDER BY w.ordinal""",
                    (transcript["id"],),
                )
            ]
            segments = [
                {
                    "id": item["id"],
                    "text": item["text"],
                    "start": ms_to_seconds(item["start_ms"]),
                    "end": ms_to_seconds(item["end_ms"]),
                    "speaker": item["speaker"],
                }
                for item in self.db.query_all(
                    """SELECT sg.*, sp.label AS speaker FROM transcript_segments sg LEFT JOIN speakers sp ON sp.id=sg.speaker_id
                    WHERE sg.transcript_id=? ORDER BY sg.ordinal""",
                    (transcript["id"],),
                )
            ]
        if preview_only:
            timeline, revision = self.timeline_service.for_preview(candidate_id, ms_to_seconds(source_row["duration_ms"]))
        else:
            timeline, revision = self.timeline_service.get_or_create(candidate_id)
            words = self._saved_clip_script(row["source_id"], timeline, words)
        history = [] if preview_only else self.db.query_all(
            """SELECT r.id, r.reason AS label, r.created_at FROM timeline_revisions r
            JOIN edit_timelines t ON t.id=r.timeline_id WHERE t.candidate_id=? ORDER BY r.revision DESC LIMIT 50""",
            (candidate_id,),
        )
        result = self._candidate({
            **row, "_timeline_template_id": timeline.get("template_id"), "_timeline_revision": revision,
            "_cut_summary": cut_summary(timeline.get("cuts")),
        })
        if preview_only:
            result["framing_points"] = self.portrait.review_points(candidate_id, timeline)
        montage_row = None if preview_only else self.montages.for_candidate(candidate_id)
        if montage_row and montage_row.get("status") == "completed":
            result["montage"] = {
                "id": montage_row["id"],
                "title": montage_row["title"],
                "job_id": montage_row.get("job_id"),
                "pieces": self.montages.describe_pieces(montage_row),
            }
        result.update(
            {
                "source": self._source(source_row, include_display_ratio=True),
                "media_url": self.media.playback_info(str(row["source_id"]))["media_url"],
                "waveform_url": f"/api/sources/{row['source_id']}/waveform",
                "source_duration": ms_to_seconds(source_row["duration_ms"]),
                "source_width": source_row["width"],
                "source_height": source_row["height"],
                "words": words,
                "segments": segments,
                "timeline": timeline,
                "timeline_revision": revision,
                "edit_history": history,
            }
        )
        return result

    def get_candidate_metadata(self, candidate_id: str) -> dict[str, Any]:
        row = self.db.query_one("SELECT *, rowid AS _creation_order FROM clip_candidates WHERE id = ?", (candidate_id,))
        if not row:
            raise OperationError("candidate not found")
        return self._candidate(row)

    def delete_candidate(self, candidate_id: str) -> dict[str, Any]:
        row = self.db.query_one("SELECT id, title, status FROM clip_candidates WHERE id = ?", (candidate_id,))
        if not row:
            raise OperationError("candidate not found")
        running_export = self.db.query_one(
            "SELECT id FROM exports WHERE candidate_id = ? AND status IN ('queued','rendering') LIMIT 1",
            (candidate_id,),
        )
        if running_export:
            raise OperationError("this clip has an export in progress; wait for it to finish before deleting")
        running_portrait = self.db.query_one(
            "SELECT id FROM portrait_jobs WHERE candidate_id = ? AND status IN ('queued','running') LIMIT 1",
            (candidate_id,),
        )
        if running_portrait:
            raise OperationError("this clip has a visual framing pass in progress; wait for it to finish before deleting")
        running_image = self.db.query_one(
            "SELECT id FROM image_maker_turns WHERE candidate_id = ? AND status IN ('queued','running') LIMIT 1",
            (candidate_id,),
        )
        if running_image:
            raise OperationError("this clip has an AI image generation in progress; wait for it to finish before deleting")
        running_clip_job = self.db.query_one(
            """SELECT id FROM processing_jobs
               WHERE kind IN ('finish_clip','polish_captions')
                 AND status IN ('queued','running')
                 AND json_valid(payload_json)
                 AND json_extract(payload_json, '$.candidate_id') = ?
               LIMIT 1""",
            (candidate_id,),
        )
        if running_clip_job:
            raise OperationError("this clip has a background job in progress; wait for it to finish before deleting")
        # Related timelines/revisions/keyframes/corrections cascade via FKs;
        # rendered files on disk are deliberately left untouched.
        self.db.execute("DELETE FROM clip_candidates WHERE id = ?", (candidate_id,))
        with self._cache_lock:
            self._shingle_cache.pop(candidate_id, None)
            self._shingle_cache.pop(("reference", candidate_id), None)
            self._timeline_card_cache.pop(candidate_id, None)
            for key in [k for k in self._legacy_export_style_cache if k[0] == candidate_id]:
                self._legacy_export_style_cache.pop(key, None)
        return {"deleted": True, "id": candidate_id, "title": row.get("title")}

    def save_timeline(
        self,
        candidate_id: str,
        timeline: Mapping[str, Any],
        actor: str = "human_ui",
        expected_revision: Optional[int] = None,
        reason: str = "Autosave",
        merge: bool = False,
    ) -> dict[str, Any]:
        if actor == "agent" and self.db.query_one(
            "SELECT id FROM portrait_jobs WHERE candidate_id=? AND kind='direct' AND status IN ('queued','running') LIMIT 1",
            (candidate_id,),
        ):
            # The visual worker uses its token-scoped portrait tools, not this
            # general chat write path. Keep the two passes from racing.
            raise OperationError("A visual pass is still framing this clip. Wait for get_visual_framing_status, then re-read the final timeline before another edit.")
        if actor == "agent":
            clip_activity.note(self.db.path, candidate_id)
        if merge:
            current, base_revision = self.timeline_service.get_or_create(candidate_id)
            if expected_revision is None:
                expected_revision = base_revision
            patch = dict(timeline)
            # A style-only edit is not a request to erase captions. Keep omitted
            # word tracks and style keys; explicit arrays (including []) replace.
            if isinstance(patch.get("captions"), Mapping):
                old = current.get("captions") or {}
                incoming = dict(patch["captions"])
                if isinstance(incoming.get("style"), Mapping):
                    incoming["style"] = {**(old.get("style") or {}), **incoming["style"]}
                patch["captions"] = {**old, **incoming}
            timeline = {**current, **patch}
        try:
            normalized, revision = self.timeline_service.save(
                candidate_id, timeline, actor, expected_revision, reason,
                allow_identical_stale=actor == "human_ui",
            )
        except RevisionConflict as exc:
            if actor == "human_ui" and exc.timeline is not None:
                # Back up a rejected browser edit without changing the saved
                # timeline. Even old open windows can be rescued without reload.
                payload = canonical_json({"candidate_id": candidate_id, "expected_revision": exc.expected_revision,
                                          "current_revision": exc.current_revision, "timeline": exc.timeline})
                digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
                folder = self.config.data_dir / "timeline-recovery"
                temporary = folder / f".{uuid4().hex}.tmp"
                try:
                    folder.mkdir(parents=True, exist_ok=True)
                    target = folder / f"{digest}.json"
                    if not target.exists():
                        temporary.write_text(payload, encoding="utf-8")
                        os.replace(temporary, target)
                    exc.recovery_saved = True
                except OSError:
                    pass  # Never overwrite or claim a backup if the disk fails.
                finally:
                    try:
                        temporary.unlink(missing_ok=True)
                    except OSError:
                        pass
            raise
        return {"timeline": normalized, "revision": revision}

    def list_timeline_revisions(self, candidate_id: str, limit: int = 30, *, before_revision: int | None = None,
                                hide_autosaves: bool = False) -> list[dict[str, Any]]:
        return self.timeline_service.list_revisions(candidate_id, limit, before_revision=before_revision,
                                                   hide_autosaves=hide_autosaves)

    def restore_timeline_revision(self, candidate_id: str, revision: int) -> dict[str, Any]:
        normalized, new_revision = self.timeline_service.restore_revision(candidate_id, revision)
        return {"timeline": normalized, "revision": new_revision}

    def review_candidate(
        self,
        candidate_id: str,
        status: str,
        actor: str = "human_ui",
        reason: Optional[str] = None,
        time_spent_ms: Optional[int] = None,
    ) -> dict[str, Any]:
        return self._candidate(self.timeline_service.set_review_status(candidate_id, status, actor, reason, time_spent_ms))

    def queue_draft_export(self, candidate_id: str, actor: str = "agent", quality: Optional[int] = None) -> dict[str, Any]:
        return self.queue_export(candidate_id, actor=actor, draft=True, quality=quality)

    def export_destinations(self) -> dict[str, Any]:
        return self.export_service.export_destinations()

    def queue_export(
        self,
        candidate_id: str,
        actor: str = "human_ui",
        draft: bool = False,
        quality: Optional[int] = None,
        destination: Optional[str] = None,
        variant: str = "edited",
        resolution: Optional[str] = None,
    ) -> dict[str, Any]:
        if variant not in {"edited", "original_16_9"}:
            raise ExportError("unknown export version")
        if resolution is not None and resolution not in {"720p", "1080p", "4k"}:
            raise ExportError("unknown export resolution")
        self.timeline_service.get_or_create(candidate_id)
        candidate = self.db.query_one("SELECT * FROM clip_candidates WHERE id = ?", (candidate_id,))
        if not candidate:
            raise ExportError("candidate not found")
        if actor == "agent" and not draft:
            raise ExportError("agents may queue draft exports only")
        if self.db.query_one("SELECT id FROM portrait_jobs WHERE candidate_id=? AND kind='direct' AND status IN ('queued','running') LIMIT 1", (candidate_id,)):
            raise ExportError("A visual pass is still framing this clip. Wait for the final scene save before exporting.")
        active = self.db.query_one(
            """SELECT e.* FROM exports e
            JOIN edit_timelines t ON t.candidate_id = e.candidate_id
            WHERE e.candidate_id = ? AND e.is_draft = ?
              AND e.status IN ('queued','rendering')
              AND e.timeline_revision = t.current_revision
              AND COALESCE(json_extract(e.settings_json, '$.variant'), 'edited') = ?
              AND COALESCE(json_extract(e.settings_json, '$.resolution'), '') = ?
              AND (? != 'original_16_9' OR json_type(e.settings_json, '$.original_picture_size') = 'array')
            ORDER BY e.created_at DESC LIMIT 1""",
            (candidate_id, int(draft), variant, resolution or "", variant),
        )
        selected_directory = self.export_service.resolve_export_destination(destination) if destination else None
        if active and (selected_directory is None or Path(active["output_path"]).parent.resolve() == selected_directory):
            return {"export": self._export(active), "job": self.get_job_status(active["job_id"])}
        record, job_id = self.export_service.create_export_record(
            candidate_id, actor, draft, {"quality": quality, "destination": destination, "variant": variant, "resolution": resolution},
        )
        self.jobs.submit_export(record["id"], job_id)
        return {"export": self._export(record), "job": self.get_job_status(job_id)}

    def list_exports(
        self,
        profile_id: Optional[str] = None,
        candidate_id: Optional[str] = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        bounded_limit = max(1, min(500, int(limit)))
        clauses: list[str] = []
        params: list[Any] = []
        if profile_id:
            if not self.db.query_one("SELECT id FROM page_profiles WHERE id=?", (profile_id,)):
                raise OperationError("profile not found")
            clauses.append("c.profile_id=?")
            params.append(profile_id)
        if candidate_id:
            clauses.append("e.candidate_id=?")
            params.append(candidate_id)
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = self.db.query_all(
            f"""SELECT e.* FROM exports e JOIN clip_candidates c ON c.id=e.candidate_id
                {where} ORDER BY e.created_at DESC,e.rowid DESC LIMIT ?""",
            (*params, bounded_limit),
        )
        if not rows:
            return []
        # The limit above bounds each IN list to at most 500 parameters. Fetch
        # live status and card labels once; immutable render provenance still
        # comes from the exact export snapshot/revision in _export.
        job_ids = list({row["job_id"] for row in rows if row.get("job_id")})
        candidate_ids = list({row["candidate_id"] for row in rows})
        jobs = {row["id"]: row for row in self.db.query_all(
            f"SELECT id,status,pause_requested,progress,stage FROM processing_jobs WHERE id IN ({','.join('?' for _ in job_ids)})",
            job_ids,
        )} if job_ids else {}
        candidates = {row["id"]: row for row in self.db.query_all(
            f"""SELECT c.id,c.title,c.source_id,c.profile_id,c.template_id,c.template_snapshot_json,
                       p.name AS profile_name,s.filename AS source_name
                FROM clip_candidates c JOIN page_profiles p ON p.id=c.profile_id
                JOIN sources s ON s.id=c.source_id
                WHERE c.id IN ({','.join('?' for _ in candidate_ids)})""",
            candidate_ids,
        )}
        return [self._export(row, jobs=jobs, candidates=candidates) for row in rows]

    def get_export_status(self, export_id: str) -> dict[str, Any]:
        row = self.db.query_one("SELECT * FROM exports WHERE id=?", (export_id,))
        if not row:
            raise OperationError("export not found")
        return self._export(row)

    # ------------------------------------------------------------ montages

    def _montage_relations(self, rows: list[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
        """Everything the montage cards need, loaded for all rows in a few queries."""

        def fetch(sql: str, ids: list[str]) -> dict[str, dict[str, Any]]:
            found: dict[str, dict[str, Any]] = {}
            for offset in range(0, len(ids), 500):
                chunk = ids[offset:offset + 500]
                for item in self.db.query_all(sql.format(ids=",".join("?" for _ in chunk)), chunk):
                    found[item["id"]] = item
            return found

        job_ids = list(dict.fromkeys(row["job_id"] for row in rows if row.get("job_id")))
        profile_ids = list(dict.fromkeys(row["profile_id"] for row in rows))
        clip_ids = list(dict.fromkeys(
            candidate_id for row in rows for candidate_id in self.montages.candidate_ids(row)
        ))
        candidate_ids = list(dict.fromkeys(
            [*clip_ids, *(row["candidate_id"] for row in rows if row.get("candidate_id"))]
        ))
        candidates = fetch(
            """SELECT c.id, c.title, c.source_id, s.filename
               FROM clip_candidates c LEFT JOIN sources s ON s.id = c.source_id
               WHERE c.id IN ({ids})""",
            candidate_ids,
        )
        return {
            "jobs": fetch("SELECT id,status,pause_requested,progress,stage FROM processing_jobs WHERE id IN ({ids})", job_ids),
            "profiles": fetch("SELECT id,name FROM page_profiles WHERE id IN ({ids})", profile_ids),
            "candidates": candidates,
            "durations": self.montages.clip_durations(clip_id for clip_id in clip_ids if clip_id in candidates),
        }

    def _montage(
        self, row: Mapping[str, Any], relations: Optional[Mapping[str, Mapping[str, Any]]] = None,
    ) -> dict[str, Any]:
        if relations is None:
            relations = self._montage_relations([row])
        status = "running" if row["status"] == "rendering" else str(row["status"])
        job = relations["jobs"].get(row["job_id"]) if row.get("job_id") else None
        if job and job.get("pause_requested") and job["status"] in {"queued", "running"}:
            status = "paused"
        profile = relations["profiles"].get(row["profile_id"]) or {}
        clips: list[dict[str, Any]] = []
        estimated = 0.0
        for candidate_id in self.montages.candidate_ids(row):
            candidate = relations["candidates"].get(candidate_id)
            duration = relations["durations"].get(candidate_id, 0.0) if candidate else 0.0
            estimated += duration
            clips.append({
                "candidate_id": candidate_id,
                "title": str(candidate["title"]) if candidate else "Missing clip",
                "source_id": candidate["source_id"] if candidate else None,
                "source_name": str(candidate["filename"]) if candidate and candidate.get("filename") else None,
                "duration": round(duration, 3),
                "missing": candidate is None,
            })
        duration_ms = row.get("duration_ms")
        montage_candidate = relations["candidates"].get(row["candidate_id"]) if row.get("candidate_id") else None
        return {
            "id": row["id"],
            "job_id": row.get("job_id"),
            "profile_id": row["profile_id"],
            "profile_name": profile.get("name"),
            "title": row["title"],
            "type": "montage",
            "source_id": row.get("source_id"),
            "candidate_id": montage_candidate["id"] if montage_candidate else None,
            "candidate_title": montage_candidate["title"] if montage_candidate else None,
            "status": status,
            "progress": 1 if status == "completed" else (job["progress"] if job else 0),
            "message": job["stage"] if job else row["status"],
            "error": row.get("error"),
            "output_path": row["output_path"],
            "duration": round(int(duration_ms) / 1000.0, 3) if duration_ms else round(estimated, 3),
            "estimated_duration": round(estimated, 3),
            "clip_count": len(clips),
            "clips": clips,
            "created_by": row.get("created_by"),
            "created_at": row["created_at"],
            "completed_at": row.get("completed_at"),
        }

    def create_montage(
        self,
        profile_id: str,
        title: str,
        candidate_ids: list[str],
        actor: str = "human_ui",
        auto_direct: bool = True,
    ) -> dict[str, Any]:
        for candidate_id in candidate_ids:
            # Make sure every clip has a saved timeline before it is queued so
            # the estimate and the render agree on each clip's length.
            if self.db.query_one("SELECT id FROM clip_candidates WHERE id = ?", (candidate_id,)):
                self.timeline_service.get_or_create(candidate_id)
        row, job_id = self.montages.create(profile_id, title, candidate_ids, actor=actor, auto_direct=auto_direct)
        self.jobs.submit_job(job_id)
        return self._montage(self.montages.get(row["id"]))

    def list_montages(self, profile_id: Optional[str] = None, limit: int = 100) -> list[dict[str, Any]]:
        if profile_id and not self.db.query_one("SELECT id FROM page_profiles WHERE id=?", (profile_id,)):
            raise OperationError("profile not found")
        rows = self.montages.list(profile_id, limit)
        relations = self._montage_relations(rows)
        return [self._montage(row, relations) for row in rows]

    def get_montage(self, montage_id: str) -> dict[str, Any]:
        return self._montage(self.montages.get(montage_id))

    def rerender_montage(self, montage_id: str) -> dict[str, Any]:
        row, job_id = self.montages.requeue(montage_id)
        self.jobs.submit_job(job_id)
        return self._montage(self.montages.get(row["id"]))

    def delete_montage(self, montage_id: str) -> None:
        self.montages.delete(montage_id)

    def montage_piece_context(self, montage_id: str, piece_index: int, before_s: float, after_s: float) -> dict[str, Any]:
        return self.montages.piece_context(montage_id, piece_index, before_s, after_s)

    def extend_montage_piece(self, montage_id: str, piece_index: int, before_s: float, after_s: float) -> dict[str, Any]:
        row, job_id = self.montages.queue_extend(montage_id, piece_index, before_s, after_s)
        self.jobs.submit_job(job_id)
        return {"montage": self._montage(self.montages.get(row["id"])), "job": self.get_job_status(job_id)}

    def open_montage(self, montage_id: str) -> None:
        row = self.montages.get(montage_id)
        path = Path(row["output_path"])
        if row["status"] != "completed" or not path.is_file():
            raise OperationError("the montage has not finished building yet")
        self._open(path)

    def open_montage_folder(self, montage_id: str) -> None:
        row = self.montages.get(montage_id)
        folder = Path(row["output_path"]).parent
        folder.mkdir(parents=True, exist_ok=True)
        self._open(folder)

    def export_status_for_context(
        self, profile_id: str, candidate_id: Optional[str] = None, limit: int = 10,
    ) -> dict[str, Any]:
        profile = self.db.query_one("SELECT id,name FROM page_profiles WHERE id=?", (profile_id,))
        if not profile:
            raise OperationError("profile not found")
        if candidate_id:
            candidate = self.db.query_one("SELECT profile_id FROM clip_candidates WHERE id=?", (candidate_id,))
            if not candidate or candidate["profile_id"] != profile_id:
                raise OperationError("candidate is not available in the selected page profile")
        exports = self.list_exports(profile_id, candidate_id, limit)
        return {
            "profile_id": profile_id,
            "profile_name": profile["name"],
            "candidate_id": candidate_id,
            "exports": exports,
            "count": len(exports),
            "read_only": True,
            "message": (
                f"Found {len(exports)} export{'s' if len(exports) != 1 else ''}"
                f"{' for this clip' if candidate_id else ' on this page'}. I changed nothing."
            ),
        }

    def candidate_export_readiness(self, candidate_id: str) -> dict[str, Any]:
        """Explain export prerequisites without creating a timeline or export.

        This deliberately performs only cheap, read-only checks. The export worker
        still verifies the original's full SHA-256 immediately before FFmpeg runs.
        """

        candidate = self.db.query_one("SELECT * FROM clip_candidates WHERE id=?", (candidate_id,))
        if not candidate:
            raise OperationError("candidate not found")
        source = self.db.query_one("SELECT * FROM sources WHERE id=?", (candidate["source_id"],))
        profile = self.db.query_one("SELECT id,name FROM page_profiles WHERE id=?", (candidate["profile_id"],))
        if not source or not profile:
            raise OperationError("candidate source or page profile is missing")

        checks: list[dict[str, str]] = []

        def add(key: str, label: str, status: str, detail: str) -> None:
            checks.append({"key": key, "label": label, "status": status, "detail": detail})

        source_path = Path(str(source["original_path"]))
        if not source_path.is_file():
            add("source", "Original video", "blocked", "Original file is missing. Reconnect it from Project details before exporting.")
        else:
            try:
                stat = source_path.stat()
                metadata = json.loads(source.get("metadata_json") or "{}")
                imported_mtime = int(metadata.get("source_safety", {}).get("after", {}).get("modified_ns", 0))
                if stat.st_size != int(source["size_bytes"]):
                    add("source", "Original video", "blocked", "File size changed since import; Clipzzz will not render from it.")
                elif imported_mtime and stat.st_mtime_ns != imported_mtime:
                    add("source", "Original video", "blocked", "Modified time changed since import; reconnect or restore the authorised original.")
                else:
                    add("source", "Original video", "ready", "Present and its quick fingerprint matches. Full SHA-256 is rechecked before rendering.")
            except (OSError, TypeError, ValueError, json.JSONDecodeError):
                add("source", "Original video", "blocked", "The original could not be checked safely.")

        timeline_row = self.db.query_one(
            "SELECT data_json,current_revision FROM edit_timelines WHERE candidate_id=?", (candidate_id,),
        )
        timeline: Optional[dict[str, Any]] = None
        try:
            raw_timeline = json.loads(timeline_row["data_json"]) if timeline_row else self.timeline_service.default_timeline(candidate_id)
            timeline = validate_timeline(raw_timeline, ms_to_seconds(int(source["duration_ms"])))
            if timeline_row:
                add("timeline", "Saved clip", "ready", f"Timeline revision {int(timeline_row['current_revision'])} is valid and will be frozen into the export.")
            else:
                add("timeline", "Saved clip", "attention", "This unopened clip has no saved timeline yet; its frozen candidate style can create one without changing the original.")
        except (TimelineError, ValidationError, TypeError, ValueError, json.JSONDecodeError) as exc:
            add("timeline", "Saved clip", "blocked", f"The clip timeline is invalid: {exc}")

        if timeline:
            output = timeline["output"]
            export = timeline["export"]
            add(
                "output", "Output contract", "ready",
                f"{int(output['width'])}×{int(output['height'])} · {int(output['fps'])} fps · H.264/AAC · CRF {int(export['quality'])}",
            )
            caption_words = len(timeline.get("captions", {}).get("words", []))
            add(
                "captions", "Timed captions", "ready" if caption_words else "attention",
                f"{caption_words} timed word{'s' if caption_words != 1 else ''} will be burned in."
                if caption_words else "No timed caption words are present; the video can render, but it will have no burned-in speech captions.",
            )
            template_id = str(timeline.get("template_id") or "").strip()
            if template_id:
                template = self.db.query_one("SELECT id,name FROM clip_templates WHERE id=?", (template_id,))
                if template:
                    try:
                        evidence = self.template_verification.current_status(template_id)
                    except (TemplateError, OSError, ValueError):
                        evidence = None
                    add(
                        "template", "Reusable style render", "ready" if evidence else "attention",
                        f"{template['name']} has current real FFmpeg render evidence."
                        if evidence else f"{template['name']} has no current real-render check. Export remains available, but testing the style first is safer.",
                    )
                else:
                    add("template", "Reusable style render", "attention", "The saved template reference is no longer available; the timeline's frozen presentation settings remain intact.")
            else:
                add("template", "Reusable style render", "attention", "This legacy clip has frozen render settings but no reusable template identity.")

        ffmpeg_path = Path(str(self.config.ffmpeg_path))
        ffmpeg_available = ffmpeg_path.is_file() or shutil.which(str(self.config.ffmpeg_path)) is not None
        add(
            "renderer", "Local renderer", "ready" if ffmpeg_available else "blocked",
            "FFmpeg is available locally; no cloud render is required."
            if ffmpeg_available else "FFmpeg is unavailable, so Clipzzz cannot render this clip.",
        )

        add(
            "export", "Final export", "ready",
            "You can export this saved clip directly from the editor. No approval step is required.",
        )
        blocked = [check for check in checks if check["status"] == "blocked"]
        attention = [check for check in checks if check["status"] == "attention"]
        draft_ready = not blocked
        final_ready = draft_ready
        message = (
            f"Export is blocked by {len(blocked)} prerequisite{'s' if len(blocked) != 1 else ''}. I changed nothing."
            if blocked else
            "This clip is ready for final local export. I changed nothing."
        )
        return {
            "candidate_id": candidate_id,
            "candidate_title": candidate["title"],
            "profile_id": profile["id"],
            "profile_name": profile["name"],
            "candidate_status": candidate["status"],
            "draft_ready": draft_ready,
            "final_ready": final_ready,
            "blocked_count": len(blocked),
            "attention_count": len(attention),
            "checks": checks,
            "read_only": True,
            "message": message,
        }

    def preview_approved_exports(
        self, profile_id: str, template_id: Optional[str] = None,
    ) -> dict[str, Any]:
        """Preview final exports for human-approved clips without writing anything.

        The returned fingerprint freezes the complete page/style scope, current
        timeline revisions, readiness evidence, and current final-export state.
        Confirmation recomputes it so a late approval or edit can never be pulled
        into an already-reviewed batch silently.
        """

        profile = self.db.query_one("SELECT id,name FROM page_profiles WHERE id=?", (profile_id,))
        if not profile:
            raise OperationError("page profile not found")
        selected_template = None
        if template_id:
            selected_template = self.db.query_one(
                "SELECT id,name,archived_at FROM clip_templates WHERE id=? AND profile_id=?",
                (template_id, profile_id),
            )
            if not selected_template:
                raise OperationError("clip template is not available in the selected page profile")

        rows = self.db.query_all(
            """SELECT c.*,s.filename AS source_filename,t.data_json,t.current_revision
               FROM clip_candidates c
               JOIN sources s ON s.id=c.source_id
               LEFT JOIN edit_timelines t ON t.candidate_id=c.id
               WHERE c.profile_id=? AND c.status='approved'
               ORDER BY c.created_at,c.id""",
            (profile_id,),
        )
        template_names = {
            t["id"]: str(t.get("name") or "").strip() or None
            for t in self.db.query_all("SELECT id, name FROM clip_templates")
        } if rows else {}
        exports_by_key: dict[tuple[str, int], dict[str, Any]] = {}
        if rows:
            cand_ids = [r["id"] for r in rows]
            placeholders = ",".join("?" for _ in cand_ids)
            for exp in self.db.query_all(
                f"""SELECT id, candidate_id, timeline_revision, status
                    FROM exports
                    WHERE candidate_id IN ({placeholders}) AND is_draft=0 AND timeline_revision IS NOT NULL
                    ORDER BY CASE
                      WHEN status IN ('queued','rendering') THEN 0
                      WHEN status='completed' THEN 1
                      ELSE 2
                    END, created_at DESC, rowid DESC""",
                tuple(cand_ids),
            ):
                key = (str(exp["candidate_id"]), int(exp["timeline_revision"]))
                if key not in exports_by_key:
                    exports_by_key[key] = exp
        items: list[dict[str, Any]] = []
        for row in rows:
            timeline: Optional[dict[str, Any]] = None
            timeline_revision = int(row["current_revision"]) if row.get("current_revision") is not None else None
            timeline_hash = None
            try:
                if row.get("data_json"):
                    timeline = json.loads(row["data_json"])
                    timeline_hash = hashlib.sha256(canonical_json(timeline).encode("utf-8")).hexdigest()
            except (TypeError, ValueError, json.JSONDecodeError):
                timeline = None

            effective_template_id = str((timeline or {}).get("template_id") or row.get("template_id") or "").strip() or None
            if template_id and effective_template_id != template_id:
                continue

            template_name = None
            try:
                snapshot = json.loads(row.get("template_snapshot_json") or "null")
            except (TypeError, json.JSONDecodeError):
                snapshot = None
            if (
                effective_template_id
                and isinstance(snapshot, Mapping)
                and str(snapshot.get("id") or "") == effective_template_id
            ):
                template_name = str(snapshot.get("name") or "").strip() or None
            if effective_template_id and not template_name:
                template_name = template_names.get(effective_template_id)

            readiness = self.candidate_export_readiness(row["id"])
            blocked_details = [
                str(check["detail"]) for check in readiness["checks"] if check["status"] == "blocked"
            ]
            attention_details = [
                str(check["detail"]) for check in readiness["checks"] if check["status"] == "attention"
            ]
            if timeline_revision is None:
                blocked_details.insert(0, "Open and save this approved clip once before using the batch exporter.")

            current_export = exports_by_key.get((str(row["id"]), timeline_revision)) if timeline_revision is not None else None
            export_status = str(current_export["status"]) if current_export else None
            if blocked_details:
                state = "blocked"
            elif export_status in {"queued", "rendering"}:
                state = "queued"
            elif export_status == "completed":
                state = "exported"
            elif readiness["final_ready"]:
                state = "ready"
            else:
                state = "blocked"

            items.append({
                "candidate_id": row["id"],
                "candidate_title": row["title"],
                "source_name": row["source_filename"],
                "template_id": effective_template_id,
                "template_name": template_name or "Saved clip style",
                "timeline_revision": timeline_revision,
                "timeline_fingerprint": timeline_hash,
                "state": state,
                "attention": attention_details,
                "blocked_reasons": blocked_details,
                "current_export_id": current_export["id"] if current_export else None,
                "current_export_status": export_status,
            })

        counts = {
            "approved": len(items),
            "ready": sum(item["state"] == "ready" for item in items),
            "already_queued": sum(item["state"] == "queued" for item in items),
            "already_exported": sum(item["state"] == "exported" for item in items),
            "blocked": sum(item["state"] == "blocked" for item in items),
            "attention": sum(bool(item["attention"]) for item in items),
        }
        fingerprint_payload = {
            "profile_id": profile_id,
            "template_id": template_id,
            "items": items,
        }
        fingerprint = hashlib.sha256(canonical_json(fingerprint_payload).encode("utf-8")).hexdigest()
        return {
            "profile_id": profile_id,
            "profile_name": profile["name"],
            "template_id": template_id,
            "template_name": selected_template["name"] if selected_template else None,
            "template_archived": bool(selected_template and selected_template.get("archived_at")),
            "counts": counts,
            "items": items,
            "fingerprint": fingerprint,
            "read_only": True,
            "requires_confirmation": counts["ready"] > 0,
            "message": (
                f"{counts['ready']} approved clip{'s are' if counts['ready'] != 1 else ' is'} ready for final local export. I changed nothing."
                if counts["ready"] else
                "No approved clips are waiting for final local export. I changed nothing."
            ),
        }

    def confirm_approved_exports(
        self, profile_id: str, fingerprint: str, template_id: Optional[str] = None,
    ) -> dict[str, Any]:
        """Queue only the exact approved clips shown in a matching human preview."""

        preview = self.preview_approved_exports(profile_id, template_id)
        if not fingerprint or fingerprint != preview["fingerprint"]:
            raise OperationError("approved export preview is stale; review the latest list before confirming")
        ready_items = [item for item in preview["items"] if item["state"] == "ready"]
        queued: list[dict[str, Any]] = []
        failures: list[dict[str, str]] = []
        for item in ready_items:
            try:
                result = self.queue_export(item["candidate_id"], actor="human_ui", draft=False)
                queued.append({
                    "candidate_id": item["candidate_id"],
                    "candidate_title": item["candidate_title"],
                    "export": result["export"],
                    "job": result["job"],
                })
            except (ExportError, OperationError) as exc:
                failures.append({
                    "candidate_id": item["candidate_id"],
                    "candidate_title": item["candidate_title"],
                    "error": str(exc),
                })
        return {
            "profile_id": profile_id,
            "template_id": template_id,
            "requested_count": len(ready_items),
            "queued_count": len(queued),
            "failed_count": len(failures),
            "queued": queued,
            "failures": failures,
            "publishing_enabled": False,
            "message": (
                f"Queued {len(queued)} final local export{'s' if len(queued) != 1 else ''}."
                if queued else "No final exports needed to be queued."
            ),
        }

    def open_export(self, export_id: str) -> None:
        row = self.db.query_one("SELECT * FROM exports WHERE id = ? AND status = 'completed'", (export_id,))
        if not row or not Path(row["output_path"]).is_file():
            raise OperationError("completed export not found")
        self._open(Path(row["output_path"]))

    def open_output_folder(self, export_id: Optional[str] = None) -> None:
        if export_id:
            row = self.db.query_one("SELECT * FROM exports WHERE id = ?", (export_id,))
            if not row:
                raise OperationError("export not found")
            folder = Path(row["output_path"]).parent
        else:
            folder = self.config.output_dir
        folder.mkdir(parents=True, exist_ok=True)
        self._open(folder)

    @staticmethod
    def _open(path: Path) -> None:
        if sys.platform == "win32":
            os.startfile(str(path))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(path)])
        else:
            subprocess.Popen(["xdg-open", str(path)])

    def interpret_agent_command(
        self,
        text: str,
        use_ollama: bool = False,
        source_ids: Optional[list[str]] = None,
        profile_id: str = "profile-comedy",
        candidate_id: Optional[str] = None,
        template_id: Optional[str] = None,
    ) -> dict[str, Any]:
        """Safe first-pass typed command interpreter; it only returns validated plans.

        Ollama availability is reported, but no free-form model output is executed.
        Human approval remains outside this tool surface.
        """

        command = " ".join(text.split()).strip()
        if not command:
            raise OperationError("command cannot be empty")
        lower = command.lower()
        template_subject = any(term in lower for term in ("template", "caption style", "caption theme", "clip style"))
        template_usage_request = template_subject and (
            any(term in lower for term in ("how many", "usage", "used", "in use", "reference", "depend"))
            or ("which" in lower and any(term in lower for term in ("style", "template")))
        )
        template_comparison_request = template_subject and any(term in lower for term in (
            "compare", "comparison", "difference", "different", "versus", " vs ",
        ))
        template_history_request = template_subject and any(term in lower for term in (
            "history", "versions", "revisions", "previous version", "saved version",
        ))
        template_verification_request = template_subject and (
            "verify" in lower
            or ("render" in lower and any(term in lower for term in ("test", "check")))
        )
        capture_template_request = (
            any(term in lower for term in ("save", "capture", "create"))
            and any(term in lower for term in ("this clip", "current clip", "open clip", "clip's style", "clip style"))
            and any(term in lower for term in ("template", "style"))
        )
        template_settings_request = bool(re.search(
            r"\b(?:customi[sz]e|edit|change|update|set|make)\s+(?:the\s+)?(?:selected|current|this)\s+template\b",
            lower,
        )) and not any(term in lower for term in ("default", "future clips", "new clips", "new clip"))
        default_template_request = (
            template_subject
            and any(term in lower for term in ("default", "future clips", "new clips", "new clip"))
            and any(term in lower for term in ("make", "set", "use", "change", "switch"))
        )
        template_request = (
            template_subject
            and any(term in lower for term in ("apply", "change", "switch", "update", "use"))
        )
        timing_request = any(self._agent_clip_timing_flags(lower))
        crop_request = any(term in lower for term in (
            "suggest crop", "suggest framing", "automatic crop", "auto crop", "auto-crop",
            "face-aware crop", "face aware crop", "face-aware framing", "face aware framing",
            "face tracking", "track the face", "track faces", "reframe this clip",
            "frame this clip", "fix the framing", "follow the speaker",
        )) or bool(re.search(
            r"\b(?:suggest|recommend)\b.{0,48}\b(?:crop|framing)\b",
            lower,
        ))
        dead_air_request = any(term in lower for term in (
            "remove dead air", "remove the dead air", "cut dead air", "cut the dead air",
            "suggest dead-air", "suggest dead air", "auto-cut pauses", "auto cut pauses",
            "remove silent pauses", "cut silent pauses", "tighten the pauses",
        ))
        reaction_tail_request = any(term in lower for term in (
            "suggest reaction tail", "suggest a reaction tail", "suggest reaction ending",
            "suggest an audible reaction", "find the reaction tail", "find reaction after",
            "detect reaction tail", "end on reaction", "end on the reaction",
            "keep the audible reaction", "preserve the audible reaction",
        ))
        setup_suggestion_request = any(term in lower for term in (
            "suggest previous exchange", "suggest the previous exchange", "include previous exchange",
            "include the previous exchange", "suggest missing setup", "suggest setup before",
            "find setup before", "find the previous exchange", "add previous exchange",
        ))
        hook_suggestion_request = any(term in lower for term in (
            "start on hook", "start on the hook", "start this clip on a hook",
            "suggest hook opening", "suggest a hook opening", "find a stronger hook",
            "find stronger hook", "suggest stronger opening", "stronger opening hook",
        ))
        reprocess_request = (
            any(term in lower for term in ("reprocess", "re-process", "rerank", "re-rank", "rank again"))
            and any(term in lower for term in ("candidate", "clip", "source", "episode", "video", "transcript"))
        )
        review_decision_request = (
            any(term in lower for term in ("reject", "rejection", "review decision", "approval decision"))
            and any(term in lower for term in ("why", "reason", "history", "decision", "explain"))
        )
        prior_use_request = (
            any(term in lower for term in (
                "used this before", "used before", "already used", "duplicate clip", "duplicate content",
                "similar clip", "similar content", "made this clip before", "exported this before",
            ))
            or ("used" in lower and "before" in lower and any(term in lower for term in ("clip", "content", "material", "this")))
        )
        export_folder_request = (
            "open" in lower
            and any(term in lower for term in ("export folder", "output folder", "render folder"))
        )
        export_status_request = any(term in lower for term in (
            "export status", "render status", "where is my export", "where's my export",
            "show exports", "show my exports", "latest export", "export progress",
        ))
        export_readiness_request = any(term in lower for term in (
            "export readiness", "export preflight", "preflight this clip", "ready to export",
            "ready for export", "can this clip export", "can i export this clip",
            "check this clip before export", "check export prerequisites",
        ))
        system_readiness_request = any(term in lower for term in (
            "system readiness", "system check", "app check", "local setup check",
            "check local setup", "check clipzzz health", "is clipzzz ready",
            "run diagnostics", "run local diagnostics",
        ))
        explicit_proxy_only = (
            any(term in lower for term in ("proxy", "proxies"))
            and not any(term in lower for term in ("transcribe", "transcript", "make clips", "candidate", "rank", "analyse", "analyze"))
        )
        explicit_transcript_only = (
            any(term in lower for term in ("transcribe", "transcript"))
            and not any(term in lower for term in ("make clips", "create clips", "candidate", "rank", "analyse", "analyze"))
        )
        explicit_full_analysis = (
            any(term in lower for term in ("fully analyse", "fully analyze", "full analysis", "ranked clip suggestions"))
            and any(term in lower for term in ("source", "episode", "video", "clip"))
        )
        deterministic_processing_target = "proxy" if explicit_proxy_only else "transcript" if explicit_transcript_only else "candidates"
        selected_template_queue_request = bool(template_id) and any(term in lower for term in (
            "selected template", "this template", "selected style", "this style",
            "using the template", "using this template", "using this style",
        )) and any(term in lower for term in ("review", "queue", "show clips", "show candidates", "waiting"))
        if "approve" in lower and not template_request and not timing_request:
            return {
                "message": "Clips do not need approval. They stay in the library, and you can export any saved clip directly from the editor.",
                "requires_confirmation": False,
            }

        def review_queue() -> list[dict[str, Any]]:
            return self.list_candidates(
                profile_id=profile_id,
                template_id=template_id if selected_template_queue_request else None,
            )

        def review_queue_scope_message() -> str:
            if not selected_template_queue_request or not template_id:
                return ""
            try:
                selected = self.template_service.get(template_id, include_archived=True)
            except TemplateError:
                return " for the selected template"
            return f" using {selected['name']}"

        def review_passage_count(queue: list[dict[str, Any]]) -> int:
            return len({str(item.get("overlap_group_id") or item["id"]) for item in queue})

        def show_template_usage() -> dict[str, Any]:
            selected_scope = template_id if template_id and any(term in lower for term in (
                "selected template", "this template", "current template", "how many clips use",
                "how many clips are using", "usage for",
            )) else None
            usage = self.get_clip_template_usage(profile_id, selected_scope)
            in_use = [item for item in usage["templates"] if item["effective_clip_count"] > 0]
            if selected_scope:
                item = usage["templates"][0]
                message = (
                    f"{item['effective_clip_count']} clip{'s' if item['effective_clip_count'] != 1 else ''} currently reference {item['name']}: "
                    f"{item['saved_timeline_count']} saved timeline{'s' if item['saved_timeline_count'] != 1 else ''} and "
                    f"{item['assigned_only_count']} assigned but not opened. I changed nothing."
                )
            else:
                referenced = sum(item["effective_clip_count"] for item in usage["templates"])
                message = (
                    f"{referenced} clip{'s' if referenced != 1 else ''} currently reference {len(in_use)} saved template"
                    f"{'s' if len(in_use) != 1 else ''} on {usage['profile']['name']}. I changed nothing."
                )
            return {"message": message, "template_usage": usage, "requires_confirmation": False}

        def compare_selected_template() -> dict[str, Any]:
            profile = self.db.query_one(
                "SELECT id,name,default_template_id FROM page_profiles WHERE id=?", (profile_id,),
            )
            if not profile:
                raise OperationError("profile not found")
            selected_id = str(template_id or "").strip()
            if not selected_id:
                return {
                    "message": "Choose a saved template in the Agent first, then ask me to compare it with this page's default. Comparison is read-only.",
                    "requires_confirmation": False,
                }
            selected = self.db.query_one(
                "SELECT id,name,profile_id,archived_at FROM clip_templates WHERE id=?", (selected_id,),
            )
            if not selected or selected["profile_id"] != profile_id or selected.get("archived_at"):
                return {
                    "message": "The selected template is not an active saved template on this page.",
                    "requires_confirmation": False,
                }
            default_id = str(profile.get("default_template_id") or "").strip()
            if not default_id:
                return {
                    "message": f"{profile['name']} has no saved default template to compare against.",
                    "requires_confirmation": False,
                }
            if selected_id == default_id:
                return {
                    "message": f"{selected['name']} is already this page's default template, so there are no two different saved templates to compare. I changed nothing.",
                    "requires_confirmation": False,
                }
            comparison = self.compare_clip_templates(selected_id, default_id)
            return {
                "message": comparison["message"],
                "template_comparison": comparison,
                "requires_confirmation": False,
            }

        def show_template_history() -> dict[str, Any]:
            selected_id = str(template_id or "").strip()
            if not selected_id:
                return {
                    "message": "Choose a saved template in the Agent first, then ask to see its saved versions. History is read-only.",
                    "requires_confirmation": False,
                }
            selected = self.db.query_one(
                """SELECT t.id,t.name,t.profile_id,t.archived_at,p.name AS profile_name
                FROM clip_templates t JOIN page_profiles p ON p.id=t.profile_id WHERE t.id=?""",
                (selected_id,),
            )
            if not selected or selected["profile_id"] != profile_id or selected.get("archived_at"):
                return {
                    "message": "The selected template is not an active saved template on this page.",
                    "requires_confirmation": False,
                }
            versions = self.list_template_revisions(selected_id)
            history = {
                "template_id": selected_id,
                "template_name": selected["name"],
                "profile_id": profile_id,
                "profile_name": selected["profile_name"],
                "versions": versions,
                "count": len(versions),
                "read_only": True,
            }
            return {
                "message": f"{selected['name']} has {len(versions)} saved version{'s' if len(versions) != 1 else ''}. I changed nothing.",
                "template_history": history,
                "requires_confirmation": False,
            }

        def verify_selected_template() -> dict[str, Any]:
            selected_id = str(template_id or "").strip()
            if not selected_id:
                return {
                    "message": "Choose a saved template in the Agent first, then ask me to test its real render.",
                    "requires_confirmation": False,
                }
            selected = self.db.query_one(
                "SELECT id,profile_id,archived_at FROM clip_templates WHERE id=?", (selected_id,),
            )
            if not selected or selected["profile_id"] != profile_id or selected.get("archived_at"):
                return {
                    "message": "The selected template is not an active saved template on this page.",
                    "requires_confirmation": False,
                }
            verification = self.verify_clip_template(selected_id)
            return {
                "message": verification["message"],
                "template_verification": verification,
                "requires_confirmation": False,
            }

        def explain_candidate() -> dict[str, Any]:
            if not candidate_id:
                return {
                    "message": "Open a clip first, then ask me to explain it. I only read its stored score and rationale.",
                    "requires_confirmation": False,
                }
            row = self.db.query_one("SELECT * FROM clip_candidates WHERE id=?", (candidate_id,))
            if not row or row["profile_id"] != profile_id:
                return {
                    "message": "That clip is not available in the selected page profile.",
                    "requires_confirmation": False,
                }
            item = self._candidate(row)
            explanation = {
                "candidate_id": item["id"],
                "title": item["title"],
                "source_name": item["source_name"],
                "status": item["status"],
                "overall_score": item["scores"]["overall"],
                "scores": item["scores"],
                "rationale": item["selection_reason"],
                "warnings": item["warnings"],
            }
            return {
                "message": f"{item['title']} scored {item['scores']['overall']:.0f}/100. This explanation comes from Clipzzz's stored deterministic evidence; I changed nothing.",
                "candidate_explanation": explanation,
                "requires_confirmation": False,
            }

        def explain_review_decision() -> dict[str, Any]:
            if not candidate_id:
                return {
                    "message": "Open a clip first, then ask why it was rejected or how it was reviewed. Review history is read-only.",
                    "requires_confirmation": False,
                }
            row = self.db.query_one("SELECT profile_id FROM clip_candidates WHERE id=?", (candidate_id,))
            if not row or row["profile_id"] != profile_id:
                return {
                    "message": "That clip is not available in the selected page profile.",
                    "requires_confirmation": False,
                }
            history = self.candidate_review_history(candidate_id)
            return {
                "message": history["message"],
                "review_history": history,
                "requires_confirmation": False,
            }

        def show_prior_use() -> dict[str, Any]:
            if not candidate_id:
                return {
                    "message": "Open a clip first, then ask whether similar material was used before. The check is read-only.",
                    "requires_confirmation": False,
                }
            row = self.db.query_one("SELECT profile_id FROM clip_candidates WHERE id=?", (candidate_id,))
            if not row or row["profile_id"] != profile_id:
                return {
                    "message": "That clip is not available in the selected page profile.",
                    "requires_confirmation": False,
                }
            report = self.candidate_prior_use(candidate_id)
            return {
                "message": report["message"],
                "prior_use": report,
                "requires_confirmation": False,
            }

        def compare_versions() -> dict[str, Any]:
            if not candidate_id:
                return {
                    "message": "Open a clip first, then ask what changed. Version comparison is read-only.",
                    "requires_confirmation": False,
                }
            row = self.db.query_one("SELECT profile_id FROM clip_candidates WHERE id=?", (candidate_id,))
            if not row or row["profile_id"] != profile_id:
                return {
                    "message": "That clip is not available in the selected page profile.",
                    "requires_confirmation": False,
                }
            comparison = self.compare_candidate_versions(candidate_id)
            return {
                "message": comparison["message"],
                "version_comparison": comparison,
                "requires_confirmation": False,
            }

        def show_export_status() -> dict[str, Any]:
            status = self.export_status_for_context(profile_id, candidate_id)
            return {
                "message": status["message"],
                "export_status": status,
                "requires_confirmation": False,
            }

        def check_system_readiness() -> dict[str, Any]:
            readiness = self.system_readiness(profile_id)
            return {
                "message": readiness["message"],
                "system_readiness": readiness,
                "requires_confirmation": False,
            }

        def check_export_readiness() -> dict[str, Any]:
            if not candidate_id:
                return {
                    "message": "Open a clip first, then ask me to check its export readiness. The check is read-only.",
                    "requires_confirmation": False,
                }
            row = self.db.query_one("SELECT profile_id FROM clip_candidates WHERE id=?", (candidate_id,))
            if not row or row["profile_id"] != profile_id:
                return {
                    "message": "That clip is not available in the selected page profile.",
                    "requires_confirmation": False,
                }
            readiness = self.candidate_export_readiness(candidate_id)
            return {
                "message": readiness["message"],
                "export_readiness": readiness,
                "requires_confirmation": False,
            }

        def open_latest_export_folder() -> dict[str, Any]:
            status = self.export_status_for_context(profile_id, candidate_id)
            if not status["exports"]:
                return {
                    "message": "There is no matching export folder to open yet. Queue a draft or complete a final export first.",
                    "export_status": {**status, "folder_opened": False},
                    "requires_confirmation": False,
                }
            latest = status["exports"][0]
            self.open_output_folder(str(latest["id"]))
            return {
                "message": f"Opened the local folder for {latest['candidate_title']}. I changed no export or clip state.",
                "export_status": {**status, "folder_opened": True, "opened_export_id": latest["id"]},
                "requires_confirmation": False,
            }

        def queue_current_draft() -> dict[str, Any]:
            if not candidate_id:
                return {
                    "message": "Open a clip first, then ask me to queue a draft export.",
                    "requires_confirmation": False,
                }
            row = self.db.query_one("SELECT * FROM clip_candidates WHERE id=?", (candidate_id,))
            if not row or row["profile_id"] != profile_id:
                return {
                    "message": "That clip is not available in the selected page profile.",
                    "requires_confirmation": False,
                }
            item = self._candidate(row)
            result = self.queue_draft_export(candidate_id, actor="agent")
            return {
                "message": (
                    f"Queued a local draft export for {item['title']}. "
                    "The clip stays in your library. I did not queue a final export."
                ),
                "job": result["job"],
                "export": result["export"],
                "draft_only": True,
                "requires_confirmation": False,
            }

        if system_readiness_request:
            return check_system_readiness()
        if prior_use_request:
            return show_prior_use()
        if export_readiness_request:
            return check_export_readiness()
        if crop_request:
            if not candidate_id:
                return {
                    "message": "Open a clip first, then ask Clipzzz to suggest its framing.",
                    "requires_confirmation": False,
                }
            result = self.preview_candidate_crop_suggestion(candidate_id, profile_id, command)
            result.update({"ollama_used": False, "ollama_requested": use_ollama})
            return result
        if dead_air_request:
            if not candidate_id:
                return {
                    "message": "Open a clip first, then ask Clipzzz to suggest conservative dead-air cuts.",
                    "requires_confirmation": False,
                }
            result = self.preview_candidate_dead_air_suggestion(candidate_id, profile_id, command)
            result.update({"ollama_used": False, "ollama_requested": use_ollama})
            return result
        if reaction_tail_request:
            if not candidate_id:
                return {
                    "message": "Open a clip first, then ask Clipzzz to inspect the audio after its ending.",
                    "requires_confirmation": False,
                }
            result = self.preview_candidate_reaction_tail_suggestion(candidate_id, profile_id, command)
            result.update({"ollama_used": False, "ollama_requested": use_ollama})
            return result
        if setup_suggestion_request:
            if not candidate_id:
                return {
                    "message": "Open a clip first, then ask Clipzzz to inspect its preceding transcript setup.",
                    "requires_confirmation": False,
                }
            result = self.preview_candidate_setup_suggestion(candidate_id, profile_id, command)
            result.update({"ollama_used": False, "ollama_requested": use_ollama})
            return result
        if hook_suggestion_request:
            if not candidate_id:
                return {
                    "message": "Open a clip first, then ask Clipzzz to compare its opening transcript segments.",
                    "requires_confirmation": False,
                }
            result = self.preview_candidate_hook_suggestion(candidate_id, profile_id, command)
            result.update({"ollama_used": False, "ollama_requested": use_ollama})
            return result

        planner_error: Optional[str] = None
        if use_ollama:
            profile = self.db.query_one("SELECT name FROM page_profiles WHERE id=?", (profile_id,))
            if not profile:
                raise OperationError("profile not found")
            try:
                decision = self.agent_planner.interpret(command, profile["name"], len(source_ids or []))
                if explicit_proxy_only or explicit_transcript_only or explicit_full_analysis:
                    result = self.batches.preview_agent_plan(
                        command, source_ids or [], profile_id,
                        planner_provider=f"ollama:{self.agent_planner.model}",
                        interpretation=decision.summary,
                        planner_warnings=decision.warnings,
                        target_stage=deterministic_processing_target,
                    )
                    result.update({"ollama_used": True, "ollama_requested": True, "planner_provider": f"ollama:{self.agent_planner.model}"})
                    return result
                if decision.intent == "show_review_queue":
                    queue = review_queue()
                    passages = review_passage_count(queue)
                    return {
                        "message": f"{decision.summary} There are {len(queue)} saved clips across {passages} distinct passage{'s' if passages != 1 else ''}{review_queue_scope_message()} in the clip library.",
                        "review_queue": queue,
                        "review_queue_passage_count": passages,
                        "requires_confirmation": False,
                        "ollama_used": True,
                        "planner_provider": f"ollama:{self.agent_planner.model}",
                    }
                if decision.intent == "show_template_usage":
                    result = show_template_usage()
                    result.update({"ollama_used": True, "planner_provider": f"ollama:{self.agent_planner.model}"})
                    return result
                if decision.intent == "show_template_history":
                    result = show_template_history()
                    result.update({"ollama_used": True, "planner_provider": f"ollama:{self.agent_planner.model}"})
                    return result
                if decision.intent == "verify_template":
                    result = verify_selected_template()
                    result.update({"ollama_used": True, "planner_provider": f"ollama:{self.agent_planner.model}"})
                    return result
                if decision.intent == "compare_templates":
                    result = compare_selected_template()
                    result.update({"ollama_used": True, "planner_provider": f"ollama:{self.agent_planner.model}"})
                    return result
                if decision.intent == "process_sources":
                    target_stage = deterministic_processing_target if explicit_proxy_only or explicit_transcript_only else decision.processing_target
                    result = self.batches.preview_agent_plan(
                        command,
                        source_ids or [],
                        profile_id,
                        planner_provider=f"ollama:{self.agent_planner.model}",
                        interpretation=decision.summary,
                        planner_warnings=decision.warnings,
                        target_stage=target_stage,
                    )
                    result.update({"ollama_used": True, "ollama_requested": True, "planner_provider": f"ollama:{self.agent_planner.model}"})
                    return result
                if decision.intent == "reprocess_candidates":
                    result = self._preview_agent_candidate_reprocessing(command, source_ids or [], profile_id)
                    result.update({"ollama_used": True, "ollama_requested": True, "planner_provider": f"ollama:{self.agent_planner.model}"})
                    return result
                if decision.intent == "explain_candidate":
                    result = explain_candidate()
                    result.update({"ollama_used": True, "planner_provider": f"ollama:{self.agent_planner.model}"})
                    return result
                if decision.intent == "explain_review_decision":
                    result = explain_review_decision()
                    result.update({"ollama_used": True, "planner_provider": f"ollama:{self.agent_planner.model}"})
                    return result
                if decision.intent == "compare_versions":
                    result = compare_versions()
                    result.update({"ollama_used": True, "planner_provider": f"ollama:{self.agent_planner.model}"})
                    return result
                if decision.intent == "show_export_status":
                    result = show_export_status()
                    result.update({"ollama_used": True, "planner_provider": f"ollama:{self.agent_planner.model}"})
                    return result
                if decision.intent == "check_system_readiness":
                    result = check_system_readiness()
                    result.update({"ollama_used": True, "planner_provider": f"ollama:{self.agent_planner.model}"})
                    return result
                if decision.intent == "check_export_readiness":
                    result = check_export_readiness()
                    result.update({"ollama_used": True, "planner_provider": f"ollama:{self.agent_planner.model}"})
                    return result
                if decision.intent == "open_export_folder":
                    result = open_latest_export_folder()
                    result.update({"ollama_used": True, "planner_provider": f"ollama:{self.agent_planner.model}"})
                    return result
                if decision.intent == "queue_draft_export":
                    result = queue_current_draft()
                    result.update({"ollama_used": True, "planner_provider": f"ollama:{self.agent_planner.model}"})
                    return result
                if decision.intent == "apply_template":
                    result = self._preview_agent_template_rollout(command, profile_id, candidate_id, template_id)
                    result.update({"ollama_used": True, "planner_provider": f"ollama:{self.agent_planner.model}"})
                    return result
                if decision.intent == "set_default_template":
                    result = self._preview_agent_default_template(profile_id, template_id)
                    result.update({"ollama_used": True, "planner_provider": f"ollama:{self.agent_planner.model}"})
                    return result
                if decision.intent == "update_template_settings":
                    result = self._preview_agent_template_update(command, profile_id, template_id)
                    result.update({"ollama_used": True, "planner_provider": f"ollama:{self.agent_planner.model}"})
                    return result
                if decision.intent == "create_template_from_clip":
                    result = self._preview_agent_clip_style_capture(command, profile_id, candidate_id)
                    result.update({"ollama_used": True, "planner_provider": f"ollama:{self.agent_planner.model}"})
                    return result
                if decision.intent == "adjust_clip_timing":
                    result = self._preview_agent_clip_adjustment(command, profile_id, candidate_id)
                    result.update({"ollama_used": True, "planner_provider": f"ollama:{self.agent_planner.model}"})
                    return result
                return {
                    "message": decision.summary,
                    "requires_confirmation": False,
                    "ollama_used": True,
                    "planner_provider": f"ollama:{self.agent_planner.model}",
                }
            except AgentPlannerError as exc:
                planner_error = str(exc)
        if any(term in lower for term in ("waiting for review", "review queue", "show candidates", "show clips", "saved clips")):
            queue = review_queue()
            passages = review_passage_count(queue)
            return {"message": f"There are {len(queue)} saved clips across {passages} distinct passage{'s' if passages != 1 else ''}{review_queue_scope_message()} in the clip library.", "review_queue": queue, "review_queue_passage_count": passages, "requires_confirmation": False, "ollama_used": False, "ollama_fallback_reason": planner_error}
        if template_usage_request:
            result = show_template_usage()
            result.update({"ollama_used": False, "ollama_fallback_reason": planner_error})
            return result
        if template_history_request:
            result = show_template_history()
            result.update({"ollama_used": False, "ollama_fallback_reason": planner_error})
            return result
        if template_verification_request:
            result = verify_selected_template()
            result.update({"ollama_used": False, "ollama_fallback_reason": planner_error})
            return result
        if template_comparison_request:
            result = compare_selected_template()
            result.update({"ollama_used": False, "ollama_fallback_reason": planner_error})
            return result
        if review_decision_request:
            result = explain_review_decision()
            result.update({"ollama_used": False, "ollama_fallback_reason": planner_error})
            return result
        if any(term in lower for term in ("explain this clip", "explain the clip", "explain why this clip", "why this clip was selected", "why was this clip", "why did you select", "why did you choose")):
            result = explain_candidate()
            result.update({"ollama_used": False, "ollama_fallback_reason": planner_error})
            return result
        if any(term in lower for term in ("what changed", "compare versions", "compare revisions", "edit history", "changes to this clip", "what did i change")):
            result = compare_versions()
            result.update({"ollama_used": False, "ollama_fallback_reason": planner_error})
            return result
        if export_folder_request:
            result = open_latest_export_folder()
            result.update({"ollama_used": False, "ollama_fallback_reason": planner_error})
            return result
        if export_status_request:
            result = show_export_status()
            result.update({"ollama_used": False, "ollama_fallback_reason": planner_error})
            return result
        if system_readiness_request:
            result = check_system_readiness()
            result.update({"ollama_used": False, "ollama_fallback_reason": planner_error})
            return result
        if export_readiness_request:
            result = check_export_readiness()
            result.update({"ollama_used": False, "ollama_fallback_reason": planner_error})
            return result
        if capture_template_request:
            result = self._preview_agent_clip_style_capture(command, profile_id, candidate_id)
            result.update({"ollama_used": False, "ollama_requested": use_ollama, "ollama_fallback_reason": planner_error})
            return result
        if template_settings_request:
            result = self._preview_agent_template_update(command, profile_id, template_id)
            result.update({"ollama_used": False, "ollama_requested": use_ollama, "ollama_fallback_reason": planner_error})
            return result
        if "draft" in lower and any(term in lower for term in ("export", "render")):
            result = queue_current_draft()
            result.update({"ollama_used": False, "ollama_fallback_reason": planner_error})
            return result
        if "export" in lower or "render" in lower:
            return {
                "message": "I can only queue a draft from chat. Say ‘queue a draft export of this clip’; final export remains a human action.",
                "requires_confirmation": False,
                "ollama_used": False,
                "ollama_fallback_reason": planner_error,
            }
        if reprocess_request:
            result = self._preview_agent_candidate_reprocessing(command, source_ids or [], profile_id)
            result.update({"ollama_used": False, "ollama_requested": use_ollama, "ollama_fallback_reason": planner_error})
            return result
        if timing_request:
            result = self._preview_agent_clip_adjustment(command, profile_id, candidate_id)
            result.update({"ollama_used": False, "ollama_requested": use_ollama, "ollama_fallback_reason": planner_error})
            return result
        if default_template_request:
            result = self._preview_agent_default_template(profile_id, template_id)
            result.update({"ollama_used": False, "ollama_requested": use_ollama, "ollama_fallback_reason": planner_error})
            return result
        if template_request:
            result = self._preview_agent_template_rollout(command, profile_id, candidate_id, template_id)
            result.update({"ollama_used": False, "ollama_requested": use_ollama, "ollama_fallback_reason": planner_error})
            return result
        if any(term in lower for term in ("process", "make clips", "transcribe", "transcript", "proxy", "proxies", "analyse", "analyze", "import")):
            result = self.batches.preview_agent_plan(
                command, source_ids or [], profile_id, target_stage=deterministic_processing_target,
            )
            result.update({"ollama_used": False, "ollama_requested": use_ollama, "ollama_fallback_reason": planner_error})
            return result
        return {
            "message": "I can process selected local media, reprocess saved transcripts under another page profile, show the review queue or template usage, check whether an open clip strongly matches previously used material, explain recorded review or rejection decisions, compare saved clip versions, suggest a local face/scene-aware crop, suggest waveform-verified dead-air cuts, report export status or open a matching local export folder, capture the open clip's look as a reusable template, customize or apply a selected template after confirmation, make it the future-clip default, or queue draft exports. The command was not specific enough to execute safely.",
            "requires_confirmation": True,
            "ollama_used": False,
            "ollama_fallback_reason": planner_error,
        }
