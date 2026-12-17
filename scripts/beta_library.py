"""Keeps Clipzzz BETA's library in step with the real one, without copying videos.

    python scripts/beta_library.py refresh --real-db <stanley.db> --beta-dir <folder> [--protect <folder> ...] [--beta-owned <folder> ...]
    python scripts/beta_library.py status --beta-dir <folder>

refresh  Copies the real library database into beta's folder (SQLite's online backup:
         safe while the real app is running and writing). Only the database is copied;
         it still points at the real videos, previews, transcripts and exports, which
         beta reads in place. Jobs that were waiting or running in the real app are
         paused in the copy, so beta doesn't redo them. It also writes
         protected-roots.json: the real library's folders (and any file the copy
         points at outside them), which backend/app/library_guard.py makes read-only
         inside beta. The previous beta database is kept as stanley.db.previous.
status   Prints JSON saying whether anything was done in beta since the last copy
         (new or changed chats, edits, clips, exports, imports), so the launcher can
         ask before replacing it.

The beta launcher (launch-beta.ps1) runs this before starting beta, never while
beta is running.
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

DB_NAME = "stanley.db"
ROOTS_NAME = "protected-roots.json"
SNAPSHOT_NAME = "snapshot.json"
# Where work done in beta shows up: (table, column).
WORK_COLUMNS = (
    ("agent_chat_messages", "created_at"), ("agent_chat_sessions", "updated_at"), ("edit_timelines", "updated_at"),
    ("clip_candidates", "created_at"), ("exports", "created_at"), ("montages", "created_at"), ("sources", "created_at"),
)
# Columns holding paths to the real library's files.
PATH_COLUMNS = (
    ("sources", "original_path"), ("sources", "proxy_path"), ("sources", "audio_path"), ("sources", "waveform_path"),
    ("exports", "output_path"), ("montages", "output_path"),
)


def _norm(path: str | Path) -> str:
    return os.path.normcase(os.path.abspath(str(path))).rstrip(os.sep)


def _is_within(path: str, folder: str) -> bool:
    return path == folder or path.startswith(folder + os.sep)


def _sidecars(db: Path) -> list[Path]:
    return [db.with_name(db.name + suffix) for suffix in ("-wal", "-shm", "-journal")]


def _open_real(real_db: Path) -> sqlite3.Connection:
    """Read the real library without being able to change it."""
    try:
        connection = sqlite3.connect(f"{real_db.as_uri()}?mode=ro", uri=True, timeout=60)
        connection.execute("SELECT count(*) FROM sqlite_master").fetchone()
        return connection
    except sqlite3.OperationalError:
        # A WAL database with no -shm (the real app closed) can't open read-only; this
        # connection still never writes (query_only), it only lets SQLite set up its index.
        connection = sqlite3.connect(str(real_db), timeout=60)
        connection.execute("PRAGMA query_only = 1")
        return connection


def _pause_real_jobs(connection: sqlite3.Connection) -> int:
    """Work the real app was doing stays with the real app: pause it in the copy."""
    paused = 0
    statements = (
        "UPDATE processing_jobs SET status='queued', pause_requested=1 WHERE status IN ('queued','running')",
        "UPDATE portrait_jobs SET status='cancelled' WHERE status IN ('queued','running')",
        "UPDATE image_maker_turns SET status='cancelled' WHERE status IN ('queued','running')",
    )
    for statement in statements:
        try:
            paused += connection.execute(statement).rowcount
        except sqlite3.OperationalError:
            continue  # table or column not in this library version
    connection.commit()
    return paused


def _link_targets(roots: set[str]) -> set[str]:
    """Where folder links (junctions) inside the real library point, two levels down:
    the real app keeps backups and montage pieces on another drive this way."""
    targets: set[str] = set()
    level = [Path(r) for r in roots]
    for _depth in range(2):
        children = []
        for folder in level:
            try:
                entries = [entry for entry in folder.iterdir() if entry.is_dir()]
            except OSError:
                continue
            for entry in entries:
                real = _norm(os.path.realpath(entry))
                if real != _norm(entry):
                    targets.add(real)
                else:
                    children.append(entry)
        level = children
    return targets


def protected_roots(db: Path, protect: list[str], beta_owned: list[str]) -> list[str]:
    """The real library's folders, plus the folder of every file the copy points at.

    A folder that holds one of beta's own folders (say, a video kept straight in
    C:/Users/you) can't be read-only, so only that file is protected instead."""
    owned = [_norm(p) for p in beta_owned]
    roots = {_norm(p) for p in protect if p}
    roots |= _link_targets(roots)
    files: set[str] = set()
    connection = sqlite3.connect(str(db))  # beta's own copy
    try:
        for table, column in PATH_COLUMNS:
            try:
                rows = connection.execute(f'SELECT DISTINCT "{column}" FROM "{table}" WHERE "{column}" IS NOT NULL AND "{column}" != ""')
            except sqlite3.OperationalError:
                continue
            files.update(_norm(row[0]) for row in rows if isinstance(row[0], str))
    finally:
        connection.close()
    for file in files:
        if any(_is_within(file, root) for root in roots):
            continue
        folder = os.path.dirname(file)
        shallow = len(Path(folder).parts) < 3  # e.g. D:/Videos: protect the file, not the folder
        if shallow or any(_is_within(own, folder) for own in owned):
            roots.add(file)
        else:
            roots.add(folder)
    # A root can never be one of beta's own folders or hold one.
    roots = {r for r in roots if not any(_is_within(own, r) for own in owned)}
    # Drop roots already inside another root.
    ordered = sorted(roots, key=len)
    kept: list[str] = []
    for root in ordered:
        if not any(_is_within(root, other) for other in kept):
            kept.append(root)
    return kept


