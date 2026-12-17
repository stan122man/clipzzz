from __future__ import annotations

import array
import hashlib
import json
import math
import wave
from pathlib import Path
from typing import Any, Mapping

from ..db import Database


ANALYZER_VERSION = "waveform-transcript-silence-v1"
MIN_GAP_SECONDS = 0.60
EDGE_PADDING_SECONDS = 0.14
MIN_CUT_SECONDS = 0.20
MAX_NEW_CUTS = 80
SILENT_P90_PEAK = 0.025
SILENT_MAX_PEAK = 0.12


class DeadAirSuggestionError(RuntimeError):
    pass


class DeadAirSuggestionService:
    """Read-only transcript/waveform analysis that proposes conservative silence cuts."""

    def __init__(self, database: Database) -> None:
        self.database = database

    def _context(self, candidate_id: str) -> dict[str, Any]:
        row = self.database.query_one(
            """SELECT c.id,c.title,c.profile_id,c.source_id,c.status,
                      s.waveform_path,s.audio_path,s.sha256,s.duration_ms
               FROM clip_candidates c JOIN sources s ON s.id=c.source_id WHERE c.id=?""",
            (candidate_id,),
        )
        if not row:
            raise DeadAirSuggestionError("candidate not found")
        return row

    @staticmethod
    def _waveform_path(row: Mapping[str, Any]) -> Path:
        path = Path(str(row.get("waveform_path") or ""))
        if not path.is_file():
            raise DeadAirSuggestionError("the source waveform is unavailable; resume source processing before removing dead air")
        if path.stat().st_size > 20_000_000:
            raise DeadAirSuggestionError("the stored waveform is unexpectedly large; rebuild source processing before analysis")
        return path.resolve()

    @staticmethod
    def _fingerprint(path: Path, row: Mapping[str, Any]) -> dict[str, Any]:
        stat = path.stat()
        return {
            "path_token": hashlib.sha256(str(path).casefold().encode("utf-8")).hexdigest(),
            "size_bytes": int(stat.st_size),
            "mtime_ns": int(stat.st_mtime_ns),
            "source_sha256": str(row.get("sha256") or ""),
        }

    def verify_waveform_fingerprint(self, candidate_id: str, expected: Mapping[str, Any]) -> None:
        row = self._context(candidate_id)
        path = self._waveform_path(row)
        if self._fingerprint(path, row) != dict(expected):
            raise DeadAirSuggestionError("source waveform changed after analysis; create a new dead-air preview")

    @staticmethod
    def _load_waveform(path: Path) -> tuple[float, list[float]]:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            duration = float(payload["duration"])
            raw_peaks = payload["peaks"]
        except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
            raise DeadAirSuggestionError("the stored waveform is invalid; rebuild source processing before analysis") from exc
        if not math.isfinite(duration) or duration <= 0 or not isinstance(raw_peaks, list) or not raw_peaks:
            raise DeadAirSuggestionError("the stored waveform is invalid; rebuild source processing before analysis")
        if len(raw_peaks) > 200_000:
            raise DeadAirSuggestionError("the stored waveform contains too many samples")
        peaks: list[float] = []
        for value in raw_peaks:
            try:
                peak = float(value)
            except (TypeError, ValueError) as exc:
                raise DeadAirSuggestionError("the stored waveform contains invalid samples") from exc
            if not math.isfinite(peak) or peak < 0 or peak > 1:
                raise DeadAirSuggestionError("the stored waveform contains invalid samples")
            peaks.append(peak)
        return duration, peaks

    @staticmethod
    def _range_peaks(
        start: float,
        end: float,
        duration: float,
        peaks: list[float],
        *,
        offset: float = 0.0,
    ) -> list[float]:
        rel_start = max(0.0, start - offset)
        rel_end = max(rel_start, end - offset)
        scale = len(peaks) / max(1e-6, duration)
        first = max(0, min(len(peaks) - 1, int(math.floor(rel_start * scale))))
        last = max(first + 1, min(len(peaks), int(math.ceil(rel_end * scale))))
        return peaks[first:last]

    @staticmethod
    def _precise_peaks_for_window(
        row: Mapping[str, Any],
        window_start: float,
        window_end: float,
        waveform_duration: float,
        waveform_peaks: list[float],
        *,
        bin_seconds: float = 0.025,
    ) -> tuple[float, float, list[float]]:
        """Use 25ms peaks directly from transcription.wav when waveform.json is too coarse.

        A 2,400-point whole-episode waveform has 1.5-3.0s buckets on 1-2h podcasts,
        which causes adjacent speech to pollute 0.2-0.6s pause/tail checks.
        Returns (offset_s, span_duration_s, peaks).
        """
        bucket_s = waveform_duration / max(1, len(waveform_peaks))
        if bucket_s <= 0.15:
            return 0.0, waveform_duration, waveform_peaks
        audio_raw = str(row.get("audio_path") or "").strip()
        audio_path = Path(audio_raw) if audio_raw else None
        if audio_path is None or not audio_path.is_file():
            return 0.0, waveform_duration, waveform_peaks
        try:
            with wave.open(str(audio_path), "rb") as wav:
                rate = wav.getframerate()
                channels = wav.getnchannels()
                width = wav.getsampwidth()
                total_frames = wav.getnframes()
                if rate <= 0 or width != 2 or channels < 1 or total_frames <= 0:
                    return 0.0, waveform_duration, waveform_peaks
                start_frame = max(0, min(total_frames, int(math.floor(max(0.0, window_start) * rate))))
                end_frame = max(start_frame, min(total_frames, int(math.ceil(max(0.0, window_end) * rate))))
                frame_count = end_frame - start_frame
                if frame_count < max(1, int(rate * bin_seconds)):
                    return 0.0, waveform_duration, waveform_peaks
                wav.setpos(start_frame)
                raw = wav.readframes(frame_count)
            samples = array.array("h")
            samples.frombytes(raw)
            bin_frames = max(1, int(round(rate * bin_seconds)))
            bin_samples = bin_frames * channels
            raw_bins: list[float] = []
            max_peak = 0.0
            for idx in range(0, len(samples), bin_samples):
                chunk = samples[idx : idx + bin_samples]
                if not chunk:
                    break
                peak = max(abs(min(chunk)), abs(max(chunk))) / 32768.0
                if peak > max_peak:
                    max_peak = peak
                raw_bins.append(peak)
            if not raw_bins:
                return 0.0, waveform_duration, waveform_peaks
            # Normalize gently so quiet podcasts still map cleanly to [0, 1] without amplifying pure silence.
            norm = max(0.25, max_peak)
            normalized = [min(1.0, val / norm) for val in raw_bins]
            actual_offset = start_frame / rate
            actual_duration = (len(samples) / channels) / rate
            return actual_offset, actual_duration, normalized
        except (OSError, wave.Error, ValueError):
            return 0.0, waveform_duration, waveform_peaks

    @staticmethod
    def _percentile(values: list[float], fraction: float) -> float:
        ordered = sorted(values)
        index = max(0, min(len(ordered) - 1, int(math.ceil(len(ordered) * fraction)) - 1))
        return ordered[index]

    def suggest(self, candidate_id: str, timeline: Mapping[str, Any]) -> dict[str, Any]:
        row = self._context(candidate_id)
        waveform_path = self._waveform_path(row)
        waveform_duration, peaks = self._load_waveform(waveform_path)
        clip_start = float(timeline["clip_start"])
        clip_end = float(timeline["clip_end"])
        clip_duration = clip_end - clip_start
        peak_offset, peak_duration, active_peaks = self._precise_peaks_for_window(
            row, clip_start, clip_end, waveform_duration, peaks,
        )
        words_raw = timeline.get("captions", {}).get("words", []) if isinstance(timeline.get("captions"), Mapping) else []
        words = sorted(
            (
                {"start": float(word["start"]), "end": float(word["end"])}
                for word in words_raw
                if isinstance(word, Mapping)
                and word.get("start") is not None
                and word.get("end") is not None
                and float(word["end"]) >= clip_start
                and float(word["start"]) <= clip_end
            ),
            key=lambda word: (word["start"], word["end"]),
        )
        existing = [dict(cut) for cut in timeline.get("cuts", []) or [] if isinstance(cut, Mapping)]
        warnings = [
            "Only low-energy gaps between timed transcript words are proposed; speech and audible reactions are preserved.",
            "Overlapping dialogue and imperfect word timing can hide a pause, so review every proposed cut before confirming.",
        ]
        if len(words) < 2:
            return {
                "analyzer_version": ANALYZER_VERSION,
                "usable": False,
                "changed": False,
                "read_only": True,
                "proposed_cuts": existing,
                "new_cuts": [],
                "warnings": warnings,
                "message": "This clip has too little word-timed transcript evidence for automatic dead-air removal. Nothing changed.",
                "waveform_fingerprint": self._fingerprint(waveform_path, row),
            }

        new_cuts: list[dict[str, Any]] = []
        examined_gaps = 0
        audible_gaps = 0
        running_end = words[0]["end"]
        for current in words[1:]:
            gap_start = max(clip_start, running_end)
            gap_end = min(clip_end, current["start"])
            running_end = max(running_end, current["end"])
            if gap_end - gap_start < MIN_GAP_SECONDS:
                continue
            examined_gaps += 1
            cut_start = round(gap_start + EDGE_PADDING_SECONDS, 3)
            cut_end = round(gap_end - EDGE_PADDING_SECONDS, 3)
            if cut_end - cut_start < MIN_CUT_SECONDS:
                continue
            samples = self._range_peaks(cut_start, cut_end, peak_duration, active_peaks, offset=peak_offset)
            p90 = self._percentile(samples, .90)
            maximum = max(samples)
            if p90 > SILENT_P90_PEAK or maximum > SILENT_MAX_PEAK:
                audible_gaps += 1
                continue
            if any(cut_start < float(cut["end"]) - .001 and cut_end > float(cut["start"]) + .001 for cut in existing):
                continue
            new_cuts.append({
                "id": f"cut-auto-{len(new_cuts) + 1}-{int(round(cut_start * 1000))}",
                "start": cut_start,
                "end": cut_end,
                "source": "agent",
            })
            if len(new_cuts) >= MAX_NEW_CUTS:
                warnings.append(f"The preview was capped at {MAX_NEW_CUTS} new cuts for safe review.")
                break

        # Keep a meaningful playable result even on badly timed transcripts.
        allowed_removed = max(0.0, clip_duration - .5 - sum(float(c["end"]) - float(c["start"]) for c in existing))
        bounded: list[dict[str, Any]] = []
        removed = 0.0
        for cut in new_cuts:
            duration = float(cut["end"]) - float(cut["start"])
            if removed + duration > allowed_removed + .001:
                break
            bounded.append(cut)
            removed += duration
        new_cuts = bounded
        proposed = sorted(existing + new_cuts, key=lambda cut: (float(cut["start"]), float(cut["end"])))
        return {
            "analyzer_version": ANALYZER_VERSION,
            "usable": True,
            "changed": bool(new_cuts),
            "read_only": True,
            "waveform_fingerprint": self._fingerprint(waveform_path, row),
            "proposed_cuts": proposed,
            "new_cuts": new_cuts,
            "existing_cut_count": len(existing),
            "new_cut_count": len(new_cuts),
            "examined_gap_count": examined_gaps,
            "audible_gap_count": audible_gaps,
            "removed_seconds": round(removed, 3),
            "duration_before": round(clip_duration - sum(float(c["end"]) - float(c["start"]) for c in existing), 3),
            "duration_after": round(clip_duration - sum(float(c["end"]) - float(c["start"]) for c in proposed), 3),
            "warnings": warnings,
            "message": (
                f"Found {len(new_cuts)} conservative low-energy pause cut{'s' if len(new_cuts) != 1 else ''}. Nothing changed."
                if new_cuts else "No additional low-energy dead air was found. Nothing changed."
            ),
        }
