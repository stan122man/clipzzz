from __future__ import annotations

import json

import pytest

from backend.app.db import Database
from backend.app.services.templates import TemplateError, TemplateService, validate_template_config


def template_config(animation: str = "highlight") -> dict:
    return {
        "output": {"format": "portrait_9_16", "fps": 30},
        "captions": {
            "font_family": "Impact",
            "font_size": 72,
            "primary_color": "#FFFFFF",
            "highlight_color": "#FFD84A",
            "outline_color": "#101010",
            "outline_width": 6,
            "vertical_position": 74,
            "max_words_per_card": 5,
            "animation": animation,
            "animation_duration_ms": 120,
            "animation_intensity": 1.1,
        },
        "layout": {"mode": "center", "x": 0.5, "y": 0.5, "zoom": 1},
        "export": {"quality_crf": 19},
    }


def test_template_crud_and_default_selection(tmp_path):
    db = Database(tmp_path / "templates.sqlite")
    db.migrate()
    service = TemplateService(db)
    created = service.create("profile-comedy", "My bold template", template_config(), make_default=True)
    assert created["config"]["captions"]["font_family"] == "Impact"
    assert created["config"]["output"] == {"format": "portrait_9_16", "width": 1080, "height": 1920, "fps": 30}
    profile = db.query_one("SELECT default_template_id FROM page_profiles WHERE id='profile-comedy'")
    assert profile and profile["default_template_id"] == created["id"]

    updated = service.update(created["id"], "My fade template", template_config("fade"))
    assert updated["name"] == "My fade template"
    assert updated["config"]["captions"]["animation"] == "fade"
    assert any(item["id"] == created["id"] for item in service.list("profile-comedy"))
    revisions = service.list_revisions(created["id"])
    assert [item["revision"] for item in revisions] == [2, 1]
    assert revisions[0]["is_current"] is True
    assert revisions[0]["changes"] == ["Template name", "Caption styling"]
    assert revisions[1]["changes"] == ["Initial version"]

    service.update(created["id"], "My fade template", template_config("fade"))
    assert [item["revision"] for item in service.list_revisions(created["id"])] == [2, 1]

    candidate_count = len(db.query_all("SELECT id FROM clip_candidates"))
    timeline_count = len(db.query_all("SELECT id FROM edit_timelines"))
    restored = service.restore(created["id"], 1)
    assert restored["restored"] is True
    assert restored["source_revision"] == 1
    assert restored["created_revision"] == 3
    assert restored["template"]["name"] == "My bold template"
    assert restored["template"]["config"]["captions"]["animation"] == "highlight"
    assert [item["revision"] for item in service.list_revisions(created["id"])] == [3, 2, 1]
    assert len(db.query_all("SELECT id FROM clip_candidates")) == candidate_count
    assert len(db.query_all("SELECT id FROM edit_timelines")) == timeline_count

    no_op = service.restore(created["id"], 3)
    assert no_op["restored"] is False
    assert no_op["created_revision"] == 3


def test_template_validation_rejects_unrenderable_values(tmp_path):
    db = Database(tmp_path / "templates.sqlite")
    db.migrate()
    service = TemplateService(db)
    config = template_config("explode")
    with pytest.raises(TemplateError, match="caption animation"):
        service.create("profile-comedy", "Unsafe", config)
    config = template_config()
    config["captions"]["font_family"] = "Arial,Default"
    with pytest.raises(TemplateError, match="style separators"):
        service.create("profile-comedy", "Broken ASS font", config)


def test_template_normalizes_supported_social_formats(tmp_path):
    db = Database(tmp_path / "templates.sqlite")
    db.migrate()
    service = TemplateService(db)
    config = template_config()
    config["output"] = {"format": "portrait_4_5", "fps": 25, "width": 999, "height": 999}
    created = service.create("profile-comedy", "Four by five", config)
    assert created["config"]["output"] == {"format": "portrait_4_5", "width": 1080, "height": 1350, "fps": 25}


