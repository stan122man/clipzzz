from __future__ import annotations

import json
import shutil
import subprocess
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app.config import AppConfig
from backend.app.main import create_app
from backend.app.services.codex_agent import STANLEY_TOOLS
from backend.app.services.montages import MontageError, MontageService
from backend.app.services.operations import StudioOperations


PROFILE = "profile-comedy"


def config(tmp_path: Path, episode_library_dir: Path | None = None) -> AppConfig:
    return AppConfig(
        data_dir=tmp_path,
        database_path=tmp_path / "montages.sqlite",
        cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "outputs",
        frontend_dist=tmp_path / "dist",
        episode_library_dir=episode_library_dir,
    )


def seed_source(ops: StudioOperations, source_id: str, duration_ms: int = 600_000) -> None:
    ops.db.execute(
        """INSERT OR IGNORE INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height,fps_num,fps_den)
           VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
        (source_id, f"C:/episodes/{source_id}.mp4", f"{source_id}.mp4", ".mp4", 100, f"hash-{source_id}", duration_ms, 1920, 1080, 25, 1),
    )


def seed_transcript(ops: StudioOperations, source_id: str, words: list[tuple[int, int, str, str | None]]) -> None:
    transcript_id = f"tr-{source_id}"
    ops.db.execute(
        "INSERT OR IGNORE INTO transcripts(id,source_id,engine,language,text) VALUES (?,?,?,?,?)",
        (transcript_id, source_id, "test", "en", " ".join(word[2] for word in words)),
    )
    for ordinal, (start_ms, end_ms, text, speaker) in enumerate(words):
        speaker_id = None
        if speaker:
            speaker_id = f"spk-{source_id}-{speaker}"
            ops.db.execute(
                "INSERT OR IGNORE INTO speakers(id,source_id,label,display_name) VALUES (?,?,?,?)",
                # A human-named speaker (display name differs from the automatic
                # label) is the same person across episodes.
                (speaker_id, source_id, speaker, f"{speaker.title()} Field-Farm"),
            )
        ops.db.execute(
            """INSERT INTO transcript_words(id,transcript_id,ordinal,start_ms,end_ms,text,normalized_text,speaker_id)
               VALUES (?,?,?,?,?,?,?,?)""",
            (f"w-{source_id}-{ordinal}", transcript_id, ordinal, start_ms, end_ms, text, text.lower(), speaker_id),
        )


def seed_clip(ops: StudioOperations, candidate_id: str, source_id: str, start_ms: int, end_ms: int, profile_id: str = PROFILE) -> None:
    seed_source(ops, source_id)
    ops.db.execute(
        """INSERT INTO clip_candidates(
           id,source_id,profile_id,start_ms,end_ms,original_start_ms,original_end_ms,title,transcript_excerpt,
           overall_score,hook_score,clarity_score,payoff_score,context_score,relevance_score,rationale,warnings_json)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (candidate_id, source_id, profile_id, start_ms, end_ms, start_ms, end_ms, f"Moment {candidate_id}", "words", 80, 80, 80, 80, 80, 80, "rules", "[]"),
    )


def wait_for(predicate, timeout: float = 15.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(0.05)
    raise AssertionError("timed out waiting for the montage job")


def make_test_video(ffmpeg: str, path: Path, seconds: float) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", f"testsrc=size=320x180:rate=25",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
            "-t", f"{seconds:.3f}", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-ac", "2", str(path),
        ],
        check=True,
    )


