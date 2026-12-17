from __future__ import annotations

import json
import copy
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend.app.config import AppConfig
from backend.app.db import Database
from backend.app.main import create_app
from backend.app.services.candidates import CandidateService
from backend.app.services.jobs import JobError, JobManager, UnreliableSpeakerEvidence, _speaker_job_error, _save_auto_reframe
from backend.app.services.timelines import RevisionConflict
from backend.app.services.templates import TemplateService


def test_reframe_save_keeps_caption_text_and_music_edits_made_during_analysis():
    base = {"layout": "center", "output": {"format": "portrait_9_16"},
            "camera_scenes": [], "crop_keyframes": [], "captions": {"enabled": True}}
    proposed = {**base, "camera_scenes": [{"id": "detected-shot"}]}
    latest = {**base, "captions": {"enabled": False}, "text_style": {"outline": 3},
              "music_tracks": [{"id": "song", "volume": .3}]}
    saves = []
    def save(cid, value, **options):
        saves.append((copy.deepcopy(value), options))
        if options['expected_revision'] == 1:
            raise RevisionConflict('timeline changed')
        return value, 3
    svc = SimpleNamespace(save=save, get_or_create=lambda _: (latest, 2))
    saved, rev = _save_auto_reframe(svc, 'clip', base, proposed, 1)
    assert rev == 3 and len(saves) == 2
    assert saved['captions'] == latest['captions']
    assert saved['text_style'] == latest['text_style']
    assert saved['music_tracks'] == latest['music_tracks']
    assert saved['camera_scenes'] == proposed['camera_scenes']


@pytest.mark.parametrize('field,value', [('cuts', [{'start': 1, 'end': 2}]),
    ('crop', {'x': .8}), ('camera_scenes', [{'id': 'manual'}]), ('clip_end', 5),
    ('layout', 'split_50_50'), ('output', {'format': 'landscape_16_9'})])
def test_reframe_save_never_overwrites_concurrent_timing_or_camera_edits(field, value):
    base = {'layout': 'center', 'output': {}, 'camera_scenes': [], 'crop_keyframes': []}
    calls = []
    def save(*args, **kwargs):
        calls.append(kwargs)
        raise RevisionConflict('timeline changed')
    svc = SimpleNamespace(save=save, get_or_create=lambda _: ({**base, field: value}, 2))
    with pytest.raises(RevisionConflict):
        _save_auto_reframe(svc, 'clip', base, base, 1)
    assert len(calls) == 1


class RecordingMedia:
    def __init__(self, db: Database, root) -> None:
        self.db = db
        self.root = root
        self.calls: list[str] = []

    def create_proxy(self, source_id, cancelled, upgrade=False) -> None:
        assert not cancelled()
        self.calls.append("proxy")
        self.db.execute("UPDATE sources SET proxy_path=? WHERE id=?", (str(self.root / f"{source_id}.proxy.mp4"), source_id))

    def extract_audio(self, source_id, cancelled):
        assert not cancelled()
        self.calls.append("audio")
        return self.root / f"{source_id}.wav"

    def create_waveform(self, source_id, audio, cancelled) -> None:
        assert audio.suffix == ".wav" and not cancelled()
        self.calls.append("waveform")

    def verify_source_sha(self, source_id, cancelled) -> None:
        assert not cancelled()
        self.calls.append("verify")

    def read_source(self, source_id):
        return self.db.query_one("SELECT * FROM sources WHERE id=?", (source_id,))


class RecordingTranscription:
    def __init__(self, calls: list[str]) -> None:
        self.calls = calls

    def transcribe_source(self, source_id, audio, profile_id, cancelled, progress=lambda _: None):
        assert audio.suffix == ".wav" and profile_id == "profile-comedy" and not cancelled()
        self.calls.append("transcript")
        progress(.5)
        progress(.501)
        progress(1.0)
        return {"id": f"transcript-{source_id}", "metadata_json": "{}"}


