from __future__ import annotations

import json

import pytest

from backend.app.db import Database
from backend.app.domain import ValidationError, canonical_json, validate_timeline
from backend.app.services.timelines import TimelineError, TimelineService
from backend.app.services.templates import TemplateService


def sample_timeline():
    return {
        "clip_start": 10.0,
        "clip_end": 22.5,
        "layout": "center",
        "crop": {"x": 0.42, "y": 0.5, "zoom": 1.2},
        "crop_keyframes": [
            {"id": "crop-1", "time": 10.0, "x": 0.4, "y": 0.5, "zoom": 1.1},
            {"id": "crop-2", "time": 20.0, "x": 0.7, "y": 0.45, "zoom": 1.3},
        ],
        "volume": 1.0,
        "captions": {
            "words": [
                {
                    "id": "word-1",
                    "text": "Jamie",
                    "originalText": "chain",
                    "start": 10.0,
                    "end": 10.4,
                    "confidence": 0.72,
                    "speaker": "SPEAKER_00",
                    "lineBreakAfter": True,
                }
            ],
            "style": {
                "fontFamily": "Arial Black",
                "fontSize": 54,
                "color": "#ffffff",
                "highlightColor": "#b8ff3d",
                "outlineColor": "#101319",
                "verticalPosition": 72,
                "uppercase": False,
            },
        },
        "keep_pauses": True,
    }


def test_true_split_layout_is_part_of_the_valid_timeline_contract():
    value = sample_timeline()
    value["layout"] = "split_50_50"
    assert validate_timeline(value, source_duration=60)["layout"] == "split_50_50"


@pytest.mark.parametrize("fps", [24, 30, 60, 120])
def test_single_frame_camera_chunk_can_be_saved_without_shifting_boundaries(fps):
    value = sample_timeline()
    value["crop_keyframes"] = []
    boundary = value["clip_start"] + 1 / fps
    value["camera_scenes"] = [
        {"id":"frame", "start":value["clip_start"], "end":boundary, "crop":value["crop"]},
        {"id":"rest", "start":boundary, "end":value["clip_end"], "crop":value["crop"]},
    ]
    result = validate_timeline(value)
    assert result["camera_scenes"][0]["end"] == boundary
    assert result["camera_scenes"][1]["start"] == boundary


@pytest.mark.parametrize("span", [0, -0.1, 0.0001])
def test_empty_or_subprecision_camera_chunks_are_still_rejected(span):
    value = sample_timeline()
    value["crop_keyframes"] = []
    value["camera_scenes"] = [
        {"id":"invalid", "start":10, "end":10+span, "crop":value["crop"]},
    ]
    with pytest.raises(ValidationError):
        validate_timeline(value)


def test_fit_layer_transform_is_kept_separate_from_the_fill_crop():
    value = sample_timeline()
    value["crop_keyframes"] = []
    value["layout"] = "background"
    value["fit_crop"] = {"x": .3, "y": .7, "zoom": 1.2}
    value["camera_scenes"] = [{
        "id": "fit", "start": 10.0, "end": 22.5, "layout": "background",
        "crop": {"x": .9, "y": .1, "zoom": 2},
        "fit_crop": {"x": .25, "y": .75, "zoom": 1.4},
    }]

    validated = validate_timeline(value, source_duration=60)

    assert validated["fit_crop"] == {"x": .3, "y": .7, "zoom": 1.2}
    assert validated["camera_scenes"][0]["fit_crop"] == {"x": .25, "y": .75, "zoom": 1.4}
    assert validated["camera_scenes"][0]["crop"] == {"x": .9, "y": .1, "zoom": 2}


@pytest.mark.parametrize("layout", ["three", "four"])
def test_three_and_four_layouts_keep_independent_camera_crops(layout):
    value = sample_timeline()
    value["crop_keyframes"] = []
    value["layout"] = layout
    value["camera_scenes"] = [{
        "id": "grid", "start": 10.0, "end": 22.5, "layout": layout,
        "crop": {"x": .1, "y": .4, "zoom": 1.1},
        "secondary_crop": {"x": .8, "y": .45, "zoom": 1.2},
        "extra_crops": [
            {"x": .35, "y": .55, "zoom": 1.3},
            {"x": .65, "y": .6, "zoom": 1.4},
        ],
    }]

    validated = validate_timeline(value, source_duration=60)

    assert validated["layout"] == layout
    assert validated["camera_scenes"][0]["extra_crops"][0]["x"] == .35
    assert validated["camera_scenes"][0]["extra_crops"][1]["zoom"] == 1.4


