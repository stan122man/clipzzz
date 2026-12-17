from __future__ import annotations

import math
from typing import Any, Mapping

from ..db import Database
from .dead_air import DeadAirSuggestionError, DeadAirSuggestionService


ANALYZER_VERSION = "waveform-reaction-tail-v1"
MAX_LOOKAHEAD_SECONDS = 8.0
WINDOW_SECONDS = 0.20
MAX_BRIDGE_SECONDS = 0.55
MAX_INITIAL_WAIT_SECONDS = 0.60
MIN_EXTENSION_SECONDS = 0.50
AUDIBLE_P90_PEAK = 0.04
AUDIBLE_MAX_PEAK = 0.15
SPEECH_GUARD_SECONDS = 0.12
TRAILING_PAD_SECONDS = 0.22


class ReactionTailSuggestionError(RuntimeError):
    pass


class ReactionTailSuggestionService:
    """Read-only waveform evidence for extending a clip into an audible tail.

    This deliberately does not label the sound as laughter or identify its source.
    Timed speech immediately after the clip acts as a hard boundary so an extension
    does not silently pull the next exchange into the candidate.
    """

    def __init__(self, database: Database) -> None:
        self.database = database
        self.waveforms = DeadAirSuggestionService(database)

    def verify_waveform_fingerprint(self, candidate_id: str, expected: Mapping[str, Any]) -> None:
        try:
            self.waveforms.verify_waveform_fingerprint(candidate_id, expected)
        except DeadAirSuggestionError as exc:
            raise ReactionTailSuggestionError(str(exc).replace("dead-air preview", "reaction-tail preview")) from exc

    def _next_word_start(self, source_id: str, clip_end: float) -> float | None:
        row = self.database.query_one(
            """SELECT word.start_ms
               FROM transcripts transcript
               JOIN transcript_words word ON word.transcript_id=transcript.id
               WHERE transcript.source_id=? AND word.start_ms>=?
               ORDER BY word.start_ms LIMIT 1""",
            (source_id, int(math.ceil((clip_end + 0.08) * 1000))),
        )
        return float(row["start_ms"]) / 1000 if row else None

    def suggest(self, candidate_id: str, timeline: Mapping[str, Any]) -> dict[str, Any]:
        try:
            row = self.waveforms._context(candidate_id)
            waveform_path = self.waveforms._waveform_path(row)
            waveform_duration, peaks = self.waveforms._load_waveform(waveform_path)
        except DeadAirSuggestionError as exc:
            raise ReactionTailSuggestionError(str(exc).replace("removing dead air", "analysing the ending")) from exc

        clip_end = float(timeline["clip_end"])
        source_duration = min(float(row["duration_ms"]) / 1000, waveform_duration)
        analysis_end = min(source_duration, clip_end + MAX_LOOKAHEAD_SECONDS)
        next_word_start = self._next_word_start(str(row["source_id"]), clip_end)
        warnings = [
            "Waveform energy can be laughter, applause, music, noise, or another untranscribed sound; Clipzzz does not label it automatically.",
            "Timed speech after the clip is treated as a hard boundary so the next exchange is not pulled in silently.",
        ]
        if next_word_start is not None:
            analysis_end = min(analysis_end, max(clip_end, next_word_start - SPEECH_GUARD_SECONDS))
        inspected = max(0.0, analysis_end - clip_end)
        fingerprint = self.waveforms._fingerprint(waveform_path, row)
        base = {
            "analyzer_version": ANALYZER_VERSION,
            "read_only": True,
            "waveform_fingerprint": fingerprint,
            "clip_end": round(clip_end, 3),
            "next_speech_seconds": round(next_word_start - clip_end, 3) if next_word_start is not None else None,
            "inspected_seconds": round(inspected, 3),
            "warnings": warnings,
        }
        if inspected < MIN_EXTENSION_SECONDS:
            return {
                **base,
                "usable": True,
                "changed": False,
                "audible_seconds": 0.0,
                "proposed_end": round(clip_end, 3),
                "extension_seconds": 0.0,
                "message": "Timed speech or the source boundary begins too soon for a safe reaction-tail extension. Nothing changed.",
            }

        peak_offset, peak_duration, active_peaks = self.waveforms._precise_peaks_for_window(
            row, max(0.0, clip_end - 5.0), analysis_end, waveform_duration, peaks,
        )
        audible_windows: list[tuple[float, float]] = []
        cursor = clip_end
        while cursor < analysis_end - .001:
            window_end = min(analysis_end, cursor + WINDOW_SECONDS)
            samples = self.waveforms._range_peaks(cursor, window_end, peak_duration, active_peaks, offset=peak_offset)
            p90 = self.waveforms._percentile(samples, .90)
            if p90 >= AUDIBLE_P90_PEAK or max(samples) >= AUDIBLE_MAX_PEAK:
                audible_windows.append((cursor, window_end))
            cursor = window_end

        if not audible_windows or audible_windows[0][0] - clip_end > MAX_INITIAL_WAIT_SECONDS:
            return {
                **base,
                "usable": True,
                "changed": False,
                "audible_seconds": 0.0,
                "proposed_end": round(clip_end, 3),
                "extension_seconds": 0.0,
                "message": "No immediate audible tail was found after this clip. Nothing changed.",
            }

        connected = [audible_windows[0]]
        for window in audible_windows[1:]:
            if window[0] - connected[-1][1] > MAX_BRIDGE_SECONDS:
                break
            connected.append(window)
        last_audible_end = connected[-1][1]
        proposed_end = min(analysis_end, last_audible_end + TRAILING_PAD_SECONDS)
        extension = proposed_end - clip_end
        audible_seconds = sum(end - start for start, end in connected)
        if extension < MIN_EXTENSION_SECONDS:
            proposed_end = clip_end
            extension = 0.0
        return {
            **base,
            "usable": True,
            "changed": extension > 0,
            "audible_seconds": round(audible_seconds, 3),
            "proposed_end": round(proposed_end, 3),
            "extension_seconds": round(extension, 3),
            "speech_boundary_limited": next_word_start is not None and analysis_end < min(source_duration, clip_end + MAX_LOOKAHEAD_SECONDS) - .001,
            "source_boundary_limited": source_duration < clip_end + MAX_LOOKAHEAD_SECONDS - .001,
            "message": (
                f"Found {audible_seconds:.1f} seconds of immediate untranscribed audio and can extend the ending by {extension:.1f} seconds. Nothing changed."
                if extension > 0 else "No safe audible reaction-tail extension was found. Nothing changed."
            ),
        }
