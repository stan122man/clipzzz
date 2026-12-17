from __future__ import annotations

import json

import pytest

from backend.app.domain import ValidationError, validate_candidate
from backend.app.db import Database
from backend.app.services.candidates import CandidateService, candidate_title, contains_term, rank_segment_windows, score_candidate
from backend.app.services.templates import TemplateService
from backend.app.services.timelines import TimelineService


PROFILE = {
    "known_names": ["Jamie Winter", "Alex Rivers", "Open Mic"],
    "vocabulary": ["roast", "regular"],
    "preferred_duration": {"min_seconds": 20, "target_seconds": 55, "max_seconds": 120},
    "ranking": {"weights": {"hook": 0.25, "clarity": 0.2, "payoff": 0.25, "context": 0.1, "relevance": 0.2}},
}


def test_transparent_score_is_deterministic_and_bounded():
    text = "Listen, Jamie Winter tells this Open Mic roast. And then the whole room erupts in laughter!"
    first = score_candidate(0, 30000, text, PROFILE)
    second = score_candidate(0, 30000, text, PROFILE)
    assert first == second
    assert 0 <= first.overall_score <= 100
    assert "Deterministic rule score" in first.rationale
    validate_candidate(first.as_record(), 60000)


def test_ranking_produces_distinct_segment_boundary_variants():
    segments = [
        {"start_ms": 0, "end_ms": 14500, "text": "Listen, Jamie starts a story about the Open Mic panel."},
        {"start_ms": 15000, "end_ms": 29500, "text": "Alex gives him context and sets up the regular for a roast."},
        {"start_ms": 30000, "end_ms": 44500, "text": "Jamie turns it around with a surprising answer."},
        {"start_ms": 45000, "end_ms": 60000, "text": "And then the room erupts in laughter!"},
    ]
    ranked = rank_segment_windows(segments, PROFILE)
    assert len(ranked) >= 3
    assert len({(item.start_ms, item.end_ms) for item in ranked}) == len(ranked)


def test_candidate_validation_rejects_out_of_range_score():
    record = score_candidate(0, 30000, "A complete setup. Then a payoff!", PROFILE).as_record()
    record["payoff_score"] = 101
    with pytest.raises(ValidationError):
        validate_candidate(record, 60000)


def test_hook_and_relevance_terms_match_complete_words_or_phrases():
    assert contains_term("Have you ever seen this guy?", "ever") is True
    assert contains_term("There are Nazis everywhere", "ever") is False
    assert contains_term("Here's the point", "here's") is True
    assert contains_term("There's the point", "here's") is False
    assert contains_term("Look at this", "look") is True
    assert contains_term("I was looking around", "look") is False


def test_editorial_title_skips_weak_opening_and_uses_complete_thought():
    title = candidate_title("And so, you know, we arrived. Have you ever seen a dog run a comedy club?")
    assert title == "Have you ever seen a dog run a comedy"


def test_candidate_can_be_created_directly_from_transcript_range(tmp_path):
    db = Database(tmp_path / "manual-candidate.sqlite")
    db.migrate()
    db.execute(
        """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height)
           VALUES ('src-manual','C:/fixture.mp4','fixture.mp4','.mp4',10,'abc',60000,1920,1080)"""
    )
    db.execute(
        """INSERT INTO transcripts(id,source_id,engine,model,language,text)
           VALUES ('tr-manual','src-manual','local','test','en','Listen to this complete joke.')"""
    )
    for ordinal, (text, start, end) in enumerate([
        ("Listen", 10000, 10400), ("to", 10400, 10600), ("this", 10600, 10900),
        ("complete", 10900, 11400), ("joke.", 11400, 12000),
    ]):
        db.execute(
            """INSERT INTO transcript_words(id,transcript_id,ordinal,start_ms,end_ms,text,normalized_text,confidence)
               VALUES (?,?,?,?,?,?,?,?)""",
            (f"word-{ordinal}", "tr-manual", ordinal, start, end, text, text.lower(), .95),
        )
    created = CandidateService(db).create_from_transcript_range(
        "src-manual", "profile-comedy", 10000, 12000,
    )
    assert created["title"] == "Listen to this complete joke"
    assert created["transcript_excerpt"] == "Listen to this complete joke."
    assert created["rationale"].startswith("Created from project transcript.")
    assert created["start_ms"] == 10000 and created["end_ms"] == 12000
    assert created["run_id"] is None