def test_create_montage_validates_clips_and_records_one_build_job(tmp_path):
    ops = StudioOperations(config(tmp_path))
    try:
        seed_clip(ops, "clip-a", "ep-1", 10_000, 25_000)
        seed_clip(ops, "clip-b", "ep-2", 40_000, 52_000)
        seed_clip(ops, "clip-other", "ep-3", 0, 9_000, profile_id="profile-stories")
        service = ops.montages

        with pytest.raises(MontageError):
            service.create(PROFILE, "Too few", ["clip-a"])
        with pytest.raises(MontageError):
            service.create(PROFILE, "Wrong page", ["clip-a", "clip-other"])
        with pytest.raises(MontageError):
            service.create(PROFILE, "Missing", ["clip-a", "clip-missing"])

        row, job_id = service.create(PROFILE, "  Season 5:  funniest / moments ", ["clip-b", "clip-a", "clip-b"], actor="agent")
        assert row["status"] == "queued"
        assert row["created_by"] == "agent"
        assert json.loads(row["candidate_ids_json"]) == ["clip-b", "clip-a"]
        output = Path(row["output_path"])
        assert output.parent == (tmp_path / "montage-sources").resolve()
        assert output.name == "Season 5 funniest moments.mp4"
        job = ops.jobs.get_job(job_id)
        assert job["kind"] == "montage"
        assert job["status"] == "queued"
        assert json.loads(job["payload_json"])["montage_id"] == row["id"]

        second, _ = service.create(PROFILE, "Season 5: funniest / moments", ["clip-a", "clip-b"])
        assert Path(second["output_path"]).name == "Season 5 funniest moments-2.mp4"

        summary = ops.get_montage(row["id"])
        assert summary["clip_count"] == 2
        assert [clip["candidate_id"] for clip in summary["clips"]] == ["clip-b", "clip-a"]
        assert summary["estimated_duration"] == pytest.approx(27.0, abs=0.5)
        assert summary["type"] == "montage"
        assert summary["status"] == "queued"
        assert summary["candidate_id"] is None
    finally:
        ops.shutdown()


def test_montage_list_matches_single_montage_view_without_per_clip_queries(tmp_path, monkeypatch):
    ops = StudioOperations(config(tmp_path))
    try:
        seed_clip(ops, "clip-plain", "ep-1", 10_000, 25_000)
        seed_clip(ops, "clip-cut", "ep-2", 40_000, 52_000)
        seed_clip(ops, "clip-broken", "ep-2", 60_000, 70_000)
        seed_clip(ops, "clip-partial", "ep-3", 5_000, 9_500)
        seed_clip(ops, "clip-lenient", "ep-3", 12_000, 18_000)
        seed_clip(ops, "clip-gone", "ep-3", 20_000, 30_000)
        timeline, revision = ops.timeline_service.get_or_create("clip-cut")
        ops.timeline_service.save(
            "clip-cut", {**timeline, "cuts": [{"id": "cut-1", "start": 42.0, "end": 44.5}]},
            actor="agent", expected_revision=revision, reason="test",
        )
        # Timelines the fast path must treat exactly like the single-clip path:
        # unreadable, missing its range, and readable by Python but not SQLite.
        ops.db.executemany(
            "INSERT INTO edit_timelines(id,candidate_id,data_json) VALUES (?,?,?)",
            [
                ("timeline-broken", "clip-broken", "{not json"),
                ("timeline-partial", "clip-partial", '{"clip_start": 5.0}'),
                ("timeline-lenient", "clip-lenient", '{"clip_start": 12.5, "clip_end": 16.0, "cuts": [], "gain": NaN}'),
            ],
        )
        service = ops.montages
        first, first_job = service.create(PROFILE, "Plain and cut", ["clip-plain", "clip-cut"])
        second, second_job = service.create(PROFILE, "Odd timelines", ["clip-broken", "clip-partial", "clip-lenient", "clip-gone"])
        ops.db.execute("DELETE FROM clip_candidates WHERE id = 'clip-gone'")
        ops.db.execute("UPDATE processing_jobs SET pause_requested = 1 WHERE id = ?", (second_job,))
        ops.db.execute(
            "UPDATE montages SET status = 'completed', duration_ms = 20250, candidate_id = 'clip-plain' WHERE id = ?",
            (first["id"],),
        )
        ops.db.execute("UPDATE processing_jobs SET status = 'completed', stage = 'Montage complete', progress = 1 WHERE id = ?", (first_job,))

        statements: list[str] = []
        query_one, query_all = ops.db.query_one, ops.db.query_all
        monkeypatch.setattr(ops.db, "query_one", lambda sql, params=(): statements.append(sql) or query_one(sql, params))
        monkeypatch.setattr(ops.db, "query_all", lambda sql, params=(): statements.append(sql) or query_all(sql, params))

        listed = ops.list_montages()
        baseline_statements = len(statements)

        assert [item["id"] for item in listed] == [second["id"], first["id"]]
        odd, plain = listed
        assert [(clip["candidate_id"], clip["duration"], clip["missing"]) for clip in plain["clips"]] == [
            ("clip-plain", 15.0, False), ("clip-cut", 9.5, False),
        ]
        assert plain["clips"][0]["title"] == "Moment clip-plain"
        assert plain["clips"][1]["source_name"] == "ep-2.mp4"
        assert (plain["estimated_duration"], plain["duration"], plain["status"], plain["progress"]) == (24.5, 20.25, "completed", 1)
        assert (plain["candidate_id"], plain["candidate_title"], plain["message"]) == ("clip-plain", "Moment clip-plain", "Montage complete")
        assert plain["profile_name"] == ops.db.query_one("SELECT name FROM page_profiles WHERE id = ?", (PROFILE,))["name"]
        assert [(clip["candidate_id"], clip["duration"], clip["missing"]) for clip in odd["clips"]] == [
            ("clip-broken", 10.0, False), ("clip-partial", 4.5, False), ("clip-lenient", 3.5, False), ("clip-gone", 0.0, True),
        ]
        assert odd["clips"][3] == {
            "candidate_id": "clip-gone", "title": "Missing clip", "source_id": None,
            "source_name": None, "duration": 0.0, "missing": True,
        }
        assert (odd["estimated_duration"], odd["duration"], odd["status"], odd["candidate_id"]) == (18.0, 18.0, "paused", None)
        # The single-clip calculation stays the authority for every length.
        for item in listed:
            for clip in item["clips"]:
                if not clip["missing"]:
                    assert clip["duration"] == round(service.clip_duration(clip["candidate_id"]), 3)
        assert listed == [ops.get_montage(item["id"]) for item in listed]
        assert ops.list_montages(PROFILE, 1) == listed[:1]
        assert ops.list_montages("profile-stories") == []

        # More montages and clips must not mean more queries.
        for index in range(4):
            service.create(PROFILE, f"More {index}", ["clip-cut", "clip-plain", "clip-partial"])
        statements.clear()
        assert len(ops.list_montages()) == 6
        assert len(statements) == baseline_statements
    finally:
        ops.shutdown()


