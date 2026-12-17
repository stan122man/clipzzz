"""Help for people using Clipzzz: problem reports and the AI fixer.

* A problem report bundles what the person wrote with an optional screenshot of the
  app, an optional 30-second recording of its window, the recent error logs,
  PC details, failed jobs and any files changed since install. Secrets are
  scrubbed. It is posted to the developer's Discord channel when this copy has
  a webhook (STANLEY_REPORT_WEBHOOK), otherwise saved as a zip on the Desktop.
* "Fix it with AI" writes a briefing (FIX-REQUEST.md) and a small launcher that
  opens the person's own AI helper (Claude Code or Codex) in the Clipzzz
  folder. Whatever it changes shows up in the next report's "changes" list.
"""
from __future__ import annotations

import difflib
import hashlib
import io
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import uuid
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional

from ..version_info import app_version
from ..config import AppConfig
from ..project import support_links
from . import claude_runner

RECORD_SECONDS = 30
RECORD_FPS = 8
DISCORD_LIMIT_BYTES = 9_500_000  # Discord's free upload limit is 10 MB per message
LOG_TAIL_LINES = 300
WINDOW_TITLES = ("Clipzzz", "Clipzzz BETA")
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
# (pattern, replacement): keep the key name, hide the value.
_SECRETS = [
    (re.compile(r"(?i)\bbearer\s+[^\s,;'\"]+"), "Bearer [hidden]"),
    (re.compile(r"(?i)\b(authorization|token|api[_-]?key|password|secret|cookie)\b(\s*[:=]\s*|\s+)[^\s,;'\"]+"), r"\1\2[hidden]"),
    (re.compile(r"\b(?:sk|rk|pk)-[A-Za-z0-9_-]{12,}\b"), "[hidden]"),
    (re.compile(r"\bAIza[0-9A-Za-z_-]{30,}\b"), "[hidden]"),
    (re.compile(r"\bxai-[A-Za-z0-9_-]{12,}\b"), "[hidden]"),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"), "[hidden]"),  # JWTs
    (re.compile(r"https://discord(?:app)?\.com/api/webhooks/\S+"), "[hidden]"),
]


# The desktop app "Fix it with AI" opens for each AI account: its link scheme, the name
# Windows shows, and where to get it (Microsoft Store pages). OpenAI's Codex app is the
# "ChatGPT" app on Windows and still answers codex:// links.
DESKTOP_APPS = {
    "claude": {"scheme": "claude", "name": "Claude", "get": "ms-windows-store://pdp/?productid=9P6K58THS811"},
    "codex": {"scheme": "codex", "name": "ChatGPT", "get": "ms-windows-store://pdp/?productid=9PLM9XGG6VKS"},
}


class SupportError(RuntimeError):
    pass


def desktop_app_name(scheme: str) -> Optional[str]:
    """The installed app Windows opens scheme:// links with (e.g. "Claude"), or None."""
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        shlwapi = ctypes.windll.shlwapi
        shlwapi.AssocQueryStringW.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR,
                                              wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
        shlwapi.AssocQueryStringW.restype = ctypes.c_long
        size = wintypes.DWORD(512)
        name = ctypes.create_unicode_buffer(512)
        # ASSOCF_IS_PROTOCOL, ASSOCSTR_FRIENDLYAPPNAME
        if shlwapi.AssocQueryStringW(0x1000, 4, scheme, None, name, ctypes.byref(size)) != 0:
            return None
        return name.value.strip() or None
    except (OSError, AttributeError, ValueError):
        return None


def scrub(text: str) -> str:
    for pattern, replacement in _SECRETS:
        text = pattern.sub(replacement, text)
    home = str(Path.home())
    if len(home) > 3:
        text = re.sub(re.escape(home), "~", text, flags=re.IGNORECASE)
        text = re.sub(re.escape(home.replace("\\", "/")), "~", text, flags=re.IGNORECASE)
    return text


def tail(path: Path, lines: int = LOG_TAIL_LINES) -> str:
    try:
        with path.open("rb") as stream:
            stream.seek(0, os.SEEK_END)
            size = stream.tell()
            stream.seek(max(0, size - 400_000))
            text = stream.read().decode("utf-8", errors="replace")
    except OSError:
        return ""
    return "\n".join(text.splitlines()[-lines:])


def desktop_dir() -> Path:
    """The Desktop the person actually sees (OneDrive often moves it away from C:/Users/<name>/Desktop)."""
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes

            class GUID(ctypes.Structure):
                _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8)]

            desktop = GUID(0xB4BFCC3A, 0xDB2C, 0x424C, (ctypes.c_ubyte * 8)(0xB0, 0x29, 0x7F, 0xE9, 0x9A, 0x87, 0xC6, 0x41))
            pointer = ctypes.c_wchar_p()
            if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(desktop), 0, None, ctypes.byref(pointer)) == 0:
                path = Path(pointer.value)
                ctypes.windll.ole32.CoTaskMemFree(pointer)
                if path.is_dir():
                    return path
        except (OSError, AttributeError, ValueError):
            pass
    return Path.home() / "Desktop"


