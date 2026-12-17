from __future__ import annotations

import os
import sys

import pytest

from backend.app.config import AppConfig
from backend.app.db import Database
from backend.app.services.transcription import (
    TranscriptResult,
    TranscriptSegment,
    TranscriptWord,
    TranscriptionService,
)
from backend.app.services import transcription as transcription_module


class FixedAdapter:
    def transcribe(self, source_path, audio_path):
        del source_path, audio_path
        return TranscriptResult(
            engine="test",
            model="fixed",
            language="en",
            text="Chain WINTER says hello",
            segments=[TranscriptSegment(0, 0, 1000, "Chain WINTER says hello")],
            words=[
                TranscriptWord(0, 0, 200, "Chain", "chain", 0.8),
                TranscriptWord(1, 200, 400, "WINTER", "winter", 0.9),
                TranscriptWord(2, 400, 600, "says", "says", 0.9),
                TranscriptWord(3, 600, 900, "hello", "hello", 0.9),
            ],
            metadata={},
        )


class PromptCapturingAdapter(FixedAdapter):
    def __init__(self):
        self.initial_prompt = None

    def transcribe(self, source_path, audio_path, *, cancelled, initial_prompt):
        assert not cancelled()
        self.initial_prompt = initial_prompt
        return super().transcribe(source_path, audio_path)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows DLL search behavior")
def test_windows_cuda_lookup_uses_process_local_existing_bundle(tmp_path, monkeypatch):
    cuda_dir = tmp_path / "cuda"
    cuda_dir.mkdir()
    (cuda_dir / "cublas64_12.dll").write_bytes(b"fixture")
    monkeypatch.setenv("STANLEY_CUDA_DLL_DIR", str(cuda_dir))
    monkeypatch.setenv("PATH", "")
    monkeypatch.delenv("CUDA_PATH", raising=False)
    monkeypatch.setattr(transcription_module.sys, "prefix", str(tmp_path / "missing-prefix"))
    monkeypatch.setattr(
        transcription_module.sys,
        "_base_executable",
        str(tmp_path / "missing-python" / "python.exe"),
    )
    monkeypatch.setattr(transcription_module.os, "add_dll_directory", lambda _path: object(), raising=False)
    transcription_module._CONFIGURED_CUDA_DIRS.clear()
    transcription_module._CUDA_DLL_HANDLES.clear()

    added = transcription_module._configure_windows_cuda_dll_search()

    assert added == [str(cuda_dir.resolve())]
    assert str(cuda_dir.resolve()) in transcription_module.os.environ["PATH"].split(os.pathsep)
    transcription_module._CONFIGURED_CUDA_DIRS.clear()
    transcription_module._CUDA_DLL_HANDLES.clear()


def test_profile_dictionary_corrects_persisted_transcript_and_counts_use(tmp_path, monkeypatch):
    db = Database(tmp_path / "test.sqlite")
    db.migrate()
    source_path = tmp_path / "source.mp4"
    source_path.write_bytes(b"fixture")
    db.execute(
        """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height)
        VALUES ('src-test',?, 'source.mp4','.mp4',7,'dictionary-test-sha',1000,1920,1080)""",
        (str(source_path),),
    )
    db.execute(
        "INSERT INTO spelling_dictionary(profile_id, incorrect, replacement) VALUES (?, ?, ?)",
        ("profile-comedy", "chain winter", "Jamie Winter"),
    )
    config = AppConfig(
        data_dir=tmp_path,
        database_path=tmp_path / "test.sqlite",
        cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "output",
        frontend_dist=tmp_path / "dist",
    )
    service = TranscriptionService(db, config)
    monkeypatch.setattr(service, "_adapter", lambda _path: FixedAdapter())

    transcript = service.transcribe_source(
        "src-test", tmp_path / "audio.wav", "profile-comedy"
    )

    assert transcript["text"] == "Jamie Winter says hello"
    assert [row["text"] for row in db.query_all("SELECT text FROM transcript_words ORDER BY ordinal")] == [
        "Jamie",
        "Winter",
        "says",
        "hello",
    ]
    assert db.query_one("SELECT text FROM transcript_segments")["text"] == "Jamie Winter says hello"
    assert db.query_one(
        "SELECT use_count FROM spelling_dictionary WHERE incorrect = 'chain winter'"
    )["use_count"] == 1