def test_build_stitches_moments_into_one_editable_clip_with_shifted_transcript(tmp_path, monkeypatch):
    ops = StudioOperations(config(tmp_path))
    ffmpeg = ops.config.ffmpeg_path
    if not (shutil.which(ffmpeg) or Path(ffmpeg).is_file()):
        pytest.skip("ffmpeg is required to build a montage source")
    try:
        # Two episodes, three moments; the middle one carries a mid-clip cut.
        seed_clip(ops, "clip-a", "ep-1", 10_000, 14_000)
        seed_clip(ops, "clip-b", "ep-2", 40_000, 46_000)
        seed_clip(ops, "clip-c", "ep-1", 100_000, 103_000)
        seed_transcript(ops, "ep-1", [
            (10_200, 10_600, "Karin", "jordan"), (10_700, 11_100, "no", "jordan"), (13_500, 13_900, "pig", "karin"),
            (100_100, 100_500, "Gerald", "jordan"), (102_000, 102_400, "wall", "gerald"),
            (500_000, 500_300, "unused", None),
        ])
        seed_transcript(ops, "ep-2", [
            (40_100, 40_500, "tractor", "jordan"), (42_500, 42_900, "door", "karin"), (45_000, 45_400, "again", "jordan"),
        ])
        timeline, revision = ops.timeline_service.get_or_create("clip-b")
        ops.timeline_service.save(
            "clip-b", {**timeline, "cuts": [{"id": "cut-1", "start": 42.0, "end": 44.0}]},
            actor="agent", expected_revision=revision, reason="test",
        )
        service = ops.montages
        rendered: list[tuple[int, str, float, float]] = []

        def fake_piece(montage_id, piece, target, source_path, cancelled):
            rendered.append((piece.index, piece.candidate_id, round(piece.start_s, 3), round(piece.end_s, 3)))
            assert (target.width, target.height, target.fps) == (1920, 1080, 25)
            path = service._pieces_dir(montage_id) / f"{piece.index + 1:02d}.mp4"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"piece")
            return path

        def fake_concat(montage_id, piece_paths, output, cancelled):
            assert [path.name for path in piece_paths] == ["01.mp4", "02.mp4", "03.mp4", "04.mp4"]
            make_test_video(ffmpeg, output, 11.0)
            return output

        monkeypatch.setattr(service, "_render_piece", fake_piece)
        monkeypatch.setattr(service, "_concat_pieces", fake_concat)
        monkeypatch.setattr(
            "backend.app.services.montages.verify_source_for_export",
            lambda source, cancelled: (Path(str(source["original_path"])), None),
        )
        monkeypatch.setattr(service, "_locate_origin", lambda source, progress: source)
        directed: list[str] = []
        service.direct_clip = directed.append
        row, _job_id = service.create(PROFILE, "Reel", ["clip-a", "clip-b", "clip-c"])
        stages: list[str] = []
        output = service.render(row["id"], progress=lambda stage, _value: stages.append(stage))

        assert output.is_file()
        # The cut in clip-b splits it into two pieces: 40-42 and 44-46.
        assert rendered == [(0, "clip-a", 10.0, 14.0), (1, "clip-b", 40.0, 42.0), (2, "clip-b", 44.0, 46.0), (3, "clip-c", 100.0, 103.0)]
        built = service.get(row["id"])
        assert built["source_id"] and built["candidate_id"]
        assert directed == [built["candidate_id"]]
        source = ops.media.read_source(built["source_id"])
        assert source["status"] == "ready"
        assert source["proxy_path"] and Path(source["proxy_path"]).is_file()
        assert source["waveform_path"]
        words = ops.db.query_all(
            """SELECT w.start_ms, w.end_ms, w.text, s.label AS speaker FROM transcript_words w
               JOIN transcripts t ON t.id = w.transcript_id LEFT JOIN speakers s ON s.id = w.speaker_id
               WHERE t.source_id = ? ORDER BY w.ordinal""",
            (built["source_id"],),
        )
        assert [(w["start_ms"], w["end_ms"], w["text"], w["speaker"]) for w in words] == [
            (200, 600, "Karin", "jordan"), (700, 1100, "no", "jordan"), (3500, 3900, "pig", "karin"),
            (4100, 4500, "tractor", "jordan"),
            (7000, 7400, "again", "jordan"),
            (8100, 8500, "Gerald", "jordan"), (10000, 10400, "wall", "gerald"),
        ]
        segments = ops.db.query_all(
            "SELECT ordinal, start_ms, end_ms FROM transcript_segments s JOIN transcripts t ON t.id = s.transcript_id WHERE t.source_id = ? ORDER BY ordinal",
            (built["source_id"],),
        )
        assert [(s["ordinal"], s["start_ms"], s["end_ms"]) for s in segments] == [(0, 0, 4000), (1, 4000, 6000), (2, 6000, 8000), (3, 8000, 11000)]
        candidate = ops.db.query_one("SELECT * FROM clip_candidates WHERE id = ?", (built["candidate_id"],))
        assert candidate["title"] == "Reel"
        assert candidate["source_id"] == built["source_id"]
        assert candidate["start_ms"] == 0
        montage_timeline, _ = ops.timeline_service.get_or_create(built["candidate_id"])
        assert [word["text"] for word in montage_timeline["captions"]["words"]][:3] == ["Karin", "no", "pig"]
        assert stages[0] == "Cutting moment 1 of 4"
        assert "Directing the montage cameras" in stages
        summary = ops.get_montage(row["id"])
        assert summary["candidate_id"] == built["candidate_id"]
        assert summary["candidate_title"] == "Reel"

        # A completed montage is a clip now; it is not rebuilt over the human's edits.
        service.set_status(row["id"], "completed")
        with pytest.raises(MontageError):
            service.requeue(row["id"])
        # Re-running the build for the same montage adopts the clip it already made.
        assert service.render(row["id"]) == output
        assert directed == [built["candidate_id"]]
    finally:
        ops.shutdown()