def test_clips_created_during_an_auto_clip_run_form_a_standalone_batch(tmp_path):
    db = Database(tmp_path / "run-batch-candidate.sqlite")
    db.migrate()
    db.execute(
        """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height)
           VALUES ('src-run','C:/fixture.mp4','fixture.mp4','.mp4',10,'abc',60000,1920,1080)"""
    )
    db.execute(
        """INSERT INTO transcripts(id,source_id,engine,model,language,text)
           VALUES ('tr-run','src-run','local','test','en','Listen to this complete joke.')"""
    )
    for ordinal, (text, start, end) in enumerate([
        ("Listen", 10000, 10400), ("to", 10400, 10600), ("this", 10600, 10900),
        ("complete", 10900, 11400), ("joke.", 11400, 12000),
    ]):
        db.execute(
            """INSERT INTO transcript_words(id,transcript_id,ordinal,start_ms,end_ms,text,normalized_text,confidence)
               VALUES (?,?,?,?,?,?,?,?)""",
            (f"word-{ordinal}", "tr-run", ordinal, start, end, text, text.lower(), .95),
        )
    service = CandidateService(db)
    baseline = service.create_from_transcript_range("src-run", "profile-comedy", 10000, 12000)

    payload = json.dumps({"profile_id": "profile-comedy", "target_stage": "codex_auto_clip"})
    db.execute(
        """INSERT INTO processing_jobs(id,kind,source_id,status,stage,progress,payload_json)
           VALUES ('job-run-1','process_source','src-run','running','Auto Clip',0.9,?)""",
        (payload,),
    )
    first_run = service.create_from_transcript_range("src-run", "profile-comedy", 10000, 12000)
    assert first_run["run_id"] == "job-run-1"
    # Run-created clips stay hidden drafts until the pipeline finishes them.
    assert first_run["building"] == 1
    assert baseline["building"] == 0
    # The same moment picked by a fresh run is a NEW clip, not an update of an
    # earlier batch's clip.
    assert first_run["id"] != baseline["id"]

    db.execute("UPDATE processing_jobs SET status='completed' WHERE id='job-run-1'")
    db.execute(
        """INSERT INTO processing_jobs(id,kind,source_id,status,stage,progress,payload_json)
           VALUES ('job-run-2','process_source','src-run','running','Auto Clip',0.9,?)""",
        (payload,),
    )
    second_run = service.create_from_transcript_range("src-run", "profile-comedy", 10000, 12000)
    assert second_run["run_id"] == "job-run-2"
    assert second_run["id"] not in {baseline["id"], first_run["id"]}


def test_transcript_clip_can_freeze_an_explicit_non_default_template(tmp_path):
    db = Database(tmp_path / "manual-template-candidate.sqlite")
    db.migrate()
    template = TemplateService(db).create(
        "profile-comedy",
        "Explicit 50/50",
        {
            "output": {"format": "portrait_9_16", "fps": 30},
            "captions": {},
            "layout": {"mode": "split_50_50", "x": 0.14, "y": 0.5, "zoom": 1},
            "export": {},
        },
    )
    db.execute(
        """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height)
           VALUES ('src-explicit','C:/fixture.mp4','fixture.mp4','.mp4',10,'abc',60000,1920,1080)"""
    )
    db.execute(
        """INSERT INTO transcripts(id,source_id,engine,model,language,text)
           VALUES ('tr-explicit','src-explicit','local','test','en','A complete exchange with a payoff.')"""
    )
    db.execute(
        """INSERT INTO transcript_words(id,transcript_id,ordinal,start_ms,end_ms,text,normalized_text,confidence)
           VALUES ('word-explicit','tr-explicit',0,10000,12000,'A complete exchange with a payoff.','a complete exchange with a payoff',.95)"""
    )

    created = CandidateService(db).create_from_transcript_range(
        "src-explicit", "profile-comedy", 10000, 12000, template["id"],
    )

    assert created["template_id"] == template["id"]
    assert '"split_50_50"' in created["template_snapshot_json"]


