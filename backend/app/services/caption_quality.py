from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any, Callable

from ..config import AppConfig
from .media import CancelledError
from .transcription import TranscriptResult, TranscriptWord, TranscriptionError, _normalize, _validate_result


def quality_report(words: list[TranscriptWord], unaligned: list[int] = ()) -> dict[str, Any]:
    issues = []
    unaligned_set = set(unaligned)
    for index, word in enumerate(words):
        reasons = []
        if word.ordinal in unaligned_set:
            reasons.append("timing estimated between neighbouring words; replay to check")
        if word.confidence is not None and word.confidence < .65:
            reasons.append("uncertain speech")
        if word.end_ms - word.start_ms < 40:
            reasons.append("very short timing")
        if word.end_ms - word.start_ms > 2000:
            reasons.append("stretched timing")
        if index >= 3 and len({_normalize(w.text) for w in words[index-3:index+1]}) == 1:
            reasons.append("possible repetition")
        if reasons:
            issues.append({"ordinal": word.ordinal, "start": word.start_ms / 1000, "end": word.end_ms / 1000,
                           "text": word.text, "reasons": reasons})
    return {"word_count": len(words), "review_count": len(issues), "issues": issues,
            "note": "Review hints, not measured accuracy. Clear-sounding mistakes may not be flagged."}


def uncovered_speech(words: list[TranscriptWord], speech: list[tuple[float, float]]) -> list[dict[str, Any]]:
    """Flag, never fill, speech-detector regions with no caption coverage."""
    coverage = sorted((w.start_ms/1000-.12, w.end_ms/1000+.12) for w in words)
    gaps = []
    cursor = 0
    for start, end in speech:
        while cursor < len(coverage) and coverage[cursor][1] < start:
            cursor += 1
        position = start
        idx = cursor
        while idx < len(coverage):
            a, b = coverage[idx]
            if a > end:
                break
            if a - position >= .5:
                gaps.append((position, min(a, end)))
            position = max(position, b)
            idx += 1
        if end-position >= .5:
            gaps.append((position, end))
    return [{"ordinal": -1, "text": "Possible missing speech", "start": round(a, 3), "end": round(b, 3),
             "reasons": ["speech detected without words; replay to check"]} for a,b in gaps]


def speech_regions(audio: Path, cancelled: Callable[[], bool]) -> list[tuple[float, float]]:
    import wave
    import numpy as np
    from faster_whisper.vad import get_speech_timestamps, VadOptions
    if cancelled():
        raise CancelledError("Caption review cancelled")
    with wave.open(str(audio), "rb") as wav:
        if wav.getframerate() != 16000 or wav.getnchannels() != 1 or wav.getsampwidth() != 2:
            raise TranscriptionError("Speech coverage requires 16 kHz mono PCM16 audio")
        samples = np.frombuffer(wav.readframes(wav.getnframes()), dtype=np.int16).astype(np.float32) / 32768
    speech = get_speech_timestamps(samples, VadOptions(min_speech_duration_ms=100, min_silence_duration_ms=250, speech_pad_ms=0))
    if cancelled():
        raise CancelledError("Caption review cancelled")
    return [(s["start"]/16000, s["end"]/16000) for s in speech]


def audit_audio(result: TranscriptResult, audio: Path, cancelled: Callable[[], bool]) -> dict[str, Any]:
    report = quality_report(result.words, result.metadata.get("alignment", {}).get("unaligned_ordinals", []))
    speech = speech_regions(audio, cancelled)
    report["issues"].extend(uncovered_speech(result.words, speech))
    for i in stranded_pause_words(result.words, speech):
        word = result.words[i]
        report["issues"].append({"ordinal": word.ordinal, "text": word.text,
            "start": word.start_ms / 1000, "end": word.end_ms / 1000,
            "reasons": ["word timed inside a pause; replay to check early subtitle"]})
    report["issues"].sort(key=lambda issue: issue["start"])
    report["review_count"] = len(report["issues"])
    report["speech_coverage_checked"] = True
    return report


