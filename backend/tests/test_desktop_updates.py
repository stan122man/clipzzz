"""Exercise the actual update state machine with throwaway keys and an in-memory release."""
from __future__ import annotations

import base64
import hashlib
import io
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.error import HTTPError

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import pytest

from backend.app import update_manifest as spec
from backend.app.project import GITHUB, REPOSITORY
from backend.app.services import desktop_updates as updates
from native_app import DesktopApi

SETUP = b"synthetic full installer"
PATCH = b"small patch"
URL = "http://127.0.0.1:41000/"
TAG = "v2.0.10"


def package(data):
    return {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()}


@pytest.fixture
def signer(monkeypatch):
    key = Ed25519PrivateKey.generate()
    public = base64.b64encode(key.public_key().public_bytes_raw()).decode()
    monkeypatch.setattr(spec, "PUBLIC_KEY", public)

    def signed(**changes):
        data = {"schema": 1, "repo": REPOSITORY, "version": TAG[1:], "setup": package(SETUP),
                "update": {"from": "2.0.9", **package(PATCH)}, "notes": "Faster captions."}
        data.update(changes)
        return json.dumps({"payload": data, "signature": base64.b64encode(key.sign(spec.canonical(data))).decode()}).encode()

    return signed


@pytest.fixture
def fixture(tmp_path, monkeypatch, signer):
    root = tmp_path / "installed"
    runtime = tmp_path / "desktop"
    root.mkdir()
    runtime.mkdir()
    for name in ("runtime/python/pythonw.exe", "Clipzzz.pyw", "stop-clipzzz.ps1"):
        path = root / name
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_bytes(b"app")
    (root / "version.json").write_text(json.dumps({"version": "2.0.9", "base": "2.0.9"}))
    (root / "app-manifest.json").write_text(json.dumps({"version": "2.0.9",
        "files": {"Clipzzz.pyw": hashlib.sha256(b"app").hexdigest()}}))
    (runtime / "runtime.json").write_text(json.dumps({"port": 41000, "pid": 40, "root": str(root)}))
    url = f"{GITHUB}/releases/download/{TAG}/"
    names = [spec.MANIFEST, "Clipzzz.Setup.exe", "Clipzzz.Update.2.0.10.exe"]
    latest = {"tag_name": TAG, "draft": False, "prerelease": False,
              "assets": [{"state": "uploaded", "name": name, "browser_download_url": "https://unrelated.invalid/"} for name in names]}
    payloads = {url + name: data for name, data in zip(names, [signer(), SETUP, PATCH])}
    calls = []

    def fake_open(address):
        calls.append(address)
        if address == updates.LATEST:
            return io.BytesIO(json.dumps(latest).encode())
        return io.BytesIO(payloads[address])

    # Run the short worker inline for exact, deterministic state assertions.
    monkeypatch.setattr(updates, "_open", fake_open)
    monkeypatch.setattr(updates, "threading", SimpleNamespace(
        RLock=updates.threading.RLock,
        Thread=lambda target, args, **kw: SimpleNamespace(start=lambda: target(*args))))
    create = lambda: updates.DesktopUpdates(root, runtime, URL, "2.0.9", "2.0.9")
    return SimpleNamespace(root=root, runtime=runtime, manager=create(), create=create, calls=calls,
                           latest=latest, payloads=payloads, prefix=url)


def test_verified_manifest_is_bound_to_app_version_and_assets(signer):
    data = signer()
    release = spec.verify_manifest(data)
    assert release.update.previous == "2.0.9"
    assert release.setup.digest == hashlib.sha256(SETUP).hexdigest()
    for document in (data.replace(b"Faster", b"Other"), data.replace(b"2.0.10", b"2.0.11"),
                     b"{}", b"x" * (spec.MAX_MANIFEST + 1), b'{"signature":"?", "payload":{}}',
                     signer(repo="another/project"), signer(schema=2), signer(notes="a"*641),
                     signer(setup={"size": spec.MAX_INSTALLER+1, "sha256": "a"*64}),
                     signer(update={"from": "2.0.10", **package(PATCH)}), signer(url="http://example.invalid")):
        with pytest.raises(spec.InvalidRelease):
            spec.verify_manifest(document)


