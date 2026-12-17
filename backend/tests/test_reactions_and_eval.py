"""Wordless sound as evidence of a reaction, and the harness that scores the index
against the clips that were really exported."""
from __future__ import annotations

import json
import math
import struct
import wave

import pytest
from fastapi.testclient import TestClient

from backend.app.config import AppConfig
from backend.app.db import Database
from backend.app.main import create_app
from backend.app.services import pick_eval
from backend.app.services.episode_signals import transcript_markers
from backend.app.services.moment_index import MomentIndexService
from backend.app.services.reactions import energy_envelope, reaction_events, reaction_seconds

PROFILE = "show-pod"
RATE = 16000


def _wav(path, sections: list[tuple[float, float]]) -> None:
    """A mono WAV made of (seconds, loudness 0-1) stretches of tone."""
    frames = bytearray()
    for seconds, level in sections:
        for index in range(int(seconds * RATE)):
            frames += struct.pack("<h", int(level * 20000 * math.sin(index * 0.35)))
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(RATE)
        wav.writeframes(bytes(frames))


def _talk(start: float, seconds: float) -> list[tuple[float, float]]:
    """Back-to-back half-second words filling a stretch of speech."""
    return [(start + index * 0.5, start + index * 0.5 + 0.45) for index in range(int(seconds / 0.5))]


def test_sound_between_lines_is_found_and_silence_and_music_beds_are_not(tmp_path):
    audio = tmp_path / "episode.wav"
    # speech, a 2.5 s laugh, speech, a silent pause, speech, a 20 s music bed, speech
    _wav(audio, [(10, .5), (2.5, .45), (10, .5), (5, .0005), (10, .5), (20, .45), (10, .5)])
    words = _talk(0, 10) + _talk(12.5, 10) + _talk(27.5, 10) + _talk(57.5, 10)

    envelope = energy_envelope(audio)
    assert len(envelope) == 675                       # ten readings a second
    events = reaction_events(envelope, words)

    assert len(events) == 1
    assert events[0]["t"] == pytest.approx(9.95, abs=0.06)      # when the words stopped
    assert events[0]["duration"] == pytest.approx(2.2, abs=0.3) # the laugh, minus the guarded edges
    assert events[0]["level"] > 0.8                             # about as loud as the speech
    assert reaction_seconds(events, 0, 9) == events[0]["duration"]   # a reaction just after the last line counts
    assert reaction_seconds(events, 20, 40) == 0
    # Too little to judge: nothing is reported rather than guessed.
    assert reaction_events(envelope, words[:5]) == []
    assert reaction_events([], words) == []


def _library(tmp_path):
    client = TestClient(create_app(AppConfig(
        data_dir=tmp_path, database_path=tmp_path / "api.sqlite", cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "outputs", frontend_dist=tmp_path / "dist")))
    client.__enter__()
    ops = client.app.state.operations
    ops.db.execute("INSERT OR IGNORE INTO page_profiles(id,slug,name,config_json) VALUES (?,?,?,?)", (PROFILE, PROFILE, "Pod", "{}"))
    return client, ops


def _episode(ops, tmp_path, source_id="src-pod", audio=None) -> None:
    ops.db.execute(
        """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height,status,audio_path)
        VALUES (?,?,?,?,?,?,?,?,?,'ready',?)""",
        (source_id, str(tmp_path / f"{source_id}.mp4"), f"{source_id}.mp4", ".mp4", 1, f"hash-{source_id}", 1_200_000, 1920, 1080,
         str(audio) if audio else None))
    ops.db.execute("INSERT INTO transcripts(id,source_id,engine,model,text) VALUES (?,?,'faster-whisper','m','x')",
                   (f"tr-{source_id}", source_id))


def _words(ops, source_id: str, words: list[tuple[float, float]]) -> None:
    ops.db.execute("INSERT INTO transcript_segments(id,transcript_id,ordinal,start_ms,end_ms,text) VALUES (?,?,?,?,?,?)",
                   (f"seg-{source_id}", f"tr-{source_id}", 0, 0, int(words[-1][1] * 1000), "talk"))
    ops.db.executemany(
        "INSERT INTO transcript_words(id,transcript_id,segment_id,ordinal,start_ms,end_ms,text,normalized_text) VALUES (?,?,?,?,?,?,?,?)",
        [(f"w-{source_id}-{index}", f"tr-{source_id}", f"seg-{source_id}", index, int(start * 1000), int(end * 1000), "word", "word")
         for index, (start, end) in enumerate(words)])