def test_camera_scenes_keep_independent_caption_positions():
    value = sample_timeline()
    value["crop_keyframes"] = []
    value["camera_scenes"] = [
        {"id": "one", "start": 10.0, "end": 16.0, "crop": {"x": .2, "y": .5, "zoom": 1}, "caption_position": 28},
        {"id": "two", "start": 16.0, "end": 22.5, "crop": {"x": .8, "y": .5, "zoom": 1}, "caption_position": 76},
    ]

    validated = validate_timeline(value, source_duration=60)

    assert validated["captions"]["style"]["verticalPosition"] == 72
    assert [scene["caption_position"] for scene in validated["camera_scenes"]] == [28, 76]

    value["camera_scenes"][1]["caption_position"] = 101
    with pytest.raises(ValidationError, match="caption position"):
        validate_timeline(value, source_duration=60)


def test_grid_scene_rejects_more_than_two_extra_camera_crops():
    value = sample_timeline()
    value["crop_keyframes"] = []
    value["camera_scenes"] = [{
        "id": "grid", "start": 10.0, "end": 22.5, "layout": "four",
        "crop": {"x": .1, "y": .5, "zoom": 1},
        "extra_crops": [{"x": .2, "y": .5, "zoom": 1}] * 3,
    }]
    with pytest.raises(ValidationError, match="at most 2"):
        validate_timeline(value, source_duration=60)


def test_scene_order_is_validated_without_changing_source_scene_ranges():
    value = sample_timeline()
    value["crop_keyframes"] = []
    value["camera_scenes"] = [
        {"id": "one", "start": 10.0, "end": 15.0, "crop": {"x": .2, "y": .5, "zoom": 1}},
        {"id": "two", "start": 15.0, "end": 22.5, "crop": {"x": .8, "y": .5, "zoom": 1}},
    ]
    value["scene_order"] = ["two", "one"]

    validated = validate_timeline(value, source_duration=60)
    assert validated["scene_order"] == ["two", "one"]
    assert [scene["id"] for scene in validated["camera_scenes"]] == ["one", "two"]

    value["scene_order"] = ["two"]
    with pytest.raises(ValidationError, match="every camera scene id"):
        validate_timeline(value, source_duration=60)


def test_opus_style_scene_transition_is_validated_and_normalized():
    value = sample_timeline()
    value["transition"] = {"enabled": True, "style": "cross_zoom", "duration": .35}
    assert validate_timeline(value, source_duration=60)["transition"] == {
        "enabled": True, "style": "cross_zoom", "duration": .35,
    }
    value["transition"]["style"] = "spin_forever"
    with pytest.raises(ValidationError, match="transition.style"):
        validate_timeline(value, source_duration=60)


def test_show_brand_has_an_independently_resizable_clip_range():
    value = sample_timeline()
    value.update({"tag": "SHOW 10", "tag_start": 12.0, "tag_end": 18.0})

    validated = validate_timeline(value, source_duration=60)
    assert validated["tag_start"] == 12.0
    assert validated["tag_end"] == 18.0

    value["tag_end"] = 12.1
    with pytest.raises(ValidationError, match="tag must stay inside the clip"):
        validate_timeline(value, source_duration=60)


