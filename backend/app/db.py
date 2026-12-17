from __future__ import annotations

import os
import sqlite3
import threading
import weakref
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any, Generator, Iterable, Mapping, Optional, Sequence


def _close_pool_connections(lock: threading.Lock, pool: dict[int, sqlite3.Connection]) -> None:
    with lock:
        connections = list(pool.values())
        pool.clear()
    for conn in connections:
        try:
            conn.close()
        except sqlite3.Error:
            pass


def _split_sql_statements(script: str) -> list[str]:
    """Split a migration SQL script into executable statements without executescript's implicit COMMIT."""
    statements: list[str] = []
    buf: list[str] = []
    i = 0
    n = len(script)
    in_single = False
    in_double = False
    in_line_comment = False
    in_block_comment = False
    while i < n:
        ch = script[i]
        nxt = script[i + 1] if i + 1 < n else ""
        if in_line_comment:
            buf.append(ch)
            if ch == "\n":
                in_line_comment = False
            i += 1
            continue
        if in_block_comment:
            buf.append(ch)
            if ch == "*" and nxt == "/":
                buf.append(nxt)
                in_block_comment = False
                i += 2
                continue
            i += 1
            continue
        if in_single:
            buf.append(ch)
            if ch == "'" and nxt == "'":
                buf.append(nxt)
                i += 2
                continue
            if ch == "'":
                in_single = False
            i += 1
            continue
        if in_double:
            buf.append(ch)
            if ch == '"' and nxt == '"':
                buf.append(nxt)
                i += 2
                continue
            if ch == '"':
                in_double = False
            i += 1
            continue
        if ch == "-" and nxt == "-":
            buf.append(ch)
            buf.append(nxt)
            in_line_comment = True
            i += 2
            continue
        if ch == "/" and nxt == "*":
            buf.append(ch)
            buf.append(nxt)
            in_block_comment = True
            i += 2
            continue
        if ch == "'":
            in_single = True
            buf.append(ch)
            i += 1
            continue
        if ch == '"':
            in_double = True
            buf.append(ch)
            i += 1
            continue
        buf.append(ch)
        i += 1
        if ch == ";":
            candidate = "".join(buf)
            if sqlite3.complete_statement(candidate):
                cleaned = candidate.strip()
                non_comment = [ln for ln in cleaned.splitlines() if ln.strip() and not ln.strip().startswith("--")]
                if non_comment:
                    statements.append(cleaned)
                buf.clear()
    remainder = "".join(buf).strip()
    if remainder:
        non_comment = [ln for ln in remainder.splitlines() if ln.strip() and not ln.strip().startswith("--")]
        if non_comment:
            statements.append(remainder)
    return statements


