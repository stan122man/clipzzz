from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping
from uuid import uuid4

from ..db import Database
from ..domain import canonical_json
from .templates import TemplateError, TemplateService, validate_template_config


BACKUP_SCHEMA = "stanley.clip-template-backup"
BACKUP_VERSION = 1
FILE_LABEL = os.getenv("STANLEY_FILE_LABEL", "stanley").strip().lower() or "stanley"
BACKUP_SUFFIX = f".{FILE_LABEL}-template.json"
MAX_BACKUP_BYTES = 2 * 1024 * 1024
MAX_HISTORY_ENTRIES = 1000


class TemplateBackupError(RuntimeError):
    pass


class TemplateBackupService:
    """Managed, versioned local backups for reusable clip templates."""

    def __init__(self, db: Database, templates: TemplateService, root: Path) -> None:
        self.db = db
        self.templates = templates
        self.root = Path(root).resolve()

    def ensure_folder(self) -> Path:
        self.root.mkdir(parents=True, exist_ok=True)
        return self.root

    @staticmethod
    def _clean_text(value: Any, label: str, maximum: int) -> str:
        text = " ".join(str(value or "").split()).strip()
        if not text or len(text) > maximum:
            raise TemplateBackupError(f"backup {label} must be 1-{maximum} characters")
        return text

    def _safe_path(self, file_name: str) -> Path:
        clean = str(file_name or "").strip()
        if not clean.endswith(BACKUP_SUFFIX) or Path(clean).name != clean:
            raise TemplateBackupError("backup file name is invalid")
        path = (self.root / clean).resolve()
        try:
            path.relative_to(self.root)
        except ValueError as exc:
            raise TemplateBackupError("backup path escapes the managed folder") from exc
        return path

    def _validate_package(self, value: Any) -> dict[str, Any]:
        if not isinstance(value, Mapping):
            raise TemplateBackupError("backup package must be an object")
        if value.get("schema") != BACKUP_SCHEMA or value.get("version") != BACKUP_VERSION:
            raise TemplateBackupError("backup schema or version is not supported")
        exported_at = self._clean_text(value.get("exported_at"), "exported_at", 80)
        source = value.get("source", {})
        template = value.get("template", {})
        history = value.get("history", [])
        if not isinstance(source, Mapping) or not isinstance(template, Mapping):
            raise TemplateBackupError("backup source and template must be objects")
        if not isinstance(history, list) or not (1 <= len(history) <= MAX_HISTORY_ENTRIES):
            raise TemplateBackupError(f"backup history must contain 1-{MAX_HISTORY_ENTRIES} versions")
        template_name = self._clean_text(template.get("name"), "template name", 100)
        try:
            template_config = validate_template_config(template.get("config", {}))
        except TemplateError as exc:
            raise TemplateBackupError(f"backup template is invalid: {exc}") from exc
        normalized_history: list[dict[str, Any]] = []
        for expected_revision, item in enumerate(history, start=1):
            try:
                revision = int(item.get("revision") or 0) if isinstance(item, Mapping) else 0
            except (TypeError, ValueError):
                revision = 0
            if not isinstance(item, Mapping) or revision != expected_revision:
                raise TemplateBackupError("backup history revisions must be sequential from 1")
            actor = str(item.get("actor") or "")
            if actor not in {"human_ui", "agent", "system"}:
                raise TemplateBackupError("backup history actor is invalid")
            try:
                revision_config = validate_template_config(item.get("config", {}))
            except TemplateError as exc:
                raise TemplateBackupError(f"backup history version {expected_revision} is invalid: {exc}") from exc
            normalized_history.append({
                "revision": expected_revision,
                "name": self._clean_text(item.get("name"), f"history version {expected_revision} name", 100),
                "config": revision_config,
                "actor": actor,
                "reason": self._clean_text(item.get("reason"), f"history version {expected_revision} reason", 300),
                "created_at": self._clean_text(item.get("created_at"), f"history version {expected_revision} date", 80),
            })
        latest = normalized_history[-1]
        if latest["name"] != template_name or canonical_json(latest["config"]) != canonical_json(template_config):
            raise TemplateBackupError("backup current template does not match its latest history version")
        return {
            "schema": BACKUP_SCHEMA,
            "version": BACKUP_VERSION,
            "exported_at": exported_at,
            "source": {
                "template_id": str(source.get("template_id") or "")[:200],
                "profile_id": str(source.get("profile_id") or "")[:200],
                "profile_name": str(source.get("profile_name") or "")[:100],
                "archived": bool(source.get("archived", False)),
            },
            "template": {"name": template_name, "config": template_config},
            "history": normalized_history,
        }

    def _read(self, path: Path) -> dict[str, Any]:
        if not path.is_file():
            raise TemplateBackupError("template backup was not found")
        size = path.stat().st_size
        if size <= 0 or size > MAX_BACKUP_BYTES:
            raise TemplateBackupError("template backup size is invalid")
        try:
            value = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise TemplateBackupError("template backup is not valid UTF-8 JSON") from exc
        return self._validate_package(value)

    @staticmethod
    def _descriptor(path: Path, package: Mapping[str, Any]) -> dict[str, Any]:
        config = package["template"]["config"]
        captions = config["captions"]
        return {
            "file_name": path.name,
            "template_name": package["template"]["name"],
            "source_profile_name": package["source"].get("profile_name") or "Unknown page",
            "exported_at": package["exported_at"],
            "revision_count": len(package["history"]),
            "size_bytes": path.stat().st_size,
            "valid": True,
            "archived_source": bool(package["source"].get("archived")),
            "summary": {
                "font": captions["font_family"],
                "animation": captions["animation"],
                "format": config["output"]["format"],
                "layout": config["layout"]["mode"],
                "quality": config["export"]["quality_crf"],
            },
        }

    def backup(self, template_id: str) -> dict[str, Any]:
        template = self.templates.get(template_id, include_archived=True)
        profile = self.db.query_one("SELECT name FROM page_profiles WHERE id=?", (template["profile_id"],))
        history = sorted(self.templates.list_revisions(template_id), key=lambda item: item["revision"])
        package = self._validate_package({
            "schema": BACKUP_SCHEMA,
            "version": BACKUP_VERSION,
            "exported_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "source": {
                "template_id": template["id"],
                "profile_id": template["profile_id"],
                "profile_name": profile["name"] if profile else "",
                "archived": template["archived"],
            },
            "template": {"name": template["name"], "config": template["config"]},
            "history": [
                {
                    "revision": item["revision"],
                    "name": item["name"],
                    "config": item["config"],
                    "actor": item["actor"],
                    "reason": item["reason"],
                    "created_at": item["created_at"],
                }
                for item in history
            ],
        })
        self.ensure_folder()
        slug = re.sub(r"[^a-z0-9]+", "-", template["name"].casefold()).strip("-") or "template"
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        path = self._safe_path(f"{slug}-{stamp}-{uuid4().hex[:6]}{BACKUP_SUFFIX}")
        temporary = path.with_name(path.name + ".partial")
        payload = json.dumps(package, ensure_ascii=False, indent=2) + "\n"
        try:
            temporary.write_text(payload, encoding="utf-8")
            os.replace(temporary, path)
        finally:
            if temporary.exists():
                temporary.unlink()
        descriptor = self._descriptor(path, package)
        return {
            "backup": descriptor,
            "folder": str(self.root),
            "message": f"Backed up {template['name']} with {len(history)} saved version{'s' if len(history) != 1 else ''}.",
        }

    def list(self) -> list[dict[str, Any]]:
        self.ensure_folder()
        result: list[dict[str, Any]] = []
        dated: list[tuple[int, Path]] = []
        for path in self.root.glob(f"*{BACKUP_SUFFIX}"):
            try:
                dated.append((path.lstat().st_mtime_ns, path))
            except OSError:
                continue
        dated.sort(key=lambda pair: pair[0], reverse=True)
        for _, path in dated:
            try:
                safe_path = self._safe_path(path.name)
                result.append(self._descriptor(safe_path, self._read(safe_path)))
            except (OSError, TemplateBackupError) as exc:
                try:
                    size_bytes = path.lstat().st_size
                except OSError:
                    continue
                result.append({
                    "file_name": path.name,
                    "template_name": path.name.removesuffix(BACKUP_SUFFIX),
                    "source_profile_name": "Unknown page",
                    "exported_at": "",
                    "revision_count": 0,
                    "size_bytes": size_bytes,
                    "valid": False,
                    "archived_source": False,
                    "summary": {},
                    "error": str(exc),
                })
        return result

    def restore(self, file_name: str, target_profile_id: str, make_default: bool = False) -> dict[str, Any]:
        path = self._safe_path(file_name)
        package = self._read(path)
        name = package["template"]["name"]
        config = package["template"]["config"]
        serialized = canonical_json(config)
        matched_id = ""
        created_new = False
        with self.db.transaction() as connection:
            if not connection.execute("SELECT id FROM page_profiles WHERE id=?", (target_profile_id,)).fetchone():
                raise TemplateBackupError("target page was not found")
            active_rows = connection.execute(
                "SELECT * FROM clip_templates WHERE profile_id=? AND archived_at IS NULL", (target_profile_id,)
            ).fetchall()
            for row in active_rows:
                try:
                    current = validate_template_config(json.loads(row["config_json"]))
                except (TemplateError, json.JSONDecodeError, TypeError):
                    continue
                if row["name"] == name and canonical_json(current) == serialized:
                    matched_id = row["id"]
                    break
            if matched_id:
                if make_default:
                    connection.execute(
                        "UPDATE page_profiles SET default_template_id=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                        (matched_id, target_profile_id),
                    )
            else:
                created = self.templates.create_in_transaction(
                    connection,
                    target_profile_id,
                    name,
                    config,
                    make_default,
                    actor="system",
                    reason="Restored from local template backup",
                )
                connection.execute("DELETE FROM clip_template_revisions WHERE template_id=?", (created["id"],))
                for item in package["history"]:
                    connection.execute(
                        """INSERT INTO clip_template_revisions(
                        id,template_id,revision,name,config_json,actor,reason,created_at
                        ) VALUES (?,?,?,?,?,?,?,?)""",
                        (
                            f"template-revision-{uuid4().hex}",
                            created["id"],
                            item["revision"],
                            item["name"],
                            canonical_json(item["config"]),
                            item["actor"],
                            item["reason"],
                            item["created_at"],
                        ),
                    )
                matched_id = created["id"]
                created_new = True
        template = self.templates.get(matched_id)
        return {
            "restored": created_new,
            "matched_existing": not created_new,
            "template": template,
            "revision_count": len(self.templates.list_revisions(matched_id)),
            "made_default": make_default,
            "backup": self._descriptor(path, package),
            "message": (
                f"Restored {name} with {len(package['history'])} saved version{'s' if len(package['history']) != 1 else ''}."
                if created_new
                else f"{name} already exists on this page with the same settings. No duplicate was created."
            ),
        }
