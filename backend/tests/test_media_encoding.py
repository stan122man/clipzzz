from __future__ import annotations

import json
import subprocess
from unittest.mock import Mock

from backend.app.config import AppConfig
from backend.app.services import media as media_module
from backend.app.services.media import MediaService, probe_media, stat_fingerprint


def test_probe_media_decodes_ffprobe_output_as_utf8(monkeypatch, tmp_path):
    media_path = tmp_path / "multilingual.mkv"
    media_path.write_bytes(b"fixture")
    probe = {
        "streams": [
            {"codec_type": "subtitle", "tags": {"title": "ไทย"}},
            {"codec_type": "subtitle", "tags": {"title": "中文（繁體）"}},
        ],
        "format": {"duration": "10.0"},
    }
    invocation = {}

    def fake_run(argv, **kwargs):
        invocation["argv"] = argv
        invocation["kwargs"] = kwargs
        return subprocess.CompletedProcess(argv, 0, json.dumps(probe, ensure_ascii=False), "")

    monkeypatch.setattr(media_module.subprocess, "run", fake_run)

    assert probe_media(media_path, "ffprobe") == probe
    assert invocation["kwargs"]["encoding"] == "utf-8"
    assert invocation["kwargs"]["errors"] == "replace"


def test_both_proxy_encoders_use_eight_bit_short_gop_without_b_frames(tmp_path, monkeypatch):
    config = AppConfig(data_dir=tmp_path, database_path=tmp_path / "db", cache_dir=tmp_path / "cache", output_dir=tmp_path / "out", frontend_dist=tmp_path / "dist")
    original = tmp_path / "original.mkv"
    original.write_bytes(b"read-only original")
    service = MediaService(Mock(), config)
    before = stat_fingerprint(original, "hash")
    monkeypatch.setattr(service, "_source_and_fingerprint", lambda _: ({"original_path": str(original), "sha256": "hash"}, before))
    monkeypatch.setattr(media_module, "probe_media", lambda *args: {})
    commands = []

    def encode(hardware, software, cancelled):
        commands.extend([hardware, software])
        from pathlib import Path
        Path(hardware[-1]).write_bytes(b"preview")

    monkeypatch.setattr(service, "_ffmpeg", encode)
    service.create_proxy("src-test")
    for command in commands:
        assert command[command.index("-pix_fmt") + 1] == "yuv420p"
        assert command[command.index("-g") + 1] == "12"
        assert command[command.index("-bf") + 1] == "0"
    assert original.read_bytes() == b"read-only original"


def _write_wav(path, seconds: float) -> None:
    import wave

    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(16000)
        wav.writeframes(b"\0\0" * int(16000 * seconds))


def _audio_service(tmp_path, monkeypatch, *, episode_s: float, extracted_s: float):
    from unittest.mock import Mock as _Mock

    config = AppConfig(data_dir=tmp_path, database_path=tmp_path / "db", cache_dir=tmp_path / "cache", output_dir=tmp_path / "out", frontend_dist=tmp_path / "dist")
    original = tmp_path / "episode.mkv"
    original.write_bytes(b"read-only original")
    service = MediaService(_Mock(), config)
    before = stat_fingerprint(original, "hash")
    source = {"original_path": str(original), "sha256": "hash", "duration_ms": int(episode_s * 1000)}
    monkeypatch.setattr(service, "_source_and_fingerprint", lambda _: (source, before))
    calls = []

    def extract(command, cancelled=None):
        calls.append(command)
        _write_wav(command[-1], extracted_s)

    monkeypatch.setattr(service, "_ffmpeg", extract)
    return service, calls


def test_cached_transcription_audio_is_reused_when_it_covers_the_episode(tmp_path, monkeypatch):
    service, calls = _audio_service(tmp_path, monkeypatch, episode_s=10, extracted_s=10)
    cached = service.source_cache_dir("src-test") / "transcription.wav"
    cached.parent.mkdir(parents=True, exist_ok=True)
    _write_wav(cached, 9.8)

    assert service.extract_audio("src-test") == cached
    assert calls == []


def test_truncated_cached_audio_is_extracted_again(tmp_path, monkeypatch):
    service, calls = _audio_service(tmp_path, monkeypatch, episode_s=10, extracted_s=10)
    cached = service.source_cache_dir("src-test") / "transcription.wav"
    cached.parent.mkdir(parents=True, exist_ok=True)
    _write_wav(cached, 0.5)

    output = service.extract_audio("src-test")

    assert len(calls) == 1
    assert media_module.wav_seconds(output) == 10


def test_episode_that_yields_almost_no_sound_fails_instead_of_saving_an_empty_transcript(tmp_path, monkeypatch):
    import pytest

    service, calls = _audio_service(tmp_path, monkeypatch, episode_s=2875, extracted_s=2)

    with pytest.raises(media_module.MediaError, match="looks damaged or not fully downloaded"):
        service.extract_audio("src-test")

    cache = service.source_cache_dir("src-test")
    assert not (cache / "transcription.wav").exists()
    assert not list(cache.glob("audio-*.partial.wav"))
