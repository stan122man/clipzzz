from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app.config import AppConfig
from backend.app.db import Database
from backend.app.domain import ValidationError, validate_timeline
from backend.app.main import create_app
from backend.app.services import ai_template_builder, exports
from backend.app.services.discovery import DiscoveryError, DiscoveryService
from backend.app.services.portrait import DEFAULT_FRAMING_MODEL, framing_model
from backend.app.services.transcription import (
    TranscriptResult,
    TranscriptSegment,
    TranscriptWord,
    _apply_dictionary,
)


def _base_timeline() -> dict:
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


def test_export_safe_filename_avoids_windows_reserved_device_names():
    for reserved in ("CON", "prn", "AUX", "NUL", "COM1", "LPT9"):
        safe = exports.safe_filename(reserved)
        assert safe.upper() not in {"CON", "PRN", "AUX", "NUL", "COM1", "LPT9"}
        assert safe.startswith("_") or safe != reserved


def test_export_filter_handles_apostrophe_paths_and_silent_audio_safely():
    tl = _base_timeline()
    tl["volume"] = 1.4
    ass_path = Path("C:/Example/O'Connor/cache/captions.ass")
    rendered = exports.build_video_filter(tl, ass_path)
    assert "O" in rendered and "\\'" in rendered

    # Silent source video with no audio stream should not emit [0:a:0] filter references.
    audio_filter = exports._audio_filter(tl, [], 8.0, 0, has_audio=False)
    assert "[0:a:0]" not in audio_filter

    # Boosted audio with an audio stream adds alimiter to prevent clipping.
    tl["speech_enhance"] = True
    boosted_filter = exports._audio_filter(tl, [], 8.0, 0, has_audio=True)
    assert "alimiter=" in boosted_filter


def test_export_top_bottom_and_xfade_normalize_pixel_format_and_fps():
    tl = _base_timeline()
    tl["layout"] = "top_bottom"
    rendered = exports.build_video_filter(tl, Path("C:/cache/captions.ass"))
    assert "gradients=s=1080x1920:" in rendered and ":c0=0x141a22:c1=0x090c11" in rendered
    assert ":r=30.000000000" in rendered
    assert "format=yuv420p[bg]" in rendered

    tl2 = _base_timeline()
    tl2["camera_scenes"] = [
        {"id": "s1", "start": 10.0, "end": 14.0, "crop": {"x": 0.2, "y": 0.5, "zoom": 1.0}},
        {"id": "s2", "start": 14.0, "end": 18.0, "crop": {"x": 0.8, "y": 0.5, "zoom": 1.0}},
    ]
    tl2["transition"] = {"enabled": True, "style": "cross_fade", "duration": 0.3}
    rendered_xfade = exports.build_video_filter(tl2, Path("C:/cache/captions.ass"))
    assert ",format=yuv420p[scenesrc0]" in rendered_xfade
    assert ",format=yuv420p[scenesrc1]" in rendered_xfade


def test_validate_timeline_clamps_scene_keyframes_and_rejects_zero_length_scenes():
    # Keyframe within 1ms jitter of scene boundary is clamped cleanly inside the scene.
    tl = _base_timeline()
    tl["camera_scenes"] = [
        {
            "id": "good",
            "start": 10.0,
            "end": 18.0,
            "crop": {"x": 0.5, "y": 0.5, "zoom": 1.0},
            "keyframes": [{"id": "k1", "time": 9.9995, "x": 0.2, "y": 0.5, "zoom": 1.0}],
        },
    ]
    normalized = validate_timeline(tl, source_duration=30.0)
    scenes = normalized["camera_scenes"]
    assert len(scenes) == 1
    assert scenes[0]["id"] == "good"
    assert scenes[0]["keyframes"][0]["time"] == pytest.approx(10.0)

    # Keyframe well outside its scene must be rejected.
    tl_outside = _base_timeline()
    tl_outside["camera_scenes"] = [
        {
            "id": "bad_kf",
            "start": 10.0,
            "end": 18.0,
            "crop": {"x": 0.5, "y": 0.5, "zoom": 1.0},
            "keyframes": [{"id": "k1", "time": 2.0, "x": 0.2, "y": 0.5, "zoom": 1.0}],
        },
    ]
    with pytest.raises(ValidationError):
        validate_timeline(tl_outside, source_duration=30.0)

    # Zero-length scene must be rejected.
    tl_zero = _base_timeline()
    tl_zero["camera_scenes"] = [
        {"id": "zero", "start": 14.0, "end": 14.0, "crop": {"x": 0.5, "y": 0.5, "zoom": 1.0}},
    ]
    with pytest.raises(ValidationError):
        validate_timeline(tl_zero, source_duration=30.0)


