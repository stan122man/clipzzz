"""Evidence of what audiences reacted to, beside the transcript.

Two free signals help the clip finder look in the right places:

* YouTube "most replayed" graph and creator chapters, for episodes downloaded
  from YouTube (the 11-character id in the file name). A replay peak is where
  real viewers rewound, so it points at a moment worth reading closely. Peaks
  inside ad/sponsor chapters are viewers skipping the ad, and the first minute
  is the intro, so both are dropped.
* Tags in the official deaf-viewer (SDH) subtitles of TV episodes: who is
  speaking ("[Jordan]", "[Karin over the radio]") and reactions ("[Karin
  laughing]", "[crowd cheering]"). The transcript cleaner strips these from
  the wording reference; here they are kept as events.

Neither signal is a clip on its own: they say where to read first. Both are
cached beside the source's other derived media and fail softly (no network,
no yt-dlp, no subtitles -> empty sections with a short note).
"""
from __future__ import annotations

import json
import math
import re
import shutil
import sys
import time
from pathlib import Path
from typing import Any, Callable, Optional

from .reference_subtitles import _TIME, _candidates, _run


def _ytdlp_command(configured: Optional[str]) -> list[str]:
    """yt-dlp on PATH, else the copy installed with Clipzzz's own Python (installer builds)."""
    name = configured or "yt-dlp"
    if name == "yt-dlp" and not shutil.which("yt-dlp"):
        return [sys.executable, "-m", "yt_dlp"]
    return [name]

CACHE_NAME = "episode-signals.json"
CACHE_VERSION = 1
REACTIONS_CACHE_NAME = "reactions.json"
# Shorter wordless sounds are breaths and chair creaks, not a reaction.
MIN_REACTION_S = 1.0
YOUTUBE_MAX_AGE_S = 7 * 24 * 3600
_YOUTUBE_ID = re.compile(r"\[([A-Za-z0-9_-]{11})\]")
_AD_CHAPTER = re.compile(r"\b(ad|ads|advert\w*|sponsor\w*|promo\w*|commercial\w*|merch|patreon)\b", re.I)
_TAG = re.compile(r"[\[(]([^\[\]()]{1,60})[\])]")
_LAUGH = re.compile(r"laugh|chuckl|giggl|guffaw|cackl|snicker|titter|snort", re.I)
_MUSIC = re.compile(r"music|song|singing|♪", re.I)
_CROWD = re.compile(r"applause|cheer|crowd|audience|clapping|whoop", re.I)
_NOT_A_NAME = {"laughs", "laughter", "laughing", "sighs", "gasps", "groans", "screams", "music", "applause"}

INTRO_S = 60.0
END_SCREEN_S = 45.0
MIN_PEAK = .45
MIN_PEAK_FLOOR = .25


def youtube_video_id(filename: str) -> Optional[str]:
    """The YouTube id a downloader appended to the file name, e.g. `Ep 451 ... [example0001].mp4`."""
    found = _YOUTUBE_ID.findall(Path(str(filename)).stem)
    return found[-1] if found else None


