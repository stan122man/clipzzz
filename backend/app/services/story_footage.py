"""Bounded local footage search and two-source story editing.

No downloads, original writes, full-film imports or transcription jobs. Indexes
are disposable, fingerprinted caches; timeline writes use optimistic revisions.
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import math
import re
import subprocess
import textwrap
import threading
from pathlib import Path
from uuid import uuid4

from PIL import Image, ImageDraw

from .timelines import RevisionConflict, TimelineError

_WORK_LOCK = threading.Lock()


def story_title(title: str, start: float, end: float) -> dict:
    lines = textwrap.wrap(" ".join(title.split())[:110], width=32)[:3]
    return {"id": "story-headline", "text": "\n".join(lines) or "Behind the scenes",
            "start": start, "end": end, "x": 5, "y": 7,
            "style": {"fontFamily": "Arial Black", "fontSize": 44, "fontWeight": 900,
                      "italic": False, "underline": False, "color": "#FFFFFF",
                      "backgroundColor": "#000000", "backgroundEnabled": False,
                      "borderRadius": 0, "width": 90, "align": "center"}}


def parse_srt(text: str) -> list[dict]:
    def seconds(value: str) -> float:
        h, m, s = value.replace(",", ".").split(":")
        return int(h) * 3600 + int(m) * 60 + float(s)
    result = []
    for block in re.split(r"\n\s*\n", text.replace("\r", "").strip()):
        match = re.search(r"(\d+:\d+:\d+[,.]\d+)\s*-->\s*(\d+:\d+:\d+[,.]\d+)[^\n]*\n(.+)", block, re.S)
        if match:
            result.append({"start": seconds(match[1]), "end": seconds(match[2]),
                           "text": re.sub(r"<[^>]*>|\{[^}]*\}", "", " ".join(match[3].split()))[:700]})
    return result


class StoryFootageService:
    def __init__(self, operations):
        self.ops = operations
        self.config, self.db = operations.config, operations.db
        self.root = self.config.cache_dir / "story-footage"
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, profile_id: str, library_path: str) -> Path:
        # Use the same catalogue boundary as the episode importer. Resolving
        # symlinks before comparison prevents escaping the authorised library.
        wanted = Path(library_path).resolve()
        catalogue = self.ops.list_episode_library(profile_id)
        if not any(Path(item["path"]).resolve() == wanted for item in catalogue["episodes"]):
            raise TimelineError("Choose a video returned by this show's episode library.")
        return wanted

    @staticmethod
    def _fingerprint(path: Path) -> str:
        stat = path.stat()
        return hashlib.sha256(f"{path}|{stat.st_size}|{stat.st_mtime_ns}".encode()).hexdigest()[:32]

    def _run(self, command: list[str], timeout: int = 90) -> bytes:
        try:
            result = subprocess.run(command, capture_output=True, timeout=timeout,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except subprocess.TimeoutExpired as exc:
            raise TimelineError("Local movie preparation timed out. Try a shorter shot.") from exc
        if result.returncode:
            raise TimelineError("Could not read this local footage: " + result.stderr.decode(errors="replace")[-600:])
        return result.stdout

    def _index(self, path: Path) -> dict:
        cache = self.root / (self._fingerprint(path) + ".json")
        if cache.is_file():
            return json.loads(cache.read_text(encoding="utf-8"))
        probe = json.loads(self._run([self.config.ffprobe_path, "-v", "error", "-show_streams",
                                     "-show_chapters", "-show_format", "-of", "json", str(path)]))
        streams = [s for s in probe.get("streams", []) if s.get("codec_type") == "subtitle"
                   and s.get("codec_name") in {"subrip", "ass", "ssa", "mov_text", "webvtt"}
                   and s.get("tags", {}).get("language", "eng") in {"eng", "en", "und"}
                   and not s.get("disposition", {}).get("forced")
                   and not re.search(r"foreign|forced|commentary", s.get("tags", {}).get("title", ""), re.I)]
        streams.sort(key=lambda s: (bool(s.get("tags", {}).get("title")), s["index"]))
        subtitles = []
        if streams:
            raw = self._run([self.config.ffmpeg_path, "-v", "error", "-i", str(path), "-map",
                             f"0:{streams[0]['index']}", "-f", "srt", "-"], timeout=180)
            subtitles = parse_srt(raw.decode("utf-8", errors="replace"))
        data = {"duration": float(probe["format"]["duration"]), "subtitles": subtitles,
                "chapters": [{"start": float(c["start_time"]), "end": float(c["end_time"]),
                              "text": c.get("tags", {}).get("title", "Chapter")}
                             for c in probe.get("chapters", [])]}
        temp = cache.with_suffix(".tmp")
        temp.write_text(json.dumps(data), encoding="utf-8")
        temp.replace(cache)
        return data

    def search(self, profile_id: str, library_path: str, query: str) -> dict:
        path = self._path(profile_id, library_path)
        with _WORK_LOCK:
            data = self._index(path)
        terms = set(re.findall(r"[\w'-]+", query.casefold())) - {"the", "a", "of", "and", "in", "to", "is"}
        hits = []
        for kind in ("chapters", "subtitles"):
            for row in data[kind]:
                score = len(terms.intersection(re.findall(r"[\w'-]+", row["text"].casefold())))
                if score or (not query.strip() and kind == "chapters"):
                    hits.append({**row, "kind": kind, "score": score})
        hits.sort(key=lambda r: (-r["score"], r["start"]))
        return {"path": str(path), "duration": data["duration"], "matches": hits[:30],
                "subtitle_count": len(data["subtitles"]), "chapter_count": len(data["chapters"]),
                "method": "Local English subtitle / chapter keyword search, not visual recognition.",
                "next_step": "Inspect a short matching range before attaching it. Empty query lists chapters; do not invent timestamps or use unrelated filler."}

    def inspect(self, profile_id: str, library_path: str, start: float, end: float) -> dict:
        path = self._path(profile_id, library_path)
        with _WORK_LOCK:
            data = self._index(path)
            if not all(math.isfinite(v) for v in (start, end)) or not 0 <= start < end <= data["duration"] or not .5 <= end - start <= 30:
                raise TimelineError("Inspect a movie range between 0.5 and 30 seconds inside the video.")
            sheet = Image.new("RGB", (960, 210), "#08090b")
            draw = ImageDraw.Draw(sheet)
            times = [start + (end - start) * fraction for fraction in (.05, .5, .95)]
            for i, time in enumerate(times):
                raw = self._run([self.config.ffmpeg_path, "-v", "error", "-ss", f"{time:.6f}", "-i", str(path),
                                 "-map", "0:v:0", "-frames:v", "1", "-vf", "scale=trunc(iw*sar/2)*2:ih,setsar=1,scale=320:180:force_original_aspect_ratio=decrease,pad=320:180:(ow-iw)/2:(oh-ih)/2",
                                 "-threads", "2", "-f", "image2pipe", "-vcodec", "mjpeg", "-"])
                sheet.paste(Image.open(io.BytesIO(raw)), (320 * i, 0))
                draw.text((320 * i + 8, 186), f"Movie {time:.3f}s", fill="white")
            token = uuid4().hex
            proof = {"profile_id": profile_id, "path": str(path), "fingerprint": self._fingerprint(path), "start": start, "end": end}
            (self.root / f"proof-{token}.json").write_text(json.dumps(proof), encoding="utf-8")
            buffer = io.BytesIO(); sheet.save(buffer, format="JPEG", quality=87)
        return {**proof, "proof_id": token, "sample_times": times, "image": base64.b64encode(buffer.getvalue()).decode(),
                "note": "Three source frames only. Check the subject survives the lower-panel crop. Not proof of motion, audio or a perfect scene match."}

    def attach(self, candidate_id: str, proof_id: str, clip_start: float, expected_revision: int, reason: str) -> dict:
        if not re.fullmatch(r"[a-f0-9]{32}", proof_id):
            raise TimelineError("Inspect the movie range first.")
        file = self.root / f"proof-{proof_id}.json"
        if not file.is_file():
            raise TimelineError("Movie proof is missing. Inspect the range again.")
        proof = json.loads(file.read_text(encoding="utf-8"))
        candidate = self.db.query_one("SELECT profile_id FROM clip_candidates WHERE id=?", (candidate_id,))
        if not candidate or candidate["profile_id"] != proof["profile_id"]:
            raise TimelineError("Movie proof must belong to the same show as the clip.")
        path = self._path(proof["profile_id"], proof["path"])
        if self._fingerprint(path) != proof["fingerprint"]:
            raise TimelineError("Movie changed since inspection. Inspect it again.")
        timeline, revision = self.ops.timeline_service.get_or_create(candidate_id)
        if revision != expected_revision:
            raise RevisionConflict("Clip changed. Re-read it before adding movie footage.")
        if timeline["layout"] != "lotr_story":
            raise TimelineError("Use the Story split template for this clip first.")
        duration = proof["end"] - proof["start"]
        clip_end = clip_start + duration
        if not math.isfinite(clip_start) or clip_start < timeline["clip_start"] or clip_end > timeline["clip_end"] + .001:
            raise TimelineError("The movie shot must fit inside the extras clip's source-time range.")
        overlays = list(timeline.get("overlays", []))
        if len(overlays) >= 40:
            raise TimelineError("This clip already has 40 footage layers. Remove an unused one first.")
        if any(o.get("placement") == "story_bottom" and o["start"] < clip_end - .001 and o["end"] > clip_start + .001 for o in overlays):
            raise TimelineError("Movie shots overlap. Remove or trim the old lower-panel shot first.")
        asset = self.config.cache_dir / "broll" / f"story-{proof_id}.mp4"
        asset.parent.mkdir(parents=True, exist_ok=True)
        with _WORK_LOCK:
            if not asset.is_file():
                temp = asset.with_name(asset.stem + ".partial.mp4")
                try:
                    self._run([self.config.ffmpeg_path, "-v", "error", "-y", "-ss", f"{proof['start']:.6f}",
                               "-i", str(path), "-t", f"{duration:.6f}", "-map", "0:v:0", "-an", "-sn",
                               "-vf", "scale=trunc(iw*sar/2)*2:ih,setsar=1,scale=1280:720:force_original_aspect_ratio=decrease:force_divisible_by=2",
                               "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-threads", "2",
                               "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(temp)], timeout=180)
                    temp.replace(asset)
                finally:
                    temp.unlink(missing_ok=True)
        overlays.append({"id": f"story-{proof_id}", "asset": str(asset), "start": clip_start, "end": clip_end,
                         "placement": "story_bottom", "asset_start": 0, "x": 0, "y": 58, "width": 100})
        saved, revision = self.ops.timeline_service.save(candidate_id, {**timeline, "overlays": overlays}, actor="agent",
                                                 expected_revision=expected_revision, reason="Matched local movie shot: " + reason[:500])
        return {"candidate_id": candidate_id, "revision": revision, "overlay": saved["overlays"],
                "audio": "Movie audio removed; extras audio unchanged.", "draft_required": True}
