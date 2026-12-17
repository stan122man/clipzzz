from __future__ import annotations

import copy
import json
from dataclasses import replace
from pathlib import Path

import pytest

from backend.app.config import AppConfig
from backend.app.db import Database
from backend.app.services.caption_polish import CaptionPolishService, merge_captions, caption_baseline
from backend.app.services.caption_quality import quality_report, align_result, uncovered_speech
from backend.app.services.transcription import TranscriptionService, TranscriptResult, TranscriptSegment, TranscriptWord, TranscriptionError
from backend.app.services.timelines import TimelineService, RevisionConflict
from backend.app.services.candidates import CandidateService


@pytest.fixture
def context(tmp_path):
    config = AppConfig(tmp_path, tmp_path / "test.db", tmp_path / "cache", tmp_path / "output", tmp_path / "dist")
    db = Database(config.database_path)
    db.migrate()
    db.execute("INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height) VALUES ('src-test',?,'test.mp4','.mp4',7,'test',3000,1920,1080)", (str(tmp_path / "test.mp4"),))
    result = TranscriptResult("test", "test", "en", "Carin says hello", [TranscriptSegment(0, 0, 2500, "Carin says hello")], [TranscriptWord(i, i*700, i*700+500, text, text.lower(), .9) for i, text in enumerate(["Carin", "says", "hello"])], {})
    service = TranscriptionService(db, config)
    service.persist_result("src-test", result)
    return db, config, service, result


def test_replace_archives_transcript_and_does_not_reuse_word_identity(context):
    db, _, service, result = context
    before = db.query_one("SELECT * FROM transcripts")
    ids = {w["id"] for w in db.query_all("SELECT * FROM transcript_words")}
    service.persist_result("src-test", result, expected=before)
    archived = json.loads(db.query_one("SELECT * FROM transcript_history")["snapshot_json"])
    assert archived["transcript"] == before
    assert {w["id"] for w in archived["transcript_words"]} == ids
    assert not ids.intersection(w["id"] for w in db.query_all("SELECT * FROM transcript_words"))


def test_replacement_child_lookups_use_indexes(context):
    db, _, _, _ = context
    plan = db.query_all("EXPLAIN QUERY PLAN SELECT rowid FROM transcript_words WHERE segment_id=?", ("segment",))
    assert "idx_words_segment" in str(plan) and "SCAN transcript_words" not in str(plan)
    assert "idx_caption_corrections_word" in str(db.query_all("EXPLAIN QUERY PLAN SELECT rowid FROM caption_corrections WHERE word_id=?", ("word",)))


def test_source_replacement_keeps_saved_clip_script_and_timeline(context):
    from backend.app.services.operations import StudioOperations
    db, _, service, result = context
    candidate = CandidateService(db).create_from_transcript_range("src-test", "profile-comedy", 0, 2500)
    timeline, _ = TimelineService(db).get_or_create(candidate["id"])
    old_ids = [w["id"] for w in timeline["captions"]["words"]]
    saved = db.query_all("SELECT * FROM edit_timelines")
    service.persist_result("src-test", result)
    operations = object.__new__(StudioOperations)
    operations.db = db
    script = operations._saved_clip_script("src-test", timeline, [])
    assert [w["id"] for w in script] == old_ids
    assert db.query_all("SELECT * FROM edit_timelines") == saved


def test_changed_transcript_cannot_be_overwritten(context):
    db, _, service, result = context
    before = db.query_one("SELECT * FROM transcripts")
    db.execute("UPDATE transcripts SET text='human changed this'")
    with pytest.raises(TranscriptionError, match="changed"):
        service.persist_result("src-test", result, expected=before)
    assert db.query_one("SELECT text FROM transcripts")["text"] == "human changed this"
    assert db.query_all("SELECT * FROM transcript_history") == []


def test_concurrent_first_transcription_is_not_overwritten(context):
    _, _, service, result = context
    with pytest.raises(TranscriptionError, match="changed"):
        service.persist_result("src-test", result, expected=None)