def test_multiple_timed_text_layers_are_independent_and_bounded():
    value = sample_timeline()
    value["text_overlays"] = [
        {
            "id": "hook", "text": "FIRST HOOK", "start": 10.0, "end": 13.0,
            "x": 12.5, "y": 15,
            "style": {"fontFamily": "Impact", "fontSize": 72, "fontWeight": 900, "italic": False,
                      "underline": True, "color": "#ffffff", "backgroundColor": "#000000",
                      "backgroundEnabled": False, "borderRadius": 8, "width": 75, "align": "center"},
        },
        {
            "id": "payoff", "text": "PAYOFF", "start": 18.0, "end": 22.5,
            "x": 20, "y": 70,
            "style": {"fontFamily": "Arial", "fontSize": 54, "fontWeight": 700, "italic": False,
                      "underline": False, "color": "#b8ff3d", "backgroundColor": "#000000",
                      "backgroundEnabled": True, "borderRadius": 4, "width": 60, "align": "left"},
        },
    ]
    validated = validate_timeline(value, source_duration=60)
    assert [item["id"] for item in validated["text_overlays"]] == ["hook", "payoff"]
    assert validated["text_overlays"][1]["style"]["align"] == "left"

    value["text_overlays"][1]["end"] = 30
    with pytest.raises(ValidationError, match="text overlays must stay inside"):
        validate_timeline(value, source_duration=60)


def test_auto_censor_ranges_are_preserved_without_deleting_source_words():
    value = sample_timeline()
    value["censor_ranges"] = [{"id": "censor-1", "start": 10.05, "end": 10.35, "source": "system"}]
    validated = validate_timeline(value, source_duration=60)
    assert validated["censor_ranges"] == [{"id": "censor-1", "start": 10.05, "end": 10.35, "source": "system"}]
    assert validated["captions"]["words"][0]["text"] == "Jamie"

    value["censor_ranges"][0]["end"] = 30
    with pytest.raises(ValidationError, match="censor ranges must stay inside"):
        validate_timeline(value, source_duration=60)


def test_multiple_auto_sound_effects_keep_independent_timing_and_levels():
    value = sample_timeline()
    value["sound_effects"] = [
        {"id": "sfx-one", "asset": "C:/cache/pop.wav", "name": "Pop", "start": 10.5, "end": 10.78, "asset_start": 0, "volume": .55, "style": "pop"},
        {"id": "sfx-two", "asset": "C:/cache/impact.wav", "name": "Impact", "start": 18, "end": 18.48, "asset_start": 0, "volume": .7, "style": "impact"},
    ]
    validated = validate_timeline(value, source_duration=60)
    assert [effect["style"] for effect in validated["sound_effects"]] == ["pop", "impact"]
    assert validated["sound_effects"][1]["volume"] == .7

    value["sound_effects"][1]["style"] = "shell"
    with pytest.raises(ValidationError, match="style must be pop"):
        validate_timeline(value, source_duration=60)


def test_music_keeps_bounded_fade_controls():
    value = sample_timeline()
    value["music"] = {
        "asset": "C:/cache/music.wav", "name": "Music", "start": 10, "end": 20,
        "asset_start": 0, "volume": .2, "fade_in": .35, "fade_out": 1.25, "ducking": .65,
    }
    validated = validate_timeline(value, source_duration=60)
    assert validated["music"]["fade_in"] == .35
    assert validated["music"]["fade_out"] == 1.25
    assert validated["music"]["ducking"] == .65
    value["music"]["fade_out"] = 6
    with pytest.raises(ValidationError, match="fades"):
        validate_timeline(value, source_duration=60)
    value["music"]["fade_out"] = 1
    value["music"]["ducking"] = 1.1
    with pytest.raises(ValidationError, match="ducking"):
        validate_timeline(value, source_duration=60)


def test_multiple_music_segments_keep_independent_timing_and_controls():
    value = sample_timeline()
    value["music"] = {
        "asset": "C:/cache/intro.wav", "name": "Intro", "start": 10, "end": 14,
        "asset_start": 0, "volume": .18, "fade_out": .5, "ducking": .55,
    }
    value["music_tracks"] = [
        {
            "id": "ending", "asset": "C:/cache/ending.wav", "name": "Ending",
            "start": 16, "end": 20, "asset_start": 1.5, "volume": .3,
            "fade_in": .4, "fade_out": 1, "ducking": .25,
        }
    ]
    validated = validate_timeline(value, source_duration=60)
    assert validated["music"]["name"] == "Intro"
    assert validated["music_tracks"][0] == {
        "id": "ending", "asset": "C:/cache/ending.wav", "name": "Ending",
        "start": 16.0, "end": 20.0, "asset_start": 1.5, "volume": .3,
        "fade_in": .4, "fade_out": 1.0, "ducking": .25,
    }

    value["music_tracks"].append({**value["music_tracks"][0]})
    with pytest.raises(ValidationError, match="ids must be unique"):
        validate_timeline(value, source_duration=60)


