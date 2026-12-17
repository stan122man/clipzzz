from __future__ import annotations

import json

import pytest

from backend.app.config import AppConfig
from backend.app.services.operations import StudioOperations


def config(tmp_path) -> AppConfig:
    return AppConfig(
        data_dir=tmp_path,
        database_path=tmp_path / "reprocessing.sqlite",
        cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "outputs",
        frontend_dist=tmp_path / "dist",
    )


def seed_transcribed_source(operations: StudioOperations) -> str:
    source_id = "source-reprocess"
    operations.db.execute(
        """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height,status)
           VALUES (?,?,?,?,?,?,?,?,?,?)""",
        (source_id, "C:/authorised/story.mp4", "story.mp4", ".mp4", 5000, "reprocess-hash", 65000, 1920, 1080, "ready"),
    )
    operations.db.execute(
        """INSERT INTO transcripts(id,source_id,engine,model,language,text,confidence)
           VALUES (?,?,?,?,?,?,?)""",
        ("transcript-reprocess", source_id, "fixture", "local", "en", "A complete local transcript", .98),
    )
    segments = [
        ("segment-r1", 0, 0, 14500, "Listen, Merlin explains why the team cannot simply walk into Northport."),
        ("segment-r2", 1, 15000, 29500, "Rowan and Morgan need the whole setup before the danger makes sense."),
        ("segment-r3", 2, 30000, 44500, "Arden turns the argument around with a clear the valley comparison."),
        ("segment-r4", 3, 45000, 60000, "And then the ancient key explanation reaches its complete payoff!"),
    ]
    operations.db.executemany(
        """INSERT INTO transcript_segments(id,transcript_id,ordinal,start_ms,end_ms,text)
           VALUES (?,'transcript-reprocess',?,?,?,?)""",
        segments,
    )
    operations.candidate_service.generate_clip_candidates(source_id, "profile-comedy")
    comic = operations.db.query_one(
        "SELECT * FROM clip_candidates WHERE source_id=? AND profile_id='profile-comedy' ORDER BY id LIMIT 1",
        (source_id,),
    )
    assert comic
    operations.timeline_service.get_or_create(comic["id"])
    operations.review_candidate(comic["id"], "approved", actor="human_ui", reason="Strong complete story")
    operations.db.execute(
        """INSERT INTO processing_jobs(id,source_id,kind,status,stage,progress,payload_json)
           VALUES ('job-preserved',?,'process_source','completed','Ready',1,'{}')""",
        (source_id,),
    )
    operations.db.execute(
        """INSERT INTO exports(id,candidate_id,timeline_revision,status,is_draft,output_path,settings_json)
           VALUES ('export-preserved',?,1,'completed',1,'C:/draft.mp4','{}')""",
        (comic["id"],),
    )
    return source_id


def protected_snapshot(operations: StudioOperations) -> dict[str, object]:
    return {
        "comic_candidates": operations.db.query_all(
            "SELECT * FROM clip_candidates WHERE profile_id='profile-comedy' ORDER BY id"
        ),
        "timelines": operations.db.query_all("SELECT * FROM edit_timelines ORDER BY id"),
        "revisions": operations.db.query_all("SELECT * FROM timeline_revisions ORDER BY id"),
        "decisions": operations.db.query_all("SELECT * FROM review_decisions ORDER BY id"),
        "exports": operations.db.query_all("SELECT * FROM exports ORDER BY id"),
        "jobs": operations.db.query_all("SELECT * FROM processing_jobs ORDER BY id"),
        "templates": operations.db.query_all("SELECT * FROM clip_templates ORDER BY id"),
        "defaults": operations.db.query_all("SELECT id,default_template_id FROM page_profiles ORDER BY id"),
    }