class RecordingCandidates:
    def __init__(self, calls: list[str]) -> None:
        self.calls = calls

    def generate_clip_candidates(self, source_id, profile_id, template_snapshot=None):
        assert profile_id == "profile-comedy"
        assert template_snapshot is None
        self.calls.append("candidates")
        return [{"id": f"clip-{source_id}"}]

    def create_from_transcript_range(self, source_id, profile_id, start_ms, end_ms, **options):
        assert profile_id == "profile-comedy"
        assert start_ms == 0 and end_ms == 1000
        if options["auto_reframe"]:
            assert options["caption_only"] is False
            self.calls.append("auto_reframe")
            return {"id": f"clip-auto-{source_id}"}
        assert options["caption_only"] is True
        self.calls.append("caption_clip")
        return {"id": f"clip-caption-{source_id}"}


class RecordingTimelines:
    def __init__(self, calls: list[str]) -> None:
        self.calls = calls
        self.saved = None

    def get_or_create(self, candidate_id):
        assert candidate_id.startswith("clip-auto-")
        self.calls.append("timeline")
        return {
            "clip_start": 0.0,
            "clip_end": 1.0,
            "layout": "center",
            "crop": {"x": .5, "y": .5, "zoom": 1.0},
            "crop_keyframes": [],
            "volume": 1.0,
            "cuts": [],
            "output": {"format": "portrait_9_16", "width": 1080, "height": 1920, "fps": 30},
            "export": {"quality": 19, "folderTemplate": "{profile}", "filenameTemplate": "{candidate}.mp4"},
            "captions": {"words": [], "style": {}},
            "keep_pauses": True,
        }, 1

    def save(self, candidate_id, timeline, **options):
        assert candidate_id.startswith("clip-auto-")
        assert options["actor"] == "system" and options["expected_revision"] == 1
        assert timeline["output"]["width"] == 1080 and timeline["output"]["height"] == 1920
        assert [scene["id"] for scene in timeline["camera_scenes"]] == ["scene-one", "scene-two"]
        assert timeline["camera_scenes"][0]["end"] == timeline["camera_scenes"][1]["start"] == .5
        self.saved = timeline
        self.calls.append("save")
        return timeline, 2


class RecordingCropSuggestions:
    def __init__(self, calls: list[str]) -> None:
        self.calls = calls

    def suggest(self, candidate_id, timeline, **options):
        assert candidate_id.startswith("clip-auto-")
        assert timeline["layout"] == "center"
        assert {key: value for key, value in options.items() if key != "use_speaker_evidence"} == {"focus": "auto", "movement_speed": "smooth"}
        self.calls.append("tracking")
        return {
            "tracking_usable": True,
            "scenes": [
                {"id": "scene-one", "start": 0, "end": .5, "crop": {"x": .25, "y": .5, "zoom": 1}},
                {"id": "scene-two", "start": .5, "end": 1, "crop": {"x": .75, "y": .5, "zoom": 1}},
            ],
            "keyframes": [
                {"id": "frame-one", "time": .1, "x": .25, "y": .5, "zoom": 1},
                {"id": "frame-two", "time": .6, "x": .75, "y": .5, "zoom": 1},
            ],
        }


