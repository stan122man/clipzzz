"""Windows-native desktop shell for Clipzzz."""

from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
import logging
import json
import hashlib
import time
import subprocess
from pathlib import Path
import sys
from threading import Lock
import traceback
from urllib.parse import urlparse
import webbrowser

import webview


import os as _os

WINDOW_TITLE = "Clipzzz" + (
    " BETA" if _os.getenv("STANLEY_CHANNEL", "").strip().lower() == "beta" else ""
)
_BRANDING = Path(__file__).resolve().parent / "assets" / "branding"
# Clipzzz BETA gets the crab with an orange BETA band (scripts/make_beta_icon.py).
APP_ICON_PATH = _BRANDING / ("clipzzz-beta.ico" if WINDOW_TITLE.endswith(" BETA") else "stanley-clip-studio-crab.ico")
MUTEX_NAME = r"Local\Clipzzz.NativeWindow-"
ERROR_ALREADY_EXISTS = 183
SW_RESTORE = 9
NIM_ADD = 0x00000000
NIM_MODIFY = 0x00000001
NIM_DELETE = 0x00000002
NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004
NIF_INFO = 0x00000010
NIIF_INFO = 0x00000001
NIIF_WARNING = 0x00000002
NIIF_ERROR = 0x00000003
WM_APP = 0x8000


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("hWnd", wintypes.HWND),
        ("uID", wintypes.UINT),
        ("uFlags", wintypes.UINT),
        ("uCallbackMessage", wintypes.UINT),
        ("hIcon", wintypes.HICON),
        ("szTip", wintypes.WCHAR * 128),
        ("dwState", wintypes.DWORD),
        ("dwStateMask", wintypes.DWORD),
        ("szInfo", wintypes.WCHAR * 256),
        ("uTimeoutOrVersion", wintypes.UINT),
        ("szInfoTitle", wintypes.WCHAR * 64),
        ("dwInfoFlags", wintypes.DWORD),
        ("guidItem", GUID),
        ("hBalloonIcon", wintypes.HICON),
    ]


