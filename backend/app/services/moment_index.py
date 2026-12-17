"""Per-episode moment index.

One full read of an episode produces a ranked list of its strong moments. Later
requests ("another clip", "best moment from any episode") pick the best moment
that is still available instead of re-scanning a slice of transcript and
re-offering the same few guesses.

Status of a moment:
* rejected  — stored: the user or agent said not funny / already posted.
* used      — derived live: a clip on the same source covers it (any clip
              status, including exported), so it is never offered again.
* available — everything else.
Re-indexing replaces available moments but keeps rejections, and any new
moment that overlaps a rejected one stays rejected.
"""
from __future__ import annotations

import json
import math
from typing import Any, Iterable, Optional
from uuid import uuid4

KINDS = {"funny", "story", "conflict", "reaction", "insight", "visual", "wholesome", "other"}
MIN_SECONDS = 8.0
MAX_SECONDS = 300.0
MAX_MOMENTS = 60
# Imports shorter than this are clips already, not episodes to index.
MIN_EPISODE_MS = 10 * 60 * 1000
STATUSES = {"available", "used", "rejected"}


class MomentIndexError(ValueError):
    pass


def _overlap_share(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Overlap as a share of the shorter range."""
    overlap = min(a[1], b[1]) - max(a[0], b[0])
    shorter = min(a[1] - a[0], b[1] - b[0])
    return max(0.0, overlap) / shorter if shorter > 0 else 0.0


def _text(value: Any, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit]


_READER_SCORES = ("hook", "standalone", "payoff", "reaction")


def _reader_judgement(item: dict[str, Any]) -> dict[str, Any]:
    """The reader's own ordering and part-scores for a moment, when it gave them.

    `rank` is its forced order within the episode (1 = post this first) and
    `scores` rates hook, standalone, payoff and reaction out of 10. Both are
    optional and kept as given; anything malformed is simply left out.
    """
    judgement: dict[str, Any] = {}
    try:
        rank = int(item.get("rank"))
        if 1 <= rank <= 999:
            judgement["rank"] = rank
    except (TypeError, ValueError):
        pass
    scores = item.get("scores")
    if isinstance(scores, dict):
        for name in _READER_SCORES:
            try:
                val = float(scores[name])
                if not math.isfinite(val):
                    continue
                judgement[name] = round(max(0.0, min(10.0, val)), 1)
            except (KeyError, TypeError, ValueError):
                continue
    return judgement


# How far a boundary may move to land on speech. A model reading transcript
# stamps gives times to the second at best; the line it meant starts within
# that second, and the last line it meant to keep may run a few seconds on.
_START_REACH = 1.0
_START_BACK = 0.3
_END_REACH = 6.0
_BARELY_IN = 0.6
_WORD_REACH = 1.5
_EDGE = 0.05


def snap_to_speech(start: float, end: float, lines: list[tuple[float, float]],
                   words: list[tuple[float, float]]) -> tuple[float, float]:
    """Move a moment's start and end onto spoken-line boundaries.

    `lines` and `words` are (start, end) in seconds, in time order, for the
    stretch of transcript around the moment. The start lands on the first word
    of the line the moment opens with; the end lands on the end of the line it
    closes with, never part-way through a word. Silence after the last line
    (where the laugh is) is left in. Snapping an already-snapped range changes
    nothing.
    """
    # Repeat until nothing moves, so a second snap of the result is a no-op
    # (a word that straddles two lines can take two steps to settle).
    seen = [(start, end)]
    while len(seen) < 5:
        moved = _snap_once(*seen[-1], lines, words)
        if moved in seen:
            return moved
        seen.append(moved)
    return seen[-1]


def _snap_once(start: float, end: float, lines: list[tuple[float, float]],
               words: list[tuple[float, float]]) -> tuple[float, float]:
    new_start, new_end = start, end

    # Start: the line that begins at or just after the given time (a stamp cut
    # to whole seconds is always a little early), else one that began a moment
    # before it, else the start of the word the time falls inside.
    ahead = [line[0] for line in lines if start - _EDGE <= line[0] < start + _START_REACH]
    behind = [line[0] for line in lines if start - _START_BACK <= line[0] < start - _EDGE]
    if ahead:
        new_start = min(ahead)
    elif behind:
        new_start = max(behind)
    else:
        # A "word" several seconds long is a timing fault, not a word to keep.
        inside = [word for word in words if word[0] < start < word[1] and start - word[0] <= _WORD_REACH]
        if inside:
            new_start = inside[0][0]

    # End: only a time that falls inside a spoken line needs moving.
    line = next((item for item in lines if item[0] < end < item[1] - _EDGE), None)
    if line:
        if end - line[0] < _BARELY_IN and line[0] > new_start:
            # Barely into the next line: it was meant to stay out.
            new_end = line[0] - _EDGE
        else:
            # Finish the word being spoken, then the line if it ends soon. A long
            # line is not run to its end: that could add many seconds.
            word = next((item for item in words if item[0] < end < item[1] and item[1] - end <= _WORD_REACH), None)
            if word:
                new_end = word[1]
            if line[1] - new_end <= _END_REACH:
                new_end = line[1]
    return new_start, max(new_end, new_start)


class MomentIndexService:
    def __init__(self, db: Any, signals: Any = None) -> None:
        self.db = db
        self.signals = signals

    # -- evidence ------------------------------------------------------------
    def _evidence(self, source_id: str) -> tuple[list[tuple[float, float, float, Optional[str]]], list[float], list[dict[str, Any]]]:
        if self.signals is None:
            return [], [], []
        try:
            highlights = self.signals.highlights(source_id, cached_only=True)
        except Exception:  # noqa: BLE001 - evidence is optional
            return [], [], []
        peaks = [(float(p["start_s"]), float(p["end_s"]), float(p["score"]), p.get("chapter"))
                 for p in ((highlights.get("youtube") or {}).get("replay_peaks") or [])]
        laughs = [float(e["t"]) for e in ((highlights.get("subtitles") or {}).get("events") or [])
                  if e.get("kind") in {"laugh", "crowd"}]
        reactions = list((highlights.get("reactions") or {}).get("events") or [])
        return peaks, laughs, reactions

    @staticmethod
    def _score_evidence(start: float, end: float, peaks: list, laughs: list, reactions: Optional[list] = None) -> dict[str, Any]:
        overlapping = [p for p in peaks if p[0] < end and p[1] > start]
        best = max(overlapping, key=lambda p: p[2]) if overlapping else None
        # A laugh just after the payoff still belongs to the moment.
        count = sum(1 for t in laughs if start <= t <= end + 5)
        evidence: dict[str, Any] = {}
        if best:
            evidence["replay_peak"] = round(best[2], 2)
            if best[3]:
                evidence["chapter"] = best[3]
        if count:
            evidence["laughs"] = count
        # Sound with no words inside the moment and just after its last line.
        sound = round(sum(float(e["duration"]) for e in reactions or [] if start <= float(e["t"]) <= end + 3), 1)
        if sound:
            evidence["reaction_seconds"] = sound
        return evidence

    @staticmethod
    def _rank(score: float, evidence: dict[str, Any]) -> float:
        # Measured against the clips that were actually exported (pick_eval):
        # the reader's own score orders them best, a replay peak adds a little,
        # and a bonus per subtitle laugh made the order worse (exported moments
        # in an episode's top three fell from 35% to 28%), because it rewards
        # long, chatty stretches. Laughs and wordless reactions stay on the
        # moment as evidence to read; they no longer move it up the list.
        return round(score + 15 * float(evidence.get("replay_peak") or 0), 1)

    # -- boundaries ----------------------------------------------------------
    def snap(self, source_id: str, start: float, end: float) -> tuple[float, float]:
        """`start`/`end` moved onto spoken-line boundaries of the saved transcript."""
        transcript = self.db.query_one("SELECT id FROM transcripts WHERE source_id=?", (source_id,))
        if not transcript:
            return start, end
        low, high = int((start - 12) * 1000), int((end + 12) * 1000)
        lines = [(row["start_ms"] / 1000, row["end_ms"] / 1000) for row in self.db.query_all(
            "SELECT start_ms, end_ms FROM transcript_segments WHERE transcript_id=? AND end_ms>=? AND start_ms<=? ORDER BY start_ms",
            (transcript["id"], low, high))]
        words = [(row["start_ms"] / 1000, row["end_ms"] / 1000) for row in self.db.query_all(
            "SELECT start_ms, end_ms FROM transcript_words WHERE transcript_id=? AND start_ms>=? AND start_ms<=? ORDER BY start_ms",
            (transcript["id"], low, high))]
        return snap_to_speech(start, end, lines, words)

    # -- write ---------------------------------------------------------------
    def save(self, source_id: str, profile_id: str, moments: Iterable[dict[str, Any]], *, model: Optional[str] = None) -> dict[str, Any]:
        source = self.db.query_one("SELECT id, duration_ms FROM sources WHERE id=?", (source_id,))
        if not source:
            raise MomentIndexError("source not found")
        transcript = self.db.query_one("SELECT id, updated_at FROM transcripts WHERE source_id=?", (source_id,))
        if not transcript:
            raise MomentIndexError("this source has no transcript yet; transcribe it before indexing")
        profile = str(profile_id or "").strip()
        if not profile:
            raise MomentIndexError("profile_id is required")
        duration = float(source.get("duration_ms") or 0) / 1000.0
        items = list(moments or [])
        if not items:
            raise MomentIndexError("an index needs at least one moment")
        if len(items) > MAX_MOMENTS:
            raise MomentIndexError(f"at most {MAX_MOMENTS} moments per episode; keep the strongest")

        # One unusable moment must not throw away a whole episode's read: it is
        # left out and reported, and the rest are saved.
        cleaned: list[dict[str, Any]] = []
        skipped: list[str] = []
        for number, item in enumerate(items, 1):
            if not isinstance(item, dict):
                skipped.append(f"moment {number}: not an object")
                continue
            try:
                start, end = float(item.get("start_s")), float(item.get("end_s"))
                score = float(item.get("score"))
            except (TypeError, ValueError):
                skipped.append(f"moment {number}: needs numeric start_s, end_s and score")
                continue
            if not (math.isfinite(start) and math.isfinite(end) and math.isfinite(score)):
                skipped.append(f"moment {number}: start_s, end_s and score must be finite numbers")
                continue
            if duration:
                end = min(end, duration)
            if start < 0 or end - start < MIN_SECONDS or end - start > MAX_SECONDS:
                skipped.append(f"moment {number}: must last {MIN_SECONDS:.0f}-{MAX_SECONDS:.0f} s inside the episode")
                continue
            title = _text(item.get("title"), 120)
            if not title:
                skipped.append(f"moment {number}: needs a title")
                continue
            # Times read off transcript stamps land mid-word; put them on the
            # first word of the opening line and the end of the closing line.
            snapped_start, snapped_end = self.snap(source_id, start, end)
            if duration:
                snapped_end = min(snapped_end, duration)
            if MIN_SECONDS <= snapped_end - snapped_start <= MAX_SECONDS:
                start, end = snapped_start, snapped_end
            kind = str(item.get("kind") or "other").strip().lower()
            cleaned.append({
                "start": start, "end": end, "title": title, "kind": kind if kind in KINDS else "other",
                "score": max(0.0, min(100.0, score)), "hook": _text(item.get("hook"), 300), "why": _text(item.get("why"), 600),
                "reader": _reader_judgement(item),
            })
        if not cleaned:
            raise MomentIndexError("no usable moments: " + "; ".join(skipped[:5]))

        # Keep the stronger of two near-duplicates.
        cleaned.sort(key=lambda m: -m["score"])
        unique: list[dict[str, Any]] = []
        for moment in cleaned:
            if any(_overlap_share((moment["start"], moment["end"]), (k["start"], k["end"])) > .6 for k in unique):
                continue
            unique.append(moment)
        merged = len(cleaned) - len(unique)

        rejected = [(r["start_ms"] / 1000, r["end_ms"] / 1000) for r in self.db.query_all(
            "SELECT start_ms, end_ms FROM moments WHERE source_id=? AND profile_id=? AND status='rejected'", (source_id, profile))]
        fresh = [m for m in unique if not any(_overlap_share((m["start"], m["end"]), r) > .5 for r in rejected)]
        kept_rejected = len(unique) - len(fresh)

        peaks, laughs, reactions = self._evidence(source_id)
        run_id = f"mrun-{uuid4().hex[:16]}"
        with self.db.transaction() as connection:
            connection.execute("DELETE FROM moments WHERE source_id=? AND profile_id=? AND status<>'rejected'", (source_id, profile))
            for moment in fresh:
                evidence = self._score_evidence(moment["start"], moment["end"], peaks, laughs, reactions)
                if moment["reader"]:
                    evidence["reader"] = moment["reader"]
                connection.execute(
                    """INSERT INTO moments(id, source_id, profile_id, start_ms, end_ms, title, kind, score, hook, why, evidence_json, run_id)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (f"mom-{uuid4().hex[:16]}", source_id, profile, int(round(moment["start"] * 1000)), int(round(moment["end"] * 1000)),
                     moment["title"], moment["kind"], moment["score"], moment["hook"], moment["why"], json.dumps(evidence), run_id))
            connection.execute(
                "INSERT INTO moment_index_runs(id, source_id, profile_id, model, moment_count, transcript_updated_at) VALUES (?,?,?,?,?,?)",
                (run_id, source_id, profile, model, len(fresh), transcript.get("updated_at")))
        return {
            "run_id": run_id, "saved": len(fresh), "merged_duplicates": merged, "kept_rejected": kept_rejected,
            "with_replay_peak": sum(1 for m in fresh if self._score_evidence(m["start"], m["end"], peaks, laughs).get("replay_peak")),
            "with_reactions": sum(1 for m in fresh if self._score_evidence(m["start"], m["end"], [], [], reactions).get("reaction_seconds")),
            **({"skipped": skipped} if skipped else {}),
        }

    def mark(self, moment_id: str, status: str, reason: str = "") -> dict[str, Any]:
        status = str(status or "").strip().lower()
        if status not in {"rejected", "available"}:
            raise MomentIndexError("status must be 'rejected' (not funny / already posted) or 'available'")
        changed = self.db.execute(
            "UPDATE moments SET status=?, status_reason=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (status, _text(reason, 200), moment_id))
        if not changed:
            raise MomentIndexError("moment not found")
        return {"moment_id": moment_id, "status": status}

    # -- read ----------------------------------------------------------------
    def page_sources(self, profile_id: str) -> list[dict[str, Any]]:
        """Transcribed (non-montage) episodes of 10+ minutes that belong to a page.

        Shorter imports (a 2-minute bit, a trailer piece) are clips already.
        """
        return self.db.query_all(
            """SELECT s.id, s.filename, s.duration_ms, t.updated_at AS transcript_updated_at
            FROM sources s JOIN transcripts t ON t.source_id = s.id
            WHERE t.engine <> 'montage' AND s.duration_ms >= ? AND (
                EXISTS (SELECT 1 FROM clip_candidates c WHERE c.source_id = s.id AND c.profile_id = ?)
                OR EXISTS (SELECT 1 FROM moments m WHERE m.source_id = s.id AND m.profile_id = ?)
                OR EXISTS (SELECT 1 FROM processing_jobs j WHERE j.source_id = s.id
                           AND json_extract(j.payload_json, '$.profile_id') = ?))
            ORDER BY s.filename""",
            (MIN_EPISODE_MS, profile_id, profile_id, profile_id))

    def coverage(self, profile_id: str, source_id: Optional[str] = None,
                 moments: Optional[list[dict[str, Any]]] = None) -> list[dict[str, Any]]:
        sources = self.page_sources(profile_id)
        if source_id:
            sources = [s for s in sources if s["id"] == source_id] or self.db.query_all(
                """SELECT s.id, s.filename, s.duration_ms, t.updated_at AS transcript_updated_at
                FROM sources s JOIN transcripts t ON t.source_id=s.id WHERE s.id=?""", (source_id,))
        # One pass for the whole page: a per-episode query made the panel take seconds.
        if moments is None:
            moments = self._moments(profile_id=profile_id, source_ids=[s["id"] for s in sources])
        by_source: dict[str, list[dict[str, Any]]] = {}
        for moment in moments:
            by_source.setdefault(moment["source_id"], []).append(moment)
        # SQLite returns the other columns from the MAX(created_at) row.
        runs = {row["source_id"]: row for row in self.db.query_all(
            """SELECT source_id, transcript_updated_at, MAX(created_at) AS created_at
            FROM moment_index_runs WHERE profile_id=? GROUP BY source_id""", (profile_id,))}
        rows = []
        for source in sources:
            run = runs.get(source["id"])
            listed = by_source.get(source["id"], [])
            counts = {status: sum(1 for m in listed if m["status"] == status) for status in STATUSES}
            rows.append({
                "source_id": source["id"], "source": source["filename"], "indexed": bool(run),
                "stale": bool(run and run["transcript_updated_at"] != source["transcript_updated_at"]),
                "indexed_at": run["created_at"] if run else None, **counts,
            })
        return rows

    def _moments(self, *, profile_id: Optional[str], source_ids: Optional[list[str]] = None) -> list[dict[str, Any]]:
        clauses, params = [], []
        if profile_id:
            clauses.append("m.profile_id = ?")
            params.append(profile_id)
        if source_ids is not None:
            if not source_ids:
                return []
            clauses.append(f"m.source_id IN ({','.join('?' * len(source_ids))})")
            params.extend(source_ids)
        rows = self.db.query_all(
            f"""SELECT m.*, s.filename FROM moments m JOIN sources s ON s.id = m.source_id
            {('WHERE ' + ' AND '.join(clauses)) if clauses else ''}""", tuple(params))
        by_source: dict[str, list[dict[str, Any]]] = {}
        involved = sorted({r["source_id"] for r in rows})
        if involved:
            for clip in self.db.query_all(
                    f"""SELECT id, source_id, start_ms, end_ms, status, title, building FROM clip_candidates
                    WHERE source_id IN ({','.join('?' * len(involved))})""", tuple(involved)):
                by_source.setdefault(clip["source_id"], []).append(clip)
        result = []
        for row in rows:
            span = (row["start_ms"] / 1000, row["end_ms"] / 1000)
            used_by = None
            for clip in by_source.get(row["source_id"], []):
                if _overlap_share(span, (clip["start_ms"] / 1000, clip["end_ms"] / 1000)) >= .5:
                    if used_by is None or clip["status"] == "exported":
                        used_by = {"candidate_id": clip["id"], "clip_status": clip["status"], "title": clip["title"],
                                   "finishing": bool(clip.get("building"))}
            evidence = json.loads(row["evidence_json"] or "{}")
            status = "rejected" if row["status"] == "rejected" else "used" if used_by else "available"
            entry = {
                "moment_id": row["id"], "source_id": row["source_id"], "source": row["filename"],
                "start_s": round(span[0], 2), "end_s": round(span[1], 2), "duration_s": round(span[1] - span[0], 1),
                "title": row["title"], "kind": row["kind"], "score": row["score"],
                "rank_score": self._rank(float(row["score"]), evidence), "hook": row["hook"], "why": row["why"],
                "evidence": evidence, "status": status,
            }
            if used_by:
                entry["used_by"] = used_by
            if row["status_reason"]:
                entry["status_reason"] = row["status_reason"]
            result.append(entry)
        # Scores cluster (half of them between 65 and 80), so many moments tie.
        # The reader's own forced order within the episode breaks the tie
        # before falling back to episode order.
        result.sort(key=lambda m: (-m["rank_score"], int((m["evidence"].get("reader") or {}).get("rank") or 999),
                                   m["source"], m["start_s"]))
        return result

    def list(self, *, profile_id: Optional[str] = None, source_id: Optional[str] = None,
             statuses: Iterable[str] = ("available",), limit: int = 20) -> dict[str, Any]:
        wanted = {s for s in statuses if s in STATUSES} or {"available"}
        if source_id:
            source_ids: Optional[list[str]] = [source_id]
        elif profile_id:
            source_ids = [s["id"] for s in self.page_sources(profile_id)]
        else:
            source_ids = None
        everything = self._moments(profile_id=profile_id, source_ids=source_ids)
        moments = [m for m in everything if m["status"] in wanted]
        coverage = self.coverage(profile_id, source_id, everything) if profile_id else []
        return {
            "moments": moments[:max(1, min(100, int(limit)))],
            "total_matching": len(moments),
            "coverage": {
                "indexed": sum(1 for c in coverage if c["indexed"]),
                "unindexed": [c["source_id"] for c in coverage if not c["indexed"]],
                "stale": [c["source_id"] for c in coverage if c["stale"]],
                "episodes": len(coverage),
            } if profile_id else None,
        }
