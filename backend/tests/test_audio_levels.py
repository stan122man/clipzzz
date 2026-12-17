from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from backend.app.domain import ValidationError, validate_timeline
from backend.app.services import audio_levels
from backend.app.services.exports import _audio_filter, build_export_command
from backend.app.services.montages import shift_timeline


def timeline(**extra):
    value = {
        "clip_start": 10.0,
        "clip_end": 30.0,
        "layout": "center",
        "crop": {"x": 0.5, "y": 0.5, "zoom": 1.0},
        "crop_keyframes": [],
        "volume": 1.0,
        "captions": {"words": [], "style": {}},
        "keep_pauses": True,
    }
    value.update(extra)
    return value


def audio_graph(value, duration=20.0):
    validated = validate_timeline(value)
    cuts = [(cut["start"] - validated["clip_start"], cut["end"] - validated["clip_start"]) for cut in validated["cuts"]]
    return _audio_filter(validated, cuts, duration, 0)


def test_levels_are_validated_sorted_and_left_out_when_empty():
    assert "audio_levels" not in validate_timeline(timeline())
    assert "audio_levels" not in validate_timeline(timeline(audio_levels=[]))
    validated = validate_timeline(timeline(audio_levels=[
        {"id": "b", "start": 20, "end": 30, "gain": 0.5},
        {"id": "a", "start": 10, "end": 20, "gain": 2},
    ]))
    assert validated["audio_levels"] == [
        {"id": "a", "start": 10.0, "end": 20.0, "gain": 2.0},
        {"id": "b", "start": 20.0, "end": 30.0, "gain": 0.5},
    ]


def test_trimming_the_clip_shortens_or_drops_levels_instead_of_blocking_the_save():
    validated = validate_timeline(timeline(clip_start=15.0, audio_levels=[
        {"id": "gone", "start": 10, "end": 14, "gain": 2},
        {"id": "cut", "start": 12, "end": 18, "gain": 1.5},
        {"id": "past", "start": 28, "end": 40, "gain": 0.5},
    ]))
    assert validated["audio_levels"] == [
        {"id": "cut", "start": 15.0, "end": 18.0, "gain": 1.5},
        {"id": "past", "start": 28.0, "end": 30.0, "gain": 0.5},
    ]


@pytest.mark.parametrize("levels, message", [
    ([{"start": 10, "end": 20, "gain": 5}], "between 0 and 4"),
    ([{"start": 10, "end": 20, "gain": -1}], "between 0 and 4"),
    ([{"start": 10, "end": 20, "gain": 2}, {"start": 19, "end": 25, "gain": 1}], "must not overlap"),
    ("loud", "must be an array"),
])
def test_invalid_levels_are_rejected(levels, message):
    with pytest.raises(ValidationError, match=message):
        validate_timeline(timeline(audio_levels=levels))


def test_clip_without_levels_keeps_its_existing_audio_graph():
    assert audio_graph(timeline()) == ""
    assert audio_graph(timeline(audio_levels=[{"start": 10, "end": 20, "gain": 1}])) == ""


def test_levels_set_the_gain_of_their_own_source_range_only():
    graph = audio_graph(timeline(audio_levels=[{"start": 15, "end": 22, "gain": 0.5}]))
    assert "[0:a:0]atrim=start=0.000:end=5.000,asetpts=PTS-STARTPTS[alevel0]" in graph
    assert "[0:a:0]atrim=start=5.000:end=12.000,asetpts=PTS-STARTPTS,volume=0.500000[alevel1]" in graph
    assert "[0:a:0]atrim=start=12.000:end=20.000,asetpts=PTS-STARTPTS[alevel2]" in graph
    assert "[alevel0][alevel1][alevel2]concat=n=3:v=0:a=1,volume=1.000000[aout]" in graph
    assert "alimiter" not in graph  # nothing was boosted


def test_boosted_levels_are_caught_by_a_limiter_and_keep_the_clip_volume():
    graph = audio_graph(timeline(volume=0.8, audio_levels=[{"start": 10, "end": 20, "gain": 3}]))
    assert "volume=3.000000[alevel0]" in graph
    assert graph.endswith("concat=n=2:v=0:a=1,volume=0.800000,alimiter=limit=0.891:level=0:latency=1[aout]")