@pytest.mark.parametrize("value", ["2", "v2.0.1", "2.0.1-rc", "2.00.1", "0.0.70000", "2.1.3/dir", "2.0.1\n", None, True])
def test_stable_versions_only(value):
    with pytest.raises(spec.InvalidRelease):
        spec.version_tuple(value)


def test_installed_copy_requires_matching_runtime_and_native_binary(fixture, monkeypatch):
    if sys.platform != "win32":
        pytest.skip("Windows desktop integration")
    root, runtime = fixture.root, fixture.runtime
    monkeypatch.setenv("STANLEY_APP_ID", "Clipzzz.Desktop")
    monkeypatch.setenv("STANLEY_CHANNEL", "stable")
    assert updates.DesktopUpdates.installed(root, runtime, URL) is None
    monkeypatch.setattr(sys, "executable", str(root / "runtime/python/pythonw.exe"))
    assert updates.DesktopUpdates.installed(root, runtime, URL)
    assert not updates.DesktopUpdates.installed(root, runtime, "http://127.0.0.1:41001/")
    monkeypatch.setenv("STANLEY_CHANNEL", "beta")
    assert not updates.DesktopUpdates.installed(root, runtime, URL)
    assert not fixture.calls


def test_no_public_release_is_quiet_and_automatic_checks_are_daily(fixture, monkeypatch):
    def missing(url):
        fixture.calls.append(url)
        raise HTTPError(url, 404, "Not Found", {}, None)
    monkeypatch.setattr(updates, "_open", missing)
    status = fixture.manager.status()
    assert status["phase"] == "unpublished" and not status["message"] and not status["version"]
    fixture.manager.status()
    fixture.create().status()
    assert fixture.calls == [updates.LATEST]
    fixture.manager.check()
    assert len(fixture.calls) == 2


@pytest.mark.parametrize("tag", ["v2.0.9", "v2.0.8", "v1.99.99"])
def test_equal_or_older_releases_never_download(fixture, tag):
    fixture.latest["tag_name"] = tag
    assert fixture.manager.status()["phase"] == "latest"
    assert fixture.calls == [updates.LATEST]


@pytest.mark.parametrize("change", [{"draft": True}, {"prerelease": True}, {"tag_name": "v2.0.10-preview"}, {"assets": []}])
def test_bad_release_cannot_offer_an_install(fixture, change):
    fixture.latest.update(change)
    assert fixture.manager.check()["phase"] == "error"
    assert not fixture.manager.launch_after_close()
    assert fixture.calls == [updates.LATEST]


def test_rejects_an_otherwise_signed_release_under_the_wrong_tag(fixture, signer):
    fixture.payloads[fixture.prefix + spec.MANIFEST] = signer(version="2.0.11")
    assert fixture.manager.status()["phase"] == "error"
    assert not fixture.manager.candidate


def test_prefers_small_patch_and_restores_verified_cached_installer(fixture):
    manager = fixture.manager
    state = manager.status()
    assert state["version"] == "2.0.10" and state["phase"] == "ready"
    assert state["received"] == state["size"] == len(PATCH)
    assert fixture.calls == [updates.LATEST, fixture.prefix + spec.MANIFEST, fixture.prefix + "Clipzzz.Update.2.0.10.exe"]
    assert manager._verified_path().read_bytes() == PATCH
    assert fixture.create().status()["phase"] == "ready"
    assert len(fixture.calls) == 3
    assert manager.launch_after_close() is False


def test_large_setup_needs_a_click_and_never_uses_api_supplied_urls(fixture, monkeypatch):
    manager = fixture.manager
    manager.base = "2.0.7"
    monkeypatch.setattr(updates, "AUTO_LIMIT", 10)
    assert manager.status()["phase"] == "available"
    assert len(fixture.calls) == 2
    assert manager.download()["phase"] == "ready"
    assert fixture.calls[-1] == fixture.prefix + "Clipzzz.Setup.exe"


def test_preference_persists_and_disables_automatic_network_traffic(fixture):
    manager = fixture.manager
    assert not manager.preferences(False)["automatic"]
    assert not manager.preferences("yes")["automatic"]
    other = fixture.create()
    assert other.status()["phase"] == "idle"
    assert fixture.calls == []
    assert other.check()["phase"] == "available"
    assert len(fixture.calls) == 2


