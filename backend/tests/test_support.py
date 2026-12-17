from __future__ import annotations

import hashlib
import importlib.util
import json
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app.config import AppConfig
from backend.app.main import create_app
from backend.app.services import claude_runner, support as support_module
from backend.app.services.support import SupportError, SupportService, scrub

ROOT = Path(__file__).resolve().parents[2]


class FakeSetup:
    def __init__(self, claude_connected=False, chatgpt=False):
        self.claude = {"installed": claude_connected, "connected": claude_connected}
        self.chatgpt = chatgpt

    def pc(self):
        return {"nvidia_gpu": "Test GPU", "free_gb": 120.0}

    def claude_status(self):
        return dict(self.claude)

    def chatgpt_connected(self, fresh=False):
        return self.chatgpt


def _config(tmp_path) -> AppConfig:
    return AppConfig(data_dir=tmp_path / "data", database_path=tmp_path / "data" / "t.sqlite", cache_dir=tmp_path / "cache",
                     output_dir=tmp_path / "Clips", frontend_dist=tmp_path / "dist", episode_library_dir=tmp_path / "Episodes")


@pytest.fixture
def home(tmp_path, monkeypatch):
    """Keep test reports off the real Desktop."""
    fake_home = tmp_path / "home"
    (fake_home / "Desktop").mkdir(parents=True)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))
    monkeypatch.setattr(support_module, "desktop_dir", lambda: fake_home / "Desktop")
    return fake_home


def _service(tmp_path, *, webhook="", installed=False, setup=None, monkeypatch=None):
    if monkeypatch is not None:
        monkeypatch.setenv("STANLEY_REPORT_WEBHOOK", webhook)
        monkeypatch.setenv("STANLEY_REPORT_TO", "Support")
    root = tmp_path / "app"
    (root / "backend").mkdir(parents=True)
    if installed:
        (root / "runtime" / "python").mkdir(parents=True)
        (root / "runtime" / "python" / "python.exe").write_text("")
    logs = tmp_path / "runtime" / "logs"
    logs.mkdir(parents=True)
    (logs / "server-1234.error.log").write_text("Traceback: export failed\nAuthorization: Bearer abc123secret\n")
    return SupportService(_config(tmp_path), db=None, repo_root=root, setup=setup or FakeSetup(),
                          codex_binary=lambda: "", runtime_dir=tmp_path / "runtime")


def test_secrets_never_leave_the_computer():
    text = scrub("Authorization: Bearer abc123 token=xyz sk-ABCDEFGHIJKLMNOP see https://discord.com/api/webhooks/1/abc")
    assert "abc123" not in text and "xyz" not in text and "ABCDEFGHIJ" not in text and "webhooks/1" not in text
    assert "see" in text


def test_without_a_webhook_the_report_is_saved_on_the_desktop(tmp_path, home, monkeypatch):
    service = _service(tmp_path, monkeypatch=monkeypatch)
    capture = service.work / "captures" / "0123456789ab.png"
    capture.parent.mkdir(parents=True)
    capture.write_bytes(b"\x89PNG fake")
    result = service.create_report("Export does nothing", screenshot_id="0123456789ab")
    assert result["sent"] is False and result["to"] == "Support"
    saved = Path(result["path"])
    assert saved.parent == home / "Desktop" and saved.name.startswith("Clipzzz problem report")
    with zipfile.ZipFile(saved) as archive:
        names = set(archive.namelist())
        assert {"report.md", "logs/server-1234.error.log.txt", "screenshot.png"} <= names
        assert "Export does nothing" in archive.read("report.md").decode()
        log = archive.read("logs/server-1234.error.log.txt").decode()
        assert "export failed" in log and "abc123secret" not in log


def test_with_a_webhook_the_report_goes_to_discord(tmp_path, home, monkeypatch):
    service = _service(tmp_path, webhook="https://discord.com/api/webhooks/1/x", monkeypatch=monkeypatch)
    sent = {}
    result = service.create_report("Clips have no captions", sender=lambda fields, files: sent.update(fields=fields, files=files))
    assert result["sent"] is True and result["to"] == "Support"
    payload = json.loads(sent["fields"]["payload_json"])
    assert "Clips have no captions" in payload["content"] and payload["username"] == "Clipzzz reports"
    assert [name for _field, name, _data, _type in sent["files"]] == ["report.zip"]
    assert not list((home / "Desktop").iterdir())

    def offline(_fields, _files):
        raise OSError("no internet")

    fallback = service.create_report("Still broken", sender=offline)
    assert fallback["sent"] is False and "no internet" in fallback["send_error"]
    assert Path(fallback["path"]).parent == home / "Desktop"


