from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app.config import AppConfig
from backend.app.db import Database
from backend.app.main import create_app
from backend.app.services.crop_suggestions import CropSuggestionError, CropSuggestionService, MAX_KEYFRAMES, cv2
from backend.app.services.timelines import TimelineService


PROFILE_ID = "profile-comedy"
CANDIDATE_ID = "clip-crop-suggestion"


def insert_candidate(database: Database, media_path, *, status: str = "new") -> None:
    digest = hashlib.sha256(media_path.read_bytes()).hexdigest()
    database.execute(
        """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height)
           VALUES ('source-crop',?,?,?,?,?,?,1920,1080)""",
        (str(media_path), media_path.name, media_path.suffix, media_path.stat().st_size, digest, 30_000),
    )
    database.execute(
        """INSERT INTO clip_candidates(
             id,source_id,profile_id,start_ms,end_ms,original_start_ms,original_end_ms,title,transcript_excerpt,
             overall_score,hook_score,clarity_score,payoff_score,context_score,relevance_score,rationale,status)
           VALUES (?,'source-crop',?,10000,20000,10000,20000,'Face-aware test','Complete local test',
             80,80,80,80,80,80,'fixture',?)""",
        (CANDIDATE_ID, PROFILE_ID, status),
    )


def fake_analysis(*_args, **_kwargs):
    observations = [
        {"time": 10.0, "crop_x": .20, "crop_y": .50, "detected": True, "scene_cut": False},
        {"time": 10.5, "crop_x": .24, "crop_y": .49, "detected": True, "scene_cut": False},
        {"time": 11.0, "crop_x": .29, "crop_y": .48, "detected": True, "scene_cut": False},
        {"time": 12.0, "crop_x": .82, "crop_y": .51, "detected": True, "scene_cut": True, "scene_distance": .73},
        {"time": 12.5, "crop_x": .78, "crop_y": .50, "detected": True, "scene_cut": False},
        {"time": 13.0, "crop_x": .73, "crop_y": .49, "detected": True, "scene_cut": False},
    ]
    return {
        "observations": observations,
        "sample_count": len(observations),
        "face_samples": len(observations),
        "multiple_face_samples": 2,
        "scene_changes": 1,
        "source_width": 1280,
        "source_height": 720,
        "sample_interval_seconds": .5,
    }


def test_scene_cut_classifier_catches_same_room_edits_without_splitting_subject_motion() -> None:
    # A clear visual change is always a cut, even when brightness remains close.
    assert CropSuggestionService._is_scene_cut(.43, .07) is True
    # Reverse angles in the same room need agreement from colour and pixel change.
    assert CropSuggestionService._is_scene_cut(.21, .14) is True
    # A gesture can change many pixels but should remain in the same scene.
    assert CropSuggestionService._is_scene_cut(.12, .15) is False
    # Small compression and lighting changes are not edits.
    assert CropSuggestionService._is_scene_cut(.17, .10) is False


@pytest.mark.skipif(cv2 is None, reason="OpenCV is not installed")
def test_exact_scene_scan_places_boundary_on_first_frame_of_new_shot(tmp_path: Path) -> None:
    import numpy as np

    path = tmp_path / "frame-accurate-cut.avi"
    writer = cv2.VideoWriter(
        str(path), cv2.VideoWriter_fourcc(*"MJPG"), 25.0, (320, 180),
    )
    assert writer.isOpened()
    try:
        earth = np.full((180, 320, 3), (35, 80, 145), dtype=np.uint8)
        field = np.full((180, 320, 3), (80, 150, 45), dtype=np.uint8)
        cv2.circle(earth, (80, 90), 28, (15, 30, 70), -1)
        cv2.rectangle(field, (180, 35), (300, 155), (210, 220, 235), -1)
        for _ in range(30):
            writer.write(earth)
        for _ in range(30):
            writer.write(field)
    finally:
        writer.release()

    cuts = CropSuggestionService._detect_exact_scene_cuts(path, 0.0, 2.4)

    assert [cut["time"] for cut in cuts] == pytest.approx([1.2], abs=0.001)


def test_camera_parks_inside_safe_zone_then_uses_gentle_acceleration_and_braking() -> None:
    observations = [
        {"time": 0.0, "crop_x": .50, "crop_y": .50, "detected": True, "scene_cut": False},
        {"time": 1.0, "crop_x": .56, "crop_y": .48, "detected": True, "scene_cut": False},
        {"time": 2.0, "crop_x": .80, "crop_y": .50, "detected": True, "scene_cut": False},
        {"time": 3.0, "crop_x": .80, "crop_y": .50, "detected": True, "scene_cut": False},
        {"time": 4.0, "crop_x": .80, "crop_y": .50, "detected": True, "scene_cut": False},
    ]

    frames = CropSuggestionService._build_keyframes(
        observations, 0.0, 4.0, {"x": .5, "y": .5, "zoom": 1}, "smooth",
    )

    # The small one-second subject adjustment stays inside the safe framing
    # window, so the virtual camera remains exactly parked until the real move.
    assert all(frame["x"] == .5 for frame in frames if frame["time"] <= 2.0)
    moving = [frame for frame in frames if 2.0 <= frame["time"] <= 3.7]
    deltas = [moving[index + 1]["x"] - moving[index]["x"] for index in range(len(moving) - 1)]
    assert len(deltas) >= 5
    assert deltas[0] < max(deltas)
    assert deltas[-1] < max(deltas)
    assert all(delta >= 0 for delta in deltas)