@pytest.mark.parametrize("unreliable_voices", [False, True])
def test_processing_targets_stop_at_their_promised_durable_stage(tmp_path, monkeypatch, unreliable_voices):
    db = Database(tmp_path / "targets.sqlite")
    db.migrate()
    media = RecordingMedia(db, tmp_path)
    transcription = RecordingTranscription(media.calls)
    candidates = RecordingCandidates(media.calls)
    timelines = RecordingTimelines(media.calls)
    crop_suggestions = RecordingCropSuggestions(media.calls)
    manager = JobManager(
        db, media, transcription, candidates, None, max_workers=1,
        timelines=timelines, crop_suggestions=crop_suggestions,
    )
    if unreliable_voices:
        db.execute("""UPDATE page_profiles SET config_json=json_set(config_json, '$.speaker_chunks', json('true'))
                      WHERE id='profile-comedy'""")
        def unreliable(*args, **kwargs):
            raise UnreliableSpeakerEvidence("The clip's voice count is unreliable")
        manager.ensure_clip_speaker_evidence = unreliable
    reports = []
    original_set = manager._set

    def record_progress(job_id, **values):
        reports.append(values)
        original_set(job_id, **values)

    monkeypatch.setattr(manager, "_set", record_progress)
    try:
        expected = {
            # The proxy target repairs every cheap media derivative (playback,
            # waveform lane) without re-running transcription.
            "proxy": ["proxy", "audio", "waveform", "verify"],
            "transcript": ["proxy", "audio", "waveform", "transcript", "verify"],
            "candidates": ["proxy", "audio", "waveform", "transcript", "candidates", "verify"],
            "caption_clip": ["proxy", "audio", "waveform", "transcript", "caption_clip", "verify"],
            "auto_reframe": ["proxy", "audio", "waveform", "transcript", "auto_reframe", "timeline", "tracking", "save", "verify"],
            "codex_auto_clip": ["proxy", "audio", "waveform", "transcript", "codex", "verify"],
        }
        manager.codex_auto_clip_runner = lambda **kwargs: (
            media.calls.append("codex") or {"candidate_count": 3, "created_count": 3, "codex_session_id": "chat-auto"}
        )
        for target, calls in expected.items():
            source_id = f"source-{target}"
            job_id = f"job-{target}"
            db.execute(
                """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height,status)
                VALUES (?,?,?,?,?,?,?,?,?,'processing')""",
                (source_id, str(tmp_path / f"{source_id}.mp4"), f"{source_id}.mp4", ".mp4", 1, f"hash-{target}", 1000, 1920, 1080),
            )
            db.execute(
                """INSERT INTO processing_jobs(id,source_id,kind,status,payload_json)
                VALUES (?,?,'process_source','running',?)""",
                (job_id, source_id, json.dumps({
                    "profile_id": "profile-comedy",
                    "target_stage": target,
                    **({"template_snapshot": {"id": "template-comic-clean-pop"}} if target == "codex_auto_clip" else {}),
                })),
            )
            media.calls.clear()
            reports.clear()
            manager._run_pipeline(job_id, manager.get_job(job_id))
            assert media.calls == calls
            if target != "proxy":
                speech = [item for item in reports if str(item.get("stage", "")).startswith("Transcribing speech")]
                assert speech == [{"stage": "Transcribing speech — 50% of episode", "progress": .6}]
                assert {"stage": "Checking word timings and saving transcript", "progress": .75} in reports
            completed = manager.get_job(job_id)
            assert completed["status"] == "completed"
            result = json.loads(completed["result_json"])
            assert result["target_stage"] == target
            if target == "proxy":
                assert "transcript_id" not in result and db.query_one("SELECT status FROM sources WHERE id=?", (source_id,))["status"] == "imported"
            elif target == "transcript":
                assert result["candidate_count"] == 0 and db.query_one("SELECT status FROM sources WHERE id=?", (source_id,))["status"] == "ready"
            elif target == "caption_clip":
                assert result["candidate_id"] == f"clip-caption-{source_id}"
                assert result["candidate_count"] == 1
                assert db.query_one("SELECT status FROM sources WHERE id=?", (source_id,))["status"] == "ready"
            elif target == "auto_reframe":
                assert result["candidate_id"] == f"clip-auto-{source_id}"
                assert result["candidate_count"] == 1
                assert result["scene_count"] == 2 and result["keyframe_count"] == 2
                assert result["tracking_usable"] is True
                assert timelines.saved["layout"] == "center"
                assert bool(result.get("warnings")) == unreliable_voices
                assert ("review speaker changes" in completed["stage"]) == unreliable_voices
                assert db.query_one("SELECT status FROM sources WHERE id=?", (source_id,))["status"] == "ready"
            elif target == "codex_auto_clip":
                assert result["candidate_count"] == 3
                assert result["codex_session_id"] == "chat-auto"
                assert db.query_one("SELECT status FROM sources WHERE id=?", (source_id,))["status"] == "ready"
            else:
                assert result["candidate_count"] == 1 and db.query_one("SELECT status FROM sources WHERE id=?", (source_id,))["status"] == "ready"
    finally:
        manager.shutdown()