@pytest.mark.parametrize(
    ("legacy_format", "width", "height", "expected"),
    [
        ("source", None, None, "landscape_16_9"),
        ("original", 1080, 1920, "portrait_9_16"),
        ("source", 1080, 1350, "portrait_4_5"),
    ],
)
def test_template_accepts_legacy_original_source_formats(tmp_path, legacy_format, width, height, expected):
    db = Database(tmp_path / f"legacy-{legacy_format}-{expected}.sqlite")
    db.migrate()
    service = TemplateService(db)
    config = template_config()
    config["output"] = {"format": legacy_format, "fps": 30}
    if width and height:
        config["output"].update({"width": width, "height": height})

    created = service.create("profile-comedy", "Legacy editor save", config)

    assert created["config"]["output"]["format"] == expected


@pytest.mark.parametrize("layout", ["three", "four"])
def test_templates_support_all_opus_grid_layouts(tmp_path, layout):
    db = Database(tmp_path / f"{layout}.sqlite")
    db.migrate()
    service = TemplateService(db)
    config = template_config()
    config["layout"]["mode"] = layout

    created = service.create("profile-comedy", f"{layout.title()} cameras", config)

    assert created["config"]["layout"]["mode"] == layout


def test_template_validates_safe_export_patterns(tmp_path):
    db = Database(tmp_path / "paths.sqlite")
    db.migrate()
    service = TemplateService(db)
    config = template_config()
    config["export"] = {"quality_crf": 18, "folder_template": "ready/{profile}/{source}", "filename_template": "{candidate}-{candidate_id}"}
    created = service.create("profile-comedy", "Named exports", config)
    assert created["config"]["export"] == {
        "quality_crf": 18,
        "folder_template": "ready/{profile}/{source}",
        "filename_template": "{candidate}-{candidate_id}.mp4",
    }

    config["export"]["folder_template"] = "../outside/{source}"
    with pytest.raises(TemplateError, match="relative folder"):
        service.create("profile-comedy", "Unsafe folder", config)
    config["export"]["folder_template"] = "{profile}/{unknown}"
    with pytest.raises(TemplateError, match="unsupported placeholder"):
        service.create("profile-comedy", "Unknown placeholder", config)


def test_template_reads_always_expose_the_complete_export_contract(tmp_path):
    db = Database(tmp_path / "canonical-reads.sqlite")
    db.migrate()
    service = TemplateService(db)
    raw = json.loads(db.query_one(
        "SELECT config_json FROM clip_templates WHERE id='template-comic-clean-pop'"
    )["config_json"])
    raw["export"] = {"quality_crf": 19}
    db.execute(
        "UPDATE clip_templates SET config_json=? WHERE id='template-comic-clean-pop'",
        (json.dumps(raw),),
    )

    export = service.get("template-comic-clean-pop")["config"]["export"]
    assert export == {
        "quality_crf": 19,
        "folder_template": "{profile}/{source}",
        "filename_template": "{candidate}.mp4",
    }


def test_profile_and_template_duplication_are_independent(tmp_path):
    db = Database(tmp_path / "templates.sqlite")
    db.migrate()
    service = TemplateService(db)
    duplicate = service.duplicate("template-comic-clean-pop", "Comedy Alt", make_default=True)
    assert duplicate["id"] != "template-comic-clean-pop"
    assert duplicate["name"] == "Comedy Alt"
    assert db.query_one("SELECT default_template_id FROM page_profiles WHERE id='profile-comedy'")["default_template_id"] == duplicate["id"]

    profile = service.create_profile("Debate", "profile-comedy")
    assert profile["name"] == "Debate"
    assert profile["id"] != "profile-comedy"
    copied_template = service.get(profile["default_template_id"])
    assert copied_template["profile_id"] == profile["id"]
    copied_corrections = db.query_all(
        "SELECT incorrect,replacement,use_count FROM spelling_dictionary WHERE profile_id=? ORDER BY incorrect",
        (profile["id"],),
    )
    assert {item["replacement"] for item in copied_corrections} == {"Jamie Winter", "Alex Rivers", "Casey Taylor", "Open Mic"}
    assert {item["use_count"] for item in copied_corrections} == {0}
    copied_template["config"]["captions"]["font_family"] = "Georgia"
    service.update(copied_template["id"], copied_template["name"], copied_template["config"])
    original = service.get(duplicate["id"])
    assert original["config"]["captions"]["font_family"] == "Arial Black"


