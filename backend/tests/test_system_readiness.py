from __future__ import annotations

from types import SimpleNamespace

from fastapi.testclient import TestClient

from backend.app.config import AppConfig
from backend.app.main import create_app
from backend.app.services.operations import StudioOperations


def config(tmp_path, name: str = "system-readiness.sqlite") -> AppConfig:
    return AppConfig(
        data_dir=tmp_path,
        database_path=tmp_path / name,
        cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "outputs",
        frontend_dist=tmp_path / "dist",
    )


def counts(operations: StudioOperations) -> dict[str, int]:
    tables = (
        "page_profiles", "sources", "clip_candidates", "edit_timelines", "timeline_revisions",
        "review_decisions", "exports", "processing_jobs", "agent_plans", "clip_templates",
        "clip_template_revisions", "app_preferences",
    )
    return {table: operations.db.query_one(f"SELECT COUNT(*) AS count FROM {table}")["count"] for table in tables}


def fake_runtime_status(max_age_seconds: float = 30.0) -> dict[str, object]:
    del max_age_seconds
    return {"detected": False, "available": False, "model": "qwen3:14b", "reason": "Ollama is not running"}


def test_system_readiness_is_bounded_read_only_and_template_aware(tmp_path, monkeypatch):
    operations = StudioOperations(config(tmp_path))
    monkeypatch.setattr("backend.app.services.operations.shutil.which", lambda value: f"C:/tools/{value}.exe")
    monkeypatch.setattr(
        "backend.app.services.operations.subprocess.run",
        lambda command, **kwargs: SimpleNamespace(returncode=0, stdout=f"{command[0]} version test\n", stderr=""),
    )
    monkeypatch.setattr(operations.agent_planner, "status", fake_runtime_status)
    before = counts(operations)

    report = operations.system_readiness("profile-comedy")

    assert report["read_only"] is True
    assert report["overall"] == "attention"
    assert report["blocked_count"] == 0
    assert report["attention_count"] == 1
    assert report["optional_count"] == 3
    assert {check["key"] for check in report["checks"]} == {
        "database", "schema", "ffmpeg", "ffprobe", "working_storage", "export_storage",
        "library_backup", "templates", "originals", "local_ai", "voice",
    }
    assert next(check for check in report["checks"] if check["key"] == "database")["status"] == "ready"
    assert next(check for check in report["checks"] if check["key"] == "schema")["status"] == "ready"
    template_check = next(check for check in report["checks"] if check["key"] == "templates")
    assert template_check["status"] == "attention"
    assert template_check["active_count"] == 1
    assert template_check["verified_count"] == 0
    assert next(check for check in report["checks"] if check["key"] == "local_ai")["status"] == "optional"
    assert counts(operations) == before

    agent = operations.interpret_agent_command(
        "Run a local app check for this page", False, [], "profile-comedy",
    )
    assert agent["requires_confirmation"] is False
    assert agent["system_readiness"]["read_only"] is True
    assert "plan_id" not in agent
    assert counts(operations) == before


def test_system_readiness_blocks_missing_media_tools(tmp_path, monkeypatch):
    operations = StudioOperations(config(tmp_path, "blocked.sqlite"))
    monkeypatch.setattr("backend.app.services.operations.shutil.which", lambda _value: None)
    monkeypatch.setattr(operations.agent_planner, "status", fake_runtime_status)

    report = operations.system_readiness("profile-comedy")

    assert report["overall"] == "blocked"
    assert report["blocked_count"] == 2
    assert next(check for check in report["checks"] if check["key"] == "ffmpeg")["status"] == "blocked"
    assert next(check for check in report["checks"] if check["key"] == "ffprobe")["status"] == "blocked"


def test_system_readiness_http_surface_is_read_only(tmp_path, monkeypatch):
    monkeypatch.setattr("backend.app.services.operations.shutil.which", lambda value: f"C:/tools/{value}.exe")
    monkeypatch.setattr(
        "backend.app.services.operations.subprocess.run",
        lambda command, **kwargs: SimpleNamespace(returncode=0, stdout=f"{command[0]} version test\n", stderr=""),
    )
    with TestClient(create_app(config(tmp_path, "api.sqlite"))) as client:
        operations = client.app.state.operations
        monkeypatch.setattr(operations.agent_planner, "status", fake_runtime_status)
        before = counts(operations)

        response = client.get("/api/system/readiness?profile_id=profile-comedy")

        assert response.status_code == 200
        assert response.json()["profile_id"] == "profile-comedy"
        assert response.json()["read_only"] is True
        assert client.get("/api/system/readiness?profile_id=missing").status_code == 400
        assert counts(operations) == before
