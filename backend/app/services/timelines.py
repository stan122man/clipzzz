from __future__ import annotations

import json
import math
from typing import Any, Callable, Mapping, Optional
from uuid import uuid4

from ..db import Database
from ..domain import ValidationError, canonical_json, ms_to_seconds, seconds_to_ms, validate_timeline
from .candidates import CandidateError, score_candidate


def cut_summary(cuts: Any) -> tuple[int, float]:
    """Count and total the validated, disjoint source ranges removed by edits."""
    count, removed = 0, 0.0
    for cut in cuts if isinstance(cuts, list) else ():
        try:
            length = float(cut["end"]) - float(cut["start"])
        except (TypeError, ValueError, KeyError):
            continue  # Don't let one unreadable older edit break the library.
        if length > 0 and math.isfinite(length):
            count += 1
            removed += length
    return count, removed


class TimelineError(RuntimeError):
    pass


class RevisionConflict(TimelineError):
    def __init__(self, message: str, *, current_revision: Optional[int] = None,
                 expected_revision: Optional[int] = None, timeline: Optional[dict[str, Any]] = None):
        super().__init__(message)
        self.current_revision = current_revision
        self.expected_revision = expected_revision
        self.timeline = timeline
        self.recovery_saved = False


DEFAULT_CAPTION_STYLE = {
    "fontFamily": "Arial Black",
    "fontSize": 54,
    "outlineWidth": 6,
    "color": "#ffffff",
    "highlightColor": "#b8ff3d",
    "outlineColor": "#101319",
    "verticalPosition": 72,
    "uppercase": False,
    "maxWordsPerCard": 6,
    "animation": "highlight",
    "animationDurationMs": 120,
    "animationIntensity": 1.1,
}