def test_uploaded_media_can_be_freely_positioned_and_resized():
    value = sample_timeline()
    value["overlays"] = [{
        "id": "tree", "asset": "C:/cache/tree.png", "start": 11, "end": 14,
        "placement": "free", "asset_start": 0, "x": 20, "y": 25, "width": 40,
    }]
    validated = validate_timeline(value, source_duration=60)
    assert validated["overlays"][0] == {
        "id": "tree", "asset": "C:/cache/tree.png", "start": 11.0, "end": 14.0,
        "placement": "free", "asset_start": 0.0, "x": 20.0, "y": 25.0, "width": 40.0,
    }
    layer = value["overlays"][0]
    layer.update(x=70, y=-20, height=35)
    saved = validate_timeline(value, source_duration=60)["overlays"][0]
    assert (saved["x"], saved["y"], saved["width"], saved["height"]) == (70, -20, 40, 35)
    layer["y"] = -35
    with pytest.raises(ValidationError, match="on the canvas"):
        validate_timeline(value, source_duration=60)
    layer.update(y=0, height=0)
    with pytest.raises(ValidationError, match="dimensions"):
        validate_timeline(value, source_duration=60)


def test_timeline_validates_and_serializes_deterministically():
    value = validate_timeline(sample_timeline(), source_duration=60)
    assert value["crop_keyframes"][1]["x"] == 0.7
    assert value["captions"]["words"][0]["lineBreakAfter"] is True
    assert json.loads(canonical_json(value)) == value


def test_timeline_rejects_bad_crop_and_bounds():
    value = sample_timeline()
    value["crop"]["x"] = 1.2
    with pytest.raises(ValidationError, match="between 0 and 1"):
        validate_timeline(value, source_duration=60)


def test_camera_scenes_are_continuous_and_keep_independent_split_crops():
    value = sample_timeline()
    value["crop_keyframes"] = []
    value["camera_scenes"] = [
        {
            "id": "scene-one", "start": 10.0, "end": 16.0,
            "layout": "split_50_50",
            "crop": {"x": .2, "y": .5, "zoom": 1.1},
            "secondary_crop": {"x": .8, "y": .45, "zoom": 1.25},
            "keyframes": [{"id": "scene-move", "time": 12.0, "x": .3, "y": .5, "zoom": 1.1}],
            "source": "detected",
        },
        {"id": "scene-two", "start": 16.0, "end": 22.5, "crop": {"x": .7, "y": .5, "zoom": 1.4}},
    ]

    validated = validate_timeline(value, source_duration=60)

    assert validated["camera_scenes"][0]["secondary_crop"]["x"] == .8
    assert validated["camera_scenes"][0]["layout"] == "split_50_50"
    assert validated["camera_scenes"][0]["keyframes"][0]["id"] == "scene-move"
    assert validated["camera_scenes"][1]["crop"]["zoom"] == 1.4

    value["camera_scenes"][1]["start"] = 16.2
    with pytest.raises(ValidationError, match="continuous"):
        validate_timeline(value, source_duration=60)


def test_camera_scene_rejects_an_unknown_layout():
    value = sample_timeline()
    value["crop_keyframes"] = []
    value["camera_scenes"] = [{
        "id": "scene-one", "start": 10.0, "end": 22.5,
        "layout": "sideways",
        "crop": {"x": .5, "y": .5, "zoom": 1.0},
    }]
    with pytest.raises(ValidationError, match="camera_scenes.*layout"):
        validate_timeline(value, source_duration=60)