def test_montage_api_runs_the_job_and_exposes_it_in_bootstrap(tmp_path, monkeypatch):
    def fake_render(self, montage_id, cancelled=lambda: False, progress=lambda _stage, _value: None):
        row = self.get(montage_id)
        progress("Joining 2 moments", 0.5)
        output = Path(row["output_path"])
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b"montage")
        self.db.execute("UPDATE montages SET duration_ms = 150000, candidate_id = 'clip-a' WHERE id = ?", (montage_id,))
        return output

    monkeypatch.setattr(MontageService, "render", fake_render)
    with TestClient(create_app(config(tmp_path))) as client:
        ops: StudioOperations = client.app.state.operations
        seed_clip(ops, "clip-a", "ep-1", 10_000, 25_000)
        seed_clip(ops, "clip-b", "ep-2", 40_000, 52_000)

        rejected = client.post("/api/agent/montages", json={"profile_id": PROFILE, "title": "Nope", "candidate_ids": ["clip-a", "clip-a"]})
        assert rejected.status_code == 400

        created = client.post("/api/agent/montages", json={"profile_id": PROFILE, "title": "Best of", "candidate_ids": ["clip-a", "clip-b"]})
        assert created.status_code == 202, created.text
        montage = created.json()
        assert montage["created_by"] == "agent"
        assert montage["clip_count"] == 2

        finished = wait_for(lambda: (lambda item: item if item["status"] == "completed" else None)(client.get(f"/api/montages/{montage['id']}").json()))
        assert finished["duration"] == pytest.approx(150.0)
        assert finished["progress"] == 1
        assert finished["candidate_id"] == "clip-a"
        assert client.get("/api/montages").json()[0]["id"] == montage["id"]
        bootstrap = client.get("/api/bootstrap").json()
        assert [item["id"] for item in bootstrap["montages"]] == [montage["id"]]
        job = next(item for item in bootstrap["jobs"] if item["id"] == montage["job_id"])
        assert job["type"] == "montage"
        assert job["profile_id"] == PROFILE

        # Finished montages are clips now; only failed builds can be retried.
        assert client.post(f"/api/montages/{montage['id']}/render").status_code == 400
        assert client.delete(f"/api/montages/{montage['id']}").status_code == 200
        assert client.get(f"/api/montages/{montage['id']}").status_code == 400
        assert client.get("/api/bootstrap").json()["montages"] == []


