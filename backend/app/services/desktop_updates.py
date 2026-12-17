"""Updates for the installed Windows desktop only. Not registered with FastAPI or MCP.

GitHub is a transport, not the authority. The embedded public key authenticates the
version, contents and size of each installer. No URL or path is supplied by the UI.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from urllib.error import HTTPError
from urllib.parse import quote, urlparse
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from ..project import GITHUB, REPOSITORY
from ..update_manifest import MANIFEST, MAX_MANIFEST, InvalidRelease, Package, Release, sha256, verify_manifest, version_tuple

LATEST = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"
CHECK_PERIOD = 24 * 60 * 60
AUTO_LIMIT = 64_000_000
API_LIMIT = 1024**2
IN_PROGRESS = {"checking", "verifying", "downloading", "installing"}
ALLOWED_HOSTS = {"api.github.com", "github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com"}
CACHE_NAME = re.compile(r"Clipzzz-[0-9]+\.[0-9]+\.[0-9]+-[0-9a-f]{64}\.exe(?:\.part)?")


class _GitHubOnly(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urlparse(newurl)
        if target.scheme != "https" or target.netloc.lower() not in ALLOWED_HOSTS:
            raise InvalidRelease("Unexpected download location.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _open(url: str):
    headers = {"User-Agent": "Clipzzz-Updater", "Accept": "application/vnd.github+json" if url == LATEST
               else "application/octet-stream"}
    return build_opener(_GitHubOnly()).open(Request(url, headers=headers), timeout=25)


def _read(url: str, limit: int) -> bytes:
    with _open(url) as stream:
        data = stream.read(limit + 1)
    if not data or len(data) > limit:
        raise InvalidRelease("Unexpected response size.")
    return data


def _asset_url(version: str, name: str) -> str:
    # Both parameters are validated locally. Don't follow arbitrary API-provided URLs.
    return f"{GITHUB}/releases/download/v{version}/{quote(name, safe='.-')}"


def _names(package: Package, version: str) -> set[str]:
    # GitHub can replace spaces on upload.
    return {package.filename(version).replace(" ", sep) for sep in (" ", ".", "-")}


@dataclass(frozen=True)
class Candidate:
    document: bytes
    release: Release
    package: Package
    name: str

    @property
    def url(self) -> str:
        return _asset_url(self.release.version, self.name)

    @property
    def filename(self) -> str:
        return f"Clipzzz-{self.release.version}-{self.package.digest}.exe"


def _select(document: bytes, current: str, base: str, names: set[str]) -> Candidate:
    release = verify_manifest(document)
    if version_tuple(release.version) <= version_tuple(current):
        raise InvalidRelease("Update must be newer than the current installation.")
    patch = release.update
    if patch and patch.previous == current == base and patch.size < release.setup.size:
        choices = (patch, release.setup)
    else:
        choices = (release.setup,)
    for package in choices:
        matches = _names(package, release.version) & names
        if len(matches) == 1:
            return Candidate(document, release, package, matches.pop())
    raise InvalidRelease("No matching installer.")


def _latest(current: str, base: str) -> tuple[str, Candidate | None]:
    try:
        response = _read(LATEST, API_LIMIT)
    except HTTPError as exc:
        if exc.code == 404:
            exc.close()
            return "unpublished", None
        raise
    data = json.loads(response)
    if not isinstance(data, dict) or data.get("draft") is not False or data.get("prerelease") is not False:
        raise InvalidRelease("Not a stable release.")
    tag = data.get("tag_name")
    if not isinstance(tag, str) or not tag.startswith("v"):
        raise InvalidRelease("Unexpected release tag.")
    if version_tuple(tag[1:]) <= version_tuple(current):
        return "latest", None
    assets = data.get("assets")
    if not isinstance(assets, list):
        raise InvalidRelease("Missing assets.")
    names = {asset["name"] for asset in assets if isinstance(asset, dict)
             and isinstance(asset.get("name"), str) and asset.get("state") == "uploaded"}
    if MANIFEST not in names:
        raise InvalidRelease("Missing signed manifest.")
    document = _read(_asset_url(tag[1:], MANIFEST), MAX_MANIFEST)
    candidate = _select(document, current, base, names)
    if candidate.release.version != tag[1:]:
        raise InvalidRelease("Release tag mismatch.")
    return "available", candidate


def _write(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False, encoding="utf-8") as file:
        json.dump(payload, file)
    Path(file.name).replace(path)


def _read_local(path: Path) -> dict:
    try:
        if path.stat().st_size < MAX_MANIFEST * 4:
            record = json.loads(path.read_text(encoding="utf-8-sig"))
            if isinstance(record, dict):
                return record
    except (OSError, ValueError, RecursionError):
        pass
    return {}


def _transfer(candidate: Candidate, destination: Path, progress) -> None:
    if shutil.disk_usage(destination.parent).free < candidate.package.size + 64 * 1024**2:
        raise OSError("Not enough free space.")
    received, digest = 0, hashlib.sha256()
    partial = destination.with_suffix(".exe.part")
    try:
        partial.unlink(missing_ok=True)
        with _open(candidate.url) as response, partial.open("xb") as stream:
            while block := response.read(512 * 1024):
                received += len(block)
                if received > candidate.package.size:
                    raise InvalidRelease("Oversized installer.")
                digest.update(block)
                stream.write(block)
                progress(received)
        if received != candidate.package.size or digest.hexdigest() != candidate.package.digest:
            raise InvalidRelease("Installer did not match the signed manifest.")
        partial.replace(destination)
    finally:
        partial.unlink(missing_ok=True)


def _runtime_ok(root: Path, runtime: Path, url: str) -> bool:
    try:
        parsed = urlparse(url)
        record = _read_local(runtime / "runtime.json")
        return bool(parsed.scheme == "http" and parsed.hostname == "127.0.0.1" and parsed.port
                    and parsed.netloc == f"127.0.0.1:{parsed.port}" and parsed.port == record["port"]
                    and int(record["pid"]) > 0 and Path(record["root"]).resolve() == root.resolve())
    except (OSError, KeyError, ValueError, TypeError):
        return False


def _idle(root: Path, runtime: Path, url: str) -> bool:
    if not _runtime_ok(root, runtime, url):
        return False
    port = urlparse(url).port
    try:
        local = build_opener(ProxyHandler({}), _NoRedirect())
        with local.open(f"http://127.0.0.1:{port}/api/desktop/restart-readiness", timeout=5) as response:
            result = json.loads(response.read(8192))
            return isinstance(result, dict) and result.get("safe") is True
    except Exception:
        return False


def _unmodified(root: Path, version: str) -> bool:
    """Do not silently replace local AI fixes. User settings and libraries are not app files."""
    try:
        index = json.loads((root / "app-manifest.json").read_text("utf-8-sig"))
        if index["version"] != version or not index["files"]:
            return False
        for name, digest in index["files"].items():
            path = (root / name).resolve()
            if not path.is_relative_to(root) or not path.is_file() or sha256(path) != digest:
                return False
        return True
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return False


class DesktopUpdates:
    def __init__(self, root: Path, runtime: Path, url: str, current: str, base: str):
        self.root, self.runtime, self.url = root.resolve(), runtime, url
        self.current, self.base = current, base
        self.folder = runtime / "updates"
        self.settings = self.folder / "settings.json"
        self.cached = self.folder / "release.json"
        settings = _read_local(self.settings)
        self.automatic = settings.get("automatic") is not False
        checked = settings.get("checked")
        self.checked = checked if type(checked) is int and 0 < checked <= time.time() else 0
        self.lock = threading.RLock()
        self.candidate: Candidate | None = None
        self.phase, self.message, self.received = "idle", "", 0
        self.pending = False
        self._started = False

    @classmethod
    def installed(cls, root: Path, runtime: Path, url: str) -> DesktopUpdates | None:
        # No background traffic in development, in browser sessions, or on beta channels.
        if (sys.platform != "win32" or os.getenv("STANLEY_APP_ID") != "Clipzzz.Desktop"
                or os.getenv("STANLEY_CHANNEL", "").strip().lower() not in ("", "stable")
                or Path(sys.executable).resolve() != (root / "runtime/python/pythonw.exe").resolve()
                or not all((root / name).is_file() for name in ("Clipzzz.pyw", "app-manifest.json", "stop-clipzzz.ps1"))
                or not _runtime_ok(root, runtime, url)):
            return None
        info = _read_local(root / "version.json")
        try:
            version_tuple(info.get("version"))
            version_tuple(info.get("base"))
        except InvalidRelease:
            return None
        return cls(root, runtime, url, info["version"], info["base"])

    def _save(self) -> None:
        _write(self.settings, {"automatic": self.automatic, "checked": self.checked})

    def _state(self) -> dict:
        item = self.candidate
        return {"enabled": True, "current": self.current, "phase": self.phase, "message": self.message,
                "version": item.release.version if item else "", "notes": item.release.notes if item else "",
                "automatic": self.automatic, "received": self.received, "size": item.package.size if item else 0,
                "checked": self.checked}

    def _start(self, phase: str, work) -> dict:
        self.phase, self.message, self.received = phase, "", 0
        threading.Thread(target=self._run, args=(work,), name="clipzzz-update", daemon=True).start()
        return self._state()

    def _run(self, work) -> None:
        try:
            work()
        except Exception as exc:
            # Do not echo server data, asset URLs, local paths or credentials to the page/log.
            logging.info("Clipzzz update stopped: %s", type(exc).__name__)
            with self.lock:
                if isinstance(exc, (InvalidRelease, ValueError)):
                    self.message = "Clipzzz couldn’t verify this update. Nothing was installed. Check again later."
                    self.candidate = None
                elif self.phase == "downloading":
                    self.message = "Download stopped. Check your connection and free disk space, then try again."
                else:
                    self.message = "Couldn’t check GitHub. Check your connection and try again later."
                self.phase = "error"
                self.received = 0

    def status(self) -> dict:
        with self.lock:
            if not self._started:
                self._started = True
                return self._start("checking", self._restore)
            if (self.automatic and self.phase not in IN_PROGRESS
                    and time.time() - self.checked >= CHECK_PERIOD):
                return self._start("checking", self._scheduled_check)
            return self._state()

    def preferences(self, automatic: bool) -> dict:
        with self.lock:
            if type(automatic) is bool:
                last = self.automatic
                self.automatic = automatic
                try:
                    self._save()
                except OSError:
                    self.automatic = last
                    self.message = "Couldn’t save your update preference."
            return self._state()

    def check(self) -> dict:
        with self.lock:
            if self.phase in IN_PROGRESS:
                return self._state()
            self._started = True
            return self._start("checking", self._check)

    def download(self) -> dict:
        with self.lock:
            if self.phase in {"available", "error"} and self.candidate:
                return self._start("downloading", self._download)
            return self._state()

    def _restore(self) -> None:
        cached = _read_local(self.cached)
        item = None
        try:
            item = _select(cached["document"].encode("utf-8"), self.current, self.base, {cached["name"]})
        except (AttributeError, KeyError, ValueError, TypeError):
            pass
        # Only delete filenames that this updater itself derives from a signed asset hash.
        for path in self.folder.glob("Clipzzz-*.exe*"):
            if CACHE_NAME.fullmatch(path.name) and (not item or path.name != item.filename):
                try:
                    path.unlink()
                except OSError:
                    pass
        ready = item and item.package.matches(self.folder / item.filename)
        with self.lock:
            self.candidate = item
            if not self.automatic or time.time() - self.checked < CHECK_PERIOD:
                self.phase = "ready" if ready else "available" if item else "idle"
                self.received = item.package.size if ready else 0
                return
        self._scheduled_check()

    def _scheduled_check(self) -> None:
        # Keep a previously verified download usable offline. Invalid signatures
        # and withdrawn releases do not use this fallback.
        previous = self.candidate
        try:
            self._check()
        except OSError:
            if not previous or not previous.package.matches(self.folder / previous.filename):
                raise
            with self.lock:
                self.candidate, self.phase, self.received = previous, "ready", previous.package.size

    def _check(self) -> None:
        with self.lock:
            self.checked = int(time.time())
            self._save()
        phase, item = _latest(self.current, self.base)
        if item:
            _write(self.cached, {"document": item.document.decode("utf-8"), "name": item.name})
            ready = item.package.matches(self.folder / item.filename)
        else:
            self.cached.unlink(missing_ok=True)
            ready = False
        with self.lock:
            self.candidate = item
            if ready:
                self.phase, self.received = "ready", item.package.size
                return
            if not item or not self.automatic or item.package.size > AUTO_LIMIT:
                self.phase = phase
                return
            self.phase = "downloading"
        self._download()

    def _download(self) -> None:
        item = self.candidate
        if not item:
            raise InvalidRelease("Missing candidate.")

        def progress(received: int) -> None:
            with self.lock:
                self.received = received

        _transfer(item, self.folder / item.filename, progress)
        with self.lock:
            self.phase = "ready"

    def _verified_path(self) -> Path:
        item = self.candidate
        info = _read_local(self.root / "version.json")
        if not item or (info.get("version"), info.get("base")) != (self.current, self.base):
            raise InvalidRelease("Installation has changed.")
        verified = _select(item.document, self.current, self.base, {item.name})
        path = self.folder / verified.filename
        if verified != item or not verified.package.matches(path):
            raise InvalidRelease("Installer changed.")
        return path

    def request_install(self, window) -> dict:
        """Only the native confirmation can schedule an install; a normal close never applies it."""
        with self.lock:
            if self.phase != "ready" or not self.candidate:
                return self._state()
            self.phase, self.message = "verifying", ""
            version = self.candidate.release.version
        busy = "Finish active jobs, AI chats and recordings before restarting, then try again."
        try:
            self._verified_path()
            if not _idle(self.root, self.runtime, self.url):
                return self._defer(busy)
            if not _unmodified(self.root, self.current):
                return self._defer("Some app files have changed. Back up local fixes before using the full installer.")
            if not window.create_confirmation_dialog(
                    "Update Clipzzz", f"Install Clipzzz {version} and reopen the app? Save any other work first."):
                return self._defer("")
            if not _idle(self.root, self.runtime, self.url):
                return self._defer(busy)
            with self.lock:
                self.phase, self.pending = "installing", True
            window.destroy()
            with self.lock:
                return self._state()
        except (OSError, InvalidRelease):
            return self._defer("Update verification failed. Check for updates again.", invalid=True)
        except Exception:
            return self._defer("Couldn’t confirm the restart. Nothing was installed.")

    def _defer(self, message: str, *, invalid: bool = False) -> dict:
        with self.lock:
            self.pending, self.message = False, message
            self.phase = "error" if invalid else "ready"
            if invalid:
                self.candidate = None
            return self._state()

    def launch_after_close(self) -> bool:
        """Called by the native event loop after the window closes. Never exposed to JavaScript."""
        with self.lock:
            if not self.pending:
                return False
            self.pending = False
        path = self._verified_path()
        if not _idle(self.root, self.runtime, self.url):
            raise RuntimeError("Active work prevents an update.")
        # Show progress, do not reboot Windows or close unrelated applications.
        subprocess.Popen([str(path), "/SILENT", "/SP-", "/NORESTART", "/NOCLOSEAPPLICATIONS",
                          "/NORESTARTAPPLICATIONS", f"/DIR={self.root}", "/CLIPZZZUPDATE=1"],
                         cwd=str(self.folder), env={**os.environ, "STANLEY_RUNTIME_DIR": str(self.runtime)},
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
