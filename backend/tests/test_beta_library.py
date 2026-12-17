"""Clipzzz BETA's library: a fresh copy of the real database that still points at the real files."""
from __future__ import annotations

import importlib.util
import json
import os
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("beta_library", ROOT / "scripts" / "beta_library.py")
beta_library = importlib.util.module_from_spec(spec)
spec.loader.exec_module(beta_library)


def _real_library(tmp_path: Path) -> tuple[Path, sqlite3.Connection, dict[str, Path]]:
    real = tmp_path / "RealData"
    (real / "cache" / "src-1").mkdir(parents=True)
    episodes = tmp_path / "Episodes" / "Show"
    episodes.mkdir(parents=True)
    loose = tmp_path / "home" / "video.mp4"  # a video kept straight in a folder that also holds beta's data
    loose.parent.mkdir(parents=True)
    loose.write_bytes(b"v")
    db = real / "stanley.db"
    connection = sqlite3.connect(str(db))
    connection.execute("PRAGMA journal_mode=WAL")
    connection.executescript("""
        CREATE TABLE sources(id TEXT, original_path TEXT, proxy_path TEXT, audio_path TEXT, waveform_path TEXT, created_at TEXT);
        CREATE TABLE exports(id TEXT, output_path TEXT, created_at TEXT);
        CREATE TABLE processing_jobs(id TEXT, status TEXT, pause_requested INTEGER DEFAULT 0);
        CREATE TABLE agent_chat_messages(id TEXT, created_at TEXT);
    """)
    connection.execute("INSERT INTO sources VALUES ('src-1', ?, ?, NULL, NULL, '2026-11-01 10:00:00')",
                       (str(episodes / "ep1.mp4"), str(real / "cache" / "src-1" / "proxy.mp4")))
    connection.execute("INSERT INTO sources VALUES ('src-2', ?, NULL, NULL, NULL, '2026-11-01 10:00:00')", (str(loose),))
    connection.execute("INSERT INTO exports VALUES ('e1', ?, '2026-11-01 10:00:00')", (str(tmp_path / "Clips" / "a.mp4"),))
    connection.executemany("INSERT INTO processing_jobs VALUES (?, ?, 0)", [("j1", "queued"), ("j2", "running"), ("j3", "completed")])
    connection.execute("INSERT INTO agent_chat_messages VALUES ('m1', '2026-11-01T10:00:00.000Z')")
    connection.commit()  # still in the WAL: the copy must include it
    return db, connection, {"episodes": episodes.parent, "loose": loose, "home": loose.parent}


def test_beta_gets_a_live_copy_that_points_at_the_real_files(tmp_path):
    db, real_app, paths = _real_library(tmp_path)
    beta = paths["home"] / "AppData" / "BetaData"
    snapshot = beta_library.refresh(db, beta, [str(db.parent), str(paths["episodes"])], [str(beta)])
    real_app.close()

    copy = sqlite3.connect(str(beta / "stanley.db"))
    assert copy.execute("SELECT original_path FROM sources WHERE id='src-1'").fetchone()[0].endswith("ep1.mp4")
    jobs = dict(copy.execute("SELECT id, status || ':' || pause_requested FROM processing_jobs").fetchall())
    assert jobs == {"j1": "queued:1", "j2": "queued:1", "j3": "completed:0"}  # the real app keeps that work
    copy.close()
    assert snapshot["paused_jobs"] == 2

    roots = json.loads((beta / "protected-roots.json").read_text())["roots"]
    norm = lambda p: os.path.normcase(os.path.abspath(str(p)))  # noqa: E731
    assert norm(db.parent) in roots and norm(paths["episodes"]) in roots
    assert norm(tmp_path / "Clips") in roots  # folders the copy points at
    assert norm(paths["loose"]) in roots and norm(paths["home"]) not in roots  # beta's own folder stays writable
    assert not any(norm(beta).startswith(r + os.sep) or norm(beta) == r for r in roots)

    assert beta_library.beta_work(beta) == {"has_library": True, "changed": False, "since": snapshot["copied_at"], "work": {}}


def test_work_done_in_beta_is_noticed_and_kept_as_previous(tmp_path):
    db, real_app, paths = _real_library(tmp_path)
    real_app.close()
    beta = tmp_path / "BetaData"
    beta_library.refresh(db, beta, [str(db.parent)], [str(beta)])

    in_beta = sqlite3.connect(str(beta / "stanley.db"))
    in_beta.execute("PRAGMA journal_mode=WAL")
    in_beta.execute("INSERT INTO agent_chat_messages VALUES ('beta-chat', strftime('%Y-%m-%dT%H:%M:%fZ', 'now', '+1 minute'))")
    in_beta.commit()
    in_beta.close()
    status = beta_library.beta_work(beta)
    assert status["changed"] is True and status["work"] == {"agent_chat_messages": 1}

    beta_library.refresh(db, beta, [str(db.parent)], [str(beta)])
    fresh = sqlite3.connect(str(beta / "stanley.db"))
    assert fresh.execute("SELECT COUNT(*) FROM agent_chat_messages").fetchone()[0] == 1
    fresh.close()
    previous = sqlite3.connect(str(beta / "stanley.db.previous"))
    assert previous.execute("SELECT COUNT(*) FROM agent_chat_messages").fetchone()[0] == 2
    previous.close()
    assert not (beta / "stanley.db-wal").exists() or (beta / "stanley.db-wal").stat().st_size == 0
    assert beta_library.beta_work(beta)["changed"] is False


def test_beta_never_lives_inside_the_real_library(tmp_path):
    import pytest

    db, real_app, _paths = _real_library(tmp_path)
    real_app.close()
    with pytest.raises(SystemExit):
        beta_library.refresh(db, db.parent / "beta", [str(db.parent)], [])
