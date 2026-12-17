from __future__ import annotations

import json
import hashlib
import re
from dataclasses import dataclass
from typing import Any, Iterable, Mapping
from uuid import NAMESPACE_URL, uuid5

from ..db import Database
from ..domain import canonical_json, validate_candidate


class CandidateError(RuntimeError):
    pass


HOOK_CUES = ("?", "listen", "look", "imagine", "ever", "here's", "this guy", "you know what", "no way")
CONFLICT_CUES = ("roast", "wrong", "hate", "insane", "crazy", "fight", "argument", "never", "bullshit")
WEAK_OPEN_PATTERN = re.compile(r"^(and|but|so|he|she|it|they|that|because)\b", re.IGNORECASE)


@dataclass(frozen=True)
class RankedCandidate:
    start_ms: int
    end_ms: int
    title: str
    excerpt: str
    overall_score: float
    hook_score: float
    clarity_score: float
    payoff_score: float
    context_score: float
    relevance_score: float
    rationale: str
    warnings: list[str]

    def as_record(self) -> dict[str, Any]:
        return {
            "start_ms": self.start_ms,
            "end_ms": self.end_ms,
            "overall_score": self.overall_score,
            "hook_score": self.hook_score,
            "clarity_score": self.clarity_score,
            "payoff_score": self.payoff_score,
            "context_score": self.context_score,
            "relevance_score": self.relevance_score,
        }


def _clamp(value: float) -> float:
    return round(max(0.0, min(100.0, value)), 2)


def contains_term(text: str, term: str) -> bool:
    """Match lexical cues as complete words/phrases, while keeping punctuation cues literal."""
    normalized = term.casefold()
    if normalized and normalized[0].isalnum() and normalized[-1].isalnum():
        return re.search(rf"(?<!\w){re.escape(normalized)}(?!\w)", text.casefold()) is not None
    return normalized in text.casefold()


def _contains(text: str, terms: Iterable[str]) -> int:
    return sum(1 for term in terms if contains_term(text, term))


def candidate_title(text: str) -> str:
    """Create a short editorial title from the actual words in the clip."""

    cleaned = " ".join(text.split()).strip()
    if not cleaned:
        return "Untitled clip"
    sentences = [part.strip(" -–—,.;:!?") for part in re.split(r"(?<=[.!?])\s+", cleaned) if part.strip()]
    weak_words = {
        "and", "but", "so", "well", "like", "um", "uh", "erm", "you", "know",
        "i", "mean", "because", "then",
    }

    def title_score(sentence: str) -> tuple[float, int]:
        words = re.findall(r"[A-Za-z0-9']+", sentence)
        meaningful = [word for word in words if word.casefold() not in weak_words]
        cue_bonus = 2.5 * _contains(sentence, HOOK_CUES + CONFLICT_CUES)
        question_bonus = 4 if "?" in sentence else 0
        # Prefer a complete, specific thought without drifting too far into the clip.
        return (min(len(meaningful), 12) + cue_bonus + question_bonus, -len(words))

    pool = sentences[:6] or [cleaned]
    chosen = max(pool, key=title_score)
    words = re.findall(r"[A-Za-z0-9']+", chosen)
    while words and words[0].casefold() in weak_words:
        words.pop(0)
    if not words:
        words = re.findall(r"[A-Za-z0-9']+", cleaned)
    title = " ".join(words[:9]).strip()
    return (title or "Untitled clip")[:100]


