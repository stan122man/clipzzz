from __future__ import annotations

import json
import time
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from backend.app.config import AppConfig
from backend.app.db import Database
from backend.app.services.speakers import SpeakerDiarizationError, SpeakerDiarizationService, SpeakerTurn
from backend.app.services.jobs import JobManager
from backend.app.main import create_app


class ReadyModelStore:
    def __init__(self, root: Path) -> None:
        self.segmentation = root / "segmentation.onnx"
        self.embedding = root / "embedding.onnx"
        self.segmentation.write_bytes(b"segmentation")
        self.embedding.write_bytes(b"embedding")

    def ensure(self, cancelled=lambda: False):
        if cancelled():
            raise AssertionError("cancelled before model lookup")
        return self.segmentation, self.embedding


class DeterministicSpeakerService(SpeakerDiarizationService):
    @staticmethod
    def _read_audio(path, cancelled):
        del path
        if cancelled():
            raise AssertionError("cancelled before audio read")
        return np.zeros(16000, dtype=np.float32)

    @staticmethod
    def _run_engine(samples, segmentation_model, embedding_model, expected_speakers, cancelled, progress):
        del samples, segmentation_model, embedding_model
        assert expected_speakers == 2
        if cancelled():
            raise AssertionError("cancelled before engine")
        progress(.75)
        # Deliberately use non-contiguous engine labels. Publishing must retain
        # normalized source-local labels and choose the greatest overlap.
        return [SpeakerTurn(0, 1800, 0), SpeakerTurn(1700, 4000, 3)]