def test_agent_reprocesses_saved_transcript_for_stories_without_touching_existing_work(tmp_path):
    operations = StudioOperations(config(tmp_path))
    source_id = seed_transcribed_source(operations)
    before = protected_snapshot(operations)
    target_before = operations.db.query_one(
        "SELECT COUNT(*) AS count FROM clip_candidates WHERE source_id=? AND profile_id='profile-stories'", (source_id,)
    )["count"]

    preview = operations.interpret_agent_command(
        "Reprocess these clips using the Stories profile", False, [source_id], "profile-stories"
    )
    assert preview["requires_confirmation"] is True
    assert preview["candidate_reprocessing"]["phase"] == "preview"
    assert preview["candidate_reprocessing"]["profile_name"] == "Stories"
    assert preview["candidate_reprocessing"]["new_count"] > 0
    assert preview["candidate_reprocessing"]["transcript_reused"] is True
    assert "Stories" in preview["candidate_reprocessing"]["default_template_name"]
    assert operations.db.query_one(
        "SELECT COUNT(*) AS count FROM clip_candidates WHERE source_id=? AND profile_id='profile-stories'", (source_id,)
    )["count"] == target_before
    assert protected_snapshot(operations) == before

    applied = operations.confirm_agent_plan(preview["plan_id"])
    result = applied["candidate_reprocessing"]
    assert result["phase"] == "applied"
    assert result["new_count"] == preview["candidate_reprocessing"]["new_count"]
    created = operations.db.query_all(
        "SELECT * FROM clip_candidates WHERE source_id=? AND profile_id='profile-stories' ORDER BY id", (source_id,)
    )
    assert len(created) == result["new_count"]
    assert {item["status"] for item in created} == {"new"}
    assert {item["template_id"] for item in created} == {"template-stories-gold-fade"}
    assert {json.loads(item["template_snapshot_json"])["name"] for item in created} == {"Stories — Gold Story"}
    assert protected_snapshot(operations) == before
    assert operations.db.query_one(
        """SELECT COUNT(*) AS count FROM edit_timelines t
           JOIN clip_candidates c ON c.id=t.candidate_id WHERE c.profile_id='profile-stories'"""
    )["count"] == 0

    plans_before = operations.db.query_one("SELECT COUNT(*) AS count FROM agent_plans")["count"]
    repeated = operations.interpret_agent_command(
        "Rerank these sources for this page", False, [source_id], "profile-stories"
    )
    assert repeated["requires_confirmation"] is False
    assert repeated["candidate_reprocessing"]["new_count"] == 0
    assert "plan_id" not in repeated
    assert operations.db.query_one("SELECT COUNT(*) AS count FROM agent_plans")["count"] == plans_before
    assert operations.db.query_one(
        "SELECT COUNT(*) AS count FROM clip_candidates WHERE source_id=? AND profile_id='profile-stories'", (source_id,)
    )["count"] == len(created)


def test_candidate_reprocessing_refuses_stale_profile_and_keeps_plan_preview(tmp_path):
    operations = StudioOperations(config(tmp_path))
    source_id = seed_transcribed_source(operations)
    preview = operations.interpret_agent_command(
        "Reprocess this source into Stories clips", False, [source_id], "profile-stories"
    )
    row = operations.db.query_one("SELECT config_json FROM page_profiles WHERE id='profile-stories'")
    profile = json.loads(row["config_json"])
    profile["known_names"].append("Elrond")
    operations.db.execute(
        "UPDATE page_profiles SET config_json=?,updated_at=CURRENT_TIMESTAMP WHERE id='profile-stories'",
        (json.dumps(profile),),
    )

    with pytest.raises(RuntimeError, match="profile changed"):
        operations.confirm_agent_plan(preview["plan_id"])
    assert operations.batches.get_agent_plan(preview["plan_id"])["status"] == "preview"
    assert operations.db.query_one(
        "SELECT COUNT(*) AS count FROM clip_candidates WHERE profile_id='profile-stories' AND source_id=?", (source_id,)
    )["count"] == 0


