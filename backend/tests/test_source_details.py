from __future__ import annotations

import hashlib

from fastapi.testclient import TestClient

from backend.app.config import AppConfig
from backend.app.main import create_app


def test_source_details_exposes_read_only_timed_transcript_and_technical_state(tmp_path):
    original = tmp_path / "authorised.mkv"
    proxy = tmp_path / "proxy.mp4"
    audio = tmp_path / "audio.wav"
    original.write_bytes(b"original-media")
    proxy.write_bytes(b"proxy")
    audio.write_bytes(b"audio")
    config = AppConfig(
        data_dir=tmp_path,
        database_path=tmp_path / "details.sqlite",
        cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "outputs",
        frontend_dist=tmp_path / "dist",
    )
    with TestClient(create_app(config)) as client:
        db = client.app.state.operations.db
        db.execute(
            """INSERT INTO sources(
            id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height,
            fps_num,fps_den,video_codec,audio_codec,proxy_path,audio_path,status)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            ("source-details", str(original), original.name, ".mkv", original.stat().st_size, "source-details-hash",
             120000, 1920, 1080, 30000, 1001, "h264", "aac", str(proxy), str(audio), "ready"),
        )
        db.execute(
            """INSERT INTO speakers(id,source_id,label,display_name,confidence)
            VALUES ('speaker-one','source-details','SPEAKER_00','Jamie Winter',.91)"""
        )
        db.execute(
            """INSERT INTO transcripts(id,source_id,engine,model,language,text,confidence)
            VALUES ('transcript-details','source-details','faster-whisper','large-v3','en','A complete transcript.',.88)"""
        )
        db.execute(
            """INSERT INTO transcript_segments(id,transcript_id,ordinal,start_ms,end_ms,text,speaker_id,confidence)
            VALUES ('segment-one','transcript-details',0,1000,3200,'A complete transcript.','speaker-one',.86)"""
        )
        db.executemany(
            """INSERT INTO transcript_words(
            id,transcript_id,segment_id,ordinal,start_ms,end_ms,text,normalized_text,speaker_id,confidence)
            VALUES (?,'transcript-details','segment-one',?,?,?,?,?,'speaker-one',?)""",
            [
                ("word-one", 0, 1000, 1400, "A", "a", .97),
                ("word-two", 1, 1400, 2300, "complete", "complete", .82),
                ("word-three", 2, 2300, 3200, "transcript.", "transcript", .74),
            ],
        )

        response = client.get("/api/sources/source-details")
        assert response.status_code == 200
        details = response.json()
        assert details["technical"] == {
            "extension": ".mkv",
            "size_bytes": original.stat().st_size,
            "sha256": "source-details-hash",
            "duration": 120.0,
            "width": 1920,
            "height": 1080,
            "fps": 30000 / 1001,
            "video_codec": "h264",
            "audio_codec": "aac",
            "status": "ready",
            "proxy_ready": True,
            "audio_ready": True,
            "waveform_ready": False,
            "original_available": True,
            "source_relink_count": 0,
            "source_safety": {},
        }
        transcript = details["transcript"]
        assert transcript["engine"] == "faster-whisper"
        assert transcript["model"] == "large-v3"
        assert transcript["segment_count"] == 1
        assert transcript["word_count"] == 3
        assert transcript["speakers"][0]["display_name"] == "Jamie Winter"
        assert transcript["segments"][0] == {
            "id": "segment-one",
            "ordinal": 0,
            "text": "A complete transcript.",
            "start": 1.0,
            "end": 3.2,
            "confidence": .86,
            "speaker": "Jamie Winter",
            "words": [
                {"id": "word-one", "ordinal": 0, "segment_id": "segment-one", "text": "A", "normalized_text": "a", "start": 1.0, "end": 1.4, "confidence": .97, "speaker": "Jamie Winter"},
                {"id": "word-two", "ordinal": 1, "segment_id": "segment-one", "text": "complete", "normalized_text": "complete", "start": 1.4, "end": 2.3, "confidence": .82, "speaker": "Jamie Winter"},
                {"id": "word-three", "ordinal": 2, "segment_id": "segment-one", "text": "transcript.", "normalized_text": "transcript", "start": 2.3, "end": 3.2, "confidence": .74, "speaker": "Jamie Winter"},
            ],
        }

        renamed = client.put(
            "/api/sources/source-details/speakers/speaker-one",
            json={"display_name": "  Robin   Vale  ", "profile_id": "profile-comedy", "remember_for_profile": True},
        )
        assert renamed.status_code == 200
        assert renamed.json() == {
            "id": "speaker-one",
            "source_id": "source-details",
            "label": "SPEAKER_00",
            "display_name": "Robin Vale",
            "confidence": .91,
            "profile_id": "profile-comedy",
            "remembered_for_profile": True,
        }
        profiles = client.get("/api/bootstrap").json()["profiles"]
        comic_config = next(profile for profile in profiles if profile["id"] == "profile-comedy")["config"]
        assert "Robin Vale" in comic_config["known_names"]
        stories = next(profile for profile in profiles if profile["id"] == "profile-stories")
        assert "Robin Vale" not in stories["config"]["known_names"]
        after_rename = client.get("/api/sources/source-details").json()["transcript"]
        assert after_rename["segments"][0]["speaker"] == "Robin Vale"
        assert [word["speaker"] for word in after_rename["segments"][0]["words"]] == ["Robin Vale"] * 3
        assert after_rename["text"] == "A complete transcript."
        assert [(word["text"], word["start"], word["end"]) for word in after_rename["segments"][0]["words"]] == [
            ("A", 1.0, 1.4), ("complete", 1.4, 2.3), ("transcript.", 2.3, 3.2),
        ]

        remembered_again = client.put(
            "/api/sources/source-details/speakers/speaker-one",
            json={"display_name": "robin vale", "profile_id": "profile-comedy", "remember_for_profile": True},
        )
        assert remembered_again.status_code == 200
        assert remembered_again.json()["remembered_for_profile"] is False
        comic_config = next(profile for profile in client.get("/api/bootstrap").json()["profiles"] if profile["id"] == "profile-comedy")["config"]
        assert sum(name.casefold() == "robin vale" for name in comic_config["known_names"]) == 1

        reset = client.put(
            "/api/sources/source-details/speakers/speaker-one",
            json={"display_name": ""},
        )
        assert reset.status_code == 200
        assert reset.json()["display_name"] is None
        assert reset.json()["remembered_for_profile"] is False
        assert client.get("/api/sources/source-details").json()["transcript"]["segments"][0]["speaker"] == "SPEAKER_00"
        comic_config = next(profile for profile in client.get("/api/bootstrap").json()["profiles"] if profile["id"] == "profile-comedy")["config"]
        assert sum(name.casefold() == "robin vale" for name in comic_config["known_names"]) == 1

        other = tmp_path / "other.mkv"
        other.write_bytes(b"other-original-media")
        db.execute(
            """INSERT INTO sources(
            id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height,
            fps_num,fps_den,video_codec,audio_codec,status)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            ("source-other", str(other), other.name, ".mkv", other.stat().st_size, "source-other-hash",
             1000, 1920, 1080, 30, 1, "h264", "aac", "ready"),
        )
        wrong_source = client.put(
            "/api/sources/source-other/speakers/speaker-one",
            json={"display_name": "Should Not Persist"},
        )
        assert wrong_source.status_code == 400
        assert "speaker not found for this source" in wrong_source.json()["detail"]
        assert client.get("/api/sources/source-details").json()["transcript"]["speakers"][0]["display_name"] is None

        too_long = client.put(
            "/api/sources/source-details/speakers/speaker-one",
            json={"display_name": "x" * 101},
        )
        assert too_long.status_code == 422
        assert client.get("/api/sources/source-details").json()["transcript"]["text"] == "A complete transcript."