def test_a_podcast_gets_reaction_markers_and_moment_evidence_but_no_ranking_bonus(tmp_path):
    client, ops = _library(tmp_path)
    try:
        audio = tmp_path / "pod.wav"
        _wav(audio, [(10, .5), (2.5, .45), (30, .5), (5, .0005), (30, .5)])
        _episode(ops, tmp_path, audio=audio)
        _words(ops, "src-pod", _talk(0, 10) + _talk(12.5, 30) + _talk(47.5, 30))

        # Reading the transcript never computes anything (it must stay instant)...
        assert ops.episode_signals.highlights("src-pod", cached_only=True)["reactions"] is None
        # ...the highlights call does, once, and keeps the result beside the episode.
        found = ops.source_highlights("src-pod")["reactions"]
        assert found["count"] == 1 and found["sound_seconds"] == pytest.approx(2.2, abs=0.3)
        assert (tmp_path / "cache" / "src-pod" / "reactions.json").is_file()
        cached = ops.episode_signals.highlights("src-pod", cached_only=True)
        assert cached["reactions"]["count"] == 1
        markers = transcript_markers(cached)
        assert len(markers) == 1 and markers[0][0] == pytest.approx(9.95, abs=0.06)
        assert markers[0][1].startswith("~ (sound, no words: 2.")

        # A moment that ends on the reaction carries it as evidence; one that does not has none.
        ops.save_moment_index("src-pod", PROFILE, [
            {"start_s": 0, "end_s": 9.9, "title": "Gets the laugh", "score": 70},
            {"start_s": 20, "end_s": 40, "title": "No reaction", "score": 70},
        ])
        moments = {moment["title"]: moment for moment in ops.list_moments(source_id="src-pod")["moments"]}
        assert moments["Gets the laugh"]["evidence"]["reaction_seconds"] == pytest.approx(2.2, abs=0.3)
        assert "reaction_seconds" not in moments["No reaction"]["evidence"]
        # Measured against real exports, wordless sound did not help the order, so it does not change it.
        assert moments["Gets the laugh"]["rank_score"] == moments["No reaction"]["rank_score"] == 70

        # A new transcript makes the saved reactions stale: they are worked out again.
        ops.db.execute("UPDATE transcripts SET updated_at='2030-01-01 00:00:00'")
        assert ops.episode_signals.highlights("src-pod", cached_only=True)["reactions"] is None
    finally:
        client.__exit__(None, None, None)


def test_laughs_are_evidence_only_and_the_readers_own_order_breaks_ties(tmp_path):
    db = Database(tmp_path / "moments.sqlite")
    db.migrate()
    db.execute("INSERT OR IGNORE INTO page_profiles(id,slug,name,config_json) VALUES (?,?,?,?)", (PROFILE, PROFILE, "Pod", "{}"))
    db.execute(
        """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height,status)
        VALUES ('src-tv','C:/tv.mkv','tv.mkv','.mkv',1,'hash-tv',3000000,1920,1080,'ready')""")
    db.execute("INSERT INTO transcripts(id,source_id,engine,model,text) VALUES ('tr-tv','src-tv','faster-whisper','m','x')")

    class Signals:
        def highlights(self, _source_id, cached_only=False):
            return {"youtube": None, "reactions": None,
                    "subtitles": {"events": [{"t": 105.0 + index, "kind": "laugh"} for index in range(5)]}}

    service = MomentIndexService(db, Signals())
    service.save("src-tv", PROFILE, [
        {"start_s": 100, "end_s": 160, "title": "Five laughs", "score": 72, "rank": 3,
         "scores": {"hook": 6, "standalone": 7, "payoff": 6, "reaction": 9}},
        {"start_s": 300, "end_s": 360, "title": "Reader's favourite", "score": 72, "rank": 1,
         "scores": {"hook": 9, "standalone": "8", "payoff": 99, "reaction": 4, "other": 5}},
        {"start_s": 500, "end_s": 560, "title": "Second", "score": 72, "rank": 2},
        {"start_s": 700, "end_s": 760, "title": "Higher score", "score": 80, "rank": 4},
        {"start_s": 900, "end_s": 960, "title": "No order given", "score": 72, "rank": "soon"},
    ])
    listed = service.list(source_id="src-tv")["moments"]
    # Score first; among equal scores the reader's forced order; unranked last.
    assert [moment["title"] for moment in listed] == ["Higher score", "Reader's favourite", "Second", "Five laughs", "No order given"]
    laughs = next(moment for moment in listed if moment["title"] == "Five laughs")
    assert laughs["evidence"]["laughs"] == 5 and laughs["rank_score"] == 72      # shown, not added to the rank
    favourite = next(moment for moment in listed if moment["title"] == "Reader's favourite")
    assert favourite["evidence"]["reader"] == {"rank": 1, "hook": 9.0, "standalone": 8.0, "payoff": 10.0, "reaction": 4.0}
    assert "reader" not in next(moment for moment in listed if moment["title"] == "No order given")["evidence"]