def test_levels_follow_cuts_and_keep_the_full_kept_duration():
    graph = audio_graph(timeline(
        cuts=[{"id": "cut", "start": 14, "end": 16}],
        audio_levels=[{"start": 12, "end": 18, "gain": 2}],
    ))
    # Kept: 0-4 and 6-20 (clip-relative); the level covers 2-8.
    assert "atrim=start=0.000:end=2.000,asetpts=PTS-STARTPTS[alevel0]" in graph
    assert "atrim=start=2.000:end=4.000,asetpts=PTS-STARTPTS,volume=2.000000[alevel1]" in graph
    assert "atrim=start=6.000:end=8.000,asetpts=PTS-STARTPTS,volume=2.000000[alevel2]" in graph
    assert "atrim=start=8.000:end=20.000,asetpts=PTS-STARTPTS[alevel3]" in graph
    assert "concat=n=4" in graph


def test_levels_stay_on_their_footage_when_chunks_are_reordered():
    scenes = [
        {"id": "one", "start": 10, "end": 20, "crop": {"x": .5, "y": .5, "zoom": 1}},
        {"id": "two", "start": 20, "end": 30, "crop": {"x": .5, "y": .5, "zoom": 1}},
    ]
    graph = audio_graph(timeline(camera_scenes=scenes, scene_order=["two", "one"], audio_levels=[{"start": 20, "end": 30, "gain": 0.25}]))
    assert "atrim=start=10.000:end=20.000,asetpts=PTS-STARTPTS,volume=0.250000[alevel0]" in graph
    assert "atrim=start=0.000:end=10.000,asetpts=PTS-STARTPTS[alevel1]" in graph


def test_levels_mix_under_music_and_reach_the_export_command(tmp_path):
    music = tmp_path / "theme.wav"
    music.write_bytes(b"fixture")
    value = timeline(
        audio_levels=[{"start": 10, "end": 20, "gain": 2}],
        music={"asset": str(music), "name": "theme", "start": 10, "end": 30, "asset_start": 0, "volume": .2},
    )
    command = build_export_command("ffmpeg", Path("C:/Media/source.mp4"), tmp_path / "out.mp4", tmp_path / "captions.ass", validate_timeline(value), encoder="libx264")
    graph = command[command.index("-filter_complex") + 1]
    assert "volume=2.000000[alevel0]" in graph and "[abase]" in graph
    assert "amix=inputs=2:duration=first" in graph
    assert "[aout]" in command and "-af" not in command


def test_montage_extension_moves_levels_with_their_part():
    shifted = shift_timeline(
        validate_timeline(timeline(clip_start=0.0, clip_end=20.0, audio_levels=[
            {"id": "a", "start": 0, "end": 10, "gain": 2}, {"id": "b", "start": 10, "end": 20, "gain": 0.5},
        ])),
        piece_start=10.0, piece_end=20.0, delta_before=2.0, delta_after=0.0, added_words=[],
    )
    assert [(item["start"], item["end"]) for item in shifted["audio_levels"]] == [(0.0, 10.0), (12.0, 22.0)]


def test_ebur128_summary_is_parsed_and_silence_is_not_a_number():
    report = """
[Parsed_ebur128_0 @ 000] Summary:

  Integrated loudness:
    I:         -19.7 LUFS
    Threshold: -30.2 LUFS

  Loudness range:
    LRA:         4.1 LU

  True peak:
    Peak:       -3.4 dBFS
"""
    assert audio_levels.parse_loudness(report) == (-19.7, -3.4)
    assert audio_levels.parse_loudness("Summary:\n I: -inf LUFS\n Peak: -inf dBFS") == (None, None)
    assert audio_levels.parse_loudness("") == (None, None)


def test_parts_are_matched_to_one_shared_loudness():
    result = audio_levels.suggest_levels([
        {"start": 0, "end": 10, "loudness": -14.0, "peak": -1.0, "label": "A"},
        {"start": 10, "end": 20, "loudness": -20.0, "peak": -8.0, "label": "B"},
    ])
    assert result["target_lufs"] == -14.0
    assert [item["id"] for item in result["audio_levels"]] == ["level-auto-1"]  # A already sits on target
    assert result["audio_levels"][0]["gain"] == pytest.approx(1.995, abs=.01)
    assert result["parts"][0]["gain"] == 1.0 and result["parts"][1]["gain_db"] == 6.0


def test_a_part_that_cannot_be_raised_lowers_the_shared_target_a_little():
    result = audio_levels.suggest_levels([
        {"start": 0, "end": 10, "loudness": -13.0, "peak": -0.5},
        {"start": 10, "end": 20, "loudness": -28.0, "peak": -14.0},
    ])
    # The quiet part can gain at most 12 dB, reaching -16: both meet there.
    assert result["target_lufs"] == -16.0
    gains = {item["id"]: item["gain"] for item in result["audio_levels"]}
    assert gains["level-auto-0"] == pytest.approx(10 ** (-3 / 20), abs=.01)
    assert gains["level-auto-1"] == 4.0
    assert all(not part["note"] for part in result["parts"])