def _single_job(db, tmp_path, target: str, *, transcribed: bool):
    source_id, job_id = f"source-{target}", f"job-{target}"
    db.execute(
        """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height,status)
        VALUES (?,?,?,?,?,?,?,?,?,'ready')""",
        (source_id, str(tmp_path / f"{source_id}.mp4"), f"{source_id}.mp4", ".mp4", 1, "hash", 1000, 1920, 1080),
    )
    if transcribed:
        db.execute("INSERT INTO transcripts(id,source_id,engine,model,text) VALUES (?,?, 'faster-whisper','old','old words')",
                   (f"tr-{source_id}", source_id))
    db.execute(
        "INSERT INTO processing_jobs(id,source_id,kind,status,payload_json) VALUES (?,?,'process_source','running',?)",
        (job_id, source_id, json.dumps({"profile_id": "profile-comedy", "target_stage": target})),
    )
    return job_id


def _episode_job(db, tmp_path, name: str, target: str, *, words: int | None, job_status: str = "running", **job_columns):
    """One episode ('processing') and one job for it. words=None: no transcript."""
    source_id, job_id = f"source-{name}", f"job-{name}"
    db.execute(
        """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height,status)
        VALUES (?,?,?,?,?,?,?,?,?,'processing')""",
        (source_id, str(tmp_path / f"{source_id}.mp4"), f"{source_id}.mp4", ".mp4", 1, f"hash-{name}", 1000, 1920, 1080),
    )
    if words is not None:
        db.execute("INSERT INTO transcripts(id,source_id,engine,model,text) VALUES (?,?,'faster-whisper','large-v3','saved words')",
                   (f"tr-{source_id}", source_id))
        for ordinal in range(words):
            db.execute(
                "INSERT INTO transcript_words(id,transcript_id,ordinal,start_ms,end_ms,text,normalized_text) VALUES (?,?,?,?,?,?,?)",
                (f"word-{name}-{ordinal}", f"tr-{source_id}", ordinal, ordinal * 100, ordinal * 100 + 80, "word", "word"),
            )
    payload = {"profile_id": "profile-comedy", "target_stage": target,
               **({"template_snapshot": {"id": "template-comic-clean-pop"}} if target == "codex_auto_clip" else {})}
    columns = {"id": job_id, "source_id": source_id, "kind": "process_source", "status": job_status,
               "payload_json": json.dumps(payload), **job_columns}
    db.execute(
        f"INSERT INTO processing_jobs({','.join(columns)}) VALUES ({','.join('?' for _ in columns)})",
        tuple(columns.values()),
    )
    return source_id, job_id


def _source_status(db, source_id: str) -> str:
    return db.query_one("SELECT status FROM sources WHERE id=?", (source_id,))["status"]


def test_making_clips_from_a_transcribed_episode_reuses_the_saved_transcript(tmp_path):
    db = Database(tmp_path / "reuse.sqlite")
    db.migrate()
    media = RecordingMedia(db, tmp_path)
    manager = JobManager(db, media, RecordingTranscription(media.calls), RecordingCandidates(media.calls), None, max_workers=1)
    manager.codex_auto_clip_runner = lambda **kwargs: media.calls.append("codex") or {"candidate_count": 2}
    try:
        for target, finisher in (("candidates", "candidates"), ("codex_auto_clip", "codex")):
            source_id, job_id = _episode_job(db, tmp_path, f"saved-{target}", target, words=3)
            media.calls.clear()
            manager._run_pipeline(job_id, manager.get_job(job_id))
            # No recognition pass: word ids and speaker labels stay as they were.
            assert media.calls == ["proxy", "audio", "waveform", finisher, "verify"]
            assert json.loads(manager.get_job(job_id)["result_json"])["transcript_id"] == f"tr-{source_id}"
            assert db.query_one("SELECT COUNT(*) AS n FROM transcript_words WHERE transcript_id=?", (f"tr-{source_id}",))["n"] == 3
            assert _source_status(db, source_id) == "ready"

        # A transcript with no words (a damaged first run) is heard again...
        _source, job_id = _episode_job(db, tmp_path, "empty", "candidates", words=0)
        media.calls.clear()
        manager._run_pipeline(job_id, manager.get_job(job_id))
        assert "transcript" in media.calls
        # ...and so is an episode the user explicitly asks to re-transcribe.
        _source, job_id = _episode_job(db, tmp_path, "again", "transcript", words=3)
        media.calls.clear()
        manager._run_pipeline(job_id, manager.get_job(job_id))
        assert media.calls == ["audio", "waveform", "transcript", "verify"]
    finally:
        manager.shutdown()


