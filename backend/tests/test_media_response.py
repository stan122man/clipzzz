import asyncio
from pathlib import Path

import pytest
from starlette.responses import FileResponse
from starlette.testclient import TestClient
from starlette.applications import Starlette
from starlette.routing import Route
from backend.app.media_response import MediaFileResponse


async def interrupted_stream(response_class, path):
    first_body = asyncio.Event()
    sent = 0
    async def receive():
        await first_body.wait()
        return {"type": "http.disconnect"}
    async def send(message):
        nonlocal sent
        if message["type"] == "http.response.body":
            sent += len(message.get("body", b""))
            first_body.set()
            await asyncio.sleep(0)
    scope = {"type": "http", "method": "GET", "headers": [(b"range", b"bytes=0-")]}
    await response_class(path)(scope, receive, send)
    return sent


def test_abandoned_seek_stops_reading_instead_of_draining_entire_episode(tmp_path):
    path = tmp_path / "episode.mp4"
    path.write_bytes(b"v" * (4 * 1024 * 1024))
    # Reproduce the old serving behaviour, then verify cancellation bounds.
    assert asyncio.run(interrupted_stream(FileResponse, path)) == path.stat().st_size
    assert asyncio.run(interrupted_stream(MediaFileResponse, path)) <= 2 * FileResponse.chunk_size


@pytest.mark.parametrize("headers,status,body", [({}, 200, b"0123456789"), ({"range":"bytes=2-5"},206,b"2345"), ({"range":"bytes=7-"},206,b"789")])
def test_normal_and_range_responses_remain_intact(tmp_path, headers, status, body):
    path = tmp_path / "video.mp4"; path.write_bytes(b"0123456789")
    app = Starlette(routes=[Route("/media", lambda request: MediaFileResponse(path))])
    with TestClient(app) as client:
        response = client.get("/media", headers=headers)
        assert response.status_code == status
        assert response.content == body
        assert response.headers["accept-ranges"] == "bytes"
        assert response.headers["content-type"] == "video/mp4"


def test_head_and_invalid_ranges_finish_without_waiting_for_disconnect(tmp_path):
    path = tmp_path / "video.mp4"; path.write_bytes(b"0123456789")
    app = Starlette(routes=[Route("/media", lambda request: MediaFileResponse(path))])
    with TestClient(app) as client:
        assert client.head("/media").content == b""
        assert client.get("/media", headers={"range":"bytes=99-"}).status_code == 416


def test_source_route_keeps_range_and_security_headers(tmp_path, monkeypatch):
    from backend.app.config import AppConfig
    from backend.app.main import create_app
    path = tmp_path / "episode.mp4"; path.write_bytes(b"0123456789")
    app = create_app(AppConfig(data_dir=tmp_path, database_path=tmp_path/"qa.db", cache_dir=tmp_path/"cache", output_dir=tmp_path/"out", frontend_dist=tmp_path/"dist"))
    with TestClient(app) as client:
        monkeypatch.setattr(app.state.operations.media, "read_source", lambda _: {"proxy_path": str(path), "original_path": str(path)})
        response = client.get("/api/sources/test/media?proxy=true&stream=1", headers={"range": "bytes=2-5"})
        assert response.status_code == 206
        assert response.content == b"2345"
        assert response.headers["cache-control"] == "no-cache"
        versioned = client.get("/api/sources/test/media?proxy=true&v=1", headers={"range": "bytes=2-5"})
        assert versioned.status_code == 206 and versioned.content == b"2345"
        assert versioned.headers["cache-control"] == "private, max-age=3600"
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["x-frame-options"] == "DENY"
