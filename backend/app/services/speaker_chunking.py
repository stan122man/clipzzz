"""Shared policy for podcasts which need edits inside an existing camera shot."""

import json
from copy import deepcopy
from typing import Any, Mapping

from ..db import Database

# Compatibility defaults only, for shows saved before this was a setting.
SPEAKER_CHUNK_PROFILES = frozenset({"show-podcast-clips"})


def needs_speaker_chunks(profile_id: str, db: Database | None = None, *, config: Mapping[str, Any] | None = None) -> bool:
    """One show policy for obtaining speaker evidence and using it for shots."""
    if config is None and db is not None:
        row = db.query_one("SELECT config_json FROM page_profiles WHERE id=?", (profile_id,))
        try:
            config = json.loads(row["config_json"]) if row else {}
        except (TypeError, ValueError):
            config = {}
    if isinstance(config, Mapping) and isinstance(config.get("speaker_chunks"), bool):
        return config["speaker_chunks"]
    return profile_id in SPEAKER_CHUNK_PROFILES


def subdivide_saved_scenes(timeline: Mapping[str, Any], boundaries: list[float]) -> dict[str, Any]:
    """Add edit handles, preserving existing cuts, crop paths and scene order.

    This is a repair operation, not automatic re-framing. Callers must save
    using an expected revision. Effects whose meaning depends on the whole
    scene need a deliberate re-edit, so refuse rather than reset them silently.
    """
    result = deepcopy(dict(timeline))
    scenes = result.get("camera_scenes") or []
    expansion: dict[str, list[str]] = {}
    output = []
    for scene in scenes:
        start, end = float(scene["start"]), float(scene["end"])
        cuts = [start]
        for boundary in sorted({round(float(value), 3) for value in boundaries}):
            if boundary - cuts[-1] >= 1 and end - boundary >= 1:
                cuts.append(boundary)
        cuts.append(end)
        if len(cuts) == 2:
            output.append(scene)
            expansion[scene["id"]] = [scene["id"]]
            continue
        if (scene.get("slow_zoom") or {}).get("enabled") or (result.get("transition") or {}).get("enabled"):
            raise ValueError("Preserve the existing zoom/transition: review this scene before splitting it.")
        frames = sorted(scene.get("keyframes") or [], key=lambda frame: float(frame["time"]))
        other_times = {round(float(frame["time"]), 3) for other in scenes if other["id"] != scene["id"]
                       for frame in other.get("keyframes") or []}

        def anchor(time: float, identifier: str) -> dict[str, Any]:
            before = max((frame for frame in frames if float(frame["time"]) <= time),
                         key=lambda frame: float(frame["time"]), default=frames[0])
            after = min((frame for frame in frames if float(frame["time"]) >= time),
                        key=lambda frame: float(frame["time"]), default=frames[-1])
            span = float(after["time"]) - float(before["time"])
            amount = (time - float(before["time"])) / span if span else 0
            before_zoom = float(before.get("zoom", scene["crop"]["zoom"]))
            after_zoom = float(after.get("zoom", scene["crop"]["zoom"]))
            return {"id": identifier, "time": round(time, 3),
                    "zoom": before_zoom + (after_zoom - before_zoom) * amount,
                    **{key: float(before[key]) + (float(after[key]) - float(before[key])) * amount
                       for key in ("x", "y")}}

        ids = []
        clip_end_rounded = round(float(result["clip_end"]), 3)
        for index, (left, right) in enumerate(zip(cuts, cuts[1:])):
            left_r = round(float(left), 3)
            right_r = round(float(right), 3)
            piece = deepcopy(scene)
            piece["id"] = scene["id"] if index == 0 else f"{scene['id']}-speaker-{round(left_r * 1000)}"
            piece.update(start=left_r, end=right_r)
            ids.append(piece["id"])
            if frames:
                # Adjacent scenes cannot share a keyframe timestamp. Hold the
                # left path only for its final millisecond, then resume exactly.
                last = right_r if right_r == clip_end_rounded else round(right_r - .001, 3)
                contained = {round(float(frame["time"]), 3): deepcopy(frame) for frame in frames
                             if left_r <= round(float(frame["time"]), 3) <= last}
                first = round(left_r + .001, 3) if left_r in other_times else left_r
                for time in (first, last):
                    if time not in contained:
                        contained[time] = anchor(time, f"{piece['id']}-anchor-{round(time * 1000)}")
                piece["keyframes"] = [contained[time] for time in sorted(contained)]
            output.append(piece)
        expansion[scene["id"]] = ids
    result["camera_scenes"] = output
    if "scene_order" in result:
        result["scene_order"] = [child for parent in result["scene_order"] for child in expansion[parent]]
    return result
