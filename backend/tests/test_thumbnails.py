"""Clip cards load a small cached still instead of opening the whole episode as a video."""
from __future__ import annotations

import shutil
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app.config import AppConfig
from backend.app.main import create_app
from backend.app.services import media

PROFILE = "profile-comedy"
needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="FFmpeg unavailable")


def _app(tmp_path):
    return create_app(AppConfig(data_dir=tmp_path, database_path=tmp_path / "api.sqlite", cache_dir=tmp_path / "cache",
                                output_dir=tmp_path / "outputs", frontend_dist=tmp_path / "dist"))


def _episode(ops, tmp_path, *, make_file: bool) -> None:
    video = tmp_path / "episode.mp4"
    if make_file:
        subprocess.run(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=640x360:rate=25:duration=20",
             "-pix_fmt", "yuv420p", str(video)], check=True)
    ops.db.execute(
        """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height)
        VALUES ('src-ep',?,'episode.mp4','.mp4',1,'hash-ep',20000,640,360)""", (str(video),))
    ops.db.execute(
        """INSERT INTO clip_candidates(id,source_id,profile_id,start_ms,end_ms,original_start_ms,original_end_ms,title,
        transcript_excerpt,overall_score,hook_score,clarity_score,payoff_score,context_score,relevance_score,rationale,warnings_json,status)
        VALUES ('clip-a','src-ep',?,5000,15000,5000,15000,'A clip','words',50,50,50,50,50,50,'','[]','new')""", (PROFILE,))


@needs_ffmpeg
def test_cards_get_a_cached_still_that_follows_the_clip_start(tmp_path, monkeypatch):
    with TestClient(_app(tmp_path)) as client:
        ops = client.app.state.operations
        _episode(ops, tmp_path, make_file=True)

        card = next(item for item in client.get("/api/candidates").json() if item["id"] == "clip-a")
        assert card["thumbnail_url"] == "/api/candidates/clip-a/thumbnail?t=5000"
        source = next(item for item in client.get("/api/sources").json() if item["id"] == "src-ep")
        assert source["thumbnail_url"] == "/api/sources/src-ep/thumbnail"

        first = client.get(card["thumbnail_url"])
        assert first.status_code == 200 and first.headers["content-type"] == "image/jpeg"
        assert first.content[:3] == b"\xff\xd8\xff" and 1_000 < len(first.content) < 120_000
        assert "max-age=604800" in first.headers["cache-control"]
        stills = sorted(path.name for path in (tmp_path / "cache" / "src-ep" / "thumbs").iterdir())
        assert stills == ["5300.jpg"]            # 0.3 s into the clip, and no partial file left behind

        # The second request is served from the saved file: FFmpeg is not run again.
        monkeypatch.setattr(media, "run_cancellable", lambda *args, **kwargs: pytest.fail("the still must come from the cache"))
        assert client.get(card["thumbnail_url"]).content == first.content
        monkeypatch.undo()

        # Trimming the clip changes the address, and the picture with it.
        ops.db.execute("UPDATE clip_candidates SET start_ms=9000 WHERE id='clip-a'")
        moved = next(item for item in client.get("/api/candidates").json() if item["id"] == "clip-a")
        assert moved["thumbnail_url"].endswith("?t=9000")
        assert client.get(moved["thumbnail_url"]).content != first.content

        assert client.get(source["thumbnail_url"]).status_code == 200   # the episode's own card
        assert client.get("/api/candidates/clip-missing/thumbnail").status_code == 404


def test_simultaneous_clip_cards_render_each_frame_only_once(tmp_path, monkeypatch):
    with TestClient(_app(tmp_path)) as client:
        ops = client.app.state.operations
        _episode(ops, tmp_path, make_file=False)
        (tmp_path / "episode.mp4").touch()
        rendering, duplicate, release = threading.Event(), threading.Event(), threading.Event()
        cache_dir = ops.media.source_cache_dir
        calls = []

        def lookup(source_id):
            folder = cache_dir(source_id)
            if rendering.is_set():
                duplicate.set()
            return folder

        def render(args, *, timeout):
            moment = args[args.index("-ss") + 1]
            calls.append(moment)
            if moment == "5.300":
                rendering.set()
                assert release.wait(10)
            Path(args[-1]).write_bytes(moment.encode())
            return subprocess.CompletedProcess(args, 0)

        monkeypatch.setattr(ops.media, "source_cache_dir", lookup)
        monkeypatch.setattr(media, "run_cancellable", render)
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(ops.media.thumbnail, "src-ep", 5.3)
            try:
                assert rendering.wait(5)
                same = pool.submit(ops.media.thumbnail, "src-ep", 5.3)
                assert duplicate.wait(5)
                # An unrelated frame must still render while the first one is busy.
                assert ops.media.thumbnail("src-ep", 9.3).read_bytes() == b"9.300"
            finally:
                release.set()
            assert first.result() == same.result()
            assert first.result().read_bytes() == b"5.300"
        assert calls == ["5.300", "9.300"]
        assert sorted(p.name for p in first.result().parent.iterdir()) == ["5300.jpg", "9300.jpg"]


def test_a_missing_episode_file_is_a_clean_not_found(tmp_path):
    with TestClient(_app(tmp_path)) as client:
        _episode(client.app.state.operations, tmp_path, make_file=False)
        assert client.get("/api/candidates/clip-a/thumbnail").status_code == 404
        assert client.get("/api/sources/src-ep/thumbnail").status_code == 404
        assert not (tmp_path / "cache" / "src-ep" / "thumbs").exists() or not list((tmp_path / "cache" / "src-ep" / "thumbs").iterdir())