def test_missing_subject_evidence_never_recentres_a_parked_camera() -> None:
    observations = [
        {"time": 0.0, "crop_x": .22, "crop_y": .44, "detected": True, "scene_cut": False},
        {"time": 1.0, "crop_x": .50, "crop_y": .50, "detected": False, "held": False, "scene_cut": False},
        {"time": 2.0, "crop_x": .50, "crop_y": .50, "detected": False, "held": False, "scene_cut": False},
    ]

    frames = CropSuggestionService._build_keyframes(
        observations, 0.0, 2.0, {"x": .5, "y": .5, "zoom": 1}, "smooth",
    )

    assert [(frame["time"], frame["x"], frame["y"]) for frame in frames] == [
        (0.0, .22, .44),
        (2.0, .22, .44),
    ]


def test_large_virtual_camera_moves_become_separately_editable_scenes() -> None:
    frames = [
        {"id": "a", "time": 0.0, "x": .2, "y": .5, "zoom": 1},
        {"id": "b", "time": 2.0, "x": .2, "y": .5, "zoom": 1},
        {"id": "c", "time": 2.15, "x": .28, "y": .5, "zoom": 1},
        {"id": "d", "time": 2.3, "x": .48, "y": .5, "zoom": 1},
        {"id": "e", "time": 2.45, "x": .7, "y": .5, "zoom": 1},
        {"id": "f", "time": 6.0, "x": .7, "y": .5, "zoom": 1},
        {"id": "g", "time": 6.15, "x": .62, "y": .5, "zoom": 1},
        {"id": "h", "time": 6.3, "x": .4, "y": .5, "zoom": 1},
        {"id": "i", "time": 8.0, "x": .4, "y": .5, "zoom": 1},
    ]
    observations = [
        {
            "time": float(time), "detected": True, "scene_cut": False,
            "subject_type": "face", "face_count": 1, "subject_count": 1,
        }
        for time in range(9)
    ]

    scenes = CropSuggestionService._scene_summaries(
        observations, 0.0, 8.0, frames, {"x": .5, "y": .5, "zoom": 1},
    )

    assert [(scene["start"], scene["end"]) for scene in scenes] == [(0.0, 2.0), (2.0, 6.0), (6.0, 8.0)]
    assert [scene["crop"]["x"] for scene in scenes] == [.2, .28, .62]


def test_speaker_changes_create_editable_scenes_on_one_fixed_camera() -> None:
    observations = [
        {
            "time": float(time), "detected": True, "scene_cut": False,
            "subject_type": "face", "face_count": 2, "subject_count": 2,
        }
        for time in range(9)
    ]
    frames = [
        {"id": "start", "time": 0.0, "x": .5, "y": .5, "zoom": 1},
        {"id": "end", "time": 8.0, "x": .5, "y": .5, "zoom": 1},
    ]
    caption_words = [
        {"start": .2, "end": 1.0, "speaker": "SPEAKER_00"},
        {"start": 1.1, "end": 2.0, "speaker": "SPEAKER_00"},
        {"start": 2.2, "end": 3.0, "speaker": "SPEAKER_02"},
        {"start": 3.1, "end": 4.0, "speaker": "SPEAKER_02"},
        {"start": 4.2, "end": 5.0, "speaker": "SPEAKER_00"},
        {"start": 5.1, "end": 7.8, "speaker": "SPEAKER_00"},
    ]

    shot = (observations, 0.0, 8.0, frames, {"x": .5, "y": .5, "zoom": 1}, caption_words)
    scenes = CropSuggestionService._scene_summaries(*shot, speaker_chunks=True)
    assert len(CropSuggestionService._scene_summaries(*shot, speaker_chunks=False)) == 1

    assert [(scene["start"], scene["end"]) for scene in scenes] == [
        (0.0, 2.2), (2.2, 4.2), (4.2, 8.0),
    ]
    assert [scene["speaker"] for scene in scenes] == ["SPEAKER_00", "SPEAKER_02", "SPEAKER_00"]


def test_edited_video_uses_exact_source_cuts_not_nearby_speaker_timestamps() -> None:
    observations = [
        {
            "time": float(time), "detected": True, "scene_cut": False,
            "subject_type": "face", "face_count": 1, "subject_count": 1,
        }
        for time in range(11)
    ]
    frames = [
        {"id": "start", "time": 0.0, "x": .5, "y": .5, "zoom": 1},
        {"id": "end", "time": 10.0, "x": .5, "y": .5, "zoom": 1},
    ]
    source_cuts = [{"time": 2.0}, {"time": 5.0}, {"time": 8.0}]
    caption_words = [
        {"start": .2, "end": 1.6, "speaker": "SPEAKER_00"},
        {"start": 1.6, "end": 5.4, "speaker": "SPEAKER_01"},
        {"start": 5.4, "end": 7.6, "speaker": "SPEAKER_00"},
        {"start": 7.6, "end": 9.8, "speaker": "SPEAKER_01"},
    ]

    scenes = CropSuggestionService._scene_summaries(
        observations, 0.0, 10.0, frames, {"x": .5, "y": .5, "zoom": 1},
        caption_words, source_cuts,
    )

    assert [(scene["start"], scene["end"]) for scene in scenes] == [
        (0.0, 2.0), (2.0, 5.0), (5.0, 8.0), (8.0, 10.0),
    ]


