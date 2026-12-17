from __future__ import annotations

import json

import pytest

from backend.app.db import Database
from backend.app.services.template_backups import (
    BACKUP_SCHEMA,
    BACKUP_SUFFIX,
    BACKUP_VERSION,
    TemplateBackupError,
    TemplateBackupService,
)
from backend.app.services.templates import TemplateService


def services(tmp_path):
    db = Database(tmp_path / "backups.sqlite")
    db.migrate()
    templates = TemplateService(db)
    backups = TemplateBackupService(db, templates, tmp_path / "managed-backups")
    return db, templates, backups


def test_template_backup_and_restore_preserve_validated_current_state_and_full_history(tmp_path):
    db, templates, backups = services(tmp_path)
    template_id = "template-comic-clean-pop"
    template = templates.get(template_id)
    first_edit = json.loads(json.dumps(template["config"]))
    first_edit["captions"]["font_family"] = "Impact"
    templates.update(template_id, template["name"], first_edit, actor="human_ui", reason="Picked Impact")
    second_edit = json.loads(json.dumps(first_edit))
    second_edit["captions"]["animation"] = "fade"
    second_edit["output"]["format"] = "portrait_4_5"
    templates.update(template_id, template["name"], second_edit, actor="agent", reason="Agent changed animation and format")
    source_history = list(reversed(templates.list_revisions(template_id)))
    protected_counts = {
        table: db.query_one(f"SELECT COUNT(*) AS count FROM {table}")["count"]
        for table in ("clip_candidates", "edit_timelines", "timeline_revisions", "review_decisions", "exports", "processing_jobs")
    }

    result = backups.backup(template_id)
    descriptor = result["backup"]
    assert descriptor["valid"] is True
    assert descriptor["revision_count"] == 4
    assert descriptor["summary"] == {
        "font": "Impact", "animation": "fade", "format": "portrait_4_5", "layout": "center", "quality": 19,
    }
    path = backups.root / descriptor["file_name"]
    assert path.is_file() and path.parent == backups.root
    assert not list(backups.root.glob("*.partial"))
    package = json.loads(path.read_text(encoding="utf-8"))
    assert package["schema"] == BACKUP_SCHEMA and package["version"] == BACKUP_VERSION
    assert [item["revision"] for item in package["history"]] == [1, 2, 3, 4]
    assert [item["actor"] for item in package["history"]] == [item["actor"] for item in source_history]
    assert package["history"][-1]["config"] == package["template"]["config"]
    serialized = json.dumps(package)
    assert "original_path" not in serialized and "clip_candidates" not in serialized and "source media" not in serialized
    assert backups.list()[0]["file_name"] == descriptor["file_name"]
    assert {
        table: db.query_one(f"SELECT COUNT(*) AS count FROM {table}")["count"]
        for table in protected_counts
    } == protected_counts

    stories_default = db.query_one("SELECT default_template_id FROM page_profiles WHERE id='profile-stories'")["default_template_id"]
    stories_templates_before = len(templates.list("profile-stories"))
    restored = backups.restore(descriptor["file_name"], "profile-stories")
    assert restored["restored"] is True and restored["matched_existing"] is False
    assert restored["revision_count"] == 4
    imported = restored["template"]
    assert imported["profile_id"] == "profile-stories"
    assert imported["id"] != template_id
    assert imported["name"] == template["name"]
    assert imported["config"] == templates.get(template_id)["config"]
    imported_history = list(reversed(templates.list_revisions(imported["id"])))
    assert [(item["revision"], item["actor"], item["reason"]) for item in imported_history] == [
        (item["revision"], item["actor"], item["reason"]) for item in source_history
    ]
    assert db.query_one("SELECT default_template_id FROM page_profiles WHERE id='profile-stories'")["default_template_id"] == stories_default
    assert len(templates.list("profile-stories")) == stories_templates_before + 1
    assert {
        table: db.query_one(f"SELECT COUNT(*) AS count FROM {table}")["count"]
        for table in protected_counts
    } == protected_counts

    repeated = backups.restore(descriptor["file_name"], "profile-stories")
    assert repeated["restored"] is False and repeated["matched_existing"] is True
    assert repeated["template"]["id"] == imported["id"]
    assert len(templates.list("profile-stories")) == stories_templates_before + 1


def test_backup_restore_can_explicitly_make_an_exact_match_default_without_duplication(tmp_path):
    db, templates, backups = services(tmp_path)
    backup = backups.backup("template-comic-clean-pop")["backup"]
    restored = backups.restore(backup["file_name"], "profile-stories", make_default=True)
    assert restored["restored"] is True
    assert restored["made_default"] is True
    assert db.query_one("SELECT default_template_id FROM page_profiles WHERE id='profile-stories'")["default_template_id"] == restored["template"]["id"]

    repeated = backups.restore(backup["file_name"], "profile-stories", make_default=True)
    assert repeated["matched_existing"] is True
    assert repeated["template"]["id"] == restored["template"]["id"]


def test_archived_template_can_be_backed_up_and_restores_as_active(tmp_path):
    _db, templates, backups = services(tmp_path)
    archived = templates.archive(templates.duplicate("template-comic-clean-pop", "Archived Look")["id"])
    backup = backups.backup(archived["id"])["backup"]
    assert backup["archived_source"] is True
    restored = backups.restore(backup["file_name"], "profile-stories")
    assert restored["template"]["archived"] is False
    assert restored["template"]["name"] == "Archived Look"


def test_corrupt_traversal_and_semantically_inconsistent_backups_are_refused(tmp_path):
    _db, _templates, backups = services(tmp_path)
    backups.root.mkdir(parents=True)
    corrupt = backups.root / f"corrupt{BACKUP_SUFFIX}"
    corrupt.write_text("not json", encoding="utf-8")
    listed = backups.list()
    assert listed[0]["valid"] is False
    assert "valid UTF-8 JSON" in listed[0]["error"]
    with pytest.raises(TemplateBackupError, match="valid UTF-8 JSON"):
        backups.restore(corrupt.name, "profile-stories")
    with pytest.raises(TemplateBackupError, match="file name is invalid"):
        backups.restore(f"..\\outside{BACKUP_SUFFIX}", "profile-stories")

    valid = backups.backup("template-comic-clean-pop")["backup"]
    path = backups.root / valid["file_name"]
    package = json.loads(path.read_text(encoding="utf-8"))
    package["history"][0]["revision"] = 2
    broken_history = backups.root / f"broken-history{BACKUP_SUFFIX}"
    broken_history.write_text(json.dumps(package), encoding="utf-8")
    with pytest.raises(TemplateBackupError, match="sequential from 1"):
        backups.restore(broken_history.name, "profile-stories")

    package = json.loads(path.read_text(encoding="utf-8"))
    package["template"]["config"]["export"]["folder_template"] = "../outside"
    unsafe = backups.root / f"unsafe{BACKUP_SUFFIX}"
    unsafe.write_text(json.dumps(package), encoding="utf-8")
    with pytest.raises(TemplateBackupError, match="backup template is invalid"):
        backups.restore(unsafe.name, "profile-stories")
