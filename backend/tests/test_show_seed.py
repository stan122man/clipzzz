from __future__ import annotations

import json

from backend.app.db import Database
from backend.app.services.show_seed import ensure_starter_shows, ensure_episode_folder_shows


def test_public_setup_has_no_prefilled_library_or_styles(tmp_path):
    db = Database(tmp_path / "empty.sqlite")
    db.migrate()
    ensure_starter_shows(db)
    ensure_starter_shows(db)
    for table in ("page_profiles", "clip_templates", "clip_template_revisions", "spelling_dictionary",
                  "clip_candidates", "sources", "exports", "agent_chat_messages"):
        assert db.query_one(f"SELECT count(*) AS n FROM {table}")["n"] == 0


def test_new_folders_cannot_replace_human_designs(tmp_path):
    db = Database(tmp_path / "library.sqlite")
    db.migrate()
    library = tmp_path / "library"
    (library / "Weekend").mkdir(parents=True)
    ensure_starter_shows(db, library)
    row = db.query_one("SELECT * FROM clip_templates")
    config = json.loads(row["config_json"])
    config["captions"]["font_size"] = 88
    db.execute("UPDATE clip_templates SET config_json=? WHERE id=?", (json.dumps(config), row["id"]))
    (library / "New Show").mkdir()
    ensure_starter_shows(db, library)
    ensure_starter_shows(db, library)
    assert db.query_one("SELECT count(*) AS n FROM page_profiles")["n"] == 2
    after = db.query_one("SELECT config_json FROM clip_templates WHERE id=?", (row["id"],))
    assert json.loads(after["config_json"]) == config


def test_existing_profile_links_to_its_folder_without_duplication(tmp_path):
    from backend.app.services.podcast_style import PROFILE_ID, ensure_podcast_show
    db = Database(tmp_path / "link.sqlite")
    db.migrate()
    ensure_podcast_show(db)
    folder = tmp_path / "library" / "podcast"
    folder.mkdir(parents=True)
    ensure_starter_shows(db, folder.parent)
    assert db.query_one("SELECT count(*) AS n FROM page_profiles")["n"] == 1
    profile = db.query_one("SELECT * FROM page_profiles WHERE id=?", (PROFILE_ID,))
    assert json.loads(profile["config_json"])["episode_library_folder"] == str(folder.resolve())


def test_episode_library_folders_create_durable_shows_and_templates(tmp_path):
    db = Database(tmp_path / "folder-shows.sqlite")
    db.migrate()
    library = tmp_path / "episodes"
    (library / "travel").mkdir(parents=True)

    created = ensure_episode_folder_shows(db, library)
    assert created == ["show-folder-travel"]
    assert ensure_episode_folder_shows(db, library) == []

    profile = db.query_one("SELECT * FROM page_profiles WHERE id='show-folder-travel'")
    assert profile is not None
    assert profile["name"] == "Travel"
    assert profile["slug"] == "travel"
    assert profile["default_template_id"] == "template-folder-travel-default"
    config = json.loads(profile["config_json"])
    assert config["episode_library_folder"] == str((library / "travel").resolve())
    assert config["known_names"] == ["Travel"]

    template = db.query_one("SELECT * FROM clip_templates WHERE id='template-folder-travel-default'")
    assert template is not None
    assert template["name"] == "Travel — Default 9:16"
    assert json.loads(template["config_json"])["layout"]["mode"] == "center"
    assert db.query_one(
        "SELECT COUNT(*) AS count FROM clip_template_revisions WHERE template_id='template-folder-travel-default'"
    )["count"] == 1


def test_profile_presets_work_after_empty_setup(tmp_path):
    from backend.app.services.templates import TemplateService
    db = Database(tmp_path / "presets.sqlite")
    db.migrate()
    ensure_starter_shows(db)
    service = TemplateService(db)
    presets = service.list_profile_presets()
    assert len(presets) == 7
    for number, preset in enumerate(presets):
        profile = service.create_profile_from_preset(f"Example {number}", preset["id"])
        assert service.get(profile["default_template_id"])["profile_id"] == profile["id"]
        assert not json.loads(profile["config_json"]).get("known_names")
    db.close()
