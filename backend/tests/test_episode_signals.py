"""Audience evidence beside transcripts: YouTube replay peaks/chapters and SDH subtitle tags."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from backend.app import mcp_server
from backend.app.services.episode_signals import (
    EpisodeSignalService, laugh_hotspots, raw_cues, replay_peaks, subtitle_events, transcript_markers, youtube_video_id,
)


@pytest.mark.parametrize("name,expected", [
    ("Ep 451 - A New Idea (feat. Guest) [example0001].mp4", "example0001"),
    ("Jamie Winter ｜ Weekly Interview w⧸ Guest Voice #101 [example0002].mp4", "example0002"),
    ("OPEN MIC #515 - JAMIE WINTER [example0003].mp4", "example0003"),
    ("Field.Notes.S02E05.1080p.WEBRip.x265-Sample[sample.v1].mp4", None),
    ("Field.Notes.S05E08.1080p.WEB.h264-test.mkv", None),
])
def test_youtube_ids_come_only_from_downloader_suffixes(name, expected):
    assert youtube_video_id(name) == expected


def _interview_graph():
    """Synthetic interview: 100 bins over 112 min, ad chapters and an intro spike."""
    duration = 6716.0
    step = duration / 100
    values = [0.2] * 100
    spikes = {0: .97, 7: .81, 10: .80, 25: .77, 48: .71, 89: 1.0}  # intro, 7:50, 11:11, Sponsor, Ad Break, 99:37
    for index, value in spikes.items():
        values[index] = value
    heatmap = [{"start_time": i * step, "end_time": (i + 1) * step, "value": v} for i, v in enumerate(values)]
    chapters = [
        {"start_time": 0, "end_time": 300, "title": "Intro"},
        {"start_time": 300, "end_time": 640, "title": "The opening story"},
        {"start_time": 640, "end_time": 1600, "title": "Studio producer"},
        {"start_time": 1600, "end_time": 2000, "title": "Sponsor"},
        {"start_time": 2000, "end_time": 3064, "title": "Audience questions"},
        {"start_time": 3064, "end_time": 3247, "title": "Ad Break"},
        {"start_time": 3247, "end_time": duration, "title": "Viewer Question"},
    ]
    return heatmap, chapters, duration


def test_replay_peaks_skip_ads_and_intro_and_keep_real_moments():
    heatmap, chapters, duration = _interview_graph()
    peaks, skipped = replay_peaks(heatmap, chapters, duration)

    assert [p["chapter"] for p in peaks] == ["Viewer Question", "The opening story", "Studio producer"]
    assert peaks[1]["start_s"] == pytest.approx(7 * duration / 100, abs=.1)
    assert skipped == 3  # intro, Sponsor, Ad Break


def test_quiet_graphs_keep_secondary_peaks_that_stand_out_from_their_own_baseline():
    # The intro and ad sections must be excluded despite their high scores.
    step = 4216 / 100
    values = [0.09] * 100
    for index, value in {1: .58, 13: .37, 48: .31, 53: .93, 85: 1.0, 90: .29}.items():
        values[index] = value
    heatmap = [{"start_time": i * step, "end_time": (i + 1) * step, "value": v} for i, v in enumerate(values)]
    chapters = [{"start_time": 0, "end_time": 1929, "title": "Opening story"},
                {"start_time": 1929, "end_time": 2280, "title": "advertz"},
                {"start_time": 2280, "end_time": 4216, "title": "Closing story"}]

    peaks, skipped = replay_peaks(heatmap, chapters, 4216)

    assert [p["score"] for p in peaks] == [1.0, .37, .29]
    assert skipped == 3  # the intro spike and two ad-section spikes


SDH = """1
00:00:01,000 --> 00:00:03,000
[Jordan] Here we go.

2
00:00:04,000 --> 00:00:05,500
[Karin laughing]

3
00:00:06,000 --> 00:00:07,000
- [Karin over the radio] Is it bent?
- (LAUGHTER)

4
00:00:30,000 --> 00:00:31,000
[banging]

5
00:00:40,000 --> 00:00:41,000
[soft music]

