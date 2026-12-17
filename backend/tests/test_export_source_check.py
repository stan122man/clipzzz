"""Every export still proves the episode file is the imported one (full SHA-256),
but the proof runs beside the render instead of making the render wait for it."""
from __future__ import annotations

import hashlib
import os
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app.main import create_app
from backend.app.services import exports as module
from backend.app.services.exports import ExportError
from backend.tests.test_export_readiness import config, seed_candidate


def _queued_export(client, tmp_path):
    ops = client.app.state.operations
    ops.jobs.submit_export = lambda *_args: None        # this test calls render itself
    seed_candidate(ops, tmp_path)
    source = ops.db.query_one("SELECT * FROM sources WHERE id='source-clip-ready'")
    ops.db.execute("UPDATE sources SET sha256=? WHERE id=?",
                   (hashlib.sha256(Path(source["original_path"]).read_bytes()).hexdigest(), source["id"]))
    assert client.post("/api/candidates/clip-ready/export", json={"variant": "edited"}).status_code == 202
    export = ops.db.query_one("SELECT * FROM exports")
    return ops, Path(source["original_path"]), export


def _fake_renderer(rendered: list[Path], started: threading.Event | None = None):
    def render_timeline(_source, _source_path, _timeline, output, **_options):
        if started is not None:
            started.set()
        Path(output).write_bytes(b"rendered clip")
        rendered.append(Path(output))
        return Path(output)
    return render_timeline


def _leftovers(folder: Path) -> list[str]:
    return sorted(path.name for path in folder.iterdir() if ".unverified" in path.name)


def test_a_verified_export_is_published_under_its_real_name(tmp_path, monkeypatch):
    with TestClient(create_app(config(tmp_path))) as client:
        ops, _source_path, export = _queued_export(client, tmp_path)
        rendered: list[Path] = []
        monkeypatch.setattr(ops.export_service, "render_timeline", _fake_renderer(rendered))
        monkeypatch.setattr(ops.export_service, "auto_levelled", lambda _s, _p, timeline: timeline)

        output = ops.export_service.render(export["id"])

        assert output == Path(export["output_path"]) and output.read_bytes() == b"rendered clip"
        # It was rendered beside its final name and moved there afterwards.
        assert rendered[0] != output and rendered[0].parent == output.parent and not rendered[0].exists()
        assert _leftovers(output.parent) == []


def test_a_replaced_episode_file_never_reaches_the_finished_clips_folder(tmp_path, monkeypatch):
    with TestClient(create_app(config(tmp_path))) as client:
        ops, source_path, export = _queued_export(client, tmp_path)
        monkeypatch.setattr(ops.export_service, "auto_levelled", lambda _s, _p, timeline: timeline)
        output = Path(export["output_path"])

        # Same size, same modified time, different contents: only the hash can tell.
        stat = source_path.stat()
        source_path.write_bytes(b"x" * stat.st_size)
        os.utime(source_path, ns=(stat.st_atime_ns, stat.st_mtime_ns))

        # The slow case: the render finishes before the hash does. Hold the real
        # check until the render has started, as it would be on a 2 GB episode.
        started = threading.Event()
        real_check = module.verify_source_for_export

        def slow_check(source, cancelled=lambda: False):
            assert started.wait(5), "the render must not wait for the hash"
            return real_check(source, cancelled)

        monkeypatch.setattr(module, "verify_source_for_export", slow_check)
        rendered: list[Path] = []
        monkeypatch.setattr(ops.export_service, "render_timeline", _fake_renderer(rendered, started))

        with pytest.raises(ExportError, match="SHA-256 differs"):
            ops.export_service.render(export["id"])

        assert len(rendered) == 1                 # it did render, in parallel with the check...
        assert not output.exists()                # ...but the unverified clip was never published
        assert _leftovers(output.parent) == []    # and nothing was left behind


def test_a_changed_size_or_date_stops_before_any_rendering(tmp_path, monkeypatch):
    with TestClient(create_app(config(tmp_path))) as client:
        ops, source_path, export = _queued_export(client, tmp_path)
        source_path.write_bytes(b"a different length entirely")
        rendered: list[Path] = []
        monkeypatch.setattr(ops.export_service, "render_timeline", _fake_renderer(rendered))

        with pytest.raises(ExportError, match="file size differs"):
            ops.export_service.render(export["id"])
        assert rendered == [] and not Path(export["output_path"]).exists()