def test_cancelled_replacement_rolls_back_archive_and_words(context):
    db, _, service, result = context
    original = db.query_all("SELECT * FROM transcript_words")
    calls = [0]
    def cancelled():
        calls[0] += 1
        return calls[0] >= 3
    from backend.app.services.media import CancelledError
    with pytest.raises(CancelledError):
        service.persist_result("src-test", result, cancelled)
    assert db.query_all("SELECT * FROM transcript_words") == original
    assert db.query_all("SELECT * FROM transcript_history") == []


def test_empty_recognition_keeps_existing_transcript(context, monkeypatch):
    db, _, service, result = context
    monkeypatch.setattr(service, "recognize_source", lambda *a, **kw: replace(result, words=[], segments=[], text=""))
    with pytest.raises(TranscriptionError, match="empty"):
        service.transcribe_source("src-test", Path("audio.wav"), "profile-comedy")
    assert db.query_one("SELECT text FROM transcripts")["text"] == result.text


def test_merge_preserves_corrections_hidden_words_cuts_and_camera(context):
    _, _, _, result = context
    baseline = [{"id": str(i), "text": w.text, "originalText": w.text, "start": w.start_ms/1000, "end": w.end_ms/1000, "lineBreakAfter": False} for i,w in enumerate(result.words)]
    timeline = {"clip_start": 0, "clip_end": 3, "cuts": [{"start": .6, "end": .8}], "camera_scenes": [{"crop": {"x": .3}}], "captions": {"style": {"fontSize": 64}, "words": [dict(baseline[0], text="Karin"), baseline[2]]}}
    snapshot = copy.deepcopy(timeline)
    merged, count = merge_captions(timeline, baseline, result.words)
    assert count == 2
    assert [w["text"] for w in merged["captions"]["words"]] == ["Karin", "hello"]
    assert merged["cuts"] == timeline["cuts"] and merged["camera_scenes"] == timeline["camera_scenes"]
    assert timeline == snapshot


def test_quality_flags_are_not_an_accuracy_percentage():
    report = quality_report([TranscriptWord(0, 100, 100, "word", "word", .1)])
    assert report["review_count"] == 1
    assert "very short timing" in report["issues"][0]["reasons"]
    assert "accuracy" not in report


def test_hyphenated_fragments_join_without_inventing_new_timing(context):
    from backend.app.services.transcription import join_word_fragments
    _, _, _, result = context
    fragments = [TranscriptWord(0, 0, 250, "high", "high", .9), TranscriptWord(1, 250, 700, "-end", "end", .8)]
    joined = join_word_fragments(replace(result, words=fragments))
    assert len(joined.words) == 1
    assert joined.words[0].text == "high-end"
    assert (joined.words[0].start_ms, joined.words[0].end_ms, joined.words[0].confidence) == (0, 700, .8)
    assert join_word_fragments(joined).words == joined.words


def test_coverage_flags_possible_missing_speech_without_inventing_words():
    words = [TranscriptWord(0, 1000, 1500, "hello", "hello", .9)]
    assert uncovered_speech(words, [(1.0, 1.5)]) == []
    gaps = uncovered_speech(words, [(1.0, 3.0)])
    assert len(gaps) == 1 and gaps[0]["start"] == 1.62
    assert gaps[0]["text"] == "Possible missing speech"


def test_gentle_context_does_not_force_vocabulary_as_hotwords(context, monkeypatch):
    db, _, service, result = context
    class Adapter:
        def transcribe(self, source_path, audio_path, initial_prompt=None, hotwords=None):
            assert initial_prompt and initial_prompt.startswith("Karin Cooper")
            assert hotwords is None
            return result
    profile = json.loads(db.query_one("SELECT config_json FROM page_profiles")["config_json"])
    profile["known_names"] = ["Karin Cooper"]
    db.execute("UPDATE page_profiles SET config_json=?", (json.dumps(profile),))
    monkeypatch.setattr(service, "_adapter", lambda path: Adapter())
    output = service.recognize_source("src-test", Path("audio.wav"), "profile-comedy")
    assert output.metadata["strong_hotwords_used"] is False


