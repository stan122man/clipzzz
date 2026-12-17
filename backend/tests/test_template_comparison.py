from __future__ import annotations

from fastapi.testclient import TestClient

from backend.app.config import AppConfig
from backend.app.main import create_app


def _config(animation: str = "highlight", font: str = "Impact", layout: str = "center") -> dict:
    return {
        "output": {"format": "portrait_9_16", "fps": 30},
        "captions": {
            "font_family": font, "font_size": 72, "primary_color": "#FFFFFF",
            "highlight_color": "#FFD84A", "outline_color": "#101010", "outline_width": 6,
            "vertical_position": 74, "uppercase": True, "max_words_per_card": 5,
            "animation": animation, "animation_duration_ms": 120, "animation_intensity": 1.1,
        },
        "layout": {"mode": layout, "x": 0.5, "y": 0.5, "zoom": 1},
        "export": {"quality_crf": 19, "folder_template": "{profile}/{source}", "filename_template": "{candidate}.mp4"},
    }


def test_saved_template_comparison_is_complete_cross_page_and_read_only(tmp_path):
    config = AppConfig(
        data_dir=tmp_path, database_path=tmp_path / "compare.sqlite", cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "outputs", frontend_dist=tmp_path / "dist",
    )
    with TestClient(create_app(config)) as client:
        operations = client.app.state.operations
        left = operations.template_service.create("profile-comedy", "Comic Variant", _config(), False)
        same = operations.template_service.duplicate(left["id"], "Comic Identical")
        right_config = _config("fade", "Georgia", "background")
        right_config["output"] = {"format": "square_1_1", "fps": 25}
        right_config["export"]["quality_crf"] = 22
        right = operations.template_service.create("profile-stories", "Stories Variant", right_config, False)
        left = operations.template_service.update(left["id"], "Comic Variant Updated", left["config"])
        before = {
            table: operations.db.query_one(f"SELECT COUNT(*) AS count FROM {table}")["count"]
            for table in ("clip_templates", "clip_template_revisions", "agent_plans", "edit_timelines", "review_decisions", "exports")
        }

        identical = client.get(f"/api/templates/{left['id']}/compare/{same['id']}")
        assert identical.status_code == 200
        assert identical.json()["same"] is True
        assert identical.json()["difference_count"] == 0
        compared = client.get(f"/api/templates/{left['id']}/compare/{right['id']}")
        assert compared.status_code == 200
        body = compared.json()
        assert body["read_only"] is True
        assert body["left"]["profile_name"].startswith("Comedy")
        assert body["right"]["profile_name"] == "Stories"
        changes = {item["key"]: item for item in body["changes"]}
        assert changes["output.format"] == {"key": "output.format", "section": "output", "label": "Screen format", "left": "Vertical 9:16", "right": "Square 1:1"}
        assert changes["captions.font_family"]["left"] == "Impact"
        assert changes["captions.animation"]["right"] == "Word fade"
        assert changes["layout.mode"]["right"] == "Wide with background"
        assert changes["export.quality_crf"]["right"] == "22"
        assert body["difference_count"] == len(body["changes"])
        agent = operations.interpret_agent_command(
            "Compare the selected template with this page's default template", False, [],
            "profile-comedy", template_id=left["id"],
        )
        assert agent["requires_confirmation"] is False
        assert agent["template_comparison"]["read_only"] is True
        assert agent["template_comparison"]["left"]["id"] == left["id"]
        assert agent["template_comparison"]["right"]["is_default"] is True
        default_id = operations.db.query_one(
            "SELECT default_template_id FROM page_profiles WHERE id='profile-comedy'"
        )["default_template_id"]
        already_default = operations.interpret_agent_command(
            "Compare this template with the default", False, [],
            "profile-comedy", template_id=default_id,
        )
        assert already_default["requires_confirmation"] is False
        assert "already this page's default" in already_default["message"]
        assert "template_comparison" not in already_default
        history = operations.interpret_agent_command(
            "Show the saved version history for the selected template", False, [],
            "profile-comedy", template_id=left["id"],
        )
        assert history["requires_confirmation"] is False
        assert history["template_history"]["read_only"] is True
        assert history["template_history"]["count"] == 2
        assert history["template_history"]["versions"][0]["is_current"] is True
        assert history["template_history"]["versions"][-1]["is_current"] is False
        after = {
            table: operations.db.query_one(f"SELECT COUNT(*) AS count FROM {table}")["count"]
            for table in before
        }
        assert after == before

        same_id = client.get(f"/api/templates/{left['id']}/compare/{left['id']}")
        assert same_id.status_code == 400
        assert "two different" in same_id.json()["detail"]