def test_candidate_template_snapshot_survives_later_template_edits(tmp_path):
    operations = StudioOperations(config(tmp_path))
    source_id = seed_transcribed_source(operations)
    candidate = operations.db.query_one(
        "SELECT * FROM clip_candidates WHERE source_id=? AND profile_id='profile-comedy' ORDER BY id LIMIT 1",
        (source_id,),
    )
    snapshot = json.loads(candidate["template_snapshot_json"])
    assert candidate["template_id"] == "template-comic-clean-pop"
    assert snapshot["config"]["captions"]["font_family"] == "Arial Black"
    assert snapshot["config"]["captions"]["animation"] == "pop"

    template = operations.template_service.get("template-comic-clean-pop")
    changed = json.loads(json.dumps(template["config"]))
    changed["captions"]["font_family"] = "Impact"
    changed["captions"]["animation"] = "fade"
    operations.template_service.update(template["id"], "Comic future style", changed)

    # This candidate has no timeline yet in this assertion path. Lazy creation
    # must use the frozen candidate assignment, not the newly edited default.
    unopened = operations.db.query_one(
        """SELECT c.* FROM clip_candidates c LEFT JOIN edit_timelines t ON t.candidate_id=c.id
        WHERE c.source_id=? AND c.profile_id='profile-comedy' AND t.id IS NULL ORDER BY c.id LIMIT 1""",
        (source_id,),
    )
    assert unopened is not None
    timeline = operations.timeline_service.default_timeline(unopened["id"])
    assert timeline["template_id"] == "template-comic-clean-pop"
    assert timeline["captions"]["style"]["fontFamily"] == "Arial Black"
    assert timeline["captions"]["style"]["animation"] == "pop"
    summary = operations._candidate(unopened)
    assert summary["template_id"] == "template-comic-clean-pop"
    assert summary["template_name"] == "Comedy — Clean Pop"


def test_page_default_template_is_frozen_through_candidate_timeline_and_export_defaults(tmp_path):
    operations = StudioOperations(config(tmp_path))
    template = operations.template_service.get("template-comic-clean-pop")
    daily_style = json.loads(json.dumps(template["config"]))
    daily_style["output"] = {"format": "portrait_4_5", "fps": 24}
    daily_style["captions"].update({
        "font_family": "Impact",
        "animation": "fade",
        "animation_duration_ms": 180,
        "highlight_color": "#F4C95D",
    })
    daily_style["layout"].update({"mode": "background", "x": .42, "y": .56, "zoom": 1.18})
    daily_style["export"] = {
        "quality_crf": 22,
        "folder_template": "{profile}/{source}/ready",
        "filename_template": "{candidate_id}-{candidate}.mp4",
    }
    saved_style = operations.template_service.update(template["id"], "Comic Daily 4:5", daily_style)

    source_id = seed_transcribed_source(operations)
    candidate = operations.db.query_one(
        "SELECT * FROM clip_candidates WHERE source_id=? AND profile_id='profile-comedy' ORDER BY id LIMIT 1",
        (source_id,),
    )
    assert candidate is not None
    frozen = json.loads(candidate["template_snapshot_json"])
    assert frozen == {"id": saved_style["id"], "name": "Comic Daily 4:5", "config": saved_style["config"]}

    timeline_row = operations.db.query_one("SELECT * FROM edit_timelines WHERE candidate_id=?", (candidate["id"],))
    timeline = json.loads(timeline_row["data_json"])
    assert timeline["template_id"] == saved_style["id"]
    assert timeline["captions"]["style"]["fontFamily"] == "Impact"
    assert timeline["captions"]["style"]["animation"] == "fade"
    assert timeline["captions"]["style"]["highlightColor"] == "#F4C95D"
    assert timeline["output"] == {"format": "portrait_4_5", "width": 1080, "height": 1350, "fps": 24}
    assert timeline["layout"] == "background"
    assert timeline["crop"] == {"x": .42, "y": .56, "zoom": 1.18}
    assert timeline["export"] == {
        "quality": 22,
        "folderTemplate": "{profile}/{source}/ready",
        "filenameTemplate": "{candidate_id}-{candidate}.mp4",
    }

    # Editing the reusable default is future-facing. It must not alter the
    # already-created candidate, its saved timeline, or the export it queues.
    future_style = json.loads(json.dumps(saved_style["config"]))
    future_style["captions"]["font_family"] = "Georgia"
    future_style["output"] = {"format": "square_1_1", "fps": 30}
    future_style["export"]["quality_crf"] = 16
    operations.template_service.update(saved_style["id"], "Comic Future Square", future_style)

    export, _job_id = operations.export_service.create_export_record(
        candidate["id"], actor="human_ui", draft=False, settings={}
    )
    settings = json.loads(export["settings_json"])
    assert {key: settings[key] for key in ("width", "height", "fps", "video_codec", "audio_codec", "quality")} == {
        "width": 1080, "height": 1350, "fps": 24,
        "video_codec": "h264", "audio_codec": "aac", "quality": 22,
    }
    render_style = dict(settings["render_style"])
    fingerprint = render_style.pop("fingerprint")
    assert len(fingerprint) == 64 and set(fingerprint) <= set("0123456789abcdef")
    assert render_style == {
        "provenance_version": 1,
        "template_id": saved_style["id"], "template_name": "Comic Daily 4:5",
        "font_family": "Impact", "font_size": 74.0, "uppercase": False,
        "primary_color": "#FFFFFF", "highlight_color": "#F4C95D", "outline_color": "#111111",
        "outline_width": 6.0, "vertical_position": 76.0, "max_words_per_card": 6,
        "animation": "fade", "animation_duration_ms": 180, "animation_intensity": 1.1,
        "format": "portrait_4_5", "width": 1080, "height": 1350, "fps": 24,
        "layout": "background", "crop_x": .42, "crop_y": .56, "zoom": 1.18,
        "quality": 22, "folder_template": "{profile}/{source}/ready",
        "filename_template": "{candidate_id}-{candidate}.mp4",
    }
    output = str(export["output_path"]).replace("\\", "/")
    assert "/comedy/story/ready/" in output
    assert output.endswith(f"/{candidate['id']}-{candidate['title']}.mp4")
    queued_revision = operations.db.query_one(
        "SELECT data_json FROM timeline_revisions WHERE timeline_id=? AND revision=?",
        (timeline_row["id"], export["timeline_revision"]),
    )
    assert json.loads(queued_revision["data_json"]) == timeline
    status = operations._export(export)
    assert status["template_id"] == saved_style["id"]
    assert status["template_name"] == "Comic Daily 4:5"
    assert status["render_style"] == settings["render_style"]
    assert status["style_source"] == "export_snapshot"


