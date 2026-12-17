from __future__ import annotations

import asyncio
import gzip
import json
import sqlite3
from pathlib import Path

import pytest

from backend.app.config import AppConfig
from backend.app.db import Database, _split_sql_statements
from backend.app.domain import ValidationError, validate_timeline
from backend.app.services import exports, openai_compat_runner, support
from backend.app.services.discovery import DiscoveryError, DiscoveryService
from backend.app.services.library_backups import LibraryBackupService
from backend.app.services.notifications import NotificationService
from backend.app.services.portrait import PortraitService


def _timeline_fixture() -> dict:
    return {
        "clip_start": 10.0,
        "clip_end": 18.0,
        "layout": "center",
        "crop": {"x": 0.5, "y": 0.5, "zoom": 1.0},
        "crop_keyframes": [],
        "camera_scenes": [],
        "cuts": [],
        "volume": 1.0,
        "output": {"format": "portrait_9_16", "width": 1080, "height": 1920, "fps": 30},
        "captions": {
            "words": [
                {"id": "w1", "text": "Hello", "start": 10.2, "end": 10.6},
                {"id": "w2", "text": "world", "start": 10.7, "end": 11.2},
            ],
            "style": {
                "enabled": True,
                "fontFamily": "Arial Black",
                "fontSize": 72,
                "color": "#FFFFFF",
                "highlightColor": "#FFE14A",
                "outlineColor": "#000000",
                "outlineWidth": 4,
                "verticalPosition": 75,
                "uppercase": False,
                "maxWordsPerCard": 4,
                "animation": "highlight",
            },
        },
        "export": {"quality": 19, "folderTemplate": "{profile}", "filenameTemplate": "{candidate}.mp4"},
    }


def test_claude_visual_framing_handles_context_tokens_in_usage_event(tmp_path, monkeypatch):
    """PortraitService._direct_claude must not raise TypeError when claude_runner emits context_tokens."""
    from backend.app.services import claude_runner, frontier_accounts, usage_analytics

    db = Database(tmp_path / "framing.db")
    db.migrate()
    db.execute(
        "INSERT INTO page_profiles(id, name, slug, config_json) VALUES ('p1', 'Show', 'show', '{}')"
    )
    db.execute(
        "INSERT INTO sources(id, original_path, filename, extension, size_bytes, sha256, duration_ms, fps_num, fps_den, width, height, status) "
        "VALUES ('src-1', 'C:/fake.mp4', 'fake.mp4', '.mp4', 100, 'abc', 30000, 30, 1, 1920, 1080, 'ready')"
    )
    db.execute(
        "INSERT INTO clip_candidates("
        "id, source_id, profile_id, title, transcript_excerpt, start_ms, end_ms, original_start_ms, original_end_ms, "
        "overall_score, hook_score, clarity_score, payoff_score, context_score, relevance_score, rationale, status"
        ") VALUES ('cand-1', 'src-1', 'p1', 'Clip', 'Hello world', 0, 10000, 0, 10000, 80, 80, 80, 80, 80, 80, 'good', 'new')"
    )
    db.execute(
        "INSERT INTO portrait_jobs(id, candidate_id, kind, status, stage, payload_json, result_json) "
        "VALUES ('pj-1', 'cand-1', 'direct', 'running', 'Starting', '{}', '{}')"
    )

    async def fake_stream_turn(**_kwargs):
        yield {"kind": "text", "delta": "Framed cleanly."}
        yield {
            "kind": "usage",
            "input_tokens": 1200,
            "cache_read_tokens": 300,
            "cache_write_tokens": 0,
            "output_tokens": 150,
            "total_tokens": 1650,
            "context_tokens": 1500,
        }

    recorded = []
    monkeypatch.setattr(claude_runner, "stream_turn", fake_stream_turn)
    monkeypatch.setattr(frontier_accounts, "active_claude_account", lambda *_a, **_kw: {"label": "Test"})
    monkeypatch.setattr(frontier_accounts, "claude_runner_account_options", lambda *_a, **_kw: {})
    monkeypatch.setattr(usage_analytics, "record_usage", lambda *_a, **kw: recorded.append(kw))

    cfg = AppConfig(
        data_dir=tmp_path,
        database_path=tmp_path / "framing.db",
        cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "out",
        frontend_dist=tmp_path / "dist",
    )

    from types import SimpleNamespace

    svc = PortraitService(SimpleNamespace(config=cfg, db=db))  # type: ignore[arg-type]
    summary = asyncio.run(
        svc._direct_claude(
            "pj-1",
            {"api_root": "http://127.0.0.1:8765/api", "token": "tok"},
            "claude-sonnet",
            "Claude",
            "instructions",
            "frame clip",
        )
    )
    assert "Framed cleanly." in summary
    assert len(recorded) == 1
    assert recorded[0]["context_tokens"] == 1500
    assert recorded[0]["status"] == "completed"
    db.close()


def test_openai_compat_runner_enforces_allowed_tool_names_and_valid_mark_moment_enum():
    out_json, err = openai_compat_runner._execute_local_tool(
        "update_clip_timeline",
        {"candidate_id": "cand-1"},
        "http://127.0.0.1:8765/api",
        allowed_tool_names={"get_transcript", "save_moment_index"},
    )
    assert err is not None and "not permitted" in err.lower()
    assert "not permitted" in json.loads(out_json)["error"].lower()

    mark_def = next(
        t for t in openai_compat_runner.FRONTIER_TOOL_DEFINITIONS
        if t["function"]["name"] == "mark_moment"
    )
    assert mark_def["function"]["parameters"]["properties"]["status"]["enum"] == ["rejected", "available"]


