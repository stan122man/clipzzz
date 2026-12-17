from __future__ import annotations

import sys
import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend.app.config import AppConfig
from backend.app.main import create_app
from backend.app.services import claude_runner, setup_assistant
from backend.app.services.codex_agent import CodexAgent
from backend.app.services.setup_assistant import SetupAssistant, _Task


def _config(tmp_path, **overrides) -> AppConfig:
    return AppConfig(
        data_dir=tmp_path,
        database_path=tmp_path / "test.sqlite",
        cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "Clipzzz Clips",
        frontend_dist=tmp_path / "dist",
        episode_library_dir=tmp_path / "Clipzzz Episodes",
        allow_fixture_sidecars=True,
        **overrides,
    )


@pytest.fixture
def offline(monkeypatch):
    """No real Codex, Claude Code or graphics-card checks in tests."""
    monkeypatch.setattr(CodexAgent, "status", lambda self: {"auth_state": "signed_out"})
    monkeypatch.setattr(claude_runner, "claude_binary", lambda: "")
    monkeypatch.setattr(SetupAssistant, "pc", lambda self: {"nvidia_gpu": None, "free_gb": 100.0})


def test_pc_reports_available_storage_without_assuming_video_size(tmp_path, monkeypatch):
    monkeypatch.setattr(setup_assistant.shutil, "which", lambda name: None)
    monkeypatch.setattr(setup_assistant.shutil, "disk_usage", lambda path: SimpleNamespace(free=12_500_000_000))
    assistant = SetupAssistant(_config(tmp_path), codex_status=lambda: {}, codex_binary=lambda: "")
    assert assistant.pc() == {"nvidia_gpu": None, "free_gb": 12.5, "drive": tmp_path.anchor}


def test_starter_install_has_no_ready_made_shows(tmp_path, offline):
    with TestClient(create_app(_config(tmp_path, retire_demo_content=True, show_set="starter"))) as client:
        assert client.app.state.operations.db.query_all("SELECT name FROM page_profiles") == []
        assert client.get("/api/bootstrap").status_code == 200
    # A folder someone adds to the episode library becomes their show.
    (tmp_path / "Clipzzz Episodes" / "Friday Night Podcast").mkdir(parents=True)
    with TestClient(create_app(_config(tmp_path, retire_demo_content=True, show_set="starter"))) as client:
        names = [row["name"] for row in client.app.state.operations.db.query_all("SELECT name FROM page_profiles")]
    assert names == ["Friday Night Podcast"]


def test_a_new_show_takes_the_chosen_look_and_can_switch(tmp_path, offline):
    import json
    with TestClient(create_app(_config(tmp_path, retire_demo_content=True, show_set="starter", setup_wizard=True))) as client:
        made = client.post("/api/setup/show", json={"name": "Open Mic", "look": "stand-up"}).json()
        db = client.app.state.operations.db
        template = db.query_one("SELECT t.name, t.config_json FROM clip_templates t JOIN page_profiles p ON p.default_template_id=t.id WHERE p.id=?", (made["profile_id"],))
        assert template["name"] == "Open Mic — Stand-up comedy 9:16"
        assert json.loads(template["config_json"])["captions"]["highlight_color"] == "#FFE14A"
        assert client.get("/api/setup/status").json()["shows"] == [{"id": made["profile_id"], "name": "Open Mic", "look": "stand-up"}]
        assert client.post("/api/setup/look", json={"profile_id": made["profile_id"], "look": "podcast"}).status_code == 200
        template = db.query_one("SELECT t.config_json FROM clip_templates t JOIN page_profiles p ON p.default_template_id=t.id WHERE p.id=?", (made["profile_id"],))
        assert json.loads(template["config_json"])["layout"]["mode"] == "split_50_50"
        profile = json.loads(db.query_one("SELECT config_json FROM page_profiles WHERE id=?", (made["profile_id"],))["config_json"])
        assert profile["known_names"] == ["Open Mic"] and profile["default_layout"]["mode"] == "split_50_50"
        assert profile["speaker_chunks"] is True
        assert client.post("/api/setup/look", json={"profile_id": made["profile_id"], "look": "tv-show"}).status_code == 200
        tv_profile = json.loads(db.query_one("SELECT config_json FROM page_profiles WHERE id=?", (made["profile_id"],))["config_json"])
        assert tv_profile["speaker_chunks"] is False
        tv_tpl = db.query_one("SELECT t.name, t.config_json FROM clip_templates t JOIN page_profiles p ON p.default_template_id=t.id WHERE p.id=?", (made["profile_id"],))
        assert tv_tpl["name"] == "Open Mic — TV show 9:16"
        assert json.loads(tv_tpl["config_json"])["captions"]["uppercase"] is True
        revisions = [row["reason"] for row in db.query_all("SELECT reason FROM clip_template_revisions t WHERE template_id=(SELECT default_template_id FROM page_profiles WHERE id=?) ORDER BY revision", (made["profile_id"],))]
        assert revisions[-3:] == ["Setup: Stand-up comedy look", "Setup: Podcast look", "Setup: TV show look"]
        assert client.post("/api/setup/look", json={"profile_id": "nope", "look": "podcast"}).status_code == 400
        assert client.post("/api/setup/look", json={"profile_id": made["profile_id"], "look": "neon"}).status_code == 422