def test_reports_show_what_an_ai_fix_changed(tmp_path, home, monkeypatch):
    service = _service(tmp_path, installed=True, monkeypatch=monkeypatch)
    code = service.root / "backend" / "thing.py"
    code.write_text("value = 1\n")
    (service.root / "app-manifest.json").write_text(json.dumps({"files": {"backend/thing.py": hashlib.sha256(code.read_bytes()).hexdigest()}}))
    service._keep_originals()
    code.write_text("value = 2\n")
    (service.root / "support").mkdir()
    (service.root / "support" / "CHANGES.md").write_text("Fixed the value.")
    changes, diff = service.changed_files()
    assert changes == [{"path": "backend/thing.py", "change": "edited"}]
    assert "-value = 1" in diff and "+value = 2" in diff and "Fixed the value." in diff


def test_fix_with_ai_briefs_the_helper_and_only_opens_its_own_files(tmp_path, monkeypatch):
    monkeypatch.setattr(claude_runner, "claude_binary", lambda: "C:/Tools/claude.exe")
    service = _service(tmp_path, installed=True, setup=FakeSetup(claude_connected=True), monkeypatch=monkeypatch)
    prepared = service.prepare_fix("The export button is grey")
    assert prepared["agent"] == "claude"
    folder = Path(prepared["folder"])
    brief = (folder / "FIX-REQUEST.md").read_text(encoding="utf-8")
    assert "The export button is grey" in brief and "Never delete" in brief and "Support" in brief
    assert "abc123secret" not in (folder / "server-1234.error.log.txt").read_text()
    script = Path(prepared["script"]).read_text(encoding="utf-8")
    assert "C:/Tools/claude.exe" in script and "--add-dir" in script and "FIX-REQUEST.md" in script
    assert service.allowed_to_open(prepared["script"])
    stray = tmp_path / "evil.cmd"
    stray.write_text("echo hi")
    assert not service.allowed_to_open(str(stray))


def test_fix_with_ai_opens_their_desktop_app_in_the_clipzzz_folder(tmp_path, monkeypatch):
    import urllib.parse

    monkeypatch.setattr(claude_runner, "claude_binary", lambda: "C:/Tools/claude.exe")
    installed = {"claude": "Claude"}
    monkeypatch.setattr(support_module, "desktop_app_name", lambda scheme: installed.get(scheme))
    service = _service(tmp_path, installed=True, setup=FakeSetup(claude_connected=True), monkeypatch=monkeypatch)
    assert service.info()["fix_app"] == {"name": "Claude", "installed": True, "get": support_module.DESKTOP_APPS["claude"]["get"]}

    prepared = service.prepare_fix("Exports fail")
    link = prepared["link"]
    assert prepared["app"] == "Claude" and link.startswith("claude://code/new?")
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(link).query)
    assert query["folder"] == [str(service.root)]
    assert "Exports fail" in query["q"][0] and "FIX-REQUEST.md" in query["q"][0]
    assert Path(prepared["script"]).is_file()  # the terminal fallback is still there
    assert service.allowed_to_open(link) and service.allowed_to_open(support_module.DESKTOP_APPS["claude"]["get"])
    assert not service.allowed_to_open("claude://code/new?q=something-else")
    assert not service.allowed_to_open("https://example.com/evil.exe")

    # ChatGPT accounts open the ChatGPT app (codex:// links).
    service.setup = FakeSetup(claude_connected=False, chatgpt=True)
    service.codex_binary = lambda: "C:/Tools/codex.exe"
    installed = {"codex": "ChatGPT"}
    prepared = service.prepare_fix("Captions missing")
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(prepared["link"]).query)
    assert prepared["app"] == "ChatGPT" and prepared["link"].startswith("codex://threads/new?")
    assert query["path"] == [str(service.root)] and "Captions missing" in query["prompt"][0]

    # No desktop app: offer the Store page, and the terminal still works.
    installed = {}
    assert service.info()["fix_app"]["installed"] is False
    prepared = service.prepare_fix("Still broken")
    assert prepared["link"] is None and prepared["app"] is None and Path(prepared["script"]).is_file()