def test_agent_tool_list_exposes_montages():
    assert {"create_montage", "list_montages", "get_montage_status"} <= set(STANLEY_TOOLS)


def test_build_reconnects_an_episode_that_moved_inside_the_library(tmp_path, monkeypatch):
    library = tmp_path / "library"
    (library / "Season 5" / "moved").mkdir(parents=True)
    moved = library / "Season 5" / "moved" / "ep-1.mp4"
    moved.write_bytes(b"episode")
    ops = StudioOperations(config(tmp_path, library))
    try:
        seed_clip(ops, "clip-a", "ep-1", 10_000, 14_000)   # original_path C:/episodes/ep-1.mp4 does not exist
        seed_clip(ops, "clip-b", "ep-2", 40_000, 46_000)
        present = tmp_path / "present" / "ep-2.mp4"
        present.parent.mkdir()
        present.write_bytes(b"episode two")
        ops.db.execute("UPDATE sources SET original_path = ? WHERE id = 'ep-2'", (str(present),))
        service = ops.montages
        relinked: list[tuple[str, str]] = []

        def fake_relink(source_id, raw_path):
            relinked.append((source_id, raw_path))
            ops.db.execute("UPDATE sources SET original_path = ? WHERE id = ?", (raw_path, source_id))
            return ops.media.read_source(source_id), "old", True

        monkeypatch.setattr(ops.media, "relink_source", fake_relink)
        monkeypatch.setattr("backend.app.services.montages.verify_source_for_export", lambda source, cancelled: (Path(str(source["original_path"])), None))
        cut_from: list[str] = []
        monkeypatch.setattr(service, "_render_piece", lambda montage_id, piece, target, source_path, cancelled: cut_from.append(str(source_path)) or tmp_path / f"{piece.index}.mp4")
        monkeypatch.setattr(service, "_concat_pieces", lambda montage_id, piece_paths, output, cancelled: output)
        row, _job_id = service.create(PROFILE, "Reel", ["clip-a", "clip-b"])
        pieces = service._clip_pieces(["clip-a", "clip-b"])
        service._build_source_file(row["id"], pieces, tmp_path / "out.mp4", lambda: False, lambda _s, _v: None)
        assert relinked == [("ep-1", str(moved))]
        assert cut_from[0] == str(moved)
        assert ops.media.read_source("ep-1")["original_path"] == str(moved)

        # Two same-named files are ambiguous: refuse rather than guess.
        ops.db.execute("UPDATE sources SET original_path = 'C:/gone/ep-2.mp4' WHERE id = 'ep-2'")
        (library / "Season 4").mkdir()
        (library / "Season 4" / "ep-2.mp4").write_bytes(b"a")
        (library / "Season 5" / "ep-2.mp4").write_bytes(b"b")
        with pytest.raises(MontageError, match="2 files with that name"):
            service._build_source_file(row["id"], service._clip_pieces(["clip-b", "clip-a"]), tmp_path / "out2.mp4", lambda: False, lambda _s, _v: None)
    finally:
        ops.shutdown()


