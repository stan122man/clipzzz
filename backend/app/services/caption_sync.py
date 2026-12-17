"""Timing-only caption repair: no recognition/rewording or timeline side effects."""
import copy

from .caption_quality import retime_result
from .media import CancelledError
from .transcription import TranscriptResult, TranscriptWord, TranscriptionError, _normalize


def merge_word_timings(timeline, originals, aligned, offset):
    updated = copy.deepcopy(timeline)
    proposed, issues = {}, []
    estimated = set(aligned.metadata.get("alignment", {}).get("unaligned_ordinals", []))
    for before, after in zip(originals, aligned.words):
        start, end = round(after.start_ms / 1000 + offset, 3), round(after.end_ms / 1000 + offset, 3)
        # Saved Whisper times run early by a quarter-second or more, sometimes
        # seconds after a pause, so a big move is expected rather than a red
        # flag. Only an impossible result keeps the old timing.
        if _normalize(before["text"]) != after.normalized_text or abs(start-before["start"]) > 6 or end <= start:
            issues.append(dict(text=before["text"], start=before["start"], end=before["end"], reasons=["Timing uncertain; original kept"]))
            continue
        if after.ordinal in estimated:
            issues.append(dict(text=before["text"], start=start, end=end, reasons=["Timing estimated between neighbouring words; replay to check"]))
        proposed[before["id"]] = (start, end)
    # Retained uncertain words must not be crossed by confident neighbours.
    while True:
        conflicts = set()
        for a, b in zip(originals, originals[1:]):
            if proposed.get(a["id"], (a["start"], a["end"]))[0] > proposed.get(b["id"], (b["start"], b["end"]))[0]:
                conflicts.update([a["id"], b["id"]])
        reverted = conflicts.intersection(proposed)
        if not reverted:
            break
        for key in reverted:
            del proposed[key]
            original = next(w for w in originals if w["id"] == key)
            issues.append(dict(text=original["text"], start=original["start"], end=original["end"], reasons=["Timing overlaps an uncertain neighbour; original kept"]))
    changes = []
    for word in updated["captions"]["words"]:
        if word["id"] not in proposed:
            continue
        start, end = proposed[word["id"]]
        if max(abs(start-word["start"]), abs(end-word["end"])) < .01:
            continue
        changes.append(dict(text=word["text"], start=start, end=end, before_start=word["start"], before_end=word["end"]))
        word.update(start=start, end=end)
        for script in updated["captions"].get("scriptWords", []):
            if script["id"] == word["id"]:
                script.update(start=start, end=end)
    return updated, changes, issues


def prepare_timing_sync(timeline, audio, offset, config, cancelled, progress, language="en"):
    originals = sorted((w for w in timeline["captions"]["words"] if w["end"] > timeline["clip_start"] and w["start"] < timeline["clip_end"]), key=lambda w: w["start"])
    if not originals:
        raise TranscriptionError("No subtitle words to sync. Your edit was kept.")
    words = [TranscriptWord(i, max(0, round((w["start"]-offset)*1000)), max(1, round((w["end"]-offset)*1000)), w["text"], _normalize(w["text"])) for i, w in enumerate(originals)]
    source = TranscriptResult("saved-captions", "timing-only", language, " ".join(w.text for w in words), [], words, {})
    progress("Matching your existing words to original audio", .15)
    aligned, _scores = retime_result(source, audio, config, cancelled, cpu_only=True)
    if cancelled():
        raise CancelledError("Subtitle timing check cancelled; your edit was kept")
    updated, changes, issues = merge_word_timings(timeline, originals, aligned, offset)
    progress("Timing suggestions ready", .98)
    return dict(timeline=updated, changes=[], timing_changes=changes, timing_only=True,
                preserved_edits=len(originals), quality=dict(review_count=len(issues), issues=issues),
                alignment=aligned.metadata.get("alignment"), engine="whisperx", model="timing-only")
