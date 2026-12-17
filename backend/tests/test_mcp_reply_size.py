"""Agent tool replies must be small enough for a model to read.

The HTTP API answers the editor and returns everything (a clip comes with every
word of its episode). Sent to an agent as-is, those replies were refused as too
large and the agent then edited clips blind.
"""
from __future__ import annotations

import json

import pytest

from backend.app import mcp_server


def _episode_clip() -> dict:
    """What GET /candidates/<id> returns: a 60 s clip inside a 2 h episode."""
    words = [
        {"id": f"word-{index:05d}", "text": "word", "start": index * 0.4, "end": index * 0.4 + 0.3,
         "confidence": 0.93, "speaker": "SPEAKER_00"}
        for index in range(18_000)
    ]
    segments = [
        {"id": f"seg-{index:04d}", "text": f"Line number {index} of the episode.", "start": index * 4.0,
         "end": index * 4.0 + 3.6, "speaker": "Jordan" if index % 2 else None}
        for index in range(1_800)
    ]
    caption_words = [
        {"id": f"cap-{index}", "text": "word", "originalText": "word", "start": 1000 + index * 0.4,
         "end": 1000.3 + index * 0.4, "confidence": 0.9, "lineBreakAfter": False}
        for index in range(150)
    ]
    return {
        "id": "clip-one", "title": "The tractor", "status": "new", "profile_id": "show-field-notes",
        "source_id": "src-one", "source_name": "episode.mkv", "start": 1000.0, "end": 1060.0, "duration": 60.0,
        "scores": {"overall": 81}, "selection_reason": "Agent pick", "warnings": [],
        "media_url": "/api/sources/src-one/media", "waveform_url": "/api/sources/src-one/waveform",
        "source": {"id": "src-one", "path": "D:/episodes/episode.mkv"},
        "words": words, "segments": segments, "timeline_revision": 7,
        "timeline": {
            "clip_start": 1000.0, "clip_end": 1060.0, "layout": "center",
            "cuts": [{"id": "cut-1", "start": 1010.0, "end": 1012.5}],
            "camera_scenes": [{"id": "scene-1", "start": 1000.0, "end": 1030.0}, {"id": "scene-2", "start": 1030.0, "end": 1060.0}],
            "captions": {"enabled": True, "style": {"fontSize": 64}, "words": caption_words},
        },
        "edit_history": [{"id": f"rev-{index}", "label": "Autosave", "created_at": "2026-11-01 10:00:00"} for index in range(50)],
    }


def test_reading_a_clip_returns_the_clip_not_the_whole_episode(monkeypatch):
    full = _episode_clip()
    assert len(json.dumps(full)) > 1_500_000
    monkeypatch.setattr(mcp_server, "_request", lambda method, path, body=None, timeout=120: full)

    clip = mcp_server.get_candidate("clip-one")

    assert len(json.dumps(clip)) < 45_000
    assert "words" not in clip and "segments" not in clip and "source" not in clip
    # Everything needed to edit and save is still there, untouched.
    assert clip["timeline"] == full["timeline"]
    assert clip["timeline_revision"] == 7 and clip["title"] == "The tractor"
    assert clip["summary"] == {
        "clip_start": 1000.0, "clip_end": 1060.0, "finished_length_s": 57.5, "layout": "center",
        "camera_scene_count": 2, "cut_count": 1, "caption_word_count": 150, "scene_order_set": False,
    }
    # The transcript in and just around the clip, with start and end per line.
    lines = clip["transcript_around_clip"].splitlines()
    assert lines[0] == "[16:24.0-16:27.6] ?: Line number 246 of the episode. (outside the clip)"
    assert "[16:40.0-16:43.6] ?: Line number 250 of the episode." in lines
    assert lines[-1] == "[17:52.0-17:55.6] ?: Line number 268 of the episode. (outside the clip)"
    assert len(clip["edit_history"]) == 8


def test_a_clip_read_without_caption_words_cannot_be_saved_whole_by_mistake(monkeypatch):
    full = _episode_clip()
    calls = []

    def request(method, path, body=None, timeout=120):
        calls.append((method, path))
        return full if method == "GET" else {"timeline": {**full["timeline"], "volume": 0.8}, "revision": 8}

    monkeypatch.setattr(mcp_server, "_request", request)
    lean = mcp_server.get_candidate("clip-one", include_caption_words=False)

    assert len(json.dumps(lean)) < 6_000
    assert "words" not in lean["timeline"]["captions"] and lean["timeline"]["captions"]["style"] == {"fontSize": 64}
    assert "150 caption words not included" in lean["caption_words"]
    # Saving that timeline whole would delete all 150 captions: refused, nothing sent.
    with pytest.raises(RuntimeError, match="merge=true"):
        mcp_server.update_clip_timeline("clip-one", {**lean["timeline"], "volume": 0.8}, expected_revision=7)
    assert calls == [("GET", "/candidates/clip-one")]

    saved = mcp_server.update_clip_timeline("clip-one", {"volume": 0.8}, expected_revision=7, merge=True)
    # The reply confirms the save without echoing the timeline back.
    assert saved == {
        "saved": True, "candidate_id": "clip-one", "revision": 8, "fields_sent": ["volume"],
        "now_saved": {
            "clip_start": 1000.0, "clip_end": 1060.0, "finished_length_s": 57.5, "layout": "center",
            "camera_scene_count": 2, "cut_count": 1, "caption_word_count": 150, "scene_order_set": False,
        },
    }