def seeded_service(tmp_path: Path):
    config = AppConfig(
        data_dir=tmp_path,
        database_path=tmp_path / "speakers.sqlite",
        cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "outputs",
        frontend_dist=tmp_path / "dist",
    )
    db = Database(config.database_path)
    db.migrate()
    audio = tmp_path / "audio.wav"
    audio.write_bytes(b"test-audio-placeholder")
    db.execute(
        """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height,fps_num,fps_den,audio_path,status)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        ("source-speakers", str(tmp_path / "source.mp4"), "source.mp4", ".mp4", 1, "speaker-source-hash", 4000, 1920, 1080, 30, 1, str(audio), "ready"),
    )
    db.execute(
        "INSERT INTO transcripts(id,source_id,engine,model,language,text,metadata_json) VALUES (?,?,?,?,?,?,?)",
        ("transcript-speakers", "source-speakers", "faster-whisper", "medium", "en", "One two three four", json.dumps({"kept": True})),
    )
    db.executemany(
        "INSERT INTO transcript_segments(id,transcript_id,ordinal,start_ms,end_ms,text,confidence) VALUES (?,?,?,?,?,?,?)",
        [
            ("segment-a", "transcript-speakers", 0, 0, 1900, "One two", .9),
            ("segment-b", "transcript-speakers", 1, 1900, 4000, "three four", .8),
        ],
    )
    db.executemany(
        """INSERT INTO transcript_words(id,transcript_id,segment_id,ordinal,start_ms,end_ms,text,normalized_text,confidence)
        VALUES (?,?,?,?,?,?,?,?,?)""",
        [
            ("word-a", "transcript-speakers", "segment-a", 0, 100, 700, "One", "one", .95),
            ("word-b", "transcript-speakers", "segment-a", 1, 1200, 1850, "two", "two", .94),
            ("word-c", "transcript-speakers", "segment-b", 2, 2000, 2700, "three", "three", .93),
            ("word-d", "transcript-speakers", "segment-b", 3, 3200, 3900, "four", "four", .92),
        ],
    )
    service = DeterministicSpeakerService(db, config, ReadyModelStore(tmp_path))
    return db, service


def test_local_diarization_assigns_source_scoped_speakers_without_rewriting_transcript(tmp_path):
    db, service = seeded_service(tmp_path)
    before_segments = db.query_all("SELECT id,start_ms,end_ms,text,confidence FROM transcript_segments ORDER BY ordinal")
    before_words = db.query_all("SELECT id,start_ms,end_ms,text,normalized_text,confidence FROM transcript_words ORDER BY ordinal")
    progress = []

    result = service.identify("source-speakers", 2, progress=progress.append)

    assert result == {
        "source_id": "source-speakers",
        "transcript_id": "transcript-speakers",
        "speaker_count": 2,
        "turn_count": 2,
        "segment_count": 2,
        "word_count": 4,
        "engine": "sherpa-onnx",
        "model": "sherpa-onnx-pyannote3-titanet-1",
        "local_only": True,
    }
    assert progress[0] == .02 and progress[-1] == 1.0
    speakers = db.query_all("SELECT id,source_id,label,display_name,confidence FROM speakers ORDER BY label")
    assert [(row["label"], row["display_name"], row["confidence"]) for row in speakers] == [
        ("SPEAKER_00", "SPEAKER_00", None), ("SPEAKER_01", "SPEAKER_01", None),
    ]
    assigned_segments = db.query_all(
        "SELECT sg.id,s.label FROM transcript_segments sg LEFT JOIN speakers s ON s.id=sg.speaker_id ORDER BY sg.ordinal"
    )
    assert [(row["id"], row["label"]) for row in assigned_segments] == [("segment-a", "SPEAKER_00"), ("segment-b", "SPEAKER_01")]
    assigned_words = db.query_all(
        "SELECT w.id,s.label FROM transcript_words w LEFT JOIN speakers s ON s.id=w.speaker_id ORDER BY w.ordinal"
    )
    assert [(row["id"], row["label"]) for row in assigned_words] == [
        ("word-a", "SPEAKER_00"), ("word-b", "SPEAKER_00"), ("word-c", "SPEAKER_01"), ("word-d", "SPEAKER_01"),
    ]
    assert db.query_all("SELECT id,start_ms,end_ms,text,confidence FROM transcript_segments ORDER BY ordinal") == before_segments
    assert db.query_all("SELECT id,start_ms,end_ms,text,normalized_text,confidence FROM transcript_words ORDER BY ordinal") == before_words
    transcript = db.query_one("SELECT text,engine,model,metadata_json FROM transcripts WHERE id='transcript-speakers'")
    assert (transcript["text"], transcript["engine"], transcript["model"]) == ("One two three four", "faster-whisper", "medium")
    metadata = json.loads(transcript["metadata_json"])
    assert metadata["kept"] is True
    assert metadata["speaker_diarization"] == {
        "engine": "sherpa-onnx", "model": "sherpa-onnx-pyannote3-titanet-1", "threshold": .9,
        "expected_speakers": 2, "speaker_count": 2, "turn_count": 2, "local_only": True,
    }


def test_local_diarization_refuses_replacement_and_invalid_counts(tmp_path):
    _db, service = seeded_service(tmp_path)
    with pytest.raises(SpeakerDiarizationError, match="between 2 and 12"):
        service.identify("source-speakers", 1)
    service.identify("source-speakers", 2)
    with pytest.raises(SpeakerDiarizationError, match="already has speaker evidence"):
        service.identify("source-speakers", 2)


def _overfragmented_evidence(db):
    for number in range(13):
        label = f'SPEAKER_{number:02d}'
        db.execute('INSERT INTO speakers(id,source_id,label,display_name,metadata_json) VALUES (?,?,?,?,?)',
                   (f'old-{number}', 'source-speakers', label, label, '{"engine":"sherpa-onnx"}'))
    db.execute("UPDATE transcript_words SET speaker_id='old-0'")


def test_confirmed_count_can_refine_only_unnamed_overfragmented_evidence(tmp_path):
    db, service = seeded_service(tmp_path)
    _overfragmented_evidence(db)
    words = db.query_all('SELECT id,start_ms,end_ms,text FROM transcript_words ORDER BY ordinal')
    result = service.identify('source-speakers', 2)
    assert result['speaker_count'] == 2
    assert len(db.query_all('SELECT * FROM speakers')) == 2
    assert db.query_all('SELECT id,start_ms,end_ms,text FROM transcript_words ORDER BY ordinal') == words


def test_refinement_does_not_replace_a_human_named_speaker(tmp_path):
    db, service = seeded_service(tmp_path)
    _overfragmented_evidence(db)
    db.execute("UPDATE speakers SET display_name='Human correction' WHERE id='old-0'")
    with pytest.raises(SpeakerDiarizationError, match='already has'):
        service.identify('source-speakers', 2)
    assert len(db.query_all('SELECT * FROM speakers')) == 13


def test_refinement_checks_for_concurrent_speaker_edits_before_publish(tmp_path, monkeypatch):
    db, service = seeded_service(tmp_path)
    _overfragmented_evidence(db)
    original = service._run_engine
    def run(*args):
        db.execute("UPDATE speakers SET display_name='Just named' WHERE id='old-0'")
        return original(*args)
    monkeypatch.setattr(service, '_run_engine', run)
    with pytest.raises(SpeakerDiarizationError, match='changed during analysis'):
        service.identify('source-speakers', 2)
    assert len(db.query_all('SELECT * FROM speakers')) == 13
    assert {w['speaker_id'] for w in db.query_all('SELECT speaker_id FROM transcript_words')} == {'old-0'}


def test_implausible_auto_voice_count_is_not_published(tmp_path, monkeypatch):
    db, service = seeded_service(tmp_path)
    monkeypatch.setattr(service, '_run_engine', lambda *args: [SpeakerTurn(n*100, n*100+99, n) for n in range(13)])
    with pytest.raises(SpeakerDiarizationError, match='actual speaker count'):
        service.identify('source-speakers')
    assert db.query_all('SELECT * FROM speakers') == []
    assert all(w['speaker_id'] is None for w in db.query_all('SELECT speaker_id FROM transcript_words'))


def test_clip_speaker_analysis_reads_a_bounded_window_and_leaves_source_labels_alone(tmp_path, monkeypatch):
    import wave
    db, service = seeded_service(tmp_path)
    with wave.open(str(tmp_path/'audio.wav'), 'wb') as audio:
        audio.setnchannels(1); audio.setsampwidth(2); audio.setframerate(16000)
        audio.writeframes(b'\0\0'*16000*4)
    before = db.query_all('SELECT * FROM transcript_words')
    def run(samples, *args):
        assert len(samples) == 32000  # half-second selection plus context, not all 4 seconds
        return [SpeakerTurn(0, 2000, 0)]
    monkeypatch.setattr(service, '_run_engine', run)
    result = service.identify_range('source-speakers', .5, 1)
    assert result['scope'] == 'clip' and result['speaker_count'] == 1
    assert result['words'][0]['speaker'] == 'CLIP_SPEAKER_00'
    assert db.query_all('SELECT * FROM transcript_words') == before
    assert not db.query_all('SELECT * FROM speakers')


def test_clip_speaker_jobs_reuse_results_but_not_stale_transcripts(tmp_path):
    from types import SimpleNamespace
    db, service = seeded_service(tmp_path)
    calls = []
    def identify(source_id, start, end, **kwargs):
        calls.append((start, end))
        tr = db.query_one('SELECT id,updated_at FROM transcripts WHERE source_id=?',(source_id,))
        return {'scope': 'clip', 'clip_start': start, 'clip_end': end, 'transcript_id': tr['id'],
                'transcript_updated_at': tr['updated_at'], 'words': [{'start':1.2,'end':1.85,'speaker':'CLIP_SPEAKER_00'}],
                'speaker_count': 1}
    manager = JobManager(db, None, None, None, None, speakers=SimpleNamespace(identify_range=identify))
    try:
        manager.ensure_clip_speaker_evidence('source-speakers',1,3)
        manager.ensure_clip_speaker_evidence('source-speakers',1,3)
        assert calls == [(1,3)]
        from backend.app.services.crop_suggestions import CropSuggestionService
        analyser = CropSuggestionService(db)
        assert analyser._caption_words_for_scenes('source-speakers',{},1,3)[0]['speaker'] == 'CLIP_SPEAKER_00'
        db.execute("UPDATE transcripts SET updated_at='2099-01-01 00:00:00'")
        assert analyser._caption_words_for_scenes('source-speakers',{},1,3) == []
        manager.ensure_clip_speaker_evidence('source-speakers',1,3)
        assert calls == [(1,3),(1,3)]
    finally:
        manager.shutdown()


def test_speaker_identification_runs_as_a_durable_background_job(tmp_path):
    db, _service = seeded_service(tmp_path)

    class FastSpeakerService:
        def identify(self, source_id, expected_speakers, *, cancelled, progress):
            assert source_id == "source-speakers"
            assert expected_speakers == 2
            assert not cancelled()
            progress(.5)
            return {"source_id": source_id, "speaker_count": 2, "turn_count": 4, "local_only": True}

    manager = JobManager(db, None, None, None, None, max_workers=1, speakers=FastSpeakerService())
    try:
        queued = manager.create_speaker_job("source-speakers", 2)
        deadline = time.time() + 3
        while time.time() < deadline:
            completed = manager.get_job(queued["id"])
            if completed["status"] == "completed":
                break
            time.sleep(.02)
        assert completed["status"] == "completed"
        assert completed["kind"] == "identify_speakers"
        assert completed["stage"] == "Speakers ready — 2 identified"
        assert completed["progress"] == 1
        assert json.loads(completed["result_json"]) == {
            "source_id": "source-speakers", "speaker_count": 2, "turn_count": 4, "local_only": True,
        }
        # This optional analysis never changes the media source's ready state.
        assert db.query_one("SELECT status FROM sources WHERE id='source-speakers'")["status"] == "ready"
    finally:
        manager.shutdown()


def test_http_speaker_identification_route_queues_the_same_durable_job(tmp_path):
    config = AppConfig(
        data_dir=tmp_path,
        database_path=tmp_path / "route.sqlite",
        cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "outputs",
        frontend_dist=tmp_path / "dist",
    )
    with TestClient(create_app(config)) as client:
        db = client.app.state.operations.db
        audio = tmp_path / "route.wav"
        audio.write_bytes(b"placeholder")
        db.execute(
            """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height,fps_num,fps_den,audio_path,status)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            ("source-route", str(tmp_path / "source.mp4"), "source.mp4", ".mp4", 1, "route-hash", 1000, 1920, 1080, 30, 1, str(audio), "ready"),
        )
        db.execute("INSERT INTO transcripts(id,source_id,engine,text) VALUES ('transcript-route','source-route','fixture','words')")

        class FastRouteService:
            def identify(self, source_id, expected_speakers, *, cancelled, progress):
                assert (source_id, expected_speakers) == ("source-route", 3)
                progress(1)
                return {"source_id": source_id, "speaker_count": 3, "turn_count": 6, "local_only": True}

        client.app.state.operations.jobs.speakers = FastRouteService()
        response = client.post("/api/sources/source-route/speakers/identify", json={"expected_speakers": 3})
        assert response.status_code == 202
        job_id = response.json()["id"]
        deadline = time.time() + 3
        while time.time() < deadline:
            status = client.get(f"/api/jobs/{job_id}").json()
            if status["status"] == "completed":
                break
            time.sleep(.02)
        assert status["type"] == "identify_speakers"
        assert status["status"] == "completed"
        assert status["message"] == "Speakers ready — 3 identified"
        assert client.post("/api/sources/source-route/speakers/identify", json={"expected_speakers": 1}).status_code == 422