Rect = tuple[int, int, int, int]  # left, top, right, bottom in screen pixels
_SW_RESTORE = 9
_PW_RENDERFULLCONTENT = 2  # draws WebView2's GPU content too, not just a black box


def _win32():
    """user32/gdi32/dwmapi with pointer-sized handle types (ctypes defaults to 32-bit ints)."""
    import ctypes
    from ctypes import wintypes

    user32, gdi32, dwmapi = ctypes.windll.user32, ctypes.windll.gdi32, ctypes.windll.dwmapi
    try:
        user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))  # real pixels, matching screen capture
    except (AttributeError, OSError):
        pass
    HWND, HDC, HGDI = wintypes.HWND, wintypes.HDC, wintypes.HGDIOBJ
    user32.GetForegroundWindow.restype = HWND
    user32.GetWindowThreadProcessId.argtypes = [HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowTextLengthW.argtypes = [HWND]
    user32.GetWindowTextW.argtypes = [HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.IsWindowVisible.argtypes = [HWND]
    user32.IsIconic.argtypes = [HWND]
    user32.ShowWindow.argtypes = [HWND, ctypes.c_int]
    user32.SetForegroundWindow.argtypes = [HWND]
    user32.GetWindowRect.argtypes = [HWND, ctypes.POINTER(wintypes.RECT)]
    user32.GetWindowDC.argtypes, user32.GetWindowDC.restype = [HWND], HDC
    user32.ReleaseDC.argtypes = [HWND, HDC]
    user32.PrintWindow.argtypes = [HWND, HDC, wintypes.UINT]
    gdi32.CreateCompatibleDC.argtypes, gdi32.CreateCompatibleDC.restype = [HDC], HDC
    gdi32.CreateCompatibleBitmap.argtypes, gdi32.CreateCompatibleBitmap.restype = [HDC, ctypes.c_int, ctypes.c_int], wintypes.HBITMAP
    gdi32.SelectObject.argtypes, gdi32.SelectObject.restype = [HDC, HGDI], HGDI
    gdi32.GetDIBits.argtypes = [HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT, ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT]
    gdi32.DeleteObject.argtypes = [HGDI]
    gdi32.DeleteDC.argtypes = [HDC]
    dwmapi.DwmGetWindowAttribute.argtypes = [HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
    return ctypes, wintypes, user32, gdi32, dwmapi


def _window_rect(hwnd: int) -> tuple[Rect, Rect]:
    """(whole window, visible part). Windows 10/11 windows have invisible resize borders around them."""
    ctypes, wintypes, user32, _gdi32, dwmapi = _win32()
    whole, visible = wintypes.RECT(), wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(whole))
    if dwmapi.DwmGetWindowAttribute(hwnd, 9, ctypes.byref(visible), ctypes.sizeof(visible)) != 0:  # 9 = extended frame bounds
        visible = whole
    return ((whole.left, whole.top, whole.right, whole.bottom),
            (visible.left, visible.top, visible.right, visible.bottom))


def _find_window(owner_pid: Optional[int] = None, *, restore: bool = False) -> Optional[tuple[int, Rect]]:
    """This copy's Clipzzz window and the screen rectangle you can see.

    Never capture a different copy of Clipzzz, even if it has the same title.
    A minimised window only counts with restore=True, which brings it back.
    """
    if os.name != "nt" or not owner_pid:
        return None
    ctypes, wintypes, user32, _gdi32, _dwmapi = _win32()

    def title_of(hwnd: int) -> str:
        length = user32.GetWindowTextLengthW(hwnd)
        buffer = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buffer, length + 1)
        return buffer.value

    def owner_of(hwnd: int) -> int:
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        return owner.value

    windows: list[int] = []  # front to back
    callback_type = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

    def visit(hwnd, _lparam):
        if hwnd and user32.IsWindowVisible(hwnd) and title_of(hwnd) in WINDOW_TITLES:
            windows.append(hwnd)
        return True

    user32.EnumWindows(callback_type(visit), 0)
    windows = [hwnd for hwnd in windows if owner_of(hwnd) == owner_pid]
    if not windows:
        return None
    foreground = user32.GetForegroundWindow()
    hwnd = sorted(windows, key=lambda h: (bool(user32.IsIconic(h)), h != foreground))[0]  # sorted() keeps front-to-back order
    if user32.IsIconic(hwnd):
        if not restore:
            return None
        user32.ShowWindow(hwnd, _SW_RESTORE)
        user32.SetForegroundWindow(hwnd)
        time.sleep(0.6)  # let it finish opening back up
    visible = _window_rect(hwnd)[1]
    if visible[2] - visible[0] < 50 or visible[3] - visible[1] < 50:
        return None
    return hwnd, visible


def _windows_name() -> str:
    """platform.platform() on Python 3.10 calls Windows 11 "Windows-10"; build 22000+ is 11."""
    name = platform.platform()
    build = sys.getwindowsversion().build if hasattr(sys, "getwindowsversion") else 0
    return name.replace("Windows-10", "Windows-11", 1) if build >= 22000 else name


def _is_in_front(hwnd: int) -> bool:
    if os.name != "nt":
        return False
    _ctypes, _wintypes, user32, _gdi32, _dwmapi = _win32()
    return user32.GetForegroundWindow() == hwnd


def _record_frames(hwnd: int, first: Any, size: tuple[int, int], process: subprocess.Popen,
                   stop: threading.Event, draw: Callable[[int], Any]) -> None:
    """Feed FFmpeg pictures of the window in real time until stopped or RECORD_SECONDS pass.

    If drawing falls behind (or the window is minimised), the last picture is repeated so
    the video keeps real time."""
    interval = 1 / RECORD_FPS
    started = time.monotonic()
    image, written = first, 0
    try:
        while not stop.is_set():
            elapsed = time.monotonic() - started
            if elapsed >= RECORD_SECONDS:
                break
            if image is not None:
                if image.size != size:
                    image = image.resize(size) if abs(image.width - size[0]) > 1 or abs(image.height - size[1]) > 1 \
                        else image.crop((0, 0, size[0], size[1]))
                frame = image.tobytes()
                due = min(int(elapsed / interval) + 1, RECORD_SECONDS * RECORD_FPS)
                while written < due:
                    process.stdin.write(frame)
                    written += 1
            stop.wait(max(0.0, started + written * interval - time.monotonic()))
            fresh = draw(hwnd)
            if fresh is not None:
                image = fresh
    except (OSError, ValueError):
        pass  # FFmpeg stopped early; whatever it saved is kept
    finally:
        try:
            process.stdin.close()
        except OSError:
            pass


def _draw_window(hwnd: int):
    """A picture of just this window, even if something else covers it (None if Windows can't draw it)."""
    from PIL import Image

    ctypes, wintypes, user32, gdi32, _dwmapi = _win32()
    if user32.IsIconic(hwnd):
        return None  # minimised: there's nothing to draw
    whole, visible = _window_rect(hwnd)
    width, height = whole[2] - whole[0], whole[3] - whole[1]
    if width <= 0 or height <= 0:
        return None

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                    ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                    ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG),
                    ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]

    window_dc = user32.GetWindowDC(hwnd)
    memory_dc = gdi32.CreateCompatibleDC(window_dc)
    bitmap = gdi32.CreateCompatibleBitmap(window_dc, width, height)
    previous = gdi32.SelectObject(memory_dc, bitmap)
    try:
        drawn = user32.PrintWindow(hwnd, memory_dc, _PW_RENDERFULLCONTENT)
        gdi32.SelectObject(memory_dc, previous)
        if not drawn:
            return None
        header = BITMAPINFOHEADER(biSize=ctypes.sizeof(BITMAPINFOHEADER), biWidth=width, biHeight=-height,
                                  biPlanes=1, biBitCount=32, biCompression=0)  # top-down 32-bit BGRX
        pixels = ctypes.create_string_buffer(width * height * 4)
        if not gdi32.GetDIBits(memory_dc, bitmap, 0, height, pixels, ctypes.byref(header), 0):
            return None
    finally:
        gdi32.DeleteObject(bitmap)
        gdi32.DeleteDC(memory_dc)
        user32.ReleaseDC(hwnd, window_dc)
    image = Image.frombuffer("RGB", (width, height), pixels, "raw", "BGRX", 0, 1)
    image = image.crop((visible[0] - whole[0], visible[1] - whole[1], visible[2] - whole[0], visible[3] - whole[1]))
    if max(high for _low, high in image.getextrema()) < 12:
        return None  # all black: this window can't be drawn off-screen
    return image