class WindowsBalloonNotifier:
    """Small in-process Windows notification-area bridge; installs nothing."""

    def __init__(self) -> None:
        self._window: webview.Window | None = None
        self._added = False
        self._icon = None
        self._lock = Lock()
        self._cached_hwnd: int | None = None

    def bind_window(self, window: webview.Window) -> None:
        self._window = window

    def _hwnd(self) -> int | None:
        # Reading .Handle on a disposed WinForms Form makes .NET try to
        # re-create it, which raises ObjectDisposedException — so every native
        # access is guarded and the last good handle is cached for teardown.
        try:
            native = self._window.native if self._window else None
            handle = getattr(native, "Handle", None)
            if handle is None:
                return self._cached_hwnd
            try:
                value = int(handle.ToInt64())
            except (AttributeError, TypeError, ValueError):
                value = int(handle)
            self._cached_hwnd = value
            return value
        except Exception:
            return self._cached_hwnd

    def available(self) -> bool:
        return sys.platform == "win32" and self._hwnd() is not None

    def _data(self, hwnd: int) -> NOTIFYICONDATAW:
        data = NOTIFYICONDATAW()
        data.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        data.hWnd = hwnd
        data.uID = 1
        return data

    def _ensure_icon(self, hwnd: int) -> bool:
        if self._added:
            return True
        shell32 = ctypes.windll.shell32
        kernel32 = ctypes.windll.kernel32
        kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        kernel32.GetModuleHandleW.restype = wintypes.HMODULE
        shell32.ExtractIconW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT]
        shell32.ExtractIconW.restype = wintypes.HICON
        shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
        shell32.Shell_NotifyIconW.restype = wintypes.BOOL
        self._icon = None
        if APP_ICON_PATH.is_file():
            user32 = ctypes.windll.user32
            user32.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT, ctypes.c_int, ctypes.c_int, wintypes.UINT]
            user32.LoadImageW.restype = wintypes.HICON
            # IMAGE_ICON=1, LR_LOADFROMFILE=0x0010, LR_DEFAULTSIZE=0x0040
            self._icon = user32.LoadImageW(None, str(APP_ICON_PATH), 1, 0, 0, 0x0010 | 0x0040)
        if not self._icon:
            icon_source = _os.getenv("CLIPZZZ_NATIVE_HOST") or sys.executable
            self._icon = shell32.ExtractIconW(kernel32.GetModuleHandleW(None), icon_source, 0)
        if not self._icon or ctypes.cast(self._icon, ctypes.c_void_p).value in {0, 1}:
            self._icon = None
            return False
        data = self._data(hwnd)
        data.uFlags = NIF_ICON | NIF_TIP | NIF_MESSAGE
        data.uCallbackMessage = WM_APP + 41
        data.hIcon = self._icon
        data.szTip = WINDOW_TITLE
        self._added = bool(shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(data)))
        if not self._added and self._icon:
            ctypes.windll.user32.DestroyIcon.argtypes = [wintypes.HICON]
            ctypes.windll.user32.DestroyIcon.restype = wintypes.BOOL
            ctypes.windll.user32.DestroyIcon(self._icon)
            self._icon = None
        return self._added

    def show(self, title: str, message: str, severity: str = "info") -> bool:
        hwnd = self._hwnd()
        if hwnd is None:
            return False
        with self._lock:
            if not self._ensure_icon(hwnd):
                return False
            data = self._data(hwnd)
            data.uFlags = NIF_INFO
            data.szInfoTitle = title[:63]
            data.szInfo = message[:255]
            data.dwInfoFlags = {"error": NIIF_ERROR, "warning": NIIF_WARNING}.get(severity, NIIF_INFO)
            return bool(ctypes.windll.shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(data)))

    def close(self) -> None:
        # Runs while the window is being torn down; it must never raise, or the
        # shell's exit path turns into a "could not open" error dialog that
        # greets the user on their next launch.
        try:
            hwnd = self._cached_hwnd if self._cached_hwnd is not None else self._hwnd()
            with self._lock:
                if self._added and hwnd is not None:
                    data = self._data(hwnd)
                    ctypes.windll.shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(data))
                if self._icon:
                    ctypes.windll.user32.DestroyIcon.argtypes = [wintypes.HICON]
                    ctypes.windll.user32.DestroyIcon.restype = wintypes.BOOL
                    ctypes.windll.user32.DestroyIcon(self._icon)
                self._added = False
                self._icon = None
        except Exception:
            logging.warning("Notifier teardown failed harmlessly:\n%s", traceback.format_exc())


