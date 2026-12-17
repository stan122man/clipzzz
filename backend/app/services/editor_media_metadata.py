"""Bounded, cached metadata lookup for added video (never decodes full footage)."""
import json
import math
import subprocess
from functools import lru_cache
from pathlib import Path


@lru_cache(maxsize=256)
def _duration(path: str, size: int, modified_ns: int, ffprobe: str) -> float:
    result = subprocess.run([ffprobe, "-v", "error", "-select_streams", "v:0",
        "-show_entries", "stream=duration:format=duration", "-of", "json", path],
        capture_output=True, text=True, timeout=15, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode:
        raise ValueError("Could not read this video's length. Check the file plays correctly.")
    data = json.loads(result.stdout)
    streams = data.get("streams", [])
    if not streams:
        raise ValueError("This file does not contain a video track.")
    raw = streams[0].get("duration")
    if raw in (None, "N/A"):
        raw = data.get("format", {}).get("duration")
    duration = float(raw or 0)
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError("Could not read this video's length.")
    return duration


def video_duration(path: Path, ffprobe: str) -> float:
    stat = path.stat()
    return _duration(str(path.resolve()), stat.st_size, stat.st_mtime_ns, ffprobe)
