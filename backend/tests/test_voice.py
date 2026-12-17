from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app.config import AppConfig
from backend.app.main import create_app
from backend.app.services.voice import VoiceCommandError, VoiceCommandService


def config_for(tmp_path, *, voice_max_bytes: int = 1024) -> AppConfig:
    return AppConfig(
        data_dir=tmp_path,
        database_path=tmp_path / "voice.sqlite",
        cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "outputs",
        frontend_dist=tmp_path / "dist",
        voice_max_bytes=voice_max_bytes,
    )


def test_voice_rejects_unsupported_empty_and_oversized_recordings(tmp_path):
    service = VoiceCommandService(config_for(tmp_path, voice_max_bytes=64))

    with pytest.raises(VoiceCommandError, match="unsupported"):
        service.transcribe(b"x" * 40, "application/octet-stream")
    with pytest.raises(VoiceCommandError, match="empty or too short"):
        service.transcribe(b"x" * 31, "audio/webm")
    with pytest.raises(VoiceCommandError, match="size limit"):
        service.transcribe(b"x" * 65, "audio/webm")


def test_voice_converts_locally_and_removes_temporary_recordings(tmp_path, monkeypatch):
    service = VoiceCommandService(config_for(tmp_path))

    def fake_run(command, **kwargs):
        assert command[0] == "ffmpeg"
        assert command[command.index("-t") + 1] == "60"
        assert kwargs["timeout"] == 90
        assert Path(command[command.index("-i") + 1]) != Path(command[-1])
        wav_path = Path(command[-1])
        wav_path.write_bytes(b"RIFF-local-test")
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr(
        service,
        "_transcribe_wav",
        lambda _source, _wav: {
            "text": "Process this episode",
            "language": "en",
            "confidence": 0.97,
            "word_count": 3,
            "model": "test-local-model",
            "device": "cpu",
            "local_only": True,
        },
    )

    result = service.transcribe(b"local microphone bytes" * 3, "audio/webm;codecs=opus")

    assert result["text"] == "Process this episode"
    assert result["local_only"] is True
    assert not list(service.voice_dir.glob("voice-*"))


def test_voice_api_accepts_raw_audio_without_executing_a_command(tmp_path, monkeypatch):
    with TestClient(create_app(config_for(tmp_path))) as client:
        captured: dict[str, object] = {}

        def fake_transcribe(audio: bytes, content_type: str):
            captured.update(audio=audio, content_type=content_type)
            return {
                "text": "Review the waiting clips",
                "language": "en",
                "confidence": 0.9,
                "word_count": 4,
                "model": "test-local-model",
                "device": "cpu",
                "local_only": True,
            }

        operations = client.app.state.operations
        monkeypatch.setattr(operations.voice, "transcribe", fake_transcribe)
        monkeypatch.setattr(operations, "interpret_agent_command", lambda *args, **kwargs: pytest.fail("voice must not execute"))

        response = client.post(
            "/api/agent/voice/transcribe",
            content=b"recorded locally" * 3,
            headers={"Content-Type": "audio/webm;codecs=opus"},
        )

        assert response.status_code == 200
        assert response.json()["text"] == "Review the waiting clips"
        assert response.json()["local_only"] is True
        assert captured == {
            "audio": b"recorded locally" * 3,
            "content_type": "audio/webm;codecs=opus",
        }
        assert response.headers["Permissions-Policy"] == "microphone=(self)"
