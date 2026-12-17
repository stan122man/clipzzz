from __future__ import annotations

import json
import hashlib
import shutil
import sqlite3
import threading
from datetime import datetime, timedelta

import pytest

from backend.app.db import Database
from backend.app.config import AppConfig
from backend.app.main import create_app
from backend.app.services.library_backups import BACKUP_SCHEMA, LibraryBackupError, LibraryBackupService
from backend.app.services.operations import StudioOperations
from fastapi.testclient import TestClient


def services(tmp_path):
    database = Database(tmp_path / "live" / "stanley.db")
    database.migrate()
    return database, LibraryBackupService(database, tmp_path / "managed-library-backups")


def test_online_library_snapshot_is_independently_openable_and_does_not_change_live_state(tmp_path) -> None:
    database, backups = services(tmp_path)
    database.execute(
        """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height)
           VALUES ('source-one','C:/authorised.mp4','authorised.mp4','.mp4',100,'hash-one',60000,1920,1080)"""
    )
    before = database.query_one("SELECT COUNT(*) AS count FROM sources")["count"]

    result = backups.create()
    descriptor = result["backup"]
    path = backups.root / descriptor["file_name"]
    manifest = json.loads((backups.root / f"{descriptor['file_name']}.json").read_text(encoding="utf-8"))

    assert descriptor["valid"] is True
    assert descriptor["contains_media"] is False
    assert descriptor["restore_requires_app_closed"] is True
    assert descriptor["origin"] == "manual"
    assert descriptor["table_counts"]["sources"] == 1
    assert manifest["schema"] == BACKUP_SCHEMA
    assert manifest["sha256"] == descriptor["sha256"]
    assert path.is_file() and path.parent == backups.root
    assert not list(backups.root.glob("*.partial"))
    with sqlite3.connect(str(path)) as snapshot:
        assert snapshot.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert snapshot.execute("SELECT filename FROM sources").fetchone()[0] == "authorised.mp4"
    assert database.query_one("SELECT COUNT(*) AS count FROM sources")["count"] == before

    database.execute(
        """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height)
           VALUES ('source-two','C:/later.mp4','later.mp4','.mp4',100,'hash-two',60000,1920,1080)"""
    )
    assert backups.verify(descriptor["file_name"])["table_counts"]["sources"] == 1
    assert backups.list()[0]["file_name"] == descriptor["file_name"]


def test_corrupt_or_renamed_library_snapshot_fails_closed(tmp_path) -> None:
    _database, backups = services(tmp_path)
    descriptor = backups.create()["backup"]
    path = backups.root / descriptor["file_name"]
    with path.open("ab") as handle:
        handle.write(b"unexpected bytes")

    with pytest.raises(LibraryBackupError, match="hash or size"):
        backups.verify(descriptor["file_name"])
    listed = backups.list()[0]
    assert listed["valid"] is False
    assert "hash or size" in listed["error"]
    with pytest.raises(LibraryBackupError, match="file name"):
        backups.verify(f"../{descriptor['file_name']}")


def test_verified_snapshot_can_rehearse_an_offline_restore_without_replacing_live_database(tmp_path) -> None:
    database, backups = services(tmp_path)
    database.execute(
        """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height)
           VALUES ('source-before','C:/before.mp4','before.mp4','.mp4',100,'hash-before',60000,1920,1080)"""
    )
    descriptor = backups.create()["backup"]
    snapshot = backups.root / descriptor["file_name"]
    snapshot_hash = hashlib.sha256(snapshot.read_bytes()).hexdigest()
    database.execute(
        """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height)
           VALUES ('source-after','C:/after.mp4','after.mp4','.mp4',100,'hash-after',60000,1920,1080)"""
    )

    recovered_path = tmp_path / "offline-recovery-rehearsal" / "stanley.db"
    recovered_path.parent.mkdir(parents=True)
    shutil.copy2(snapshot, recovered_path)
    recovered = Database(recovered_path)
    recovered.migrate()

    assert recovered.query_one("SELECT COUNT(*) AS count FROM sources")["count"] == 1
    assert recovered.query_one("SELECT filename FROM sources")["filename"] == "before.mp4"
    assert database.query_one("SELECT COUNT(*) AS count FROM sources")["count"] == 2
    assert hashlib.sha256(snapshot.read_bytes()).hexdigest() == snapshot_hash