def test_sparse_subject_samples_keep_every_frame_scanned_source_cut() -> None:
    observations = [
        {"time": 0.0, "crop_x": .2, "crop_y": .5, "detected": True, "scene_cut": False},
        {"time": 3.0, "crop_x": .8, "crop_y": .5, "detected": True, "scene_cut": False},
        {"time": 6.0, "crop_x": .4, "crop_y": .5, "detected": True, "scene_cut": False},
    ]
    source_cuts = [
        {"time": 1.0, "scene_distance": .6},
        {"time": 1.5, "scene_distance": .7},
        {"time": 4.2, "scene_distance": .8},
    ]

    aligned = CropSuggestionService._align_observations_to_source_cuts(observations, source_cuts)

    assert [
        observation["time"] for observation in aligned if observation.get("scene_cut")
    ] == [1.0, 1.5, 4.2]
    assert [
        observation["scene_distance"] for observation in aligned if observation.get("scene_cut")
    ] == [.6, .7, .8]


def test_real_source_cut_is_not_dropped_near_clip_start_or_after_a_short_shot() -> None:
    observations = [
        {"time": float(time), "detected": False, "scene_cut": False}
        for time in range(4)
    ]
    source_cuts = [{"time": .17}, {"time": .60}, {"time": 2.0}]

    scenes = CropSuggestionService._scene_summaries(
        observations, 0.0, 3.0, [], {"x": .5, "y": .5, "zoom": 1},
        source_cuts=source_cuts,
    )

    assert [(scene["start"], scene["end"]) for scene in scenes] == [
        (0.0, .17), (.17, .6), (.6, 2.0), (2.0, 3.0),
    ]


def test_short_diarization_flicker_does_not_create_a_tiny_camera_scene() -> None:
    boundaries = CropSuggestionService._speaker_turn_boundaries([
        {"start": 0.0, "end": 2.0, "speaker": "SPEAKER_00"},
        {"start": 2.0, "end": 2.2, "speaker": "SPEAKER_02"},
        {"start": 2.2, "end": 5.0, "speaker": "SPEAKER_00"},
    ], 0.0, 5.0)

    assert boundaries == []


def test_scene_analysis_uses_source_speakers_when_legacy_captions_have_none(tmp_path) -> None:
    database = Database(tmp_path / "stanley.db")
    database.migrate()
    database.execute(
        """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height)
           VALUES ('source-legacy-speakers','missing.mp4','missing.mp4','.mp4',1,'digest',8000,1920,1080)""",
    )
    database.execute(
        """INSERT INTO speakers(id,source_id,label,display_name,confidence)
           VALUES ('speaker-a','source-legacy-speakers','SPEAKER_00',NULL,.9),
                  ('speaker-b','source-legacy-speakers','SPEAKER_02',NULL,.9)""",
    )
    database.execute(
        """INSERT INTO transcripts(id,source_id,engine,text)
           VALUES ('transcript-legacy-speakers','source-legacy-speakers','fixture','one two')""",
    )
    database.executemany(
        """INSERT INTO transcript_words(
             id,transcript_id,ordinal,start_ms,end_ms,text,normalized_text,speaker_id)
           VALUES (?,'transcript-legacy-speakers',?,?,?,?,?,?)""",
        [
            ("legacy-a", 0, 200, 1800, "one", "one", "speaker-a"),
            ("legacy-b", 1, 2200, 4000, "two", "two", "speaker-b"),
        ],
    )
    timeline = {
        "captions": {"words": [
            {"id": "old-copy-a", "start": .2, "end": 1.8, "text": "one"},
            {"id": "old-copy-b", "start": 2.2, "end": 4.0, "text": "two"},
        ]},
    }

    words = CropSuggestionService(database)._caption_words_for_scenes(
        "source-legacy-speakers", timeline, 0.0, 5.0,
    )

    assert [word["speaker"] for word in words] == ["SPEAKER_00", "SPEAKER_02"]

def test_continuously_travelling_subject_gets_one_unbroken_dolly_move() -> None:
    observations = [
        {"time": 0.0, "crop_x": .50, "crop_y": .50, "detected": True, "scene_cut": False},
        {"time": .5, "crop_x": .55, "crop_y": .50, "detected": True, "scene_cut": False},
        {"time": 1.0, "crop_x": .62, "crop_y": .50, "detected": True, "scene_cut": False},
        {"time": 1.5, "crop_x": .70, "crop_y": .50, "detected": True, "scene_cut": False},
        {"time": 2.0, "crop_x": .78, "crop_y": .50, "detected": True, "scene_cut": False},
        {"time": 2.5, "crop_x": .86, "crop_y": .50, "detected": True, "scene_cut": False},
        {"time": 3.0, "crop_x": .92, "crop_y": .50, "detected": True, "scene_cut": False},
    ]

    frames = CropSuggestionService._build_keyframes(
        observations, 0.0, 3.0, {"x": .5, "y": .5, "zoom": 1}, "smooth",
    )

    move = [frame for frame in frames if frame["time"] >= 1.5]
    assert len(move) > 8
    assert all(move[index + 1]["x"] > move[index]["x"] for index in range(len(move) - 1))


