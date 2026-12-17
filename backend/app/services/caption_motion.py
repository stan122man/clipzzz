"""Video-time word animation shared mathematically with captionMotion.ts.

Motion is measured against the Opus reference export: every entrance starts on
the first output frame that shows the card/word, then moves in equal linear
steps (a 120 ms slide at 25 fps is exactly 30, 20, 10, 0 px at 1080 wide).
Eased curves looked like a one-frame jump followed by a crawl at 25-30 fps.
"""

import math
import re
from decimal import Decimal, ROUND_HALF_UP

CAPTION_MICRO_GAP_SECONDS = .25
# Opus slides each card in from 20 px right of centre on a 720 px canvas.
CAPTION_SLIDE_DISTANCE = .028


def caption_highlight_end(end: float, next_start: float | None) -> float:
    return next_start if next_start is not None and 0 <= next_start - end <= CAPTION_MICRO_GAP_SECONDS + 1e-6 else end


def caption_display_end(end: float, next_start: float | None) -> float:
    return min(next_start if next_start is not None else float("inf"), max(end + .15, caption_highlight_end(end, next_start)))


def ass_centiseconds(seconds: float) -> float:
    """Round exactly like ``ass_timestamp`` so motion samples match event times."""
    return int(Decimal(str(max(0., seconds) * 100)).quantize(Decimal("1"), rounding=ROUND_HALF_UP)) / 100


def caption_frame_start(time: float, fps: float) -> float:
    """First output frame at or after ``time``: frame one of every entrance."""
    return math.ceil(time * fps - 1e-6) / fps


def caption_motion_progress(time: float, start: float, duration_ms: float, fps: float) -> float:
    """Linear 0..1 progress, frame-aligned so every entrance has the same steps."""
    if duration_ms <= 0:
        return 1.
    elapsed = time - caption_frame_start(start, fps)
    return max(0., min(1., elapsed * 1000 / duration_ms))


def caption_fade_opacity(time: float, start: float, duration_ms: float, fps: float) -> float:
    """Fade counts the first visible frame as one step, so it is never blank."""
    if duration_ms <= 0:
        return 1.
    frame_ms = 1000 / fps
    elapsed = max(0., time - caption_frame_start(start, fps)) * 1000
    return max(0., min(1., (elapsed + frame_ms) / (duration_ms + frame_ms)))


def caption_pop_scale(time: float, start: float, duration_ms: float, intensity: float, fps: float) -> float:
    return 1 + (intensity - 1) * (1 - caption_motion_progress(time, start, duration_ms, fps))


def caption_slide_offset(time: float, start: float, duration_ms: float, fps: float, width: float) -> float:
    """Card entrance offset in output pixels (positive = right of centre)."""
    return width * CAPTION_SLIDE_DISTANCE * (1 - caption_motion_progress(time, start, duration_ms, fps))


def caption_motion_encoded(document: str, animation: str) -> bool:
    """Whether a rendered ASS document actually carries the chosen motion.

    Motion is baked as static per-frame events, so look for the per-frame
    values themselves rather than libass transform tags.
    """
    scaled = re.search(r"\\fscx(?!100\.000)\d+\.\d+", document) is not None
    if animation == "pop":
        return scaled
    if animation == "fade":
        return re.search(r"\\alpha&H(?!00&|FF&)[0-9A-F]{2}&", document) is not None
    if animation == "slide_left":
        return re.search(r"^Dialogue: \d+,[^,]*,[^,]*,Clipzzz,,[1-9]\d*,", document, re.M) is not None
    # Static styles never scale or use transforms; invisible placeholders are fine.
    return r"\1c" in document and r"\t(" not in document and not scaled
