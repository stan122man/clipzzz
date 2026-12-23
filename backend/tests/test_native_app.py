from __future__ import annotations

from pathlib import Path
from typing import Any
import json
import subprocess

import pytest

from native_app import APP_ICON_PATH, DesktopApi, WINDOW_TITLE, webview_start_options


class FakeNotifier:
    def __init__(self, available: bool = True) -> None:
        self.is_available = available
        self.calls: list[tuple[str, str, str]] = []
        self.window: Any = None

    def bind_window(self, window: Any) -> None:
        self.window = window

    def available(self) -> bool:
        return self.is_available

    def show(self, title: str, message: str, severity: str) -> bool:
        self.calls.append((title, message, severity))
        return True


def test_desktop_notification_bridge_reports_local_capability() -> None:
    notifier = FakeNotifier()
    api = DesktopApi(notifier)  # type: ignore[arg-type]

    assert api.notification_capabilities() == {
        "available": True,
        "provider": "windows_notification_area",
        "local_only": True,
    }


def test_desktop_notification_bridge_validates_and_limits_page_input() -> None:
    notifier = FakeNotifier()
    api = DesktopApi(notifier)  # type: ignore[arg-type]

    result = api.show_notification("  A\n title  ", "  Work\t is   complete  ", "unexpected")

    assert result["shown"] is True
    assert notifier.calls == [("A title", "Work is complete", "info")]
    assert api.show_notification("", "   ", "error")["shown"] is False
    assert len(notifier.calls) == 1


def test_desktop_notification_bridge_uses_safe_fallback_title() -> None:
    notifier = FakeNotifier()
    api = DesktopApi(notifier)  # type: ignore[arg-type]

    api.show_notification("   ", "Ready", "success")

    assert notifier.calls == [(WINDOW_TITLE, "Ready", "success")]
    assert not hasattr(api, "bind_window")


def test_native_window_uses_the_crab_logo_icon(tmp_path: Path) -> None:
    options = webview_start_options(tmp_path)

    assert APP_ICON_PATH.name == "stanley-clip-studio-crab.ico"
    assert APP_ICON_PATH.is_file()
    assert options["icon"] == str(APP_ICON_PATH)
    assert options["storage_path"] == str(tmp_path / "webview")


def test_missing_webview2_falls_back_to_default_browser(monkeypatch: pytest.MonkeyPatch) -> None:
    import native_app

    opened: list[tuple[str, int]] = []
    monkeypatch.setattr(native_app.webbrowser, "open", lambda url, new=0: opened.append((url, new)) or True)
    assert native_app.open_in_browser_fallback("http://127.0.0.1:8765/", RuntimeError("WebView2 runtime missing")) is True
    assert opened == [("http://127.0.0.1:8765/", 1)]


def test_the_beta_window_gets_the_beta_crab_icon() -> None:
    import subprocess
    import sys

    root = Path(__file__).resolve().parents[2]
    probe = "import native_app; print(native_app.WINDOW_TITLE + '|' + native_app.APP_ICON_PATH.name)"
    env = {**__import__("os").environ, "STANLEY_CHANNEL": "beta"}
    done = subprocess.run([sys.executable, "-c", probe], cwd=root, env=env, capture_output=True, text=True, timeout=60)
    assert done.stdout.strip() == "Clipzzz BETA|clipzzz-beta.ico", done.stderr
    assert (root / "assets" / "branding" / "clipzzz-beta.ico").is_file()


def test_notifier_teardown_survives_a_disposed_window() -> None:
    """Closing the app must never raise from the notifier.

    WinForms raises ObjectDisposedException when .Handle is read on a disposed
    Form; that used to escape notifier.close() during shutdown and surface as a
    'Clipzzz could not open' dialog on the user's next launch.
    """

    from native_app import WindowsBalloonNotifier

    class DisposedHandle:
        def ToInt64(self) -> int:
            raise RuntimeError("Cannot access a disposed object. Object name: 'Form'.")

    class DisposedNative:
        @property
        def Handle(self) -> DisposedHandle:
            raise RuntimeError("Cannot access a disposed object. Object name: 'Form'.")

    class DisposedWindow:
        native = DisposedNative()

    notifier = WindowsBalloonNotifier()
    notifier.bind_window(DisposedWindow())  # type: ignore[arg-type]
    assert notifier._hwnd() is None
    notifier.close()  # must not raise

    # A handle cached while the window was alive is reused after disposal.
    class LiveHandle:
        def ToInt64(self) -> int:
            return 4242

    class LiveNative:
        Handle = LiveHandle()

    class LiveWindow:
        native = LiveNative()

    cached = WindowsBalloonNotifier()
    cached.bind_window(LiveWindow())  # type: ignore[arg-type]
    assert cached._hwnd() == 4242
    cached.bind_window(DisposedWindow())  # type: ignore[arg-type]
    assert cached._hwnd() == 4242
    cached.close()  # must not raise


def test_native_close_requests_a_hidden_restart_of_its_own_server(tmp_path, monkeypatch):
    import native_app
    root = Path(native_app.__file__).resolve().parent
    (tmp_path / "runtime.json").write_text(json.dumps({"root": str(root), "port": 51320, "pid": 42}))
    calls = []
    monkeypatch.setattr(native_app.subprocess, "Popen", lambda *args, **kwargs: calls.append((args, kwargs)))
    native_app.restart_server_after_close("http://127.0.0.1:51320", tmp_path)
    assert (tmp_path / "restart-requested").exists()
    assert calls[0][0][0][-2:] == ["-ExpectedPid", "42"]
    assert calls[0][1]["creationflags"] == subprocess.CREATE_NO_WINDOW