@pytest.mark.parametrize("contents", [b"x", b"x" * len(PATCH), PATCH + b"x"])
def test_partial_oversized_and_wrong_bytes_are_not_installed(fixture, contents):
    fixture.payloads[fixture.prefix + "Clipzzz.Update.2.0.10.exe"] = contents
    manager = fixture.manager
    assert manager.status()["phase"] == "error"
    assert manager.candidate is None and not manager.pending
    assert not list(manager.folder.glob("*.exe*"))


def test_never_interrupts_active_work_or_a_rejected_restart(fixture, monkeypatch):
    manager = fixture.manager
    window = Mock()
    manager.status()
    monkeypatch.setattr(updates, "_idle", lambda *_: False)
    result = manager.request_install(window)
    assert result["phase"] == "ready" and "Finish active jobs" in result["message"]
    window.create_confirmation_dialog.assert_not_called()
    monkeypatch.setattr(updates, "_idle", lambda *_: True)
    window.create_confirmation_dialog.return_value = False
    assert manager.request_install(window)["phase"] == "ready"
    window.create_confirmation_dialog.return_value = True
    (fixture.root / "Clipzzz.pyw").write_text("changed by local fix")
    assert "Back up local fixes" in manager.request_install(window)["message"]
    window.destroy.assert_not_called()
    assert not manager.launch_after_close()


def test_install_is_bound_to_the_open_local_window_and_native_confirmation(fixture, monkeypatch):
    manager = fixture.manager
    window = Mock()
    window.create_confirmation_dialog.return_value = True
    api = DesktopApi(notifier=Mock(), base_url=URL)
    api._bind_window(window)
    api._updates = manager
    window.get_current_url.return_value = "https://unrelated.invalid/"
    assert api.update_status() == api.install_update() == {"enabled": False}
    assert not fixture.calls
    window.get_current_url.return_value = URL
    assert api.update_status()["phase"] == "ready"
    monkeypatch.setattr(updates, "_idle", lambda *_: True)
    launch = Mock()
    monkeypatch.setattr(updates.subprocess, "Popen", launch)
    assert api.install_update()["phase"] == "installing"
    window.create_confirmation_dialog.assert_called_once()
    window.destroy.assert_called_once_with()
    launch.assert_not_called()
    assert manager.launch_after_close() is True
    args = launch.call_args.args[0]
    assert args[0] == str(manager._verified_path()) and "/CLIPZZZUPDATE=1" in args
    assert "/NORESTART" in args and "/NOCLOSEAPPLICATIONS" in args and f"/DIR={fixture.root}" in args
    assert not manager.launch_after_close()
    launch.assert_called_once()
    assert not hasattr(api, "launch_after_close")


def test_rechecks_idle_and_integrity_at_handoff(fixture, monkeypatch):
    manager = fixture.manager
    manager.status()
    window = Mock()
    window.create_confirmation_dialog.return_value = True
    launch = Mock()
    monkeypatch.setattr(updates.subprocess, "Popen", launch)
    checks = iter([True, False, True, True])
    monkeypatch.setattr(updates, "_idle", lambda *_: next(checks))
    assert manager.request_install(window)["phase"] == "ready"
    assert not manager.launch_after_close()
    assert manager.request_install(window)["phase"] == "installing"
    manager._verified_path().write_bytes(b"x" * len(PATCH))
    with pytest.raises(spec.InvalidRelease):
        manager.launch_after_close()
    launch.assert_not_called()


def test_external_redirect_is_not_followed():
    guard = updates._GitHubOnly()
    for url in ("http://github.com/example", "https://unrelated.invalid/file", "file:///test"):
        with pytest.raises(spec.InvalidRelease):
            guard.redirect_request(None, None, 302, "redirect", {}, url)


def test_old_ready_update_checks_again_but_still_works_offline(fixture, monkeypatch):
    manager = fixture.manager
    assert manager.status()["phase"] == "ready"
    manager.checked = 0
    with monkeypatch.context() as patch:
        patch.setattr(updates, "_open", Mock(side_effect=OSError("offline")))
        assert manager.status()["phase"] == "ready"
    manager.checked = 0
    assert manager.status()["phase"] == "ready"
    assert fixture.calls.count(updates.LATEST) == 2
