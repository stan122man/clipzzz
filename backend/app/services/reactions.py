"""Where an episode makes noise without words: laughter, applause, a room reacting.

The transcript only has words. Whisper's voice filter drops laughter, so a
podcast or stand-up transcript reads the same whether a line got a big laugh
or silence, and the picker could not tell. The sound is still in the episode's
audio: a stretch between two spoken words that is clearly louder than the
room's quiet is somebody reacting (or, in edited television, music).

This reads the 16 kHz transcription audio once (a fraction of a second per
hour), measures loudness ten times a second, and lists those stretches. It
does not try to tell laughter from applause or music; it reports "sound, no
words" and how long it lasted, and the callers word it that way.
"""
from __future__ import annotations

import wave
from pathlib import Path
from typing import Any, Sequence

STEP_S = 0.1            # one loudness reading per tenth of a second
EDGE_S = 0.15           # ignore the tail of the word before and the attack of the word after
MIN_GAP_S = 0.5         # a shorter pause is just a breath
MIN_SOUND_S = 0.4       # shortest reaction worth reporting
MAX_GAP_S = 12.0        # longer wordless stretches are music beds and montages, not a reaction
LOUD_SHARE = 0.6        # how far from the room's quiet to the speech level counts as "loud"
MIN_RANGE_DB = 8.0      # too little difference between quiet and speech to judge anything


def energy_envelope(wav_path: Path) -> list[float]:
    """Loudness in dB for every tenth of a second of a mono 16-bit WAV."""
    import numpy

    with wave.open(str(wav_path), "rb") as wav:
        if wav.getsampwidth() != 2:
            raise ValueError("expected 16-bit audio")
        rate, channels = wav.getframerate(), wav.getnchannels()
        samples = numpy.frombuffer(wav.readframes(wav.getnframes()), dtype=numpy.int16).astype(numpy.float32)
    if channels > 1:
        samples = samples[: len(samples) // channels * channels].reshape(-1, channels).mean(axis=1)
    hop = max(1, int(rate * STEP_S))
    usable = len(samples) // hop * hop
    if not usable:
        return []
    rms = numpy.sqrt(numpy.mean(samples[:usable].reshape(-1, hop) ** 2, axis=1) + 1e-9)
    return (20 * numpy.log10(rms / 32768.0 + 1e-9)).round(1).tolist()


def _percentile(values: Sequence[float], fraction: float) -> float:
    ordered = sorted(values)
    return ordered[max(0, min(len(ordered) - 1, int(fraction * (len(ordered) - 1))))]


def reaction_events(envelope: Sequence[float], words: Sequence[tuple[float, float]]) -> list[dict[str, Any]]:
    """Stretches of sound with no words, in time order.

    `words` are (start, end) seconds in time order. Each event is
    {"t": when the words stopped, "duration": seconds of sound, "level": how
    loud relative to the episode's own speech (1.0 = as loud as speech)}.
    """
    if not envelope or len(words) < 20:
        return []
    frames = len(envelope)
    spoken = [False] * frames
    for start, end in words:
        for index in range(max(0, int(start / STEP_S)), min(frames, int(end / STEP_S) + 1)):
            spoken[index] = True
    speech_frames = [level for level, is_spoken in zip(envelope, spoken) if is_spoken]
    if len(speech_frames) < 50:
        return []
    speech = _percentile(speech_frames, .5)
    quiet = _percentile(envelope, .05)
    if speech - quiet < MIN_RANGE_DB:
        return []
    threshold = quiet + LOUD_SHARE * (speech - quiet)

    events: list[dict[str, Any]] = []
    for (_start, previous_end), (next_start, _end) in zip(words, words[1:]):
        gap_start, gap_end = previous_end + EDGE_S, next_start - EDGE_S
        if not MIN_GAP_S <= gap_end - gap_start <= MAX_GAP_S:
            continue
        window = envelope[int(gap_start / STEP_S):int(gap_end / STEP_S)]
        loud = [level for level in window if level >= threshold]
        duration = len(loud) * STEP_S
        if duration < MIN_SOUND_S:
            continue
        level = (_percentile(loud, .5) - quiet) / (speech - quiet)
        events.append({"t": round(previous_end, 2), "duration": round(duration, 1), "level": round(level, 2)})
    return events


def reaction_seconds(events: Sequence[dict[str, Any]], start: float, end: float, *, tail: float = 3.0) -> float:
    """Seconds of wordless sound inside a range, plus what follows its last line."""
    return round(sum(float(event["duration"]) for event in events if start <= float(event["t"]) <= end + tail), 1)
