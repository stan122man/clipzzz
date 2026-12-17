from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Mapping

from ..db import Database
from ..domain import canonical_json
from .candidates import CONFLICT_CUES, HOOK_CUES, WEAK_OPEN_PATTERN, contains_term


ANALYZER_VERSION = "transcript-hook-cues-v1"
MAX_SEARCH_SECONDS = 15.0
MAX_TRIM_SECONDS = 8.0
MAX_REMOVED_WORDS = 30
EDGE_PADDING_SECONDS = 0.12
MIN_TRIM_SECONDS = 0.50
MIN_HOOK_SCORE = 4
MIN_SCORE_IMPROVEMENT = 2


class HookSuggestionError(RuntimeError):
    pass


class HookSuggestionService:
    """Read-only, explainable comparison of early transcript segment openings."""

    def __init__(self, database: Database) -> None:
        self.database = database

    def _context(self, candidate_id: str) -> dict[str, Any]:
        row = self.database.query_one(
            """SELECT c.id,c.source_id,c.profile_id,c.title,p.config_json,t.id AS transcript_id
               FROM clip_candidates c
               JOIN page_profiles p ON p.id=c.profile_id
               LEFT JOIN transcripts t ON t.source_id=c.source_id
               WHERE c.id=?""",
            (candidate_id,),
        )
        if not row:
            raise HookSuggestionError("candidate not found")
        if not row.get("transcript_id"):
            raise HookSuggestionError("the source transcript is unavailable; resume transcription before suggesting a hook")
        return row

    def _segments(self, transcript_id: str, current_start: float, clip_end: float) -> list[dict[str, Any]]:
        start_ms = int(round(current_start * 1000))
        end_ms = int(round(min(clip_end, current_start + MAX_SEARCH_SECONDS) * 1000))
        return self.database.query_all(
            """SELECT segment.id,segment.ordinal,segment.start_ms,segment.end_ms,segment.text,
                      speaker.label AS speaker_label,COALESCE(speaker.display_name,speaker.label) AS speaker_name
               FROM transcript_segments segment
               LEFT JOIN speakers speaker ON speaker.id=segment.speaker_id
               WHERE segment.transcript_id=? AND segment.end_ms>=? AND segment.start_ms<=?
               ORDER BY segment.start_ms,segment.ordinal""",
            (transcript_id, start_ms, end_ms),
        )

    @staticmethod
    def _score(text: str) -> dict[str, Any]:
        cleaned = " ".join(text.split()).strip()
        lower = cleaned.casefold()
        words = cleaned.split()
        reasons: list[str] = []
        score = 0
        soft_tag = re.search(r"(?:\bright|\byou know|\byou know what i mean|\bdo you know what i mean)\?\s*$", lower)
        question_count = cleaned.count("?")
        if question_count and (not soft_tag or question_count > 1):
            score += 3
            reasons.append("direct question")
        hook_hits = [cue for cue in HOOK_CUES if cue != "?" and contains_term(lower, cue)]
        if hook_hits:
            score += min(4, 2 * len(hook_hits))
            reasons.append("hook phrase: " + ", ".join(hook_hits[:2]))
        conflict_hits = [cue for cue in CONFLICT_CUES if contains_term(lower, cue)]
        if conflict_hits:
            score += min(2, len(conflict_hits))
            reasons.append("conflict/surprise cue: " + ", ".join(conflict_hits[:2]))
        if 5 <= len(words) <= 25:
            score += 1
            reasons.append("compact opening")
        if len(words) < 4:
            score -= 1
            reasons.append("very short fragment")
        lexical_words = [re.sub(r"[^a-z0-9']", "", word.casefold()) for word in words]
        lexical_words = [word for word in lexical_words if word]
        if len(lexical_words) >= 5 and len(set(lexical_words)) / len(lexical_words) < .65:
            score -= 2
            reasons.append("repetitive fragment")
        if WEAK_OPEN_PATTERN.match(cleaned):
            score -= 2
            reasons.append("continuation opening")
        return {"score": score, "reasons": reasons, "text": cleaned}

    def _fingerprint(self, transcript_id: str, current_start: float, clip_end: float, segments: list[Mapping[str, Any]]) -> str:
        search_end = min(clip_end, current_start + MAX_SEARCH_SECONDS)
        words = self.database.query_all(
            """SELECT id,ordinal,start_ms,end_ms,text,segment_id,speaker_id FROM transcript_words
               WHERE transcript_id=? AND end_ms>=? AND start_ms<=? ORDER BY ordinal""",
            (transcript_id, int(round(current_start * 1000)), int(round(search_end * 1000))),
        )
        segment_evidence = [
            {key: row.get(key) for key in ("id", "ordinal", "start_ms", "end_ms", "text", "speaker_label")}
            for row in segments
        ]
        return hashlib.sha256(canonical_json({"segments": segment_evidence, "words": words}).encode("utf-8")).hexdigest()

    def verify_transcript_fingerprint(
        self, candidate_id: str, current_start: float, clip_end: float, expected: str,
    ) -> None:
        context = self._context(candidate_id)
        segments = self._segments(str(context["transcript_id"]), current_start, clip_end)
        if self._fingerprint(str(context["transcript_id"]), current_start, clip_end, segments) != expected:
            raise HookSuggestionError("transcript hook evidence changed after analysis; create a new hook preview")

    def suggest(self, candidate_id: str, timeline: Mapping[str, Any]) -> dict[str, Any]:
        context = self._context(candidate_id)
        current_start = float(timeline["clip_start"])
        clip_end = float(timeline["clip_end"])
        segments = self._segments(str(context["transcript_id"]), current_start, clip_end)
        fingerprint = self._fingerprint(str(context["transcript_id"]), current_start, clip_end, segments)
        warnings = [
            "This compares literal transcript cues and punctuation; it does not understand whether a joke or argument still has enough context.",
            "Starting later removes setup, so watch the complete preview before confirming.",
        ]
        base = {
            "analyzer_version": ANALYZER_VERSION, "read_only": True,
            "current_start": round(current_start, 3), "transcript_fingerprint": fingerprint,
            "warnings": warnings,
        }
        if len(segments) < 2:
            return {
                **base, "usable": True, "changed": False, "proposed_start": round(current_start, 3),
                "trimmed_seconds": 0.0, "message": "No later transcript segment is available in the opening search window. Nothing changed.",
            }
        current = segments[0]
        current_evidence = self._score(str(current["text"]))
        try:
            profile = json.loads(context["config_json"])
        except (TypeError, json.JSONDecodeError):
            profile = {}
        minimum_duration = float(profile.get("preferred_duration", {}).get("min_seconds", 20))
        alternatives: list[dict[str, Any]] = []
        timeline_words = [
            word for word in (timeline.get("captions", {}).get("words", []) or []) if isinstance(word, Mapping)
        ]
        for segment in segments[1:]:
            segment_start = float(segment["start_ms"]) / 1000
            proposed_start = max(current_start, segment_start - EDGE_PADDING_SECONDS)
            trimmed = proposed_start - current_start
            removed_word_count = sum(
                1 for word in timeline_words if current_start <= float(word.get("start", -1)) < proposed_start
            )
            if (
                trimmed < MIN_TRIM_SECONDS or trimmed > MAX_TRIM_SECONDS
                or removed_word_count > MAX_REMOVED_WORDS
                or clip_end - proposed_start < minimum_duration
            ):
                continue
            evidence = self._score(str(segment["text"]))
            alternatives.append({
                "segment": segment, "evidence": evidence, "proposed_start": proposed_start, "trimmed": trimmed,
                "removed_word_count": removed_word_count,
            })
        if not alternatives:
            return {
                **base, "usable": True, "changed": False, "proposed_start": round(current_start, 3),
                "trimmed_seconds": 0.0, "current_hook_score": current_evidence["score"],
                "current_reasons": current_evidence["reasons"],
                "message": "No later segment can become the opening while preserving this page's minimum clip duration. Nothing changed.",
            }
        best = max(alternatives, key=lambda item: (item["evidence"]["score"], -item["trimmed"]))
        improvement = int(best["evidence"]["score"]) - int(current_evidence["score"])
        if best["evidence"]["score"] < MIN_HOOK_SCORE or improvement < MIN_SCORE_IMPROVEMENT:
            return {
                **base, "usable": True, "changed": False, "proposed_start": round(current_start, 3),
                "trimmed_seconds": 0.0, "current_hook_score": current_evidence["score"],
                "proposed_hook_score": best["evidence"]["score"], "score_improvement": improvement,
                "current_reasons": current_evidence["reasons"], "proposed_reasons": best["evidence"]["reasons"],
                "message": "No later opening has materially stronger deterministic hook evidence. Nothing changed.",
            }
        proposed_start = float(best["proposed_start"])
        segment = best["segment"]
        return {
            **base,
            "usable": True, "changed": True, "proposed_start": round(proposed_start, 3),
            "trimmed_seconds": round(float(best["trimmed"]), 3), "removed_word_count": int(best["removed_word_count"]),
            "current_hook_score": int(current_evidence["score"]),
            "proposed_hook_score": int(best["evidence"]["score"]), "score_improvement": improvement,
            "current_reasons": current_evidence["reasons"], "proposed_reasons": best["evidence"]["reasons"],
            "segment_id": segment["id"], "segment_start": round(float(segment["start_ms"]) / 1000, 3),
            "speaker": segment.get("speaker_name") or segment.get("speaker_label"),
            "excerpt": str(best["evidence"]["text"])[:300],
            "message": (
                f"Found a later opening with hook evidence {best['evidence']['score']} versus {current_evidence['score']} and can trim {best['trimmed']:.1f} seconds. Nothing changed."
            ),
        }
