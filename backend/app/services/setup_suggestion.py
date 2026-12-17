from __future__ import annotations

import hashlib
from typing import Any, Mapping

from ..db import Database
from ..domain import canonical_json


ANALYZER_VERSION = "transcript-previous-exchange-v1"
MAX_LOOKBACK_SECONDS = 15.0
MAX_GAP_SECONDS = 3.0
EDGE_PADDING_SECONDS = 0.15
MIN_EXTENSION_SECONDS = 0.40


class SetupSuggestionError(RuntimeError):
    pass


class SetupSuggestionService:
    """Read-only transcript-boundary evidence for including prior setup."""

    def __init__(self, database: Database) -> None:
        self.database = database

    def _context(self, candidate_id: str) -> dict[str, Any]:
        row = self.database.query_one(
            """SELECT c.id,c.source_id,c.profile_id,c.title,s.duration_ms,t.id AS transcript_id
               FROM clip_candidates c
               JOIN sources s ON s.id=c.source_id
               LEFT JOIN transcripts t ON t.source_id=s.id
               WHERE c.id=?""",
            (candidate_id,),
        )
        if not row:
            raise SetupSuggestionError("candidate not found")
        if not row.get("transcript_id"):
            raise SetupSuggestionError("the source transcript is unavailable; resume transcription before suggesting setup")
        return row

    def _segments(self, transcript_id: str, current_start: float) -> list[dict[str, Any]]:
        earliest = max(0, int(round((current_start - MAX_LOOKBACK_SECONDS) * 1000)))
        latest = int(round(current_start * 1000))
        return self.database.query_all(
            """SELECT segment.id,segment.ordinal,segment.start_ms,segment.end_ms,segment.text,
                      speaker.label AS speaker_label,COALESCE(speaker.display_name,speaker.label) AS speaker_name
               FROM transcript_segments segment
               LEFT JOIN speakers speaker ON speaker.id=segment.speaker_id
               WHERE segment.transcript_id=? AND segment.start_ms<? AND segment.end_ms>=?
               ORDER BY segment.start_ms,segment.ordinal""",
            (transcript_id, latest, earliest),
        )

    def _fingerprint(self, transcript_id: str, current_start: float, segments: list[Mapping[str, Any]]) -> str:
        segment_evidence = [
            {
                "id": row["id"], "ordinal": row["ordinal"], "start_ms": row["start_ms"],
                "end_ms": row["end_ms"], "text": row["text"], "speaker_label": row.get("speaker_label"),
            }
            for row in segments
        ]
        earliest = max(0, int(round((current_start - MAX_LOOKBACK_SECONDS) * 1000)))
        latest = int(round(current_start * 1000))
        word_evidence = self.database.query_all(
            """SELECT id,ordinal,start_ms,end_ms,text,segment_id,speaker_id
               FROM transcript_words WHERE transcript_id=? AND end_ms>=? AND start_ms<=? ORDER BY ordinal""",
            (transcript_id, earliest, latest),
        )
        return hashlib.sha256(canonical_json({
            "segments": segment_evidence, "words": word_evidence,
        }).encode("utf-8")).hexdigest()

    def verify_transcript_fingerprint(self, candidate_id: str, current_start: float, expected: str) -> None:
        context = self._context(candidate_id)
        segments = self._segments(str(context["transcript_id"]), current_start)
        if self._fingerprint(str(context["transcript_id"]), current_start, segments) != expected:
            raise SetupSuggestionError("transcript setup evidence changed after analysis; create a new setup preview")

    def suggest(self, candidate_id: str, timeline: Mapping[str, Any]) -> dict[str, Any]:
        context = self._context(candidate_id)
        current_start = float(timeline["clip_start"])
        segments = self._segments(str(context["transcript_id"]), current_start)
        fingerprint = self._fingerprint(str(context["transcript_id"]), current_start, segments)
        warnings = [
            "Transcript segments are approximate speech boundaries; review the added setup before confirming.",
            "Clipzzz includes only saved transcript words already present in this clip's caption buffer.",
        ]
        base = {
            "analyzer_version": ANALYZER_VERSION,
            "read_only": True,
            "current_start": round(current_start, 3),
            "transcript_fingerprint": fingerprint,
            "warnings": warnings,
        }
        if not segments:
            return {
                **base, "usable": True, "changed": False, "proposed_start": round(current_start, 3),
                "extension_seconds": 0.0, "message": "No preceding transcript segment was found within 15 seconds. Nothing changed.",
            }

        previous = segments[-1]
        previous_start = float(previous["start_ms"]) / 1000
        previous_end = float(previous["end_ms"]) / 1000
        gap = max(0.0, current_start - previous_end)
        if gap > MAX_GAP_SECONDS:
            return {
                **base, "usable": True, "changed": False, "proposed_start": round(current_start, 3),
                "extension_seconds": 0.0, "gap_seconds": round(gap, 3),
                "message": "The preceding transcript segment is separated by too much silence for an automatic setup suggestion. Nothing changed.",
            }

        proposed_start = max(0.0, previous_start - EDGE_PADDING_SECONDS)
        extension = current_start - proposed_start
        if extension < MIN_EXTENSION_SECONDS:
            return {
                **base, "usable": True, "changed": False, "proposed_start": round(current_start, 3),
                "extension_seconds": 0.0, "gap_seconds": round(gap, 3),
                "message": "The preceding transcript segment is already substantially inside this clip. Nothing changed.",
            }

        word_rows = self.database.query_all(
            """SELECT id FROM transcript_words
               WHERE transcript_id=? AND end_ms>=? AND start_ms<=? ORDER BY ordinal""",
            (context["transcript_id"], int(round(proposed_start * 1000)), int(round(current_start * 1000))),
        )
        timeline_word_ids = {
            str(word.get("id")) for word in (timeline.get("captions", {}).get("words", []) or [])
            if isinstance(word, Mapping) and word.get("id")
        }
        missing_words = [str(row["id"]) for row in word_rows if str(row["id"]) not in timeline_word_ids]
        if missing_words:
            return {
                **base, "usable": False, "changed": False, "proposed_start": round(current_start, 3),
                "extension_seconds": 0.0,
                "message": "The previous exchange falls outside this clip's caption buffer, so Clipzzz will not extend it automatically. Nothing changed.",
            }

        return {
            **base,
            "usable": True,
            "changed": True,
            "proposed_start": round(proposed_start, 3),
            "extension_seconds": round(extension, 3),
            "gap_seconds": round(gap, 3),
            "segment_id": previous["id"],
            "segment_start": round(previous_start, 3),
            "segment_end": round(previous_end, 3),
            "speaker": previous.get("speaker_name") or previous.get("speaker_label"),
            "excerpt": " ".join(str(previous["text"]).split())[:300],
            "added_word_count": len(word_rows),
            "message": (
                f"Found one preceding transcript segment with {len(word_rows)} saved words and can add {extension:.1f} seconds of setup. Nothing changed."
            ),
        }