class TimelineService:
    def __init__(self, db: Database) -> None:
        self.db = db

    def _candidate_context(self, candidate_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
        candidate = self.db.query_one("SELECT * FROM clip_candidates WHERE id = ?", (candidate_id,))
        if not candidate:
            raise TimelineError("candidate not found")
        source = self.db.query_one("SELECT * FROM sources WHERE id = ?", (candidate["source_id"],))
        if not source:
            raise TimelineError("candidate source not found")
        return candidate, source

    @staticmethod
    def _content_signature(timeline: Mapping[str, Any]) -> str:
        content = {
            "clip_start": timeline.get("clip_start"),
            "clip_end": timeline.get("clip_end"),
            "cuts": timeline.get("cuts", []),
            "words": [
                {
                    "id": word.get("id"),
                    "text": word.get("text"),
                    "start": word.get("start"),
                    "end": word.get("end"),
                }
                for word in timeline.get("captions", {}).get("words", [])
            ],
        }
        return canonical_json(content)

    @staticmethod
    def _edited_transcript(timeline: Mapping[str, Any]) -> str:
        start = float(timeline["clip_start"])
        end = float(timeline["clip_end"])
        cuts = list(timeline.get("cuts", []))

        def visible(word: Mapping[str, Any]) -> bool:
            midpoint = (float(word["start"]) + float(word["end"])) / 2
            if midpoint < start or midpoint > end:
                return False
            return not any(float(cut["start"]) <= midpoint <= float(cut["end"]) for cut in cuts)

        return " ".join(
            str(word.get("text") or "").strip()
            for word in timeline.get("captions", {}).get("words", [])
            if visible(word) and str(word.get("text") or "").strip()
        ).strip()

    def _refreshed_candidate_metadata(
        self,
        connection: Any,
        candidate: Mapping[str, Any],
        timeline: Mapping[str, Any],
    ) -> dict[str, Any] | None:
        text = self._edited_transcript(timeline)
        if not text:
            return None
        profile_row = connection.execute(
            "SELECT config_json FROM page_profiles WHERE id=?", (candidate["profile_id"],)
        ).fetchone()
        if not profile_row:
            return None
        try:
            profile = json.loads(profile_row["config_json"])
            ranked = score_candidate(
                seconds_to_ms(timeline["clip_start"]),
                seconds_to_ms(timeline["clip_end"]),
                text,
                profile,
            )
        except (CandidateError, TypeError, ValueError, json.JSONDecodeError):
            return None
        return {
            "title": ranked.title,
            "excerpt": ranked.excerpt,
            "overall": ranked.overall_score,
            "hook": ranked.hook_score,
            "clarity": ranked.clarity_score,
            "payoff": ranked.payoff_score,
            "context": ranked.context_score,
            "relevance": ranked.relevance_score,
            "rationale": "Refreshed from the saved edit. " + ranked.rationale,
            "warnings": canonical_json(ranked.warnings),
        }

    def default_timeline(self, candidate_id: str) -> dict[str, Any]:
        candidate, source = self._candidate_context(candidate_id)
        profile = self.db.query_one("SELECT config_json, default_template_id FROM page_profiles WHERE id = ?", (candidate["profile_id"],))
        try:
            profile_config = json.loads(profile["config_json"]) if profile else {}
        except (TypeError, json.JSONDecodeError):
            profile_config = {}
        if not isinstance(profile_config, dict):
            profile_config = {}

        template_config: dict[str, Any] = {}
        assigned_template_id = str(candidate.get("template_id") or "").strip()
        snapshot_loaded = False
        try:
            snapshot = json.loads(candidate.get("template_snapshot_json") or "null")
        except (TypeError, json.JSONDecodeError):
            snapshot = None
        if isinstance(snapshot, Mapping) and isinstance(snapshot.get("config"), Mapping):
            snapshot_id = str(snapshot.get("id") or "").strip()
            snapshot_config = snapshot.get("config", {})
            direct_import_snapshot = isinstance(snapshot_config, Mapping) and bool(
                snapshot_config.get("caption_only") or snapshot_config.get("auto_reframe")
            )
            if (snapshot_id and (not assigned_template_id or snapshot_id == assigned_template_id)) or (direct_import_snapshot and not assigned_template_id):
                assigned_template_id = snapshot_id
                template_config = dict(snapshot_config)
                snapshot_loaded = True
        if not assigned_template_id and profile and profile.get("default_template_id"):
            # Compatibility for manually seeded/legacy rows. Migration 0012
            # snapshots every real existing candidate before this path is used.
            assigned_template_id = str(profile["default_template_id"])
        if assigned_template_id and not snapshot_loaded:
            template = self.db.query_one("SELECT config_json FROM clip_templates WHERE id=?", (assigned_template_id,))
            try:
                template_config = json.loads(template["config_json"]) if template else {}
            except (TypeError, json.JSONDecodeError):
                template_config = {}
        if not isinstance(template_config, dict):
            template_config = {}

        caption_only = bool(template_config.get("caption_only"))
        if caption_only:
            width = max(2, int(source.get("width") or 1080))
            height = max(2, int(source.get("height") or 1920))
            width -= width % 2
            height -= height % 2
            fps_den = max(1, int(source.get("fps_den") or 1))
            fps = max(24, min(60, round(int(source.get("fps_num") or 30) / fps_den)))
            output = {"format": "source", "width": width, "height": height, "fps": fps}
        else:
            output = {"format": "portrait_9_16", "width": 1080, "height": 1920, "fps": 30}
        template_output = template_config.get("output", {})
        if not caption_only and isinstance(template_output, dict):
            output.update({key: template_output[key] for key in output if key in template_output})
        profile_export = profile_config.get("export", {})
        if not isinstance(profile_export, dict):
            profile_export = {}
        export_defaults = {
            "quality": profile_export.get("quality_crf", 19),
            "folderTemplate": profile_export.get("folder_template", "{profile}/{source}"),
            "filenameTemplate": profile_export.get("filename_template", "{candidate}.mp4"),
        }
        template_export = template_config.get("export", {})
        if isinstance(template_export, dict):
            if "quality_crf" in template_export:
                export_defaults["quality"] = template_export["quality_crf"]
            if "folder_template" in template_export:
                export_defaults["folderTemplate"] = template_export["folder_template"]
            if "filename_template" in template_export:
                export_defaults["filenameTemplate"] = template_export["filename_template"]
            if template_export.get("output_dir"):
                export_defaults["outputDir"] = template_export["output_dir"]

        caption_style = dict(DEFAULT_CAPTION_STYLE)
        caption_theme = profile_config.get("caption_theme", {})
        if isinstance(caption_theme, dict):
            field_map = {
                "font": "fontFamily",
                "font_size": "fontSize",
                "primary_color": "color",
                "highlight_color": "highlightColor",
                "outline_color": "outlineColor",
                "uppercase": "uppercase",
            }
            for profile_key, timeline_key in field_map.items():
                if profile_key in caption_theme:
                    caption_style[timeline_key] = caption_theme[profile_key]
            try:
                vertical = float(caption_theme.get("vertical_position", caption_style["verticalPosition"]))
                caption_style["verticalPosition"] = vertical * 100 if 0 <= vertical <= 1 else vertical
            except (TypeError, ValueError):
                pass

        template_captions = template_config.get("captions", {})
        if isinstance(template_captions, dict):
            field_map = {
                "font_family": "fontFamily",
                "font_size": "fontSize",
                "primary_color": "color",
                "highlight_color": "highlightColor",
                "outline_color": "outlineColor",
                "outline_width": "outlineWidth",
                "vertical_position": "verticalPosition",
                "uppercase": "uppercase",
                "max_words_per_card": "maxWordsPerCard",
                "animation": "animation",
                "animation_duration_ms": "animationDurationMs",
                "animation_intensity": "animationIntensity",
            }
            for template_key, timeline_key in field_map.items():
                if template_key in template_captions:
                    caption_style[timeline_key] = template_captions[template_key]

        layout = "center"
        crop = {"x": 0.5, "y": 0.5, "zoom": 1.0}
        layout_config = profile_config.get("default_layout", {})
        if not caption_only and isinstance(layout_config, dict):
            configured_mode = str(layout_config.get("mode", "center_crop"))
            mapped_mode = "center" if configured_mode == "center_crop" else configured_mode
            if mapped_mode in {"center", "background", "top_bottom", "lotr_story", "show_stack", "split_50_50", "three", "four"}:
                layout = mapped_mode
            try:
                configured_crop = {
                    "x": float(layout_config.get("x", crop["x"])),
                    "y": float(layout_config.get("y", crop["y"])),
                    "zoom": float(layout_config.get("zoom", crop["zoom"])),
                }
                if 0 <= configured_crop["x"] <= 1 and 0 <= configured_crop["y"] <= 1 and 1 <= configured_crop["zoom"] <= 5:
                    crop = configured_crop
            except (TypeError, ValueError):
                pass
        template_layout = template_config.get("layout", {})
        if not caption_only and isinstance(template_layout, dict):
            configured_mode = str(template_layout.get("mode", layout))
            if configured_mode in {"center", "background", "top_bottom", "lotr_story", "show_stack", "split_50_50", "three", "four"}:
                layout = configured_mode
            try:
                configured_crop = {
                    "x": float(template_layout.get("x", crop["x"])),
                    "y": float(template_layout.get("y", crop["y"])),
                    "zoom": float(template_layout.get("zoom", crop["zoom"])),
                }
                if 0 <= configured_crop["x"] <= 1 and 0 <= configured_crop["y"] <= 1 and 1 <= configured_crop["zoom"] <= 5:
                    crop = configured_crop
            except (TypeError, ValueError):
                pass
        transcript = self.db.query_one("SELECT id FROM transcripts WHERE source_id = ?", (candidate["source_id"],))
        words: list[dict[str, Any]] = []
        if transcript:
            start = max(0, int(candidate["start_ms"]) - 15000)
            end = int(candidate["end_ms"]) + 15000
            rows = self.db.query_all(
                """
                SELECT w.*, s.label AS speaker FROM transcript_words w
                LEFT JOIN speakers s ON s.id = w.speaker_id
                WHERE w.transcript_id = ? AND w.end_ms >= ? AND w.start_ms <= ?
                ORDER BY w.ordinal
                """,
                (transcript["id"], start, end),
            )
            for row in rows:
                word: dict[str, Any] = {
                    "id": row["id"],
                    "text": row["text"],
                    "originalText": row["text"],
                    "start": ms_to_seconds(row["start_ms"]),
                    "end": ms_to_seconds(row["end_ms"]),
                    "lineBreakAfter": False,
                }
                if row["confidence"] is not None:
                    word["confidence"] = row["confidence"]
                if row["speaker"]:
                    word["speaker"] = row["speaker"]
                words.append(word)
        from .story_footage import story_title
        template_logo = template_config.get("logo")
        return {
            **({"text_overlays": [story_title(str(candidate["title"]), ms_to_seconds(candidate["start_ms"]), ms_to_seconds(candidate["end_ms"]))]} if layout == "lotr_story" else {}),
            **({"brand_logo": dict(template_logo)} if isinstance(template_logo, Mapping) and template_logo.get("asset") else {}),
            "clip_start": ms_to_seconds(candidate["start_ms"]),
            "clip_end": ms_to_seconds(candidate["end_ms"]),
            "layout": layout,
            "crop": crop,
            "crop_keyframes": [],
            "volume": 1.0,
            "cuts": [],
            "output": output,
            "export": export_defaults,
            "captions": {"words": words, "style": caption_style},
            "keep_pauses": True,
            **({"template_id": assigned_template_id} if assigned_template_id else {}),
        }

    @staticmethod
    def _timeline_with_template(timeline: Mapping[str, Any], template: Mapping[str, Any]) -> dict[str, Any]:
        """Project a template onto a timeline without writing or mutating it."""
        template_id = str(template.get("id", "")).strip()
        if not template_id:
            raise TimelineError("template id is missing")
        config = template.get("config", {})
        if not isinstance(config, Mapping):
            raise TimelineError("template config is invalid")

        updated = json.loads(json.dumps(timeline))
        captions = config.get("captions", {})
        if isinstance(captions, Mapping):
            style = updated["captions"]["style"]
            field_map = {
                "font_family": "fontFamily",
                "font_size": "fontSize",
                "primary_color": "color",
                "highlight_color": "highlightColor",
                "outline_color": "outlineColor",
                "outline_width": "outlineWidth",
                "vertical_position": "verticalPosition",
                "uppercase": "uppercase",
                "max_words_per_card": "maxWordsPerCard",
                "animation": "animation",
                "animation_duration_ms": "animationDurationMs",
                "animation_intensity": "animationIntensity",
            }
            for template_key, timeline_key in field_map.items():
                if template_key in captions:
                    style[timeline_key] = captions[template_key]

        output = config.get("output", {})
        if isinstance(output, Mapping):
            for key in ("format", "width", "height", "fps"):
                if key in output:
                    updated["output"][key] = output[key]

        layout = config.get("layout", {})
        if isinstance(layout, Mapping):
            if "mode" in layout:
                raw_mode = str(layout["mode"])
                updated["layout"] = "center" if raw_mode == "center_crop" else raw_mode
            for key in ("x", "y", "zoom"):
                if key in layout:
                    updated["crop"][key] = layout[key]

        export = config.get("export", {})
        if isinstance(export, Mapping):
            export_section = updated.setdefault("export", {})
            if "quality_crf" in export:
                export_section["quality"] = export["quality_crf"]
            if "folder_template" in export:
                export_section["folderTemplate"] = export["folder_template"]
            if "filename_template" in export:
                export_section["filenameTemplate"] = export["filename_template"]
            if export.get("output_dir"):
                export_section["outputDir"] = export["output_dir"]
            else:
                export_section.pop("outputDir", None)
        logo = config.get("logo")
        if isinstance(logo, Mapping) and logo.get("asset"):
            updated["brand_logo"] = dict(logo)
        else:
            updated.pop("brand_logo", None)
        updated["template_id"] = template_id
        return updated

    def template_matches(self, timeline: Mapping[str, Any], template: Mapping[str, Any]) -> bool:
        """Compare the real presentation/output snapshot, not only template ID."""
        return dict(timeline) == self._timeline_with_template(timeline, template)

    def apply_template(
        self,
        candidate_id: str,
        template: Mapping[str, Any],
        actor: str = "human_ui",
    ) -> tuple[dict[str, Any], int, bool]:
        """Apply presentation defaults while preserving every content edit.

        Trim, caption words/line breaks, cuts, volume, pause choices, and crop
        keyframes remain untouched. The resulting save is an ordinary immutable
        revision, so approved clips correctly return to review when visuals change.
        """

        candidate, _ = self._candidate_context(candidate_id)
        if str(template.get("profile_id", "")) != str(candidate["profile_id"]):
            raise TimelineError("template does not belong to the candidate page")
        template_id = str(template.get("id", "")).strip()
        timeline, current_revision = self.get_or_create(candidate_id)
        updated = self._timeline_with_template(timeline, template)

        saved, revision = self.save(
            candidate_id,
            updated,
            actor=actor,
            expected_revision=current_revision,
            reason=f"Applied clip template: {str(template.get('name', template_id))[:180]}",
        )
        return saved, revision, revision != current_revision

    def list_revisions(self, candidate_id: str, limit: int = 30, *, before_revision: int | None = None,
                       hide_autosaves: bool = False) -> list[dict[str, Any]]:
        """Page by revision so concurrent saves and retention cannot shift the results."""

        timeline_id = f"timeline-{candidate_id[5:]}"
        rows = self.db.query_all(
            "SELECT revision, author, reason, created_at, data_json FROM timeline_revisions"
            " WHERE timeline_id = ? AND (? IS NULL OR revision < ?)"
            " AND (? = 0 OR author != 'human_ui' OR reason != 'Autosave')"
            " ORDER BY revision DESC LIMIT ?",
            (timeline_id, before_revision, before_revision, hide_autosaves, max(1, min(100, int(limit)))),
        )
        versions: list[dict[str, Any]] = []
        for row in rows:
            try:
                data = json.loads(row["data_json"])
            except (TypeError, json.JSONDecodeError):
                continue
            count, removed = cut_summary(data.get("cuts"))
            span = float(data.get("clip_end") or 0) - float(data.get("clip_start") or 0)
            versions.append({
                "revision": int(row["revision"]),
                "author": row["author"],
                "reason": row["reason"],
                "created_at": row["created_at"],
                "scene_count": len(data.get("camera_scenes") or []),
                "cut_count": count,
                "source_span": round(span, 3),
                "duration": round(max(0.0, span - removed), 3),
            })
        return versions

    # Which saved versions are only an intermediate step of an old editing
    # session. Never the first version, the current one, one an export was
    # rendered from, anything saved by the AI or the system, or a named save
    # (restore, template change). An autosave goes only when the very next
    # saved version is another autosave made within half an hour of it: the
    # LAST autosave of every editing session stays, and so does the state
    # before every AI or named change.
    AUTOSAVE_SESSION_MINUTES = 30
    _STALE_AUTOSAVES = f"""
        SELECT r.id FROM timeline_revisions r JOIN edit_timelines t ON t.id = r.timeline_id
        WHERE r.author = 'human_ui' AND r.reason = 'Autosave'
          AND r.created_at < datetime('now', ?)
          AND r.revision > 1 AND r.revision < t.current_revision
          AND NOT EXISTS (SELECT 1 FROM exports e WHERE e.candidate_id = t.candidate_id AND e.timeline_revision = r.revision)
          AND EXISTS (
            SELECT 1 FROM timeline_revisions n
            WHERE n.timeline_id = r.timeline_id
              AND n.revision = (SELECT MIN(m.revision) FROM timeline_revisions m
                                WHERE m.timeline_id = r.timeline_id AND m.revision > r.revision)
              AND n.author = 'human_ui' AND n.reason = 'Autosave'
              AND (julianday(n.created_at) - julianday(r.created_at)) * 1440.0 <= {AUTOSAVE_SESSION_MINUTES})"""

    def prune_autosaves(self, older_than_days: int = 30, *, batch: int = 100,
                        should_stop: Callable[[], bool] = lambda: False) -> dict[str, int]:
        """Drop intermediate editor autosaves older than `older_than_days`.

        Every pause in editing saves a full copy of the timeline (about 65 KB),
        and nothing ever removed them: they were over half of a 1.6 GB library
        database, copied into every backup. Deleted in small transactions so
        the editor is never kept waiting on the database.
        """
        if older_than_days <= 0:
            return {"removed": 0, "bytes": 0}
        ids = [row["id"] for row in self.db.query_all(self._STALE_AUTOSAVES, (f"-{int(older_than_days)} day",))]
        removed = freed = 0
        for offset in range(0, len(ids), max(1, batch)):
            if should_stop():
                break
            chunk = ids[offset:offset + max(1, batch)]
            marks = ",".join("?" for _ in chunk)
            with self.db.transaction() as connection:
                # Re-checked at delete time: a version that became current or
                # got an export since the list was made is left alone.
                guard = f"""id IN ({marks})
                    AND revision < (SELECT t.current_revision FROM edit_timelines t WHERE t.id = timeline_revisions.timeline_id)
                    AND NOT EXISTS (SELECT 1 FROM exports e JOIN edit_timelines t ON t.candidate_id = e.candidate_id
                                    WHERE t.id = timeline_revisions.timeline_id AND e.timeline_revision = timeline_revisions.revision)"""
                freed += int(connection.execute(
                    f"SELECT COALESCE(SUM(LENGTH(data_json)), 0) FROM timeline_revisions WHERE {guard}", tuple(chunk)).fetchone()[0])
                removed += connection.execute(f"DELETE FROM timeline_revisions WHERE {guard}", tuple(chunk)).rowcount
        return {"removed": removed, "bytes": freed}

    def restore_revision(self, candidate_id: str, revision: int) -> tuple[dict[str, Any], int]:
        """Bring back a saved version losslessly, as a NEW revision on top.

        Nothing is deleted: restoring never rewrites history, so a restore can
        itself be un-restored from the same list.
        """

        timeline_id = f"timeline-{candidate_id[5:]}"
        row = self.db.query_one(
            "SELECT data_json FROM timeline_revisions WHERE timeline_id = ? AND revision = ?",
            (timeline_id, int(revision)),
        )
        if not row:
            raise TimelineError("that saved version no longer exists")
        try:
            data = json.loads(row["data_json"])
        except (TypeError, json.JSONDecodeError) as exc:
            raise TimelineError("that saved version is unreadable") from exc
        return self.save(
            candidate_id,
            data,
            actor="human_ui",
            expected_revision=None,
            reason=f"Restored version {int(revision)}",
        )

    def _current_or_default(self, candidate_id: str) -> tuple[dict[str, Any], int]:
        row = self.db.query_one("SELECT * FROM edit_timelines WHERE candidate_id = ?", (candidate_id,))
        if row:
            return json.loads(row["data_json"]), int(row["current_revision"])
        return self.default_timeline(candidate_id), 0

    def for_preview(self, candidate_id: str, source_duration: float) -> tuple[dict[str, Any], int]:
        """Preview exactly what the editor will open, without creating a revision."""
        timeline, revision = self._current_or_default(candidate_id)
        if revision:
            return timeline, revision
        try:
            return validate_timeline(timeline, source_duration), 0
        except ValidationError as exc:
            raise TimelineError(str(exc)) from exc

    def get_or_create(self, candidate_id: str) -> tuple[dict[str, Any], int]:
        timeline, revision = self._current_or_default(candidate_id)
        if revision:
            return timeline, revision
        return self.save(candidate_id, timeline, actor="system", reason="Initial candidate timeline")

    def save(
        self,
        candidate_id: str,
        value: Mapping[str, Any],
        actor: str,
        expected_revision: Optional[int] = None,
        reason: str = "Autosave",
        crop_keyframe_source: Optional[str] = None,
        allow_identical_stale: bool = False,
    ) -> tuple[dict[str, Any], int]:
        if actor not in {"human_ui", "agent", "system"}:
            raise TimelineError("invalid timeline actor")
        if crop_keyframe_source not in {None, "manual", "agent", "system", "imported"}:
            raise TimelineError("invalid crop keyframe source")
        candidate, source = self._candidate_context(candidate_id)
        try:
            timeline = validate_timeline(value, ms_to_seconds(int(source["duration_ms"])))
        except ValidationError as exc:
            raise TimelineError(str(exc)) from exc
        timeline_id = f"timeline-{candidate_id[5:]}"
        serialized = canonical_json(timeline)
        with self.db.transaction() as connection:
            if actor == "human_ui" and connection.execute(
                "SELECT 1 FROM portrait_jobs WHERE candidate_id=? AND kind='direct' AND status IN ('queued','running') LIMIT 1",
                (candidate_id,),
            ).fetchone():
                raise TimelineError("A visual pass is still framing this clip. Your on-screen changes are kept; wait for the final save before editing or exporting.")
            row = connection.execute("SELECT * FROM edit_timelines WHERE candidate_id = ?", (candidate_id,)).fetchone()
            previous_timeline = json.loads(row["data_json"]) if row else None
            if row:
                current = int(row["current_revision"])
                if row["data_json"] == serialized and (allow_identical_stale or expected_revision in (None, current)):
                    # Debounced/serialized clients may harmlessly repeat the last
                    # save. Do not create a phantom revision or invalidate an
                    # approval when the canonical timeline is identical.
                    return json.loads(row["data_json"]), current
                if expected_revision is not None and current != expected_revision:
                    raise RevisionConflict(
                        f"timeline changed: expected revision {expected_revision}, current revision {current}",
                        current_revision=current, expected_revision=expected_revision, timeline=timeline,
                    )
                revision = current + 1
                connection.execute(
                    "UPDATE edit_timelines SET current_revision = ?, data_json = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                    (revision, serialized, timeline_id),
                )
            else:
                if expected_revision not in (None, 0):
                    raise RevisionConflict("timeline does not exist yet")
                revision = 1
                connection.execute(
                    "INSERT INTO edit_timelines(id, candidate_id, current_revision, data_json) VALUES (?, ?, ?, ?)",
                    (timeline_id, candidate_id, revision, serialized),
                )
            connection.execute(
                "INSERT INTO timeline_revisions(id, timeline_id, revision, data_json, author, reason) VALUES (?, ?, ?, ?, ?, ?)",
                (f"rev-{uuid4().hex}", timeline_id, revision, serialized, actor, reason[:300]),
            )
            # Only prune_autosaves applies retention. Count-based deletion here
            # used to remove AI edits and named saves during a single session.
            connection.execute("DELETE FROM crop_keyframes WHERE timeline_id = ?", (timeline_id,))
            persisted_frames = list(timeline["crop_keyframes"])
            for scene in timeline.get("camera_scenes", []) or []:
                persisted_frames.extend(list(scene.get("keyframes", []) or []))
            if persisted_frames:
                kf_source = crop_keyframe_source or "manual"
                connection.executemany(
                    "INSERT INTO crop_keyframes(id, timeline_id, time_ms, x, y, zoom, source) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    [
                        (f"kf-{uuid4().hex}", timeline_id, seconds_to_ms(frame["time"]), frame["x"], frame["y"], frame["zoom"], kf_source)
                        for frame in persisted_frames
                    ],
                )
            connection.execute("DELETE FROM caption_corrections WHERE timeline_id = ?", (timeline_id,))
            edited_words = [
                word for word in timeline["captions"]["words"]
                if word["text"] != word["originalText"] or word["lineBreakAfter"]
            ]
            if edited_words:
                word_ids = list({str(w["id"]) for w in edited_words})
                existing_word_ids: set[str] = set()
                for offset in range(0, len(word_ids), 400):
                    chunk = word_ids[offset:offset + 400]
                    rows = connection.execute(
                        f"SELECT id FROM transcript_words WHERE id IN ({','.join('?' for _ in chunk)})",
                        chunk,
                    ).fetchall()
                    existing_word_ids.update(str(r["id"]) for r in rows)
                connection.executemany(
                    "INSERT INTO caption_corrections(id, timeline_id, word_id, original_text, corrected_text, line_break_after) VALUES (?, ?, ?, ?, ?, ?)",
                    [
                        (
                            f"cap-{uuid4().hex}",
                            timeline_id,
                            word["id"] if str(word["id"]) in existing_word_ids else None,
                            word["originalText"],
                            word["text"],
                            int(word["lineBreakAfter"]),
                        )
                        for word in edited_words
                    ],
                )
            content_changed = (
                actor != "system"
                and previous_timeline is not None
                and self._content_signature(previous_timeline) != self._content_signature(timeline)
            )
            metadata = self._refreshed_candidate_metadata(connection, candidate, timeline) if content_changed else None
            if metadata:
                connection.execute(
                    """UPDATE clip_candidates
                    SET start_ms=?, end_ms=?, title=CASE WHEN keep_title THEN title ELSE ? END, transcript_excerpt=?,
                        overall_score=?, hook_score=?, clarity_score=?, payoff_score=?,
                        context_score=?, relevance_score=?, rationale=CASE WHEN keep_rationale THEN rationale ELSE ? END,
                        warnings_json=?,
                        updated_at=CURRENT_TIMESTAMP
                    WHERE id=?""",
                    (
                        seconds_to_ms(timeline["clip_start"]), seconds_to_ms(timeline["clip_end"]),
                        metadata["title"], metadata["excerpt"], metadata["overall"], metadata["hook"],
                        metadata["clarity"], metadata["payoff"], metadata["context"], metadata["relevance"],
                        metadata["rationale"], metadata["warnings"], candidate_id,
                    ),
                )
            else:
                connection.execute(
                    """UPDATE clip_candidates
                    SET start_ms = ?, end_ms = ?,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE id = ?""",
                    (seconds_to_ms(timeline["clip_start"]), seconds_to_ms(timeline["clip_end"]), candidate_id),
                )
        return timeline, revision

    def set_review_status(
        self,
        candidate_id: str,
        status: str,
        actor: str,
        reason: Optional[str] = None,
        time_spent_ms: Optional[int] = None,
    ) -> dict[str, Any]:
        if status not in {"reviewing", "approved", "rejected"}:
            raise TimelineError("review status must be reviewing, approved, or rejected")
        if actor not in {"human_ui", "agent"}:
            raise TimelineError("invalid review actor")
        if status == "approved" and actor != "human_ui":
            raise TimelineError("agents cannot approve clips; approval requires the human UI")
        self._candidate_context(candidate_id)
        if status == "approved":
            # Approval is meaningful only for a concrete immutable revision.
            self.get_or_create(candidate_id)
        with self.db.transaction() as connection:
            timeline_row = connection.execute(
                "SELECT current_revision FROM edit_timelines WHERE candidate_id = ?", (candidate_id,)
            ).fetchone()
            metadata = {
                "timeline_revision": int(timeline_row["current_revision"]) if timeline_row else None,
            }
            connection.execute(
                """INSERT INTO review_decisions(
                    id, candidate_id, actor_type, decision, reason, time_spent_ms, metadata_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (
                    f"decision-{uuid4().hex}",
                    candidate_id,
                    actor,
                    status,
                    reason,
                    time_spent_ms,
                    canonical_json(metadata),
                ),
            )
            connection.execute(
                "UPDATE clip_candidates SET status = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (status, candidate_id),
            )
        updated = self.db.query_one("SELECT * FROM clip_candidates WHERE id = ?", (candidate_id,))
        if not updated:
            raise TimelineError("candidate disappeared")
        return updated