def test_welcome_is_offered_once_and_only_on_installer_builds(tmp_path, offline):
    with TestClient(create_app(_config(tmp_path))) as client:
        assert client.get("/api/setup/status").json()["offer"] is False
        assert client.get("/api/bootstrap").json()["setupOffer"] is False
    with TestClient(create_app(_config(tmp_path / "friend", setup_wizard=True))) as client:
        assert client.get("/api/bootstrap").json()["setupOffer"] is True
        status = client.get("/api/setup/status").json()
        assert status["offer"] is True and status["chatgpt"]["connected"] is False
        assert status["claude"] == {"installed": False, "connected": False, "install_task": None, "sign_in_task": None}
        assert set(status["folders"]) == {"episodes", "clips"}
        assert (tmp_path / "friend" / "Clipzzz Episodes").is_dir()
        assert client.post("/api/setup/complete", json={"completed": True}).json() == {"completed": True}
        assert client.get("/api/setup/status").json()["offer"] is False
        # Settings can bring it back.
        client.post("/api/setup/complete", json={"completed": False})
        assert client.get("/api/setup/status").json()["offer"] is True


def test_naming_a_show_makes_its_folder_and_show(tmp_path, offline):
    with TestClient(create_app(_config(tmp_path, retire_demo_content=True, show_set="starter", setup_wizard=True))) as client:
        made = client.post("/api/setup/show", json={"name": "  Pub Quiz: Live?  "}).json()
        assert made["name"] == "Pub Quiz Live" and made["profile_id"]
        assert (tmp_path / "Clipzzz Episodes" / "Pub Quiz Live").is_dir()
        assert client.post("/api/setup/show", json={"name": "???"}).status_code == 400
        # A name made only of filler words is still a show (it used to make a folder but no show).
        clips = client.post("/api/setup/show", json={"name": "Clips"}).json()
        assert clips["profile_id"] and (tmp_path / "Clipzzz Episodes" / "Clips").is_dir()
        names = [row["name"] for row in client.app.state.operations.db.query_all("SELECT name FROM page_profiles")]
        assert names.count("Clips") == 1
        client.get("/api/bootstrap")  # the folder scan must not add a second copy
        assert [row["name"] for row in client.app.state.operations.db.query_all("SELECT name FROM page_profiles")].count("Clips") == 1
        assert client.post("/api/setup/open-folder", json={"which": "C:/Windows"}).status_code == 422


def test_folders_open_in_explorer(tmp_path, offline, monkeypatch):
    opened = []
    monkeypatch.setattr(setup_assistant.os, "startfile", opened.append, raising=False)
    monkeypatch.setattr(setup_assistant.os, "name", "nt")
    with TestClient(create_app(_config(tmp_path, setup_wizard=True))) as client:
        assert client.post("/api/setup/open-folder", json={"which": "clips"}).status_code == 200
    assert opened == [str(tmp_path / "Clipzzz Clips")]


def test_open_profile_folder_creates_and_opens_show_dir(tmp_path, offline, monkeypatch):
    import backend.app.main as main_mod
    opened = []
    monkeypatch.setattr(main_mod.os, "startfile", opened.append, raising=False)
    monkeypatch.setattr(main_mod.os, "name", "nt")
    with TestClient(create_app(_config(tmp_path, retire_demo_content=True, show_set="starter", setup_wizard=True))) as client:
        made = client.post("/api/setup/show", json={"name": "Late Night Pod"}).json()
        res = client.post(f"/api/profiles/{made['profile_id']}/open-folder")
        assert res.status_code == 200
        expected = tmp_path / "Clipzzz Episodes" / "Late Night Pod"
        assert expected.is_dir()
        assert res.json()["opened"] == str(expected)
        assert opened == [str(expected)]


def test_claude_sign_in_needs_claude_installed_first(tmp_path, offline):
    with TestClient(create_app(_config(tmp_path, setup_wizard=True))) as client:
        response = client.post("/api/setup/claude/sign-in")
    assert response.status_code == 400 and "Install Claude first" in response.json()["detail"]


def _wait(task: _Task) -> dict:
    for _ in range(100):
        if task.view()["state"] != "running":
            break
        time.sleep(0.05)
    return task.view()


def test_hidden_sign_in_reports_its_link_and_result():
    link = "https://auth.openai.com/oauth/authorize?client=x&redirect_uri=http%3A%2F%2Flocalhost%3A1455%2Fauth%2Fcallback&state=y"
    printed = ("print('Starting local login server on http://localhost:1455.');"
               f"print('If your browser did not open, go to {link}')")
    done = _wait(_Task([sys.executable, "-c", printed]))
    # The real sign-in link is kept even though it mentions the local callback address.
    assert done == {"state": "done", "url": link, "message": ""}
    failed = _wait(_Task([sys.executable, "-c", "import sys; print('Login cancelled'); sys.exit(3)"]))
    assert failed["state"] == "failed" and "Login cancelled" in failed["message"]


def test_chatgpt_answer_maps_unreachable_to_unknown(tmp_path):
    states = iter(["connected", "signed_out", "unavailable"])
    assistant = SetupAssistant(_config(tmp_path), codex_status=lambda: {"auth_state": next(states)},
                               codex_binary=lambda: "")
    assert [assistant.chatgpt_connected(fresh=True) for _ in range(3)] == [True, False, None]
