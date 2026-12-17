from __future__ import annotations

import pytest

import backend.app.mcp_server as mcp_server
from backend.app.mcp_server import confirm_batch_plan, confirm_candidate_reprocessing, confirm_clip_style_template, confirm_clip_timing_adjustment, confirm_current_clip_template, confirm_default_template_change, confirm_template_settings_update, preview_clip_style_template, preview_default_template_change, preview_template_settings_update, restore_clip_template_backup


def test_mcp_batch_confirmation_requires_explicit_user_signal():
    with pytest.raises(RuntimeError, match="Explicit user confirmation"):
        confirm_batch_plan("plan-test", user_confirmed=False)


def test_mcp_candidate_reprocessing_requires_explicit_user_signal():
    with pytest.raises(RuntimeError, match="Explicit user confirmation"):
        confirm_candidate_reprocessing("plan-test", user_confirmed=False)


def test_mcp_clip_adjustment_requires_explicit_user_signal():
    with pytest.raises(RuntimeError, match="Explicit user confirmation"):
        confirm_clip_timing_adjustment("plan-test", user_confirmed=False)


def test_mcp_current_clip_template_requires_explicit_user_signal():
    with pytest.raises(RuntimeError, match="Explicit user confirmation"):
        confirm_current_clip_template("plan-test", user_confirmed=False)


def test_mcp_default_template_change_requires_explicit_user_signal():
    with pytest.raises(RuntimeError, match="Explicit user confirmation"):
        confirm_default_template_change("plan-test", user_confirmed=False)


def test_mcp_template_settings_update_requires_explicit_user_signal():
    with pytest.raises(RuntimeError, match="Explicit user confirmation"):
        confirm_template_settings_update("plan-test", user_confirmed=False)


def test_mcp_clip_style_template_requires_explicit_user_signal():
    with pytest.raises(RuntimeError, match="Explicit user confirmation"):
        confirm_clip_style_template("plan-test", user_confirmed=False)


def test_mcp_template_backup_restore_requires_explicit_user_signal():
    with pytest.raises(RuntimeError, match="Explicit user confirmation"):
        restore_clip_template_backup("comic.stanley-template.json", "profile-stories", user_confirmed=False)


def test_mcp_current_clip_template_preview_freezes_the_candidate_context(monkeypatch):
    captured = {}

    def fake_request(method, path, body=None):
        captured.update({"method": method, "path": path, "body": body})
        return {"requires_confirmation": True}

    monkeypatch.setattr(mcp_server, "_request", fake_request)
    result = mcp_server.preview_current_clip_template("clip-one", "profile-one", "template-one")
    assert result["requires_confirmation"] is True
    assert captured == {
        "method": "POST",
        "path": "/agent/command",
        "body": {
            "text": "Apply this page's template to this clip",
            "source_ids": [],
            "profile_id": "profile-one",
            "candidate_id": "clip-one",
            "use_ollama": False,
            "template_id": "template-one",
        },
    }


def test_mcp_default_template_preview_uses_the_selected_template_and_page(monkeypatch):
    captured = {}

    def fake_request(method, path, body=None):
        captured.update({"method": method, "path": path, "body": body})
        return {"requires_confirmation": True}

    monkeypatch.setattr(mcp_server, "_request", fake_request)
    result = preview_default_template_change("template-story", "profile-stories")
    assert result["requires_confirmation"] is True
    assert captured == {
        "method": "POST",
        "path": "/agent/command",
        "body": {
            "text": "Use the selected template as the default for future clips",
            "source_ids": [],
            "profile_id": "profile-stories",
            "use_ollama": False,
            "template_id": "template-story",
        },
    }


def test_mcp_template_settings_preview_uses_validated_agent_route(monkeypatch):
    captured = {}

    def fake_request(method, path, body=None):
        captured.update({"method": method, "path": path, "body": body})
        return {"requires_confirmation": True}

    monkeypatch.setattr(mcp_server, "_request", fake_request)
    request = "Customize the selected template: Impact font and pop captions"
    result = preview_template_settings_update(request, "template-story", "profile-stories")
    assert result["requires_confirmation"] is True
    assert captured == {
        "method": "POST",
        "path": "/agent/command",
        "body": {
            "text": request,
            "source_ids": [],
            "profile_id": "profile-stories",
            "use_ollama": False,
            "template_id": "template-story",
        },
    }


def test_mcp_clip_style_capture_uses_structured_clip_page_and_safe_name(monkeypatch):
    captured = {}

    def fake_request(method, path, body=None):
        captured.update({"method": method, "path": path, "body": body})
        return {"requires_confirmation": True}

    monkeypatch.setattr(mcp_server, "_request", fake_request)
    result = preview_clip_style_template("clip-one", "  Podcast   Pop  ", "profile-one")
    assert result["requires_confirmation"] is True
    assert captured == {
        "method": "POST",
        "path": "/agent/command",
        "body": {
            "text": "Save this clip's style as a reusable template named \"Podcast Pop\"",
            "source_ids": [],
            "profile_id": "profile-one",
            "candidate_id": "clip-one",
            "use_ollama": False,
        },
    }
    with pytest.raises(RuntimeError, match="cannot contain quote"):
        preview_clip_style_template("clip-one", 'Bad " name', "profile-one")