def test_timeline_revisions_and_agent_cannot_approve(tmp_path):
    db = Database(tmp_path / "db.sqlite")
    db.migrate()
    db.execute(
        """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height)
        VALUES ('src-test','C:/fixture.mp4','fixture.mp4','.mp4',10,'abc',60000,1920,1080)"""
    )
    db.execute(
        """INSERT INTO clip_candidates(
        id,source_id,profile_id,start_ms,end_ms,original_start_ms,original_end_ms,title,transcript_excerpt,
        overall_score,hook_score,clarity_score,payoff_score,context_score,relevance_score,rationale)
        VALUES ('clip-test','src-test','profile-comedy',10000,22500,10000,22500,'Test','Test words',70,70,70,70,70,70,'rules')"""
    )
    service = TimelineService(db)
    defaults = service.default_timeline("clip-test")
    assert defaults["layout"] == "center"
    assert defaults["crop"] == {"x": 0.5, "y": 0.5, "zoom": 1.0}
    assert defaults["export"] == {"quality": 19, "folderTemplate": "{profile}/{source}", "filenameTemplate": "{candidate}.mp4"}
    assert defaults["captions"]["style"] == {
        "fontFamily": "Arial Black",
        "fontSize": 74,
        "outlineWidth": 6,
        "color": "#FFFFFF",
        "highlightColor": "#FFE14A",
        "outlineColor": "#111111",
        "verticalPosition": 76.0,
        "uppercase": False,
        "maxWordsPerCard": 6,
        "animation": "pop",
        "animationDurationMs": 120,
        "animationIntensity": 1.1,
    }
    timeline, revision = service.save("clip-test", sample_timeline(), "human_ui")
    assert revision == 1
    timeline["crop"]["x"] = 0.6
    _, revision = service.save("clip-test", timeline, "agent", expected_revision=1, reason="Draft crop suggestion")
    assert revision == 2
    revisions = db.query_all("SELECT * FROM timeline_revisions ORDER BY revision")
    assert [row["author"] for row in revisions] == ["human_ui", "agent"]
    with pytest.raises(TimelineError, match="cannot approve"):
        service.set_review_status("clip-test", "approved", "agent")
    service.set_review_status("clip-test", "approved", "human_ui")
    assert db.query_one("SELECT status FROM clip_candidates WHERE id='clip-test'")["status"] == "approved"
    approval = db.query_one(
        "SELECT metadata_json FROM review_decisions WHERE candidate_id='clip-test' AND decision='approved'"
    )
    assert json.loads(approval["metadata_json"])["timeline_revision"] == 2

    # Repeating an identical autosave neither creates a revision nor invalidates
    # the approval tied to that revision.
    _, unchanged_revision = service.save("clip-test", timeline, "human_ui", expected_revision=2)
    assert unchanged_revision == 2
    assert db.query_one("SELECT status FROM clip_candidates WHERE id='clip-test'")["status"] == "approved"
    assert len(db.query_all("SELECT id FROM timeline_revisions")) == 2

    # A genuine edit creates a revision without moving or hiding the clip.
    timeline["volume"] = 0.8
    _, changed_revision = service.save("clip-test", timeline, "human_ui", expected_revision=2)
    assert changed_revision == 3
    assert db.query_one("SELECT status FROM clip_candidates WHERE id='clip-test'")["status"] == "approved"

    # A saved page template is a reversible presentation revision. It preserves
    # content work without changing the legacy status.
    copied = TemplateService(db).copy_to_profile(
        "template-stories-gold-fade", "profile-comedy", "Gold rollout"
    )
    service.set_review_status("clip-test", "approved", "human_ui")
    decisions_before = len(db.query_all("SELECT id FROM review_decisions"))
    applied, applied_revision, changed = service.apply_template("clip-test", copied)
    assert changed is True
    assert applied_revision == 4
    assert applied["template_id"] == copied["id"]
    assert applied["captions"]["style"]["fontFamily"] == "Georgia"
    assert applied["captions"]["style"]["animation"] == "fade"
    assert applied["output"] == {"format": "portrait_9_16", "width": 1080, "height": 1920, "fps": 30}
    assert applied["captions"]["words"][0]["text"] == "Jamie"
    assert applied["captions"]["words"][0]["lineBreakAfter"] is True
    assert applied["clip_start"] == 10.0
    assert applied["crop_keyframes"] == timeline["crop_keyframes"]
    assert db.query_one("SELECT status FROM clip_candidates WHERE id='clip-test'")["status"] == "approved"
    assert len(db.query_all("SELECT id FROM review_decisions")) == decisions_before

    _same, same_revision, changed_again = service.apply_template("clip-test", copied)
    assert changed_again is False
    assert same_revision == applied_revision