def test_read_only_crop_analysis_smooths_within_scenes_and_resets_at_camera_cuts(tmp_path, monkeypatch) -> None:
    media = tmp_path / "rights-cleared.mp4"
    media.write_bytes(b"rights-cleared local crop fixture")
    database = Database(tmp_path / "stanley.db")
    database.migrate()
    insert_candidate(database, media)
    timeline = TimelineService(database).default_timeline(CANDIDATE_ID)
    service = CropSuggestionService(database)
    monkeypatch.setattr(service, "_analyse_media", fake_analysis)

    before = {
        table: database.query_one(f"SELECT COUNT(*) AS count FROM {table}")["count"]
        for table in ("edit_timelines", "timeline_revisions", "crop_keyframes", "review_decisions", "exports")
    }
    result = service.suggest(CANDIDATE_ID, timeline)

    assert result["usable"] is True and result["read_only"] is True
    assert result["face_coverage"] == 1 and result["confidence"] == "high"
    assert result["scene_changes"] == 1
    assert result["scene_markers"] == [{"time": 12.0, "visual_distance": .73}]
    assert 2 < result["keyframe_count"] <= MAX_KEYFRAMES
    assert result["keyframes"][0]["time"] == timeline["clip_start"]
    assert result["keyframes"][-1]["time"] == timeline["clip_end"]
    assert any(abs(frame["time"] - 11.96) < .002 for frame in result["keyframes"])
    assert any(abs(frame["time"] - 12.0) < .002 and frame["x"] > .75 for frame in result["keyframes"])
    assert all(0 <= frame["x"] <= 1 and 0 <= frame["y"] <= 1 for frame in result["keyframes"])
    assert all("identify" in warning or "multiple" in warning.lower() or "scene" in warning.lower() for warning in result["warnings"])
    assert "path" not in result and "original_path" not in result
    assert "path_token" in result["media_fingerprint"] and str(media) not in json.dumps(result)
    after = {
        table: database.query_one(f"SELECT COUNT(*) AS count FROM {table}")["count"]
        for table in before
    }
    assert after == before

    service.verify_media_fingerprint(CANDIDATE_ID, result["media_fingerprint"])
    media.write_bytes(media.read_bytes() + b"changed")
    try:
        service.verify_media_fingerprint(CANDIDATE_ID, result["media_fingerprint"])
        assert False, "changed media should make the preview stale"
    except CropSuggestionError as exc:
        assert "changed after analysis" in str(exc)


def test_non_centre_layout_refuses_moving_crop_without_reading_media(tmp_path, monkeypatch) -> None:
    media = tmp_path / "rights-cleared.mp4"
    media.write_bytes(b"fixture")
    database = Database(tmp_path / "stanley.db")
    database.migrate()
    insert_candidate(database, media)
    timeline = TimelineService(database).default_timeline(CANDIDATE_ID)
    timeline["layout"] = "background"
    service = CropSuggestionService(database)
    monkeypatch.setattr(service, "_analyse_media", lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("media should not be read")))

    result = service.suggest(CANDIDATE_ID, timeline)
    assert result["usable"] is False and result["read_only"] is True
    assert "crop-driven layout" in result["message"]


def test_camera_tracking_routes_analyse_any_layout_and_offer_scene_override(tmp_path, monkeypatch) -> None:
    config = AppConfig(
        data_dir=tmp_path / "data",
        database_path=tmp_path / "data" / "stanley.db",
        cache_dir=tmp_path / "data" / "cache",
        output_dir=tmp_path / "data" / "outputs",
        frontend_dist=tmp_path / "dist",
    )
    media = tmp_path / "rights-cleared.mp4"
    media.write_bytes(b"immutable authorised local media")
    with TestClient(create_app(config)) as client:
        operations = client.app.state.operations
        insert_candidate(operations.db, media)
        timeline = TimelineService(operations.db).default_timeline(CANDIDATE_ID)
        timeline["layout"] = "background"
        # A pending picture trim must not make read-only camera analysis depend
        # on unrelated music placement. Neither route may mutate that music.
        timeline["music"] = dict(asset="song.wav", start=9, end=21, asset_start=20, volume=.2)
        original_music = dict(timeline["music"])
        monkeypatch.setattr(operations.crop_suggestions, "_analyse_media", fake_analysis)

        analysed = client.post(
            f"/api/candidates/{CANDIDATE_ID}/camera-tracking/analyse",
            json={"timeline": timeline, "focus": "auto", "movement_speed": "responsive"},
        )
        assert analysed.status_code == 200
        body = analysed.json()
        assert body["usable"] is True
        assert body["movement_speed"] == "responsive"
        assert len(body["scenes"]) == 2
        assert body["scenes"][0]["index"] == 0

        tracked_request = {}

        def fake_track_subject(*_args, **kwargs):
            tracked_request.update(kwargs)
            return {
                "analyzer_version": "test",
                "tracker": "vittrack",
                "scene_start": 12,
                "scene_end": 15,
                "movement_speed": "smooth",
                "sample_count": 8,
                "tracked_samples": 8,
                "coverage": 1,
                "confidence": "high",
                "keyframes": [
                    {"id": "manual-1", "time": 12, "x": .8, "y": .5, "zoom": 1},
                    {"id": "manual-2", "time": 15, "x": .7, "y": .5, "zoom": 1},
                ],
                "keyframe_count": 2,
                "usable": True,
                "warnings": [],
                "message": "Tracked.",
            }

        monkeypatch.setattr(operations.crop_suggestions, "track_subject", fake_track_subject)
        overridden = client.post(
            f"/api/candidates/{CANDIDATE_ID}/camera-tracking/track-subject",
            json={
                "timeline": timeline,
                "scene_start": 12,
                "scene_end": 15,
                "seed_time": 13.25,
                "seed": {"x": .8, "y": .5, "width": .2, "height": .4},
                "movement_speed": "smooth",
            },
        )
        assert overridden.status_code == 200
        assert overridden.json()["tracker"] == "vittrack"
        assert overridden.json()["keyframe_count"] == 2
        assert tracked_request["seed_time"] == 13.25
        assert timeline["music"] == original_music


