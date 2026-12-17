from __future__ import annotations

import gzip
import hashlib
import json
import os
import shutil
import sqlite3
import threading
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from .. import __version__
from ..db import Database


BACKUP_SCHEMA = "stanley.library-backup"
BACKUP_VERSION = 1
# Installs for other people name their files after their own app (STANLEY_FILE_LABEL).
FILE_LABEL = os.getenv("STANLEY_FILE_LABEL", "stanley").strip().lower() or "stanley"
BACKUP_SUFFIX = f".{FILE_LABEL}-library.sqlite"
COMPRESSED_BACKUP_SUFFIX = f"{BACKUP_SUFFIX}.gz"
MAX_BACKUPS = 100
# Automatic daily copies kept; older ones are deleted after each new one.
# Manual backups are never deleted automatically.
KEEP_AUTOMATIC_BACKUPS = 5


class LibraryBackupError(RuntimeError):
    pass


class LibraryBackupService:
    """Consistent, integrity-checked SQLite snapshots with no source media."""

    def __init__(self, database: Database, root: Path) -> None:
        self.database = database
        self.root = Path(root).resolve()
        self._lock = threading.Lock()

    def ensure_folder(self) -> Path:
        self.root.mkdir(parents=True, exist_ok=True)
        return self.root

    def _safe_path(self, file_name: str) -> Path:
        clean = str(file_name).strip()
        if not (clean.endswith(BACKUP_SUFFIX) or clean.endswith(COMPRESSED_BACKUP_SUFFIX)) or Path(clean).name != clean:
            raise LibraryBackupError("library backup file name is invalid")
        path = (self.ensure_folder() / clean).resolve()
        try:
            path.relative_to(self.root)
        except ValueError as exc:
            raise LibraryBackupError("library backup path escapes the managed folder") from exc
        return path

    def _backup_paths(self) -> list[Path]:
        folder = self.ensure_folder()
        found = list(folder.glob(f"*{BACKUP_SUFFIX}")) + list(folder.glob(f"*{COMPRESSED_BACKUP_SUFFIX}"))
        dated: list[tuple[int, Path]] = []
        for item in found:
            try:
                dated.append((item.stat().st_mtime_ns, item))
            except FileNotFoundError:
                continue
        dated.sort(key=lambda pair: pair[0], reverse=True)
        return [item for _, item in dated]

    @staticmethod
    def _sha256(path: Path) -> str:
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()

    @staticmethod
    def _inspect(path: Path) -> tuple[int, dict[str, int]]:
        try:
            uri = f"{path.resolve().as_uri()}?mode=ro"
            with closing(sqlite3.connect(uri, uri=True, timeout=30.0)) as connection:
                connection.execute("PRAGMA query_only=ON")
                result = connection.execute("PRAGMA integrity_check").fetchone()
                if not result or result[0] != "ok":
                    raise LibraryBackupError(f"SQLite integrity check failed: {result[0] if result else 'no result'}")
                migration = connection.execute("SELECT COALESCE(MAX(version),0) FROM schema_migrations").fetchone()
                schema_version = int(migration[0]) if migration else 0
                names = [
                    str(row[0]) for row in connection.execute(
                        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
                    ).fetchall()
                ]
                counts = {
                    name: int(connection.execute(f'SELECT COUNT(*) FROM "{name.replace(chr(34), chr(34) * 2)}"').fetchone()[0])
                    for name in names
                }
                return schema_version, counts
        except (sqlite3.Error, OSError) as exc:
            raise LibraryBackupError(f"library backup is not a readable SQLite database: {exc}") from exc

    @staticmethod
    def _manifest_path(path: Path) -> Path:
        return path.with_name(path.name + ".json")

    def _read_manifest(self, path: Path) -> dict[str, Any]:
        manifest_path = self._manifest_path(path)
        if not manifest_path.is_file():
            raise LibraryBackupError("library backup manifest is missing")
        try:
            value = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise LibraryBackupError("library backup manifest is invalid") from exc
        if not isinstance(value, dict) or value.get("schema") != BACKUP_SCHEMA or value.get("version") != BACKUP_VERSION:
            raise LibraryBackupError("library backup manifest version is not supported")
        if value.get("file_name") != path.name:
            raise LibraryBackupError("library backup manifest does not match its database file")
        return value

    def verify(self, file_name: str) -> dict[str, Any]:
        path = self._safe_path(file_name)
        if not path.is_file() or path.stat().st_size <= 0:
            raise LibraryBackupError("library backup was not found")
        manifest = self._read_manifest(path)
        actual_size = path.stat().st_size
        actual_hash = self._sha256(path)
        if int(manifest.get("size_bytes") or 0) != actual_size or manifest.get("sha256") != actual_hash:
            raise LibraryBackupError("library backup hash or size no longer matches its manifest")
        if path.name.endswith(".gz"):
            staging = self.database.path.parent / "backup-staging"
            staging.mkdir(parents=True, exist_ok=True)
            unpacked = staging / f"verify-{uuid4().hex[:10]}.sqlite"
            try:
                with gzip.open(path, "rb") as src, unpacked.open("wb") as dst:
                    shutil.copyfileobj(src, dst, length=1024 * 1024)
                schema_version, counts = self._inspect(unpacked)
            except (OSError, EOFError, gzip.BadGzipFile) as exc:
                raise LibraryBackupError(f"library backup archive is not readable: {exc}") from exc
            finally:
                for tmp in (unpacked, unpacked.with_name(unpacked.name + "-shm"), unpacked.with_name(unpacked.name + "-wal")):
                    tmp.unlink(missing_ok=True)
        else:
            schema_version, counts = self._inspect(path)
        if int(manifest.get("schema_version") or -1) != schema_version or manifest.get("table_counts") != counts:
            raise LibraryBackupError("library backup contents no longer match its manifest")
        origin = str(manifest.get("origin") or "manual").strip().lower()
        if origin not in {"manual", "automatic"}:
            origin = "manual"
        return {
            "file_name": path.name,
            "created_at": str(manifest.get("created_at") or ""),
            "verified_at": datetime.now(timezone.utc).isoformat(),
            "size_bytes": actual_size,
            "sha256": actual_hash,
            "schema_version": schema_version,
            "table_counts": counts,
            "app_version": str(manifest.get("app_version") or ""),
            "origin": origin,
            "valid": True,
            "compressed": path.name.endswith(".gz"),
            "contains_media": False,
            "restore_requires_app_closed": True,
        }

    def _sweep_stale_staging(self, staging_dir: Path) -> None:
        if not staging_dir.is_dir():
            return
        for orphan in staging_dir.glob("*.partial*"):
            try:
                orphan.unlink(missing_ok=True)
            except OSError:
                pass

    def create(self, origin: str = "manual") -> dict[str, Any]:
        with self._lock:
            return self._create_locked(origin)

    def _create_locked(self, origin: str = "manual") -> dict[str, Any]:
        if not self.database.path.is_file():
            raise LibraryBackupError("Clipzzz's library database does not exist yet")
        clean_origin = str(origin).strip().lower()
        if clean_origin not in {"manual", "automatic"}:
            raise LibraryBackupError("library backup origin must be manual or automatic")
        compress = clean_origin == "automatic"
        suffix = COMPRESSED_BACKUP_SUFFIX if compress else BACKUP_SUFFIX
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        path = self._safe_path(f"{FILE_LABEL}-library-{stamp}-{uuid4().hex[:6]}{suffix}")
        partial = path.with_name(path.name + ".partial")
        manifest_path = self._manifest_path(path)
        manifest_partial = manifest_path.with_name(manifest_path.name + ".partial")
        # Build and integrity-check the snapshot beside the live database (the
        # fast drive), then copy/compress it to the backup folder in one sequential pass.
        # SQLite's integrity check is random reads: run on the D: hard drive it
        # saturated the disk for 20+ minutes and stalled episode playback.
        staging_dir = self.database.path.parent / "backup-staging"
        self._sweep_stale_staging(staging_dir)
        staged = staging_dir / (path.name.removesuffix(".gz") + ".partial")
        staged_gz = staged.with_name(staged.name + ".gz")
        staged_files = [staged, staged_gz, staged.with_name(staged.name + "-shm"), staged.with_name(staged.name + "-wal")]
        try:
            staged.parent.mkdir(parents=True, exist_ok=True)
            with closing(self.database.connect()) as source, closing(sqlite3.connect(str(staged), timeout=30.0)) as destination:
                destination.execute("PRAGMA synchronous = OFF")
                destination.execute("PRAGMA journal_mode = MEMORY")
                source.backup(destination, pages=2000, sleep=0.05)
                # Only sanitize the copy. Older libraries may predate the preferences
                # table; if the table exists, never publish a backup on a scrub error.
                has_preferences = destination.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='app_preferences'"
                ).fetchone()
                if has_preferences:
                    destination.execute("PRAGMA secure_delete = ON")
                    destination.execute(
                        "DELETE FROM app_preferences WHERE key IN ('gemini_api_key', 'grok_api_key', 'local_llm_api_key')"
                    )
                    destination.commit()
                    # Also discard free pages left over from old preference values.
                    destination.execute("VACUUM")
            schema_version, counts = self._inspect(staged)
            if compress:
                with staged.open("rb") as src, gzip.open(staged_gz, "wb", compresslevel=6) as dst:
                    shutil.copyfileobj(src, dst, length=1024 * 1024)
                artifact = staged_gz
            else:
                artifact = staged
            size_bytes = artifact.stat().st_size
            digest = self._sha256(artifact)
            shutil.copyfile(artifact, partial)
            os.replace(partial, path)
            created_at = datetime.now(timezone.utc).isoformat()
            manifest = {
                "schema": BACKUP_SCHEMA,
                "version": BACKUP_VERSION,
                "app_version": __version__,
                "origin": clean_origin,
                "file_name": path.name,
                "created_at": created_at,
                "size_bytes": size_bytes,
                "sha256": digest,
                "schema_version": schema_version,
                "table_counts": counts,
                "compressed": compress,
                "contains_media": False,
            }
            manifest_partial.write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
            os.replace(manifest_partial, manifest_path)
            # The stored copy must be byte-identical to the checked snapshot.
            if path.stat().st_size != size_bytes or self._sha256(path) != digest:
                raise LibraryBackupError("library backup hash or size no longer matches its manifest")
            backup = {**self._summary(path.name), "verified_at": datetime.now(timezone.utc).isoformat()}
            for item in staged_files:
                item.unlink(missing_ok=True)
            pruned = self._prune_automatic() if clean_origin == "automatic" else 0
            return {
                "backup": backup,
                "created": True,
                "pruned": pruned,
                "message": (
                    f"Created and verified a {backup['size_bytes']} byte Clipzzz library snapshot. "
                    "Source videos, cache files, rendered exports and API secrets were not copied."
                ),
            }
        except (sqlite3.Error, OSError, LibraryBackupError) as exc:
            for created in (partial, manifest_partial, path, manifest_path, *staged_files):
                try:
                    created.unlink(missing_ok=True)
                except OSError:
                    pass
            if isinstance(exc, LibraryBackupError):
                raise
            raise LibraryBackupError(f"library backup could not be created: {exc}") from exc

    def ensure_recent(self, max_age_hours: float, now: datetime | None = None) -> dict[str, Any]:
        """Reuse a recent verified snapshot or create one automatic safety copy."""

        interval = float(max_age_hours)
        if interval <= 0:
            raise LibraryBackupError("automatic library backups are disabled")
        current = now or datetime.now(timezone.utc)
        if current.tzinfo is None:
            current = current.replace(tzinfo=timezone.utc)
        current = current.astimezone(timezone.utc)
        with self._lock:
            paths = self._backup_paths()[:MAX_BACKUPS]
            for path in paths:
                try:
                    # Fully checked when it was made; re-checking at every start
                    # read 1.5 GB at random from the backup drive.
                    backup = self._summary(path.name)
                except (OSError, LibraryBackupError):
                    continue
                try:
                    created_at = datetime.fromisoformat(str(backup["created_at"]).replace("Z", "+00:00"))
                except (TypeError, ValueError):
                    continue
                if created_at.tzinfo is None:
                    created_at = created_at.replace(tzinfo=timezone.utc)
                if current - created_at.astimezone(timezone.utc) <= timedelta(hours=interval):
                    return {
                        "backup": backup,
                        "created": False,
                        "message": "A recent verified Clipzzz library snapshot is already protecting this session.",
                    }
            return self._create_locked(origin="automatic")

    def _summary(self, file_name: str) -> dict[str, Any]:
        """A snapshot's listing from its manifest and size, without re-hashing.

        Every snapshot is hash-checked when it is created and whenever verify is
        asked for. Re-hashing all of them on each listing took minutes once the
        backups moved to the D: hard drive (23 x 1 GB).
        """
        path = self._safe_path(file_name)
        if not path.is_file() or path.stat().st_size <= 0:
            raise LibraryBackupError("library backup was not found")
        manifest = self._read_manifest(path)
        actual_size = path.stat().st_size
        if int(manifest.get("size_bytes") or 0) != actual_size:
            raise LibraryBackupError("library backup hash or size no longer matches its manifest")
        origin = str(manifest.get("origin") or "manual").strip().lower()
        return {
            "file_name": path.name,
            "created_at": str(manifest.get("created_at") or ""),
            "size_bytes": actual_size,
            "sha256": str(manifest.get("sha256") or ""),
            "schema_version": manifest.get("schema_version"),
            "table_counts": manifest.get("table_counts") or {},
            "app_version": str(manifest.get("app_version") or ""),
            "origin": origin if origin in {"manual", "automatic"} else "manual",
            "valid": True,
            "compressed": path.name.endswith(".gz"),
            "contains_media": False,
            "restore_requires_app_closed": True,
        }

    def _prune_automatic(self, keep: int = KEEP_AUTOMATIC_BACKUPS) -> int:
        """Delete automatic snapshots beyond the newest `keep`. Manual ones stay."""

        automatic: list[Path] = []
        for path in self._backup_paths():
            try:
                manifest = self._read_manifest(path)
            except (OSError, LibraryBackupError):
                continue  # A file Clipzzz cannot identify is never deleted.
            if str(manifest.get("origin") or "").strip().lower() == "automatic":
                automatic.append(path)
        removed = 0
        for path in automatic[keep:]:
            try:
                for item in (path, self._manifest_path(path), path.with_name(path.name + "-shm"), path.with_name(path.name + "-wal")):
                    item.unlink(missing_ok=True)
                removed += 1
            except OSError:
                continue
        return removed

    def latest_status(self) -> dict[str, Any]:
        """Inspect the newest usable safety copy without creating or changing one."""

        paths = self._backup_paths()[:MAX_BACKUPS]
        invalid_count = 0
        for path in paths:
            try:
                return {"backup": self._summary(path.name), "invalid_count": invalid_count}
            except (OSError, LibraryBackupError):
                invalid_count += 1
        return {"backup": None, "invalid_count": invalid_count}

    def list(self) -> list[dict[str, Any]]:
        paths = self._backup_paths()[:MAX_BACKUPS]
        items: list[dict[str, Any]] = []
        for path in paths:
            try:
                items.append(self._summary(path.name))
            except (OSError, LibraryBackupError) as exc:
                try:
                    st = path.stat()
                    created_at = datetime.fromtimestamp(st.st_mtime, timezone.utc).isoformat()
                    size_bytes = st.st_size
                except OSError:
                    continue
                items.append({
                    "file_name": path.name,
                    "created_at": created_at,
                    "size_bytes": size_bytes,
                    "valid": False,
                    "origin": "manual",
                    "contains_media": False,
                    "restore_requires_app_closed": True,
                    "error": str(exc),
                })
        return items