def test_cancelling_a_job_does_not_leave_its_episode_stuck_processing(tmp_path):
    db = Database(tmp_path / "settle.sqlite")
    db.migrate()
    media = RecordingMedia(db, tmp_path)
    manager = JobManager(db, media, RecordingTranscription(media.calls), RecordingCandidates(media.calls), None, max_workers=1)
    try:
        # Cancelled while waiting or running: the worker settles the episode.
        transcribed, job_a = _episode_job(db, tmp_path, "a", "candidates", words=2, job_status="queued", cancel_requested=1)
        untouched, job_b = _episode_job(db, tmp_path, "b", "candidates", words=None, job_status="queued", cancel_requested=1)
        manager._run(job_a)
        manager._run(job_b)
        assert manager.get_job(job_a)["status"] == manager.get_job(job_b)["status"] == "cancelled"
        assert _source_status(db, transcribed) == "ready"
        assert _source_status(db, untouched) == "imported"
        assert media.calls == []

        # Cancelled while paused: no worker runs, the cancel call settles it.
        paused, job_c = _episode_job(db, tmp_path, "c", "transcript", words=2, job_status="queued")
        manager.pause(job_c)
        assert _source_status(db, paused) == "processing"
        assert manager.cancel(job_c)["status"] == "cancelled"
        assert _source_status(db, paused) == "ready"

        # Another job still waiting for the same episode keeps it 'processing'.
        busy, job_d = _episode_job(db, tmp_path, "d", "candidates", words=2, job_status="queued", cancel_requested=1)
        db.execute(
            "INSERT INTO processing_jobs(id,source_id,kind,status,payload_json) VALUES ('job-d2',?,'process_source','queued','{}')",
            (busy,),
        )
        manager._run(job_d)
        assert _source_status(db, busy) == "processing"
    finally:
        manager.shutdown()


def test_startup_releases_episodes_left_processing_with_no_job_behind_them(tmp_path):
    db = Database(tmp_path / "startup.sqlite")
    db.migrate()
    manager = JobManager(db, None, None, None, None, max_workers=1)
    submitted: list[str] = []
    manager._submit = submitted.append  # type: ignore[method-assign]
    try:
        stuck_ready, _ = _episode_job(db, tmp_path, "stuck-ready", "candidates", words=2, job_status="cancelled")
        stuck_new, _ = _episode_job(db, tmp_path, "stuck-new", "candidates", words=None, job_status="cancelled")
        waiting, waiting_job = _episode_job(db, tmp_path, "waiting", "candidates", words=2, job_status="queued")
        interrupted, interrupted_job = _episode_job(db, tmp_path, "interrupted", "candidates", words=None, job_status="running")
        before = db.query_one("SELECT updated_at FROM sources WHERE id=?", (stuck_ready,))["updated_at"]

        assert manager.recover_pending() == 2
        assert sorted(submitted) == sorted([waiting_job, interrupted_job])
        assert _source_status(db, stuck_ready) == "ready"
        assert _source_status(db, stuck_new) == "imported"
        assert _source_status(db, waiting) == _source_status(db, interrupted) == "processing"
        # Library order (newest change first) is not disturbed by the repair.
        assert db.query_one("SELECT updated_at FROM sources WHERE id=?", (stuck_ready,))["updated_at"] == before
    finally:
        manager.shutdown()


