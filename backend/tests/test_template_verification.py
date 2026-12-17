from __future__ import annotations

import hashlib

import pytest
from fastapi.testclient import TestClient

from backend.app.config import AppConfig
from backend.app.main import create_app


def _config() -> dict:
    return {
        "output": {"format": "square_1_1", "fps": 25},
        "captions": {
            "font_family": "Arial Black", "font_size": 68,
            "primary_color": "#FFFFFF", "highlight_color": "#D7B45A",
            "outline_color": "#17120A", "outline_width": 6,
            "vertical_position": 72, "uppercase": False, "max_words_per_card": 5,
            "animation": "fade", "animation_duration_ms": 160, "animation_intensity": 1.1,
        },
        "layout": {"mode": "background", "x": 0.5, "y": 0.48, "zoom": 1.0},
        "export": {"quality_crf": 21, "folder_template": "{profile}/{source}", "filename_template": "{candidate}.mp4"},
    }


def test_saved_template_verification_uses_real_synthetic_render_and_no_project_rows(tmp_path):
    config = AppConfig(
        data_dir=tmp_path, database_path=tmp_path / "verify.sqlite", cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "outputs", frontend_dist=tmp_path / "dist",
    )
    with TestClient(create_app(config)) as client:
        operations = client.app.state.operations
        template = operations.template_service.create("profile-comedy", "Square Verification", _config(), False)
        stale = tmp_path / "template-verifications" / f"{hashlib.sha256(template['id'].encode('utf-8')).hexdigest()[:16]}-stale"
        stale.mkdir(parents=True)
        (stale / "old.mp4").write_bytes(b"old evidence")
        tables = (
            "sources", "processing_jobs", "clip_candidates", "edit_timelines", "timeline_revisions",
            "review_decisions", "exports", "agent_plans", "clip_templates", "clip_template_revisions",
        )
        before = {table: operations.db.query_one(f"SELECT COUNT(*) AS count FROM {table}")["count"] for table in tables}

        response = client.post(f"/api/templates/{template['id']}/verify-render")
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["verified"] is True
        assert body["cached"] is False
        assert body["personal_media_used"] is False
        assert body["project_data_changed"] is False
        assert body["presentation"] == {
            "animation": "fade", "format": "square_1_1", "width": 1080, "height": 1080,
            "fps": 25, "layout": "background", "quality": 21,
            "video_codec": "h264", "audio_codec": "aac",
        }
        assert body["font"]["requested"] == "Arial Black"
        assert all(item["passed"] for item in body["checks"])
        assert not stale.exists()
        status = client.get(f"/api/templates/{template['id']}/verification")
        assert status.status_code == 200
        assert status.json()["verified"] is True
        assert status.json()["read_only"] is True
        inventory = client.get("/api/profiles/profile-comedy/template-verifications")
        assert inventory.status_code == 200
        assert inventory.json()["verified_count"] == 1
        assert inventory.json()["verifications"][0]["template_id"] == template["id"]
        fingerprint = body["fingerprint"]
        frame = client.get(
            f"/api/templates/{template['id']}/verification-frame", params={"fingerprint": fingerprint},
        )
        assert frame.status_code == 200
        assert frame.headers["content-type"] == "image/jpeg"
        assert len(frame.content) > 5_000
        video = client.get(
            f"/api/templates/{template['id']}/verification-video", params={"fingerprint": fingerprint},
        )
        assert video.status_code == 200
        assert video.headers["content-type"] == "video/mp4"
        assert video.headers["accept-ranges"] == "bytes"
        assert len(video.content) > 50_000
        partial = client.get(
            f"/api/templates/{template['id']}/verification-video",
            params={"fingerprint": fingerprint}, headers={"Range": "bytes=0-1023"},
        )
        assert partial.status_code == 206
        assert partial.headers["content-range"].startswith("bytes 0-1023/")
        assert len(partial.content) == 1024

        agent = operations.interpret_agent_command(
            "Test the selected template through a real synthetic render", False, [],
            "profile-comedy", template_id=template["id"],
        )
        assert agent["requires_confirmation"] is False
        assert agent["template_verification"]["verified"] is True
        assert agent["template_verification"]["cached"] is True
        assert agent["template_verification"]["personal_media_used"] is False

        source = tmp_path / "template-verifications" / "synthetic-source-v1.mp4"
        source_before = (source.stat().st_size, source.stat().st_mtime_ns)
        cached = client.post(f"/api/templates/{template['id']}/verify-render")
        assert cached.status_code == 200
        assert cached.json()["cached"] is True
        assert (source.stat().st_size, source.stat().st_mtime_ns) == source_before
        after = {table: operations.db.query_one(f"SELECT COUNT(*) AS count FROM {table}")["count"] for table in tables}
        assert after == before


def test_a_managed_custom_font_matches_under_the_family_name_inside_its_file():
    from backend.app.services.template_verification import TemplateVerificationService
    selected = TemplateVerificationService._font_selected
    # "Futura PT" is requested from libass as the name stored in its file.
    assert selected("Futura PT", "Futura Cyrillic Extra Bold", "FuturaCyrillic-ExtraBold")
    assert selected("Arial Black", "Arial Black", "Arial-Black")
    assert not selected("Futura PT", "Futura Cyrillic Extra Bold", "ArialMT")       # A real substitution still fails.
    assert not selected("Futura PT", "Futura Cyrillic Extra Bold", None)