def _multipart(fields: dict[str, str], files: list[tuple[str, str, bytes, str]]) -> tuple[bytes, str]:
    boundary = "----clipzzz" + uuid.uuid4().hex
    body = io.BytesIO()
    for name, value in fields.items():
        body.write(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n".encode())
        body.write(value.encode("utf-8") + b"\r\n")
    for field, filename, data, content_type in files:
        body.write(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{field}\"; filename=\"{filename}\"\r\n"
                   f"Content-Type: {content_type}\r\n\r\n".encode())
        body.write(data + b"\r\n")
    body.write(f"--{boundary}--\r\n".encode())
    return body.getvalue(), f"multipart/form-data; boundary={boundary}"


class SupportService:
    def __init__(self, config: AppConfig, *, db: Any, repo_root: Path, setup: Any = None,
                 codex_binary: Callable[[], str] = lambda: "", runtime_dir: Optional[Path] = None) -> None:
        self.config = config
        self.db = db
        self.root = Path(repo_root)
        self.setup = setup
        self.codex_binary = codex_binary
        self.runtime_dir = runtime_dir
        self.work = config.data_dir / "support"
        self.webhook = os.environ.get("STANLEY_REPORT_WEBHOOK", "").strip()
        self.report_to = os.environ.get("STANLEY_REPORT_TO", "").strip() or "the developer"
        self._recording: Optional[subprocess.Popen] = None
        self._recording_path: Optional[Path] = None
        self._draft_captures: dict[str, Path] = {}
        self._fix_links: set[str] = set()  # app links this service made; only these may be opened
        self._recording_stop: Optional[threading.Event] = None
        self._recording_thread: Optional[threading.Thread] = None
        self._recording_started = 0.0
        self._lock = threading.Lock()

    # -- facts ---------------------------------------------------------------
    def installed_copy(self) -> bool:
        return (self.root / "runtime" / "python" / "python.exe").is_file()

    def app_version(self) -> str:
        try:
            return str(json.loads((self.root / "version.json").read_text(encoding="utf-8"))["version"])
        except (OSError, ValueError, KeyError):
            return app_version()

    def fix_agent(self) -> Optional[str]:
        claude = self.setup.claude_status() if self.setup else {"installed": bool(claude_runner.claude_binary()), "connected": False}
        if claude.get("installed") and claude.get("connected"):
            return "claude"
        if self.codex_binary() and self.setup and self.setup.chatgpt_connected():
            return "codex"
        if claude.get("installed"):
            return "claude"
        return "codex" if self.codex_binary() else None

    def fix_app(self, agent: Optional[str] = None) -> Optional[dict[str, Any]]:
        """The desktop app for the linked AI account, and whether it's installed."""
        agent = agent or self.fix_agent()
        spec = DESKTOP_APPS.get(agent or "")
        if spec is None:
            return None
        return {"name": spec["name"], "installed": desktop_app_name(spec["scheme"]) is not None, "get": spec["get"]}

    def recording_active(self) -> bool:
        process = self._recording
        return process is not None and process.poll() is None

    def info(self) -> dict[str, Any]:
        recording = self.recording_active()
        version = self.app_version()
        return {
            "report_to": self.report_to,
            "can_send": bool(self.webhook),
            "links": support_links(version),
            "installed": self.installed_copy(),
            "fix_agent": self.fix_agent() if self.installed_copy() else None,
            "fix_app": self.fix_app() if self.installed_copy() else None,
            "version": version,
            "recording": {"active": recording, "seconds_left": max(0, int(RECORD_SECONDS - (time.time() - self._recording_started))) if recording else 0},
            "folders": {"support": str(self.work), "desktop": str(desktop_dir())},
        }

    # -- screenshot and recording ----------------------------------------------
    def _window_owner(self) -> Optional[int]:
        """Process id of this copy's desktop window (native_app.py writes native-window.json)."""
        folders = [self.runtime_dir, os.environ.get("STANLEY_RUNTIME_DIR"),
                   Path(os.environ.get("LOCALAPPDATA", "")) / "Clipzzz" / "source-desktop" if os.environ.get("LOCALAPPDATA") else None]
        # A missing window in the explicit runtime must not fall back to another library.
        folder = next((item for item in folders if item), None)
        if folder:
            try:
                return int(json.loads((Path(folder) / "native-window.json").read_text(encoding="utf-8"))["pid"])
            except (OSError, ValueError, KeyError, TypeError):
                pass
        return None

    def capture_screenshot(self) -> dict[str, Any]:
        window = _find_window(self._window_owner())
        if not window:
            return {"id": None}
        snapshot_id = uuid.uuid4().hex[:12]
        path = self.work / "captures" / f"{snapshot_id}.png"
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            image = _draw_window(window[0])
            if image is None:
                if not _is_in_front(window[0]):
                    return {"id": None}  # a screen grab there would show whatever covers Clipzzz
                from PIL import ImageGrab

                image = ImageGrab.grab(bbox=window[1], all_screens=True)
            image.save(path)
        except (OSError, ValueError):
            return {"id": None}
        with self._lock:
            self._draft_captures[snapshot_id] = path
        return {"id": snapshot_id}

    def discard_capture(self, capture_id: str) -> dict[str, bool]:
        """Forget a temporary screenshot/recording made by this session, never a saved ZIP."""
        with self._lock:
            path = self._draft_captures.get(capture_id)
            if not path:
                return {"removed": False}
            try:
                path.unlink(missing_ok=True)
            except OSError:
                return {"removed": False}
            del self._draft_captures[capture_id]
            return {"removed": True}

    def capture_path(self, capture_id: str, suffix: str) -> Path:
        if not re.fullmatch(r"[0-9a-f]{12}", capture_id or ""):
            raise SupportError("Unknown capture.")
        path = self.work / "captures" / f"{capture_id}{suffix}"
        if not path.is_file():
            raise SupportError("That capture is gone. Take it again.")
        return path

    def start_recording(self, draw: Optional[Callable[[int], Any]] = None) -> dict[str, Any]:
        """Record only the Clipzzz window, drawn frame by frame: other apps never end up in it,
        even if they cover Clipzzz or the person switches to them while recording."""
        draw = draw or _draw_window
        with self._lock:
            if self._recording is not None and self._recording.poll() is None:
                return self.info()["recording"]
            window = _find_window(self._window_owner(), restore=True)
            if not window:
                raise SupportError("Couldn't find the Clipzzz window to record. Open it, then try again.")
            hwnd = window[0]
            first = draw(hwnd)
            if first is None:
                raise SupportError("Recording doesn't work on this computer. Describe the problem instead, and add the screenshot.")
            size = (first.width // 2 * 2, first.height // 2 * 2)  # the video encoder needs even sizes
            capture_id = uuid.uuid4().hex[:12]
            path = self.work / "captures" / f"{capture_id}.mp4"
            path.parent.mkdir(parents=True, exist_ok=True)
            command = [self.config.ffmpeg_path, "-hide_banner", "-loglevel", "error", "-y",
                       "-f", "rawvideo", "-pix_fmt", "rgb24", "-video_size", f"{size[0]}x{size[1]}",
                       "-framerate", str(RECORD_FPS), "-i", "-",
                       "-vf", "scale='min(1280,iw)':-2", "-c:v", "libx264", "-preset", "veryfast", "-crf", "32",
                       "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(path)]
            try:
                process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                           stderr=subprocess.DEVNULL, creationflags=_NO_WINDOW)
            except OSError as exc:
                raise SupportError(f"Recording couldn't start: {exc}") from exc
            stop = threading.Event()
            thread = threading.Thread(target=_record_frames, args=(hwnd, first, size, process, stop, draw),
                                      name="clipzzz-recording", daemon=True)
            self._recording, self._recording_path, self._recording_stop, self._recording_thread = process, path, stop, thread
            self._recording_started = time.time()
            thread.start()
            return {"active": True, "seconds_left": RECORD_SECONDS, "id": capture_id}

    def stop_recording(self) -> dict[str, Any]:
        with self._lock:
            process, path, stop, thread = self._recording, self._recording_path, self._recording_stop, self._recording_thread
            self._recording = self._recording_stop = self._recording_thread = None
            if process is None or path is None:
                raise SupportError("Nothing is being recorded.")
            if stop is not None:
                stop.set()
            if thread is not None:
                thread.join(timeout=10)  # closes FFmpeg's input, so it finishes the file
            try:
                process.wait(timeout=20)
            except subprocess.TimeoutExpired:
                process.kill()
            if not path.is_file() or path.stat().st_size < 1000:
                raise SupportError("The recording didn't save. Try again.")
            self._draft_captures[path.stem] = path
            return {"id": path.stem, "size": path.stat().st_size, "seconds": min(RECORD_SECONDS, int(time.time() - self._recording_started))}

    # -- what goes in a report ---------------------------------------------------
    def _log_files(self) -> list[Path]:
        roots = [self.runtime_dir] if self.runtime_dir else []
        env_runtime = os.environ.get("STANLEY_RUNTIME_DIR")
        if env_runtime:
            roots.append(Path(env_runtime))
        found: list[Path] = []
        for root in roots:
            logs = Path(root) / "logs"
            if logs.is_dir():
                errors = sorted(logs.glob("server-*.error.log"), key=lambda p: p.stat().st_mtime, reverse=True)[:2]
                found += errors + [p for p in (logs / "launcher-error.log", logs / "restart.log") if p.is_file()]
        storage = os.environ.get("STANLEY_DESKTOP_STORAGE_DIR")
        if storage and (Path(storage) / "logs" / "native-app.log").is_file():
            found.append(Path(storage) / "logs" / "native-app.log")
        return list(dict.fromkeys(found))

    def changed_files(self) -> tuple[list[dict[str, str]], str]:
        """Files that differ from what was installed (an AI fix, or damage). Text diffs come from the backup copies."""
        manifest_path = self.root / "app-manifest.json"
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))["files"]
        except (OSError, ValueError, KeyError):
            return [], ""
        changes = []
        diff_parts = []
        for rel, digest in manifest.items():
            # Earlier manifests may list settings. Never include local configuration in a report.
            if Path(rel).name.lower().startswith(".env"):
                continue
            path = self.root / rel
            if not path.is_file():
                changes.append({"path": rel, "change": "missing"})
                continue
            if path.stat().st_size > 2_000_000 or not rel.endswith((".py", ".ps1", ".pyw", ".md", ".json", ".txt", ".cmd")):
                continue
            if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
                changes.append({"path": rel, "change": "edited"})
                original = self.work / "originals" / rel
                if original.is_file():
                    diff_parts.append("".join(difflib.unified_diff(
                        original.read_text(encoding="utf-8", errors="replace").splitlines(True),
                        path.read_text(encoding="utf-8", errors="replace").splitlines(True), f"installed/{rel}", f"now/{rel}")))
        notes = self.root / "support" / "CHANGES.md"
        if notes.is_file():
            diff_parts.insert(0, "AI helper's notes (support/CHANGES.md):\n" + notes.read_text(encoding="utf-8", errors="replace") + "\n")
        return changes, scrub("\n".join(diff_parts))

    def diagnostics(self) -> dict[str, Any]:
        pc = self.setup.pc() if self.setup else {}
        claude = self.setup.claude_status() if self.setup else {}
        failed = []
        if self.db is not None:
            for row in self.db.query_all(
                    "SELECT kind, stage, error, updated_at FROM processing_jobs WHERE status='failed' ORDER BY updated_at DESC LIMIT 10"):
                failed.append({key: scrub(str(row.get(key) or ""))[:600] for key in ("kind", "stage", "error", "updated_at")})
        changes, _diff = self.changed_files()
        return {
            "app_version": self.app_version(),
            "installed_copy": self.installed_copy(),
            "channel": self.config.channel,
            "windows": _windows_name(),
            "python": sys.version.split()[0],
            "graphics_card": pc.get("nvidia_gpu"),
            "free_disk_gb": pc.get("free_gb"),
            "chatgpt_linked": self.setup.chatgpt_connected() if self.setup else None,
            "claude": {"installed": claude.get("installed"), "linked": claude.get("connected")},
            "folders": {
                "episodes": scrub(str(self.config.episode_library_dir)),
                "clips": scrub(str(self.config.output_dir)),
            },
            "failed_jobs": failed,
            "changed_files": changes,
        }

    # -- AI summary -----------------------------------------------------------
    def ai_summary(self, description: str, diagnostics_text: str) -> Optional[str]:
        prompt = ("You are helping the developer of Clipzzz, a desktop app that turns videos into short clips, "
                  "understand a user's problem report. In under 120 words of plain English: what probably went "
                  "wrong, the evidence from the logs, and what the developer should look at first. Don't invent facts.\n\n"
                  f"What the user wrote:\n{description}\n\nDiagnostics and logs:\n{diagnostics_text[-30000:]}")
        agent = self.fix_agent()
        try:
            if agent == "claude":
                command = [claude_runner.claude_binary(), "-p", "--model", "sonnet", "--output-format", "text"]
                result = subprocess.run(command, input=prompt, capture_output=True, text=True, encoding="utf-8",
                                        timeout=150, creationflags=_NO_WINDOW, cwd=str(self.work))
            elif agent == "codex":
                command = [self.codex_binary(), "exec", "--skip-git-repo-check", "-s", "read-only", "-C", str(self.work),
                           "Summarise the problem report below as instructed."]
                result = subprocess.run(command, input=prompt, capture_output=True, text=True, encoding="utf-8",
                                        timeout=150, creationflags=_NO_WINDOW)
            else:
                return None
        except (OSError, subprocess.SubprocessError):
            return None
        text = (result.stdout or "").strip()
        return scrub(text[-2500:]) if result.returncode == 0 and text else None

    # -- reports --------------------------------------------------------------
    def create_report(self, description: str, *, screenshot_id: Optional[str] = None, recording_id: Optional[str] = None,
                      ai: bool = False, sender: Optional[Callable[[dict[str, str], list], None]] = None) -> dict[str, Any]:
        description = scrub(" ".join(str(description or "").split())[:4000]) or "(no description)"
        self.work.mkdir(parents=True, exist_ok=True)
        diag = self.diagnostics()
        changes, diff_text = self.changed_files()
        logs = {path.name: scrub(tail(path)) for path in self._log_files()}
        diag_text = json.dumps(diag, indent=1) + "\n\n" + "\n\n".join(f"== {name}\n{text}" for name, text in logs.items())
        summary = self.ai_summary(description, diag_text) if ai else None
        stamp = datetime.now().strftime("%Y-%m-%d %H%M")
        report_md = "\n".join([
            f"# Clipzzz problem report ({stamp})", "", "## What happened", description, "",
            *(["## AI's first look", summary, ""] if summary else []),
            "## Details", "```json", scrub(json.dumps(diag, indent=1)), "```", "",
        ])
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("report.md", report_md)
            for name, text in logs.items():
                archive.writestr(f"logs/{name}.txt", text)
            if diff_text:
                archive.writestr("changes.diff", diff_text)
            for capture_id, suffix, name in ((screenshot_id, ".png", "screenshot.png"), (recording_id, ".mp4", "recording.mp4")):
                if capture_id:
                    try:
                        archive.write(self.capture_path(capture_id, suffix), name)
                    except SupportError:
                        pass
        data = buffer.getvalue()
        local = self.work / "reports" / f"Clipzzz problem report {stamp}.zip"
        local.parent.mkdir(parents=True, exist_ok=True)
        local.write_bytes(data)

        if self.webhook:
            files = [("files[0]", "report.zip", data, "application/zip")]
            for capture_id, suffix, name, kind in ((screenshot_id, ".png", "screenshot.png", "image/png"),
                                                   (recording_id, ".mp4", "recording.mp4", "video/mp4")):
                if capture_id:
                    try:
                        blob = self.capture_path(capture_id, suffix).read_bytes()
                    except SupportError:
                        continue
                    if sum(len(item[2]) for item in files) + len(blob) <= DISCORD_LIMIT_BYTES:
                        files.append((f"files[{len(files)}]", name, blob, kind))
            content = f"**Clipzzz problem report** · v{diag['app_version']} · {stamp}\n> {description[:900]}"
            if summary:
                content += f"\n\n**AI's first look:** {summary[:800]}"
            if changes:
                content += f"\n\n{len(changes)} file(s) changed since install (see changes.diff)."
            try:
                (sender or self._send_discord)({"payload_json": json.dumps({"content": content[:1990], "username": "Clipzzz reports"})}, files)
                return {"sent": True, "to": self.report_to, "summary": summary, "path": str(local)}
            except Exception as exc:  # noqa: BLE001 - offline: fall back to a file they can send
                failure = str(exc)
        else:
            failure = None
        desktop = desktop_dir()
        target = (desktop if desktop.is_dir() else local.parent) / local.name
        if target != local:
            shutil.copy2(local, target)
        return {"sent": False, "to": self.report_to, "summary": summary, "path": str(target), "send_error": failure}

    def _send_discord(self, fields: dict[str, str], files: list) -> None:
        body, content_type = _multipart(fields, files)
        request = urllib.request.Request(self.webhook, data=body, method="POST",
                                         headers={"Content-Type": content_type, "User-Agent": "Clipzzz-report/1.0"})
        with urllib.request.urlopen(request, timeout=60) as response:
            if response.status >= 300:
                raise SupportError(f"Discord answered {response.status}")

    # -- fix it with AI ---------------------------------------------------------
    def prepare_fix(self, description: str) -> dict[str, Any]:
        if not self.installed_copy():
            raise SupportError("Fix it with AI is for installed copies of Clipzzz.")
        agent = self.fix_agent()
        if agent is None:
            raise SupportError("Link ChatGPT or Claude first (Settings → Run setup again).")
        description = " ".join(str(description or "").split())[:4000] or "Something isn't working. Please look for problems."
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        folder = self.root / "support" / f"fix-{stamp}"
        folder.mkdir(parents=True, exist_ok=True)
        for path in self._log_files():
            (folder / f"{path.name}.txt").write_text(scrub(tail(path)), encoding="utf-8")
        diag = self.diagnostics()
        self._keep_originals()
        rel = folder.relative_to(self.root)
        request = FIX_BRIEF.format(
            description=description, data_dir=self.config.data_dir, episodes=self.config.episode_library_dir,
            clips=self.config.output_dir, folder=rel, details=json.dumps(diag, indent=1), report_to=self.report_to)
        (folder / "FIX-REQUEST.md").write_text(request, encoding="utf-8")
        ask = f"Please read {rel}\\FIX-REQUEST.md and help me with it."
        # Their desktop app (Claude or ChatGPT): a new chat in the Clipzzz folder with the
        # message typed in, ready to send. The terminal launcher below is the fallback.
        app = self.fix_app(agent)
        link = None
        if app and app["installed"]:
            message = f"Clipzzz problem: {description} - {ask} Explain what you find before changing anything."
            if agent == "claude":
                link = "claude://code/new?" + urllib.parse.urlencode({"q": message, "folder": str(self.root)}, quote_via=urllib.parse.quote)
            else:
                link = "codex://threads/new?" + urllib.parse.urlencode({"path": str(self.root), "prompt": message}, quote_via=urllib.parse.quote)
            self._fix_links.add(link)
        if agent == "claude":
            command = f'"{claude_runner.claude_binary()}" --add-dir "{self.config.data_dir}" "{ask}"'
        else:
            command = f'"{self.codex_binary()}" -C "{self.root}" --add-dir "{self.config.data_dir}" "{ask}"'
        script = folder / "open-ai-helper.cmd"
        script.write_text(
            "@echo off\r\ntitle Clipzzz AI helper\r\n"
            f'cd /d "{self.root}"\r\n'
            "echo Opening your AI helper. It will explain what it finds and ask before changing anything.\r\n"
            f"{command}\r\n", encoding="utf-8")
        return {"agent": agent, "app": app["name"] if link else None, "link": link, "script": str(script), "folder": str(folder)}

    def _keep_originals(self) -> None:
        """Copies of the installed text files, so a later report can show exactly what a fix changed."""
        target = self.work / "originals"
        if target.is_dir():
            return
        try:
            manifest = json.loads((self.root / "app-manifest.json").read_text(encoding="utf-8"))["files"]
        except (OSError, ValueError, KeyError):
            return
        for rel in manifest:
            if Path(rel).name.lower().startswith(".env"):
                continue
            source = self.root / rel
            if rel.endswith((".py", ".ps1", ".pyw", ".md", ".json", ".txt", ".cmd")) and source.is_file() \
                    and source.stat().st_size <= 2_000_000 and not rel.startswith("runtime/"):
                destination = target / rel
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, destination)

    def allowed_to_open(self, path: str) -> bool:
        """Only what this service made (an app link, a fixer launcher, a saved report) or an app's
        Microsoft Store page may be opened by the desktop window."""
        if path in self._fix_links or any(path == app["get"] for app in DESKTOP_APPS.values()):
            return True
        if "://" in str(path):
            return False
        try:
            resolved = Path(path).resolve()
        except OSError:
            return False
        if not resolved.is_file():
            return False
        support_root = (self.root / "support").resolve()
        if resolved.suffix.lower() == ".cmd":
            # Only Clipzzz's own generated fixer launchers inside support/ may be executed.
            return resolved.is_relative_to(support_root) and resolved.name.lower() == "open-ai-helper.cmd"
        if resolved.suffix.lower() == ".zip":
            zip_roots = (support_root, self.work.resolve(), desktop_dir().resolve())
            return resolved.name.startswith("Clipzzz problem report") and any(
                resolved.is_relative_to(root) for root in zip_roots
            )
        return False

    def shutdown(self) -> None:
        """Stop any in-progress screen recording FFmpeg process cleanly on server exit."""
        with self._lock:
            proc = self._recording
            self._recording = None
        if proc is not None and proc.poll() is None:
            try:
                if proc.stdin:
                    proc.stdin.write(b"q\n")
                    proc.stdin.flush()
                proc.wait(timeout=3)
            except Exception:
                try:
                    proc.kill()
                    proc.wait(timeout=2)
                except Exception:
                    pass
        for capture_id in list(self._draft_captures):
            self.discard_capture(capture_id)