def test_retranscribing_an_episode_does_not_build_a_missing_preview(tmp_path):
    db = Database(tmp_path / "rerun.sqlite")
    db.migrate()
    media = RecordingMedia(db, tmp_path)
    manager = JobManager(db, media, RecordingTranscription(media.calls), RecordingCandidates(media.calls), None, max_workers=1)
    try:
        job_id = _single_job(db, tmp_path, "transcript", transcribed=True)
        manager._run_pipeline(job_id, manager.get_job(job_id))
        assert media.calls == ["audio", "waveform", "transcript", "verify"]
        assert manager.get_job(job_id)["status"] == "completed"
    finally:
        manager.shutdown()


def test_a_busy_database_during_progress_never_escapes_into_recognition(tmp_path, monkeypatch):
    import sqlite3

    db = Database(tmp_path / "busy.sqlite")
    db.migrate()
    media = RecordingMedia(db, tmp_path)
    manager = JobManager(db, media, RecordingTranscription(media.calls), RecordingCandidates(media.calls), None, max_workers=1)
    original_set = manager._set
    busy = {"left": 1}

    def flaky_set(job_id, **values):
        if str(values.get("stage", "")).startswith("Transcribing speech") and busy["left"]:
            busy["left"] -= 1
            raise sqlite3.OperationalError("database is locked")
        original_set(job_id, **values)

    monkeypatch.setattr(manager, "_set", flaky_set)
    try:
        job_id = _single_job(db, tmp_path, "transcript", transcribed=False)
        manager._run_pipeline(job_id, manager.get_job(job_id))
        assert "transcript" in media.calls
        assert manager.get_job(job_id)["status"] == "completed"
    finally:
        manager.shutdown()


@pytest.mark.parametrize("error,unreliable", [
    ("SpeakerDiarizationError: The clip's voice count is unreliable; review its speakers before automatic framing.", True),
    ("SpeakerDiarizationError: The clip's voice count is unreliable (15 detected); review its speakers before automatic framing.", True),
    ("model missing", False),
    ("cancelled", False),
    ("paused", False),
])
def test_only_voice_quality_failures_allow_visual_conversion(error, unreliable):
    result = _speaker_job_error({"error": error}, "Analysis failed")
    assert isinstance(result, UnreliableSpeakerEvidence) == unreliable
    assert str(result) == "Analysis failed"


def test_processing_target_conflicts_do_not_silently_widen_an_active_job(tmp_path):
    original = tmp_path / "authorised.mp4"
    original.write_bytes(b"authorised")
    config = AppConfig(
        data_dir=tmp_path,
        database_path=tmp_path / "target-api.sqlite",
        cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "outputs",
        frontend_dist=tmp_path / "dist",
    )
    with TestClient(create_app(config)) as client:
        db = client.app.state.operations.db
        db.execute(
            """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height)
            VALUES ('source-target',?,? ,'.mp4',10,'target-hash',1000,1920,1080)""",
            (str(original), original.name),
        )
        db.execute(
            """INSERT INTO processing_jobs(id,source_id,kind,status,payload_json)
            VALUES ('job-proxy','source-target','process_source','queued',?)""",
            (json.dumps({"profile_id": "profile-comedy", "target_stage": "proxy"}),),
        )

        same = client.post("/api/sources/source-target/proxy")
        assert same.status_code == 202
        assert same.json()["id"] == "job-proxy"
        wider = client.post("/api/sources/source-target/transcribe", json={"profile_id": "profile-comedy"})
        assert wider.status_code == 400
        assert "active proxy job" in wider.json()["detail"]
        assert len(db.query_all("SELECT id FROM processing_jobs WHERE source_id='source-target'")) == 1