def _exported(ops, clip_id: str, start: float, end: float, status: str = "exported") -> None:
    ops.db.execute(
        """INSERT INTO clip_candidates(id,source_id,profile_id,start_ms,end_ms,original_start_ms,original_end_ms,title,
        transcript_excerpt,overall_score,hook_score,clarity_score,payoff_score,context_score,relevance_score,rationale,warnings_json,status)
        VALUES (?,?,?,?,?,?,?,?, '', 50,50,50,50,50,50,'','[]',?)""",
        (clip_id, "src-pod", PROFILE, int(start * 1000), int(end * 1000), int(start * 1000), int(end * 1000), clip_id, status))


def test_the_harness_scores_the_index_against_exported_clips(tmp_path):
    client, ops = _library(tmp_path)
    try:
        _episode(ops, tmp_path)
        ops.save_moment_index("src-pod", PROFILE, [
            {"start_s": 100, "end_s": 160, "title": "Top scored", "score": 90},
            {"start_s": 300, "end_s": 360, "title": "Second", "score": 80},
            {"start_s": 500, "end_s": 560, "title": "Third", "score": 70},
            {"start_s": 700, "end_s": 760, "title": "Fourth", "score": 60},
        ])
        _exported(ops, "clip-second", 290, 365)        # started 10 s earlier and ran 5 s longer than the moment
        _exported(ops, "clip-fourth", 700, 760)        # exactly the moment
        _exported(ops, "clip-elsewhere", 900, 960)     # a stretch the index never listed
        _exported(ops, "clip-draft", 100, 160, status="new")   # not exported: not evidence of anything

        report = client.get("/api/moments/evaluation", params={"details": True}).json()
        overall = report["overall"]
        assert (overall["exported_clips"], overall["matched"], overall["unmatched"]) == (3, 2, 1)
        assert overall["median_rank"] == 3 and overall["in_top_3"] == 0.5 and overall["in_top_5"] == 1.0
        assert overall["mean_reciprocal_rank"] == pytest.approx((1 / 2 + 1 / 4) / 2, abs=0.001)
        assert overall["median_start_error_s"] == 5.0 and overall["median_length_delta_s"] == 7.5
        assert [(row["candidate_id"], row["rank"], row["start_delta_s"], row["end_delta_s"]) for row in report["clips"]] == [
            ("clip-fourth", 4, 0.0, 0.0), ("clip-second", 2, -10.0, 5.0)]
        assert report["by_page"][PROFILE]["matched"] == 2

        # A proposed ranking is scored against the same exports before it is adopted.
        reversed_order = pick_eval.evaluate(ops.db, ops.moment_index, rank_score=lambda moment: -moment["score"])
        assert reversed_order["overall"]["median_rank"] == 2 and reversed_order["overall"]["in_top_3"] == 1.0
        assert client.get("/api/moments/evaluation", params={"profile_id": "show-none"}).json()["overall"]["matched"] == 0
    finally:
        client.__exit__(None, None, None)