def test_template_verification_refuses_a_renderer_font_substitution(tmp_path):
    config = AppConfig(
        data_dir=tmp_path, database_path=tmp_path / "font.sqlite", cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "outputs", frontend_dist=tmp_path / "dist",
    )
    with TestClient(create_app(config)) as client:
        operations = client.app.state.operations
        template_config = _config()
        template_config["captions"]["font_family"] = "Clipzzz Definitely Missing Font 9284"
        template = operations.template_service.create("profile-comedy", "Missing Font", template_config, False)
        before = operations.db.query_one("SELECT COUNT(*) AS count FROM clip_template_revisions")["count"]
        response = client.post(f"/api/templates/{template['id']}/verify-render")
        assert response.status_code == 400
        assert "Requested font selected by renderer" in response.json()["detail"]
        assert operations.db.query_one("SELECT COUNT(*) AS count FROM clip_template_revisions")["count"] == before
        verification_root = tmp_path / "template-verifications"
        assert not list(verification_root.glob("*/manifest.json"))


def test_both_shipped_page_templates_pass_the_managed_real_render_contract(tmp_path):
    config = AppConfig(
        data_dir=tmp_path, database_path=tmp_path / "seeded.sqlite", cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "outputs", frontend_dist=tmp_path / "dist",
    )
    with TestClient(create_app(config)) as client:
        expected = {
            "template-comic-clean-pop": ("Arial Black", "pop", "portrait_9_16", 1080, 1920),
            "template-stories-gold-fade": ("Georgia", "fade", "portrait_9_16", 1080, 1920),
        }
        for template_id, contract in expected.items():
            response = client.post(f"/api/templates/{template_id}/verify-render")
            assert response.status_code == 200, response.text
            body = response.json()
            assert (
                body["font"]["requested"], body["presentation"]["animation"],
                body["presentation"]["format"], body["presentation"]["width"],
                body["presentation"]["height"],
            ) == contract
            assert body["font"]["renderer_selected"]
            assert all(item["passed"] for item in body["checks"])


@pytest.mark.parametrize(
    ("screen_format", "layout", "animation", "fps", "quality", "expected_width", "expected_height"),
    [
        ("portrait_4_5", "top_bottom", "highlight", 30, 18, 1080, 1350),
        ("landscape_16_9", "center", "none", 24, 23, 1920, 1080),
    ],
)
def test_real_render_contract_covers_remaining_format_layout_and_animation_families(
    tmp_path, screen_format, layout, animation, fps, quality, expected_width, expected_height,
):
    config = AppConfig(
        data_dir=tmp_path, database_path=tmp_path / "matrix.sqlite", cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "outputs", frontend_dist=tmp_path / "dist",
    )
    with TestClient(create_app(config)) as client:
        operations = client.app.state.operations
        template_config = _config()
        template_config["output"].update({"format": screen_format, "fps": fps})
        template_config["layout"]["mode"] = layout
        template_config["captions"]["animation"] = animation
        template_config["export"]["quality_crf"] = quality
        template = operations.template_service.create(
            "profile-comedy", f"Matrix {screen_format} {layout} {animation}", template_config, False,
        )
        tables = ("sources", "clip_candidates", "edit_timelines", "review_decisions", "exports", "agent_plans")
        before = {table: operations.db.query_one(f"SELECT COUNT(*) AS count FROM {table}")["count"] for table in tables}

        response = client.post(f"/api/templates/{template['id']}/verify-render")
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["presentation"] == {
            "animation": animation, "format": screen_format, "width": expected_width, "height": expected_height,
            "fps": fps, "layout": layout, "quality": quality, "video_codec": "h264", "audio_codec": "aac",
        }
        assert all(item["passed"] for item in body["checks"])
        assert body["personal_media_used"] is False
        assert body["project_data_changed"] is False
        after = {table: operations.db.query_one(f"SELECT COUNT(*) AS count FROM {table}")["count"] for table in tables}
        assert after == before


def test_saved_template_change_invalidates_old_verification_without_a_read_side_write(tmp_path):
    config = AppConfig(
        data_dir=tmp_path, database_path=tmp_path / "stale.sqlite", cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "outputs", frontend_dist=tmp_path / "dist",
    )
    with TestClient(create_app(config)) as client:
        operations = client.app.state.operations
        template = operations.template_service.create("profile-comedy", "Version One", _config(), False)
        verified = client.post(f"/api/templates/{template['id']}/verify-render").json()
        operations.template_service.update(template["id"], "Version Two", template["config"])
        tables = ("clip_templates", "clip_template_revisions", "sources", "clip_candidates", "edit_timelines", "review_decisions", "exports", "agent_plans")
        before = {table: operations.db.query_one(f"SELECT COUNT(*) AS count FROM {table}")["count"] for table in tables}

        status = client.get(f"/api/templates/{template['id']}/verification")
        assert status.status_code == 200
        assert status.json()["verified"] is False
        inventory = client.get("/api/profiles/profile-comedy/template-verifications")
        assert all(item["template_id"] != template["id"] for item in inventory.json()["verifications"])
        old_frame = client.get(
            f"/api/templates/{template['id']}/verification-frame",
            params={"fingerprint": verified["fingerprint"]},
        )
        assert old_frame.status_code == 400
        assert "changed after this verification" in old_frame.json()["detail"]
        old_video = client.get(
            f"/api/templates/{template['id']}/verification-video",
            params={"fingerprint": verified["fingerprint"]},
        )
        assert old_video.status_code == 400
        assert "changed after this verification" in old_video.json()["detail"]
        after = {table: operations.db.query_one(f"SELECT COUNT(*) AS count FROM {table}")["count"] for table in tables}
        assert after == before
