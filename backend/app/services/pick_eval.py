"""How well does the moment index agree with the clips that were actually exported?

Every exported clip is a moment the user judged worth posting. For each one
this finds the indexed moment that covers it and asks: how far down the
episode's ranked list was it, and how far were the index's boundaries from the
ones that were exported? That gives one set of numbers to judge any change to
the picker by (a prompt, a ranking weight, a new signal) instead of opinion.

Read-only. A clip made from a moment still counts: the ranking it is judged
against was produced without knowing which moments would be clipped.
"""
from __future__ import annotations

import statistics
from typing import Any, Callable, Optional

MIN_EPISODE_MS = 10 * 60 * 1000
MATCH_OVERLAP = 0.5


def _overlap_share(a: tuple[float, float], b: tuple[float, float]) -> float:
    overlap = min(a[1], b[1]) - max(a[0], b[0])
    shorter = min(a[1] - a[0], b[1] - b[0])
    return max(0.0, overlap) / shorter if shorter > 0 else 0.0


def _percentile(values: list[float], fraction: float) -> float:
    ordered = sorted(values)
    return ordered[max(0, min(len(ordered) - 1, int(round(fraction * (len(ordered) - 1)))))]


def _summary(rows: list[dict[str, Any]], unmatched: int) -> dict[str, Any]:
    if not rows:
        return {"exported_clips": unmatched, "matched": 0, "unmatched": unmatched}
    ranks = [row["rank"] for row in rows]
    starts = [abs(row["start_delta_s"]) for row in rows]
    ends = [abs(row["end_delta_s"]) for row in rows]
    return {
        "exported_clips": len(rows) + unmatched,
        "matched": len(rows),
        "unmatched": unmatched,
        "median_rank": statistics.median(ranks),
        "p90_rank": _percentile(ranks, .9),
        "in_top_3": round(sum(1 for rank in ranks if rank <= 3) / len(ranks), 3),
        "in_top_5": round(sum(1 for rank in ranks if rank <= 5) / len(ranks), 3),
        "in_top_10": round(sum(1 for rank in ranks if rank <= 10) / len(ranks), 3),
        # 1.0 would mean every exported moment was ranked first in its episode.
        "mean_reciprocal_rank": round(sum(1 / rank for rank in ranks) / len(ranks), 3),
        "median_start_error_s": round(statistics.median(starts), 1),
        "median_end_error_s": round(statistics.median(ends), 1),
        "start_within_3s": round(sum(1 for value in starts if value <= 3) / len(starts), 3),
        "end_within_3s": round(sum(1 for value in ends if value <= 3) / len(ends), 3),
        # Positive: the exported clip is longer than the indexed moment.
        "median_length_delta_s": round(statistics.median(row["length_delta_s"] for row in rows), 1),
    }


def evaluate(db: Any, moment_index: Any, profile_id: Optional[str] = None,
             rank_score: Optional[Callable[[dict[str, Any]], float]] = None, *, details: bool = False) -> dict[str, Any]:
    """Rank and boundary agreement between the index and exported clips.

    `rank_score` maps a moment (as listed by the index) to the number it is
    ordered by; the default is the index's own rank_score. Passing another
    function scores a proposed ranking against the same exports.
    """
    clips = db.query_all(
        f"""SELECT c.id, c.profile_id, c.source_id, c.title, c.start_ms, c.end_ms
        FROM clip_candidates c JOIN sources s ON s.id = c.source_id JOIN transcripts t ON t.source_id = s.id
        WHERE c.status = 'exported' AND s.duration_ms >= ? AND t.engine <> 'montage'
        {'AND c.profile_id = ?' if profile_id else ''}""",
        (MIN_EPISODE_MS, profile_id) if profile_id else (MIN_EPISODE_MS,))
    score = rank_score or (lambda moment: float(moment["rank_score"]))
    by_episode: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for clip in clips:
        by_episode.setdefault((clip["profile_id"], clip["source_id"]), []).append(clip)

    rows: list[dict[str, Any]] = []
    unmatched: dict[str, int] = {}
    unindexed = 0
    for (profile, source_id), episode_clips in by_episode.items():
        moments = moment_index._moments(profile_id=profile, source_ids=[source_id])
        if not moments:
            unindexed += len(episode_clips)
            continue
        ordered = sorted(moments, key=lambda moment: (-score(moment), moment["start_s"]))
        position = {moment["moment_id"]: place for place, moment in enumerate(ordered, 1)}
        for clip in episode_clips:
            span = (clip["start_ms"] / 1000, clip["end_ms"] / 1000)
            covering = [moment for moment in moments
                        if _overlap_share(span, (moment["start_s"], moment["end_s"])) >= MATCH_OVERLAP]
            if not covering:
                unmatched[profile] = unmatched.get(profile, 0) + 1
                continue
            best = max(covering, key=lambda moment: _overlap_share(span, (moment["start_s"], moment["end_s"])))
            rows.append({
                "profile_id": profile, "candidate_id": clip["id"], "title": clip["title"], "moment_id": best["moment_id"],
                "moment_title": best["title"], "rank": position[best["moment_id"]], "moments_in_episode": len(moments),
                "start_delta_s": round(span[0] - best["start_s"], 2), "end_delta_s": round(span[1] - best["end_s"], 2),
                "length_delta_s": round((span[1] - span[0]) - (best["end_s"] - best["start_s"]), 2),
            })

    pages = sorted({row["profile_id"] for row in rows} | set(unmatched))
    result = {
        "overall": _summary(rows, sum(unmatched.values())),
        "by_page": {page: _summary([row for row in rows if row["profile_id"] == page], unmatched.get(page, 0)) for page in pages},
        "exported_clips_on_unindexed_episodes": unindexed,
    }
    if details:
        result["clips"] = sorted(rows, key=lambda row: -row["rank"])
    return result