def test_template_can_be_copied_to_another_profile_without_linking_edits(tmp_path):
    db = Database(tmp_path / "cross-page.sqlite")
    db.migrate()
    service = TemplateService(db)
    original_default = db.query_one("SELECT default_template_id FROM page_profiles WHERE id='profile-comedy'")["default_template_id"]

    copied = service.copy_to_profile("template-stories-gold-fade", "profile-comedy", "Gold Story", make_default=False)
    assert copied["profile_id"] == "profile-comedy"
    assert copied["name"] == "Gold Story"
    assert copied["config"]["captions"]["font_family"] == "Georgia"
    assert copied["config"]["export"]["folder_template"] == "{profile}/{source}"
    assert db.query_one("SELECT default_template_id FROM page_profiles WHERE id='profile-comedy'")["default_template_id"] == original_default

    copied["config"]["captions"]["highlight_color"] = "#00FF00"
    service.update(copied["id"], copied["name"], copied["config"])
    assert service.get("template-stories-gold-fade")["config"]["captions"]["highlight_color"] == "#D7B45A"

    with pytest.raises(TemplateError, match="target profile not found"):
        service.copy_to_profile("template-stories-gold-fade", "missing-profile")


def test_repeated_template_duplicates_get_clear_unique_names_and_keep_the_default(tmp_path):
    db = Database(tmp_path / "duplicate-names.sqlite")
    db.migrate()
    service = TemplateService(db)
    original_default = db.query_one(
        "SELECT default_template_id FROM page_profiles WHERE id='profile-comedy'"
    )["default_template_id"]

    first = service.duplicate("template-comic-clean-pop")
    second = service.duplicate("template-comic-clean-pop")
    third = service.duplicate(second["id"])

    assert [first["name"], second["name"], third["name"]] == [
        "Comedy — Clean Pop — Copy",
        "Comedy — Clean Pop — Copy 2",
        "Comedy — Clean Pop — Copy 3",
    ]
    assert len({first["id"], second["id"], third["id"]}) == 3
    assert first["config"] == service.get("template-comic-clean-pop")["config"]
    assert db.query_one(
        "SELECT default_template_id FROM page_profiles WHERE id='profile-comedy'"
    )["default_template_id"] == original_default


def test_template_archiving_is_non_destructive_and_protects_the_default(tmp_path):
    db = Database(tmp_path / "template-archive.sqlite")
    db.migrate()
    service = TemplateService(db)
    alternate = service.duplicate("template-comic-clean-pop", "Old experiment")
    history_before = service.list_revisions(alternate["id"])

    with pytest.raises(TemplateError, match="default template cannot be archived"):
        service.archive("template-comic-clean-pop")

    archived = service.archive(alternate["id"])
    assert archived["archived"] is True
    assert archived["archived_at"]
    assert alternate["id"] not in {item["id"] for item in service.list("profile-comedy")}
    all_templates = service.list("profile-comedy", include_archived=True)
    assert next(item for item in all_templates if item["id"] == alternate["id"])["archived"] is True
    with pytest.raises(TemplateError, match="clip template not found"):
        service.get(alternate["id"])
    assert service.get(alternate["id"], include_archived=True)["name"] == "Old experiment"
    with pytest.raises(TemplateError, match="clip template not found"):
        service.update(alternate["id"], "Cannot edit", alternate["config"])
    assert service.list_revisions(alternate["id"]) == history_before
    assert db.query_one(
        "SELECT default_template_id FROM page_profiles WHERE id='profile-comedy'"
    )["default_template_id"] == "template-comic-clean-pop"

    restored = service.unarchive(alternate["id"])
    assert restored["archived"] is False
    assert restored["archived_at"] is None
    assert alternate["id"] in {item["id"] for item in service.list("profile-comedy")}
    assert service.list_revisions(alternate["id"]) == history_before