class Database:
    """Small stdlib SQLite wrapper with thread-local connection pooling."""

    _wal_initialized: set[tuple[str, int, int]] = set()
    _wal_lock = threading.Lock()

    def __init__(self, path: Path, migrations_dir: Optional[Path] = None) -> None:
        self.path = Path(path)
        self.migrations_dir = migrations_dir or Path(__file__).with_name("migrations")
        self._migration_lock = threading.Lock()
        self._pool_lock = threading.Lock()
        self._pool: dict[int, sqlite3.Connection] = {}
        self._pool_epoch = 0
        self._local = threading.local()
        self._finalizer = weakref.finalize(self, _close_pool_connections, self._pool_lock, self._pool)

    def _wal_key(self) -> tuple[str, int, int]:
        resolved = str(self.path.resolve()).lower()
        try:
            st = os.stat(self.path)
            return (resolved, int(st.st_ino), int(st.st_ctime_ns))
        except OSError:
            return (resolved, 0, 0)

    def connect(self, *, isolation_level: Optional[str] = "") -> sqlite3.Connection:
        connection = sqlite3.connect(
            str(self.path),
            timeout=30.0,
            check_same_thread=False,
            isolation_level=isolation_level,
        )
        try:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("PRAGMA busy_timeout = 30000")
            connection.execute("PRAGMA synchronous = NORMAL")
            connection.execute("PRAGMA temp_store = MEMORY")
            connection.execute("PRAGMA cache_size = -16000")
            connection.execute("PRAGMA mmap_size = 134217728")
            key = self._wal_key()
            if key not in self._wal_initialized:
                with self._wal_lock:
                    key = self._wal_key()
                    if key not in self._wal_initialized:
                        connection.execute("PRAGMA journal_mode = WAL")
                        self._wal_initialized.add(key)
            return connection
        except BaseException:
            try:
                connection.close()
            except sqlite3.Error:
                pass
            raise

    def _prune_dead_threads(self) -> None:
        if len(self._pool) <= 8:
            return
        alive_ids = {t.ident for t in threading.enumerate() if t.ident is not None}
        stale: list[sqlite3.Connection] = []
        with self._pool_lock:
            for tid in list(self._pool):
                if tid not in alive_ids:
                    stale.append(self._pool.pop(tid))
        for conn in stale:
            try:
                conn.close()
            except sqlite3.Error:
                pass

    def _pooled(self) -> sqlite3.Connection:
        tid = threading.get_ident()
        conn: Optional[sqlite3.Connection] = getattr(self._local, "conn", None)
        if conn is not None:
            with self._pool_lock:
                registered = self._pool.get(tid) is conn
            if registered:
                return conn
            self._local.conn = None
        self._prune_dead_threads()
        with self._pool_lock:
            epoch = self._pool_epoch
        conn = self.connect()
        with self._pool_lock:
            if self._pool_epoch != epoch:
                closed_during_connect = True
                old = None
            else:
                closed_during_connect = False
                old = self._pool.get(tid)
                self._pool[tid] = conn
        if closed_during_connect:
            try:
                conn.close()
            except sqlite3.Error:
                pass
            raise sqlite3.ProgrammingError("Database was closed while opening a connection.")
        self._local.conn = conn
        if old is not None and old is not conn:
            try:
                old.close()
            except sqlite3.Error:
                pass
        return conn

    def close(self) -> None:
        """Close all pooled connections (essential on Windows before file replacement/deletion)."""
        self._local.conn = None
        self._local.tx_depth = 0
        with self._pool_lock:
            self._pool_epoch += 1
            connections = list(self._pool.values())
            self._pool.clear()
        for conn in connections:
            try:
                conn.close()
            except sqlite3.Error:
                pass

    def migrate(self) -> list[int]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        applied_now: list[int] = []
        with self._migration_lock, closing(self.connect()) as connection:
            connection.isolation_level = None
            connection.execute(
                "CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY, name TEXT NOT NULL, applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"
            )
            applied = {int(row[0]) for row in connection.execute("SELECT version FROM schema_migrations")}
            for migration in sorted(self.migrations_dir.glob("[0-9][0-9][0-9][0-9]_*.sql")):
                version = int(migration.name.split("_", 1)[0])
                if version in applied:
                    continue
                statements = _split_sql_statements(migration.read_text(encoding="utf-8"))
                connection.execute("BEGIN IMMEDIATE")
                try:
                    for stmt in statements:
                        connection.execute(stmt)
                    connection.execute(
                        "INSERT INTO schema_migrations(version, name) VALUES (?, ?)",
                        (version, migration.name),
                    )
                    connection.execute("COMMIT")
                except BaseException:
                    try:
                        connection.execute("ROLLBACK")
                    except sqlite3.Error:
                        pass
                    raise
                applied_now.append(version)
        return applied_now

    @contextmanager
    def transaction(self) -> Generator[sqlite3.Connection, None, None]:
        connection = self._pooled()
        depth = int(getattr(self._local, "tx_depth", 0))
        if depth > 0 or connection.in_transaction:
            savepoint = f"sp_{depth + 1}"
            connection.execute(f"SAVEPOINT {savepoint}")
            self._local.tx_depth = depth + 1
            try:
                yield connection
                connection.execute(f"RELEASE SAVEPOINT {savepoint}")
            except BaseException:
                try:
                    connection.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
                    connection.execute(f"RELEASE SAVEPOINT {savepoint}")
                except sqlite3.Error:
                    pass
                raise
            finally:
                self._local.tx_depth = depth
            return
        self._local.tx_depth = 1
        try:
            connection.execute("BEGIN IMMEDIATE")
            yield connection
            connection.commit()
        except BaseException:
            try:
                connection.rollback()
            except sqlite3.Error:
                pass
            raise
        finally:
            self._local.tx_depth = 0

    def execute(self, sql: str, params: Sequence[Any] = ()) -> int:
        connection = self._pooled()
        in_tx = int(getattr(self._local, "tx_depth", 0)) > 0
        try:
            cursor = connection.execute(sql, params)
            if not in_tx:
                connection.commit()
            return cursor.rowcount
        except BaseException:
            if not in_tx and connection.in_transaction:
                try:
                    connection.rollback()
                except sqlite3.Error:
                    pass
            raise

    def executemany(self, sql: str, params: Iterable[Sequence[Any]]) -> int:
        connection = self._pooled()
        in_tx = int(getattr(self._local, "tx_depth", 0)) > 0
        try:
            cursor = connection.executemany(sql, params)
            if not in_tx:
                connection.commit()
            return cursor.rowcount
        except BaseException:
            if not in_tx and connection.in_transaction:
                try:
                    connection.rollback()
                except sqlite3.Error:
                    pass
            raise

    def query_one(self, sql: str, params: Sequence[Any] = ()) -> Optional[dict[str, Any]]:
        connection = self._pooled()
        row = connection.execute(sql, params).fetchone()
        return dict(row) if row is not None else None

    def query_all(self, sql: str, params: Sequence[Any] = ()) -> list[dict[str, Any]]:
        connection = self._pooled()
        return [dict(row) for row in connection.execute(sql, params).fetchall()]

    def insert(self, table: str, values: Mapping[str, Any]) -> None:
        if not values:
            raise ValueError("insert values cannot be empty")
        columns = list(values)
        placeholders = ", ".join("?" for _ in columns)
        sql = f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({placeholders})"
        self.execute(sql, tuple(values[column] for column in columns))