class DesktopApi:
    """Minimal API exposed only to Clipzzz's validated local desktop page."""

    def __init__(self, notifier: WindowsBalloonNotifier | None = None, base_url: str = "") -> None:
        self.notifier = notifier or WindowsBalloonNotifier()
        self.base_url = base_url.rstrip("/")
        self._updates = None
        self._window = None

    def _bind_window(self, window: webview.Window) -> None:
        self.notifier.bind_window(window)
        self._window = window

    def _installed_updater(self):
        if self._updates is None or self._window is None:
            return None
        try:
            current = urlparse(self._window.get_current_url())
            expected = urlparse(self.base_url)
            if current.scheme == expected.scheme == "http" and current.netloc == expected.netloc and current.hostname == "127.0.0.1":
                return self._updates
        except Exception:
            pass
        return None

    def update_status(self) -> dict:
        updater = self._installed_updater()
        return updater.status() if updater else {"enabled": False}

    def check_for_updates(self) -> dict:
        updater = self._installed_updater()
        return updater.check() if updater else {"enabled": False}

    def update_preferences(self, automatic: bool) -> dict:
        updater = self._installed_updater()
        return updater.preferences(automatic) if updater else {"enabled": False}

    def download_update(self) -> dict:
        updater = self._installed_updater()
        return updater.download() if updater else {"enabled": False}

    def install_update(self) -> dict:
        updater = self._installed_updater()
        return updater.request_install(self._window) if updater else {"enabled": False}

    def notification_capabilities(self) -> dict[str, object]:
        return {"available": self.notifier.available(), "provider": "windows_notification_area", "local_only": True}

    def show_notification(self, title: str, message: str, severity: str = "info") -> dict[str, object]:
        clean_title = " ".join(str(title).split())[:63] or WINDOW_TITLE
        clean_message = " ".join(str(message).split())[:255]
        clean_severity = severity if severity in {"info", "success", "warning", "error"} else "info"
        shown = bool(clean_message) and self.notifier.show(clean_title, clean_message, clean_severity)
        return {"shown": shown, "provider": "windows_notification_area"}

    def open_folder(self, which: str) -> dict[str, object]:
        """Open one of Clipzzz's own folders in Explorer, in front of this window.

        The background server can open folders too, but Windows keeps a window
        that a background process opens behind the active one; this window was
        just clicked, so what it opens comes to the front. Only the folders the
        local server lists (episodes, clips) can be opened."""
        if which not in {"episodes", "clips"} or not self.base_url:
            return {"opened": False}
        import urllib.request
        with urllib.request.urlopen(f"{self.base_url}/api/setup/status", timeout=10) as response:
            folders = json.loads(response.read().decode("utf-8")).get("folders") or {}
        folder = folders.get(which)
        if not folder or not Path(folder).is_dir():
            return {"opened": False}
        _os.startfile(folder)  # noqa: S606 - Clipzzz's own episode/clip folder
        return {"opened": True}

    def open_support_file(self, path: str) -> dict[str, object]:
        """Open the AI helper launcher or show a saved problem report, in front of this window.

        Only files the local server confirms it wrote for that purpose can be opened."""
        if not self.base_url or not isinstance(path, str):
            return {"opened": False}
        import urllib.parse
        import urllib.request
        query = urllib.parse.urlencode({"path": path})
        with urllib.request.urlopen(f"{self.base_url}/api/support/can-open?{query}", timeout=10) as response:
            if not json.loads(response.read().decode("utf-8")).get("ok"):
                return {"opened": False}
        if "://" in path:
            _os.startfile(path)  # noqa: S606 - URI scheme explicitly approved by SupportService.allowed_to_open
            return {"opened": True}
        resolved = str(Path(path).resolve())
        if resolved.lower().endswith(".zip"):
            subprocess.Popen(["explorer.exe", f"/select,{resolved}"])
        else:
            _os.startfile(resolved)  # noqa: S606 - a launcher the local server just wrote
        return {"opened": True}


def window_mutex_name(runtime_path: Path) -> str:
    return MUTEX_NAME + hashlib.sha256(str(runtime_path.resolve()).lower().encode("utf-8")).hexdigest()


def activate_existing_window(process_id: int) -> bool:
    """Bring the existing Clipzzz desktop window to the front."""

    user32 = ctypes.windll.user32
    callback_type = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows.argtypes = [callback_type, wintypes.LPARAM]
    user32.EnumWindows.restype = wintypes.BOOL
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.ShowWindow.restype = wintypes.BOOL
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.SetForegroundWindow.restype = wintypes.BOOL
    found = False

    def visit_window(hwnd: int, _lparam: int) -> bool:
        nonlocal found
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value != process_id:
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if not length:
            return True
        title = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, title, length + 1)
        if title.value == WINDOW_TITLE:
            found = True
            user32.ShowWindow(hwnd, SW_RESTORE)
            user32.SetForegroundWindow(hwnd)
            return False
        return True

    user32.EnumWindows(callback_type(visit_window), 0)
    return found