def test_page_rules_are_validated_without_rewriting_existing_work(tmp_path):
    db = Database(tmp_path / "profile-rules.sqlite")
    db.migrate()
    service = TemplateService(db)
    before_candidate_count = len(db.query_all("SELECT id FROM clip_candidates"))
    before_timeline_count = len(db.query_all("SELECT id FROM edit_timelines"))
    profile = db.query_one("SELECT * FROM page_profiles WHERE id='profile-comedy'")
    config = json.loads(profile["config_json"])
    config["known_names"].append("New Guest")
    config["preferred_duration"] = {"min_seconds": 30, "target_seconds": 70, "max_seconds": 160}
    config["ranking"]["instructions"] = "Prefer complete stories with a clear payoff."
    config["ranking"]["weights"] = {"hook": 0.2, "clarity": 0.2, "payoff": 0.3, "context": 0.1, "relevance": 0.2}
    config["default_layout"] = {"mode": "background", "x": 0.45, "y": 0.5, "zoom": 1.2}
    config["timing"] = {"setup_padding_ms": 1200, "ending_padding_ms": 2000, "preserve_reaction": True}

    updated = service.update_profile_config("profile-comedy", config)
    saved = json.loads(updated["config_json"])
    assert saved["preferred_duration"]["target_seconds"] == 70
    assert saved["ranking"]["weights"]["payoff"] == 0.3
    assert saved["default_layout"]["mode"] == "background"
    assert len(db.query_all("SELECT id FROM clip_candidates")) == before_candidate_count
    assert len(db.query_all("SELECT id FROM edit_timelines")) == before_timeline_count

    config["ranking"]["weights"]["hook"] = 0.5
    with pytest.raises(TemplateError, match="total 1.0"):
        service.update_profile_config("profile-comedy", config)
    config["ranking"]["weights"]["hook"] = 0.2
    config["preferred_duration"] = {"min_seconds": 90, "target_seconds": 70, "max_seconds": 60}
    with pytest.raises(TemplateError, match="minimum.*target.*maximum"):
        service.update_profile_config("profile-comedy", config)


def test_planned_profile_presets_create_independent_page_and_template(tmp_path):
    db = Database(tmp_path / "presets.sqlite")
    db.migrate()
    service = TemplateService(db)

    presets = service.list_profile_presets()
    assert [item["id"] for item in presets] == ["comedy", "stories-gold-story", "debate", "field-notes", "deep-dive", "stand-up-comedy", "podcast-clips"]
    assert all("config" not in item and "template" not in item for item in presets)
    assert presets[0]["summary"] == {"font": "Arial Black", "animation": "pop", "format": "portrait_9_16", "layout": "center", "quality": 19, "font_size": 74.0, "primary_color": "#FFFFFF", "highlight_color": "#FFE14A", "outline_color": "#111111", "uppercase": False, "vertical_position": 76.0}
    assert presets[1]["summary"] == {"font": "Georgia", "animation": "fade", "format": "portrait_9_16", "layout": "center", "quality": 19, "font_size": 70.0, "primary_color": "#FFF7DD", "highlight_color": "#D7B45A", "outline_color": "#17120A", "uppercase": False, "vertical_position": 76.0}

    comic_profile = service.create_profile_from_preset("My Comedy Page", "comedy")
    comic_template = service.get(comic_profile["default_template_id"])
    assert comic_template["name"] == "Comedy — Clean Pop"
    assert comic_template["id"] != "template-comic-clean-pop"
    assert comic_template["config"] == validate_template_config(service.get("template-comic-clean-pop")["config"])
    assert db.query_one(
        "SELECT COUNT(*) AS count FROM spelling_dictionary WHERE profile_id=?", (comic_profile["id"],)
    )["count"] == 4

    profile = service.create_profile_from_preset("My Field Page", "field-notes")
    config = json.loads(profile["config_json"])
    assert config["known_names"] == []
    assert config["preferred_duration"]["target_seconds"] == 75
    template = service.get(profile["default_template_id"])
    assert template["profile_id"] == profile["id"]
    assert template["config"]["output"]["format"] == "portrait_9_16"
    assert template["config"]["layout"]["mode"] == "center"
    assert template["config"]["captions"]["font_family"] == "Arial Black"
    assert template["config"]["captions"]["highlight_color"] == "#8ED957"
    assert template["config"]["captions"]["animation"] == "highlight"
    assert template["config"]["captions"]["uppercase"] is True

    with pytest.raises(TemplateError, match="preset not found"):
        service.create_profile_from_preset("Unknown", "not-a-preset")