def test_script_snapshot_keeps_hidden_words_after_polish(context):
    _, _, _, result = context
    baseline = [{"id": str(i), "text": w.text, "originalText": w.text, "start": w.start_ms/1000, "end": w.end_ms/1000, "lineBreakAfter": False} for i,w in enumerate(result.words)]
    timeline = {"clip_start": 0, "clip_end": 3, "captions": {"style": {}, "words": [baseline[0], baseline[2]]}}
    merged, _ = merge_captions(timeline, baseline, result.words)
    assert [w["text"] for w in merged["captions"]["scriptWords"]] == ["Carin", "says", "hello"]
    assert [w["text"] for w in merged["captions"]["words"]] == ["Carin", "hello"]
    second, count = merge_captions(merged, merged["captions"]["scriptWords"], result.words)
    assert count == 1
    assert [w["text"] for w in second["captions"]["words"]] == ["Carin", "hello"]


def test_restored_caption_version_uses_its_own_word_generation(context):
    _, _, _, result = context
    baseline = [{"id": str(i), "text": w.text, "originalText": w.text, "start": w.start_ms/1000, "end": w.end_ms/1000, "lineBreakAfter": False} for i,w in enumerate(result.words)]
    original = {"clip_start": 0, "clip_end": 3, "captions": {"style": {}, "words": baseline}}
    polished, _ = merge_captions(original, caption_baseline(original, original), result.words)
    assert caption_baseline(polished, original) == polished["captions"]["scriptWords"]
    restored = copy.deepcopy(original)
    rerun, protected = merge_captions(restored, caption_baseline(restored, original), result.words)
    assert protected == 0
    assert [w["text"] for w in rerun["captions"]["words"]] == ["Carin", "says", "hello"]


def test_missing_alignment_runtime_fails_without_claiming_success(context, monkeypatch):
    _, config, _, result = context
    monkeypatch.setenv("STANLEY_ALIGNMENT_PYTHON", str(config.data_dir / "missing-python"))
    with pytest.raises(TranscriptionError, match="runtime"):
        align_result(result, Path("audio.wav"), config, lambda: False)


def test_crossing_alignment_falls_back_without_reordering_words(context, monkeypatch):
    import sys
    from backend.app.services import caption_quality
    _, config, _, result = context
    monkeypatch.setenv("STANLEY_ALIGNMENT_PYTHON", sys.executable)
    class Process:
        returncode = 0
        def __init__(self, args, **kwargs):
            output = {"word_segments": [{"word": "Carin", "start": .2, "end": .3}, {"word": "says", "start": .1, "end": .4}, {"word": "hello", "start": 1.5, "end": 1.9}]}
            Path(args[-1]).write_text(json.dumps(output), encoding="utf-8")
        def wait(self, **kwargs): return 0
        def poll(self): return 0
    monkeypatch.setattr(caption_quality.subprocess, "Popen", Process)
    aligned = align_result(result, Path("audio.wav"), config, lambda: False)
    assert [w.start_ms for w in aligned.words] == [0, 700, 1500]
    assert [w.text for w in aligned.words] == ["Carin", "says", "hello"]
    assert aligned.metadata["alignment"]["unaligned_ordinals"] == [0, 1]


@pytest.mark.parametrize("timing_only", [False, True])
def test_http_polish_deduplicates_and_applies_a_revision(context, monkeypatch, timing_only):
    import threading
    import time
    from fastapi.testclient import TestClient
    from backend.app.main import create_app
    db, config, _, _ = context
    candidate = CandidateService(db).create_from_transcript_range("src-test", "profile-comedy", 0, 2500)
    timeline, revision = TimelineService(db).get_or_create(candidate["id"])
    modified = copy.deepcopy(timeline)
    modified["captions"]["words"][0]["text"] = "Karin"
    gate = threading.Event()
    calls = []
    mode = timing_only
    def prepare(self, candidate_id, cancelled, progress, *, timing_only=False):
        assert timing_only == mode
        calls.append(candidate_id)
        assert gate.wait(4)
        return {"candidate_id": candidate_id, "base_revision": revision, "timeline": modified}
    monkeypatch.setattr(CaptionPolishService, "prepare", prepare)
    with TestClient(create_app(config)) as client:
        route = f"/api/candidates/{candidate['id']}/captions/polish"
        post_route = route + ("?timing_only=true" if timing_only else "")
        try:
            response = client.post(post_route)
            assert response.status_code == 202
            job = response.json()["id"]
            assert client.post(post_route).json()["id"] == job
        finally:
            gate.set()
        for _ in range(100):
            state = client.get(f"{route}/{job}").json()
            if state["status"] == "completed": break
            time.sleep(.02)
        assert state["status"] == "completed"
        assert calls == [candidate["id"]]
        assert client.post(f"{route}/{job}/apply").status_code == 200
        assert TimelineService(db).get_or_create(candidate["id"])[1] == revision + 1
        assert client.post(f"{route}/{job}/apply").status_code == 409
        assert client.get(f"/api/candidates/not-this-clip/captions/polish/{job}").status_code == 400