def test_library_backup_api_verifies_snapshot_without_reading_or_changing_source_media(tmp_path) -> None:
    config = AppConfig(
        data_dir=tmp_path / "data",
        database_path=tmp_path / "data" / "stanley.db",
        cache_dir=tmp_path / "data" / "cache",
        output_dir=tmp_path / "data" / "outputs",
        frontend_dist=tmp_path / "dist",
    )
    media = tmp_path / "authorised-source.mp4"
    media.write_bytes(b"rights-cleared immutable source")
    before_hash = hashlib.sha256(media.read_bytes()).hexdigest()
    before_mtime = media.stat().st_mtime_ns
    with TestClient(create_app(config)) as client:
        operations = client.app.state.operations
        operations.db.execute(
            """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            ("source-api", str(media), media.name, ".mp4", media.stat().st_size, before_hash, 1000, 1920, 1080),
        )
        opened: list[object] = []
        operations._open = opened.append
        before_counts = {
            table: operations.db.query_one(f"SELECT COUNT(*) AS count FROM {table}")["count"]
            for table in ("sources", "clip_candidates", "review_decisions", "exports", "processing_jobs", "agent_plans")
        }

        created = client.post("/api/library-backups")
        assert created.status_code == 200
        backup = created.json()["backup"]
        assert backup["valid"] is True and backup["contains_media"] is False
        assert client.get("/api/library-backups").json()[0]["file_name"] == backup["file_name"]
        verified = client.get(f"/api/library-backups/{backup['file_name']}/verify")
        assert verified.status_code == 200 and verified.json()["sha256"] == backup["sha256"]
        assert client.post("/api/library-backups/open-folder").json() == {"opened": True}
        assert opened == [config.data_dir / "library-backups"]
        after_counts = {
            table: operations.db.query_one(f"SELECT COUNT(*) AS count FROM {table}")["count"]
            for table in before_counts
        }
        assert after_counts == before_counts

    assert hashlib.sha256(media.read_bytes()).hexdigest() == before_hash
    assert media.stat().st_mtime_ns == before_mtime


def test_daily_safety_copy_reuses_a_recent_verified_snapshot_then_creates_when_stale(tmp_path) -> None:
    _database, backups = services(tmp_path)
    manual = backups.create()["backup"]
    created_at = datetime.fromisoformat(manual["created_at"])

    fresh = backups.ensure_recent(24, now=created_at + timedelta(hours=23))
    assert fresh["created"] is False
    assert fresh["backup"]["file_name"] == manual["file_name"]
    assert fresh["backup"]["origin"] == "manual"
    assert len(backups.list()) == 1

    stale = backups.ensure_recent(24, now=created_at + timedelta(hours=25))
    assert stale["created"] is True
    assert stale["backup"]["origin"] == "automatic"
    assert stale["backup"]["file_name"] != manual["file_name"]
    assert len(backups.list()) == 2


def test_listing_snapshots_reads_manifests_without_rehashing_every_backup(tmp_path, monkeypatch) -> None:
    _database, backups = services(tmp_path)
    created = backups.create()["backup"]

    def no_hashing(_path):
        raise AssertionError("listing must not re-hash every snapshot")

    monkeypatch.setattr(LibraryBackupService, "_sha256", staticmethod(no_hashing))
    listed = backups.list()
    status = backups.latest_status()

    assert [item["file_name"] for item in listed] == [created["file_name"]]
    assert listed[0]["valid"] is True and listed[0]["sha256"] == created["sha256"]
    assert listed[0]["table_counts"] == created["table_counts"]
    assert status["backup"]["file_name"] == created["file_name"]


def test_snapshot_is_checked_beside_the_live_database_and_stored_as_one_copy(tmp_path, monkeypatch) -> None:
    database, backups = services(tmp_path)
    staging = database.path.parent / "backup-staging"
    inspected = []
    original_inspect = LibraryBackupService._inspect

    def record_inspect(path):
        inspected.append(path.parent)
        return original_inspect(path)

    monkeypatch.setattr(LibraryBackupService, "_inspect", staticmethod(record_inspect))
    descriptor = backups.create()["backup"]
    stored = backups.root / descriptor["file_name"]

    # The random-read integrity check runs only on the fast drive, never in the backup folder.
    assert inspected == [staging]
    assert stored.is_file() and descriptor["valid"] is True and descriptor["verified_at"]
    assert hashlib.sha256(stored.read_bytes()).hexdigest() == descriptor["sha256"]
    assert not list(staging.iterdir())
    # The stored copy still passes a full on-request verification.
    assert backups.verify(descriptor["file_name"])["valid"] is True


def test_only_the_newest_five_automatic_copies_are_kept_compressed_and_manual_backups_stay(tmp_path) -> None:
    _database, backups = services(tmp_path)
    manual = backups.create(origin="manual")["backup"]["file_name"]
    automatic = [backups.create(origin="automatic") for _ in range(7)]

    names = [item["file_name"] for item in backups.list()]
    kept_automatic = [result["backup"]["file_name"] for result in automatic[-5:]]

    assert manual.endswith(".sqlite")
    assert all(name.endswith(".sqlite.gz") for name in kept_automatic)
    assert backups.verify(kept_automatic[-1])["valid"] is True
    assert backups.verify(kept_automatic[-1])["compressed"] is True
    assert manual in names
    assert sorted(names) == sorted([manual, *kept_automatic])
    assert [result["pruned"] for result in automatic] == [0] * 5 + [1, 1]
    for gone in (result["backup"]["file_name"] for result in automatic[:2]):
        assert not (backups.root / gone).exists()
        assert not (backups.root / f"{gone}.json").exists()


def test_automatic_backup_failure_never_prevents_the_app_opening(tmp_path, monkeypatch) -> None:
    config = AppConfig(
        data_dir=tmp_path / "data",
        database_path=tmp_path / "data" / "stanley.db",
        cache_dir=tmp_path / "data" / "cache",
        output_dir=tmp_path / "data" / "outputs",
        frontend_dist=tmp_path / "dist",
        automatic_library_backup_hours=24,
    )

    def fail_safely(_service, _max_age_hours, now=None):
        raise LibraryBackupError("test backup device unavailable")

    monkeypatch.setattr(LibraryBackupService, "ensure_recent", fail_safely)
    with TestClient(create_app(config)) as client:
        assert client.get("/api/health").status_code == 200
        client.app.state.operations.automatic_library_backup_thread.join(timeout=10)
        status = client.app.state.operations.automatic_library_backup
        assert status["created"] is False
        assert "could not be verified" in status["message"]
        assert "device unavailable" in status["error"]
        readiness = client.get("/api/system/readiness", params={"profile_id": "profile-comedy"}).json()
        backup_check = next(check for check in readiness["checks"] if check["key"] == "library_backup")
        assert backup_check["status"] == "attention"
        assert "device unavailable" in backup_check["detail"]


def test_slow_automatic_backup_does_not_delay_the_app_opening(tmp_path, monkeypatch) -> None:
    config = AppConfig(
        data_dir=tmp_path / "data",
        database_path=tmp_path / "data" / "stanley.db",
        cache_dir=tmp_path / "data" / "cache",
        output_dir=tmp_path / "data" / "outputs",
        frontend_dist=tmp_path / "dist",
        automatic_library_backup_hours=24,
    )
    started, release = threading.Event(), threading.Event()
    ensure_recent = LibraryBackupService.ensure_recent

    def slow_verification(service, max_age_hours, now=None):
        started.set()
        assert release.wait(timeout=30)
        return ensure_recent(service, max_age_hours, now)

    monkeypatch.setattr(LibraryBackupService, "ensure_recent", slow_verification)
    try:
        with TestClient(create_app(config)) as client:
            operations = client.app.state.operations
            # The server answers while the safety copy is still being checked.
            assert started.wait(timeout=10)
            assert client.get("/api/health").status_code == 200
            assert client.get("/api/bootstrap").status_code == 200
            assert operations.automatic_library_backup is None
            assert operations.automatic_library_backup_thread.is_alive()

            release.set()
            operations.automatic_library_backup_thread.join(timeout=30)
            status = operations.automatic_library_backup
            assert status["created"] is True
            assert status["backup"]["origin"] == "automatic"
            assert status["backup"]["valid"] is True
            readiness = client.get("/api/system/readiness", params={"profile_id": "profile-comedy"}).json()
            backup_check = next(check for check in readiness["checks"] if check["key"] == "library_backup")
            assert backup_check["status"] == "ready"
            assert backup_check["origin"] == "automatic"
    finally:
        release.set()


def test_automatic_backup_step_can_run_synchronously_and_never_raises(tmp_path, monkeypatch) -> None:
    def operations_with(hours: float, name: str) -> StudioOperations:
        return StudioOperations(AppConfig(
            data_dir=tmp_path / name,
            database_path=tmp_path / name / "stanley.db",
            cache_dir=tmp_path / name / "cache",
            output_dir=tmp_path / name / "outputs",
            frontend_dist=tmp_path / "dist",
            automatic_library_backup_hours=hours,
        ))

    disabled = operations_with(0, "disabled")
    assert disabled.ensure_automatic_library_backup() is None
    assert disabled.library_backups.list() == []

    operations = operations_with(24, "enabled")
    created = operations.ensure_automatic_library_backup()
    assert created["created"] is True and created is operations.automatic_library_backup
    reused = operations.ensure_automatic_library_backup()
    assert reused["created"] is False
    assert reused["backup"]["file_name"] == created["backup"]["file_name"]
    assert len(operations.library_backups.list()) == 1

    def unexpected_failure(_service, _max_age_hours, now=None):
        raise OSError("backup drive disappeared")

    monkeypatch.setattr(LibraryBackupService, "ensure_recent", unexpected_failure)
    failed = operations.ensure_automatic_library_backup()
    assert failed["created"] is False
    assert "drive disappeared" in failed["error"]
    # Nothing was removed while failing.
    assert len(operations.library_backups.list()) == 1
    for instance in (disabled, operations):
        instance.shutdown()