def test_database_nested_transaction_savepoint_and_atomic_migration_rollback(tmp_path):
    db_path = tmp_path / "nested.sqlite"
    migrations_dir = tmp_path / "migrations"
    migrations_dir.mkdir()
    (migrations_dir / "0001_init.sql").write_text("CREATE TABLE items(id INTEGER PRIMARY KEY, name TEXT NOT NULL);\n", encoding="utf-8")
    (migrations_dir / "0002_bad.sql").write_text(
        "CREATE TABLE partial_table(id INTEGER PRIMARY KEY);\nINSERT INTO nonexistent_table VALUES (1);\n",
        encoding="utf-8",
    )

    db = Database(db_path, migrations_dir=migrations_dir)
    with pytest.raises(sqlite3.OperationalError):
        db.migrate()
    # Migration 0002 must have rolled back atomically, so partial_table does not exist.
    row = db.query_one("SELECT name FROM sqlite_master WHERE type='table' AND name='partial_table'")
    assert row is None

    # Nested transactions use SAVEPOINTs so an inner failure rolls back only the inner block.
    with db.transaction():
        db.execute("INSERT INTO items(id, name) VALUES (1, 'outer')")
        with pytest.raises(RuntimeError):
            with db.transaction():
                db.execute("INSERT INTO items(id, name) VALUES (2, 'inner')")
                raise RuntimeError("abort inner")
    rows = db.query_all("SELECT id, name FROM items ORDER BY id")
    assert rows == [{"id": 1, "name": "outer"}]
    db.close()


def test_security_middleware_blocks_cross_site_api_reads_but_allows_local_health(tmp_path):
    cfg = AppConfig(
        data_dir=tmp_path,
        database_path=tmp_path / "sec.db",
        cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "out",
        frontend_dist=tmp_path / "dist",
    )
    with TestClient(create_app(cfg)) as client:
        health = client.get("/api/health", headers={"Sec-Fetch-Site": "same-origin"})
        assert health.status_code == 200
        assert health.headers.get("cross-origin-resource-policy") == "same-origin"

        blocked = client.get("/api/bootstrap", headers={"Sec-Fetch-Site": "cross-site"})
        assert blocked.status_code == 403


def test_ai_template_builder_bool_and_json_extraction():
    assert ai_template_builder._parse_bool("false") is False
    assert ai_template_builder._parse_bool("0") is False
    assert ai_template_builder._parse_bool("no") is False
    assert ai_template_builder._parse_bool("true") is True
    assert ai_template_builder._parse_bool(False) is False

    fenced = 'Here is the plan:\n```json\n{"template_name": "Clean"}\n```\nAnd an extra ```note``` block.'
    parsed = ai_template_builder._extract_json_object(fenced)
    assert parsed["template_name"] == "Clean"


def test_framing_model_rejects_unsupported_providers_back_to_default():
    assert framing_model("gemini:gemini-2.5-pro") == DEFAULT_FRAMING_MODEL
    assert framing_model("grok:grok-4") == DEFAULT_FRAMING_MODEL
    assert framing_model("local:qwen2.5") == DEFAULT_FRAMING_MODEL
    assert framing_model("claude-opus") == "claude-opus"


def test_discovery_rejects_xml_doctype_entities(tmp_path):
    db = Database(tmp_path / "disc.sqlite")
    db.migrate()
    svc = DiscoveryService(db)
    xxe = b'<?xml version="1.0"?><!DOCTYPE rss [<!ENTITY xxe "boom">]><rss><channel></channel></rss>'
    with pytest.raises(DiscoveryError, match="DOCTYPE|ENTITY|unsafe"):
        svc._parse_feed(xxe)
    db.close()


def test_transcription_apply_dictionary_preserves_punctuation_in_linear_pass():
    raw_words = ["Hello", "riley's", "studio,", "welcome", "to", "midnite", "radio!"]
    words = [
        TranscriptWord(
            ordinal=i,
            start_ms=i * 200,
            end_ms=(i + 1) * 200,
            text=tok,
            normalized_text="",
            confidence=0.95,
        )
        for i, tok in enumerate(raw_words)
    ]
    full_text = " ".join(raw_words)
    tr = TranscriptResult(
        engine="test",
        model="test",
        language="en",
        text=full_text,
        segments=[TranscriptSegment(ordinal=0, start_ms=0, end_ms=1400, text=full_text)],
        words=words,
        metadata={},
    )
    corrected, counts = _apply_dictionary(
        tr,
        [
            {"id": 1, "incorrect": "midnite radio", "replacement": "Midnight Radio"},
            {"id": 2, "incorrect": "riley's", "replacement": "Riley's"},
        ],
    )
    assert corrected.text == "Hello Riley's studio, welcome to Midnight Radio!"
    assert corrected.segments[0].text == "Hello Riley's studio, welcome to Midnight Radio!"
    assert [w.text for w in corrected.words] == ["Hello", "Riley's", "studio,", "welcome", "to", "Midnight", "Radio"]
    assert counts == {1: 1, 2: 1}
