"""The selected song offset survives validation and reaches the exported audio."""
import array
import math
import shutil
import subprocess
import wave

import pytest

from backend.app.domain import validate_timeline
from backend.app.services.exports import _audio_filter
from backend.tests.test_export_command import timeline


@pytest.mark.parametrize("secondary", [False, True])
def test_chosen_song_section_is_rendered(tmp_path, secondary):
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("ffmpeg is unavailable")
    rate = 16000
    song = tmp_path / "song.wav"
    samples = array.array("h", (int(12000 * math.sin(2 * math.pi * (220 if i < rate else 880) * i / rate)) for i in range(2 * rate)))
    with wave.open(str(song), "wb") as audio:
        audio.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        audio.writeframes(samples.tobytes())
    value = timeline()
    track = {"asset": str(song), "name": "Song", "start": 12, "end": 20, "asset_start": 1.25, "volume": 1}
    if secondary:
        value["music_tracks"] = [{**track, "id": "song-section"}]
    else:
        value["music"] = track
    value = validate_timeline(value, source_duration=30)
    saved = value["music_tracks"][0] if secondary else value["music"]
    assert saved["asset_start"] == 1.25
    result = subprocess.run([
        ffmpeg, "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", f"anullsrc=r={rate}:cl=mono:d=0.5",
        "-stream_loop", "-1", "-i", str(song), "-filter_complex", _audio_filter(value, [], 8, 0),
        "-map", "[aout]", "-t", "0.5", "-ac", "1", "-ar", str(rate), "-f", "s16le", "pipe:1",
    ], capture_output=True, timeout=30)
    assert result.returncode == 0, result.stderr.decode()
    output = array.array("h", result.stdout)
    assert len(output) == pytest.approx(rate / 2, abs=2)
    crossings = sum(a <= 0 < b for a, b in zip(output, output[1:]))
    assert crossings / (len(output) / rate) == pytest.approx(880, abs=5)