def test_version_list_and_lossless_restore(tmp_path):
    db = Database(tmp_path / "db.sqlite")
    db.migrate()
    db.execute(
        """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height)
        VALUES ('src-test','C:/fixture.mp4','fixture.mp4','.mp4',10,'abc',60000,1920,1080)"""
    )
    db.execute(
        """INSERT INTO clip_candidates(
        id,source_id,profile_id,start_ms,end_ms,original_start_ms,original_end_ms,title,transcript_excerpt,
        overall_score,hook_score,clarity_score,payoff_score,context_score,relevance_score,rationale)
        VALUES ('clip-test','src-test','profile-comedy',10000,22500,10000,22500,'Test','Test words',70,70,70,70,70,70,'rules')"""
    )
    service = TimelineService(db)
    first = sample_timeline()
    _, revision = service.save("clip-test", first, "human_ui")
    second = sample_timeline()
    second["crop"]["x"] = 0.8
    service.save("clip-test", second, "human_ui", expected_revision=revision)

    versions = service.list_revisions("clip-test")
    assert [item["revision"] for item in versions] == [2, 1]
    assert versions[0]["duration"] == versions[1]["duration"]

    restored, new_revision = service.restore_revision("clip-test", 1)
    assert new_revision == 3
    assert restored["crop"]["x"] == first["crop"]["x"]
    # Lossless: the overwritten state is still restorable itself.
    assert [item["revision"] for item in service.list_revisions("clip-test")] == [3, 2, 1]
    with pytest.raises(TimelineError, match="no longer exists"):
        service.restore_revision("clip-test", 99)


def test_template_projection_replaces_the_complete_output_canvas(tmp_path):
    db = Database(tmp_path / "format-rollout.sqlite")
    db.migrate()
    service = TimelineService(db)
    legacy = sample_timeline()
    legacy["output"] = {"format": "portrait_9_16", "width": 1080, "height": 1920, "fps": 30}
    template = {
        "id": "template-square",
        "profile_id": "profile-comedy",
        "name": "Square social",
        "config": {
            "output": {"format": "square_1_1", "width": 1080, "height": 1080, "fps": 25},
            "captions": {}, "layout": {}, "export": {},
        },
    }
    projected = service._timeline_with_template(legacy, template)
    assert projected["output"] == {"format": "square_1_1", "width": 1080, "height": 1080, "fps": 25}
    assert service.template_matches(legacy, template) is False


def test_content_recut_refreshes_candidate_metadata_but_visual_edit_does_not(tmp_path):
    db = Database(tmp_path / "metadata-refresh.sqlite")
    db.migrate()
    db.execute(
        """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height)
        VALUES ('src-refresh','C:/fixture.mp4','fixture.mp4','.mp4',10,'abc',60000,1920,1080)"""
    )
    db.execute(
        """INSERT INTO clip_candidates(
        id,source_id,profile_id,start_ms,end_ms,original_start_ms,original_end_ms,title,transcript_excerpt,
        overall_score,hook_score,clarity_score,payoff_score,context_score,relevance_score,rationale)
        VALUES ('clip-refresh','src-refresh','profile-comedy',10000,22500,10000,22500,
        'Stale title','Old words',70,70,70,70,70,70,'Old explanation')"""
    )
    service = TimelineService(db)
    timeline = sample_timeline()
    _, revision = service.save("clip-refresh", timeline, "system")
    assert db.query_one("SELECT title FROM clip_candidates WHERE id='clip-refresh'")["title"] == "Stale title"

    timeline["captions"]["words"][0]["text"] = "A completely new final joke"
    timeline["clip_end"] = 20.0
    _, revision = service.save("clip-refresh", timeline, "human_ui", expected_revision=revision)
    refreshed = db.query_one("SELECT * FROM clip_candidates WHERE id='clip-refresh'")
    assert refreshed["title"] == "A completely new final joke"
    assert refreshed["transcript_excerpt"] == "A completely new final joke"
    assert refreshed["rationale"].startswith("Refreshed from the saved edit.")
    assert refreshed["end_ms"] == 20000

    timeline["crop"]["x"] = .55
    service.save("clip-refresh", timeline, "human_ui", expected_revision=revision)
    visual_only = db.query_one("SELECT title,rationale FROM clip_candidates WHERE id='clip-refresh'")
    assert visual_only["title"] == refreshed["title"]
    assert visual_only["rationale"] == refreshed["rationale"]