def test_library_lists_are_compact_and_paged(monkeypatch):
    sources = [
        {"id": f"src-{index}", "name": f"Field Notes S01E{index:02d}" if index < 8 else f"Podcast {index}",
         "filename": f"file-{index}.mkv", "duration": 3000.123, "status": "ready", "created_at": "2026-10-01",
         "path": "D:/long/path/" + "x" * 200, "proxy_url": "/api/x", "waveform_url": "/api/y", "width": 1920,
         "height": 1080, "fps": 25, "display_ratio": 1.777, "original_available": index != 3}
        for index in range(400)
    ]
    clips = [
        {"id": f"clip-{index}", "title": f"Clip {index}", "status": "new", "source_id": "src-1", "source_name": "a.mkv",
         "start": 10.0, "end": 70.0, "duration": 60.0, "overall_score": 70, "transcript_excerpt": "word " * 300,
         "scores": {"hook": 1}, "warnings": [], "template_id": "t", "profile_id": "p"}
        for index in range(150)
    ]
    jobs = (
        [{"id": "job-run", "type": "process_source", "status": "running", "stage": "Transcribing", "progress": .4,
          "source_id": "src-1", "result": {"big": "x" * 5000}}]
        + [{"id": f"job-{index}", "type": "process_source", "status": "failed" if index == 0 else "completed",
            "source_id": f"src-{index}", "error": "boom " * 400 if index == 0 else None, "result": {"big": "x" * 5000}}
           for index in range(300)]
    )
    replies = {"/sources": sources, "/jobs": jobs}
    monkeypatch.setattr(mcp_server, "_request", lambda method, path, body=None, timeout=120:
                        replies.get(path, clips))

    listed = mcp_server.list_sources()
    assert len(json.dumps(listed)) < 25_000
    assert listed[0] == {"id": "src-0", "status": "ready", "created_at": "2026-10-01",
                         "name": "Field Notes S01E00", "duration_s": 3000.1}
    assert listed[3]["original_available"] is False
    assert len(listed) == 151 and listed[-1] == {"note": "250 more not shown. Pass query to narrow the list or pass offset=150."}
    assert [row["id"] for row in mcp_server.list_sources(limit=2, offset=150)[:2]] == ["src-150", "src-151"]
    found = mcp_server.list_sources(query="field notes")
    assert len(found) == 8 and all("Field Notes" in row["name"] for row in found)

    page = mcp_server.list_candidates("p")
    assert len(json.dumps(page)) < 30_000
    assert len(page) == 61 and "90 more not shown" in page[-1]["note"]
    assert page[0]["id"] == "clip-0" and len(page[0]["excerpt"]) == 140 and "transcript_excerpt" not in page[0]

    status = mcp_server.get_processing_status()
    assert len(json.dumps(status)) < 6_000
    assert status[0]["id"] == "job-run" and "result" not in status[0]
    assert len(status[1]["error"]) == 400
    assert len(status) == 17 and status[-1] == {"note": "285 older finished jobs not shown. Raise recent_finished or pass source_id."}
    assert [row["id"] for row in mcp_server.get_processing_status(source_id="src-1")] == ["job-run", "job-1"]


def test_source_details_summarise_the_transcript_instead_of_returning_it(monkeypatch):
    full = {
        "id": "src-one", "name": "episode.mkv", "technical": {"duration": 7200.0},
        "transcript": {
            "id": "tr-one", "language": "en", "model": "large-v3", "word_count": 18_000, "segment_count": 1_800,
            "text": "word " * 18_000, "speakers": [{"id": "spk-1", "label": "SPEAKER_00"}],
            "segments": [{"id": f"s{index}", "text": "line", "words": [{"text": "line"}] * 10} for index in range(1_800)],
            "ungrouped_words": [],
        },
    }
    monkeypatch.setattr(mcp_server, "_request", lambda method, path, body=None, timeout=120: full)

    details = mcp_server.get_source_details("src-one")

    assert len(json.dumps(details)) < 1_000
    assert details["transcript"]["word_count"] == 18_000 and details["transcript"]["speakers"] == [{"id": "spk-1", "label": "SPEAKER_00"}]
    assert "segments" not in details["transcript"] and "get_transcript" in details["transcript"]["text"]
    assert details["technical"] == {"duration": 7200.0}