def alignment_segments(words: list[TranscriptWord]) -> list[dict[str, Any]]:
    """Keep pause-adjacent words together so the aligner can cross bad ASR gaps.

    A hard split at every 800 ms pause stranded early words in audio windows
    that ended before they were actually spoken. Bound work by ~30 seconds,
    choosing a sentence boundary where possible, not a guessed silence.
    """
    segments = []
    group: list[TranscriptWord] = []
    for word in words:
        if group and (word.end_ms - group[0].start_ms > 30000 or
                      (group[-1].end_ms - group[0].start_ms >= 15000 and
                       group[-1].text.rstrip().endswith((".", "!", "?")))):
            segments.append({"start": max(0, group[0].start_ms / 1000 - .25),
                             "end": group[-1].end_ms / 1000 + .25,
                             "text": " ".join(w.text for w in group)})
            group = []
        group.append(word)
    if group:
        segments.append({"start": max(0, group[0].start_ms / 1000 - .25),
                         "end": group[-1].end_ms / 1000 + .25,
                         "text": " ".join(w.text for w in group)})
    return segments


def stranded_pause_words(words: list[TranscriptWord], speech: list[tuple[float, float]]) -> list[int]:
    """Conservative review candidates, NEVER inferred replacement timings."""
    from bisect import bisect_left
    ends = [end for _, end in speech]
    indexes = []
    for i, (word, following) in enumerate(zip(words, words[1:])):
        if not 0 < word.end_ms - word.start_ms <= 2500 or following.start_ms - word.end_ms < 1000:
            continue
        start, end = word.start_ms / 1000, word.end_ms / 1000
        cursor = bisect_left(ends, start)
        overlap = 0.
        while cursor < len(speech) and speech[cursor][0] < end:
            a, b = speech[cursor]
            overlap += max(0., min(end, b) - max(start, a))
            cursor += 1
        # A short background noise can fool VAD inside a stretched word.
        # Flag such timings for phonetic verification, never move on VAD alone.
        if overlap < .03 or (end - start >= 1.0 and overlap < (end - start) * .3):
            indexes.append(i)
    return indexes


def repair_pause_timings(result: TranscriptResult, audio: Path, config: AppConfig,
                         cancelled: Callable[[], bool]) -> TranscriptResult:
    """Sparse audio alignment during import, never during playback/save/export.

    Speech detection only finds suspects. A confident phonetic alignment must
    confirm the actual word, in context, before any timestamps are changed.
    Optional-runtime failures keep the transcript usable and report the skip.
    """
    if not any(b.start_ms - a.end_ms >= 1000 for a, b in zip(result.words, result.words[1:])):
        return result
    try:
        speech = speech_regions(audio, cancelled)
        indexes = stranded_pause_words(result.words, speech)
        if not indexes:
            return replace(result, metadata={**result.metadata, "pause_timing": {"checked": True, "repaired_words": 0}})
        ranges = []
        for i in indexes:
            lo, hi = max(0, i - 2), min(len(result.words), i + 7)
            # Context remains short even at a long scene break.
            while hi > i + 2 and result.words[hi-1].end_ms - result.words[lo].start_ms > 20000:
                hi -= 1
            if ranges and lo <= ranges[-1][1]:
                ranges[-1] = (ranges[-1][0], max(hi, ranges[-1][1]))
            else:
                ranges.append((lo, hi))
        segments = [segment for lo, hi in ranges for segment in alignment_segments(result.words[lo:hi])]
        aligned = align_result(result, audio, config, cancelled, segments=segments, minimum_score=.65, cpu_only=True)
        uncertain = set(aligned.metadata["alignment"]["unaligned_ordinals"])
        words = list(result.words)
        repaired = 0
        for i in indexes:
            new = aligned.words[i]
            if new.ordinal in uncertain or not 500 <= new.start_ms - words[i].start_ms <= 10000:
                continue
            if not 40 <= new.end_ms - new.start_ms <= 1000:
                continue
            # Quiet consonants can precede VAD onset; require nearby real voice.
            if not any(a - .25 <= new.start_ms / 1000 <= b for a, b in speech):
                continue
            # Repair the next word too only if needed to maintain spoken order.
            block = [new]
            j = i + 1
            while j < len(words) and block[-1].end_ms > words[j].start_ms and j <= i + 3:
                neighbor = aligned.words[j]
                if neighbor.ordinal in uncertain or neighbor.start_ms < block[-1].end_ms:
                    break
                if j + 1 < len(words):
                    next_start = words[j+1].start_ms
                    if 0 < neighbor.end_ms - next_start <= 150 and next_start - neighbor.start_ms >= 40:
                        neighbor = replace(neighbor, end_ms=next_start)
                block.append(neighbor)
                j += 1
            if j >= len(words) or block[-1].end_ms > words[j].start_ms:
                continue
            if words[j].start_ms - block[-1].end_ms > 750:
                continue
            if i and words[i-1].end_ms > new.start_ms:
                continue
            words[i:j] = block
            repaired += len(block)
        _validate_result(result.segments, words)
        return replace(result, words=words, metadata={**result.metadata, "pause_timing": {
            "checked": True, "suspect_words": len(indexes), "repaired_words": repaired}})
    except CancelledError:
        raise
    except (TranscriptionError, OSError, ImportError, ValueError) as exc:
        return replace(result, metadata={**result.metadata, "pause_timing": {
            "checked": False, "note": "Pause timing check unavailable; original timings kept: " + str(exc)[:300]}})