class NativeWindowLease:
    """Release single-window ownership at actual close, before slow teardown."""

    def __init__(self, runtime_path: Path):
        self.runtime_path = runtime_path
        self.handle = None
        self.lock = Lock()
        self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        # ctypes defaults to 32-bit ints; HANDLE is pointer-sized on Windows.
        self.kernel.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
        self.kernel.CreateMutexW.restype = wintypes.HANDLE
        self.kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        self.kernel.CloseHandle.restype = wintypes.BOOL

    def acquire(self) -> bool:
        self.runtime_path.mkdir(parents=True, exist_ok=True)
        state = self.runtime_path / "native-window.json"
        deadline = time.monotonic() + 8
        while True:
            ctypes.set_last_error(0)
            handle = self.kernel.CreateMutexW(None, False, window_mutex_name(self.runtime_path))
            last_err = ctypes.get_last_error()
            if not handle:
                raise ctypes.WinError(last_err)
            if last_err != ERROR_ALREADY_EXISTS:
                self.handle = handle
                try:
                    state.write_text(json.dumps({"pid": _os.getpid()}), encoding="utf-8")
                except Exception:
                    self.close()
                    raise
                return True
            self.kernel.CloseHandle(handle)
            try:
                if activate_existing_window(int(json.loads(state.read_text(encoding="utf-8"))["pid"])):
                    return False
            except (OSError, ValueError, KeyError):
                pass
            if time.monotonic() >= deadline:
                raise RuntimeError("Clipzzz's window is still closing. Please try again in a few seconds.")
            time.sleep(.1)

    def close(self):
        with self.lock:
            if self.handle is not None:
                self.kernel.CloseHandle(self.handle)
                self.handle = None


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=WINDOW_TITLE)
    parser.add_argument("--url", required=True)
    parser.add_argument("--storage-path", required=True)
    parser.add_argument("--runtime-path")
    return parser.parse_args()


def validate_local_url(url: str) -> None:
    parsed = urlparse(url)
    if parsed.scheme != "http" or parsed.hostname != "127.0.0.1":
        raise ValueError("The Clipzzz desktop shell only accepts a local 127.0.0.1 URL.")


def configure_logging(storage_path: Path) -> None:
    log_path = storage_path / "logs" / "native-app.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        filename=log_path,
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )


def webview_start_options(storage_path: Path) -> dict[str, object]:
    """Use the same cat artwork as the desktop shortcut for the native window."""

    return {
        "gui": "edgechromium",
        "debug": False,
        "private_mode": False,
        "storage_path": str(storage_path / "webview"),
        "icon": str(APP_ICON_PATH),
    }


def show_error(message: str) -> None:
    ctypes.windll.user32.MessageBoxW(None, message, WINDOW_TITLE, 0x10)