def score_candidate(start_ms: int, end_ms: int, text: str, profile: Mapping[str, Any]) -> RankedCandidate:
    """Transparent deterministic ranking; no model or hidden state is involved."""

    cleaned = " ".join(text.split()).strip()
    if not cleaned:
        raise CandidateError("candidate transcript cannot be empty")
    first = cleaned[:220]
    last = cleaned[-240:]
    duration_s = (end_ms - start_ms) / 1000
    known_names = [str(value) for value in profile.get("known_names", [])]
    vocabulary = [str(value) for value in profile.get("vocabulary", [])]

    payoff_cues = ("!", "[laughter]", "(laughter)", "laugh", "punchline", "that's why", "and then", "turns out")
    weak_open = WEAK_OPEN_PATTERN.match(first) is not None

    hook = 42 + 9 * _contains(first, HOOK_CUES) + 5 * _contains(first, CONFLICT_CUES) + (8 if len(first.split()) >= 8 else -8)
    context = 76 - (24 if weak_open else 0) + (8 if re.search(r"[.!?]", first) else 0)
    payoff = 38 + 11 * _contains(last, payoff_cues) + (10 if last.endswith(("!", "?", ".", "]", ")")) else -8)
    clarity = 62 + (10 if cleaned.count(".") + cleaned.count("?") + cleaned.count("!") >= 2 else 0)
    clarity -= 12 if len(cleaned.split()) < 20 else 0
    relevance_hits = _contains(cleaned, known_names) * 2 + _contains(cleaned, vocabulary)
    relevance = 35 + min(55, relevance_hits * 12)

    preferred = profile.get("preferred_duration", {})
    minimum = float(preferred.get("min_seconds", 20))
    target = float(preferred.get("target_seconds", 55))
    maximum = float(preferred.get("max_seconds", 120))
    if duration_s < minimum:
        clarity -= 18
        payoff -= 8
    elif duration_s <= target * 1.35:
        clarity += 8
    elif duration_s > maximum:
        clarity -= 22
        context -= 8

    hook, clarity, payoff, context, relevance = map(_clamp, (hook, clarity, payoff, context, relevance))
    weights = profile.get("ranking", {}).get("weights", {})
    configured = {
        "hook": float(weights.get("hook", 0.25)),
        "clarity": float(weights.get("clarity", 0.2)),
        "payoff": float(weights.get("payoff", 0.25)),
        "context": float(weights.get("context", 0.1)),
        "relevance": float(weights.get("relevance", 0.2)),
    }
    weight_total = sum(configured.values()) or 1.0
    overall = _clamp(
        sum(
            score * configured[name]
            for name, score in {
                "hook": hook,
                "clarity": clarity,
                "payoff": payoff,
                "context": context,
                "relevance": relevance,
            }.items()
        )
        / weight_total
    )
    warnings: list[str] = []
    if weak_open:
        warnings.append("May need additional setup before the opening")
    if payoff < 55:
        warnings.append("Payoff is uncertain; consider a longer ending")
    if not re.search(r"[.!?\]\)]$", last):
        warnings.append("Ending may cut before the reaction completes")
    title = candidate_title(cleaned)
    rationale_parts = [
        f"Hook {hook:.0f}",
        f"clarity {clarity:.0f}",
        f"payoff {payoff:.0f}",
        f"context {context:.0f}",
        f"page relevance {relevance:.0f}",
    ]
    return RankedCandidate(
        start_ms=start_ms,
        end_ms=end_ms,
        title=title[:100],
        excerpt=cleaned,
        overall_score=overall,
        hook_score=hook,
        clarity_score=clarity,
        payoff_score=payoff,
        context_score=context,
        relevance_score=relevance,
        rationale="Deterministic rule score: " + "; ".join(rationale_parts) + ".",
        warnings=warnings,
    )


