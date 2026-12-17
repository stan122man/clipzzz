import sqlite3

import pytest

from backend.app.db import Database


def test_migration_closes_and_short_operations_reuse_a_connection_until_shutdown(tmp_path, monkeypatch):
    db = Database(tmp_path / "lifecycle.db")
    opened = []
    original = db.connect

    def tracked(**kwargs):
        connection = original(**kwargs)
        opened.append(connection)
        return connection

    monkeypatch.setattr(db, "connect", tracked)
    db.migrate()
    db.execute("CREATE TABLE example(value INTEGER UNIQUE)")
    db.executemany("INSERT INTO example(value) VALUES (?)", [(1,), (2,)])
    assert db.query_one("SELECT COUNT(*) AS n FROM example")["n"] == 2
    assert len(db.query_all("SELECT * FROM example")) == 2
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("INSERT INTO example(value) VALUES (1)")
    with pytest.raises(sqlite3.OperationalError):
        db.query_all("SELECT * FROM missing_table")
    assert len(opened) == 2  # Migration connection + one reusable connection for this thread.
    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        opened[0].execute("SELECT 1")
    assert not opened[1].in_transaction
    assert opened[1].execute("SELECT COUNT(*) FROM example").fetchone()[0] == 2
    db.close()
    for connection in opened:
        with pytest.raises(sqlite3.ProgrammingError, match="closed"):
            connection.execute("SELECT 1")
    assert db.query_one("SELECT COUNT(*) AS n FROM example")["n"] == 2
    assert len(opened) == 3  # A later query cleanly reopens the pool.
    db.close()