def test_shift_timeline_grows_the_extended_part_and_keeps_every_other_edit():
    from backend.app.services.montages import shift_timeline

    timeline = {
        "clip_start": 0.0, "clip_end": 11.0,
        "cuts": [{"id": "cut-1", "start": 1.0, "end": 1.5}, {"id": "cut-2", "start": 9.0, "end": 9.5}],
        "camera_scenes": [
            {"id": "s1", "start": 0.0, "end": 4.0, "crop": {"x": .5, "y": .5, "zoom": 1.0}},
            {"id": "s2", "start": 4.0, "end": 6.0, "crop": {"x": .3, "y": .5, "zoom": 1.2}, "keyframes": [{"id": "k", "time": 5.0, "x": .4, "y": .5, "zoom": 1.2}]},
            {"id": "s3", "start": 6.0, "end": 11.0, "crop": {"x": .7, "y": .5, "zoom": 1.0}},
        ],
        "scene_order": ["s3", "s1", "s2"],
        "overlays": [{"asset": "x.png", "start": 8.0, "end": 9.0}],
        "captions": {"style": {}, "words": [
            {"id": "w1", "text": "hi", "originalText": "hi", "start": 0.5, "end": 0.9, "lineBreakAfter": False},
            {"id": "w2", "text": "there", "originalText": "there", "start": 4.5, "end": 4.9, "lineBreakAfter": False},
            {"id": "w3", "text": "end", "originalText": "end", "start": 10.0, "end": 10.4, "lineBreakAfter": False},
        ]},
    }
    added = [
        {"id": "n1", "text": "before", "start": 4.2, "end": 4.6, "speaker": "jordan"},
        {"id": "n2", "text": "after", "start": 7.1, "end": 7.4},
    ]
    shifted = shift_timeline(timeline, 4.0, 6.0, 1.0, 0.5, added)
    assert shifted["clip_end"] == 12.5
    assert [(s["id"], s["start"], s["end"]) for s in shifted["camera_scenes"]] == [("s1", 0.0, 4.0), ("s2", 4.0, 7.5), ("s3", 7.5, 12.5)]
    assert shifted["camera_scenes"][1]["keyframes"][0]["time"] == 6.0
    assert shifted["scene_order"] == ["s3", "s1", "s2"]
    assert [(c["start"], c["end"]) for c in shifted["cuts"]] == [(1.0, 1.5), (10.5, 11.0)]
    assert shifted["overlays"][0] == {"asset": "x.png", "start": 9.5, "end": 10.5}
    assert [(w["id"], w["start"], w["end"]) for w in shifted["captions"]["words"]] == [
        ("w1", 0.5, 0.9), ("n1", 4.2, 4.6), ("w2", 5.5, 5.9), ("n2", 7.1, 7.4), ("w3", 11.5, 11.9),
    ]
    assert shifted["captions"]["words"][1]["speaker"] == "jordan"
    # The input was not mutated.
    assert timeline["clip_end"] == 11.0