def test_sparse_face_evidence_returns_read_only_result_without_applyable_keyframes(tmp_path, monkeypatch) -> None:
    media = tmp_path / "rights-cleared.mp4"
    media.write_bytes(b"fixture")
    database = Database(tmp_path / "stanley.db")
    database.migrate()
    insert_candidate(database, media)
    timeline = TimelineService(database).default_timeline(CANDIDATE_ID)
    service = CropSuggestionService(database)
    monkeypatch.setattr(service, "_analyse_media", lambda *_args, **_kwargs: {
        "observations": [{"time": 10 + index * .5, "crop_x": .5, "crop_y": .5, "detected": index == 0, "scene_cut": False} for index in range(10)],
        "sample_count": 10, "face_samples": 1, "multiple_face_samples": 0, "scene_changes": 0,
        "source_width": 1280, "source_height": 720, "sample_interval_seconds": .5,
    })

    result = service.suggest(CANDIDATE_ID, timeline)
    assert result["usable"] is False and result["keyframes"] == []
    assert "no crop path was offered" in result["message"]
    assert any("Too few reliable" in warning for warning in result["warnings"])


def test_visual_cuts_remain_applyable_scenes_when_subject_tracking_is_sparse(tmp_path, monkeypatch) -> None:
    media = tmp_path / "rights-cleared.mp4"
    media.write_bytes(b"fixture")
    database = Database(tmp_path / "stanley.db")
    database.migrate()
    insert_candidate(database, media)
    timeline = TimelineService(database).default_timeline(CANDIDATE_ID)
    service = CropSuggestionService(database)
    monkeypatch.setattr(service, "_analyse_media", lambda *_args, **_kwargs: {
        "observations": [
            {"time": 10.0, "crop_x": .5, "crop_y": .5, "detected": True, "scene_cut": False},
            {"time": 12.0, "crop_x": .5, "crop_y": .5, "detected": False, "scene_cut": True, "scene_distance": .72},
            {"time": 15.0, "crop_x": .5, "crop_y": .5, "detected": False, "scene_cut": False},
            {"time": 20.0, "crop_x": .5, "crop_y": .5, "detected": False, "scene_cut": False},
        ],
        "sample_count": 4, "face_samples": 1, "multiple_face_samples": 0, "scene_changes": 1,
        "source_width": 1280, "source_height": 720, "sample_interval_seconds": .5,
    })

    result = service.suggest(CANDIDATE_ID, timeline)

    assert result["tracking_usable"] is False
    assert result["usable"] is True
    assert result["keyframes"] == []
    assert [(scene["start"], scene["end"]) for scene in result["scenes"]] == [(10.0, 12.0), (12.0, 20.0)]
    assert all(scene["crop"] == timeline["crop"] for scene in result["scenes"])
    assert "2 editable camera scenes" in result["message"]
    assert any("independently editable" in warning for warning in result["warnings"])


