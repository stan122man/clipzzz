"""What a page actually posts, as guidance for the model that picks moments.

The picker used to work from fixed text ("typically 45-150 seconds") and never
saw the outcome of its picks. The library already holds that outcome: which
clips were exported, how long they are, how the user moved the boundaries of
AI picks before exporting, and which moments were marked not good enough.
This turns it into a short block of text for the picking prompts.
"""
from __future__ import annotations

import statistics
from typing import Any, Optional

MIN_EXPORTS = 8          # fewer than this is anecdote, not a pattern
MIN_EPISODE_MS = 10 * 60 * 1000
EXAMPLES = 8
REJECTED_EXAMPLES = 8
MOVED_MS = 3000          # a boundary moved by more than this was a real correction


def _percentile(values: list[float], fraction: float) -> float:
    ordered = sorted(values)
    return ordered[max(0, min(len(ordered) - 1, int(round(fraction * (len(ordered) - 1)))))]


def _round5(seconds: float) -> int:
    return int(round(seconds / 5.0) * 5)


def exported_lengths(db: Any, profile_id: str) -> Optional[dict[str, Any]]:
    """Length pattern of this page's exported clips cut from episodes, or None when too few."""
    rows = db.query_all(
        """SELECT c.start_ms, c.end_ms, c.original_start_ms, c.original_end_ms
        FROM clip_candidates c JOIN sources s ON s.id = c.source_id JOIN transcripts t ON t.source_id = s.id
        WHERE c.profile_id = ? AND c.status = 'exported' AND s.duration_ms >= ? AND t.engine <> 'montage'""",
        (profile_id, MIN_EPISODE_MS))
    if len(rows) < MIN_EXPORTS:
        return None
    lengths = [(row["end_ms"] - row["start_ms"]) / 1000 for row in rows]
    earlier = [(row["original_start_ms"] - row["start_ms"]) / 1000 for row in rows
               if row["original_start_ms"] - row["start_ms"] > MOVED_MS]
    later = [(row["end_ms"] - row["original_end_ms"]) / 1000 for row in rows
             if row["end_ms"] - row["original_end_ms"] > MOVED_MS]
    return {
        "count": len(rows),
        "low": _round5(_percentile(lengths, .25)),
        "median": _round5(statistics.median(lengths)),
        "high": _round5(_percentile(lengths, .75)),
        "started_earlier": {"count": len(earlier), "median": round(statistics.median(earlier))} if len(earlier) >= 4 else None,
        "ended_later": {"count": len(later), "median": round(statistics.median(later))} if len(later) >= 4 else None,
    }


def _spoken(db: Any, source_id: str, start_ms: int, end_ms: int, *, last: bool, words: int = 14) -> str:
    order = "DESC" if last else "ASC"
    rows = db.query_all(
        f"""SELECT w.text FROM transcript_words w JOIN transcripts t ON t.id = w.transcript_id
        WHERE t.source_id = ? AND w.start_ms >= ? AND w.end_ms <= ? ORDER BY w.start_ms {order} LIMIT ?""",
        (source_id, start_ms - 50, end_ms + 50, words))
    texts = [str(row["text"]).strip() for row in rows]
    return " ".join(reversed(texts) if last else texts)


def page_pick_guidance(db: Any, profile_id: str) -> str:
    """A block of text for picking prompts; empty when the page has no history yet."""
    parts: list[str] = []
    lengths = exported_lengths(db, profile_id)
    if lengths:
        line = (
            f"What this page actually posts ({lengths['count']} exported clips): most run {lengths['low']}-{lengths['high']} "
            f"seconds (median {lengths['median']}). Aim for that range; a moment that needs longer may run longer."
        )
        earlier, later = lengths["started_earlier"], lengths["ended_later"]
        if earlier:
            line += (
                f" When the user corrected a pick before exporting, the usual fix was starting it earlier "
                f"({earlier['count']} clips, median {earlier['median']} s more setup)"
                + (f" or letting it run longer ({later['count']} clips, median {later['median']} s)" if later else "")
                + ". Picks tend to open too late: before fixing the start, check the first line makes sense to "
                "someone who has not heard the minute before it; if it does not, start at the line that sets it up."
            )
        parts.append(line)

    examples = db.query_all(
        """SELECT c.title, c.source_id, c.start_ms, c.end_ms
        FROM clip_candidates c JOIN sources s ON s.id = c.source_id JOIN transcripts t ON t.source_id = s.id
        WHERE c.profile_id = ? AND c.status = 'exported' AND s.duration_ms >= ? AND t.engine <> 'montage'
        ORDER BY c.updated_at DESC, c.id LIMIT ?""",
        (profile_id, MIN_EPISODE_MS, EXAMPLES))
    shown = []
    for row in examples:
        opens = _spoken(db, row["source_id"], row["start_ms"], row["end_ms"], last=False)
        closes = _spoken(db, row["source_id"], row["start_ms"], row["end_ms"], last=True)
        if not opens:
            continue
        seconds = round((row["end_ms"] - row["start_ms"]) / 1000)
        shown.append(f'- "{str(row["title"])[:80]}" ({seconds} s). Opens: "{opens}…" Ends: "…{closes}"')
    if shown:
        parts.append("Clips the user finished and exported from this page (the standard to match):\n" + "\n".join(shown))

    rejected = db.query_all(
        """SELECT title, status_reason FROM moments WHERE profile_id = ? AND status = 'rejected'
        ORDER BY updated_at DESC, id LIMIT ?""", (profile_id, REJECTED_EXAMPLES))
    if rejected:
        parts.append(
            "Moments the user marked not good enough (do not pick these again, and be wary of moments like them):\n"
            + "\n".join(f'- "{str(row["title"])[:80]}"' + (f" — {row['status_reason']}" if row.get("status_reason") else "")
                        for row in rejected))
    return "\n\n".join(parts)
