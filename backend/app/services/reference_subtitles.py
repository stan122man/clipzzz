"""Official subtitles shipped with an episode, used as a wording reference.

Many TV files carry a professionally written English subtitle track. It has no
word timings and is sometimes condensed, so it never replaces listening; it
corrects what the recogniser misheard or misspelled ("properly polite" ->
"properly paralytic", "humor" -> "humour", "a Pomme" -> "La Pomme") at the
moment those words are spoken. Timings always come from the audio.
"""
from __future__ import annotations

import glob
import json
import re
import subprocess
from bisect import bisect_left
from dataclasses import replace
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

from .media import CancelledError
from .transcription import TranscriptWord, _normalize

Cue = tuple[float, float, str]
TEXT_CODECS = {"subrip", "srt", "ass", "ssa", "mov_text", "webvtt", "text"}
ENGLISH = {"eng", "en", "english"}
# 2: sidecar search escapes [brackets] and reads nested Subs/<episode>/ folders.
# Earlier "no subtitles" results were cached forever, so they must re-run.
CACHE_VERSION = 2
SIDECAR_SUFFIXES = (".srt", ".vtt")
_TIME = re.compile(r"(\d+):(\d\d):(\d\d)[,.](\d{1,3})\s*-->\s*(\d+):(\d\d):(\d\d)[,.](\d{1,3})")


def clean_cue(text: str) -> str:
    """Spoken words only: no tags, sound descriptions, speaker labels or lyrics."""
    lines = []
    for line in re.sub(r"<[^>]+>|\{[^}]*\}", "", text).splitlines():
        if "♪" in line or "♫" in line:
            continue
        line = re.sub(r"\[[^\]]*\]|\([^)]*\)", " ", line)
        line = re.sub(r"^\s*-\s*", "", line)
        line = re.sub(r"^\s*[A-Z][A-Z0-9 .'&-]{1,24}:\s+", "", line)
        if line.strip():
            lines.append(line.strip())
    return " ".join(" ".join(lines).split())


def parse_srt(text: str) -> list[Cue]:
    cues: list[Cue] = []
    for block in re.split(r"\r?\n\s*\r?\n", text.lstrip("﻿")):
        match = _TIME.search(block)
        if not match:
            continue
        g = match.groups()
        start = int(g[0]) * 3600 + int(g[1]) * 60 + int(g[2]) + int(g[3].ljust(3, "0")) / 1000
        end = int(g[4]) * 3600 + int(g[5]) * 60 + int(g[6]) + int(g[7].ljust(3, "0")) / 1000
        spoken = clean_cue(block[match.end():])
        if spoken and end > start:
            cues.append((start, end, spoken))
    cues.sort()
    return cues