def test_expected_template_state_is_checked_inside_the_history_transaction(tmp_path):
    db = Database(tmp_path / "template-compare-and-set.sqlite")
    db.migrate()
    service = TemplateService(db)
    template_id = "template-comic-clean-pop"
    reviewed = service.get(template_id)
    changed = json.loads(json.dumps(reviewed["config"]))
    changed["captions"]["font_size"] += 1
    service.update(template_id, reviewed["name"], changed)
    revision_count = len(service.list_revisions(template_id))

    proposed = json.loads(json.dumps(reviewed["config"]))
    proposed["captions"]["font_family"] = "Impact"
    with pytest.raises(TemplateError, match="changed after preview"):
        service.update(
            template_id,
            reviewed["name"],
            proposed,
            actor="agent",
            expected_name=reviewed["name"],
            expected_config=reviewed["config"],
        )
    assert len(service.list_revisions(template_id)) == revision_count
    assert service.get(template_id)["config"]["captions"]["font_size"] == changed["captions"]["font_size"]


def test_ai_clipping_max_length_and_optional_instructions():
    from backend.app.services.codex_agent import _compose_brand_style_rubric
    from backend.app.services.templates import validate_profile_config

    base = {
        "schema_version": 1,
        "preferred_duration": {"min_seconds": 20, "target_seconds": 55, "max_seconds": 120},
        "ranking": {"instructions": "", "weights": {"hook": 0.25, "clarity": 0.2, "payoff": 0.25, "context": 0.1, "relevance": 0.2}},
        "default_layout": {"mode": "center_crop", "x": 0.5, "y": 0.5, "zoom": 1},
        "timing": {"setup_padding_ms": 800, "ending_padding_ms": 1400, "preserve_reaction": True},
        "max_clip_seconds": None,
        "ai_instructions": "",
    }
    validated = validate_profile_config(base)
    assert validated["max_clip_seconds"] is None
    assert validate_profile_config({**base, "speaker_chunks": False})["speaker_chunks"] is False
    assert validate_profile_config({**base, "speaker_chunks": True})["speaker_chunks"] is True
    with pytest.raises(TemplateError, match="speaker_chunks"):
        validate_profile_config({**base, "speaker_chunks": "false"})
    assert validated["ai_instructions"] == ""
    assert validated["ranking"]["instructions"]
    auto_rubric = _compose_brand_style_rubric(validated)
    assert "viral, funny, exciting" in auto_rubric
    assert "Maximum clip length" not in auto_rubric

    custom = validate_profile_config({
        **base,
        "max_clip_seconds": 60,
        "ai_instructions": "Don't clip sponsor reads; aim for punchy 30-second highlights.",
    })
    assert custom["max_clip_seconds"] == 60
    assert custom["ai_instructions"] == "Don't clip sponsor reads; aim for punchy 30-second highlights."
    custom_rubric = _compose_brand_style_rubric(custom)
    assert "60 seconds" in custom_rubric
    assert "naturally short" in custom_rubric
    assert "Don't clip sponsor reads" in custom_rubric

    with pytest.raises(TemplateError, match="max_clip_seconds"):
        validate_profile_config({**base, "max_clip_seconds": 5})