def test_candidate_reprocessing_refuses_a_stale_default_template(tmp_path):
    operations = StudioOperations(config(tmp_path))
    source_id = seed_transcribed_source(operations)
    preview = operations.interpret_agent_command(
        "Reprocess this source into Stories clips", False, [source_id], "profile-stories"
    )
    copied = operations.template_service.copy_to_profile(
        "template-comic-clean-pop", "profile-stories", "Stories alternate", make_default=True
    )
    assert copied["id"] != "template-stories-gold-fade"

    with pytest.raises(RuntimeError, match="default template changed"):
        operations.confirm_agent_plan(preview["plan_id"])
    assert operations.db.query_one(
        "SELECT COUNT(*) AS count FROM clip_candidates WHERE profile_id='profile-stories' AND source_id=?", (source_id,)
    )["count"] == 0


def test_candidate_reprocessing_refuses_stale_transcript_and_missing_selection(tmp_path):
    operations = StudioOperations(config(tmp_path))
    source_id = seed_transcribed_source(operations)
    missing = operations.interpret_agent_command(
        "Reprocess selected clips using this profile", False, [], "profile-stories"
    )
    assert missing["requires_confirmation"] is True
    assert missing["job_preview"]["ambiguity"]
    assert "plan_id" not in missing

    preview = operations.interpret_agent_command(
        "Reprocess selected clips using this profile", False, [source_id], "profile-stories"
    )
    operations.db.execute(
        "UPDATE transcript_segments SET text=text || ' changed' WHERE id='segment-r2'"
    )
    with pytest.raises(RuntimeError, match="transcript changed"):
        operations.confirm_agent_plan(preview["plan_id"])
    assert operations.batches.get_agent_plan(preview["plan_id"])["status"] == "preview"
    assert operations.db.query_one(
        "SELECT COUNT(*) AS count FROM clip_candidates WHERE profile_id='profile-stories' AND source_id=?", (source_id,)
    )["count"] == 0