def test_near_silent_parts_are_left_alone_and_never_drag_everything_down():
    result = audio_levels.suggest_levels([
        {"start": 0, "end": 10, "loudness": -15.0, "peak": -2.0},
        {"start": 10, "end": 20, "loudness": -45.0, "peak": -30.0},
        {"start": 20, "end": 30, "loudness": None, "peak": None},
        {"start": 30, "end": 40, "loudness": -55.0, "peak": -40.0},
    ])
    assert result["target_lufs"] == -20.0  # dropped by the 6 dB limit, not to the quiet part
    parts = result["parts"]
    assert parts[1]["gain"] == 4.0 and "still a little quieter" in parts[1]["note"]
    assert parts[2]["gain"] == 1.0 and parts[3]["gain"] == 1.0
    assert "left unchanged" in parts[2]["note"]


def test_clip_volume_counts_towards_the_target_and_mute_is_refused():
    result = audio_levels.suggest_levels([{"start": 0, "end": 10, "loudness": -20.0, "peak": -10.0}], clip_volume=2.0)
    assert result["audio_levels"] == []  # 2x already lifts -20 to -14
    with pytest.raises(audio_levels.AudioLevelError, match="muted"):
        audio_levels.suggest_levels([{"start": 0, "end": 10, "loudness": -20.0, "peak": -10.0}], clip_volume=0)


def test_default_ranges_group_neighbouring_stretches_of_one_episode():
    pieces = [
        {"start": 0, "end": 10, "source_id": "ep-1", "title": "Roomba"},
        {"start": 10, "end": 14, "source_id": "ep-1", "title": "Roomba tail"},
        {"start": 14, "end": 30, "source_id": "ep-2", "title": "Basketball"},
    ]
    assert audio_levels.default_ranges(0, 30, pieces) == [
        {"start": 0, "end": 14, "label": "Roomba"},
        {"start": 14, "end": 30, "label": "Basketball"},
    ]
    assert audio_levels.default_ranges(5, 25, []) == [{"start": 5, "end": 25, "label": "Whole clip"}]
    assert audio_levels.default_ranges(0, 30, pieces[:2]) == [{"start": 0, "end": 30, "label": "Whole clip"}]


def test_custom_ranges_must_fit_the_clip_and_not_overlap():
    assert audio_levels.normalize_ranges([{"start": 5, "end": 12}, {"start": 0, "end": 5}], 2, 10) == [(2, 5), (5, 10)]
    with pytest.raises(audio_levels.AudioLevelError, match="at least"):
        audio_levels.normalize_ranges([{"start": 0, "end": 0.1}], 0, 10)
    with pytest.raises(audio_levels.AudioLevelError, match="overlap"):
        audio_levels.normalize_ranges([{"start": 0, "end": 6}, {"start": 5, "end": 9}], 0, 10)


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="real FFmpeg loudness check")
def test_real_render_brings_a_quiet_and_a_loud_part_to_the_same_loudness(tmp_path):
    ffmpeg = shutil.which("ffmpeg")
    source = tmp_path / "source.wav"
    subprocess.run([
        ffmpeg, "-v", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=4", "-f", "lavfi", "-i", "sine=frequency=440:duration=4",
        "-filter_complex", "[0:a]volume=0.3[quiet];[1:a]volume=1.0[loud];[quiet][loud]concat=n=2:v=0:a=1", str(source),
    ], check=True)
    before = audio_levels.measure_ranges(ffmpeg, source, [(0.0, 4.0), (4.0, 8.0)])
    assert before[1]["loudness"] - before[0]["loudness"] == pytest.approx(10.5, abs=1.0)

    suggestion = audio_levels.suggest_levels(before)
    value = validate_timeline(timeline(clip_start=0.0, clip_end=8.0, audio_levels=suggestion["audio_levels"]))
    graph = _audio_filter(value, [], 8.0, 0)
    assert "alimiter" in graph
    output = tmp_path / "levelled.wav"
    subprocess.run([ffmpeg, "-v", "error", "-y", "-i", str(source), "-filter_complex", graph, "-map", "[aout]", str(output)], check=True)

    after = audio_levels.measure_ranges(ffmpeg, output, [(0.0, 4.0), (4.0, 8.0)])
    assert after[0]["loudness"] == pytest.approx(after[1]["loudness"], abs=1.0)
    assert after[0]["loudness"] == pytest.approx(suggestion["target_lufs"], abs=1.0)
    duration = float(subprocess.check_output([
        shutil.which("ffprobe") or "ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(output),
    ]).decode().strip())
    assert duration == pytest.approx(8.0, abs=.02)