def test_caption_only_clip_preserves_the_whole_source_and_uses_only_caption_style(tmp_path):
    db = Database(tmp_path / "caption-only-candidate.sqlite")
    db.migrate()
    db.execute(
        """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height,fps_num,fps_den)
           VALUES ('src-caption','C:/finished-reel.mp4','finished-reel.mp4','.mp4',10,'caption-hash',32000,720,1280,30,1)"""
    )
    db.execute(
        """INSERT INTO transcripts(id,source_id,engine,model,language,text)
           VALUES ('tr-caption','src-caption','local','test','en','This finished clip keeps its existing edit.')"""
    )
    for ordinal, text in enumerate("This finished clip keeps its existing edit".split()):
        start = ordinal * 500
        db.execute(
            """INSERT INTO transcript_words(id,transcript_id,ordinal,start_ms,end_ms,text,normalized_text,confidence)
               VALUES (?,?,?,?,?,?,?,?)""",
            (f"caption-word-{ordinal}", "tr-caption", ordinal, start, start + 400, text, text.lower(), .98),
        )
    snapshot = CandidateService(db).resolve_template_snapshot("profile-comedy")
    created = CandidateService(db).create_from_transcript_range(
        "src-caption", "profile-comedy", 0, 32000,
        template_snapshot=snapshot, caption_only=True,
    )

    frozen = json.loads(created["template_snapshot_json"])
    assert frozen["config"]["caption_only"] is True
    assert set(frozen["config"]) == {"caption_only", "captions", "export"}
    assert created["title"] == "finished-reel"
    timeline, revision = TimelineService(db).get_or_create(created["id"])
    assert revision == 1
    assert timeline["clip_start"] == 0 and timeline["clip_end"] == 32
    assert timeline["cuts"] == [] and timeline["volume"] == 1
    assert timeline["layout"] == "center" and timeline["crop"] == {"x": .5, "y": .5, "zoom": 1.0}
    assert timeline["output"] == {"format": "source", "width": 720, "height": 1280, "fps": 30}
    assert timeline["captions"]["words"]


def test_auto_reframe_clip_forces_portrait_and_keeps_only_caption_export_and_camera_defaults(tmp_path):
    db = Database(tmp_path / "auto-reframe-candidate.sqlite")
    db.migrate()
    db.execute(
        """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height,fps_num,fps_den)
           VALUES ('src-auto','C:/finished-wide.mp4','finished-wide.mp4','.mp4',10,'auto-hash',12000,1920,1080,25,1)"""
    )
    db.execute(
        """INSERT INTO transcripts(id,source_id,engine,model,language,text)
           VALUES ('tr-auto','src-auto','local','test','en','A finished wide clip ready for vertical reframing.')"""
    )
    for ordinal, text in enumerate("A finished wide clip ready for vertical reframing".split()):
        start = ordinal * 500
        db.execute(
            """INSERT INTO transcript_words(id,transcript_id,ordinal,start_ms,end_ms,text,normalized_text,confidence)
               VALUES (?,?,?,?,?,?,?,?)""",
            (f"auto-word-{ordinal}", "tr-auto", ordinal, start, start + 400, text, text.lower(), .98),
        )
    snapshot = CandidateService(db).resolve_template_snapshot("profile-comedy")
    created = CandidateService(db).create_from_transcript_range(
        "src-auto", "profile-comedy", 0, 12000,
        template_snapshot=snapshot, auto_reframe=True,
    )

    frozen = json.loads(created["template_snapshot_json"])
    assert frozen["config"]["auto_reframe"] is True
    assert set(frozen["config"]) == {"auto_reframe", "captions", "export", "output", "layout"}
    assert frozen["config"]["output"] | {"width": 1080, "height": 1920} == frozen["config"]["output"]
    assert frozen["config"]["layout"] == {"mode": "center", "x": .5, "y": .5, "zoom": 1.0}
    assert created["title"] == "finished-wide"
    timeline, revision = TimelineService(db).get_or_create(created["id"])
    assert revision == 1
    assert timeline["clip_start"] == 0 and timeline["clip_end"] == 12
    assert timeline["output"] == {"format": "portrait_9_16", "width": 1080, "height": 1920, "fps": 30}
    assert timeline["layout"] == "center" and timeline["crop"] == {"x": .5, "y": .5, "zoom": 1.0}
    assert timeline["captions"]["words"]