def test_custom_template_export_output_dir_validation_and_resolution(tmp_path):
    from backend.app.config import AppConfig
    from backend.app.services.exports import ExportService

    custom_dir = (tmp_path / "My Custom Exports").resolve()
    cfg = validate_template_config({
        "output": {"format": "portrait_9_16", "fps": 30},
        "captions": {"font_family": "Arial Black", "animation": "highlight"},
        "layout": {"mode": "center"},
        "export": {
            "quality_crf": 19,
            "folder_template": "{profile}/{source}",
            "filename_template": "{candidate}.mp4",
            "output_dir": str(custom_dir),
        },
    })
    assert cfg["export"]["output_dir"] == str(custom_dir)

    default_cfg = validate_template_config({
        "output": {"format": "portrait_9_16", "fps": 30},
        "captions": {"font_family": "Arial Black", "animation": "highlight"},
        "layout": {"mode": "center"},
        "export": {"quality_crf": 19, "folder_template": "{profile}/{source}", "filename_template": "{candidate}.mp4", "output_dir": "   "},
    })
    assert "output_dir" not in default_cfg["export"]

    with pytest.raises(TemplateError, match="full folder path"):
        validate_template_config({
            "output": {"format": "portrait_9_16", "fps": 30},
            "captions": {"font_family": "Arial Black"},
            "layout": {"mode": "center"},
            "export": {"output_dir": "relative/folder"},
        })

    db = Database(tmp_path / "export-dir.sqlite")
    db.migrate()
    app_cfg = AppConfig(
        data_dir=tmp_path,
        database_path=tmp_path / "export-dir.sqlite",
        cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "default-outputs",
        frontend_dist=tmp_path / "dist",
    )
    exports = ExportService(db, app_cfg)
    reserved = exports.reserve_output_path(
        candidate={"id": "clip-1", "title": "Best Moment"},
        source={"filename": "Episode 01.mp4", "original_path": str(tmp_path / "Episode 01.mp4")},
        profile={"slug": "my-show"},
        export_defaults={"folderTemplate": "{profile}/{source}", "filenameTemplate": "{candidate}.mp4", "outputDir": str(custom_dir)},
    )
    assert custom_dir in reserved.parents
    assert reserved.name == "Best Moment.mp4"


def test_brand_logo_upload_validation_and_ffmpeg_overlay(tmp_path):
    from pathlib import Path
    from fastapi.testclient import TestClient
    from backend.app.config import AppConfig
    from backend.app.domain import validate_timeline
    from backend.app.main import create_app
    from backend.app.services.exports import build_export_command

    app_cfg = AppConfig(
        data_dir=tmp_path,
        database_path=tmp_path / "logo-test.sqlite",
        cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "outputs",
        frontend_dist=tmp_path / "dist",
    )
    png_bytes = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
    with TestClient(create_app(app_cfg)) as client:
        bad = client.post("/api/brand-logos/upload?filename=bad.exe", content=b"nope")
        assert bad.status_code == 400
        res = client.post("/api/brand-logos/upload?filename=my-brand.png", content=png_bytes)
        assert res.status_code == 200
        uploaded = res.json()["logo"]
        assert uploaded["url"].startswith("/api/brand-logos/")
        assert Path(uploaded["asset"]).is_file()
        served = client.get(uploaded["url"])
        assert served.status_code == 200
        assert served.content == png_bytes

    tpl_cfg = validate_template_config({
        "output": {"format": "portrait_9_16", "fps": 30},
        "captions": {"font_family": "Arial Black", "animation": "highlight"},
        "layout": {"mode": "center"},
        "export": {"quality_crf": 19, "folder_template": "{profile}/{source}", "filename_template": "{candidate}.mp4"},
        "logo": {**uploaded, "x": 80, "y": 15, "width": 20, "opacity": 0.85, "enabled": True},
    })
    assert tpl_cfg["logo"]["x"] == 80
    assert tpl_cfg["logo"]["opacity"] == 0.85

    timeline = validate_timeline({
        "clip_start": 0.0,
        "clip_end": 10.0,
        "layout": "center",
        "crop": {"x": 0.5, "y": 0.5, "zoom": 1.0},
        "crop_keyframes": [],
        "volume": 1.0,
        "cuts": [],
        "output": {"format": "portrait_9_16", "width": 1080, "height": 1920, "fps": 30},
        "export": {"quality": 19, "folderTemplate": "{profile}/{source}", "filenameTemplate": "{candidate}.mp4"},
        "captions": {"words": [], "style": {"fontFamily": "Arial Black", "fontSize": 64}},
        "keep_pauses": True,
        "brand_logo": tpl_cfg["logo"],
    }, 60.0)
    assert timeline["brand_logo"]["asset"] == uploaded["asset"]

    source_file = tmp_path / "src.mp4"
    source_file.write_bytes(b"fake")
    ass_file = tmp_path / "captions.ass"
    ass_file.write_text("", encoding="utf-8")
    cmd = build_export_command(
        ffmpeg_path="ffmpeg",
        source_path=source_file,
        timeline=timeline,
        ass_path=ass_file,
        output_path=tmp_path / "out.mp4",
    )
    assert uploaded["asset"] in cmd
    fc = cmd[cmd.index("-filter_complex") + 1]
    assert "[1:v]scale=216:-2,format=rgba,colorchannelmixer=aa=0.850[brandlogo]" in fc
    assert "overlay=x=round(W*0.800000-w/2):y=round(H*0.150000-h/2)[vbrandlogo]" in fc


