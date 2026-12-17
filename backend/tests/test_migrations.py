from __future__ import annotations

import json
import shutil
from pathlib import Path

from backend.app.db import Database


def test_portrait_upgrade_keeps_subtitle_history_and_playback_indexes(tmp_path):
    migrations = Path(__file__).parents[1] / "app" / "migrations"
    old_migrations = tmp_path / "old-migrations"
    old_migrations.mkdir()
    for migration in migrations.glob("*.sql"):
        if int(migration.name.split("_", 1)[0]) <= 25:
            shutil.copy2(migration, old_migrations / migration.name)
    path = tmp_path / "upgrade.db"
    db = Database(path, old_migrations)
    db.migrate()
    db.execute("INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height) VALUES ('saved','C:/saved.mkv','saved.mkv','.mkv',1,'saved-hash',1000,1920,1080)")
    db.execute("INSERT INTO transcript_history(id,source_id,snapshot_json,reason) VALUES ('saved-history','saved','{}','kept')")
    before = db.query_all("SELECT * FROM transcript_history")
    upgraded = Database(path)
    assert upgraded.migrate() == [26, 27, 28, 29, 30, 31, 32, 33, 34]
    assert upgraded.query_all("SELECT * FROM transcript_history") == before
    assert upgraded.query_one("SELECT name FROM sqlite_master WHERE name='idx_words_segment'")
    assert upgraded.query_one("SELECT name FROM sqlite_master WHERE name='idx_caption_corrections_word'")
    assert upgraded.query_one("SELECT name FROM sqlite_master WHERE name='idx_portrait_jobs_active'")
    assert upgraded.query_one("SELECT name FROM sqlite_master WHERE name='idx_review_decisions_candidate'")
    assert upgraded.query_one("SELECT name FROM sqlite_master WHERE name='idx_exports_candidate_rev'")
    assert upgraded.query_one("SELECT name FROM sqlite_master WHERE name='idx_notifications_created'")
    assert upgraded.query_one("SELECT name FROM sqlite_master WHERE name='idx_candidates_profile_building_status'")
    assert upgraded.query_one("SELECT name FROM sqlite_master WHERE name='idx_exports_created_desc'")
    assert upgraded.query_one("SELECT name FROM sqlite_master WHERE name='idx_jobs_created_desc'")
    assert upgraded.query_one("SELECT count(*) AS n FROM portrait_jobs")["n"] == 0


def test_migrations_create_full_schema_and_seed_profile(tmp_path):
    db = Database(tmp_path / "stanley.db")
    assert db.migrate() == list(range(1, 35))
    assert db.migrate() == []

    tables = {
        row["name"]
        for row in db.query_all("SELECT name FROM sqlite_master WHERE type='table'")
    }
    assert {
        "sources",
        "processing_jobs",
        "transcripts",
        "transcript_segments",
        "transcript_words",
        "clip_candidates",
        "edit_timelines",
        "timeline_revisions",
        "crop_keyframes",
        "caption_corrections",
        "review_decisions",
        "exports",
        "future_analytics",
        "clip_templates",
        "clip_template_revisions",
        "batch_jobs",
        "batch_job_items",
        "agent_plans",
        "discovery_monitors",
        "discovered_items",
        "app_notifications",
        "app_preferences",
        "agent_chat_sessions",
        "agent_chat_messages",
    } <= tables
    profile = db.query_one("SELECT * FROM page_profiles WHERE id='profile-comedy'")
    assert profile is not None
    assert db.query_one("SELECT archived_at FROM clip_templates WHERE id='template-comic-clean-pop'")["archived_at"] is None
    config = json.loads(profile["config_json"])
    assert "Jamie Winter" in config["known_names"]
    assert config["default_layout"]["mode"] == "center_crop"
    assert profile["default_template_id"] == "template-comic-clean-pop"
    stories = db.query_one("SELECT * FROM page_profiles WHERE id='profile-stories'")
    assert stories is not None
    assert stories["default_template_id"] == "template-stories-gold-fade"
    templates = db.query_all("SELECT id,config_json FROM clip_templates ORDER BY id")
    assert len(templates) == 2
    for template in templates:
        export = json.loads(template["config_json"])["export"]
        assert export["folder_template"] == "{profile}/{source}"
        assert export["filename_template"] == "{candidate}.mp4"
    template_revisions = db.query_all(
        "SELECT template_id,revision,actor,reason FROM clip_template_revisions ORDER BY template_id,revision"
    )
    assert template_revisions == [
        {
            "template_id": "template-comic-clean-pop",
            "revision": 1,
            "actor": "system",
            "reason": "Current template captured when version history was enabled",
        },
        {
            "template_id": "template-comic-clean-pop",
            "revision": 2,
            "actor": "system",
            "reason": "Completed reusable export folder and filename defaults",
        },
        {
            "template_id": "template-stories-gold-fade",
            "revision": 1,
            "actor": "system",
            "reason": "Current template captured when version history was enabled",
        },
        {
            "template_id": "template-stories-gold-fade",
            "revision": 2,
            "actor": "system",
            "reason": "Completed reusable export folder and filename defaults",
        },
    ]
    job_columns = {row["name"] for row in db.query_all("PRAGMA table_info(processing_jobs)")}
    assert "pause_requested" in job_columns
    candidate_columns = {row["name"] for row in db.query_all("PRAGMA table_info(clip_candidates)")}
    assert {"template_id", "template_snapshot_json", "keep_title", "keep_rationale", "request_id"} <= candidate_columns
    chat_columns = {row["name"] for row in db.query_all("PRAGMA table_info(agent_chat_sessions)")}
    assert {"provider", "template_id"} <= chat_columns
    assert db.query_one("SELECT value FROM app_preferences WHERE key='codex_speaker_awareness_enabled'")["value"] == "1"


