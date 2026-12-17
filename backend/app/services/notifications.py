from __future__ import annotations

import threading
from typing import Any, Optional
from uuid import uuid4

from ..db import Database


class NotificationError(RuntimeError):
    pass


_INSERT_NOTIFICATION = """INSERT OR IGNORE INTO app_notifications(
    id,event_key,kind,severity,title,message,entity_id,profile_id,action_view
) VALUES (?,?,?,?,?,?,?,?,?)"""


def _unrecorded(kind: str, entity_id: str, status: str, *stamps: str) -> str:
    """SQL predicate: no notification exists yet for this finished row's event key.

    Mirrors the key built in ``NotificationService.sync``: the first non-empty
    stamp wins and the key is capped at 500 characters.
    """

    fallback = stamps[-1]
    preferred = ",".join(f"NULLIF({stamp},'')" for stamp in stamps[:-1])
    stamp = f"COALESCE({preferred},{fallback})" if preferred else fallback
    return (
        "NOT EXISTS (SELECT 1 FROM app_notifications n WHERE n.event_key="
        f"substr({kind}||':'||{entity_id}||':'||{status}||':'||{stamp},1,500))"
    )


class NotificationService:
    """Durable, idempotent status events with navigation-only actions."""

    def __init__(self, db: Database) -> None:
        self.db = db
        self._sync_lock = threading.Lock()
        self._poll = threading.local()

    def record(
        self,
        event_key: str,
        kind: str,
        severity: str,
        title: str,
        message: str,
        *,
        entity_id: Optional[str] = None,
        profile_id: Optional[str] = None,
        action_view: Optional[str] = None,
    ) -> None:
        values = self._values(
            event_key, kind, severity, title, message,
            entity_id=entity_id, profile_id=profile_id, action_view=action_view,
        )
        if values is not None:
            self.db.execute(_INSERT_NOTIFICATION, values)

    @staticmethod
    def _values(
        event_key: str,
        kind: str,
        severity: str,
        title: str,
        message: str,
        *,
        entity_id: Optional[str] = None,
        profile_id: Optional[str] = None,
        action_view: Optional[str] = None,
    ) -> Optional[tuple[Any, ...]]:
        if kind not in {"job", "export", "batch", "monitor", "system"}:
            raise NotificationError("invalid notification kind")
        if severity not in {"info", "success", "error"}:
            raise NotificationError("invalid notification severity")
        if action_view not in {None, "activity", "discovery", "review"}:
            raise NotificationError("invalid notification action")
        clean_title = " ".join(title.split()).strip()[:160]
        clean_message = " ".join(message.split()).strip()[:1000]
        if not clean_title or not clean_message:
            return None
        return (f"notification-{uuid4().hex}", event_key[:500], kind, severity, clean_title, clean_message, entity_id, profile_id, action_view)

    @staticmethod
    def _read_signature(connection: Any) -> tuple[Any, int, int]:
        return (connection, connection.execute("PRAGMA data_version").fetchone()[0], connection.total_changes)

    def sync(self) -> None:
        # SQLite data_version changes for writes from other connections; total_changes
        # covers this connection. Neither counts nor MAX(updated_at) detect a retry
        # that changes the status of an older event. Keep comparisons connection-local.
        pending: list[tuple[Any, ...]] = []

        def add(*args: Any, **kwargs: Any) -> None:
            values = self._values(*args, **kwargs)
            if values is not None:
                pending.append(values)

        connection = self.db._pooled()
        with self._sync_lock:
            signature = self._read_signature(connection)
            version = signature[1]
            if not connection.in_transaction and signature == getattr(self._poll, "signature", None):
                return
            jobs = connection.execute(
                f"""SELECT j.id,j.kind,j.status,j.stage,j.error,j.completed_at,j.updated_at,j.created_at,s.filename,
                       CASE WHEN json_valid(j.result_json) THEN json_extract(j.result_json,'$.auto_clip_outcome') END AS auto_outcome
                FROM processing_jobs j
                LEFT JOIN sources s ON s.id=j.source_id
                WHERE j.status IN ('completed','failed')
                  AND {_unrecorded("'job'", "j.id", "j.status", "j.completed_at", "j.updated_at", "j.created_at")}
                  AND NOT EXISTS (SELECT 1 FROM exports e WHERE e.job_id=j.id)"""
            ).fetchall()
            for job in jobs:
                failed = job["status"] == "failed"
                stamp = job["completed_at"] or job["updated_at"] or job["created_at"]
                label = job["filename"] or str(job["kind"] or "Local job").replace("_", " ").title()
                if failed:
                    severity, title = "error", "Processing failed"
                    message = f"{label}: {job['error'] or title}"
                elif job["auto_outcome"]:
                    # Show the result before the filename, not beyond the
                    # ellipsis on notifications for a long episode title.
                    severity = "success" if job["auto_outcome"] == "ready" else "info"
                    heading, _, counts = (job["stage"] or "Auto Clip").partition(" — ")
                    title = "Review clip framing" if job["auto_outcome"] == "partial" else heading
                    message = f"{counts} · {label}" if counts else label
                else:
                    severity, title = "success", "Processing complete"
                    message = f"{label}: {job['stage'] or title}"
                add(
                    f"job:{job['id']}:{job['status']}:{stamp}", "job", severity, title,
                    message,
                    entity_id=job["id"], action_view="activity",
                )

            exports = connection.execute(
                f"""SELECT e.id,e.status,e.error,e.completed_at,e.created_at,
                       c.title AS candidate_title,c.profile_id,j.updated_at AS job_updated
                FROM exports e JOIN clip_candidates c ON c.id=e.candidate_id
                LEFT JOIN processing_jobs j ON j.id=e.job_id
                WHERE e.status IN ('completed','failed')
                  AND {_unrecorded("'export'", "e.id", "e.status", "e.completed_at", "j.updated_at", "e.created_at")}"""
            ).fetchall()
            for export in exports:
                failed = export["status"] == "failed"
                stamp = export["completed_at"] or export["job_updated"] or export["created_at"]
                add(
                    f"export:{export['id']}:{export['status']}:{stamp}", "export", "error" if failed else "success",
                    "Export failed" if failed else "Export complete",
                    f"{export['candidate_title'] or 'Clip'}: {export['error'] or 'The finished file is ready.'}",
                    entity_id=export["id"], profile_id=export["profile_id"], action_view="activity",
                )

            batches = connection.execute(
                f"""SELECT b.id,b.name,b.status,b.error,b.profile_id,b.completed_at,b.updated_at,b.created_at
                FROM batch_jobs b
                WHERE b.status IN ('completed','failed')
                  AND {_unrecorded("'batch'", "b.id", "b.status", "b.completed_at", "b.updated_at", "b.created_at")}"""
            ).fetchall()
            for batch in batches:
                failed = batch["status"] == "failed"
                stamp = batch["completed_at"] or batch["updated_at"] or batch["created_at"]
                add(
                    f"batch:{batch['id']}:{batch['status']}:{stamp}", "batch", "error" if failed else "success",
                    "Batch needs attention" if failed else "Batch complete",
                    f"{batch['name']}: {batch['error'] or 'All source jobs finished.'}",
                    entity_id=batch["id"], profile_id=batch["profile_id"], action_view="activity",
                )

            if pending:
                self.db.executemany(_INSERT_NOTIFICATION, pending)
            # Use the data_version captured BEFORE the reads. A commit from another
            # connection during this scan must trigger another pass on the next poll.
            self._poll.signature = None if connection.in_transaction else (connection, version, connection.total_changes)

    @staticmethod
    def _notification(row: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": row["id"], "kind": row["kind"], "severity": row["severity"], "title": row["title"],
            "message": row["message"], "entity_id": row["entity_id"], "profile_id": row["profile_id"],
            "action_view": row["action_view"], "read": row["read_at"] is not None,
            "read_at": row["read_at"], "created_at": row["created_at"],
        }

    def list(self, limit: int = 100) -> list[dict[str, Any]]:
        self.sync()
        rows = self.db.query_all(
            "SELECT * FROM app_notifications ORDER BY created_at DESC,id DESC LIMIT ?",
            (max(1, min(200, int(limit))),),
        )
        return [self._notification(row) for row in rows]

    def unread_count(self) -> int:
        row = self.db.query_one("SELECT COUNT(*) AS count FROM app_notifications WHERE read_at IS NULL")
        return int(row["count"] if row else 0)

    def mark_read(self, notification_ids: Optional[list[str]] = None) -> int:
        if notification_ids is None:
            return self.db.execute("UPDATE app_notifications SET read_at=CURRENT_TIMESTAMP WHERE read_at IS NULL")
        unique = [value for value in dict.fromkeys(notification_ids) if value]
        if not unique:
            return 0
        placeholders = ",".join("?" for _ in unique)
        return self.db.execute(
            f"UPDATE app_notifications SET read_at=CURRENT_TIMESTAMP WHERE read_at IS NULL AND id IN ({placeholders})",
            tuple(unique),
        )
