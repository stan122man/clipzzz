"""Small, read-only visual references from the clip's visible source footage."""
from pathlib import Path
import math

from .exports import _relative_cuts, _sequence_segments
from .media import run_cancellable


def reference_samples(timeline: dict, source_time: float | None = None) -> list[dict]:
    base = timeline["clip_start"]
    segments = _sequence_segments(timeline, _relative_cuts(timeline))
    samples = []

    def add(at, label):
        span = next((s for s in segments if base + s[0] <= at < base + s[1]), None)
        if span and all(abs(at - s["source_time"]) > .08 for s in samples):
            samples.append({"source_time": at, "clip_time": span[2] + at - base - span[0], "label": label})

    if source_time is not None and math.isfinite(source_time):
        add(source_time, "Person/scene at the user's playhead")
    # Intersect scenes with visible spans, so removed footage never becomes a reference.
    choices = []
    scenes = timeline.get("camera_scenes") or [{"start": base, "end": timeline["clip_end"]}]
    for start, end, out_start, _ in segments:
        for scene in scenes:
            lo, hi = max(base + start, scene["start"]), min(base + end, scene["end"])
            if hi > lo:
                at = (lo + hi) / 2
                choices.append((out_start + at - base - start, at))
    choices.sort()
    slots = 5 - len(samples)
    if len(choices) > slots:
        choices = [choices[round(i * (len(choices) - 1) / (slots - 1))] for i in range(slots)]
    for _, at in choices:
        add(at, "Clip scene")
    return samples[:5]


def extract_references(source: dict, samples: list[dict], directory: Path, ffmpeg: str, cancelled) -> list[Path]:
    # Only database-owned source paths, never a path supplied by the browser/model.
    media = Path(source["original_path"])
    if not media.is_file():
        media = Path(source.get("proxy_path") or source["original_path"])
    if not media.is_file():
        raise ValueError("The clip's video is unavailable. Relink it or turn off video references.")
    directory.mkdir(parents=True, exist_ok=True)
    paths = []
    for index, sample in enumerate(samples):
        path = directory / f"reference-{index}.jpg"
        result = run_cancellable([str(ffmpeg), "-hide_banner", "-loglevel", "error", "-y",
            "-threads", "2", "-ss", str(sample["source_time"]), "-i", str(media),
            "-map", "0:v:0", "-vf", "scale=1280:1280:force_original_aspect_ratio=decrease",
            "-frames:v", "1", "-an", "-q:v", "2", str(path)], cancelled, timeout=30)
        if result.returncode or not path.is_file() or not path.stat().st_size:
            raise ValueError("Could not capture video references. Try another playhead position or turn off video references.")
        paths.append(path)
    return paths