def test_extend_rebuilds_the_montage_source_and_retimes_the_edited_clip(tmp_path, monkeypatch):
    ops = StudioOperations(config(tmp_path))
    ffmpeg = ops.config.ffmpeg_path
    if not (shutil.which(ffmpeg) or Path(ffmpeg).is_file()):
        pytest.skip("ffmpeg is required to build a montage source")
    try:
        seed_clip(ops, "clip-a", "ep-1", 10_000, 14_000)
        seed_clip(ops, "clip-b", "ep-2", 40_000, 46_000)
        seed_transcript(ops, "ep-1", [(10_200, 10_600, "Karin", "jordan"), (13_500, 13_900, "pig", "karin")])
        seed_transcript(ops, "ep-2", [
            (39_200, 39_600, "Right", "jordan"), (40_100, 40_500, "tractor", "jordan"),
            (45_000, 45_400, "again", "jordan"), (46_100, 46_400, "bang", "karin"), (47_500, 47_900, "later", "karin"),
        ])
        service = ops.montages
        current: list[tuple[float, float]] = []

        def fake_piece(montage_id, piece, target, source_path, cancelled):
            current.append((piece.start_s, piece.end_s))
            path = service._pieces_dir(montage_id) / f"{piece.index + 1:02d}-{int(piece.start_s * 1000)}.mp4"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"piece")
            return path

        def fake_concat(montage_id, piece_paths, output, cancelled):
            make_test_video(ffmpeg, output, sum(end - start for start, end in current))
            current.clear()
            return output

        monkeypatch.setattr(service, "_render_piece", fake_piece)
        monkeypatch.setattr(service, "_concat_pieces", fake_concat)
        monkeypatch.setattr(
            "backend.app.services.montages.verify_source_for_export",
            lambda source, cancelled: (Path(str(source["original_path"])), None),
        )
        monkeypatch.setattr(service, "_locate_origin", lambda source, progress: source)
        service.direct_clip = None
        row, _job_id = service.create(PROFILE, "Reel", ["clip-a", "clip-b"])
        first_output = service.render(row["id"])
        built = service.get(row["id"])
        candidate_id = built["candidate_id"]
        source_id = built["source_id"]
        assert service.describe_pieces(built) and [(p["start"], p["end"]) for p in service.describe_pieces(built)] == [(0.0, 4.0), (4.0, 10.0)]

        # The human edits the montage clip: two scenes, a cut, a caption tweak.
        timeline, revision = ops.timeline_service.get_or_create(candidate_id)
        words = timeline["captions"]["words"]
        tractor = next(word for word in words if word["text"] == "tractor")
        tractor["text"] = "TRACTOR"
        edited = {
            **timeline,
            "camera_scenes": [
                {"id": "s1", "start": 0.0, "end": 4.0, "crop": {"x": .5, "y": .5, "zoom": 1.0}},
                {"id": "s2", "start": 4.0, "end": float(timeline["clip_end"]), "crop": {"x": .3, "y": .5, "zoom": 1.3}},
            ],
            "scene_order": ["s2", "s1"],
            "cuts": [{"id": "cut-1", "start": 5.0, "end": 5.5}],
        }
        ops.timeline_service.save(candidate_id, edited, actor="human_ui", expected_revision=revision, reason="edit")

        # A montage built before its parts were recorded recovers them from
        # the transcript it wrote, so its "+" bars still work.
        ops.db.execute("UPDATE montages SET pieces_json = '[]' WHERE id = ?", (row["id"],))
        assert [(p["start"], p["end"]) for p in service.describe_pieces(service.get(row["id"]))] == [(0.0, 4.0), (4.0, 10.0)]
        assert service.stored_pieces(service.get(row["id"]))[1]["source_id"] == "ep-2"

        stages: list[str] = []
        result = service.extend(row["id"], 1, 1.0, 0.5, progress=lambda stage, _value: stages.append(stage))
        assert result["added_before"] == 1.0 and result["added_after"] == 0.5
        after = service.get(row["id"])
        assert [(p["start"], p["end"], p["origin_start"], p["origin_end"]) for p in service.describe_pieces(after)] == [
            (0.0, 4.0, 10.0, 14.0), (4.0, 11.5, 39.0, 46.5),
        ]
        assert after["candidate_id"] == candidate_id and after["source_id"] == source_id
        source = ops.media.read_source(source_id)
        assert Path(source["original_path"]).name == "Reel-v2.mp4"
        assert not first_output.exists()
        assert source["status"] == "ready"
        assert Path(source["proxy_path"]).is_file()
        assert abs(int(source["duration_ms"]) - 11_500) < 300
        candidate = ops.db.query_one("SELECT end_ms FROM clip_candidates WHERE id = ?", (candidate_id,))
        assert abs(int(candidate["end_ms"]) - 11_500) < 300

        shifted, new_revision = ops.timeline_service.get_or_create(candidate_id)
        assert new_revision == revision + 2
        assert abs(float(shifted["clip_end"]) - 11.5) < 0.3
        scenes = shifted["camera_scenes"]
        assert [scene["id"] for scene in scenes] == ["s1", "s2"]
        assert (scenes[0]["start"], scenes[0]["end"]) == (0.0, 4.0)
        assert scenes[1]["start"] == 4.0 and abs(scenes[1]["end"] - float(shifted["clip_end"])) < 0.001
        assert scenes[1]["crop"]["zoom"] == 1.3
        assert shifted["scene_order"] == ["s2", "s1"]
        assert [(cut["start"], cut["end"]) for cut in shifted["cuts"]] == [(6.0, 6.5)]
        caption_words = {word["text"]: (word["start"], word["end"]) for word in shifted["captions"]["words"]}
        assert caption_words["Karin"] == (0.2, 0.6)
        assert caption_words["Right"] == (4.2, 4.6)      # new footage before the part
        assert caption_words["TRACTOR"] == (5.1, 5.5)   # the human's edit survived, shifted by 1s
        assert caption_words["again"] == (10.0, 10.4)
        assert caption_words["bang"] == (11.1, 11.4)    # new footage after the part
        assert "later" not in caption_words
        transcript_words = ops.db.query_all(
            """SELECT w.text, w.start_ms FROM transcript_words w JOIN transcripts t ON t.id = w.transcript_id
               WHERE t.source_id = ? ORDER BY w.ordinal""", (source_id,),
        )
        assert [(w["text"], w["start_ms"]) for w in transcript_words] == [
            ("Karin", 200), ("pig", 3500), ("Right", 4200), ("tractor", 5100), ("again", 10000), ("bang", 11100),
        ]
        # Caption words still point at transcript words after the rewrite.
        transcript_ids = {w["id"] for w in ops.db.query_all("SELECT w.id FROM transcript_words w JOIN transcripts t ON t.id = w.transcript_id WHERE t.source_id = ?", (source_id,))}
        assert all(word["id"] in transcript_ids for word in shifted["captions"]["words"])
        assert "Swapping in the longer montage" in stages
    finally:
        ops.shutdown()