def test_page_known_names_and_vocabulary_prompt_only_future_transcription(tmp_path, monkeypatch):
    db = Database(tmp_path / "prompt.sqlite")
    db.migrate()
    source_path = tmp_path / "source.mp4"
    source_path.write_bytes(b"fixture")
    db.execute(
        """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height)
        VALUES ('src-prompt',?, 'source.mp4','.mp4',7,'prompt-test-sha',1000,1920,1080)""",
        (str(source_path),),
    )
    profile = db.query_one("SELECT config_json FROM page_profiles WHERE id='profile-comedy'")
    config_json = __import__("json").loads(profile["config_json"])
    config_json["known_names"] = ["Robin Vale", "Morgan Lee", "Robin Vale"]
    config_json["vocabulary"] = ["Open Mic", "roast"]
    db.execute("UPDATE page_profiles SET config_json=? WHERE id='profile-comedy'", (__import__("json").dumps(config_json),))
    config = AppConfig(data_dir=tmp_path, database_path=db.path, cache_dir=tmp_path / "cache", output_dir=tmp_path / "out", frontend_dist=tmp_path / "dist")
    service = TranscriptionService(db, config)
    adapter = PromptCapturingAdapter()
    monkeypatch.setattr(service, "_adapter", lambda _path: adapter)

    transcript = service.transcribe_source("src-prompt", tmp_path / "audio.wav", "profile-comedy")

    # Names ride inside a punctuated, conversational prompt: Whisper copies the
    # prompt's STYLE, and a bare word list made it drop punctuation and speech.
    assert adapter.initial_prompt == "Robin Vale, Morgan Lee, Open Mic, roast. Yeah, exactly. No, I don't think so. Wait, what did he say? Okay, well, that's the thing."
    metadata = __import__("json").loads(transcript["metadata_json"])
    assert metadata["page_prompt_used"] is True
    assert metadata["page_prompt_term_count"] == 4
    # Prompting is input-only: the adapter's current evidence remains untouched.
    assert transcript["text"] == "Chain WINTER says hello"


def test_whisper_model_resolution_prefers_local_cache_ipv4_retry_and_cached_fallback():
    from types import SimpleNamespace

    # 1. Uses local cache directly with zero network downloads when already cached.
    calls: list[tuple[str, bool]] = []

    def cached_download(name: str, *, local_files_only: bool = False) -> str:
        calls.append((name, local_files_only))
        if local_files_only and name == "large-v3-turbo":
            return "C:/cache/large-v3-turbo"
        raise AssertionError("should not download online when local cache hits")

    path, effective = transcription_module._resolve_whisper_model_source(
        SimpleNamespace(download_model=cached_download),
        "large-v3-turbo",
    )
    assert path == "C:/cache/large-v3-turbo"
    assert effective == "large-v3-turbo"
    assert calls == [("large-v3-turbo", True)]

    # 2. Falls back to already-cached large-v3 when online download resets (e.g. WinError 10054).
    def offline_fallback_download(name: str, *, local_files_only: bool = False) -> str:
        if local_files_only and name == "large-v3":
            return "C:/cache/large-v3"
        raise ConnectionResetError("[WinError 10054] An existing connection was forcibly closed")

    path2, effective2 = transcription_module._resolve_whisper_model_source(
        SimpleNamespace(download_model=offline_fallback_download),
        "large-v3-turbo",
    )
    assert path2 == "C:/cache/large-v3"
    assert effective2 == "large-v3"