MINIMUM_WORD_SPACING = .07


def _alignment_python() -> Path:
    default = Path(__file__).resolve().parents[3] / ".venv-alignment" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    return Path(os.getenv("STANLEY_ALIGNMENT_PYTHON", str(default)))


def _alignment_fraction(progress_file: Path) -> float | None:
    """How far the aligner has got ("done total"), or None while it has not said."""
    try:
        done, total = (int(part) for part in progress_file.read_text(encoding="utf-8").split()[:2])
    except (OSError, ValueError):
        return None      # not written yet, or caught mid-write: ask again next time
    return max(0.0, min(1.0, done / total)) if total > 0 else None


def _run_alignment(audio: Path, language: str, segments: list[dict[str, Any]], config: AppConfig,
                   cancelled: Callable[[], bool], cpu_only: bool,
                   progress: Callable[[float], None] | None = None) -> list[dict[str, Any]]:
    """Run the isolated phonetic aligner and return its ordered word list."""
    python = _alignment_python()
    if not python.is_file():
        raise TranscriptionError("Polish subtitles needs the local alignment runtime. See backend/README.md; the old captions were kept.")
    config.cache_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="caption-align-", dir=config.cache_dir) as directory:
        request, output, log = (Path(directory) / name for name in ("request.json", "result.json", "worker.log"))
        request.write_text(json.dumps({"audio": str(audio.resolve()), "language": language, "segments": segments, "cpu_only": cpu_only}), encoding="utf-8")
        with log.open("w", encoding="utf-8") as stream:
            process = subprocess.Popen([str(python), str(Path(__file__).with_name("alignment_worker.py")), str(request), str(output)], stdout=stream, stderr=stream,
                                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0))
            reported = -1.0
            try:
                while True:
                    if cancelled():
                        raise CancelledError("Caption alignment cancelled")
                    try:
                        process.wait(timeout=.5)
                        break
                    except subprocess.TimeoutExpired:
                        pass
                    if progress is not None:
                        # The worker counts the stretches it has really placed
                        # on the audio; minutes of work on a long episode.
                        fraction = _alignment_fraction(Path(directory) / "progress.txt")
                        if fraction is not None and fraction > reported:
                            reported = fraction
                            # Never 100% from here: the worker still has to hand its result back.
                            progress(min(fraction, .99))
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait()
        if process.returncode or not output.is_file():
            raise TranscriptionError("Local alignment failed; old captions were kept. " + log.read_text(encoding="utf-8")[-1200:])
        return json.loads(output.read_text(encoding="utf-8"))["word_segments"]


def spoken_token(text: str) -> str:
    """The sounds of a caption word, for the phonetic aligner.

    Punctuation is treated as a wildcard by the aligner and soaks up silence:
    'then...' was stretched 4.5 s across a pause and '..go' started 2 s early.
    """
    return re.sub(r"[^\w']+", "", text, flags=re.UNICODE).replace("_", "")


def retime_segments(words: list[TranscriptWord], tokens: list[str]) -> list[dict[str, Any]]:
    """Alignment windows for a full retime.

    Whisper word times run early (a median 170-240 ms on measured clips, far
    more after pauses), so a window ending 0.25 s after its last word could
    stop before that word was actually spoken. Leave room after each window.
    """
    segments = []
    group: list[int] = []

    def close() -> None:
        spoken = [tokens[i] for i in group if tokens[i]]
        if spoken:
            segments.append({"start": max(0, words[group[0]].start_ms / 1000 - .3),
                             "end": words[group[-1]].end_ms / 1000 + .8,
                             "text": " ".join(spoken)})

    for index, word in enumerate(words):
        if group and (word.end_ms - words[group[0]].start_ms > 30000 or
                      (words[group[-1]].end_ms - words[group[0]].start_ms >= 15000 and
                       words[group[-1]].text.rstrip().endswith((".", "!", "?")))):
            close()
            group = []
        group.append(index)
    if group:
        close()
    return segments