def has_webview2_runtime() -> bool:
    """Return True when Microsoft Edge WebView2 Runtime is installed on Windows.

    pywebview silently falls back to IE11 (mshtml) instead of raising when WebView2
    is absent; checking upfront ensures older Windows 10 PCs open in the default browser.
    """
    if sys.platform != "win32":
        return True
    try:
        import winreg

        guid = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
        keys = [
            (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{guid}"),
            (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\Microsoft\EdgeUpdate\Clients\{guid}"),
            (winreg.HKEY_CURRENT_USER, rf"Software\Microsoft\EdgeUpdate\Clients\{guid}"),
        ]
        for hive, subkey in keys:
            try:
                with winreg.OpenKey(hive, subkey) as handle:
                    pv, _ = winreg.QueryValueEx(handle, "pv")
                    if str(pv or "").strip() and str(pv).strip() != "0.0.0.0":
                        return True
            except OSError:
                continue
        return False
    except Exception:
        return True


def open_in_browser_fallback(url: str, exc: Exception) -> bool:
    """Fall back to the system browser when Edge WebView2 is missing (e.g. older Windows 10)."""
    validate_local_url(url)
    logging.warning("WebView2 native window unavailable (%s); opening %s in default browser.", exc, url)
    return bool(webbrowser.open(url, new=1))


def restart_server_after_close(url: str, storage_path: Path) -> None:
    """Run only after a real window close, never through the JS bridge.

    The helper owns PID validation and refuses to interrupt active work. A
    durable marker lets the next launch retry a deferred restart.
    """
    try:
        validate_local_url(url)
        root = Path(__file__).resolve().parent
        runtime = json.loads((storage_path / "runtime.json").read_text(encoding="utf-8-sig"))
        if _os.path.normcase(str(Path(runtime["root"]).resolve())) != _os.path.normcase(str(root)) or int(runtime["port"]) != urlparse(url).port:
            return  # Never restart another library or the separate test branch.
        (storage_path / "restart-requested").touch()
        try:
            owner = int(json.loads((storage_path / "native-window.json").read_text(encoding="utf-8"))["pid"])
        except (OSError, ValueError, KeyError, TypeError):
            owner = _os.getpid()
        if owner != _os.getpid():
            return  # Clipzzz was reopened meanwhile and uses this server. The marker covers the next launch.
        subprocess.Popen(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
             str(root / "restart-server.ps1"), "-RuntimeRoot", str(storage_path),
             "-ExpectedPid", str(runtime["pid"])],
            cwd=str(root), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except Exception:
        logging.warning("Server restart deferred until next launch:\n%s", traceback.format_exc())


def main() -> int:
    args = parse_args()
    validate_local_url(args.url)
    storage_path = Path(args.storage_path).resolve()
    runtime_path = Path(args.runtime_path or args.storage_path).resolve()
    configure_logging(storage_path)

    # The installer's shortcuts carry the same ID, so Windows shows this window's
    # notifications and taskbar button under that shortcut's name.
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
        _os.getenv("STANLEY_APP_ID", "Clipzzz.Source")
    )

    lease = NativeWindowLease(runtime_path)
    if not lease.acquire():
        return 0

    from backend.app.services.desktop_updates import DesktopUpdates

    desktop_api = DesktopApi(base_url=args.url)
    desktop_api._updates = DesktopUpdates.installed(Path(__file__).resolve().parent, runtime_path, args.url)
    try:
        window = webview.create_window(
            WINDOW_TITLE,
            args.url,
            width=1440,
            height=900,
            min_size=(1050, 700),
            resizable=True,
            maximized=True,
            background_color="#0e0b18",
            text_select=True,
            js_api=desktop_api,
        )
        desktop_api._bind_window(window)
        window_closed = False

        def closed():
            nonlocal window_closed
            window_closed = True
            # Let the next launch open straight away even if WebView2 hangs while
            # shutting down. A pending update keeps the lease until it has started.
            if not (desktop_api._updates and desktop_api._updates.pending):
                lease.close()

        window.events.closed += closed
        if not has_webview2_runtime():
            if open_in_browser_fallback(args.url, RuntimeError("Microsoft Edge WebView2 Runtime is not installed")):
                return 0
        try:
            webview.start(**webview_start_options(storage_path))
        except Exception as exc:
            if open_in_browser_fallback(args.url, exc):
                return 0
            raise
        if window_closed:
            try:
                updating = desktop_api._updates and desktop_api._updates.launch_after_close()
            except Exception:
                logging.warning("Update deferred. No installer was started.", exc_info=True)
                show_error("Clipzzz couldn’t start the update. Reopen Clipzzz and try again when all work is finished.")
                updating = False
            if not updating:
                restart_server_after_close(args.url, runtime_path)
        return 0
    finally:
        desktop_api.notifier.close()
        lease.close()


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception as exc:
        try:
            logging.error("Native shell failed:\n%s", traceback.format_exc())
        finally:
            show_error(f"Clipzzz could not open.\n\n{exc}")
        sys.exit(1)
