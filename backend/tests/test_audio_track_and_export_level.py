"""Dubbed files are heard in the working language; untouched clips export at social loudness."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.app.domain import validate_timeline
from backend.app.services import audio_levels
from backend.app.services.exports import ExportService, build_export_command
from backend.app.services.media import audio_stream_index
from backend.tests.test_audio_levels import timeline


def _source(*tracks: tuple[str | None, int]) -> dict:
    """A source row whose saved ffprobe lists these (language, default) audio tracks."""
    streams = [{"index": 0, "codec_type": "video"}]
    for position, (language, default) in enumerate(tracks):
        streams.append({"index": position + 1, "codec_type": "audio", "disposition": {"default": default},
                        **({"tags": {"language": language}} if language else {})})
    return {"id": "src-one", "metadata_json": json.dumps({"ffprobe": {"streams": streams}})}


@pytest.mark.parametrize("source,expected,why", [
    (_source(("ita", 1), ("eng", 0)), 1, "a dubbed release: English is the second track"),
    (_source(("eng", 1), ("eng", 0)), 0, "two English tracks: the first"),
    (_source(("eng", 1)), 0, "one track"),
    (_source(("fra", 0), ("deu", 1)), 1, "no English: the file's default track"),
    (_source((None, 0), (None, 0)), 0, "no tags, no default: the first"),
    (_source(("ita", 1), ("ENG", 0)), 1, "tags are not case-sensitive"),
    ({"metadata_json": "{}"}, 0, "no saved stream list"),
    ({"metadata_json": "not json"}, 0, "unreadable metadata"),
    ({}, 0, "no metadata at all"),
])
def test_the_working_language_track_is_chosen(source, expected, why):
    assert audio_stream_index(source) == expected, why


def test_exports_take_the_chosen_track_and_leave_music_inputs_alone(tmp_path):
    music = tmp_path / "theme.wav"
    music.write_bytes(b"fixture")
    value = validate_timeline(timeline(
        audio_levels=[{"start": 10, "end": 20, "gain": 2}],
        music={"asset": str(music), "name": "theme", "start": 10, "end": 30, "asset_start": 0, "volume": .2},
    ))
    args = ("ffmpeg", Path("C:/Media/source.mkv"), tmp_path / "out.mp4", tmp_path / "captions.ass", value)

    first = build_export_command(*args, encoder="libx264")
    second = build_export_command(*args, encoder="libx264", audio_stream=1)
    graph_first, graph_second = (command[command.index("-filter_complex") + 1] for command in (first, second))
    assert "[0:a:0]" in graph_first and "[0:a:1]" not in graph_first
    assert "[0:a:1]" in graph_second and "[0:a:0]" not in graph_second
    # Only the source's own sound moves; the music input is untouched.
    assert graph_second == graph_first.replace("[0:a:0]", "[0:a:1]")

    plain = validate_timeline(timeline())
    simple = build_export_command("ffmpeg", Path("C:/Media/source.mkv"), tmp_path / "out.mp4", tmp_path / "c.ass", plain, audio_stream=1)
    assert "0:a:1?" in simple and "0:a:0?" not in simple


def _exports(tmp_path, **config) -> ExportService:
    service = ExportService.__new__(ExportService)
    service.config = SimpleNamespace(ffmpeg_path="ffmpeg", **config)
    return service


def test_an_untouched_clip_is_levelled_for_the_render_only(tmp_path, monkeypatch):
    calls = []

    def measure(ffmpeg, media_path, start, end, timeout=120.0, audio_stream=0):
        calls.append((Path(media_path).name, start, end, audio_stream))
        return {"start": start, "end": end, "loudness": -24.0, "peak": -9.0}

    monkeypatch.setattr(audio_levels, "measure_range", measure)
    saved = validate_timeline(timeline())
    service = _exports(tmp_path)

    rendered = service.auto_levelled(_source(("ita", 1), ("eng", 0)), tmp_path / "episode.mkv", saved)

    # Measured on the clip's own range, on the English track.
    assert calls == [("episode.mkv", saved["clip_start"], saved["clip_end"], 1)]
    # -24 LUFS raised 10 dB to -14: a gain of about 3.16 over the whole clip.
    assert rendered["audio_levels"] == [{"id": "level-export", "start": saved["clip_start"], "end": saved["clip_end"], "gain": 3.162}]
    assert "audio_levels" not in saved or not saved["audio_levels"]  # the saved timeline is not changed
    command = build_export_command("ffmpeg", Path("C:/Media/s.mkv"), tmp_path / "o.mp4", tmp_path / "c.ass", rendered, encoder="libx264")
    graph = command[command.index("-filter_complex") + 1]
    assert "volume=3.162000" in graph and "alimiter=limit=0.891" in graph


@pytest.mark.parametrize("change,why", [
    ({"audio_levels": [{"start": 10, "end": 20, "gain": 2}]}, "the user or a montage build already set levels"),
    ({"volume": 0.6}, "the user chose a volume"),
])
def test_a_clip_whose_sound_was_shaped_by_hand_is_rendered_as_saved(tmp_path, monkeypatch, change, why):
    monkeypatch.setattr(audio_levels, "measure_range", lambda *args, **kwargs: pytest.fail("must not measure: " + why))
    saved = validate_timeline(timeline(**change))
    assert _exports(tmp_path).auto_levelled(_source(("eng", 1)), tmp_path / "e.mkv", saved) is saved


def test_levelling_never_fails_or_distorts_an_export(tmp_path, monkeypatch):
    saved = validate_timeline(timeline())
    service = _exports(tmp_path)
    source = _source(("eng", 1))

    def broken(*args, **kwargs):
        raise audio_levels.AudioLevelError("could not measure the clip's sound")

    monkeypatch.setattr(audio_levels, "measure_range", broken)
    assert service.auto_levelled(source, tmp_path / "e.mkv", saved) is saved

    # Already at the target, or silent: nothing to change.
    for loudness in (-14.2, None, -60.0):
        monkeypatch.setattr(audio_levels, "measure_range", lambda *a, loudness=loudness, **k: {"start": 10.0, "end": 30.0, "loudness": loudness, "peak": -3.0})
        assert service.auto_levelled(source, tmp_path / "e.mkv", saved) is saved

    # A quiet clip that already peaks near full scale is raised only as far as
    # the limiter can absorb (peak -2 dBFS: +7 dB, not the +12 dB asked for).
    monkeypatch.setattr(audio_levels, "measure_range", lambda *a, **k: {"start": 10.0, "end": 30.0, "loudness": -26.0, "peak": -2.0})
    assert service.auto_levelled(source, tmp_path / "e.mkv", saved)["audio_levels"][0]["gain"] == pytest.approx(2.239, abs=0.002)

    # The switch turns it off entirely.
    assert _exports(tmp_path, auto_level_exports=False).auto_levelled(source, tmp_path / "e.mkv", saved) is saved