6
00:00:45,000 --> 00:00:46,000
[crowd cheering]
"""


def test_sdh_tags_become_speakers_laughs_crowd_music_and_sounds():
    events = subtitle_events(raw_cues(SDH))
    kinds = [(e["kind"], e["who"]) for e in events]

    assert kinds == [("speaker", "Jordan"), ("laugh", "Karin"), ("speaker", "Karin"), ("laugh", None),
                     ("sound", None), ("music", None), ("crowd", None)]
    hot = laugh_hotspots(events)
    assert hot[0]["reactions"] == 3 and hot[0]["who_laughs"] == ["Karin"]


class _Db:
    def __init__(self, row):
        self.row = row

    def query_one(self, _sql, _params=()):
        return self.row


def _service(tmp_path, filename, runs):
    episode = tmp_path / filename
    episode.write_bytes(b"video")
    config = SimpleNamespace(ffmpeg_path="ffmpeg", ffprobe_path=str(tmp_path / "no-ffprobe.exe"), ytdlp_path="yt-dlp")
    heatmap, chapters, duration = _interview_graph()

    def run(command, _cancelled, _timeout=600.):
        runs.append(command[0])
        return json.dumps({"id": "example0002", "title": "Guest #101", "duration": duration, "view_count": 10,
                           "heatmap": heatmap, "chapters": chapters})

    service = EpisodeSignalService(_Db({"id": "src-test", "filename": filename, "original_path": str(episode)}),
                                   config, lambda _sid: tmp_path / "cache", run=run, now=lambda: 1000.)
    return service, episode


def test_highlights_fetch_once_then_serve_from_cache(tmp_path):
    runs = []
    service, _ = _service(tmp_path, "Guest Voice #101 [example0002].mp4", runs)

    assert service.highlights("src-test", cached_only=True)["youtube"] is None  # never fetches when asked not to
    first = service.highlights("src-test")
    second = service.highlights("src-test")

    assert runs == ["yt-dlp"]
    assert first["youtube"]["replay_peaks"][1]["chapter"] == "The opening story"
    assert second["youtube"] == first["youtube"]
    assert (tmp_path / "cache" / "episode-signals.json").is_file()


def test_tv_episode_reads_sidecar_sdh_tags_and_skips_youtube(tmp_path):
    runs = []
    name = "Field.Notes.S02E05.1080p.WEBRip.x265-Sample[sample.v1].mp4"
    service, episode = _service(tmp_path, name, runs)
    subs = tmp_path / "Subs" / episode.stem
    subs.mkdir(parents=True)
    (subs / "2_English.srt").write_text("1\n00:00:01,000 --> 00:00:02,000\nNo tags here.\n", encoding="utf-8")
    (subs / "3_English.srt").write_text(SDH, encoding="utf-8")

    result = service.highlights("src-test")

    assert runs == []  # no YouTube id, nothing fetched
    assert result["youtube"] is None
    assert result["subtitles"]["track"] == "3_English.srt"
    assert result["subtitles"]["laughs"] == 2 and result["subtitles"]["named_speakers"] == {"Karin": 1, "Jordan": 1}
    markers = [text for _t, text in transcript_markers(result)]
    assert "~ (karin laughing)" in markers and "~ (crowd cheering)" in markers


def test_transcript_weaves_in_markers_and_subtitle_speakers(monkeypatch):
    monkeypatch.setattr(mcp_server, "_source_details", lambda _sid: {
        "duration": 120,
        "transcript": {"segments": [
            {"start": 0.9, "end": 3.0, "text": "Here we go.", "speaker": None},
            {"start": 6.0, "end": 7.0, "text": "Is it bent?", "speaker": "SPEAKER_01"},
        ]},
    })
    highlights = {"youtube": {"chapters": [{"start_s": 0.0, "end_s": 60.0, "title": "Harvest", "ad": False}],
                              "replay_peaks": [{"start_s": 5.0, "end_s": 50.0, "score": .9, "chapter": "Harvest"}]},
                  "subtitles": {"events": subtitle_events(raw_cues(SDH))}}
    calls = []
    monkeypatch.setattr(mcp_server, "_request", lambda method, path, body=None, timeout=120: calls.append(path) or highlights)

    text = mcp_server.get_transcript("src-test", 0, 60)

    lines = text["segments_text"].splitlines()
    assert lines[0] == "[0:00] ## CHAPTER: Harvest"
    assert lines[1] == "[0:00.9-0:03.0] Jordan (subtitles): Here we go."
    assert "[0:04] ~ (karin laughing)" in lines and any(">> REPLAY PEAK #1" in line for line in lines)
    assert "[0:06.0-0:07.0] SPEAKER_01: Is it bent?" in lines
    assert text["segment_count"] == 2
    assert calls and "cached_only=true" in calls[0]


def test_transcript_still_reads_when_highlights_are_unavailable(monkeypatch):
    monkeypatch.setattr(mcp_server, "_source_details", lambda _sid: {
        "duration": 60, "transcript": {"segments": [{"start": 0, "end": 2, "text": "Hello.", "speaker": "A"}]}})

    def down(*_args, **_kwargs):
        raise RuntimeError("Clipzzz Clip Studio is not running")

    monkeypatch.setattr(mcp_server, "_request", down)
    assert mcp_server.get_transcript("src-test", 0, 60)["segments_text"] == "[0:00.0-0:02.0] A: Hello."


def test_highlights_tool_hides_the_raw_event_list(monkeypatch):
    monkeypatch.setattr(mcp_server, "_request", lambda method, path, body=None, timeout=120: {
        "youtube": None, "subtitles": {"laughs": 2, "events": [{"t": 1}]}, "notes": []})
    result = mcp_server.get_episode_highlights("src-test")
    assert result["subtitles"] == {"laughs": 2}