def rank_segment_windows(segments: list[Mapping[str, Any]], profile: Mapping[str, Any], limit: int = 12) -> list[RankedCandidate]:
    if not segments:
        return []
    preferred = profile.get("preferred_duration", {})
    minimum_ms = int(float(preferred.get("min_seconds", 20)) * 1000)
    target_ms = int(float(preferred.get("target_seconds", 55)) * 1000)
    maximum_ms = int(float(preferred.get("max_seconds", 120)) * 1000)
    timing = profile.get("timing", {})
    setup_padding_ms = max(0, int(timing.get("setup_padding_ms", 500)))
    ending_padding_ms = max(0, int(timing.get("ending_padding_ms", 1000)))
    candidates: list[RankedCandidate] = []
    step = max(1, len(segments) // 30)
    for start_index in range(0, len(segments), step):
        start_ms = max(0, int(segments[start_index]["start_ms"]) - setup_padding_ms)
        selected: list[Mapping[str, Any]] = []
        for segment in segments[start_index:]:
            proposed_end = int(segment["end_ms"]) + ending_padding_ms
            if selected and proposed_end - start_ms > maximum_ms:
                break
            selected.append(segment)
            if proposed_end - start_ms >= target_ms:
                break
        if not selected:
            continue
        end_ms = int(selected[-1]["end_ms"]) + ending_padding_ms
        duration = end_ms - start_ms
        if duration < minimum_ms and start_index != 0:
            continue
        text = " ".join(str(segment["text"]) for segment in selected)
        if not text.strip():
            continue
        candidates.append(score_candidate(start_ms, end_ms, text, profile))

    candidates.sort(key=lambda item: (-item.overall_score, item.start_ms, item.end_ms))
    selected_candidates: list[RankedCandidate] = []
    for candidate in candidates:
        duplicate = any(
            max(0, min(candidate.end_ms, existing.end_ms) - max(candidate.start_ms, existing.start_ms))
            / max(1, max(candidate.end_ms, existing.end_ms) - min(candidate.start_ms, existing.start_ms))
            > 0.88
            for existing in selected_candidates
        )
        if not duplicate:
            selected_candidates.append(candidate)
        if len(selected_candidates) >= limit:
            break
    return selected_candidates


class CandidateService:
    def __init__(self, db: Database) -> None:
        self.db = db

    @staticmethod
    def _candidate_id(source_id: str, profile_id: str, start_ms: int, end_ms: int, mode: str = "") -> str:
        seed = f"{source_id}:{profile_id}:{start_ms}:{end_ms}{f':{mode}' if mode else ''}"
        return f"clip-{uuid5(NAMESPACE_URL, seed).hex[:24]}"

    @staticmethod
    def _fingerprint(value: Any) -> str:
        return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()

    def _active_run_id(self, source_id: str, profile_id: str, run_id: str | None = None) -> str | None:
        """Validate the originating pass. Older hosts can omit the run ID."""
        job = self.db.query_one(
            """SELECT id FROM processing_jobs
            WHERE source_id=? AND kind='process_source' AND status='running'
              AND (? IS NULL OR id=?)
              AND CASE WHEN json_valid(payload_json) THEN
                 json_extract(payload_json, '$.target_stage')='codex_auto_clip'
                 AND json_extract(payload_json, '$.profile_id')=? END
            ORDER BY created_at DESC LIMIT 1""",
            (source_id, run_id, run_id, profile_id),
        )
        if run_id and not job:
            raise CandidateError("This Auto Clip request is not running for the selected episode and show.")
        return str(job["id"]) if job else None

    def _template_snapshot(
        self,
        profile_row: Mapping[str, Any],
        connection: Any | None = None,
        template_id: str | None = None,
    ) -> dict[str, Any] | None:
        """Freeze the page template intended for a newly suggested clip."""

        selected_template_id = str(template_id or profile_row.get("default_template_id") or "").strip()
        if not selected_template_id:
            return None
        if connection is None:
            template_row = self.db.query_one(
                "SELECT id,name,config_json FROM clip_templates WHERE id=? AND profile_id=? AND archived_at IS NULL",
                (selected_template_id, profile_row["id"]),
            )
        else:
            selected = connection.execute(
                "SELECT id,name,config_json FROM clip_templates WHERE id=? AND profile_id=? AND archived_at IS NULL",
                (selected_template_id, profile_row["id"]),
            ).fetchone()
            template_row = dict(selected) if selected else None
        if not template_row:
            label = "selected" if template_id else "page default"
            raise CandidateError(f"the {label} template is not available on this page")
        try:
            config = json.loads(template_row["config_json"])
        except (TypeError, json.JSONDecodeError) as exc:
            raise CandidateError("the page default template settings are invalid") from exc
        if not isinstance(config, dict):
            raise CandidateError("the selected template settings are invalid")
        return {"id": template_row["id"], "name": template_row["name"], "config": config}

    def resolve_template_snapshot(self, profile_id: str, template_id: str | None = None) -> dict[str, Any]:
        """Resolve and freeze the exact active template reviewed for future candidates."""

        profile_row = self.db.query_one("SELECT * FROM page_profiles WHERE id=?", (profile_id,))
        if not profile_row:
            raise CandidateError("profile not found")
        snapshot = self._template_snapshot(profile_row, template_id=template_id)
        if not snapshot:
            raise CandidateError("this page has no saved clip template")
        return snapshot

    def _prepared_candidates(
        self,
        source: Mapping[str, Any],
        profile_id: str,
        profile: Mapping[str, Any],
        segments: list[Mapping[str, Any]],
    ) -> list[dict[str, Any]]:
        prepared: list[dict[str, Any]] = []
        source_duration = int(source["duration_ms"])
        for candidate in rank_segment_windows(segments, profile):
            record = candidate.as_record()
            record["end_ms"] = min(record["end_ms"], source_duration)
            if record["start_ms"] >= source_duration or record["end_ms"] <= record["start_ms"]:
                continue
            validate_candidate(record, source_duration)
            prepared.append({
                "id": self._candidate_id(str(source["id"]), profile_id, record["start_ms"], record["end_ms"]),
                **record,
                "title": candidate.title,
                "transcript_excerpt": candidate.excerpt,
                "rationale": candidate.rationale,
                "warnings_json": canonical_json(candidate.warnings),
            })
        return prepared

    @staticmethod
    def _segment_snapshot(segments: list[Mapping[str, Any]]) -> list[dict[str, Any]]:
        return [
            {
                "ordinal": int(segment["ordinal"]),
                "start_ms": int(segment["start_ms"]),
                "end_ms": int(segment["end_ms"]),
                "text": str(segment["text"]),
                "speaker_id": segment.get("speaker_id"),
                "confidence": segment.get("confidence"),
            }
            for segment in segments
        ]

    def preview_reprocessing(self, source_ids: Iterable[str], profile_id: str) -> dict[str, Any]:
        ids = list(dict.fromkeys(str(value).strip() for value in source_ids if str(value).strip()))
        if not ids:
            raise CandidateError("select at least one authorised local source to reprocess")
        if len(ids) > 50:
            raise CandidateError("candidate reprocessing supports at most 50 sources at once")
        profile_row = self.db.query_one("SELECT * FROM page_profiles WHERE id=?", (profile_id,))
        if not profile_row:
            raise CandidateError("profile not found")
        profile = json.loads(profile_row["config_json"])
        template_snapshot = self._template_snapshot(profile_row)
        sources: list[dict[str, Any]] = []
        for source_id in ids:
            source = self.db.query_one("SELECT * FROM sources WHERE id=?", (source_id,))
            if not source:
                raise CandidateError(f"source not found: {source_id}")
            transcript = self.db.query_one("SELECT * FROM transcripts WHERE source_id=?", (source_id,))
            if not transcript:
                raise CandidateError(f"{source['filename']} has no saved transcript to reprocess")
            segments = self.db.query_all(
                "SELECT * FROM transcript_segments WHERE transcript_id=? ORDER BY ordinal", (transcript["id"],)
            )
            if not segments:
                raise CandidateError(f"{source['filename']} has no transcript segments to reprocess")
            prepared = self._prepared_candidates(source, profile_id, profile, segments)
            existing = {
                row["id"] for row in self.db.query_all(
                    "SELECT id FROM clip_candidates WHERE source_id=? AND profile_id=?", (source_id, profile_id)
                )
            }
            candidate_ids = [item["id"] for item in prepared]
            new_count = sum(1 for candidate_id in candidate_ids if candidate_id not in existing)
            sources.append({
                "source_id": source_id,
                "filename": source["filename"],
                "transcript_id": transcript["id"],
                "transcript_fingerprint": self._fingerprint(self._segment_snapshot(segments)),
                "candidate_ids": candidate_ids,
                "proposed_count": len(candidate_ids),
                "new_count": new_count,
                "existing_count": len(candidate_ids) - new_count,
            })
        return {
            "profile_id": profile_id,
            "profile_name": profile_row["name"],
            "profile_fingerprint": self._fingerprint({"config": profile, "template": template_snapshot}),
            "template_snapshot": template_snapshot,
            "sources": sources,
            "proposed_count": sum(item["proposed_count"] for item in sources),
            "new_count": sum(item["new_count"] for item in sources),
            "existing_count": sum(item["existing_count"] for item in sources),
        }

    def apply_reprocessing(self, reviewed: Mapping[str, Any]) -> dict[str, Any]:
        profile_id = str(reviewed.get("profile_id") or "")
        reviewed_sources = list(reviewed.get("sources") or [])
        with self.db.transaction() as connection:
            profile_row = connection.execute("SELECT * FROM page_profiles WHERE id=?", (profile_id,)).fetchone()
            if not profile_row:
                raise CandidateError("the reviewed page profile no longer exists; create a new preview")
            profile_row_data = dict(profile_row)
            profile = json.loads(profile_row_data["config_json"])
            template_snapshot = self._template_snapshot(profile_row_data, connection)
            if self._fingerprint({"config": profile, "template": template_snapshot}) != str(reviewed.get("profile_fingerprint") or ""):
                raise CandidateError("the page profile changed or its default template changed after this preview; review candidate reprocessing again")
            reviewed_template = reviewed.get("template_snapshot")
            if canonical_json(template_snapshot) != canonical_json(reviewed_template):
                raise CandidateError("the page default template changed after this preview; review candidate reprocessing again")
            template_id = str(template_snapshot.get("id") or "") if template_snapshot else None
            template_snapshot_json = canonical_json(template_snapshot) if template_snapshot else None
            applied_sources: list[dict[str, Any]] = []
            inserted_total = 0
            for reviewed_source in reviewed_sources:
                source_id = str(reviewed_source.get("source_id") or "")
                source_row = connection.execute("SELECT * FROM sources WHERE id=?", (source_id,)).fetchone()
                transcript_row = connection.execute("SELECT * FROM transcripts WHERE source_id=?", (source_id,)).fetchone()
                if not source_row or not transcript_row or transcript_row["id"] != reviewed_source.get("transcript_id"):
                    raise CandidateError("a reviewed source or transcript changed; create a new reprocessing preview")
                segments = [dict(row) for row in connection.execute(
                    "SELECT * FROM transcript_segments WHERE transcript_id=? ORDER BY ordinal", (transcript_row["id"],)
                ).fetchall()]
                if self._fingerprint(self._segment_snapshot(segments)) != reviewed_source.get("transcript_fingerprint"):
                    raise CandidateError("a transcript changed after this preview; review candidate reprocessing again")
                source = dict(source_row)
                prepared = self._prepared_candidates(source, profile_id, profile, segments)
                candidate_ids = [item["id"] for item in prepared]
                if candidate_ids != list(reviewed_source.get("candidate_ids") or []):
                    raise CandidateError("candidate boundaries changed after this preview; review reprocessing again")
                inserted = 0
                for item in prepared:
                    cursor = connection.execute(
                        """
                        INSERT OR IGNORE INTO clip_candidates(
                            id, source_id, profile_id, start_ms, end_ms, original_start_ms, original_end_ms,
                            title, transcript_excerpt, overall_score, hook_score, clarity_score, payoff_score,
                            context_score, relevance_score, rationale, warnings_json, template_id, template_snapshot_json
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            item["id"], source_id, profile_id, item["start_ms"], item["end_ms"],
                            item["start_ms"], item["end_ms"], item["title"], item["transcript_excerpt"],
                            item["overall_score"], item["hook_score"], item["clarity_score"],
                            item["payoff_score"], item["context_score"], item["relevance_score"],
                            item["rationale"], item["warnings_json"], template_id, template_snapshot_json,
                        ),
                    )
                    inserted += max(0, cursor.rowcount)
                inserted_total += inserted
                applied_sources.append({
                    "source_id": source_id,
                    "filename": source["filename"],
                    "proposed_count": len(prepared),
                    "new_count": inserted,
                    "existing_count": len(prepared) - inserted,
                })
        return {
            "profile_id": profile_id,
            "profile_name": profile_row["name"],
            "sources": applied_sources,
            "proposed_count": sum(item["proposed_count"] for item in applied_sources),
            "new_count": inserted_total,
            "existing_count": sum(item["existing_count"] for item in applied_sources),
        }

    def generate_clip_candidates(
        self,
        source_id: str,
        profile_id: str = "profile-comedy",
        template_snapshot: Mapping[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        source = self.db.query_one("SELECT * FROM sources WHERE id = ?", (source_id,))
        profile_row = self.db.query_one("SELECT * FROM page_profiles WHERE id = ?", (profile_id,))
        transcript = self.db.query_one("SELECT * FROM transcripts WHERE source_id = ?", (source_id,))
        if not source:
            raise CandidateError("source not found")
        if not profile_row:
            raise CandidateError("profile not found")
        if not transcript:
            raise CandidateError("source has no transcript")
        profile = json.loads(profile_row["config_json"])
        if template_snapshot is None:
            frozen_template = self._template_snapshot(profile_row)
        else:
            frozen_template = dict(template_snapshot)
            if (
                not str(frozen_template.get("id") or "").strip()
                or not str(frozen_template.get("name") or "").strip()
                or not isinstance(frozen_template.get("config"), Mapping)
            ):
                raise CandidateError("the processing job's frozen template settings are invalid")
            frozen_template = {
                "id": str(frozen_template["id"]),
                "name": str(frozen_template["name"]),
                "config": dict(frozen_template["config"]),
            }
        template_id = str(frozen_template.get("id") or "") if frozen_template else None
        template_snapshot_json = canonical_json(frozen_template) if frozen_template else None
        segments = self.db.query_all(
            "SELECT * FROM transcript_segments WHERE transcript_id = ? ORDER BY ordinal", (transcript["id"],)
        )
        prepared = self._prepared_candidates(source, profile_id, profile, segments)
        for candidate in prepared:
            self.db.execute(
                """
                INSERT INTO clip_candidates(
                    id, source_id, profile_id, start_ms, end_ms, original_start_ms, original_end_ms,
                    title, transcript_excerpt, overall_score, hook_score, clarity_score, payoff_score,
                    context_score, relevance_score, rationale, warnings_json, template_id, template_snapshot_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    title=CASE WHEN keep_title THEN title ELSE excluded.title END,
                    transcript_excerpt=excluded.transcript_excerpt,
                    overall_score=excluded.overall_score, hook_score=excluded.hook_score,
                    clarity_score=excluded.clarity_score, payoff_score=excluded.payoff_score,
                    context_score=excluded.context_score, relevance_score=excluded.relevance_score,
                    rationale=CASE WHEN keep_rationale THEN rationale ELSE excluded.rationale END,
                    warnings_json=excluded.warnings_json,
                    updated_at=CURRENT_TIMESTAMP
                """,
                (
                    candidate["id"],
                    source_id,
                    profile_id,
                    candidate["start_ms"],
                    candidate["end_ms"],
                    candidate["start_ms"],
                    candidate["end_ms"],
                    candidate["title"],
                    candidate["transcript_excerpt"],
                    candidate["overall_score"],
                    candidate["hook_score"],
                    candidate["clarity_score"],
                    candidate["payoff_score"],
                    candidate["context_score"],
                    candidate["relevance_score"],
                    candidate["rationale"],
                    candidate["warnings_json"],
                    template_id,
                    template_snapshot_json,
                ),
            )
        return self.db.query_all(
            "SELECT * FROM clip_candidates WHERE source_id = ? AND profile_id = ? ORDER BY overall_score DESC, start_ms",
            (source_id, profile_id),
        )

    def create_from_transcript_range(
        self,
        source_id: str,
        profile_id: str,
        start_ms: int,
        end_ms: int,
        template_id: str | None = None,
        *,
        template_snapshot: Mapping[str, Any] | None = None,
        caption_only: bool = False,
        auto_reframe: bool = False,
        title: str | None = None,
        why: str | None = None,
        request_id: str | None = None,
        run_id: str | None = None,
        associate_run: bool = True,
    ) -> dict[str, Any]:
        """Create a real candidate directly from a transcript selection."""

        if caption_only and auto_reframe:
            raise CandidateError("a clip cannot be caption-only and auto-reframed at the same time")

        source = self.db.query_one("SELECT * FROM sources WHERE id=?", (source_id,))
        profile_row = self.db.query_one("SELECT * FROM page_profiles WHERE id=?", (profile_id,))
        transcript = self.db.query_one("SELECT id FROM transcripts WHERE source_id=?", (source_id,))
        if not source:
            raise CandidateError("source not found")
        if not profile_row:
            raise CandidateError("profile not found")
        if not transcript:
            raise CandidateError("source has no transcript")
        duration_ms = int(source["duration_ms"])
        if start_ms < 0 or end_ms <= start_ms or end_ms > duration_ms:
            raise CandidateError("select a valid transcript range inside the source")
        if end_ms - start_ms < 500:
            raise CandidateError("select at least half a second of transcript")

        words = self.db.query_all(
            """SELECT text FROM transcript_words
               WHERE transcript_id=? AND end_ms>=? AND start_ms<=?
               ORDER BY ordinal""",
            (transcript["id"], start_ms, end_ms),
        )
        text = " ".join(str(word["text"]) for word in words).strip()
        if not text:
            segments = self.db.query_all(
                """SELECT text FROM transcript_segments
                   WHERE transcript_id=? AND end_ms>=? AND start_ms<=?
                   ORDER BY ordinal""",
                (transcript["id"], start_ms, end_ms),
            )
            text = " ".join(str(segment["text"]) for segment in segments).strip()
        if not text:
            raise CandidateError("the selected range has no transcript words")

        profile = json.loads(profile_row["config_json"])
        ranked = score_candidate(start_ms, end_ms, text, profile)
        frozen_template = dict(template_snapshot) if template_snapshot is not None else self._template_snapshot(profile_row, template_id=template_id)
        if caption_only or auto_reframe:
            full_template = frozen_template or {}
            full_config = full_template.get("config", {})
            full_config = dict(full_config) if isinstance(full_config, Mapping) else {}
            output_config = dict(full_config.get("output", {})) if isinstance(full_config.get("output"), Mapping) else {}
            output_config.update({"format": "portrait_9_16", "width": 1080, "height": 1920})
            frozen_template = {
                "id": full_template.get("id"),
                "name": full_template.get("name") or ("Auto reframe" if auto_reframe else "Captions only"),
                "config": {
                    **({"caption_only": True} if caption_only else {"auto_reframe": True}),
                    "captions": dict(full_config.get("captions", {})) if isinstance(full_config.get("captions"), Mapping) else {},
                    "export": dict(full_config.get("export", {})) if isinstance(full_config.get("export"), Mapping) else {},
                    **({
                        "output": output_config,
                        "layout": {"mode": "center", "x": .5, "y": .5, "zoom": 1.0},
                    } if auto_reframe else {}),
                },
            }
        selected_template_id = (str(frozen_template.get("id") or "").strip() or None) if frozen_template else None
        template_snapshot_json = canonical_json(frozen_template) if frozen_template else None
        import_salt = "caption-only" if caption_only else "auto-reframe" if auto_reframe else ""
        finished_import = caption_only or auto_reframe
        run_id = self._active_run_id(source_id, profile_id, run_id) if associate_run and not (request_id or finished_import) else None
        # The run id is part of the identity: a fresh pass that picks the same
        # moment gets its own clip instead of silently updating an old batch's.
        id_salt = ":".join(part for part in (import_salt, request_id or run_id) if part)
        candidate_id = self._candidate_id(source_id, profile_id, start_ms, end_ms, id_salt)
        editor_title = " ".join(str(title or "").split())[:120]
        editor_why = " ".join(str(why or "").split())[:600]
        title = editor_title or (str(source.get("filename") or ranked.title).rsplit(".", 1)[0] if finished_import else ranked.title)
        rationale = editor_why or (
            "Imported as one continuous caption-only clip. The source framing, cuts, speed and audio are preserved."
            if caption_only else
            "Imported as one continuous finished clip, converted to 9:16 and divided into independently reframed camera scenes."
            if auto_reframe else
            "Created from project transcript. " + ranked.rationale
        )
        warnings = [] if finished_import else ranked.warnings
        self.db.execute(
            """
            INSERT INTO clip_candidates(
                id, source_id, profile_id, start_ms, end_ms, original_start_ms, original_end_ms,
                title, transcript_excerpt, overall_score, hook_score, clarity_score, payoff_score,
                context_score, relevance_score, rationale, warnings_json, template_id, template_snapshot_json,
                run_id, building, request_id, keep_title, keep_rationale
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                title=CASE WHEN keep_title AND NOT excluded.keep_title THEN title ELSE excluded.title END,
                keep_title=keep_title OR excluded.keep_title,
                transcript_excerpt=excluded.transcript_excerpt,
                overall_score=excluded.overall_score, hook_score=excluded.hook_score,
                clarity_score=excluded.clarity_score, payoff_score=excluded.payoff_score,
                context_score=excluded.context_score, relevance_score=excluded.relevance_score,
                rationale=CASE WHEN keep_rationale AND NOT excluded.keep_rationale THEN rationale ELSE excluded.rationale END,
                keep_rationale=keep_rationale OR excluded.keep_rationale,
                warnings_json=excluded.warnings_json,
                updated_at=CURRENT_TIMESTAMP
            """,
            (
                candidate_id, source_id, profile_id, start_ms, end_ms, start_ms, end_ms,
                title, ranked.excerpt, ranked.overall_score, ranked.hook_score,
                ranked.clarity_score, ranked.payoff_score, ranked.context_score,
                ranked.relevance_score, rationale,
                canonical_json(warnings), selected_template_id, template_snapshot_json,
                run_id, 1 if run_id else 0, request_id,
                int(finished_import or bool(editor_title)), int(finished_import or bool(editor_why)),
            ),
        )
        created = self.db.query_one("SELECT *, rowid AS _creation_order FROM clip_candidates WHERE id=?", (candidate_id,))
        if not created:
            raise CandidateError("the selected clip could not be created")
        return created
