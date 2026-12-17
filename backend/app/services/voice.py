from __future__ import annotations

import os
from pathlib import Path
import subprocess
from typing import Any
from uuid import uuid4

from ..config import AppConfig
from .transcription import FasterWhisperAdapter, TranscriptionError


class VoiceCommandError(RuntimeError):
    pass


CONTENT_SUFFIXES = {
    "audio/webm": ".webm",
    "video/webm": ".webm",
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
    "audio/ogg": ".ogg",
    "audio/mpeg": ".mp3",
    "audio/mp4": ".m4a",
}


class VoiceCommandService:
    def __init__(self, config: AppConfig) -> None:
        self.config = config
        self.voice_dir = config.cache_dir / "voice-commands"

    def _transcribe_wav(self, source_path: Path, wav_path: Path) -> dict[str, Any]:
        adapter = FasterWhisperAdapter(
            self.config.voice_whisper_model,
            self.config.whisper_device,
            self.config.whisper_compute_type,
        )
        try:
            result = adapter.transcribe(source_path, wav_path)
        except TranscriptionError as exc:
            raise VoiceCommandError(str(exc)) from exc
        confidences = [float(word.confidence) for word in result.words if word.confidence is not None]
        return {
            "text": result.text.strip(),
            "language": result.language,
            "confidence": sum(confidences) / len(confidences) if confidences else None,
            "word_count": len(result.words),
            "model": result.model,
            "device": result.metadata.get("actual_device"),
            "local_only": True,
        }

    def transcribe(self, audio: bytes, content_type: str) -> dict[str, Any]:
        media_type = content_type.split(";", 1)[0].strip().lower()
        suffix = CONTENT_SUFFIXES.get(media_type)
        if not suffix:
            raise VoiceCommandError(f"unsupported microphone audio type: {media_type or 'missing'}")
        if len(audio) < 32:
            raise VoiceCommandError("microphone recording is empty or too short")
        if len(audio) > self.config.voice_max_bytes:
            raise VoiceCommandError("microphone recording exceeds the local size limit")

        self.voice_dir.mkdir(parents=True, exist_ok=True)
        token = uuid4().hex
        source_path = self.voice_dir / f"voice-{token}-input{suffix}"
        wav_path = self.voice_dir / f"voice-{token}-normalized.wav"
        try:
            source_path.write_bytes(audio)
            command = [
                self.config.ffmpeg_path,
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-i",
                str(source_path),
                "-t",
                "60",
                "-vn",
                "-ac",
                "1",
                "-ar",
                "16000",
                "-c:a",
                "pcm_s16le",
                str(wav_path),
            ]
            creation_flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
            try:
                converted = subprocess.run(
                    command,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=90,
                    creationflags=creation_flags,
                )
            except (OSError, subprocess.TimeoutExpired) as exc:
                raise VoiceCommandError(f"local microphone conversion failed: {exc}") from exc
            if converted.returncode != 0 or not wav_path.is_file():
                raise VoiceCommandError("local microphone conversion failed: " + converted.stderr[-1000:])
            result = self._transcribe_wav(source_path, wav_path)
            if not result["text"]:
                raise VoiceCommandError("no speech was detected in the microphone recording")
            return result
        finally:
            source_path.unlink(missing_ok=True)
            wav_path.unlink(missing_ok=True)