def test_apply_is_reversible_and_rejects_concurrent_edits(context):
    db, config, transcription, result = context
    candidate = CandidateService(db).create_from_transcript_range("src-test", "profile-comedy", 0, 2500)
    timelines = TimelineService(db)
    timeline, revision = timelines.get_or_create(candidate["id"])
    modified = copy.deepcopy(timeline)
    modified["captions"]["words"][0]["text"] = "Karin"
    payload = {"candidate_id": candidate["id"], "base_revision": revision, "timeline": modified}
    db.execute("INSERT INTO processing_jobs(id,source_id,kind,status,result_json) VALUES ('job-test','src-test','polish_captions','completed',?)", (json.dumps(payload),))
    service = CaptionPolishService(db, None, transcription, timelines)
    applied = service.apply(candidate["id"], "job-test")
    assert applied["revision"] == revision + 1
    assert timelines.get_or_create(candidate["id"])[0]["captions"]["words"][0]["text"] == "Karin"
    with pytest.raises(RevisionConflict):
        service.apply(candidate["id"], "job-test")
    timelines.restore_revision(candidate["id"], revision)
    assert timelines.get_or_create(candidate["id"])[0]["captions"]["words"][0]["text"] == "Carin"


def test_polish_preserves_manually_inserted_words():
    word = {"id": "manual-test", "text": "missing", "originalText": "missing", "start": 1., "end": 1.5, "lineBreakAfter": False}
    timeline = {"clip_start": 0., "clip_end": 3., "captions": {"words": [word], "scriptWords": [word]}}
    updated, protected = merge_captions(timeline, [word], [TranscriptWord(0, 1000, 1500, "wrong", "wrong", .9)])
    assert updated["captions"]["words"] == [word]
    assert protected == 1


def test_standard_import_checks_pause_timing_but_explicit_opt_out_skips(context, monkeypatch):
    from backend.app.services import caption_quality
    _, _, service, result = context
    result = replace(result, engine='faster-whisper')
    class Adapter:
        def transcribe(self, *args, **kwargs): return result
    monkeypatch.setattr(service, '_adapter', lambda path: Adapter())
    calls = []
    def repair(value, *args):
        calls.append(value)
        return replace(value, metadata={**value.metadata, 'pause_timing': {'checked': True}})
    monkeypatch.setattr(caption_quality, 'repair_pause_timings', repair)
    repaired = service.recognize_source('src-test', Path('audio.wav'), 'profile-comedy')
    assert repaired.metadata['pause_timing']['checked'] is True
    service.recognize_source('src-test', Path('audio.wav'), 'profile-comedy', align_words=False)
    assert len(calls) == 1


def test_quality_polish_falls_back_gracefully_when_alignment_runtime_is_not_installed(context, monkeypatch):
    from backend.app.services import caption_quality
    _, config, service, result = context
    result = replace(result, engine="faster-whisper")
    class Adapter:
        def transcribe(self, *args, **kwargs): return result
    monkeypatch.setattr(service, "_adapter", lambda path: Adapter())
    monkeypatch.setenv("STANLEY_ALIGNMENT_PYTHON", str(config.data_dir / "not-installed-python"))
    monkeypatch.setattr(caption_quality, "repair_pause_timings", lambda value, *args: value)
    monkeypatch.setattr(caption_quality, "audit_audio", lambda value, *args: {"word_count": len(value.words), "review_count": 0, "issues": []})

    polished = service.recognize_source("src-test", Path("audio.wav"), "profile-comedy", quality=True)

    assert [w.text for w in polished.words] == ["Carin", "says", "hello"]
    assert "not installed" in str(polished.metadata.get("alignment_skipped") or "").lower()
