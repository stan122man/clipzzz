from __future__ import annotations

import json
import inspect
from typing import Any, Iterable
from uuid import uuid4

from ..db import Database
from ..domain import canonical_json, ms_to_seconds


class BatchError(RuntimeError):
    pass


TERMINAL_JOB_STATUSES = {"completed", "failed", "cancelled"}
PROCESSING_TARGETS = {"proxy", "transcript", "candidates"}


def _unique_source_ids(values: Iterable[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        source_id = str(value).strip()
        if source_id and source_id not in seen:
            seen.add(source_id)
            result.append(source_id)
    if not result:
        raise BatchError("at least one source is required")
    if len(result) > 50:
        raise BatchError("a batch may contain at most 50 sources")
    return result


class BatchService:
    def __init__(self, db: Database, jobs: Any) -> None:
        self.db = db
        self.jobs = jobs

    def _profile(self, profile_id: str) -> dict[str, Any]:
        profile = self.db.query_one("SELECT * FROM page_profiles WHERE id=?", (profile_id,))
        if not profile:
            raise BatchError("profile not found")
        return profile

    def _source_rows(self, source_ids: list[str]) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for source_id in source_ids:
            row = self.db.query_one("SELECT * FROM sources WHERE id=?", (source_id,))
            if not row:
                raise BatchError(f"source not found: {source_id}")
            rows.append(row)
        return rows

    def _refresh(self, batch_id: str) -> dict[str, Any]:
        batch = self.db.query_one("SELECT * FROM batch_jobs WHERE id=?", (batch_id,))
        if not batch:
            raise BatchError("batch job not found")
        items = self.db.query_all(
            """SELECT i.ordinal, i.source_id, i.processing_job_id, s.filename,
                      j.status, j.stage, j.progress, j.error, j.pause_requested, j.payload_json
               FROM batch_job_items i
               JOIN sources s ON s.id=i.source_id
               JOIN processing_jobs j ON j.id=i.processing_job_id
               WHERE i.batch_id=? ORDER BY i.ordinal""",
            (batch_id,),
        )
        for item in items:
            try:
                payload = json.loads(item.get("payload_json") or "{}")
            except (TypeError, json.JSONDecodeError):
                payload = {}
            item["target_stage"] = str(payload.get("target_stage") or "candidates")
            item.pop("payload_json", None)
            if item.get("pause_requested") and item["status"] in {"queued", "running"}:
                item["status"] = "paused"
        statuses = [str(item["status"]) for item in items]
        progress = sum(float(item["progress"]) for item in items) / len(items) if items else 0.0
        if statuses and all(status == "completed" for status in statuses):
            status = "completed"
        elif statuses and all(status == "cancelled" for status in statuses):
            status = "cancelled"
        elif statuses and all(status in {"completed", "paused"} for status in statuses) and any(status == "paused" for status in statuses):
            status = "paused"
        elif any(status == "running" for status in statuses):
            status = "running"
        elif any(status == "queued" for status in statuses):
            status = "queued"
        elif any(status == "paused" for status in statuses):
            status = "paused"
        elif any(status == "failed" for status in statuses):
            status = "failed"
        elif statuses and all(status in {"completed", "cancelled"} for status in statuses):
            status = "cancelled"
        else:
            status = str(batch["status"])
        errors = [str(item["error"]) for item in items if item.get("error")]
        finished = status in {"completed", "failed", "cancelled"}
        persisted_status = "queued" if status == "paused" else status
        error = " | ".join(errors)[:2000] or None
        # Every status poll lands here for every batch. Only write when the row
        # really changed, and keep the first finish time: re-stamping a finished
        # batch on each read gave it a new "Batch complete" notification every
        # few seconds (the notification key includes completed_at).
        changed = (
            str(batch["status"]) != persisted_status
            or abs(float(batch["progress"] or 0.0) - progress) > 1e-9
            or batch["error"] != error
            or (batch["completed_at"] is not None) != finished
        )
        if changed:
            completed_at = "COALESCE(completed_at, CURRENT_TIMESTAMP)" if finished else "NULL"
            self.db.execute(
                f"UPDATE batch_jobs SET status=?, progress=?, error=?, completed_at={completed_at}, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                (persisted_status, progress, error, batch_id),
            )
        refreshed = (self.db.query_one("SELECT * FROM batch_jobs WHERE id=?", (batch_id,)) if changed else None) or batch
        return {
            "id": refreshed["id"],
            "name": refreshed["name"],
            "profile_id": refreshed["profile_id"],
            "status": status,
            "progress": refreshed["progress"],
            "created_by": refreshed["created_by"],
            "error": refreshed["error"],
            "created_at": refreshed["created_at"],
            "completed_at": refreshed["completed_at"],
            "items": items,
            "source_count": len(items),
            "completed_count": sum(1 for item in items if item["status"] == "completed"),
            "target_stage": items[0]["target_stage"] if items and len({item["target_stage"] for item in items}) == 1 else None,
        }

    def create(
        self,
        source_ids: Iterable[str],
        profile_id: str,
        name: str | None = None,
        actor: str = "human_ui",
        target_stage: str = "candidates",
    ) -> dict[str, Any]:
        if actor not in {"human_ui", "agent"}:
            raise BatchError("batch actor is invalid")
        if target_stage not in PROCESSING_TARGETS:
            raise BatchError(f"processing target must be one of {sorted(PROCESSING_TARGETS)}")
        ids = _unique_source_ids(source_ids)
        profile = self._profile(profile_id)
        sources = self._source_rows(ids)
        batch_id = f"batch-{uuid4().hex}"
        clean_name = " ".join((name or f"{profile['name']} — {len(ids)} sources").split()).strip()[:140]
        self.db.execute(
            "INSERT INTO batch_jobs(id,name,profile_id,created_by) VALUES (?,?,?,?)",
            (batch_id, clean_name, profile_id, actor),
        )
        created_job_ids: list[str] = []
        try:
            for ordinal, source in enumerate(sources):
                active = self.db.query_one(
                    """SELECT * FROM processing_jobs WHERE source_id=? AND kind='process_source'
                       AND status IN ('queued','running') ORDER BY created_at DESC LIMIT 1""",
                    (source["id"],),
                )
                if active:
                    active_payload = json.loads(active["payload_json"] or "{}")
                    active_profile = str(active_payload.get("profile_id") or "profile-comedy")
                    active_target = str(active_payload.get("target_stage") or "candidates")
                    if active_profile != profile_id or active_target != target_stage:
                        raise BatchError(
                            f"{source['filename']} already has an active {active_target} job for {active_profile}"
                        )
                if active:
                    job = active
                else:
                    create_job = self.jobs.create_processing_job
                    if "target_stage" in inspect.signature(create_job).parameters:
                        job = create_job(source["id"], profile_id, target_stage=target_stage)
                    elif target_stage == "candidates":
                        job = create_job(source["id"], profile_id)
                    else:
                        raise BatchError("the configured job adapter does not support stage-bounded processing")
                if not active:
                    created_job_ids.append(job["id"])
                self.db.execute(
                    "INSERT INTO batch_job_items(batch_id,source_id,processing_job_id,ordinal) VALUES (?,?,?,?)",
                    (batch_id, source["id"], job["id"], ordinal),
                )
        except Exception as exc:
            for job_id in created_job_ids:
                try:
                    self.jobs.cancel(job_id)
                except Exception:
                    pass
            self.db.execute(
                "UPDATE batch_jobs SET status='failed', error=?, completed_at=CURRENT_TIMESTAMP, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                (f"{type(exc).__name__}: {exc}"[:2000], batch_id),
            )
            raise
        return self._refresh(batch_id)

    def get(self, batch_id: str) -> dict[str, Any]:
        return self._refresh(batch_id)

    def list(self, limit: int = 100) -> list[dict[str, Any]]:
        rows = self.db.query_all(
            "SELECT * FROM batch_jobs ORDER BY created_at DESC LIMIT ?",
            (max(1, min(500, int(limit))),),
        )
        if not rows:
            return []
        active_ids = [r["id"] for r in rows if r.get("status") not in TERMINAL_JOB_STATUSES]
        if active_ids:
            refreshed = {bid: self._refresh(bid) for bid in active_ids}
        else:
            refreshed = {}
        terminal_ids = [r["id"] for r in rows if r["id"] not in refreshed]
        items_by_batch: dict[str, list[dict[str, Any]]] = {bid: [] for bid in terminal_ids}
        if terminal_ids:
            placeholders = ",".join("?" for _ in terminal_ids)
            item_rows = self.db.query_all(
                f"""SELECT i.batch_id, i.ordinal, i.source_id, i.processing_job_id, s.filename,
                           j.status, j.stage, j.progress, j.error, j.pause_requested, j.payload_json
                    FROM batch_job_items i
                    JOIN sources s ON s.id = i.source_id
                    JOIN processing_jobs j ON j.id = i.processing_job_id
                    WHERE i.batch_id IN ({placeholders})
                    ORDER BY i.batch_id, i.ordinal""",
                terminal_ids,
            )
            for item in item_rows:
                batch_id = item.pop("batch_id")
                try:
                    payload = json.loads(item.get("payload_json") or "{}")
                except (TypeError, json.JSONDecodeError):
                    payload = {}
                item["target_stage"] = str(payload.get("target_stage") or "candidates")
                item.pop("payload_json", None)
                if item.get("pause_requested") and item["status"] in {"queued", "running"}:
                    item["status"] = "paused"
                items_by_batch.setdefault(batch_id, []).append(item)
        results: list[dict[str, Any]] = []
        for row in rows:
            if row["id"] in refreshed:
                results.append(refreshed[row["id"]])
                continue
            items = items_by_batch.get(row["id"], [])
            # If any underlying job was retried/reopened after batch reached a terminal status,
            # fall back to _refresh() so the batch status stays accurate.
            if any(str(i["status"]) not in TERMINAL_JOB_STATUSES for i in items):
                results.append(self._refresh(row["id"]))
                continue
            results.append({
                "id": row["id"],
                "name": row["name"],
                "profile_id": row["profile_id"],
                "status": row["status"],
                "progress": row["progress"],
                "created_by": row["created_by"],
                "error": row["error"],
                "created_at": row["created_at"],
                "completed_at": row["completed_at"],
                "items": items,
                "source_count": len(items),
                "completed_count": sum(1 for item in items if item["status"] == "completed"),
                "target_stage": items[0]["target_stage"] if items and len({item["target_stage"] for item in items}) == 1 else None,
            })
        return results

    def cancel(self, batch_id: str) -> dict[str, Any]:
        batch = self.get(batch_id)
        for item in batch["items"]:
            if item["status"] not in TERMINAL_JOB_STATUSES:
                self.jobs.cancel(item["processing_job_id"])
        return self._refresh(batch_id)

    def retry(self, batch_id: str) -> dict[str, Any]:
        batch = self.get(batch_id)
        retried = 0
        for item in batch["items"]:
            if item["status"] in {"failed", "cancelled"}:
                self.jobs.retry(item["processing_job_id"])
                retried += 1
        if not retried:
            raise BatchError("batch has no failed or cancelled jobs to retry")
        self.db.execute("UPDATE batch_jobs SET status='queued', error=NULL, completed_at=NULL, updated_at=CURRENT_TIMESTAMP WHERE id=?", (batch_id,))
        return self._refresh(batch_id)

    def pause(self, batch_id: str) -> dict[str, Any]:
        batch = self.get(batch_id)
        paused = 0
        for item in batch["items"]:
            if item["status"] in {"queued", "running"}:
                self.jobs.pause(item["processing_job_id"])
                paused += 1
        if not paused:
            raise BatchError("batch has no queued or running jobs to pause")
        return self._refresh(batch_id)

    def resume(self, batch_id: str) -> dict[str, Any]:
        batch = self.get(batch_id)
        resumed = 0
        errors: list[str] = []
        for item in batch["items"]:
            if item["status"] == "paused":
                try:
                    self.jobs.resume(item["processing_job_id"])
                    resumed += 1
                except Exception as exc:
                    errors.append(str(exc))
        if not resumed:
            if errors:
                raise BatchError(errors[0])
            raise BatchError("batch has no paused jobs to resume")
        self.db.execute("UPDATE batch_jobs SET status='queued', error=NULL, completed_at=NULL, updated_at=CURRENT_TIMESTAMP WHERE id=?", (batch_id,))
        return self._refresh(batch_id)

    def preview_agent_plan(
        self,
        request_text: str,
        source_ids: Iterable[str],
        profile_id: str,
        planner_provider: str = "deterministic",
        interpretation: str | None = None,
        planner_warnings: Iterable[str] = (),
        target_stage: str = "candidates",
    ) -> dict[str, Any]:
        command = " ".join(request_text.split()).strip()
        if not command:
            raise BatchError("command cannot be blank")
        if target_stage not in PROCESSING_TARGETS:
            raise BatchError(f"processing target must be one of {sorted(PROCESSING_TARGETS)}")
        profile = self._profile(profile_id)
        ids = list(dict.fromkeys(str(value).strip() for value in source_ids if str(value).strip()))
        sources = self._source_rows(ids) if ids else []
        total_source_bytes = sum(int(source["size_bytes"]) for source in sources)
        total_duration = sum(int(source["duration_ms"]) for source in sources)
        estimate_multiplier = {"proxy": 0.35, "transcript": 0.5, "candidates": 1.35}[target_stage]
        estimate_bytes = int(total_source_bytes * estimate_multiplier)
        processing_text = {
            "proxy": "Local FFmpeg proxy creation only; no transcription, ranking or API spend",
            "transcript": "Local FFmpeg plus faster-whisper transcription; no candidate ranking or API spend",
            "candidates": "Local FFmpeg, faster-whisper and deterministic page ranking; no API spend",
        }[target_stage]
        output_text = {
            "proxy": "Playback proxies ready; no transcript or clips created",
            "transcript": "Word-timed transcripts ready; no clip candidates created",
            "candidates": "Ranked draft suggestions waiting for human review",
        }[target_stage]
        preview = {
            "goal": command,
            "profile": profile["name"],
            "profile_id": profile_id,
            "sources": [source["filename"] for source in sources],
            "source_ids": ids,
            "expected_videos": len(sources),
            "estimated_storage": f"Approximately {estimate_bytes / (1024 ** 3):.2f} GB of local working data",
            "estimated_duration_seconds": round(ms_to_seconds(total_duration), 1),
            "processing": processing_text,
            "output": output_text,
            "target_stage": target_stage,
            "ambiguity": None if sources else "No authorised local sources were selected",
            "publishing": "disabled",
            "planner_provider": planner_provider,
            "interpretation": interpretation or command,
            "planner_warnings": [str(value)[:200] for value in planner_warnings][:5],
        }
        plan_id = f"plan-{uuid4().hex}"
        payload = {"source_ids": ids, "profile_id": profile_id, "name": command[:140], "target_stage": target_stage}
        self.db.execute(
            "INSERT INTO agent_plans(id,request_text,action,profile_id,payload_json,preview_json) VALUES (?,?,?,?,?,?)",
            (plan_id, command, "process_sources", profile_id, canonical_json(payload), canonical_json(preview)),
        )
        return {"plan_id": plan_id, "message": "Review this local batch plan before starting it.", "job_preview": preview, "requires_confirmation": True}

    def get_agent_plan(self, plan_id: str) -> dict[str, Any]:
        row = self.db.query_one("SELECT * FROM agent_plans WHERE id=?", (plan_id,))
        if not row:
            raise BatchError("agent plan not found")
        return {
            "id": row["id"],
            "request_text": row["request_text"],
            "action": row["action"],
            "profile_id": row["profile_id"],
            "status": row["status"],
            "payload": json.loads(row["payload_json"]),
            "job_preview": json.loads(row["preview_json"]),
            "batch_id": row["batch_id"],
        }

    def confirm_agent_plan(self, plan_id: str) -> dict[str, Any]:
        plan = self.get_agent_plan(plan_id)
        if plan["status"] != "preview":
            raise BatchError("only a preview plan can be confirmed")
        payload = plan["payload"]
        if not payload.get("source_ids"):
            raise BatchError("select at least one authorised local source before confirming")
        if self.db.execute(
            "UPDATE agent_plans SET status='confirmed', confirmed_at=CURRENT_TIMESTAMP, updated_at=CURRENT_TIMESTAMP WHERE id=? AND status='preview'",
            (plan_id,),
        ) != 1:
            raise BatchError("only a preview plan can be confirmed")
        try:
            batch = self.create(
                payload["source_ids"], payload["profile_id"], payload.get("name"),
                actor="agent", target_stage=str(payload.get("target_stage") or "candidates"),
            )
        except Exception as exc:
            self.db.execute("UPDATE agent_plans SET status='failed', updated_at=CURRENT_TIMESTAMP WHERE id=?", (plan_id,))
            raise BatchError(f"agent batch could not start: {exc}") from exc
        self.db.execute("UPDATE agent_plans SET status='executed', batch_id=?, updated_at=CURRENT_TIMESTAMP WHERE id=?", (batch["id"], plan_id))
        return {
            "plan": self.get_agent_plan(plan_id),
            "batch": batch,
            "message": (
                f"Started {batch['source_count']} local source job{'s' if batch['source_count'] != 1 else ''} "
                f"targeting {batch.get('target_stage') or 'candidates'}. "
                + ("Draft clips will appear for review as they finish." if batch.get("target_stage") == "candidates" else "Activity will show each completed result.")
            ),
            "requires_confirmation": False,
        }