def test_fix_with_ai_is_only_for_installed_copies(tmp_path, monkeypatch):
    service = _service(tmp_path, monkeypatch=monkeypatch)
    with pytest.raises(SupportError):
        service.prepare_fix("anything")
    assert service.info()["installed"] is False and service.info()["can_send"] is False


def test_screenshot_draws_only_this_copys_window(tmp_path, monkeypatch):
    from PIL import Image

    service = _service(tmp_path, monkeypatch=monkeypatch)
    (tmp_path / "runtime" / "native-window.json").write_text(json.dumps({"pid": 4321}))
    asked = {}

    def find(owner_pid=None, *, restore=False):
        asked.update(owner=owner_pid, restore=restore)
        return 77, (0, 0, 40, 30)

    monkeypatch.setattr(support_module, "_find_window", find)
    monkeypatch.setattr(support_module, "_draw_window", lambda hwnd: Image.new("RGB", (40, 30), "orange"))
    shot = service.capture_screenshot()
    assert asked == {"owner": 4321, "restore": False}
    with Image.open(service.capture_path(shot["id"], ".png")) as saved:
        assert saved.size == (40, 30) and saved.getpixel((5, 5)) == (255, 165, 0)

    # Windows couldn't draw it: a screen grab there is only OK while Clipzzz is in front.
    from PIL import ImageGrab

    grabbed = {}

    def grab(bbox=None, all_screens=False):
        grabbed["bbox"] = bbox
        return Image.new("RGB", (40, 30))

    monkeypatch.setattr(support_module, "_draw_window", lambda hwnd: None)
    monkeypatch.setattr(ImageGrab, "grab", grab)
    monkeypatch.setattr(support_module, "_is_in_front", lambda hwnd: False)
    assert service.capture_screenshot()["id"] is None and not grabbed
    monkeypatch.setattr(support_module, "_is_in_front", lambda hwnd: True)
    assert service.capture_screenshot()["id"] and grabbed["bbox"] == (0, 0, 40, 30)


def test_recording_brings_a_minimised_window_back(tmp_path, monkeypatch):
    service = _service(tmp_path, monkeypatch=monkeypatch)
    calls = []
    monkeypatch.setattr(support_module, "_find_window", lambda owner_pid=None, *, restore=False: calls.append(restore))
    with pytest.raises(SupportError, match="Open it, then try again"):
        service.start_recording()
    assert calls == [True]
    monkeypatch.setattr(support_module, "_find_window", lambda owner_pid=None, *, restore=False: (77, (0, 0, 40, 30)))
    with pytest.raises(SupportError, match="Recording doesn't work"):
        service.start_recording(draw=lambda hwnd: None)


def test_recordings_only_ever_contain_the_clipzzz_window(tmp_path, monkeypatch):
    """Frames are pictures drawn from the window itself, never a grab of that part of the
    screen, so other apps can't end up in a report. Missed pictures repeat the last one."""
    import time

    from PIL import Image

    service = _service(tmp_path, monkeypatch=monkeypatch)
    monkeypatch.setattr(support_module, "_find_window", lambda owner_pid=None, *, restore=False: (77, (0, 0, 65, 37)))
    monkeypatch.setattr(support_module, "RECORD_FPS", 20)
    started = {}

    class FakeFFmpeg:
        def __init__(self, command, **_kwargs):
            started.update(command=command, process=self)
            self.frames, self.returncode = [], None
            process = self

            class Input:
                def write(self, data):
                    process.frames.append(bytes(data))

                def close(self):
                    Path(command[-1]).write_bytes(b"\0" * 2000)
                    process.returncode = 0

            self.stdin = Input()

        def poll(self):
            return self.returncode

        def wait(self, timeout=None):
            return 0

        def kill(self):
            pass

    monkeypatch.setattr(support_module.subprocess, "Popen", FakeFFmpeg)
    draws = []

    def draw(hwnd):
        draws.append(hwnd)
        return Image.new("RGB", (65, 37), "orange") if len(draws) == 1 else None  # then minimised

    assert service.start_recording(draw=draw)["active"] is True
    assert service.info()["recording"]["active"] is True
    time.sleep(0.4)
    saved = service.stop_recording()
    command = started["command"]
    assert "gdigrab" not in command and "desktop" not in command
    assert command[command.index("-video_size") + 1] == "64x36"  # even sizes for the encoder
    frames = started["process"].frames
    assert len(frames) >= 4 and set(frames) == {Image.new("RGB", (64, 36), "orange").tobytes()}
    assert set(draws) == {77} and saved["id"] and service.info()["recording"]["active"] is False