def test_crop_preview_and_confirmation_create_only_one_reversible_agent_revision(tmp_path, monkeypatch) -> None:
    config = AppConfig(
        data_dir=tmp_path / "data",
        database_path=tmp_path / "data" / "stanley.db",
        cache_dir=tmp_path / "data" / "cache",
        output_dir=tmp_path / "data" / "outputs",
        frontend_dist=tmp_path / "dist",
    )
    media = tmp_path / "rights-cleared.mp4"
    media.write_bytes(b"immutable authorised local media")
    before_hash = hashlib.sha256(media.read_bytes()).hexdigest()
    with TestClient(create_app(config)) as client:
        operations = client.app.state.operations
        insert_candidate(operations.db, media, status="approved")
        monkeypatch.setattr(operations.crop_suggestions, "_analyse_media", fake_analysis)

        preview = client.post(
            f"/api/candidates/{CANDIDATE_ID}/crop-suggestion/preview",
            json={"profile_id": PROFILE_ID},
        )
        assert preview.status_code == 200
        reviewed = preview.json()
        assert reviewed["requires_confirmation"] is True
        assert reviewed["crop_suggestion"]["phase"] == "preview"
        assert reviewed["crop_suggestion"]["returns_to_review"] is False
        assert reviewed["crop_suggestion"]["keyframe_count"] > 2
        assert reviewed["crop_suggestion"]["scene_markers"] == [{"time": 12.0, "visual_distance": .73}]
        assert operations.db.query_one("SELECT COUNT(*) AS count FROM edit_timelines")["count"] == 0
        assert operations.db.query_one("SELECT status FROM clip_candidates WHERE id=?", (CANDIDATE_ID,))["status"] == "approved"

        applied = client.post(f"/api/agent/plans/{reviewed['plan_id']}/confirm")
        assert applied.status_code == 202
        result = applied.json()
        assert result["crop_suggestion"]["phase"] == "applied"
        assert result["crop_suggestion"]["revision"] == 1
        assert result["requires_confirmation"] is False
        timeline = json.loads(operations.db.query_one(
            "SELECT data_json FROM edit_timelines WHERE candidate_id=?", (CANDIDATE_ID,),
        )["data_json"])
        assert timeline["crop_keyframes"] == []
        assert len(timeline["camera_scenes"]) == len(reviewed["crop_suggestion"]["scenes"])
        assert sum(len(scene.get("keyframes", [])) for scene in timeline["camera_scenes"]) == reviewed["crop_suggestion"]["keyframe_count"]
        revision = operations.db.query_one(
            """SELECT author,reason FROM timeline_revisions r JOIN edit_timelines t ON t.id=r.timeline_id
               WHERE t.candidate_id=?""", (CANDIDATE_ID,),
        )
        assert revision["author"] == "agent" and "face/scene crop suggestion" in revision["reason"]
        keyframe_sources = operations.db.query_all(
            """SELECT DISTINCT k.source FROM crop_keyframes k JOIN edit_timelines t ON t.id=k.timeline_id
               WHERE t.candidate_id=?""", (CANDIDATE_ID,),
        )
        assert [row["source"] for row in keyframe_sources] == ["agent"]
        assert operations.db.query_one("SELECT status FROM clip_candidates WHERE id=?", (CANDIDATE_ID,))["status"] == "approved"
        assert operations.db.query_one("SELECT COUNT(*) AS count FROM review_decisions")["count"] == 0
        assert operations.db.query_one("SELECT COUNT(*) AS count FROM exports")["count"] == 0

    assert hashlib.sha256(media.read_bytes()).hexdigest() == before_hash


def test_agent_routes_the_exact_suggest_framing_quick_action_to_crop_preview(tmp_path, monkeypatch) -> None:
    config = AppConfig(
        data_dir=tmp_path / "data",
        database_path=tmp_path / "data" / "stanley.db",
        cache_dir=tmp_path / "data" / "cache",
        output_dir=tmp_path / "data" / "outputs",
        frontend_dist=tmp_path / "dist",
    )
    media = tmp_path / "rights-cleared.mp4"
    media.write_bytes(b"immutable authorised local media")
    with TestClient(create_app(config)) as client:
        operations = client.app.state.operations
        insert_candidate(operations.db, media)
        monkeypatch.setattr(operations.crop_suggestions, "_analyse_media", fake_analysis)

        response = client.post("/api/agent/command", json={
            "text": "Suggest a smooth face-aware crop for this clip",
            "use_ollama": False,
            "source_ids": [],
            "profile_id": PROFILE_ID,
            "candidate_id": CANDIDATE_ID,
        })

        assert response.status_code == 200
        preview = response.json()
        assert preview["requires_confirmation"] is True
        assert preview["crop_suggestion"]["phase"] == "preview"
        assert preview["crop_suggestion"]["keyframe_count"] > 2
        assert operations.db.query_one("SELECT COUNT(*) AS count FROM edit_timelines")["count"] == 0


def test_crop_confirmation_refuses_stale_media_and_leaves_plan_previewable(tmp_path, monkeypatch) -> None:
    config = AppConfig(
        data_dir=tmp_path / "data",
        database_path=tmp_path / "data" / "stanley.db",
        cache_dir=tmp_path / "data" / "cache",
        output_dir=tmp_path / "data" / "outputs",
        frontend_dist=tmp_path / "dist",
    )
    media = tmp_path / "rights-cleared.mp4"
    media.write_bytes(b"initial")
    with TestClient(create_app(config)) as client:
        operations = client.app.state.operations
        insert_candidate(operations.db, media)
        monkeypatch.setattr(operations.crop_suggestions, "_analyse_media", fake_analysis)
        preview = client.post(
            f"/api/candidates/{CANDIDATE_ID}/crop-suggestion/preview", json={"profile_id": PROFILE_ID},
        ).json()
        media.write_bytes(b"changed after crop analysis")

        refused = client.post(f"/api/agent/plans/{preview['plan_id']}/confirm")
        assert refused.status_code == 400
        assert "media changed after analysis" in refused.json()["detail"]
        assert operations.db.query_one("SELECT status FROM agent_plans WHERE id=?", (preview["plan_id"],))["status"] == "preview"
        assert operations.db.query_one("SELECT COUNT(*) AS count FROM edit_timelines")["count"] == 0