def test_show_language_translation_and_whisper_model_selection():
    from backend.app.services.templates import validate_profile_config
    from backend.app.services.transcription import caption_style_prompt, select_whisper_model_for_language

    base = {
        "schema_version": 1,
        "preferred_duration": {"min_seconds": 20, "target_seconds": 55, "max_seconds": 120},
        "ranking": {"instructions": "Find great clips.", "weights": {"hook": 0.25, "clarity": 0.2, "payoff": 0.25, "context": 0.1, "relevance": 0.2}},
        "default_layout": {"mode": "center_crop", "x": 0.5, "y": 0.5, "zoom": 1},
        "timing": {"setup_padding_ms": 800, "ending_padding_ms": 1400, "preserve_reaction": True},
    }
    es = validate_profile_config({**base, "language": "es", "translate_to_english": True})
    assert es["language"] == "es"
    assert es["translate_to_english"] is True

    en = validate_profile_config({**base, "language": "en", "translate_to_english": True, "spelling": "american"})
    assert en["language"] == "en"
    assert en["translate_to_english"] is False
    assert en["spelling"] == ""

    with pytest.raises(TemplateError, match="unsupported language"):
        validate_profile_config({**base, "language": "xx"})

    assert select_whisper_model_for_language("small.en", "cuda", "en", "transcribe") == "small.en"
    assert select_whisper_model_for_language("small.en", "cuda", "es", "transcribe") == "large-v3-turbo"
    assert select_whisper_model_for_language("small.en", "cpu", "es", "transcribe") == "small"
    assert select_whisper_model_for_language("small.en", "cuda", "es", "translate") == "medium"
    assert select_whisper_model_for_language("large-v3-turbo", "cuda", "ja", "translate") == "medium"
    assert select_whisper_model_for_language("small.en", "cpu", "ja", "translate") == "small"

    prompt_es, count = caption_style_prompt(["Ibai", "ElRubius"], [], british=False, english_anchor=False)
    assert count == 2
    assert "Ibai" in prompt_es
    assert "Yeah, exactly." not in prompt_es


def test_template_resolution_tiers_720p_1080p_and_4k():
    from backend.app.services.templates import validate_template_config

    cfg_720 = validate_template_config({"output": {"format": "portrait_9_16", "width": 720, "height": 1280, "fps": 30}})
    assert cfg_720["output"] == {"format": "portrait_9_16", "width": 720, "height": 1280, "fps": 30}

    cfg_4k = validate_template_config({"output": {"format": "landscape_16_9", "resolution": "4k", "fps": 60}})
    assert cfg_4k["output"] == {"format": "landscape_16_9", "width": 3840, "height": 2160, "fps": 60}

    # Invalid arbitrary dimensions still fall back safely to 1080p for that aspect ratio.
    cfg_invalid = validate_template_config({"output": {"format": "portrait_9_16", "width": 500, "height": 500, "fps": 30}})
    assert cfg_invalid["output"] == {"format": "portrait_9_16", "width": 1080, "height": 1920, "fps": 30}
