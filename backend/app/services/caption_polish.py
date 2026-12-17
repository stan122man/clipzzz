from __future__ import annotations

import copy
import json
import tempfile
import wave
from dataclasses import replace
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Callable
from uuid import uuid4

from ..db import Database
from .media import MediaService, CancelledError
from .timelines import TimelineService, RevisionConflict
from .transcription import TranscriptionService, TranscriptWord, TranscriptionError, _normalize
from .caption_quality import quality_report


def merge_captions(timeline: dict[str, Any], baseline: list[dict[str, Any]], words: list[TranscriptWord]) -> tuple[dict[str, Any], int]:
    """Fold a fresh listen into a clip without losing the editor's own work.

    Old and new words are paired by their SEQUENCE, not by time: the old times
    ran a quarter-second or more early, so "same moment" no longer identifies
    the same word. For each pairing:
    - a word the editor rewrote, added by hand or broke a line after keeps its
      text; it only takes the new timing (unless its timing was set by hand);
    - a word the editor removed stays removed, however it is now recognised;
    - every other word takes the new wording and timing, keeping its identity.
    All non-caption fields are copied verbatim. No timeline changes during work.
    """
    current = timeline["captions"]["words"]
    clip_start, clip_end = float(timeline["clip_start"]), float(timeline["clip_end"])
    shown = {w["id"]: w for w in current}
    base = {w["id"]: w for w in baseline}
    script = sorted([*(shown.get(w["id"], w) for w in baseline), *(w for w in current if w["id"] not in base)],
                    key=lambda w: (w["start"], w["end"]))
    inside = lambda w: w["end"] > clip_start and w["start"] < clip_end
    old = [w for w in script if inside(w)]
    fresh = [w for w in words if not (w.end_ms / 1000 <= clip_start or w.start_ms / 1000 >= clip_end)]

    def hidden(word: dict[str, Any]) -> bool:
        return word["id"] not in shown

    def hand_timed(word: dict[str, Any]) -> bool:
        before = base.get(word["id"])
        return before is not None and any(abs(word[k] - before[k]) > .001 for k in ("start", "end"))

    def hand_worded(word: dict[str, Any]) -> bool:
        return str(word["id"]).startswith("manual-") or word["text"] != word.get("originalText", word["text"]) or bool(word.get("lineBreakAfter"))

    def protected(word: dict[str, Any]) -> bool:
        return not hidden(word) and (hand_worded(word) or hand_timed(word))

    def created(word: TranscriptWord, like: dict[str, Any] | None = None) -> dict[str, Any]:
        return {"id": f"polish-{uuid4().hex}", "text": word.text, "originalText": word.text,
                "start": word.start_ms / 1000, "end": word.end_ms / 1000, "lineBreakAfter": False,
                **({"confidence": word.confidence} if word.confidence is not None else {}),
                **({"speaker": like["speaker"]} if like and like.get("speaker") is not None else {})}

    visible: list[dict[str, Any]] = []
    unseen: list[dict[str, Any]] = []  # Removed by the editor; kept for "restore word".

    def place(word: dict[str, Any], is_hidden: bool) -> None:
        (unseen if is_hidden else visible).append(word)

    matcher = SequenceMatcher(None, [_normalize(w.get("originalText") or w["text"]) or _normalize(w["text"]) for w in old],
                              [w.normalized_text for w in fresh], autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        olds, news = old[i1:i2], fresh[j1:j2]
        if tag == "equal":
            for before, heard in zip(olds, news):
                word = copy.deepcopy(before)
                if not hand_timed(before):
                    word.update(start=heard.start_ms / 1000, end=heard.end_ms / 1000)
                if not hidden(before) and not hand_worded(before):
                    word.update(text=heard.text, originalText=heard.text)
                    if heard.confidence is not None:
                        word["confidence"] = heard.confidence
                place(word, hidden(before))
        elif tag == "delete":
            # No longer heard at all: only the editor's own words survive.
            for before in olds:
                if not hidden(before) and hand_worded(before):
                    place(copy.deepcopy(before), False)
        elif tag == "insert":
            previous = old[i1 - 1] if i1 else None
            following = old[i1] if i1 < len(old) else None
            in_removed_run = bool(previous and following and hidden(previous) and hidden(following))
            for heard in news:
                # A word straddling the clip's own start/end was deliberately left out.
                if (previous is None or following is None) and (heard.start_ms / 1000 < clip_start or heard.end_ms / 1000 > clip_end):
                    continue
                place(created(heard, previous or following), in_removed_run)
        elif any(protected(before) for before in olds):
            # The editor's wording wins over the new listen for this stretch; it
            # still moves onto the audio the stretch now occupies.
            left, right = news[0].start_ms / 1000, news[-1].end_ms / 1000
            weights = [max(1, len(before["text"])) for before in olds]
            position = left
            for before, weight in zip(olds, weights):
                share = (right - left) * weight / sum(weights)
                word = copy.deepcopy(before)
                if not hand_timed(before):
                    word.update(start=round(position, 3), end=round(position + share, 3))
                place(word, hidden(before))
                position += share
        else:
            removed = sum(1 for before in olds if hidden(before)) * 2 > len(olds)
            for position, heard in enumerate(news):
                if len(olds) == len(news):
                    # Same word reheard: keep its identity (speaker, corrections history).
                    word = copy.deepcopy(olds[position])
                    word.update(text=heard.text, originalText=heard.text, start=heard.start_ms / 1000, end=heard.end_ms / 1000)
                    if heard.confidence is not None:
                        word["confidence"] = heard.confidence
                    place(word, hidden(olds[position]))
                else:
                    place(created(heard, olds[0]), removed)
    outside = [copy.deepcopy(w) for w in script if not inside(w)]
    visible.extend(w for w in outside if not hidden(w))
    unseen.extend(w for w in outside if hidden(w))
    visible.sort(key=lambda w: (w["start"], w["end"]))
    updated = copy.deepcopy(timeline)
    updated["captions"]["words"] = visible
    updated["captions"]["scriptWords"] = sorted([*copy.deepcopy(visible), *unseen], key=lambda w: (w["start"], w["end"]))
    return updated, sum(1 for w in old if protected(w) or hidden(w))


class CaptionPolishService:
    def __init__(self, db: Database, media: MediaService, transcription: TranscriptionService, timelines: TimelineService):
        self.db, self.media, self.transcription, self.timelines = db, media, transcription, timelines

    def prepare(self, candidate_id: str, cancelled: Callable[[], bool], progress: Callable[[str, float], None], *, timing_only: bool = False) -> dict[str, Any]:
        candidate = self.db.query_one("SELECT * FROM clip_candidates WHERE id=?", (candidate_id,))
        if not candidate:
            raise TranscriptionError("Clip not found")
        timeline, revision = self.timelines.get_or_create(candidate_id)
        start, end = float(timeline["clip_start"]), float(timeline["clip_end"])
        if end - start > 600:
            raise TranscriptionError("Polish one clip of up to 10 minutes; use episode transcription for longer videos")
        progress("Preparing original audio", .02)
        audio = self.media.extract_audio(candidate["source_id"], cancelled)
        config = self.transcription.config
        config.cache_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="caption-polish-", dir=config.cache_dir) as directory:
            clip_audio = Path(directory) / "clip.wav"
            offset = max(0, start - 2)
            with wave.open(str(audio), "rb") as source, wave.open(str(clip_audio), "wb") as output:
                output.setparams(source.getparams())
                source.setpos(min(source.getnframes(), round(offset * source.getframerate())))
                output.writeframes(source.readframes(round((end + 2 - offset) * source.getframerate())))
            if timing_only:
                from .caption_sync import prepare_timing_sync
                transcript = self.db.query_one("SELECT language FROM transcripts WHERE source_id=?", (candidate["source_id"],))
                result = prepare_timing_sync(timeline, clip_audio, offset, config, cancelled, progress, (transcript or {}).get("language") or "en")
                return {**result, "candidate_id": candidate_id, "base_revision": revision}
            result = self.transcription.recognize_source(candidate["source_id"], clip_audio, candidate["profile_id"], cancelled,
                quality=True, time_offset=offset, progress=lambda value: progress("Listening again and aligning subtitles", .05 + value * .8))
        if cancelled():
            raise CancelledError("Caption polish cancelled")
        words = [replace(w, start_ms=w.start_ms+round(offset*1000), end_ms=w.end_ms+round(offset*1000)) for w in result.words]
        if not words:
            raise TranscriptionError("No speech recognised; your captions were kept")
        first = self.db.query_one("SELECT r.data_json FROM timeline_revisions r JOIN edit_timelines t ON t.id=r.timeline_id WHERE t.candidate_id=? ORDER BY r.revision LIMIT 1", (candidate_id,))
        baseline = caption_baseline(timeline, json.loads(first["data_json"]) if first else timeline)
        updated, protected = merge_captions(timeline, baseline, words)
        report = copy.deepcopy(result.metadata.get("caption_quality") or quality_report(result.words))
        report["issues"] = [{**issue, "start": issue["start"]+offset, "end": issue["end"]+offset} for issue in report["issues"] if issue["end"]+offset > start and issue["start"]+offset < end]
        report["review_count"] = len(report["issues"])
        old_words = [w for w in timeline["captions"]["words"] if w["end"] > start and w["start"] < end]
        old_tokens = [_normalize(w["text"]) for w in old_words]
        new_words = [w for w in updated["captions"]["words"] if w["end"] > start and w["start"] < end]
        matcher = SequenceMatcher(None, old_tokens, [_normalize(w["text"]) for w in new_words], autojunk=False)
        changes = []
        for tag, a, b, c, d in matcher.get_opcodes():
            if tag != "equal":
                prior = old_words[a:b]
                replacement = new_words[c:d]
                changes.append({"before": " ".join(w["text"] for w in prior), "after": " ".join(w["text"] for w in replacement),
                                "start": (replacement or prior)[0]["start"], "end": (replacement or prior)[-1]["end"]})
        return {"candidate_id": candidate_id, "base_revision": revision, "timeline": updated, "quality": report,
                "changes": changes, "preserved_edits": protected, "alignment": result.metadata.get("alignment"),
                "alignment_skipped": result.metadata.get("alignment_skipped"),
                "engine": result.engine, "model": result.model}

    def apply(self, candidate_id: str, job_id: str) -> dict[str, Any]:
        job = self.db.query_one("SELECT * FROM processing_jobs WHERE id=? AND kind='polish_captions' AND status='completed'", (job_id,))
        if not job:
            raise TranscriptionError("Caption polish is not ready")
        result = json.loads(job["result_json"] or "{}")
        if result.get("candidate_id") != candidate_id:
            raise TranscriptionError("This polish belongs to a different clip")
        if result.get("timing_only"):
            reason = "Sync word timing — wording kept, checked against original audio"
        elif result.get("alignment_skipped"):
            reason = "Polish subtitles — local recognition (word aligner not installed)"
        else:
            reason = "Polish subtitles — local recognition and word alignment"
        _, revision = self.timelines.save(candidate_id, result["timeline"], actor="human_ui", expected_revision=result["base_revision"], reason=reason)
        return {"revision": revision}


def caption_baseline(timeline: dict[str, Any], initial: dict[str, Any]) -> list[dict[str, Any]]:
    # Use the snapshot belonging to THIS revision, not the latest historical
    # polish. A restored older version must not have its words mistaken for
    # deliberate deletions from a newer, unrelated word-ID generation.
    captions = timeline["captions"]
    if "scriptWords" in captions:
        return captions["scriptWords"]
    baseline = initial["captions"]["words"]
    current_ids = {w["id"] for w in captions["words"]}
    if current_ids and not current_ids.intersection(w["id"] for w in baseline):
        return captions["words"]
    return baseline