@pytest.mark.parametrize("root,port", [("C:/another-library", 51320), (str(Path(__file__).resolve().parents[2]), 9999)])
def test_native_close_does_not_touch_another_runtime(tmp_path, monkeypatch, root, port):
    import native_app
    (tmp_path / "runtime.json").write_text(json.dumps({"root": root, "port": port, "pid": 42}))
    monkeypatch.setattr(native_app.subprocess, "Popen", lambda *a, **k: pytest.fail("wrong server launched"))
    native_app.restart_server_after_close("http://127.0.0.1:51320", tmp_path)
    assert not (tmp_path / "restart-requested").exists()


def test_native_close_keeps_retry_marker_if_helper_cannot_start(tmp_path, monkeypatch):
    import native_app
    root = Path(native_app.__file__).resolve().parent
    (tmp_path / "runtime.json").write_text(json.dumps({"root": str(root), "port": 51320, "pid": 42}))
    def fail(*args, **kwargs):
        raise OSError("Cannot launch helper")
    monkeypatch.setattr(native_app.subprocess, "Popen", fail)
    native_app.restart_server_after_close("http://127.0.0.1:51320", tmp_path)
    assert (tmp_path / "restart-requested").exists()


def test_native_window_leases_are_scoped_and_release_before_process_exit(tmp_path, monkeypatch):
    import native_app
    monkeypatch.setattr(native_app, 'activate_existing_window', lambda pid: pid == native_app._os.getpid())
    first=native_app.NativeWindowLease(tmp_path/'main')
    duplicate=native_app.NativeWindowLease(tmp_path/'main')
    beta=native_app.NativeWindowLease(tmp_path/'beta')
    reopened=native_app.NativeWindowLease(tmp_path/'main')
    try:
        assert first.acquire() is True
        assert duplicate.acquire() is False
        assert beta.acquire() is True
        first.close();first.close()
        assert reopened.acquire() is True
        assert native_app.window_mutex_name(tmp_path/'main') != native_app.window_mutex_name(tmp_path/'beta')
        assert native_app.window_mutex_name(tmp_path/'main') != r'Local\StanleyClipStudio.NativeWindow'
    finally:
        first.close();duplicate.close();beta.close();reopened.close()


@pytest.mark.parametrize("update_pending", [False, True])
def test_closed_window_can_reopen_while_the_old_shell_is_still_shutting_down(tmp_path, monkeypatch, update_pending):
    import argparse
    from types import SimpleNamespace
    import native_app
    from backend.app.services.desktop_updates import DesktopUpdates

    class ClosedEvent:
        def __init__(self):
            self.handlers = []

        def __iadd__(self, handler):
            self.handlers.append(handler)
            return self

    closed = ClosedEvent()
    window = SimpleNamespace(events=SimpleNamespace(closed=closed), native=None)
    updates = SimpleNamespace(pending=update_pending, launch_after_close=lambda: update_pending)
    reopened = []

    def start(**_options):
        # The window is gone, but the webview loop has not returned yet.
        for handler in closed.handlers:
            handler()
        handle = native_app.ctypes.WinDLL("kernel32", use_last_error=True)
        handle.OpenMutexW.argtypes = [native_app.wintypes.DWORD, native_app.wintypes.BOOL, native_app.wintypes.LPCWSTR]
        handle.OpenMutexW.restype = native_app.wintypes.HANDLE
        handle.CloseHandle.argtypes = [native_app.wintypes.HANDLE]
        held = handle.OpenMutexW(0x00100000, False, native_app.window_mutex_name(tmp_path))
        if held:
            handle.CloseHandle(held)
        reopened.append(not held)

    monkeypatch.setattr(native_app, "parse_args", lambda: argparse.Namespace(
        url="http://127.0.0.1:51320", storage_path=str(tmp_path), runtime_path=str(tmp_path)))
    monkeypatch.setattr(native_app, "configure_logging", lambda _path: None)
    monkeypatch.setattr(native_app, "has_webview2_runtime", lambda: True)
    monkeypatch.setattr(native_app, "restart_server_after_close", lambda *_args: None)
    monkeypatch.setattr(native_app.webview, "create_window", lambda *_args, **_kwargs: window)
    monkeypatch.setattr(native_app.webview, "start", start)
    monkeypatch.setattr(DesktopUpdates, "installed", classmethod(lambda cls, *_args: updates))

    assert native_app.main() == 0
    assert reopened == [not update_pending]


@pytest.mark.parametrize("reopened", [False, True])
def test_a_slow_closing_window_never_restarts_the_server_under_a_reopened_one(tmp_path, monkeypatch, reopened):
    import os
    import native_app

    root = Path(native_app.__file__).resolve().parent
    (tmp_path / "runtime.json").write_text(json.dumps({"root": str(root), "port": 51320, "pid": 4242}))
    (tmp_path / "native-window.json").write_text(json.dumps({"pid": os.getpid() + reopened}))
    started = []
    monkeypatch.setattr(native_app.subprocess, "Popen", lambda args, **_options: started.append(args))

    native_app.restart_server_after_close("http://127.0.0.1:51320", tmp_path)
    assert bool(started) is not reopened
    assert (tmp_path / "restart-requested").exists()