@pytest.mark.parametrize('evidence', ['valid', 'stale', 'partial', 'failed'])
def test_montage_carries_only_fresh_range_speakers_without_guessing_identity(tmp_path, evidence):
    from backend.app.services.montages import Piece
    ops = StudioOperations(config(tmp_path))
    try:
        seed_source(ops, 'ep-speakers')
        seed_source(ops, 'src-montage-speakers')
        seed_transcript(ops, 'ep-speakers', [
            (10200, 10800, 'first', None), (12200, 13100, 'second', None),
            (13200, 13800, 'named', 'human'), (20200, 20800, 'third', None),
        ])
        tr = ops.db.query_one('SELECT * FROM transcripts WHERE source_id=?', ('ep-speakers',))
        for job_id, start, end, words in [
            ('range-a', 10, 14, [(10.2,10.8,'CLIP_SPEAKER_00'), (12.2,13.1,'CLIP_SPEAKER_01'), (13.2,13.8,'CLIP_SPEAKER_00')]),
            ('range-b', 20, 24, [(20.2,20.8,'CLIP_SPEAKER_00')]),
        ]:
            result = {'transcript_id': tr['id'], 'transcript_updated_at': tr['updated_at'] if evidence != 'stale' else 'old',
                      'clip_start': start, 'clip_end': end if evidence != 'partial' else end-1,
                      'words': [dict(start=a,end=b,speaker=s) for a,b,s in words]}
            ops.db.execute('''INSERT INTO processing_jobs(id,source_id,kind,status,payload_json,result_json)
                              VALUES (?,?,'identify_speakers',?,?,?)''',
                           (job_id,'ep-speakers','failed' if evidence == 'failed' else 'completed',
                            json.dumps({'scope':'clip'}),json.dumps(result)))
        pieces = [Piece(0,'unused',{'id':'ep-speakers'},10,14,1), Piece(1,'unused',{'id':'ep-speakers'},20,24,1)]
        words = ops.montages._write_transcript('test-montage','src-montage-speakers',pieces)
        assert [(w['start'],w['end']) for w in words] == [(.2,.8),(2.2,3.1),(3.2,3.8),(4.2,4.8)]
        assert words[2]['speaker'] == 'human'  # Never overwrite a source label/name.
        if evidence == 'valid':
            assert words[0]['speaker'] == 'CLIP_SPEAKER_00'
            assert words[1]['speaker'] == 'CLIP_SPEAKER_01'
            assert words[3]['speaker'] != words[0]['speaker']  # Same number, independent analysis.
            from backend.app.services.crop_suggestions import CropSuggestionService
            assert CropSuggestionService._speaker_turn_boundaries(words, 0, 8)
        else:
            assert [words[i]['speaker'] for i in (0,1,3)] == [None,None,None]
        assert ops.db.query_one("SELECT speaker_id FROM transcript_words WHERE id='w-ep-speakers-0'")['speaker_id'] is None
    finally:
        ops.shutdown()