def _snap_to_speech(start: float, end: float, speech: list[tuple[float, float]], starts: list[float]) -> tuple[float, float]:
    """Pull a word that the aligner stretched over silence onto its speech."""
    from bisect import bisect_right
    cursor = max(0, bisect_right(starts, start) - 1)
    inside = [(max(a, start), min(b, end)) for a, b in speech[cursor:cursor + 8] if b > start and a < end]
    if not inside:
        return start, end
    first, last = inside[0][0], inside[-1][1]
    # Only clear silences move a word: detector edges are not sample-exact.
    if first - start >= .15:
        start = first
    if end - last >= .25:
        end = last + .05
    return (start, end) if end - start >= .04 else (start, start + .04)


def retime_result(result: TranscriptResult, audio: Path, config: AppConfig, cancelled: Callable[[], bool], *,
                  cpu_only: bool = False, speech: list[tuple[float, float]] | None = None,
                  progress: Callable[[float], None] | None = None) -> tuple[TranscriptResult, dict[int, float]]:
    """Give every word the time it is actually spoken.

    Every aligned word is used, including low-scoring ones: a phonetic match
    bounded by its neighbours is still far closer than Whisper's early
    estimate. Words the aligner cannot place are spread between the words
    either side rather than left at their early time. Wording never changes.
    Returns the retimed transcript and each aligned ordinal's match score.
    """
    from difflib import SequenceMatcher
    words = list(result.words)
    if not words:
        return result, {}
    tokens = [spoken_token(word.text) for word in words]
    segments = retime_segments(words, tokens)
    if not segments:
        return result, {}
    # Passed only when someone is listening, so a stand-in aligner with the
    # original six arguments still fits.
    aligned = _run_alignment(audio, result.language, segments, config, cancelled, cpu_only,
                             **({"progress": progress} if progress is not None else {}))
    # Match per segment (O(N)) for long multi-segment episodes rather than O(N^2) whole-episode SequenceMatcher.
    timed: list[tuple[float, float, float] | None] = [None] * len(words)
    if len(segments) <= 1:
        matcher = SequenceMatcher(
            None,
            [_normalize(token) for token in tokens],
            [_normalize(item["word"]) for item in aligned],
            autojunk=False,
        )
        for block in matcher.get_matching_blocks():
            for offset in range(block.size):
                index = block.a + offset
                item = aligned[block.b + offset]
                if not tokens[index] or "start" not in item or "end" not in item or item["end"] <= item["start"]:
                    continue
                timed[index] = (float(item["start"]), float(item["end"]), float(item.get("score") or 0.))
    else:
        # Recompute exact word index slices matching retime_segments().
        seg_ranges: list[tuple[int, int, float]] = []
        grp_start = 0
        for idx, word in enumerate(words):
            if idx > grp_start and (
                word.end_ms - words[grp_start].start_ms > 30000
                or (
                    words[idx - 1].end_ms - words[grp_start].start_ms >= 15000
                    and words[idx - 1].text.rstrip().endswith((".", "!", "?"))
                )
            ):
                if any(tokens[i] for i in range(grp_start, idx)):
                    seg_ranges.append((grp_start, idx, words[idx - 1].end_ms / 1000 + .8))
                grp_start = idx
        if grp_start < len(words) and any(tokens[i] for i in range(grp_start, len(words))):
            seg_ranges.append((grp_start, len(words), words[-1].end_ms / 1000 + .8))

        aligned_cursor = 0
        for w_start, w_end, seg_end in seg_ranges:
            seg_spoken = sum(1 for i in range(w_start, w_end) if tokens[i])
            aligned_end_idx = aligned_cursor
            hard_cap = min(len(aligned), aligned_cursor + seg_spoken + 40)
            past_count = 0
            while aligned_end_idx < hard_cap:
                item_start = aligned[aligned_end_idx].get("start")
                if item_start is not None and float(item_start) > seg_end + 5.0:
                    past_count += 1
                    if past_count >= 3:
                        aligned_end_idx -= past_count - 1
                        break
                else:
                    past_count = 0
                aligned_end_idx += 1
            if aligned_end_idx > aligned_cursor:
                seg_tokens = [_normalize(tokens[i]) for i in range(w_start, w_end)]
                seg_aligned = [_normalize(aligned[j]["word"]) for j in range(aligned_cursor, aligned_end_idx)]
                matcher = SequenceMatcher(None, seg_tokens, seg_aligned, autojunk=False)
                last_matched_b = aligned_cursor
                for block in matcher.get_matching_blocks():
                    if block.size > 0:
                        last_matched_b = max(last_matched_b, aligned_cursor + block.b + block.size)
                    for offset in range(block.size):
                        index = w_start + block.a + offset
                        item = aligned[aligned_cursor + block.b + offset]
                        if not tokens[index] or "start" not in item or "end" not in item or item["end"] <= item["start"]:
                            continue
                        timed[index] = (float(item["start"]), float(item["end"]), float(item.get("score") or 0.))
                aligned_cursor = max(aligned_cursor, last_matched_b)
    # Spoken order is fixed. Where two alignments cross, keep the surer one.
    kept: list[int] = []
    for index, value in enumerate(timed):
        if value is None:
            continue
        while kept and timed[kept[-1]][0] > value[0]:  # type: ignore[index]
            if timed[kept[-1]][2] >= value[2]:  # type: ignore[index]
                timed[index] = value = None
                break
            timed[kept.pop()] = None
        if value is not None:
            kept.append(index)
    if not kept:
        raise TranscriptionError("Local alignment could not place these words; old captions were kept.")
    if speech is None:
        try:
            speech = speech_regions(audio, cancelled)
        except (TranscriptionError, OSError, ImportError, ValueError):
            speech = []
    speech_starts = [a for a, _ in speech]
    spans: list[tuple[float, float] | None] = [None] * len(words)
    for index in kept:
        start, end, _score = timed[index]  # type: ignore[misc]
        spans[index] = _snap_to_speech(start, end, speech, speech_starts) if speech else (start, end)
    # Unplaceable words (pure punctuation, crossed alignments) share the time
    # between their placed neighbours, in proportion to their length.
    index = 0
    while index < len(words):
        if spans[index] is not None:
            index += 1
            continue
        stop = index
        while stop < len(words) and spans[stop] is None:
            stop += 1
        before = spans[index - 1] if index else None
        after = spans[stop] if stop < len(words) else None
        left = before[1] if before else (after[0] - .3 * (stop - index) if after else words[index].start_ms / 1000)
        right = after[0] if after else left + .3 * (stop - index)
        if before and right - left < .08 * (stop - index):
            # No room after the previous word: let the run share its time without pushing past `right`.
            capped_before_end = min(before[1], right)
            left = min(right, before[0] + max(0.0, capped_before_end - before[0]) * .5)
            spans[index - 1] = (before[0], max(before[0], left))
        weights = [max(1, len(tokens[i]) or len(words[i].text)) for i in range(index, stop)]
        position = max(0., left)
        width = max(0., right - position)
        for i, weight in zip(range(index, stop), weights):
            share = width * weight / sum(weights)
            spans[i] = (position, position + share)
            position += share
        index = stop
    # In fast speech two words can start a frame apart, so the first would
    # flash by unread. Hold the next word back a little (never more than
    # 100 ms past its onset, and never past its own end) so each word shows
    # for about two frames.
    for index in range(len(words) - 1):
        start, end = spans[index]  # type: ignore[misc]
        next_start, next_end = spans[index + 1]  # type: ignore[misc]
        wanted = start + MINIMUM_WORD_SPACING
        if next_start < wanted:
            held = min(wanted, next_start + .1, max(next_start, next_end - .02))
            spans[index + 1] = (held, max(next_end, held))
    retimed: list[TranscriptWord] = []
    for index, word in enumerate(words):
        start, end = spans[index]  # type: ignore[misc]
        following = spans[index + 1][0] if index + 1 < len(words) else None  # type: ignore[index]
        if following is not None:
            # A window's last word can run into the next window's first.
            end = min(end, max(following, start))
        start_ms = max(0, round(start * 1000))
        if retimed:
            start_ms = max(start_ms, retimed[-1].start_ms)
        retimed.append(replace(word, start_ms=start_ms, end_ms=max(start_ms + 1, round(end * 1000))))
    _validate_result(result.segments, retimed)
    estimated = [word.ordinal for i, word in enumerate(words) if timed[i] is None]
    scores = {words[i].ordinal: timed[i][2] for i in kept}  # type: ignore[index]
    metadata = {**result.metadata, "alignment": {
        "engine": "whisperx", "mode": "full", "aligned_words": len(kept), "unaligned_words": len(estimated),
        "unaligned_ordinals": estimated, "low_score_words": sum(1 for score in scores.values() if score < .5)}}
    return replace(result, words=retimed, metadata=metadata), scores