def test_auto_reframe_import_http_surface_passes_the_selected_show_style(tmp_path):
    config = AppConfig(
        data_dir=tmp_path,
        database_path=tmp_path / "auto-reframe-api.sqlite",
        cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "outputs",
        frontend_dist=tmp_path / "dist",
    )
    with TestClient(create_app(config)) as client:
        captured = {}

        def fake_import(path, profile_id, template_id):
            captured.update(path=path, profile_id=profile_id, template_id=template_id)
            return {
                "source": {"id": "source-auto", "name": "wide.mp4"},
                "job": {"id": "job-auto", "target_stage": "auto_reframe"},
                "duplicate": False,
            }

        client.app.state.operations.import_auto_reframe_clip = fake_import
        response = client.post("/api/sources/import-auto-reframe", json={
            "path": "C:/Media/wide.mp4",
            "profile_id": "profile-comedy",
            "template_id": "template-comic-clean-pop",
        })

        assert response.status_code == 202
        assert response.json()["job"]["target_stage"] == "auto_reframe"
        assert captured == {
            "path": "C:/Media/wide.mp4",
            "profile_id": "profile-comedy",
            "template_id": "template-comic-clean-pop",
        }


def test_auto_clip_import_http_surface_explicitly_opts_into_codex(tmp_path):
    config = AppConfig(
        data_dir=tmp_path,
        database_path=tmp_path / "auto-clip-api.sqlite",
        cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "outputs",
        frontend_dist=tmp_path / "dist",
    )
    with TestClient(create_app(config)) as client:
        captured = {}

        def fake_import(path, profile_id, template_id, auto_clip=False, model=None):
            captured.update(path=path, profile_id=profile_id, template_id=template_id, auto_clip=auto_clip)
            return {
                "source": {"id": "source-codex", "name": "episode.mp4"},
                "job": {"id": "job-codex", "target_stage": "codex_auto_clip"},
                "duplicate": False,
            }

        client.app.state.operations.import_local_media = fake_import
        response = client.post("/api/sources/import", json={
            "path": "C:/Media/episode.mp4",
            "profile_id": "profile-comedy",
            "template_id": "template-comic-clean-pop",
            "auto_clip": True,
        })

        assert response.status_code == 202
        assert response.json()["job"]["target_stage"] == "codex_auto_clip"
        assert captured["auto_clip"] is True


def test_candidate_job_freezes_the_selected_page_template_when_queued(tmp_path):
    db = Database(tmp_path / "frozen-project-template.sqlite")
    db.migrate()
    db.execute(
        """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height)
        VALUES ('source-template',?,'story.mp4','.mp4',10,'template-source-hash',1000,1920,1080)""",
        (str(tmp_path / "story.mp4"),),
    )
    templates = TemplateService(db)
    alternate = templates.duplicate("template-comic-clean-pop", "Story Fade")
    default_before = db.query_one(
        "SELECT default_template_id FROM page_profiles WHERE id='profile-comedy'"
    )["default_template_id"]
    manager = JobManager(db, None, None, CandidateService(db), None, max_workers=1)
    manager._submit = lambda _job_id: None
    try:
        queued = manager.create_processing_job(
            "source-template",
            "profile-comedy",
            template_id=alternate["id"],
        )
        frozen_payload = json.loads(queued["payload_json"])
        assert frozen_payload["template_snapshot"] == {
            "id": alternate["id"],
            "name": "Story Fade",
            "config": alternate["config"],
        }

        changed = json.loads(json.dumps(alternate["config"]))
        changed["captions"]["font_family"] = "Georgia"
        templates.update(alternate["id"], "Changed after queueing", changed)
        still_frozen = json.loads(manager.get_job(queued["id"])["payload_json"])["template_snapshot"]
        assert still_frozen["name"] == "Story Fade"
        assert still_frozen["config"]["captions"]["font_family"] == alternate["config"]["captions"]["font_family"]
        assert db.query_one(
            "SELECT default_template_id FROM page_profiles WHERE id='profile-comedy'"
        )["default_template_id"] == default_before

        with pytest.raises(JobError, match="not available on this page"):
            manager.create_processing_job(
                "source-template",
                "profile-comedy",
                template_id="template-stories-gold-fade",
            )
    finally:
        manager.shutdown()