def test_help_routes(tmp_path, monkeypatch):
    monkeypatch.delenv("STANLEY_REPORT_WEBHOOK", raising=False)
    with TestClient(create_app(_config(tmp_path))) as client:
        info = client.get("/api/support/info").json()
        assert info["installed"] is False and info["report_to"]
        assert client.post("/api/support/fix", json={"description": "x"}).status_code == 400
        assert client.get("/api/support/captures/not-an-id.png").status_code == 400
        assert client.post("/api/support/open", json={"path": "C:/Windows/notepad.exe"}).status_code == 400


def test_release_numbers_and_update_lists():
    spec = importlib.util.spec_from_file_location("build_installer", ROOT / "scripts" / "build_installer.py")
    build = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(build)
    assert build._next_version("1.0.0") == "1.0.1" and build._next_version("1.2.9") == "1.2.10"
    assert {"version.json", "app-manifest.json"} <= build.VOLATILE


def test_installed_copies_report_their_release_number(tmp_path, monkeypatch):
    from backend.app import version_info

    version_file = tmp_path / "version.json"
    monkeypatch.setattr(version_info, "VERSION_FILE", version_file)
    assert version_info.app_version() == version_info.__version__
    version_file.write_text(json.dumps({"version": "1.0.3", "base": "1.0.0"}))
    assert version_info.app_version() == "1.0.3"

def test_local_settings_are_never_snapshotted_or_diffed_for_support(tmp_path, home):
    service = _service(tmp_path, installed=True)
    root = service.root
    files = {".env": "PRIVATE_VALUE=not-for-report", ".env.local": "PRIVATE_VALUE=also-private",
             "backend/example.py": "print('original')"}
    manifest = {}
    for name, contents in files.items():
        (root / name).write_text(contents, encoding="utf-8")
        manifest[name] = hashlib.sha256((root / name).read_bytes()).hexdigest()
    (root / "app-manifest.json").write_text(json.dumps({"files": manifest}), encoding="utf-8")
    service._keep_originals()
    for name in (".env", ".env.local"):
        assert not (service.work / "originals" / name).exists()
        # An old backup should also be ignored, even with a legacy manifest.
        (service.work / "originals" / name).write_text(files[name], encoding="utf-8")
        (root / name).write_text("PRIVATE_VALUE=updated", encoding="utf-8")
    (root / "backend/example.py").write_text("print('new code')", encoding="utf-8")
    changes, diff = service.changed_files()
    assert changes == [{"path": "backend/example.py", "change": "edited"}]
    assert "new code" in diff and "PRIVATE_VALUE" not in diff

def test_only_the_release_number_can_prefill_the_public_bug_form(tmp_path, monkeypatch):
    from backend.app.project import support_links
    service = _service(tmp_path, monkeypatch=monkeypatch)
    (service.root / "version.json").write_text('{"version": "2.0.16"}')
    info = service.info()
    assert not info["can_send"]
    links = info["links"]
    assert links["issue"] == "https://github.com/stan122man/clipzzz/issues/new?template=bug_report.yml&version=2.0.16"
    assert links["feature"] == "https://github.com/stan122man/clipzzz/discussions/new?category=ideas"
    assert links["message"] == "https://x.com/messages/compose?recipient_id=1965523664884977664"
    assert links["profile"] == "https://x.com/thestandard122"
    assert links["handle"] == "@thestandard122"
    assert "version" not in support_links("2.0.16&body=project")["issue"]
    assert "project" not in support_links("project")["issue"]
    assert not (service.work / "captures").exists()

def test_draft_capture_removal_only_owns_this_sessions_files(tmp_path, monkeypatch):
    from PIL import Image
    service = _service(tmp_path, monkeypatch=monkeypatch)
    assert support_module._find_window(None) is None
    monkeypatch.setattr(support_module, "_find_window", lambda pid: (77, (0, 0, 40, 30)))
    monkeypatch.setattr(support_module, "_draw_window", lambda hwnd: Image.new("RGB", (40, 30)))
    capture = service.capture_screenshot()["id"]
    path = service.capture_path(capture, ".png")
    other = path.with_name("0123456789ab.png")
    other.write_bytes(b"unrelated")
    assert not service.discard_capture(other.stem)["removed"]
    assert not service.discard_capture("../unrelated")["removed"]
    assert service.discard_capture(capture)["removed"]
    assert not path.exists() and other.read_bytes() == b"unrelated"
    service.shutdown()
    assert other.exists()