def test_candidate_template_migration_backfills_existing_unopened_clips(tmp_path):
    source_migrations = Path(__file__).parents[1] / "app" / "migrations"
    legacy_migrations = tmp_path / "migrations"
    legacy_migrations.mkdir()
    for migration in source_migrations.glob("[0-9][0-9][0-9][0-9]_*.sql"):
        if int(migration.name.split("_", 1)[0]) <= 11:
            shutil.copy2(migration, legacy_migrations / migration.name)
    db = Database(tmp_path / "legacy.sqlite", migrations_dir=legacy_migrations)
    assert db.migrate()[-1] == 11
    db.execute(
        """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height)
        VALUES ('source-legacy','C:/legacy.mp4','legacy.mp4','.mp4',10,'legacy-hash',60000,1920,1080)"""
    )
    db.execute(
        """INSERT INTO clip_candidates(
        id,source_id,profile_id,start_ms,end_ms,original_start_ms,original_end_ms,title,transcript_excerpt,
        overall_score,hook_score,clarity_score,payoff_score,context_score,relevance_score,rationale)
        VALUES ('clip-legacy','source-legacy','profile-comedy',0,30000,0,30000,'Legacy','Words',70,70,70,70,70,70,'rules')"""
    )
    shutil.copy2(source_migrations / "0012_candidate_template_assignment.sql", legacy_migrations / "0012_candidate_template_assignment.sql")
    assert db.migrate() == [12]

    candidate = db.query_one("SELECT template_id,template_snapshot_json FROM clip_candidates WHERE id='clip-legacy'")
    snapshot = json.loads(candidate["template_snapshot_json"])
    assert candidate["template_id"] == "template-comic-clean-pop"
    assert snapshot["id"] == "template-comic-clean-pop"
    assert snapshot["name"] == "Comedy — Clean Pop"
    assert snapshot["config"]["captions"]["animation"] == "pop"


def test_review_upgrade_keeps_old_names_and_picks_without_inventing_chat_membership(tmp_path):
    migrations = Path(__file__).parents[1] / "app" / "migrations"
    legacy = tmp_path / "before-review"
    legacy.mkdir()
    for migration in migrations.glob("*.sql"):
        if int(migration.name.split("_", 1)[0]) <= 31:
            shutil.copy2(migration, legacy / migration.name)
    path = tmp_path / "picks.sqlite"
    db = Database(path, legacy)
    db.migrate()
    db.execute("""INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height)
        VALUES ('episode','C:/episode.mp4','episode.mp4','.mp4',10,'hash',60000,1920,1080)""")
    for index, reason in enumerate(["The comeback is worth the wait.", "Deterministic rule score: 80",
                                    "Created from project transcript. Deterministic rule score: 90"]):
        db.execute("""INSERT INTO clip_candidates(
            id,source_id,profile_id,start_ms,end_ms,original_start_ms,original_end_ms,title,transcript_excerpt,
            overall_score,hook_score,clarity_score,payoff_score,context_score,relevance_score,rationale)
            VALUES (?,'episode','profile-comedy',0,30000,0,30000,'Original','Words',70,70,70,70,70,70,?)""",
            (f"clip-{index}", reason))
    assert Database(path).migrate() == [32, 33, 34]
    cards = db.query_all("SELECT * FROM clip_candidates ORDER BY id")
    assert all(card["title"] == "Original" and card["keep_title"] and card["request_id"] is None for card in cards)
    assert [card["keep_rationale"] for card in cards] == [1, 0, 0]
    assert cards[0]["rationale"] == "The comeback is worth the wait."