def test_crop_confirmation_refuses_a_timeline_changed_after_preview(tmp_path, monkeypatch) -> None:
    config = AppConfig(
        data_dir=tmp_path / "data",
        database_path=tmp_path / "data" / "stanley.db",
        cache_dir=tmp_path / "data" / "cache",
        output_dir=tmp_path / "data" / "outputs",
        frontend_dist=tmp_path / "dist",
    )
    media = tmp_path / "rights-cleared.mp4"
    media.write_bytes(b"initial")
    with TestClient(create_app(config)) as client:
        operations = client.app.state.operations
        insert_candidate(operations.db, media)
        monkeypatch.setattr(operations.crop_suggestions, "_analyse_media", fake_analysis)
        preview = client.post(
            f"/api/candidates/{CANDIDATE_ID}/crop-suggestion/preview", json={"profile_id": PROFILE_ID},
        ).json()
        changed = operations.timeline_service.default_timeline(CANDIDATE_ID)
        changed["crop"]["x"] = .61
        operations.timeline_service.save(CANDIDATE_ID, changed, actor="human_ui", expected_revision=0)

        refused = client.post(f"/api/agent/plans/{preview['plan_id']}/confirm")
        assert refused.status_code == 400
        assert "timeline changed" in refused.json()["detail"]
        assert operations.db.query_one("SELECT status FROM agent_plans WHERE id=?", (preview["plan_id"],))["status"] == "preview"
        assert operations.db.query_one("SELECT COUNT(*) AS count FROM timeline_revisions")["count"] == 1


def _face(center_x: float, activity: float, frame_width: int = 640) -> dict:
    width = 80
    return {"kind": "face", "box": (int(center_x * frame_width - width / 2), 100, width, 90),
            "confidence": 0.8, "activity": activity}


def _sample(time: float, faces: list[dict]) -> dict:
    return {"time": time, "subjects": faces, "frame_width": 640, "frame_height": 360, "face_count": len(faces)}


def test_speaker_face_map_learns_stable_seating():
    from backend.app.services.crop_suggestions import CropSuggestionService

    intervals = [(0.0, 4.0, "SPEAKER_00"), (4.5, 9.0, "SPEAKER_01")]
    samples = []
    for t in (0.5, 1.5, 2.5, 3.5):  # left face talks while SPEAKER_00 speaks
        samples.append(_sample(t, [_face(0.25, 0.09), _face(0.75, 0.01)]))
    for t in (5.0, 6.0, 7.0, 8.0):  # right face talks while SPEAKER_01 speaks
        samples.append(_sample(t, [_face(0.25, 0.01), _face(0.75, 0.08)]))
    mapping = CropSuggestionService._build_speaker_face_map(samples, intervals)
    assert mapping["SPEAKER_00"]["x"] < 0.4
    assert mapping["SPEAKER_01"]["x"] > 0.6
    assert mapping["SPEAKER_00"]["votes"] >= 3


def test_speaker_face_map_withholds_ambiguous_mapping():
    from backend.app.services.crop_suggestions import CropSuggestionService

    intervals = [(0.0, 8.0, "SPEAKER_00")]
    samples = [
        _sample(t, [_face(0.25, 0.05), _face(0.75, 0.05)])  # both mouths equally active
        for t in (0.5, 1.5, 2.5, 3.5, 4.5)
    ]
    mapping = CropSuggestionService._build_speaker_face_map(samples, intervals)
    assert mapping == {}


def test_choose_subject_prefers_mapped_speaker_over_bigger_face():
    from backend.app.services.crop_suggestions import CropSuggestionService

    big_quiet = {"kind": "face", "box": (200, 80, 200, 220), "confidence": 0.9, "activity": 0.01}
    small_speaker = {"kind": "face", "box": (480, 120, 70, 80), "confidence": 0.7, "activity": 0.02}
    chosen = CropSuggestionService._choose_subject(
        [big_quiet, small_speaker], 640, 360, None, True, speaker_x=0.8,
    )
    assert chosen["box"] == small_speaker["box"]
    without_map = CropSuggestionService._choose_subject(
        [big_quiet, small_speaker], 640, 360, None, True,
    )
    assert without_map["box"] == big_quiet["box"]


def test_person_registry_separates_and_merges_identities():
    from backend.app.services.crop_suggestions import _PersonRegistry

    registry = _PersonRegistry()
    host_a = [1.0] + [0.0] * 127
    host_a_again = [0.97, 0.05] + [0.0] * 126
    host_b = [0.0, 1.0] + [0.0] * 126
    assert registry.assign(host_a) == 0
    assert registry.assign(host_b) == 1
    assert registry.assign(host_a_again) == 0
    assert [p["sightings"] for p in registry.summary()] == [2, 1]


def _id_face(person: int, center_x: float, activity: float) -> dict:
    return {"kind": "face", "person": person, "activity": activity,
            "box": (int(center_x * 640) - 40, 100, 80, 90), "norm_x": center_x, "norm_y": 0.3}


