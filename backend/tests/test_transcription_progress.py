from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

from backend.app.services.transcription import FasterWhisperAdapter


@pytest.mark.parametrize("duration", [10, 100])
def test_recognition_progress_finishes_even_with_trailing_silence(monkeypatch, duration):
    word = SimpleNamespace(word="hello", start=0., end=1., probability=.9)
    segment = SimpleNamespace(start=0., end=1., text="hello", words=[word])

    class Model:
        def __init__(self, *args, **kwargs):
            pass

        def transcribe(self, *args, **kwargs):
            return iter([segment]), SimpleNamespace(duration=duration, language="en")

    monkeypatch.setitem(sys.modules, "faster_whisper", SimpleNamespace(WhisperModel=Model))
    progress = []
    result = FasterWhisperAdapter("test", "cpu").transcribe(Path("source.mp4"), Path("audio.wav"), progress=progress.append)
    assert progress == [1 / duration, 1.0]
    assert result.text == "hello"
