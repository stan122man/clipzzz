from __future__ import annotations

from fastapi.testclient import TestClient

from backend.app.config import AppConfig
from backend.app.main import create_app


def test_template_history_api_restores_forward_without_touching_clips(tmp_path):
    config = AppConfig(
        data_dir=tmp_path,
        database_path=tmp_path / "template-history.sqlite",
        cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "outputs",
        frontend_dist=tmp_path / "dist",
    )
    with TestClient(create_app(config)) as client:
        template = client.get("/api/templates?profile_id=profile-comedy").json()[0]
        first = client.get(f"/api/templates/{template['id']}/revisions")
        assert first.status_code == 200
        assert [item["revision"] for item in first.json()] == [2, 1]
        assert first.json()[0]["is_current"] is True
        assert first.json()[0]["reason"] == "Completed reusable export folder and filename defaults"

        changed = template["config"]
        changed["captions"]["font_size"] = 82
        saved = client.put(
            f"/api/templates/{template['id']}",
            json={"name": "Comic Larger", "config": changed},
        )
        assert saved.status_code == 200
        history = client.get(f"/api/templates/{template['id']}/revisions").json()
        assert [item["revision"] for item in history] == [3, 2, 1]
        assert history[0]["changes"] == ["Template name", "Caption styling"]

        db = client.app.state.operations.db
        before_candidates = db.query_one("SELECT COUNT(*) AS count FROM clip_candidates")["count"]
        before_timelines = db.query_one("SELECT COUNT(*) AS count FROM edit_timelines")["count"]
        restored = client.post(f"/api/templates/{template['id']}/revisions/2/restore")
        assert restored.status_code == 200
        assert restored.json()["restored"] is True
        assert restored.json()["created_revision"] == 4
        assert restored.json()["template"]["name"] == template["name"]
        assert restored.json()["template"]["config"]["captions"]["font_size"] == 74
        assert "Existing clip timelines were not changed" in restored.json()["message"]
        assert db.query_one("SELECT COUNT(*) AS count FROM clip_candidates")["count"] == before_candidates
        assert db.query_one("SELECT COUNT(*) AS count FROM edit_timelines")["count"] == before_timelines

        missing = client.post(f"/api/templates/{template['id']}/revisions/99/restore")
        assert missing.status_code == 400
        assert missing.json()["detail"] == "template revision not found"


def test_template_archive_api_hides_and_restores_without_deleting_history(tmp_path):
    config = AppConfig(
        data_dir=tmp_path,
        database_path=tmp_path / "template-archive.sqlite",
        cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "outputs",
        frontend_dist=tmp_path / "dist",
    )
    with TestClient(create_app(config)) as client:
        duplicate = client.post(
            "/api/templates/template-comic-clean-pop/duplicate",
            json={"name": "Temporary style", "make_default": False},
        ).json()
        history_before = client.get(f"/api/templates/{duplicate['id']}/revisions").json()

        protected = client.post("/api/templates/template-comic-clean-pop/archive")
        assert protected.status_code == 400
        assert "default template cannot be archived" in protected.json()["detail"]

        archived = client.post(f"/api/templates/{duplicate['id']}/archive")
        assert archived.status_code == 200
        assert archived.json()["archived"] is True
        assert duplicate["id"] not in {item["id"] for item in client.get(
            "/api/templates?profile_id=profile-comedy"
        ).json()}
        archived_library = client.get(
            "/api/templates?profile_id=profile-comedy&include_archived=true"
        ).json()
        assert next(item for item in archived_library if item["id"] == duplicate["id"])["archived"] is True
        assert client.get(f"/api/templates/{duplicate['id']}/revisions").json() == history_before

        restored = client.post(f"/api/templates/{duplicate['id']}/unarchive")
        assert restored.status_code == 200
        assert restored.json()["archived"] is False
        assert duplicate["id"] in {item["id"] for item in client.get(
            "/api/templates?profile_id=profile-comedy"
        ).json()}
        assert client.get(f"/api/templates/{duplicate['id']}/revisions").json() == history_before