def reference_match(words: list[TranscriptWord], cues: list[Cue], *, offset: float = 0.) -> float:
    """Share of sampled recognised words also found in the cues around them.

    Distinguishes the synced English track from other languages, signs-only
    tracks and subtitles cut for a different edit of the episode.
    """
    if not words or not cues:
        return 0.
    starts = [cue[0] for cue in cues]
    tokens = [{_normalize(token) for token in cue[2].split()} for cue in cues]
    step = max(1, len(words) // 400)
    sample = [word for word in words[::step] if len(word.normalized_text) >= 3]
    if not sample:
        return 0.
    found = 0
    for word in sample:
        time = word.start_ms / 1000 + offset
        index = max(0, bisect_left(starts, time - 6))
        while index < len(cues) and cues[index][0] <= time + 2.5:
            if cues[index][1] >= time - 2.5 and word.normalized_text in tokens[index]:
                found += 1
                break
            index += 1
    return found / len(sample)


def _run(command: list[str], cancelled: Callable[[], bool], timeout: float = 600.) -> str:
    process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        waited = 0.
        while True:
            if cancelled():
                raise CancelledError("job cancelled")
            try:
                output, _ = process.communicate(timeout=.5)
                break
            except subprocess.TimeoutExpired:
                waited += .5
                if waited >= timeout:
                    raise OSError("subtitle read timed out")
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
    if process.returncode:
        raise OSError("subtitle read failed")
    return output.decode("utf-8", errors="replace")


def _names_english(path: Path) -> bool:
    return any(token in ENGLISH for token in re.split(r"[^a-z]+", path.stem.lower()))


def sidecar_files(source: Path) -> list[Path]:
    """Subtitle files shipped beside the episode.

    `<episode>*.srt` next to the video (any language: the match score decides),
    plus English files in the `Subs/<episode>/2_English.srt` layout, or a
    flat `Subs/` folder for single-video downloads. The stem is escaped because
    release names like `[sample.v1]` are glob character classes, not literals.
    """
    stem = glob.escape(source.stem)
    found: list[Path] = []
    for suffix in SIDECAR_SUFFIXES:
        found.extend(sorted(source.parent.glob(stem + "*" + suffix)))
    for folder in (source.parent / "Subs" / source.stem, source.parent / "Subs"):
        if not folder.is_dir():
            continue
        for suffix in SIDECAR_SUFFIXES:
            found.extend(path for path in sorted(folder.glob("*" + suffix))
                         if _names_english(path) and path not in found)
    return found


def _candidates(source: Path, ffprobe: str, cancelled: Callable[[], bool]) -> list[dict[str, Any]]:
    """Text subtitle tracks worth trying, most promising first."""
    found: list[tuple[int, dict[str, Any]]] = []
    for sidecar in sidecar_files(source):
        found.append((-1, {"kind": "sidecar", "path": str(sidecar), "label": sidecar.name}))
    try:
        probe = json.loads(_run([ffprobe, "-v", "error", "-select_streams", "s", "-show_entries",
                                 "stream=index,codec_name:stream_tags=language,title:stream_disposition=forced,hearing_impaired",
                                 "-of", "json", str(source)], cancelled, 60.))
    except (OSError, ValueError):
        probe = {}
    untagged = 0
    for stream in probe.get("streams", []):
        if str(stream.get("codec_name") or "").lower() not in TEXT_CODECS:
            continue  # Picture-based subtitles (DVD/Blu-ray) hold no text.
        tags = {str(k).lower(): str(v) for k, v in (stream.get("tags") or {}).items()}
        language = tags.get("language", "").lower()
        title = tags.get("title", "")
        disposition = stream.get("disposition") or {}
        entry = {"kind": "stream", "index": int(stream["index"]), "label": " ".join(filter(None, [language, title])) or "untagged"}
        if language in ENGLISH:
            forced = bool(disposition.get("forced")) or "forced" in title.lower()
            deaf = bool(disposition.get("hearing_impaired")) or "sdh" in title.lower()
            found.append((3 if forced else 1 if deaf else 0, entry))
        elif language in {"", "und"} and untagged < 4:
            untagged += 1
            found.append((2, entry))
    return [entry for _, entry in sorted(found, key=lambda item: item[0])]


def reference_cues(source: Path, cache: Path, ffmpeg: str, ffprobe: str, words: list[TranscriptWord],
                   cancelled: Callable[[], bool], *, offset: float = 0.) -> tuple[list[Cue], dict[str, Any]]:
    """The episode's synced English subtitles, or an empty list.

    The (slow) search of the file runs once per source; the choice is cached
    beside its other derived media and reused by every later clip polish.
    """
    try:
        stat = source.stat()
    except OSError:
        return [], {"available": False}
    fingerprint = [CACHE_VERSION, stat.st_size, stat.st_mtime_ns]
    store = cache / "reference-subtitles.json"
    if store.is_file():
        try:
            saved = json.loads(store.read_text(encoding="utf-8"))
            if saved.get("fingerprint") == fingerprint:
                cues = [(float(a), float(b), str(c)) for a, b, c in saved.get("cues") or []]
                return cues, dict(saved.get("info") or {"available": bool(cues)})
        except (OSError, ValueError, TypeError):
            pass
    best: tuple[float, list[Cue], dict[str, Any]] = (0., [], {})
    for entry in _candidates(source, ffprobe, cancelled):
        try:
            if entry["kind"] == "sidecar":
                text = Path(entry["path"]).read_text(encoding="utf-8", errors="replace")
            else:
                text = _run([ffmpeg, "-v", "error", "-nostdin", "-i", str(source), "-map", f"0:{entry['index']}", "-f", "srt", "-"], cancelled)
        except OSError:
            continue
        cues = parse_srt(text)
        score = reference_match(words, cues, offset=offset)
        if score > best[0]:
            best = (score, cues, entry)
        if score >= .7:
            break
    score, cues, entry = best
    # A clip polish sees only seconds of speech; decide from a full listen.
    conclusive = len(words) >= 400
    usable = score >= .55
    info = {"available": usable, "track": entry.get("label"), "match": round(score, 3)} if entry else {"available": False}
    if conclusive or usable:
        try:
            cache.mkdir(parents=True, exist_ok=True)
            store.write_text(json.dumps({"fingerprint": fingerprint, "info": info, "cues": cues if usable else []}, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass
    return (cues if usable else []), info


def _blocks(cues: list[Cue]) -> list[tuple[int, int]]:
    """Runs of cues bounded by pauses, each compared with the speech it covers."""
    blocks: list[tuple[int, int]] = []
    first = 0
    for index in range(1, len(cues)):
        span = cues[index - 1][1] - cues[first][0]
        gap = cues[index][0] - cues[index - 1][1]
        if (gap >= 1.2 and span >= 4) or span >= 40:
            blocks.append((first, index))
            first = index
    if cues:
        blocks.append((first, len(cues)))
    return blocks


def _similar(a: str, b: str) -> float:
    return SequenceMatcher(None, a, b, autojunk=False).ratio()


def apply_reference(words: list[TranscriptWord], cues: list[Cue], *, offset: float = 0.,
                    protected: Iterable[str] = ()) -> tuple[list[TranscriptWord], dict[str, int], set[int]]:
    """Correct recognised words against synced official subtitles.

    - Same word: take the subtitle's spelling, casing and punctuation.
    - A few words swapped for the same number, or the same sounds written
      differently ("going to"/"gonna"): take the subtitle's wording over the
      same stretch of time.
    - Words only the subtitles have ("humor" -> "sense of humour", a missed
      "Well, it was..."): offered between their neighbours and returned as
      ordinals. The caller MUST confirm each against the audio (or drop them
      all), because subtitles are sometimes reworded.
    - Words only the recogniser heard (stutters, interjections subtitles drop)
      are kept, as is any stretch where the two clearly disagree.
    ``protected`` normalised tokens (the page's saved spellings) never change.
    """
    protected_tokens = set(protected)
    if not words or not cues:
        return list(words), {}, set()
    middles = [(word.start_ms + word.end_ms) / 2000 + offset for word in words]
    output: list[TranscriptWord] = []
    inserted: set[int] = set()
    stats = {"respelled": 0, "replaced": 0, "inserted": 0}
    blocks = _blocks(cues)
    # Each recognised word belongs to one block: split halfway through the pause between them.
    edges = [float("-inf")] + [(cues[previous_last - 1][1] + cues[next_first][0]) / 2
                               for (_, previous_last), (next_first, _) in zip(blocks, blocks[1:])] + [float("inf")]
    cursor = 0

    def keep(word: TranscriptWord) -> None:
        output.append(replace(word, ordinal=len(output)))

    def emit(text: str, start: float, end: float, confidence: Optional[float], *, new: bool = False) -> None:
        start_ms = max(0, round((start - offset) * 1000))
        if output:
            start_ms = max(start_ms, output[-1].start_ms)
        if new:
            inserted.add(len(output))
        output.append(TranscriptWord(len(output), start_ms, max(start_ms, round((end - offset) * 1000)), text, _normalize(text), confidence))

    def offer(tokens: list[str], following: Optional[TranscriptWord]) -> None:
        """Words only the subtitles have, placed at the seam for the audio to confirm.

        Whisper stretches words over speech it missed, so a gap (or none)
        proves nothing; the caller keeps only what the alignment finds.
        """
        if not tokens or len(tokens) > 6 or not (output or following):
            return
        left = output[-1].end_ms / 1000 + offset if output else following.start_ms / 1000 + offset
        right = max(left, following.start_ms / 1000 + offset) if following else left
        stats["inserted"] += len(tokens)
        share = (right - left) / len(tokens)
        for position, token in enumerate(tokens):
            emit(token, left + position * share, left + (position + 1) * share, None, new=True)

    for number, (first, last) in enumerate(blocks):
        begin, finish = cues[first][0] - 3, cues[last - 1][1] + 3
        while cursor < len(words) and middles[cursor] < edges[number]:
            keep(words[cursor])
            cursor += 1
        stop = cursor
        while stop < len(words) and middles[stop] < edges[number + 1]:
            stop += 1
        heard = [i for i in range(cursor, stop) if begin <= middles[i] <= finish]
        if not heard:
            continue
        # Words of this stretch outside the cues' own time are left alone.
        for i in range(cursor, heard[0]):
            keep(words[i])
        after = range(heard[-1] + 1, stop)
        heard_words = [words[i] for i in range(heard[0], heard[-1] + 1)]
        next_word = words[heard[-1] + 1] if heard[-1] + 1 < len(words) else None
        reference = [token for cue in cues[first:last] for token in cue[2].split() if _normalize(token)]
        matcher = SequenceMatcher(None, [word.normalized_text for word in heard_words], [_normalize(token) for token in reference], autojunk=False)
        operations = matcher.get_opcodes()
        matched = sum(i2 - i1 for tag, i1, i2, _, _ in operations if tag == "equal")
        if not reference or matched < .5 * len(heard_words):
            for word in heard_words:
                keep(word)
        else:
            for tag, i1, i2, j1, j2 in operations:
                ours, theirs = heard_words[i1:i2], reference[j1:j2]
                if tag == "equal":
                    for word, token in zip(ours, theirs):
                        # A skipped subtitle word must not leave a sentence
                        # starting in lowercase ("Well, it was..." -> "It was").
                        if word.text[:1].isupper() and token[:1].islower() and (
                                not output or re.search(r"(?<!\.\.)[.!?][\"')\]]*$", output[-1].text)):
                            token = token[:1].upper() + token[1:]
                        if word.text != token and word.normalized_text not in protected_tokens:
                            stats["respelled"] += 1
                            keep(replace(word, text=token))
                        else:
                            keep(word)
                elif tag == "delete":
                    for word in ours:
                        keep(word)
                elif tag == "replace":
                    locked = any(word.normalized_text in protected_tokens for word in ours)
                    alike = _similar("".join(word.normalized_text for word in ours), "".join(_normalize(token) for token in theirs))
                    if locked:
                        for word in ours:
                            keep(word)
                    elif len(ours) == len(theirs) and (len(ours) <= 3 or alike >= .6):
                        stats["replaced"] += len(theirs)
                        for word, token in zip(ours, theirs):
                            keep(replace(word, text=token, normalized_text=_normalize(token)))
                    elif alike >= .6:
                        # The same sounds written differently ("going to" / "gonna").
                        stats["replaced"] += len(theirs)
                        start, end = ours[0].start_ms / 1000 + offset, ours[-1].end_ms / 1000 + offset
                        weights = [max(1, len(_normalize(token))) for token in theirs]
                        position = start
                        for token, weight in zip(theirs, weights):
                            share = (end - start) * weight / sum(weights)
                            emit(token, position, position + share, None)
                            position += share
                    elif len(theirs) > len(ours):
                        # The subtitles say more here ("humor" / "sense of humour").
                        # Respell only near-identical words; merely offer the rest.
                        pending = list(theirs)
                        for word in ours:
                            pair = next((n for n, token in enumerate(pending) if _similar(word.normalized_text, _normalize(token)) >= .8), None)
                            if pair is None:
                                keep(word)
                                continue
                            offer(pending[:pair], word)
                            stats["replaced"] += 1
                            keep(replace(word, text=pending[pair], normalized_text=_normalize(pending[pair])))
                            pending = pending[pair + 1:]
                        offer(pending, heard_words[i2] if i2 < len(heard_words) else next_word)
                    else:
                        for word in ours:
                            keep(word)
                else:  # insert: the subtitles have words nobody recognised
                    offer(theirs, heard_words[i1] if i1 < len(heard_words) else next_word)
        for i in after:
            keep(words[i])
        cursor = stop
    for word in words[cursor:]:
        keep(word)
    # Respelling can reorder nothing, but inserted words must stay in sequence.
    for index in range(1, len(output)):
        if output[index].start_ms < output[index - 1].start_ms:
            output[index] = replace(output[index], start_ms=output[index - 1].start_ms, end_ms=max(output[index].end_ms, output[index - 1].start_ms))
    return output, {key: value for key, value in stats.items() if value}, inserted