def test_library_backup_strips_api_keys_from_snapshot(tmp_path):
    db = Database(tmp_path / "lib.db")
    db.migrate()
    db.execute("INSERT OR REPLACE INTO app_preferences(key, value) VALUES ('gemini_api_key', 'synthetic-provider-marker-one')")
    db.execute("INSERT OR REPLACE INTO app_preferences(key, value) VALUES ('grok_api_key', 'synthetic-provider-marker-two')")
    db.execute("INSERT OR REPLACE INTO app_preferences(key, value) VALUES ('local_llm_api_key', 'synthetic-provider-marker-three')")
    db.execute("INSERT OR REPLACE INTO app_preferences(key, value) VALUES ('theme_mode', 'dark')")

    svc = LibraryBackupService(db, tmp_path / "backups")
    created = svc.create(origin="manual")
    backup_file = tmp_path / "backups" / created["backup"]["file_name"]
    assert backup_file.is_file()

    with sqlite3.connect(str(backup_file)) as snap:
        rows = dict(snap.execute("SELECT key, value FROM app_preferences").fetchall())
    assert "gemini_api_key" not in rows
    assert "grok_api_key" not in rows
    assert "local_llm_api_key" not in rows
    assert rows.get("theme_mode") == "dark"
    contents = backup_file.read_bytes()
    assert b"synthetic-provider-marker" not in contents
    assert db.query_one("SELECT value FROM app_preferences WHERE key = 'gemini_api_key'")["value"] == "synthetic-provider-marker-one"
    db.close()


def test_discovery_blocks_utf16_xxe_and_multicast_ssrf(tmp_path):
    db = Database(tmp_path / "disc.db")
    db.migrate()
    svc = DiscoveryService(db)

    utf16_xxe = '<?xml version="1.0" encoding="utf-16"?><!DOCTYPE rss [<!ENTITY xxe "boom">]><rss><channel></channel></rss>'.encode("utf-16")
    with pytest.raises(DiscoveryError, match="DOCTYPE|ENTITY"):
        svc._parse_feed(utf16_xxe)

    with pytest.raises(DiscoveryError, match="private|multicast|local"):
        svc._validate_locator_syntax("https://224.0.0.1/feed.xml")
    db.close()


def test_timeline_rejects_unc_media_asset_paths_and_safe_filename_trims_cleanly():
    tl = _timeline_fixture()
    tl["overlays"] = [{"id": "ov1", "asset": r"\\evil-host\share\clip.mp4", "start": 11.0, "end": 14.0}]
    with pytest.raises(ValidationError, match="network share|local file"):
        validate_timeline(tl, source_duration=30.0)

    # Space before dot on Windows reserved name & trailing dot after 100-char slice
    assert exports.safe_filename("CON .mp4").startswith("_")
    long_dot = exports.safe_filename("a" * 99 + ".foo")
    assert not long_dot.endswith(".") and not long_dot.endswith(" ")


def test_support_scrub_hides_gemini_and_xai_keys():
    scrubbed = support.scrub("gemini=AIza" + "X" * 35 + " grok=xai-" + "x" * 16)
    assert "AIza" not in scrubbed
    assert "xai-" not in scrubbed


def test_db_split_sql_statements_handles_multiple_statements_on_one_line():
    stmts = _split_sql_statements("CREATE TABLE a(id INT); CREATE TABLE b(id INT);")
    assert len(stmts) == 2


def test_notifications_sync_uses_consistent_watermark_signature(tmp_path):
    db = Database(tmp_path / "notif.db")
    db.migrate()
    db.execute(
        "INSERT INTO processing_jobs(id, kind, status, stage, completed_at) "
        "VALUES ('job-1', 'process_source', 'completed', 'Ready', CURRENT_TIMESTAMP)"
    )
    svc = NotificationService(db)
    svc.sync()
    sig_after_first = svc._poll.signature
    assert sig_after_first is not None
    # Immediate second sync must match the exact same tuple schema (no 11-col vs 7-col mismatch).
    assert svc._read_signature(db._pooled()) == sig_after_first
    db.close()


def test_episode_library_pages_cover_every_matching_video(monkeypatch):
    from backend.app import mcp_server

    rows = [{"name": f"Episode {index}.mp4"} for index in range(217)] + [{"name": "Trailer.mp4"}]
    requests = []

    def get(method, url):
        requests.append((method, url))
        return {"episodes": rows, "episode_count": len(rows), "read_only": True}

    monkeypatch.setattr(mcp_server, "_request", get)
    page = mcp_server.list_episode_library("show-a", "EPISODE")
    assert page["truncated"] and page["next_offset"] == 100
    assert page["total_matching"] == 217 and page["episode_count"] == 218
    second = mcp_server.list_episode_library("show-a", "episode", offset=page["next_offset"])
    final = mcp_server.list_episode_library("show-a", "episode", offset=second["next_offset"])
    assert page["episodes"] + second["episodes"] + final["episodes"] == rows[:-1]
    assert not final["truncated"] and final["next_offset"] is None
    assert requests == [("GET", "/episode-library?profile_id=show-a")] * 3
