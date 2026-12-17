from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
from statistics import mean
from typing import Any, Mapping
from uuid import uuid4

from ..db import Database
from ..domain import canonical_json


class AnalyticsError(RuntimeError):
    pass


SCORE_FIELDS = {
    "hook": "hook_score",
    "clarity": "clarity_score",
    "payoff": "payoff_score",
    "context": "context_score",
    "relevance": "relevance_score",
}

PERFORMANCE_METRICS = {
    "views": (0, 1_000_000_000_000),
    "likes": (0, 1_000_000_000_000),
    "comments": (0, 1_000_000_000_000),
    "shares": (0, 1_000_000_000_000),
    "saves": (0, 1_000_000_000_000),
    "average_watch_percent": (0, 100),
}

PLATFORMS = {
    "youtube": "YouTube",
    "youtube shorts": "YouTube Shorts",
    "tiktok": "TikTok",
    "instagram reels": "Instagram Reels",
    "facebook reels": "Facebook Reels",
    "x": "X",
    "other": "Other",
}


class AnalyticsService:
    """Derive transparent page learning from explicit human decisions.

    This service never changes ranker weights. It exposes evidence and suggested
    signals so sparse personal data cannot silently rewrite future selections.
    """

    def __init__(self, db: Database) -> None:
        self.db = db

    @staticmethod
    def _ranking_weight_proposal(
        profile_id: str,
        profile_config: Mapping[str, Any],
        decided: list[dict[str, Any]],
        positive: list[dict[str, Any]],
        rejected: list[dict[str, Any]],
        component_signals: list[dict[str, Any]],
    ) -> dict[str, Any]:
        defaults = {"hook": .25, "clarity": .2, "payoff": .25, "context": .1, "relevance": .2}
        configured = profile_config.get("ranking", {}).get("weights", {})
        current = {key: round(float(configured.get(key, fallback)), 4) for key, fallback in defaults.items()}
        base = {
            "eligible": False,
            "proposal_id": None,
            "minimum_decisions": 10,
            "decided": len(decided),
            "approved": len(positive),
            "rejected": len(rejected),
            "current_weights": current,
            "suggested_weights": current,
            "changes": [],
            "maximum_shift_percentage_points": 3,
        }
        if len(decided) < 10:
            return {**base, "reason": f"Review {10 - len(decided)} more clips to unlock a ranking suggestion."}
        if len(positive) < 3 or len(rejected) < 3:
            return {**base, "reason": "Keep at least three approved and three rejected clips so both outcomes are represented."}
        by_component = {str(item["component"]): item.get("delta") for item in component_signals}
        if any(by_component.get(key) is None for key in defaults):
            return {**base, "reason": "All five ranking signals need comparable approved and rejected evidence."}

        deltas = {key: float(by_component[key]) for key in defaults}
        average_delta = mean(deltas.values())
        centred = {key: value - average_delta for key, value in deltas.items()}
        strongest = max(abs(value) for value in centred.values())
        if strongest < 1:
            return {**base, "reason": "The ranking signals are too similar to justify changing their balance."}

        suggested = {key: current[key] + .03 * centred[key] / strongest for key in defaults}
        total = sum(suggested.values())
        suggested = {key: round(value / total, 4) for key, value in suggested.items()}
        residual = round(1 - sum(suggested.values()), 4)
        if residual:
            strongest_key = max(defaults, key=lambda key: abs(centred[key]))
            suggested[strongest_key] = round(suggested[strongest_key] + residual, 4)
        changes = [
            {
                "component": key,
                "current": current[key],
                "suggested": suggested[key],
                "change": round(suggested[key] - current[key], 4),
                "approved_rejected_delta": deltas[key],
            }
            for key in defaults
            if abs(suggested[key] - current[key]) >= .0005
        ]
        if not changes:
            return {**base, "reason": "The available evidence does not justify a measurable ranking change."}

        evidence_signature = [
            {
                "id": str(row["id"]),
                "status": str(row["status"]),
                **{key: float(row[field]) for key, field in SCORE_FIELDS.items()},
            }
            for row in decided
        ]
        proposal_id = hashlib.sha256(
            canonical_json({
                "profile_id": profile_id,
                "current_weights": current,
                "suggested_weights": suggested,
                "evidence": evidence_signature,
            }).encode("utf-8")
        ).hexdigest()[:24]
        return {
            **base,
            "eligible": True,
            "proposal_id": proposal_id,
            "reason": "A conservative re-balance based on which signals separate your approved and rejected clips.",
            "suggested_weights": suggested,
            "changes": changes,
        }

    @staticmethod
    def _average(rows: list[dict[str, Any]], field: str) -> float | None:
        values = [float(row[field]) for row in rows if row.get(field) is not None]
        return round(mean(values), 1) if values else None

    @staticmethod
    def _observation_time(value: str | None) -> str:
        now = datetime.now(timezone.utc)
        if not value:
            return now.isoformat()
        try:
            parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except (TypeError, ValueError) as exc:
            raise AnalyticsError("observed_at must be an ISO date/time") from exc
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        parsed = parsed.astimezone(timezone.utc)
        if parsed > now + timedelta(minutes=5):
            raise AnalyticsError("performance observation cannot be in the future")
        if parsed < datetime(2000, 1, 1, tzinfo=timezone.utc):
            raise AnalyticsError("performance observation is too old")
        return parsed.isoformat()

    def record_performance(
        self,
        candidate_id: str,
        platform: str,
        metrics: Mapping[str, Any],
        observed_at: str | None = None,
    ) -> dict[str, Any]:
        candidate = self.db.query_one("SELECT * FROM clip_candidates WHERE id = ?", (candidate_id,))
        if not candidate:
            raise AnalyticsError("candidate not found")
        if candidate["status"] != "exported":
            raise AnalyticsError("performance can only be recorded after a final export completes")
        export = self.db.query_one(
            """SELECT * FROM exports
            WHERE candidate_id = ? AND status = 'completed' AND is_draft = 0
            ORDER BY completed_at DESC, created_at DESC LIMIT 1""",
            (candidate_id,),
        )
        if not export:
            raise AnalyticsError("completed final export not found")
        normalized_platform = PLATFORMS.get(" ".join(platform.split()).strip().casefold())
        if not normalized_platform:
            raise AnalyticsError(f"platform must be one of {sorted(PLATFORMS.values())}")

        normalized_metrics: dict[str, float] = {}
        for name, value in metrics.items():
            if value is None:
                continue
            if name not in PERFORMANCE_METRICS:
                raise AnalyticsError(f"unsupported performance metric: {name}")
            try:
                number = float(value)
            except (TypeError, ValueError) as exc:
                raise AnalyticsError(f"{name} must be numeric") from exc
            lower, upper = PERFORMANCE_METRICS[name]
            if not math.isfinite(number) or not lower <= number <= upper:
                raise AnalyticsError(f"{name} must be between {lower} and {upper}")
            normalized_metrics[name] = number
        if not normalized_metrics:
            raise AnalyticsError("at least one performance metric is required")

        snapshot_id = f"performance-{uuid4().hex}"
        observed = self._observation_time(observed_at)
        metadata = canonical_json({"snapshot_id": snapshot_id, "entry_method": "human_ui"})
        with self.db.transaction() as connection:
            for metric_name, metric_value in normalized_metrics.items():
                connection.execute(
                    """INSERT INTO future_analytics(
                        id,candidate_id,export_id,platform,metric_name,metric_value,observed_at,metadata_json
                    ) VALUES (?,?,?,?,?,?,?,?)""",
                    (
                        f"metric-{uuid4().hex}", candidate_id, export["id"], normalized_platform,
                        metric_name, metric_value, observed, metadata,
                    ),
                )
        return {
            "id": snapshot_id,
            "candidate_id": candidate_id,
            "candidate_title": candidate["title"],
            "export_id": export["id"],
            "platform": normalized_platform,
            "observed_at": observed,
            "metrics": normalized_metrics,
        }

    def _performance_entries(self, profile_id: str) -> list[dict[str, Any]]:
        rows = self.db.query_all(
            """SELECT a.*, c.title AS candidate_title
            FROM future_analytics a
            JOIN clip_candidates c ON c.id = a.candidate_id
            WHERE c.profile_id = ?
            ORDER BY a.observed_at DESC, a.id DESC""",
            (profile_id,),
        )
        grouped: dict[str, dict[str, Any]] = {}
        for row in rows:
            try:
                metadata = json.loads(row.get("metadata_json") or "{}")
            except (TypeError, json.JSONDecodeError):
                metadata = {}
            snapshot_id = str(metadata.get("snapshot_id") or row["id"])
            entry = grouped.setdefault(
                snapshot_id,
                {
                    "id": snapshot_id,
                    "candidate_id": row["candidate_id"],
                    "candidate_title": row["candidate_title"],
                    "export_id": row["export_id"],
                    "platform": row["platform"] or "Other",
                    "observed_at": row["observed_at"],
                    "metrics": {},
                },
            )
            entry["metrics"][row["metric_name"]] = float(row["metric_value"])
        return sorted(grouped.values(), key=lambda item: (str(item["observed_at"]), str(item["id"])), reverse=True)

    def _correction_summary(self, profile_id: str) -> dict[str, Any]:
        timelines = self.db.query_all(
            """SELECT t.id,t.current_revision,c.id AS candidate_id
            FROM edit_timelines t JOIN clip_candidates c ON c.id=t.candidate_id
            WHERE c.profile_id=? ORDER BY t.created_at,t.id""",
            (profile_id,),
        )
        revision_rows = self.db.query_all(
            """SELECT r.timeline_id,r.revision,r.author,r.data_json FROM timeline_revisions r
            JOIN edit_timelines t ON t.id=r.timeline_id
            JOIN clip_candidates c ON c.id=t.candidate_id
            WHERE c.profile_id=? ORDER BY r.timeline_id,r.revision""",
            (profile_id,),
        )
        revisions_by_timeline: dict[str, list[dict[str, Any]]] = {}
        for revision_row in revision_rows:
            revisions_by_timeline.setdefault(str(revision_row["timeline_id"]), []).append(revision_row)
        human_revision_count = sum(1 for row in revision_rows if row["author"] == "human_ui")

        edited_clips = 0
        trim_adjusted = 0
        crop_adjusted = 0
        layout_changed = 0
        style_changed = 0
        output_changed = 0
        pause_cuts = 0
        start_shifts: list[float] = []
        end_shifts: list[float] = []
        duration_changes: list[float] = []
        zoom_changes: list[float] = []
        start_earlier = start_later = end_earlier = end_later = 0
        timing_evidence: list[dict[str, Any]] = []
        caption_evidence: list[dict[str, Any]] = []
        human_line_breaks = 0

        for row in timelines:
            revisions = revisions_by_timeline.get(str(row["id"]), [])
            start_delta = end_delta = zoom_delta = 0.0
            human_edited = human_crop = human_layout = human_style = human_output = False
            human_cut_additions = 0
            caption_by_word: dict[str, dict[str, Any]] = {}
            line_break_by_word: dict[str, bool] = {}
            for index, revision_row in enumerate(revisions):
                if index == 0:
                    continue
                try:
                    previous = json.loads(revisions[index - 1]["data_json"])
                    current = json.loads(revision_row["data_json"])
                except (TypeError, json.JSONDecodeError):
                    continue
                current_captions = current.get("captions", {}) if isinstance(current.get("captions"), dict) else {}
                previous_captions = previous.get("captions", {}) if isinstance(previous.get("captions"), dict) else {}
                previous_words = {
                    str(word.get("id")): word for word in previous_captions.get("words", [])
                    if isinstance(word, Mapping) and word.get("id")
                }
                current_words = {
                    str(word.get("id")): word for word in current_captions.get("words", [])
                    if isinstance(word, Mapping) and word.get("id")
                }
                for word_id in previous_words.keys() & current_words.keys():
                    before_word = previous_words[word_id]
                    after_word = current_words[word_id]
                    before_text = " ".join(str(before_word.get("text") or "").split()).strip()
                    after_text = " ".join(str(after_word.get("text") or "").split()).strip()
                    if before_text != after_text:
                        original = " ".join(str(after_word.get("originalText") or before_word.get("originalText") or before_text).split()).strip()
                        if revision_row["author"] == "human_ui" and original and after_text and original != after_text:
                            caption_by_word[word_id] = {
                                "timeline_id": str(row["id"]),
                                "candidate_id": str(row["candidate_id"]),
                                "word_id": word_id,
                                "revision": int(revision_row["revision"]),
                                "original": original,
                                "corrected": after_text,
                            }
                        else:
                            caption_by_word.pop(word_id, None)
                    before_break = bool(before_word.get("lineBreakAfter", False))
                    after_break = bool(after_word.get("lineBreakAfter", False))
                    if before_break != after_break:
                        if revision_row["author"] == "human_ui" and after_break:
                            line_break_by_word[word_id] = True
                        else:
                            line_break_by_word.pop(word_id, None)
                if revision_row["author"] != "human_ui":
                    continue
                human_edited = True
                start_delta += float(current.get("clip_start", 0)) - float(previous.get("clip_start", 0))
                end_delta += float(current.get("clip_end", 0)) - float(previous.get("clip_end", 0))
                current_crop = current.get("crop", {}) if isinstance(current.get("crop"), dict) else {}
                previous_crop = previous.get("crop", {}) if isinstance(previous.get("crop"), dict) else {}
                crop_delta = max(
                    abs(float(current_crop.get("x", .5)) - float(previous_crop.get("x", .5))),
                    abs(float(current_crop.get("y", .5)) - float(previous_crop.get("y", .5))),
                )
                revision_zoom_delta = float(current_crop.get("zoom", 1)) - float(previous_crop.get("zoom", 1))
                if crop_delta >= .01 or abs(revision_zoom_delta) >= .01 or current.get("crop_keyframes", []) != previous.get("crop_keyframes", []):
                    human_crop = True
                    zoom_delta += revision_zoom_delta
                human_layout = human_layout or current.get("layout") != previous.get("layout")
                human_style = human_style or current_captions.get("style") != previous_captions.get("style")
                human_output = human_output or current.get("output") != previous.get("output")
                previous_cuts = {canonical_json(cut) for cut in previous.get("cuts", []) if isinstance(cut, Mapping)}
                current_cuts = {canonical_json(cut) for cut in current.get("cuts", []) if isinstance(cut, Mapping)}
                human_cut_additions += len(current_cuts - previous_cuts)
            if not human_edited:
                continue
            edited_clips += 1
            duration_delta = end_delta - start_delta
            if abs(start_delta) >= 0.05 or abs(end_delta) >= 0.05:
                trim_adjusted += 1
                start_shifts.append(start_delta); end_shifts.append(end_delta); duration_changes.append(duration_delta)
                if start_delta < -0.05: start_earlier += 1
                if start_delta > 0.05: start_later += 1
                if end_delta < -0.05: end_earlier += 1
                if end_delta > 0.05: end_later += 1
            timing_evidence.append({
                "timeline_id": str(row["id"]), "candidate_id": str(row["candidate_id"]),
                "start_delta": round(start_delta, 3), "end_delta": round(end_delta, 3),
            })
            if human_crop:
                crop_adjusted += 1
                zoom_changes.append(zoom_delta)
            layout_changed += int(human_layout)
            style_changed += int(human_style)
            output_changed += int(human_output)
            pause_cuts += human_cut_additions
            caption_evidence.extend(caption_by_word.values())
            human_line_breaks += len(line_break_by_word)

        spelling_counter = Counter(
            (str(item["original"]), str(item["corrected"])) for item in caption_evidence
        )
        recurring = [
            {"original": original, "corrected": corrected, "count": count}
            for (original, corrected), count in spelling_counter.most_common(8)
        ]
        line_break_changes = human_line_breaks
        guidance: list[str] = []
        if edited_clips < 3:
            guidance.append(f"Edit {3 - edited_clips} more clip{'s' if 3 - edited_clips != 1 else ''} before treating correction patterns as reliable.")
        if len(start_shifts) >= 3:
            average = mean(start_shifts)
            if average <= -.25: guidance.append(f"You usually add {abs(average):.1f}s of setup before Clipzzz’s suggested start.")
            elif average >= .25: guidance.append(f"You usually tighten starts by {average:.1f}s.")
        if len(end_shifts) >= 3:
            average = mean(end_shifts)
            if average >= .25: guidance.append(f"You usually keep {average:.1f}s more ending or reaction.")
            elif average <= -.25: guidance.append(f"You usually shorten endings by {abs(average):.1f}s.")
        if edited_clips >= 3 and crop_adjusted / edited_clips >= .5:
            guidance.append("Framing is changed in at least half of edited clips; review this page’s default crop before changing it.")
        if recurring:
            top = recurring[0]
            guidance.append(f"Recurring caption correction: “{top['original']}” → “{top['corrected']}” ({top['count']}×).")
        if pause_cuts >= 3:
            guidance.append(f"You have made {pause_cuts} manual cuts; keep automatic pause removal off until preview/export parity is proven.")
        if not guidance:
            guidance.append("Correction learning will appear after trims, caption fixes, framing changes, or manual cuts.")

        def average_or_none(values: list[float]) -> float | None:
            return round(mean(values), 2) if values else None

        return {
            "timeline_count": len(timelines),
            "edited_clips": edited_clips,
            "human_revisions": human_revision_count,
            "evidence_level": "early" if edited_clips < 5 else "growing" if edited_clips < 15 else "established",
            "trim_adjusted_clips": trim_adjusted,
            "average_start_shift_seconds": average_or_none(start_shifts),
            "average_end_shift_seconds": average_or_none(end_shifts),
            "average_duration_change_seconds": average_or_none(duration_changes),
            "start_earlier": start_earlier, "start_later": start_later,
            "end_earlier": end_earlier, "end_later": end_later,
            "caption_corrections": sum(spelling_counter.values()),
            "line_break_changes": line_break_changes,
            "recurring_caption_corrections": recurring,
            "crop_adjusted_clips": crop_adjusted,
            "average_zoom_change": average_or_none(zoom_changes),
            "layout_changed_clips": layout_changed,
            "caption_style_changed_clips": style_changed,
            "output_format_changed_clips": output_changed,
            "manual_cuts": pause_cuts,
            "guidance": guidance,
            "automatic_changes_applied": False,
            "_human_timing_evidence": timing_evidence,
            "_human_caption_evidence": caption_evidence,
        }

    def _caption_dictionary_proposal(
        self,
        profile_id: str,
        evidence: list[dict[str, Any]],
    ) -> dict[str, Any]:
        minimum_clips = 2
        base = {
            "eligible": False,
            "proposal_id": None,
            "minimum_corrected_clips": minimum_clips,
            "human_correction_count": len(evidence),
            "observed_clip_count": 0,
            "original": None,
            "corrected": None,
            "future_transcriptions_only": True,
            "existing_clips_changed": False,
        }
        saved = {
            " ".join(str(row["incorrect"]).split()).strip().casefold()
            for row in self.db.query_all(
                "SELECT incorrect FROM spelling_dictionary WHERE profile_id=? OR profile_id IS NULL",
                (profile_id,),
            )
        }
        grouped: dict[str, dict[str, Any]] = {}
        for item in evidence:
            original = " ".join(str(item.get("original") or "").split()).strip()
            corrected = " ".join(str(item.get("corrected") or "").split()).strip()
            key = original.casefold()
            if not key or not corrected or key == corrected.casefold() or len(original) > 160 or len(corrected) > 160:
                continue
            group = grouped.setdefault(key, {"original": original, "targets": {}})
            target = group["targets"].setdefault(corrected, {"clips": set(), "evidence": []})
            target["clips"].add(str(item.get("candidate_id") or ""))
            target["evidence"].append(item)

        candidates: list[dict[str, Any]] = []
        maximum_observed = 0
        for key, group in grouped.items():
            targets = group["targets"]
            target_counts = [len(value["clips"] - {""}) for value in targets.values()]
            maximum_observed = max([maximum_observed, *target_counts])
            if key in saved or len(targets) != 1:
                continue
            corrected, target = next(iter(targets.items()))
            clips = sorted(target["clips"] - {""})
            if len(clips) < minimum_clips:
                continue
            candidates.append({
                "original": group["original"],
                "corrected": corrected,
                "observed_clip_count": len(clips),
                "evidence": sorted(
                    target["evidence"],
                    key=lambda item: (str(item.get("candidate_id")), str(item.get("word_id")), int(item.get("revision", 0))),
                ),
            })
        if not candidates:
            if not evidence:
                reason = "Correct a caption word in the clip interface to begin learning recurring spellings."
            elif maximum_observed < minimum_clips:
                reason = f"Make the same caption correction on {minimum_clips - maximum_observed} more clip{'s' if minimum_clips - maximum_observed != 1 else ''} to unlock a future-transcription suggestion."
            else:
                reason = "The repeated correction is already saved or has conflicting replacements, so no dictionary change is suggested."
            return {**base, "observed_clip_count": maximum_observed, "reason": reason}

        selected = sorted(
            candidates,
            key=lambda item: (-int(item["observed_clip_count"]), str(item["original"]).casefold(), str(item["corrected"]).casefold()),
        )[0]
        signature = {
            "profile_id": profile_id,
            "original": selected["original"].casefold(),
            "corrected": selected["corrected"],
            "evidence": selected["evidence"],
        }
        proposal_id = hashlib.sha256(canonical_json(signature).encode("utf-8")).hexdigest()[:24]
        return {
            **base,
            "eligible": True,
            "proposal_id": proposal_id,
            "observed_clip_count": selected["observed_clip_count"],
            "original": selected["original"],
            "corrected": selected["corrected"],
            "reason": "The same human caption correction appears on multiple clips and is not in this page's dictionary.",
        }

    @staticmethod
    def _performance_ranking_proposal(
        profile_id: str,
        profile_config: Mapping[str, Any],
        candidates: list[dict[str, Any]],
        latest_entries: list[dict[str, Any]],
    ) -> dict[str, Any]:
        defaults = {"hook": .25, "clarity": .2, "payoff": .25, "context": .1, "relevance": .2}
        configured = profile_config.get("ranking", {}).get("weights", {})
        current = {key: round(float(configured.get(key, fallback)), 4) for key, fallback in defaults.items()}
        minimum_clips = 5
        maximum_shift = .02
        base = {
            "eligible": False,
            "proposal_id": None,
            "minimum_tracked_clips": minimum_clips,
            "tracked_clips": 0,
            "reason": "",
            "current_weights": current,
            "suggested_weights": current,
            "changes": [],
            "maximum_shift_percentage_points": 2,
            "uses_raw_views_alone": False,
            "quality_signals": ["average_watch_percent", "engagement_rate"],
        }
        candidate_by_id = {str(row["id"]): row for row in candidates}
        entries_by_candidate: dict[str, list[dict[str, Any]]] = {}
        for entry in latest_entries:
            candidate_id = str(entry.get("candidate_id") or "")
            if candidate_id in candidate_by_id:
                entries_by_candidate.setdefault(candidate_id, []).append(entry)

        evidence: list[dict[str, Any]] = []
        for candidate_id, entries in sorted(entries_by_candidate.items()):
            entry_scores: list[float] = []
            entry_evidence: list[dict[str, Any]] = []
            for entry in entries:
                metrics = entry.get("metrics", {}) if isinstance(entry.get("metrics"), Mapping) else {}
                signals: list[float] = []
                watch = metrics.get("average_watch_percent")
                if watch is not None:
                    signals.append(max(0.0, min(1.0, float(watch) / 100)))
                views = float(metrics.get("views", 0) or 0)
                engagement_rate: float | None = None
                if views > 0 and any(metrics.get(name) is not None for name in ("likes", "comments", "shares", "saves")):
                    engagements = sum(float(metrics.get(name, 0) or 0) for name in ("likes", "comments", "shares", "saves"))
                    engagement_rate = engagements / views
                    # Twenty-percent engagement is already an unusually strong
                    # result; saturation prevents a single outlier dominating.
                    signals.append(max(0.0, min(1.0, engagement_rate / .2)))
                if not signals:
                    continue
                entry_scores.append(mean(signals))
                entry_evidence.append({
                    "id": str(entry.get("id") or ""),
                    "platform": str(entry.get("platform") or "Other"),
                    "average_watch_percent": None if watch is None else float(watch),
                    "engagement_rate": None if engagement_rate is None else round(engagement_rate, 6),
                })
            if not entry_scores:
                continue
            row = candidate_by_id[candidate_id]
            evidence.append({
                "candidate_id": candidate_id,
                "quality_score": round(mean(entry_scores), 6),
                "signals": entry_evidence,
                **{key: float(row[field]) for key, field in SCORE_FIELDS.items()},
            })

        tracked = len(evidence)
        base["tracked_clips"] = tracked
        if tracked < minimum_clips:
            return {
                **base,
                "reason": f"Add average-watched or engagement results for {minimum_clips - tracked} more exported clip{'s' if minimum_clips - tracked != 1 else ''} to unlock a performance suggestion.",
            }
        quality_values = [float(item["quality_score"]) for item in evidence]
        if max(quality_values) - min(quality_values) < .05:
            return {**base, "reason": "The tracked results are too similar to justify changing future ranking."}

        def ranks(values: list[float]) -> list[float]:
            ordered = sorted(enumerate(values), key=lambda item: item[1])
            result = [0.0] * len(values)
            index = 0
            while index < len(ordered):
                end = index + 1
                while end < len(ordered) and ordered[end][1] == ordered[index][1]:
                    end += 1
                average_rank = (index + 1 + end) / 2
                for position in range(index, end):
                    result[ordered[position][0]] = average_rank
                index = end
            return result

        def correlation(left: list[float], right: list[float]) -> float:
            left_rank = ranks(left); right_rank = ranks(right)
            left_mean = mean(left_rank); right_mean = mean(right_rank)
            numerator = sum((a - left_mean) * (b - right_mean) for a, b in zip(left_rank, right_rank))
            left_scale = math.sqrt(sum((a - left_mean) ** 2 for a in left_rank))
            right_scale = math.sqrt(sum((b - right_mean) ** 2 for b in right_rank))
            return numerator / (left_scale * right_scale) if left_scale and right_scale else 0.0

        correlations = {
            key: correlation([float(item[key]) for item in evidence], quality_values)
            for key in defaults
        }
        average_correlation = mean(correlations.values())
        centred = {key: value - average_correlation for key, value in correlations.items()}
        strongest = max(abs(value) for value in centred.values())
        if strongest < .1:
            return {**base, "reason": "No ranking signal has a clear enough relationship with the tracked results."}
        deltas = {key: maximum_shift * centred[key] / strongest for key in defaults}
        suggested = {key: round(current[key] + deltas[key], 4) for key in defaults}
        residual = round(1 - sum(suggested.values()), 4)
        if residual:
            residual_key = min(defaults, key=lambda key: abs(deltas[key]))
            suggested[residual_key] = round(suggested[residual_key] + residual, 4)
        changes = [
            {
                "component": key,
                "current": current[key],
                "suggested": suggested[key],
                "change": round(suggested[key] - current[key], 4),
                "performance_rank_correlation": round(correlations[key], 3),
            }
            for key in defaults if abs(suggested[key] - current[key]) >= .0005
        ]
        if not changes or max(abs(item["change"]) for item in changes) > maximum_shift + .0001:
            return {**base, "reason": "The bounded calculation did not produce a safe measurable change."}
        proposal_id = hashlib.sha256(canonical_json({
            "profile_id": profile_id,
            "current_weights": current,
            "suggested_weights": suggested,
            "evidence": evidence,
        }).encode("utf-8")).hexdigest()[:24]
        return {
            **base,
            "eligible": True,
            "proposal_id": proposal_id,
            "reason": "A bounded ranking adjustment from average-watched and engagement results on exported clips.",
            "suggested_weights": suggested,
            "changes": changes,
        }

    @staticmethod
    def _timing_preference_proposal(
        profile_id: str,
        profile_config: Mapping[str, Any],
        evidence: list[dict[str, Any]],
    ) -> dict[str, Any]:
        timing = profile_config.get("timing", {}) if isinstance(profile_config.get("timing"), Mapping) else {}
        current = {
            "setup_padding_ms": int(timing.get("setup_padding_ms", 800)),
            "ending_padding_ms": int(timing.get("ending_padding_ms", 1400)),
            "preserve_reaction": bool(timing.get("preserve_reaction", True)),
        }
        minimum_samples = 5
        base = {
            "eligible": False,
            "proposal_id": None,
            "minimum_adjusted_clips": minimum_samples,
            "human_edited_clips": len(evidence),
            "current_timing": current,
            "suggested_timing": current,
            "changes": [],
            "maximum_padding_shift_ms": 1000,
            "minimum_direction_consistency": .7,
        }

        def proposed_change(field: str, values: list[float], multiplier: float) -> dict[str, Any] | None:
            meaningful = [value for value in values if abs(value) >= .05]
            if len(meaningful) < minimum_samples:
                return None
            positive = sum(1 for value in meaningful if value > 0)
            negative = len(meaningful) - positive
            consistency = max(positive, negative) / len(meaningful)
            average = mean(meaningful)
            if consistency < .7 or abs(average) < .25:
                return None
            raw_shift = max(-1000, min(1000, average * 1000 * multiplier))
            rounded_shift = int(round(raw_shift / 100) * 100)
            suggested = max(0, min(10000, current[field] + rounded_shift))
            if suggested == current[field]:
                return None
            return {
                "field": field,
                "current_ms": current[field],
                "suggested_ms": suggested,
                "change_ms": suggested - current[field],
                "sample_count": len(meaningful),
                "direction_consistency": round(consistency, 2),
                "average_human_shift_seconds": round(average, 2),
            }

        start_values = [float(item.get("start_delta", 0)) for item in evidence]
        end_values = [float(item.get("end_delta", 0)) for item in evidence]
        # Later human starts mean less pre-segment setup; later human ends mean
        # more post-segment padding. The signs therefore differ deliberately.
        changes = [
            item for item in (
                proposed_change("setup_padding_ms", start_values, -1),
                proposed_change("ending_padding_ms", end_values, 1),
            ) if item is not None
        ]
        if not changes:
            adjusted_sides = max(
                sum(1 for value in start_values if abs(value) >= .05),
                sum(1 for value in end_values if abs(value) >= .05),
            )
            if adjusted_sides < minimum_samples:
                reason = f"Adjust timing on {minimum_samples - adjusted_sides} more clips to unlock a future-padding suggestion."
            else:
                reason = "Your human timing edits are not consistent enough to change this page's future padding."
            return {**base, "reason": reason}

        suggested = dict(current)
        for change in changes:
            suggested[str(change["field"])] = int(change["suggested_ms"])
        proposal_id = hashlib.sha256(canonical_json({
            "profile_id": profile_id,
            "current_timing": current,
            "suggested_timing": suggested,
            "evidence": evidence,
        }).encode("utf-8")).hexdigest()[:24]
        return {
            **base,
            "eligible": True,
            "proposal_id": proposal_id,
            "reason": "A bounded future-padding adjustment based only on consistent human timeline edits.",
            "suggested_timing": suggested,
            "changes": changes,
        }

    def profile_insights(self, profile_id: str) -> dict[str, Any]:
        profile = self.db.query_one("SELECT id,config_json FROM page_profiles WHERE id = ?", (profile_id,))
        if not profile:
            raise AnalyticsError("profile not found")
        try:
            profile_config = json.loads(profile["config_json"])
        except (TypeError, json.JSONDecodeError):
            profile_config = {}

        candidates = self.db.query_all(
            "SELECT * FROM clip_candidates WHERE profile_id = ? ORDER BY created_at, id",
            (profile_id,),
        )
        positive = [row for row in candidates if row["status"] in {"approved", "exported"}]
        rejected = [row for row in candidates if row["status"] == "rejected"]
        pending = [row for row in candidates if row["status"] in {"new", "reviewing"}]
        decided = positive + rejected
        exported = [row for row in candidates if row["status"] == "exported"]
        performance_entries = self._performance_entries(profile_id)
        correction_summary = self._correction_summary(profile_id)
        timing_evidence = list(correction_summary.pop("_human_timing_evidence", []))
        caption_evidence = list(correction_summary.pop("_human_caption_evidence", []))
        timing_preference_proposal = self._timing_preference_proposal(profile_id, profile_config, timing_evidence)
        caption_dictionary_proposal = self._caption_dictionary_proposal(profile_id, caption_evidence)

        decisions = self.db.query_all(
            """SELECT d.* FROM review_decisions d
            JOIN clip_candidates c ON c.id = d.candidate_id
            WHERE c.profile_id = ? AND d.decision IN ('approved','rejected')
            ORDER BY d.created_at, d.rowid""",
            (profile_id,),
        )
        latest_by_candidate: dict[str, dict[str, Any]] = {}
        for decision in decisions:
            latest_by_candidate[str(decision["candidate_id"])] = decision
        current_ids = {str(row["id"]) for row in decided}
        current_decisions = [value for key, value in latest_by_candidate.items() if key in current_ids]
        rejection_reasons = Counter(
            str(item["reason"]).strip()
            for item in current_decisions
            if item["decision"] == "rejected" and item.get("reason")
        )
        review_times = [int(item["time_spent_ms"]) for item in current_decisions if item.get("time_spent_ms") is not None]

        component_signals: list[dict[str, Any]] = []
        for key, field in SCORE_FIELDS.items():
            approved_average = self._average(positive, field)
            rejected_average = self._average(rejected, field)
            delta = round(approved_average - rejected_average, 1) if approved_average is not None and rejected_average is not None else None
            component_signals.append(
                {
                    "component": key,
                    "approved_average": approved_average,
                    "rejected_average": rejected_average,
                    "delta": delta,
                }
            )

        score_bands = []
        for label, lower, upper in (("80–100", 80, 101), ("60–79", 60, 80), ("Below 60", 0, 60)):
            rows = [row for row in decided if lower <= float(row["overall_score"]) < upper]
            band_positive = sum(1 for row in rows if row["status"] in {"approved", "exported"})
            score_bands.append(
                {
                    "label": label,
                    "decided": len(rows),
                    "approved": band_positive,
                    "rejected": len(rows) - band_positive,
                    "approval_rate": round(band_positive / len(rows) * 100, 1) if rows else None,
                }
            )

        decision_count = len(decided)
        evidence_level = "early" if decision_count < 10 else "growing" if decision_count < 30 else "established"
        ranking_weight_proposal = self._ranking_weight_proposal(
            profile_id, profile_config, decided, positive, rejected, component_signals,
        )
        recommendations: list[str] = []
        if decision_count < 5:
            recommendations.append(f"Review {5 - decision_count} more clip{'s' if 5 - decision_count != 1 else ''} before treating these patterns as reliable.")
        if rejection_reasons:
            top_reason, count = rejection_reasons.most_common(1)[0]
            recommendations.append(f"{top_reason} is the most common rejection reason ({count}); inspect that failure before changing ranking weights.")
        comparable = [item for item in component_signals if item["delta"] is not None]
        if comparable:
            strongest = max(comparable, key=lambda item: float(item["delta"]))
            if float(strongest["delta"]) > 0:
                recommendations.append(f"{str(strongest['component']).title()} currently separates approved clips best (+{strongest['delta']} points).")
        if not exported:
            recommendations.append("Export an approved clip to connect selection quality with future performance results.")
        elif not performance_entries:
            recommendations.append("Add the first published result for an exported clip to connect selection with audience response.")
        elif len({str(item["candidate_id"]) for item in performance_entries}) < 3:
            recommendations.append("Track results for at least three exported clips before comparing ranking signals with performance.")
        if not recommendations:
            recommendations.append("Keep recording decisions; no ranking change is recommended from the current evidence.")

        latest_by_target: dict[tuple[str, str], dict[str, Any]] = {}
        for entry in performance_entries:
            key = (str(entry["candidate_id"]), str(entry["platform"]))
            latest_by_target.setdefault(key, entry)
        latest_entries = list(latest_by_target.values())
        engagement_rates: list[float] = []
        watch_percentages: list[float] = []
        for entry in latest_entries:
            metrics = entry["metrics"]
            views = float(metrics.get("views", 0))
            if views > 0:
                engagements = sum(float(metrics.get(name, 0)) for name in ("likes", "comments", "shares", "saves"))
                engagement_rates.append(engagements / views * 100)
            if metrics.get("average_watch_percent") is not None:
                watch_percentages.append(float(metrics["average_watch_percent"]))
        top_performer = max(latest_entries, key=lambda item: float(item["metrics"].get("views", 0)), default=None)
        performance_ranking_proposal = self._performance_ranking_proposal(
            profile_id, profile_config, candidates, latest_entries,
        )

        return {
            "profile_id": profile_id,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "counts": {
                "total": len(candidates),
                "pending": len(pending),
                "decided": decision_count,
                "approved": len(positive),
                "rejected": len(rejected),
                "exported": len(exported),
            },
            "approval_rate": round(len(positive) / decision_count * 100, 1) if decision_count else None,
            "average_review_seconds": round(mean(review_times) / 1000, 1) if review_times else None,
            "evidence_level": evidence_level,
            "component_signals": component_signals,
            "rejection_reasons": [{"reason": reason, "count": count} for reason, count in rejection_reasons.most_common()],
            "score_bands": score_bands,
            "recommendations": recommendations,
            "ranking_weight_proposal": ranking_weight_proposal,
            "timing_preference_proposal": timing_preference_proposal,
            "caption_dictionary_proposal": caption_dictionary_proposal,
            "performance_ranking_proposal": performance_ranking_proposal,
            "performance_summary": {
                "tracked_clips": len({str(item["candidate_id"]) for item in latest_entries}),
                "observations": len(performance_entries),
                "latest_total_views": round(sum(float(item["metrics"].get("views", 0)) for item in latest_entries)),
                "average_engagement_rate": round(mean(engagement_rates), 2) if engagement_rates else None,
                "average_watch_percent": round(mean(watch_percentages), 1) if watch_percentages else None,
                "evidence_level": "early" if len(latest_entries) < 5 else "growing" if len(latest_entries) < 15 else "established",
                "top_performer": top_performer,
            },
            "performance_entries": performance_entries[:20],
            "correction_summary": correction_summary,
            "automatic_changes_applied": False,
        }