def _stamp(seconds: float) -> str:
    whole = int(seconds)
    minutes, secs = divmod(whole, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


def replay_peaks(heatmap: list[dict[str, Any]], chapters: list[dict[str, Any]], duration: float,
                 limit: int = 8) -> tuple[list[dict[str, Any]], int]:
    """Local maxima of the replay graph worth reading, best first, and how many were ad/intro noise."""
    points = [(float(p.get("start_time") or 0), float(p.get("end_time") or 0), float(p.get("value") or 0))
              for p in heatmap if isinstance(p, dict)]
    points.sort()

    def chapter_at(t: float) -> Optional[dict[str, Any]]:
        return next((c for c in chapters if float(c.get("start_time") or 0) <= t < float(c.get("end_time") or 0)), None)

    # Viewers skipping an ad land at its end, so the spike's slot often straddles
    # the next chapter: any overlap with an ad chapter disqualifies a peak.
    ads = [(float(c.get("start_time") or 0), float(c.get("end_time") or 0)) for c in chapters
           if isinstance(c, dict) and _AD_CHAPTER.search(str(c.get("title") or ""))]
    # Each graph has its own scale. Compare peaks to the local baseline.
    ordered = sorted(value for _start, _end, value in points)
    median = ordered[len(ordered) // 2] if ordered else 0.
    threshold = max(MIN_PEAK_FLOOR, min(MIN_PEAK, 2.5 * median))
    peaks: list[dict[str, Any]] = []
    skipped = 0
    for index, (start, end, value) in enumerate(points):
        before = points[index - 1][2] if index else -1
        after = points[index + 1][2] if index + 1 < len(points) else -1
        if value < threshold or value < before or value < after:
            continue
        chapter = chapter_at((start + end) / 2)
        title = str((chapter or {}).get("title") or "")
        in_ad = any(start < ad_end and end > ad_start for ad_start, ad_end in ads)
        if start < INTRO_S or (duration and start > duration - END_SCREEN_S) or in_ad:
            skipped += 1
            continue
        peaks.append({"start_s": round(start, 1), "end_s": round(end, 1), "score": round(value, 2), "chapter": title or None})
    peaks.sort(key=lambda peak: -peak["score"])
    return peaks[:limit], skipped


def _clean_chapters(raw: list[dict[str, Any]]) -> list[dict[str, Any]]:
    chapters = []
    for item in raw or []:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()
        chapters.append({"start_s": round(float(item.get("start_time") or 0), 1), "end_s": round(float(item.get("end_time") or 0), 1),
                         "title": title, "ad": bool(_AD_CHAPTER.search(title))})
    return chapters


def youtube_evidence(info: dict[str, Any]) -> dict[str, Any]:
    """Keep clip-selection evidence, never an extractor dump or signed media URLs."""
    def number(value):
        return value if isinstance(value, (int, float)) and math.isfinite(value) else None

    def title(value):
        return re.sub(r"https?://\S+", "", str(value or ""), flags=re.I).strip()[:500]

    def entries(key):
        rows = info.get(key)
        for row in rows if isinstance(rows, list) else ():
            if not isinstance(row, dict):
                continue
            start, end = number(row.get("start_time")), number(row.get("end_time"))
            if start is None or end is None or end <= start:
                continue
            detail = {"title": title(row.get("title"))} if key == "chapters" else {"value": number(row.get("value"))}
            yield {"start_time": start, "end_time": end, **detail}

    return {
        "id": info.get("id"), "title": title(info.get("title")), "duration": number(info.get("duration")),
        "view_count": number(info.get("view_count")), "comment_count": number(info.get("comment_count")),
        "heatmap": list(entries("heatmap")), "chapters": list(entries("chapters")),
    }


def youtube_summary(info: dict[str, Any]) -> dict[str, Any]:
    chapters_raw = info.get("chapters") or []
    duration = float(info.get("duration") or 0)
    peaks, skipped = replay_peaks(info.get("heatmap") or [], chapters_raw, duration)
    return {
        "video_id": info.get("id"),
        "title": info.get("title"),
        "views": info.get("view_count"),
        "comments": info.get("comment_count"),
        "duration_s": duration or None,
        "replay_peaks": peaks,
        "replay_graph_available": bool(info.get("heatmap")),
        "ad_or_intro_peaks_skipped": skipped,
        "chapters": _clean_chapters(chapters_raw),
    }


def raw_cues(text: str) -> list[tuple[float, float, str]]:
    """SRT/VTT cues with their tags intact (parse_srt strips them)."""
    cues = []
    for block in re.split(r"\r?\n\s*\r?\n", text.lstrip("﻿")):
        match = _TIME.search(block)
        if not match:
            continue
        g = match.groups()
        start = int(g[0]) * 3600 + int(g[1]) * 60 + int(g[2]) + int(g[3].ljust(3, "0")) / 1000
        end = int(g[4]) * 3600 + int(g[5]) * 60 + int(g[6]) + int(g[7].ljust(3, "0")) / 1000
        body = re.sub(r"<[^>]+>|\{[^}]*\}", "", block[match.end():]).strip()
        if body and end > start:
            cues.append((start, end, body))
    cues.sort()
    return cues


def _who(inner: str) -> Optional[str]:
    first = inner.split()[0].strip(",.:;'\"") if inner.split() else ""
    if first[:1].isupper() and not inner.isupper() and first.casefold() not in _NOT_A_NAME and first.isalpha():
        return first
    return None


def subtitle_events(cues: list[tuple[float, float, str]]) -> list[dict[str, Any]]:
    """Speaker, laugh, crowd, music and sound tags in time order."""
    events: list[dict[str, Any]] = []
    for start, _end, body in cues:
        for match in _TAG.finditer(body):
            inner = " ".join(match.group(1).split())
            if not inner or len(inner) > 60:
                continue
            who = _who(inner)
            if _LAUGH.search(inner):
                events.append({"t": round(start, 2), "kind": "laugh", "who": who, "label": inner.lower()})
            elif _CROWD.search(inner):
                events.append({"t": round(start, 2), "kind": "crowd", "who": None, "label": inner.lower()})
            elif _MUSIC.search(inner):
                events.append({"t": round(start, 2), "kind": "music", "who": None, "label": inner.lower()})
            elif who and len(inner.split()) <= 4:
                events.append({"t": round(start, 2), "kind": "speaker", "who": who, "label": inner})
            else:
                events.append({"t": round(start, 2), "kind": "sound", "who": None, "label": inner.lower()})
    return events


def laugh_hotspots(events: list[dict[str, Any]], window_s: float = 60., limit: int = 8) -> list[dict[str, Any]]:
    """Minutes with the most laughs and crowd reactions, best first, non-overlapping."""
    times = sorted(e["t"] for e in events if e["kind"] in {"laugh", "crowd"})
    scored = []
    right = 0
    total = len(times)
    for index, start in enumerate(times):
        while right < total and times[right] < start + window_s:
            right += 1
        count = right - index
        if count >= 2:
            scored.append((count, start, times[right - 1]))
    scored.sort(key=lambda item: (-item[0], item[1]))
    chosen: list[dict[str, Any]] = []
    for count, start, last in scored:
        if any(not (last < c["start_s"] or start > c["end_s"]) for c in chosen):
            continue
        who = sorted({e["who"] for e in events if e["kind"] == "laugh" and e["who"] and start <= e["t"] <= last})
        chosen.append({"start_s": round(start, 1), "end_s": round(last, 1), "reactions": count, "who_laughs": who})
        if len(chosen) >= limit:
            break
    return chosen


def subtitles_summary(label: str, events: list[dict[str, Any]]) -> dict[str, Any]:
    def counts(kind: str, key: str) -> dict[str, int]:
        result: dict[str, int] = {}
        for e in events:
            if e["kind"] == kind and e.get(key):
                result[e[key]] = result.get(e[key], 0) + 1
        return dict(sorted(result.items(), key=lambda item: -item[1])[:12])

    return {
        "track": label,
        "laughs": sum(1 for e in events if e["kind"] == "laugh"),
        "crowd_reactions": sum(1 for e in events if e["kind"] == "crowd"),
        "laugh_hotspots": laugh_hotspots(events),
        "named_speakers": counts("speaker", "who"),
        "sounds": counts("sound", "label"),
        "events": events[:3000],
    }


def reactions_summary(events: list[dict[str, Any]], window_s: float = 60., limit: int = 8) -> dict[str, Any]:
    """Wordless-sound stretches and the minutes with the most of them, best first."""
    scored = []
    right = 0
    running_seconds = 0.0
    total = len(events)
    for index, event in enumerate(events):
        if right < index:
            right = index
            running_seconds = 0.0
        while right < total and events[right]["t"] < event["t"] + window_s:
            running_seconds += float(events[right]["duration"])
            right += 1
        count = right - index
        if count >= 2:
            scored.append((running_seconds, float(event["t"]), float(events[right - 1]["t"]), count))
        running_seconds -= float(event["duration"])
    scored.sort(key=lambda item: (-item[0], item[1]))
    hotspots: list[dict[str, Any]] = []
    for seconds, start, last, count in scored:
        if any(not (last < spot["start_s"] or start > spot["end_s"]) for spot in hotspots):
            continue
        hotspots.append({"start_s": round(start, 1), "end_s": round(last, 1), "reactions": count, "sound_seconds": round(seconds, 1)})
        if len(hotspots) >= limit:
            break
    return {
        "what": "Stretches of sound with no words (laughter, applause, a room reacting; occasionally music).",
        "count": len(events),
        "sound_seconds": round(sum(float(event["duration"]) for event in events), 1),
        "reaction_hotspots": hotspots,
        "events": events[:3000],
    }


class EpisodeSignalService:
    def __init__(self, db: Any, config: Any, cache_dir_for: Callable[[str], Path],
                 run: Callable[..., str] = _run, now: Callable[[], float] = time.time) -> None:
        self.db = db
        self.config = config
        self.cache_dir_for = cache_dir_for
        self.run = run
        self.now = now

    # -- cache -------------------------------------------------------------
    def _cache_path(self, source_id: str) -> Path:
        return self.cache_dir_for(source_id) / CACHE_NAME

    def _load(self, source_id: str) -> dict[str, Any]:
        try:
            data = json.loads(self._cache_path(source_id).read_text(encoding="utf-8"))
            return data if data.get("version") == CACHE_VERSION else {}
        except (OSError, ValueError):
            return {}

    def _save(self, source_id: str, data: dict[str, Any]) -> None:
        from uuid import uuid4
        path = self._cache_path(source_id)
        temporary = path.with_name(f".{path.name}-{uuid4().hex}.partial")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary.write_text(json.dumps({**data, "version": CACHE_VERSION}, ensure_ascii=False), encoding="utf-8")
            temporary.replace(path)
        except OSError:
            pass
        finally:
            temporary.unlink(missing_ok=True)

    # -- sources -----------------------------------------------------------
    def remember_youtube_import(self, source_id: str, evidence: dict[str, Any]) -> None:
        """The link importer already has the replay graph. No second network request."""
        try:
            data = self._load(source_id)
            data["youtube"] = {"fetched_at": self.now(), "info": evidence}
            self._save(source_id, data)
        except OSError:
            pass  # A cache write failure must not fail an already registered video.

    def _youtube(self, video_id: str) -> dict[str, Any]:
        """Raw replay graph and chapters; peaks are worked out on every read so tuning applies to the cache."""
        url = f"https://www.youtube.com/watch?v={video_id}"
        command = [*_ytdlp_command(getattr(self.config, "ytdlp_path", "yt-dlp")),
                   "--ignore-config", "--no-plugin-dirs", "--no-cache-dir",
                   "--skip-download", "--no-warnings", "--no-playlist", "-j", url]
        info = json.loads(self.run(command, lambda: False, 90.))
        return youtube_evidence(info)

    def _subtitles(self, original: Path, fingerprint: list[Any]) -> dict[str, Any]:
        best: tuple[int, str, list[dict[str, Any]]] = (0, "", [])
        candidates = _candidates(original, self.config.ffprobe_path, lambda: False)
        # Deaf-viewer tracks carry the tags; read those first, sidecars are cheap text.
        candidates.sort(key=lambda entry: (entry["kind"] != "sidecar", "sdh" not in str(entry.get("label", "")).lower()))
        for entry in candidates[:4]:
            try:
                if entry["kind"] == "sidecar":
                    text = Path(entry["path"]).read_text(encoding="utf-8", errors="replace")
                else:
                    text = self.run([self.config.ffmpeg_path, "-v", "error", "-nostdin", "-i", str(original),
                                     "-map", f"0:{entry['index']}", "-f", "srt", "-"], lambda: False, 600.)
            except OSError:
                continue
            events = subtitle_events(raw_cues(text))
            if len(events) > best[0]:
                best = (len(events), str(entry.get("label") or ""), events)
            if len(events) >= 40:
                break
        return {"fingerprint": fingerprint, "track": best[1], "events": best[2]}

    def reactions(self, source_id: str, *, cached_only: bool = False) -> list[dict[str, Any]]:
        """Stretches of sound with no words in one episode (see services/reactions.py).

        Worked out from the transcription audio and the saved word times, then
        kept beside the source's other derived files until either changes.
        Empty when the audio is not on disk; never raises.
        """
        from . import reactions as reaction_audio

        row = self.db.query_one(
            """SELECT s.audio_path, t.id AS transcript_id, t.updated_at FROM sources s
            LEFT JOIN transcripts t ON t.source_id = s.id WHERE s.id=?""", (source_id,))
        if not row or not row.get("audio_path") or not row.get("transcript_id"):
            return []
        path = self.cache_dir_for(source_id) / REACTIONS_CACHE_NAME
        try:
            stat = Path(str(row["audio_path"])).stat()
            fingerprint = [reaction_audio.STEP_S, stat.st_size, stat.st_mtime_ns, row.get("updated_at")]
        except OSError:
            return []
        try:
            cached = json.loads(path.read_text(encoding="utf-8"))
            if cached.get("fingerprint") == fingerprint:
                return list(cached.get("events") or [])
        except (OSError, ValueError):
            pass
        if cached_only:
            return []
        try:
            words = [(item["start_ms"] / 1000, item["end_ms"] / 1000) for item in self.db.query_all(
                "SELECT start_ms, end_ms FROM transcript_words WHERE transcript_id=? ORDER BY start_ms", (row["transcript_id"],))]
            events = reaction_audio.reaction_events(reaction_audio.energy_envelope(Path(str(row["audio_path"]))), words)
        except (OSError, ValueError, ImportError):
            return []
        try:
            temporary = path.with_name(path.name + ".partial")
            temporary.write_text(json.dumps({"fingerprint": fingerprint, "events": events}), encoding="utf-8")
            temporary.replace(path)
        except OSError:
            pass
        return events

    # -- public ------------------------------------------------------------
    def highlights(self, source_id: str, *, refresh: bool = False, cached_only: bool = False) -> dict[str, Any]:
        source = self.db.query_one("SELECT id, filename, original_path FROM sources WHERE id=?", (source_id,))
        if not source:
            raise KeyError("source not found")
        cache = self._load(source_id)
        notes: list[str] = []
        changed = False

        video_id = youtube_video_id(source.get("filename") or "")
        youtube = cache.get("youtube") or {}
        stale = not youtube or self.now() - float(youtube.get("fetched_at") or 0) > YOUTUBE_MAX_AGE_S
        if video_id and (refresh or stale) and not cached_only:
            try:
                youtube = {"fetched_at": self.now(), "info": self._youtube(video_id)}
                changed = True
            except (OSError, ValueError, KeyError) as exc:
                notes.append(f"YouTube replay data unavailable: {str(exc)[:120]}")
        if not video_id:
            youtube = {}

        original = Path(str(source.get("original_path") or ""))
        subtitles = cache.get("subtitles") or {}
        try:
            stat = original.stat()
            fingerprint = [stat.st_size, stat.st_mtime_ns]
        except OSError:
            fingerprint = None
            notes.append("Original episode file is not available; subtitle tags were not read.")
        if fingerprint and (refresh or subtitles.get("fingerprint") != fingerprint) and not cached_only:
            try:
                subtitles = self._subtitles(original, fingerprint)
                changed = True
            except OSError as exc:
                notes.append(f"Subtitle tags unavailable: {str(exc)[:120]}")
        if changed:
            self._save(source_id, {"youtube": youtube, "subtitles": subtitles})
        events = subtitles.get("events") or []
        # Subtitles that tag laughs and crowd reactions say who reacted and are
        # the better evidence. Without them (podcasts, stand-up, YouTube) the
        # only trace of a reaction is sound with no words; in edited television
        # that same measure is mostly music, so it is not offered there.
        tagged = any(event["kind"] in {"laugh", "crowd"} for event in events)
        wordless = [] if tagged else [event for event in self.reactions(source_id, cached_only=cached_only)
                                       if float(event["duration"]) >= MIN_REACTION_S]
        result = {
            "source_id": source_id,
            "youtube": youtube_summary(youtube["info"]) if youtube.get("info") else None,
            "subtitles": subtitles_summary(str(subtitles.get("track") or ""), events) if events else None,
            "reactions": reactions_summary(wordless) if wordless else None,
            "notes": notes,
            "computed": bool(youtube or subtitles or wordless),
        }
        if not result["youtube"] and not video_id:
            notes.append("Not a YouTube download (no video id in the file name): no replay graph.")
        if subtitles and not events:
            notes.append("No subtitle track with speaker or reaction tags was found.")
        return result


def transcript_markers(highlights: dict[str, Any]) -> list[tuple[float, str]]:
    """Timed marker lines for the transcript reader: chapters, replay peaks, laughs and crowd reactions."""
    markers: list[tuple[float, str]] = []
    youtube = highlights.get("youtube") or {}
    for chapter in youtube.get("chapters") or []:
        markers.append((float(chapter["start_s"]), f"## CHAPTER: {chapter['title']}" + (" (ad — skip)" if chapter.get("ad") else "")))
    for rank, peak in enumerate(youtube.get("replay_peaks") or [], 1):
        markers.append((float(peak["start_s"]), f">> REPLAY PEAK #{rank} (score {peak['score']}): viewers rewatched "
                                                  f"{_stamp(peak['start_s'])}–{_stamp(peak['end_s'])}"))
    for event in (highlights.get("subtitles") or {}).get("events") or []:
        if event["kind"] in {"laugh", "crowd"}:
            markers.append((float(event["t"]), f"~ ({event['label']})"))
    for event in (highlights.get("reactions") or {}).get("events") or []:
        markers.append((float(event["t"]), f"~ (sound, no words: {float(event['duration']):.1f} s)"))
    markers.sort(key=lambda item: item[0])
    return markers


def subtitle_speakers(highlights: dict[str, Any]) -> list[tuple[float, str]]:
    return [(float(e["t"]), str(e["who"])) for e in (highlights.get("subtitles") or {}).get("events") or []
            if e["kind"] == "speaker" and e.get("who")]