def refresh(real_db: Path, beta_dir: Path, protect: list[str], beta_owned: list[str]) -> dict:
    started = time.monotonic()
    real_db, beta_dir = Path(real_db).resolve(), Path(beta_dir).resolve()
    if not real_db.is_file():
        raise SystemExit(f"Your library database isn't at {real_db}.")
    if _is_within(_norm(beta_dir), _norm(real_db.parent)):
        raise SystemExit("Beta's folder can't be inside the real library's folder.")
    beta_dir.mkdir(parents=True, exist_ok=True)
    target = beta_dir / DB_NAME
    copying = beta_dir / (DB_NAME + ".copying")
    for leftover in [copying, *_sidecars(copying)]:
        leftover.unlink(missing_ok=True)

    source = _open_real(real_db)
    destination = sqlite3.connect(str(copying))
    try:
        source.backup(destination)  # one consistent snapshot; the real app keeps writing meanwhile
    finally:
        source.close()
    try:
        paused = _pause_real_jobs(destination)
        destination.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        destination.close()

    roots = protected_roots(copying, protect, beta_owned + [str(beta_dir)])
    (beta_dir / ROOTS_NAME).write_text(json.dumps({"roots": roots, "made_at": _now()}, indent=1), encoding="utf-8")

    # Keep the last beta library (with its own unsaved WAL changes folded in) as .previous.
    if target.exists():
        try:
            old = sqlite3.connect(str(target))
            old.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            old.close()
        except sqlite3.DatabaseError:
            pass
        previous = beta_dir / (DB_NAME + ".previous")
        os.replace(target, previous)
    for sidecar in _sidecars(target):
        sidecar.unlink(missing_ok=True)  # never let an old WAL meet the new copy
    os.replace(copying, target)
    for sidecar in _sidecars(copying):
        sidecar.unlink(missing_ok=True)

    snapshot = {"copied_at": _now(), "real_db": str(real_db), "bytes": target.stat().st_size,
                "paused_jobs": paused, "protected_roots": len(roots), "seconds": round(time.monotonic() - started, 1)}
    (beta_dir / SNAPSHOT_NAME).write_text(json.dumps(snapshot, indent=1), encoding="utf-8")
    return snapshot


def beta_work(beta_dir: Path) -> dict:
    """Anything created or changed in beta since the last copy, by kind."""
    beta_dir = Path(beta_dir)
    db = beta_dir / DB_NAME
    try:
        copied_at = json.loads((beta_dir / SNAPSHOT_NAME).read_text(encoding="utf-8"))["copied_at"]
    except (OSError, ValueError, KeyError):
        return {"has_library": db.is_file(), "changed": False, "since": None, "work": {}}
    if not db.is_file():
        return {"has_library": False, "changed": False, "since": copied_at, "work": {}}
    connection = sqlite3.connect(str(db), timeout=10)  # beta's own copy; reading folds in its WAL
    work: dict[str, int] = {}
    try:
        for table, column in WORK_COLUMNS:
            try:
                count = connection.execute(
                    f'SELECT COUNT(*) FROM "{table}" WHERE datetime("{column}") > datetime(?)', (copied_at,)).fetchone()[0]
            except sqlite3.OperationalError:
                continue
            if count:
                work[table] = count
    finally:
        connection.close()
    return {"has_library": True, "changed": bool(work), "since": copied_at, "work": work}


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    refresh_cmd = commands.add_parser("refresh")
    refresh_cmd.add_argument("--real-db", required=True, type=Path)
    refresh_cmd.add_argument("--beta-dir", required=True, type=Path)
    refresh_cmd.add_argument("--protect", action="append", default=[], help="a real-library folder beta may read but not change")
    refresh_cmd.add_argument("--beta-owned", action="append", default=[], help="one of beta's own folders (never read-only)")
    status_cmd = commands.add_parser("status")
    status_cmd.add_argument("--beta-dir", required=True, type=Path)
    args = parser.parse_args(argv)
    if args.command == "refresh":
        result = refresh(args.real_db, args.beta_dir, args.protect, args.beta_owned)
    else:
        result = beta_work(args.beta_dir)
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