def test_missing_original_can_only_be_relinked_to_the_exact_same_file(tmp_path):
    payload = b"rights-cleared-original-media-for-relink"
    original = tmp_path / "original-name.mkv"
    moved = tmp_path / "moved-name.mkv"
    mismatch = tmp_path / "wrong-video.mkv"
    original.write_bytes(payload)
    moved.write_bytes(payload)
    mismatch.write_bytes(b"different media")
    moved_mtime = moved.stat().st_mtime_ns
    digest = hashlib.sha256(payload).hexdigest()
    config = AppConfig(
        data_dir=tmp_path,
        database_path=tmp_path / "relink.sqlite",
        cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "outputs",
        frontend_dist=tmp_path / "dist",
    )
    with TestClient(create_app(config)) as client:
        db = client.app.state.operations.db
        db.execute(
            """INSERT INTO sources(
            id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height,status)
            VALUES (?,?,?,?,?,?,?,?,?,?)""",
            ("source-relink", str(original), original.name, ".mkv", len(payload), digest, 1000, 1920, 1080, "ready"),
        )
        db.execute(
            """INSERT INTO transcripts(id,source_id,engine,language,text)
            VALUES ('transcript-relink','source-relink','local','en','Saved words stay unchanged.')"""
        )
        original.unlink()

        before = client.get("/api/sources/source-relink").json()
        assert before["technical"]["original_available"] is False
        assert before["technical"]["source_relink_count"] == 0

        rejected = client.put("/api/sources/source-relink/relink", json={"path": str(mismatch)})
        assert rejected.status_code == 400
        assert "does not exactly match" in rejected.json()["detail"]
        assert db.query_one("SELECT original_path FROM sources WHERE id='source-relink'")["original_path"] == str(original)

        db.execute(
            """INSERT INTO processing_jobs(id,source_id,kind,status,stage,payload_json)
            VALUES ('job-relink','source-relink','process_source','running','transcribing','{}')"""
        )
        busy = client.put("/api/sources/source-relink/relink", json={"path": str(moved)})
        assert busy.status_code == 400
        assert "active job" in busy.json()["detail"]
        assert db.query_one("SELECT original_path FROM sources WHERE id='source-relink'")["original_path"] == str(original)
        db.execute("DELETE FROM processing_jobs WHERE id='job-relink'")

        relinked = client.put("/api/sources/source-relink/relink", json={"path": str(moved)})
        assert relinked.status_code == 200
        assert relinked.json() == {
            "source": {
                "id": "source-relink", "name": "original-name.mkv", "filename": "original-name.mkv",
                "path": str(moved), "duration": 1.0, "width": 1920, "height": 1080, "fps": 0.0,
                "status": "ready", "proxy_url": "/api/sources/source-relink/media?proxy=true",
                "thumbnail_url": "/api/sources/source-relink/thumbnail",
                "waveform_url": "/api/sources/source-relink/waveform", "original_available": True,
                "created_at": before["created_at"],
            },
            "previous_path": str(original), "new_path": str(moved), "sha256": digest,
            "changed": True, "project_data_changed": False,
        }
        after = client.get("/api/sources/source-relink").json()
        assert after["technical"]["original_available"] is True
        assert after["technical"]["source_relink_count"] == 1
        assert after["transcript"]["text"] == "Saved words stay unchanged."
        assert moved.read_bytes() == payload
        assert moved.stat().st_mtime_ns == moved_mtime

        same_again = client.put("/api/sources/source-relink/relink", json={"path": str(moved)})
        assert same_again.status_code == 200
        assert same_again.json()["changed"] is False
        assert client.get("/api/sources/source-relink").json()["technical"]["source_relink_count"] == 1
