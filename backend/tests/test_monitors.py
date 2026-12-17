from __future__ import annotations

import socket
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from backend.app.config import AppConfig
from backend.app.db import Database
from backend.app.main import create_app
from backend.app.services.discovery import DiscoveryError, DiscoveryService, MAX_FEED_BYTES


FEED = b"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>Comedy</title>
<item><guid>episode-1</guid><title>Jamie Winter special</title><description>A new authorised episode</description><link>https://example.com/episode-1</link><pubDate>Thu, 10 Jul 2026 08:00:00 GMT</pubDate></item>
<item><guid>episode-2</guid><title>Open Mic regulars</title><description>Metadata only</description><link>https://example.com/episode-2</link></item>
</channel></rss>"""


def test_monitor_check_is_metadata_only_and_deduplicated(tmp_path, monkeypatch):
    db = Database(tmp_path / "monitor.sqlite")
    db.migrate()
    service = DiscoveryService(db)
    monitor = service.create(
        "profile-comedy", "Official comedy feed", "rss_atom",
        "https://feeds.example.com/comedy.xml", "public_feed", 60,
    )
    assert monitor["schedule_enabled"] is False
    assert monitor["next_check_at"] is None
    monkeypatch.setattr(service, "_fetch_feed", lambda _locator: FEED)

    first = service.check(monitor["id"])
    second = service.check(monitor["id"])

    assert first["seen"] == 2
    assert first["new"] == 2
    assert second["seen"] == 2
    assert second["new"] == 0
    assert len(second["items"]) == 2
    assert all(item["status"] == "local_file_required" for item in second["items"])
    assert db.query_one("SELECT COUNT(*) AS count FROM sources")["count"] == 0
    assert db.query_one("SELECT COUNT(*) AS count FROM processing_jobs")["count"] == 0
    assert service.list_items(profile_id="profile-comedy", query="Jamie")[0]["external_id"] == "episode-1"

    service.set_enabled(monitor["id"], False)
    with pytest.raises(DiscoveryError, match="disabled"):
        service.check(monitor["id"])


def test_monitor_scheduling_is_opt_in_due_aware_and_metadata_only(tmp_path, monkeypatch):
    db = Database(tmp_path / "monitor-schedule.sqlite")
    db.migrate()
    service = DiscoveryService(db)
    monitor = service.create(
        "profile-comedy", "Scheduled feed", "rss_atom",
        "https://feeds.example.com/scheduled.xml", "official_api", 60,
    )
    monkeypatch.setattr(service, "_fetch_feed", lambda _locator: FEED)

    assert service._run_due_once(datetime.now(timezone.utc) + timedelta(days=2)) == []
    scheduled = service.set_schedule_enabled(monitor["id"], True)
    assert scheduled["schedule_enabled"] is True
    assert scheduled["next_check_at"] is not None
    checked = service._run_due_once(datetime.now(timezone.utc) + timedelta(hours=2))
    assert checked == [monitor["id"]]
    assert len(service.list_items(monitor_id=monitor["id"])) == 2
    assert db.query_one("SELECT COUNT(*) AS count FROM sources")["count"] == 0
    assert db.query_one("SELECT COUNT(*) AS count FROM processing_jobs")["count"] == 0
    assert service._run_due_once(datetime.now(timezone.utc)) == []

    service.start_scheduler()
    assert service._scheduler_thread is not None and service._scheduler_thread.is_alive()
    service.stop_scheduler()
    assert service._scheduler_thread is None


def test_monitor_url_blocks_local_targets_and_private_dns(tmp_path, monkeypatch):
    db = Database(tmp_path / "monitor-security.sqlite")
    db.migrate()
    service = DiscoveryService(db)

    with pytest.raises(DiscoveryError, match="HTTPS"):
        service.create("profile-comedy", "Bad", "rss_atom", "http://example.com/feed", "public_feed")
    with pytest.raises(DiscoveryError, match="private or local"):
        service.create("profile-comedy", "Bad", "rss_atom", "https://127.0.0.1/feed", "public_feed")
    with pytest.raises(DiscoveryError, match="no credentials"):
        service.create("profile-comedy", "Bad", "rss_atom", "https://user:pass@example.com/feed", "public_feed")

    monkeypatch.setattr(socket, "getaddrinfo", lambda *args, **kwargs: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.5", 443))])
    with pytest.raises(DiscoveryError, match="resolved to a private"):
        service._validate_feed_url("https://feeds.example.com/feed.xml")


def test_monitor_response_size_is_bounded(tmp_path, monkeypatch):
    db = Database(tmp_path / "monitor-size.sqlite")
    db.migrate()
    service = DiscoveryService(db)
    monkeypatch.setattr(service, "_resolve_and_validate_feed_url", lambda value: (value, "192.0.2.1"))

    class Headers:
        def get_content_type(self): return "application/rss+xml"
        def get(self, name): return str(MAX_FEED_BYTES + 1) if name == "Content-Length" else None

    class Response:
        headers = Headers()
        def __enter__(self): return self
        def __exit__(self, *args): return None
        def read(self, _amount): return b""

    class Opener:
        def open(self, _request, timeout):
            assert timeout == 15
            return Response()

    monkeypatch.setattr("backend.app.services.discovery.urllib.request.build_opener", lambda *_handlers: Opener())
    with pytest.raises(DiscoveryError, match="2 MB"):
        service._fetch_feed("https://feeds.example.com/feed.xml")


def test_monitor_http_api_persists_and_checks_metadata_only(tmp_path, monkeypatch):
    config = AppConfig(
        data_dir=tmp_path,
        database_path=tmp_path / "monitor-api.sqlite",
        cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "outputs",
        frontend_dist=tmp_path / "dist",
    )
    with TestClient(create_app(config)) as client:
        created = client.post("/api/monitors", json={
            "profile_id": "profile-comedy", "name": "Official feed", "kind": "rss_atom",
            "locator": "https://feeds.example.com/comedy.xml", "permission_basis": "official_api", "check_interval_minutes": 120,
        })
        assert created.status_code == 200
        monitor_id = created.json()["id"]
        assert client.get("/api/monitors", params={"profile_id": "profile-comedy"}).json()[0]["id"] == monitor_id
        scheduled = client.put(f"/api/monitors/{monitor_id}/schedule", json={"enabled": True})
        assert scheduled.status_code == 200
        assert scheduled.json()["schedule_enabled"] is True
        assert scheduled.json()["next_check_at"] is not None
        monkeypatch.setattr(client.app.state.operations.discovery, "_fetch_feed", lambda _locator: FEED)
        checked = client.post(f"/api/monitors/{monitor_id}/check")
        assert checked.status_code == 200
        assert checked.json()["new"] == 2
        notifications = client.get("/api/notifications").json()
        assert any(item["kind"] == "monitor" and item["action_view"] == "discovery" for item in notifications)
        discovered = client.get("/api/discovered-items", params={"q": "regulars", "profile_id": "profile-comedy"})
        assert discovered.status_code == 200
        assert discovered.json()[0]["external_id"] == "episode-2"
        assert discovered.json()[0]["local_source_id"] is None
        assert client.app.state.operations.db.query_one("SELECT COUNT(*) AS count FROM sources")["count"] == 0

        db = client.app.state.operations.db
        db.execute(
            """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height)
            VALUES ('source-linked','C:/authorised.mp4','authorised.mp4','.mp4',1000,'linked-hash',60000,1920,1080)"""
        )
        first_item = discovered.json()[0]
        linked = client.put(f"/api/discovered-items/{first_item['id']}/source", json={"source_id": "source-linked"})
        assert linked.status_code == 200
        assert linked.json()["status"] == "linked"
        assert linked.json()["local_source_id"] == "source-linked"
        assert db.query_one("SELECT COUNT(*) AS count FROM processing_jobs")["count"] == 0
        details = client.get("/api/sources/source-linked")
        assert details.status_code == 200
        assert details.json()["discovery"]["external_id"] == "episode-2"
        other_item = next(item for item in checked.json()["items"] if item["id"] != first_item["id"])
        duplicate_link = client.put(f"/api/discovered-items/{other_item['id']}/source", json={"source_id": "source-linked"})
        assert duplicate_link.status_code == 400
        assert "already linked" in duplicate_link.json()["detail"]
        unlinked = client.delete(f"/api/discovered-items/{first_item['id']}/source")
        assert unlinked.status_code == 200
        assert unlinked.json()["status"] == "local_file_required"
        assert unlinked.json()["local_source_id"] is None