def test_solo_shots_bind_voices_to_people_despite_occluded_mouths():
    from backend.app.services.crop_suggestions import CropSuggestionService

    intervals = [(0.0, 5.0, "SPEAKER_00"), (5.5, 11.0, "SPEAKER_01")]
    samples = []
    # Close-up singles of each host while they hold the floor: identity anchors.
    for t in (0.5, 1.5, 2.5, 3.5):
        samples.append({"time": t, "subjects": [_id_face(0, 0.5, 0.0)], "face_count": 1})
    for t in (6.0, 7.0, 8.0, 9.0):
        samples.append({"time": t, "subjects": [_id_face(1, 0.5, 0.0)], "face_count": 1})
    binding = CropSuggestionService._bind_speakers_to_persons(samples, intervals)
    assert binding["SPEAKER_00"]["person"] == 0
    assert binding["SPEAKER_01"]["person"] == 1


def test_standup_tracking_defaults_are_responsive_but_explicit_choices_win(tmp_path):
    from backend.app.services.stand_up_style import ensure_stand_up_show, PROFILE_ID as STAND_UP_ID
    db = Database(tmp_path / 'standup-tracking.db'); db.migrate()
    media = tmp_path / 'source.mp4'; media.write_bytes(b'fixture')
    insert_candidate(db, media)
    service = CropSuggestionService(db)
    assert service._profile_tracking_settings(CANDIDATE_ID, None, None) == ('auto', 'smooth', False)
    ensure_stand_up_show(db)
    db.execute('UPDATE clip_candidates SET profile_id=? WHERE id=?', (STAND_UP_ID, CANDIDATE_ID))
    assert service._profile_tracking_settings(CANDIDATE_ID, None, None) == ('auto', 'responsive', True)
    assert service._profile_tracking_settings(CANDIDATE_ID, 'body', 'locked') == ('body', 'locked', True)


def test_standup_analysis_ignores_audience_speaker_turns(tmp_path, monkeypatch):
    from backend.app.services.stand_up_style import ensure_stand_up_show, PROFILE_ID as STAND_UP_ID
    db = Database(tmp_path / 'standup-analysis.db'); db.migrate()
    media = tmp_path / 'source.mp4'; media.write_bytes(b'fixture')
    insert_candidate(db, media); ensure_stand_up_show(db)
    db.execute('UPDATE clip_candidates SET profile_id=? WHERE id=?', (STAND_UP_ID, CANDIDATE_ID))
    timeline, _ = TimelineService(db).get_or_create(CANDIDATE_ID)
    service = CropSuggestionService(db)
    calls = []
    def analyse(*args, **kwargs):
        calls.append((args, kwargs)); return fake_analysis()
    monkeypatch.setattr(service, '_analyse_media', analyse)
    def no_diarization(*args): raise AssertionError('one comedian should not follow audience speaker labels')
    monkeypatch.setattr(service, '_speaker_intervals', no_diarization)
    result = service.suggest(CANDIDATE_ID, timeline)
    assert result['movement_speed'] == 'responsive'
    assert calls[0][1]['speaker_intervals'] == []
    assert calls[0][0][-1] == 'auto'  # face-first with body fallback, not face-only
    assert result['scenes']


@pytest.mark.parametrize('profile_id,settings,split_turns', [
    ('show-podcast-clips', {}, True), ('show-field-notes', {}, False),
    ('show-podcast-clips', {'speaker_chunks': False}, False),
    ('my-interview', {'speaker_chunks': True}, True), ('my-interview', {'speaker_chunks': False}, False),
])
@pytest.mark.parametrize('use_speaker_evidence', [True, False])
def test_profile_routes_podcast_turns_into_camera_suggestions(tmp_path, monkeypatch, profile_id, settings, split_turns, use_speaker_evidence):
    db = Database(tmp_path / 'podcast-scenes.db'); db.migrate()
    media = tmp_path / 'source.mp4'; media.write_bytes(b'fixture')
    insert_candidate(db, media)
    db.execute('INSERT INTO page_profiles(id,slug,name,config_json) VALUES (?,?,?,?)',
               (profile_id, profile_id, profile_id, json.dumps(settings)))
    db.execute('UPDATE clip_candidates SET profile_id=? WHERE id=?', (profile_id, CANDIDATE_ID))
    timeline, _ = TimelineService(db).get_or_create(CANDIDATE_ID)
    service = CropSuggestionService(db)
    analysis = {**fake_analysis(), 'scene_cuts': [{'time': 12}, {'time': 18}]}
    def analyse(*args, **kwargs):
        if not use_speaker_evidence:
            assert kwargs['speaker_intervals'] == []
        return analysis
    monkeypatch.setattr(service, '_analyse_media', analyse)
    monkeypatch.setattr(service, '_caption_words_for_scenes', lambda *a: [
        {'start': 10, 'end': 14, 'speaker': 'a'}, {'start': 15, 'end': 19, 'speaker': 'b'}])
    result = service.suggest(CANDIDATE_ID, timeline, use_speaker_evidence=use_speaker_evidence)
    boundaries = [scene['start'] for scene in result['scenes']]
    assert 12 in boundaries and 18 in boundaries
    assert (15 in boundaries) is (split_turns and use_speaker_evidence)
