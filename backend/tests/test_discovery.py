from __future__ import annotations

import hashlib

from fastapi.testclient import TestClient

from backend.app.config import AppConfig
from backend.app.main import create_app


def test_read_only_library_discovery_and_duplicate_check(tmp_path):
    config = AppConfig(
        data_dir=tmp_path,
        database_path=tmp_path / "discovery.sqlite",
        cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "outputs",
        frontend_dist=tmp_path / "dist",
    )
    media_path = tmp_path / "100% Comedy.mp4"
    media_path.write_bytes(b"authorised-local-media" * 20)
    digest = hashlib.sha256(media_path.read_bytes()).hexdigest()

    with TestClient(create_app(config)) as client:
        db = client.app.state.operations.db
        db.execute(
            """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height,status)
            VALUES (?,?,?,?,?,?,?,?,?,'ready')""",
            ("source-discovery", str(media_path), media_path.name, ".mp4", media_path.stat().st_size, digest, 60000, 1920, 1080),
        )
        db.execute(
            """INSERT INTO clip_candidates(
                id,source_id,profile_id,start_ms,end_ms,original_start_ms,original_end_ms,title,
                transcript_excerpt,overall_score,hook_score,clarity_score,payoff_score,context_score,
                relevance_score,rationale,warnings_json,status
            ) VALUES ('clip-discovery','source-discovery','profile-comedy',0,30000,0,30000,
                'The perfect roast','Jamie explains the perfect comedy roast.',82,85,80,88,75,82,'test','[]','new')"""
        )

        literal = client.get("/api/library/search", params={"q": "100%"})
        assert literal.status_code == 200
        assert [item["id"] for item in literal.json()["sources"]] == ["source-discovery"]
        ranked = client.get(
            "/api/library/search",
            params={"q": "perfect comedy", "profile_id": "profile-comedy", "status": "new"},
        )
        assert ranked.status_code == 200
        assert ranked.json()["candidates"][0]["id"] == "clip-discovery"
        assert client.get("/api/library/search", params={"q": "perfect", "status": "not-valid"}).status_code == 400

        recent = client.get("/api/sources/new", params={"limit": 5})
        assert recent.status_code == 200
        assert recent.json()[0]["id"] == "source-discovery"
        assert client.get("/api/sources/new", params={"created_after": "2999-01-01T00:00:00Z"}).json() == []
        details = client.get("/api/sources/source-discovery")
        assert details.status_code == 200
        assert details.json()["filename"] == media_path.name

        before_count = db.query_one("SELECT COUNT(*) AS count FROM sources")["count"]
        duplicate = client.post("/api/sources/check-duplicate", json={"path": str(media_path)})
        assert duplicate.status_code == 200
        assert duplicate.json()["duplicate"] is True
        assert duplicate.json()["source"]["id"] == "source-discovery"
        assert duplicate.json()["sha256"] == digest
        assert db.query_one("SELECT COUNT(*) AS count FROM sources")["count"] == before_count

        fresh_path = tmp_path / "fresh.mov"
        fresh_path.write_bytes(b"a different authorised local file" * 10)
        fresh = client.post("/api/sources/check-duplicate", json={"path": str(fresh_path)})
        assert fresh.status_code == 200
        assert fresh.json()["duplicate"] is False
        assert fresh.json()["source"] is None
        assert db.query_one("SELECT COUNT(*) AS count FROM sources")["count"] == before_count


def test_library_discovery_validates_query_and_dates(tmp_path):
    config = AppConfig(
        data_dir=tmp_path,
        database_path=tmp_path / "discovery-validation.sqlite",
        cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "outputs",
        frontend_dist=tmp_path / "dist",
    )
    with TestClient(create_app(config)) as client:
        assert client.get("/api/library/search", params={"q": "   "}).status_code == 400
        invalid_date = client.get("/api/sources/new", params={"created_after": "not-a-date"})
        assert invalid_date.status_code == 400
        assert "ISO date/time" in invalid_date.json()["detail"]
        missing = client.post("/api/sources/check-duplicate", json={"path": str(tmp_path / "missing.mp4")})
        assert missing.status_code == 400
        assert "unavailable" in missing.json()["detail"]