def test_merge_save_changes_only_provided_fields(tmp_path):
    from backend.app.services.operations import StudioOperations  # noqa: F401  (import guard)
    from backend.app.db import Database
    from backend.app.services.timelines import TimelineService

    db = Database(tmp_path / "db.sqlite")
    db.migrate()
    db.execute(
        """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height)
        VALUES ('src-test','C:/fixture.mp4','fixture.mp4','.mp4',10,'abc',60000,1920,1080)"""
    )
    db.execute(
        """INSERT INTO clip_candidates(
        id,source_id,profile_id,start_ms,end_ms,original_start_ms,original_end_ms,title,transcript_excerpt,
        overall_score,hook_score,clarity_score,payoff_score,context_score,relevance_score,rationale)
        VALUES ('clip-test','src-test','profile-comedy',10000,22500,10000,22500,'Test','Test words',70,70,70,70,70,70,'rules')"""
    )
    service = TimelineService(db)
    full = sample_timeline()
    full["crop_keyframes"] = []
    full["camera_scenes"] = [
        {"id": "scene-a", "start": 10.0, "end": 16.0, "crop": {"x": 0.3, "y": 0.4, "zoom": 1.2}, "keyframes": [], "source": "agent"},
        {"id": "scene-b", "start": 16.0, "end": 22.5, "crop": {"x": 0.7, "y": 0.4, "zoom": 1.2}, "keyframes": [], "source": "agent"},
    ]
    saved, revision = service.save("clip-test", full, "agent")

    # Simulate the operations-level merge: overlay only scene_order.
    merged = {**saved, "scene_order": ["scene-b", "scene-a"]}
    result, next_revision = service.save("clip-test", merged, "agent", expected_revision=revision)
    assert next_revision == revision + 1
    assert result["scene_order"] == ["scene-b", "scene-a"]
    # Everything else survived the partial edit.
    assert result["captions"]["words"] == saved["captions"]["words"]
    assert result["layout"] == saved["layout"]
    assert [scene["id"] for scene in result["camera_scenes"]] == ["scene-a", "scene-b"]

def test_caption_visibility_survives_save_reopen_and_export(tmp_path):
    from types import SimpleNamespace
    from backend.tests.test_montages import seed_clip
    from backend.app.services.exports import build_ass_document
    db = Database(tmp_path / 'captions.sqlite')
    db.migrate()
    seed_clip(SimpleNamespace(db=db), 'clip-caption-toggle', 'src-caption-toggle', 10000, 22500,
              profile_id='profile-comedy')
    service = TimelineService(db)
    value = sample_timeline()
    value['captions']['style']['enabled'] = False
    saved, revision = service.save('clip-caption-toggle', value, 'human_ui')
    reopened, loaded_revision = TimelineService(db).get_or_create('clip-caption-toggle')
    assert reopened == saved and loaded_revision == revision
    assert reopened['captions']['style']['enabled'] is False
    assert 'Dialogue:' not in build_ass_document(reopened)
    reopened['captions']['style']['enabled'] = True
    shown, _ = service.save('clip-caption-toggle', reopened, 'human_ui', expected_revision=revision)
    assert shown['captions']['words'] == saved['captions']['words']
    assert shown['crop'] == saved['crop']
    assert 'Dialogue:' in build_ass_document(shown)