FIX_BRIEF = """# Clipzzz fix request

You are helping someone who is **not technical** fix a problem with Clipzzz, a Windows app that turns long
videos into short, captioned clips. This folder is the installed app.

## What they said
{description}

## How to help
1. Look first. Read the logs copied next to this file and the details below. Explain what you think is wrong
   in plain, friendly English before changing anything.
2. Ask before every change, and keep changes small.
3. After a fix, tell them how to check it (usually: close Clipzzz, then open it again from the Start menu).
4. Write a short note of what you changed and why in `support\\CHANGES.md`. It can be included for {report_to} with
   their next problem report so the fix can go into the next update.

## Rules
- Never delete, move or edit their videos or clips: `{episodes}` and `{clips}`.
- The library database is in `{data_dir}`. Copy it as a backup before any change to it.
- `backend\\` is the app's Python code and may be fixed. `frontend\\dist\\` is built output: don't edit it.
- To restart Clipzzz: close its window, run `powershell -ExecutionPolicy Bypass -File stop-clipzzz.ps1`,
  then open Clipzzz from the Start menu.
- Don't install software, change Windows settings, or ask for or show passwords and sign-in details.
- If it needs a real code change, say so and suggest using "Report a problem" to tell {report_to}.

## Details
Logs: copied into `{folder}`.

```json
{details}
```
"""