def align_result(result: TranscriptResult, audio: Path, config: AppConfig, cancelled: Callable[[], bool], *,
                 segments: list[dict[str, Any]] | None = None, minimum_score: float = 0., cpu_only: bool = False) -> TranscriptResult:
    # A diagnostic recovery point avoids repeating an expensive recognition run
    # if the optional alignment runtime fails. This contains only managed output.
    import hashlib
    key = hashlib.sha256(str(audio.resolve()).encode()).hexdigest()[:24]
    recovery = config.cache_dir / "caption-recognition"
    recovery.mkdir(parents=True, exist_ok=True)
    recovery_file = recovery / f"{key}.json"
    recovery_file.write_text(json.dumps(asdict(result), ensure_ascii=False), encoding="utf-8")
    if not _alignment_python().is_file():
        raise TranscriptionError("Polish subtitles needs the local alignment runtime. See backend/README.md; the old captions were kept.")
    # Use the actual corrected word sequence, not stale segment text. WhisperX
    # aligns one word stream per segment; no synthetic duration padding is used.
    if segments is None:
        segments = alignment_segments(result.words)
    if not segments:
        recovery_file.unlink(missing_ok=True)
        return result
    aligned = _run_alignment(audio, result.language, segments, config, cancelled, cpu_only)
    # Aligners may split punctuation differently. Match per segment (O(N)) and
    # preserve originals on a mismatch rather than attaching wrong timings.
    from difflib import SequenceMatcher
    words = list(result.words)
    aligned_indexes: set[int] = set()
    w_cursor = 0
    a_cursor = 0
    for segment in segments:
        seg_start, seg_end = float(segment["start"]), float(segment["end"])
        while w_cursor < len(result.words) and result.words[w_cursor].start_ms / 1000 < seg_start:
            w_cursor += 1
        w_end = w_cursor
        while w_end < len(result.words) and result.words[w_end].start_ms / 1000 <= seg_end:
            w_end += 1
        while a_cursor < len(aligned):
            item_start = aligned[a_cursor].get("start")
            if item_start is None or float(item_start) >= seg_start:
                break
            a_cursor += 1
        a_end = a_cursor
        while a_end < len(aligned):
            item_start = aligned[a_end].get("start")
            if item_start is not None and float(item_start) > seg_end:
                break
            a_end += 1
        if w_end > w_cursor and a_end > a_cursor:
            matcher = SequenceMatcher(
                None,
                [_normalize(result.words[i].text) for i in range(w_cursor, w_end)],
                [_normalize(aligned[j]["word"]) for j in range(a_cursor, a_end)],
                autojunk=False,
            )
            for block in matcher.get_matching_blocks():
                for offset in range(block.size):
                    index = w_cursor + block.a + offset
                    item = aligned[a_cursor + block.b + offset]
                    if ("start" not in item or "end" not in item or item["end"] <= item["start"] or
                            (minimum_score and float(item.get("score", 0)) < minimum_score)):
                        continue
                    item_start_f = float(item["start"])
                    if seg_start <= item_start_f <= seg_end:
                        words[index] = replace(words[index], start_ms=round(item_start_f * 1000), end_ms=round(item["end"] * 1000))
                        aligned_indexes.add(index)
        w_cursor = w_end
        a_cursor = a_end
    # Unalignable tokens (often numbers) retain Whisper's timestamps. An aligned
    # neighbour must not cross those retained starts. Revert conflicting pairs
    # to the original ordered timings rather than shuffling or inventing words.
    while True:
        conflicts = {i for i in range(1, len(words)) if words[i].start_ms < words[i-1].start_ms}
        if not conflicts:
            break
        revert = {i for index in conflicts for i in (index-1, index)} & aligned_indexes
        if not revert:
            raise TranscriptionError("Original word order is invalid; old captions were kept")
        for index in revert:
            words[index] = result.words[index]
        aligned_indexes -= revert
    _validate_result(result.segments, words)
    recovery_file.unlink(missing_ok=True)
    return replace(result, words=words, metadata={**result.metadata, "alignment": {"engine": "whisperx", "aligned_words": len(aligned_indexes), "unaligned_words": len(words)-len(aligned_indexes), "unaligned_ordinals": [w.ordinal for i,w in enumerate(words) if i not in aligned_indexes]}})
