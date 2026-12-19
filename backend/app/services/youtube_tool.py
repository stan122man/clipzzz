"""Clipzzz's own copy of yt-dlp, kept current so YouTube changes fix themselves.

YouTube changes how its videos are served every few weeks; yt-dlp publishes a fix,
usually within hours (nightly) or days (stable). Rather than waiting for a Clipzzz
release, the app installs yt-dlp's official Windows build into its data folder and
replaces it when a newer one exists.

Trust rules:
- Files come only from the official GitHub releases of yt-dlp/yt-dlp,
  yt-dlp/yt-dlp-nightly-builds and denoland/deno, over HTTPS, following redirects
  only to GitHub's own download hosts.
- A download is installed only when its SHA-256 matches both the checksum file
  published in the same release and GitHub's own record of the asset.
- A new copy becomes current only after it runs and reports the expected version.
  The previous copy is kept, so a bad release never leaves Clipzzz without one.
"""
from __future__ import annotations

import hashlib
from http.client import HTTPException
import json
import logging
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import threading
import time
from typing import Callable, Optional
from urllib.parse import quote, urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener
import zipfile

from .media import sha256_file

logger = logging.getLogger(__name__)

STABLE = "yt-dlp/yt-dlp"
NIGHTLY = "yt-dlp/yt-dlp-nightly-builds"
DENO = "denoland/deno"
YTDLP_ASSET = "yt-dlp_win.zip"
YTDLP_SUMS = "SHA2-256SUMS"
DENO_ASSET = "deno-x86_64-pc-windows-msvc.zip"
ALLOWED_HOSTS = {"api.github.com", "github.com", "release-assets.githubusercontent.com",
                 "objects.githubusercontent.com"}
CHECK_PERIOD = 24 * 60 * 60     # routine check before an import
RETRY_PERIOD = 15 * 60          # after a failure, don't hit GitHub more often than this
MAX_ARCHIVE = 300 * 1024**2
MAX_TEXT = 1024**2
YTDLP_TAG = re.compile(r"\d{4}\.\d{1,2}\.\d{1,2}(?:\.\d{1,9})?")
DENO_TAG = re.compile(r"v\d{1,3}\.\d{1,3}\.\d{1,3}")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class ToolError(RuntimeError):
    """The downloader could not be installed or updated. Safe to log; never contains a video URL."""


class RepairError(ToolError):
    """A previously installed downloader failed its checks and could not be restored."""


# A bad release response or an interrupted archive download is a setup problem,
# not evidence about the availability of the user's video.
SETUP_ERRORS = (ToolError, OSError, ValueError, HTTPException, zipfile.BadZipFile)


def version_key(tag: str) -> tuple[int, ...]:
    return tuple(int(part) for part in re.findall(r"\d+", tag))


def _supported_runtime(name: str, version: str) -> bool:
    # https://github.com/yt-dlp/yt-dlp/wiki/EJS — an older system install must
    # not hide a working second choice or prevent the managed Deno fallback.
    pattern = r"deno (\d+\.\d+\.\d+)(?:\s|$)" if name == "deno" else r"v(\d+\.\d+\.\d+)$"
    found = re.match(pattern, version)
    minimum = (2, 3, 0) if name == "deno" else (22, 0, 0)
    return bool(found and version_key(found[1]) >= minimum)


class _GitHubOnly(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urlparse(newurl)
        if target.scheme != "https" or (target.hostname or "").lower() not in ALLOWED_HOSTS:
            raise ToolError("Unexpected download location.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open(url: str):
    target = urlparse(url)
    if target.scheme != "https" or (target.hostname or "").lower() not in ALLOWED_HOSTS:
        raise ToolError("Unexpected download location.")
    accept = "application/vnd.github+json" if target.hostname == "api.github.com" else "application/octet-stream"
    request = Request(url, headers={"User-Agent": "Clipzzz-YouTube-Tool", "Accept": accept})
    return build_opener(_GitHubOnly()).open(request, timeout=30)


def fetch_text(url: str, limit: int = MAX_TEXT) -> bytes:
    with _open(url) as stream:
        data = stream.read(limit + 1)
    if not data or len(data) > limit:
        raise ToolError("Unexpected response size.")
    return data


def fetch_file(url: str, destination: Path, limit: int = MAX_ARCHIVE) -> str:
    digest, size = hashlib.sha256(), 0
    with _open(url) as stream, open(destination, "wb") as out:
        while chunk := stream.read(1024 * 1024):
            size += len(chunk)
            if size > limit:
                raise ToolError("Download is larger than expected.")
            digest.update(chunk)
            out.write(chunk)
    if not size:
        raise ToolError("Empty download.")
    return digest.hexdigest()


def _release(repo: str, pattern: re.Pattern) -> tuple[str, dict[str, str]]:
    """The latest published release's tag and GitHub's sha256 record for each asset."""
    data = json.loads(fetch_text(f"https://api.github.com/repos/{repo}/releases/latest"))
    if not isinstance(data, dict) or not isinstance(data.get("assets", []), list):
        raise ToolError("Unexpected release information.")
    tag = str(data.get("tag_name") or "")
    if data.get("draft") or (data.get("prerelease") is True and repo != NIGHTLY) or not pattern.fullmatch(tag):
        raise ToolError("Unexpected release.")
    digests = {}
    for asset in data.get("assets") or []:
        if not isinstance(asset, dict):
            raise ToolError("Unexpected asset information.")
        value = str(asset.get("digest") or "")
        if value.startswith("sha256:") and re.fullmatch(r"[0-9a-f]{64}", value[7:]):
            digests[str(asset.get("name"))] = value[7:]
    return tag, digests


def _asset_url(repo: str, tag: str, name: str) -> str:
    # Built from validated parts only; never follow a URL taken from the API response.
    return f"https://github.com/{repo}/releases/download/{quote(tag, safe='.v')}/{quote(name, safe='._-')}"


def _expected_hash(sums: bytes, name: str) -> str:
    for line in sums.decode("utf-8", "replace").splitlines():
        parts = line.strip().split()
        if len(parts) == 2 and parts[1].lstrip("*") == name and re.fullmatch(r"[0-9a-fA-F]{64}", parts[0]):
            return parts[0].lower()
    raise ToolError("Release has no checksum for the download.")


def _deno_hash(text: bytes) -> str:
    found = re.findall(r"\b[0-9a-fA-F]{64}\b", text.decode("utf-8", "replace"))
    if len(found) != 1:
        raise ToolError("Unexpected checksum file.")
    return found[0].lower()


def _extract(archive: Path, folder: Path, only: Optional[str] = None) -> None:
    root = folder.resolve()
    with zipfile.ZipFile(archive) as bundle:
        for member in bundle.infolist():
            name = member.filename.replace("\\", "/")
            if only is not None and name != only:
                continue
            target = (folder / name).resolve()
            if root not in target.parents and target != root:
                raise ToolError("Archive contains an unsafe path.")
            if member.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with bundle.open(member) as source, open(target, "wb") as out:
                shutil.copyfileobj(source, out)


def _clean_env() -> dict[str, str]:
    keep = {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "PROGRAMFILES", "PATHEXT",
            "SYSTEMDRIVE", "LOCALAPPDATA", "USERPROFILE", "APPDATA", "LANG"}
    return {k: v for k, v in os.environ.items() if k.upper() in keep}


def _runs(executable: Path, expected: Callable[[str], bool]) -> bool:
    command = [str(executable)]
    if executable.name == "yt-dlp.exe":
        command.extend(["--ignore-config", "--no-plugin-dirs"])
    try:
        result = subprocess.run([*command, "--version"], capture_output=True, encoding="utf-8",
                                errors="replace", timeout=30,
                                env=_clean_env(), stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0 and expected(result.stdout.strip())


class YouTubeTool:
    """yt-dlp (and, when the PC has none, Deno) living in ``home``; one per library."""

    def __init__(self, home: Path) -> None:
        self.home = home
        self.state_file = home / "state.json"
        self._lock = threading.RLock()

    # ---- state -------------------------------------------------------------------
    def _state(self) -> dict:
        try:
            data = json.loads(self.state_file.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return {}
            for key in ("yt-dlp", "yt-dlp-previous", "deno"):
                if not isinstance(data.get(key), dict):
                    data.pop(key, None)
            for key in ("checked", "checked_after_failure"):
                if not isinstance(data.get(key), (int, float)):
                    data.pop(key, None)
            return data
        except (OSError, ValueError):
            return {}

    def _save(self, state: dict) -> None:
        self.home.mkdir(parents=True, exist_ok=True)
        temp = self.state_file.with_suffix(".tmp")
        temp.write_text(json.dumps(state, indent=2), encoding="utf-8")
        os.replace(temp, self.state_file)

    def _installed(self, state: dict, key: str) -> Optional[tuple[str, Path]]:
        version = str((state.get(key) or {}).get("version") or "")
        name = "deno" if key == "deno" else "yt-dlp"
        if not (DENO_TAG if name == "deno" else YTDLP_TAG).fullmatch(version):
            return None
        path = self.home / name / version / (name + ".exe")
        return (version, path) if path.is_file() and not path.is_symlink() else None

    def _verified(self, state: dict, key: str) -> Optional[tuple[str, Path]]:
        """Check the exe before running it, then probe the version and bundled dependencies.

        Existing installs from before exe hashes were saved still get the launch check.
        """
        try:
            found = self._installed(state, key)
            if not found:
                return None
            tag, exe = found
            digest = state[key].get("exe_sha256")
            if not exe.stat().st_size or (digest is not None and sha256_file(exe) != digest):
                return None
        except OSError:
            return None
        if key == "deno":
            return found if _runs(exe, lambda out: _supported_runtime("deno", out) and out.split()[1] == tag[1:]) else None
        return found if _runs(exe, lambda out: out == tag) else None

    def current(self) -> Optional[tuple[str, Path]]:
        with self._lock:
            return self._installed(self._state(), "yt-dlp")

    # ---- yt-dlp ------------------------------------------------------------------
    def ensure(self, report: Callable[[str], None] = lambda _stage: None, *,
               force_repair: bool = False) -> tuple[str, Path]:
        """Use a working copy. Repair is independent of update timing and version comparisons."""
        with self._lock:
            state = self._state()
            if not force_repair:
                found = self._verified(state, "yt-dlp")
                if found:
                    return found
            repairing = force_repair or "yt-dlp" in state or "yt-dlp-previous" in state
            report("Repairing the YouTube downloader" if repairing else "Setting up the YouTube downloader (one time)")
            try:
                # A known-good previous version can restore imports even if GitHub is offline.
                previous = self._verified(state, "yt-dlp-previous")
                if previous and previous[0] != state.get("yt-dlp", {}).get("version"):
                    state["yt-dlp"] = state.pop("yt-dlp-previous")
                    self._save(state)
                    return previous
                tag, digests = _release(STABLE, YTDLP_TAG)
                # Do not mistake a stale file for a successful same-version reinstall.
                if self._install_ytdlp(STABLE, tag, digests, keep_previous=False):
                    found = self.current()
                    if found and found[0] == tag:
                        return found
                raise ToolError("The YouTube downloader failed its self-test.")
            except SETUP_ERRORS as exc:
                if repairing:
                    raise RepairError("Could not restore the YouTube downloader.") from exc
                raise

    def refresh(self, *, failed: bool, report: Callable[[str], None] = lambda _stage: None) -> bool:
        """Install a newer yt-dlp if one exists. True when a different version is now current.

        Routine checks happen at most daily. After a failed download the check is
        immediate (at most every 15 minutes) and, when the stable release has nothing
        newer, falls back to yt-dlp's nightly build, which carries YouTube fixes first."""
        with self._lock:
            state = self._state()
            now = time.time()
            last = float(state.get("checked_after_failure" if failed else "checked") or 0)
            if now - last < (RETRY_PERIOD if failed else CHECK_PERIOD):
                return False
            state["checked_after_failure" if failed else "checked"] = now
            self._save(state)
            installed = self.current()
            current = installed[0] if installed else ""
            report("Checking for a newer YouTube downloader")
            channels = [STABLE, NIGHTLY] if failed else [STABLE]
            for repo in channels:
                tag, digests = _release(repo, YTDLP_TAG)
                if current and version_key(tag) <= version_key(current):
                    continue
                report("Updating the YouTube downloader")
                if self._install_ytdlp(repo, tag, digests):
                    logger.info("YouTube downloader updated: %s -> %s (%s)", current or "none", tag, repo)
                    return True
            return False

    def _install_ytdlp(self, repo: str, tag: str, digests: dict[str, str], *, keep_previous: bool = True) -> bool:
        target = self.home / "yt-dlp" / tag
        self.home.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".download-", dir=self.home) as temp:
            work = Path(temp)
            expected = _expected_hash(fetch_text(_asset_url(repo, tag, YTDLP_SUMS)), YTDLP_ASSET)
            if digests.get(YTDLP_ASSET) != expected:
                raise ToolError("Release checksum missing or inconsistent.")
            archive = work / YTDLP_ASSET
            if fetch_file(_asset_url(repo, tag, YTDLP_ASSET), archive) != expected:
                raise ToolError("Download did not match its published checksum.")
            unpacked = work / "unpacked"
            _extract(archive, unpacked)
            exe = unpacked / "yt-dlp.exe"
            if not exe.is_file() or not _runs(exe, lambda out: out == tag):
                logger.warning("YouTube downloader %s failed its self-test; keeping the current one.", tag)
                return False
            digest = sha256_file(exe)
            # A repair can replace the very same version. Stage the swap only after
            # verification, and restore the old directory if Windows refuses the rename.
            target.parent.mkdir(parents=True, exist_ok=True)
            old = work / "old"
            if target.exists():
                os.replace(target, old)
            try:
                os.replace(unpacked, target)
            except OSError:
                if old.exists():
                    os.replace(old, target)
                raise
        state = self._state()
        previous = state.get("yt-dlp")
        state["yt-dlp"] = {"version": tag, "channel": "nightly" if repo == NIGHTLY else "stable",
                           "installed": time.time(), "exe_sha256": digest}
        if not keep_previous:
            state.pop("yt-dlp-previous", None)
        elif previous and previous.get("version") != tag:
            state["yt-dlp-previous"] = previous
        self._save(state)
        self._prune(state)
        return True

    def _prune(self, state: dict) -> None:
        keep = {str((state.get(k) or {}).get("version") or "") for k in ("yt-dlp", "yt-dlp-previous")}
        folder = self.home / "yt-dlp"
        for child in folder.iterdir() if folder.is_dir() else []:
            if child.name not in keep and YTDLP_TAG.fullmatch(child.name):
                shutil.rmtree(child, ignore_errors=True)

    # ---- JavaScript engine -------------------------------------------------------
    def js_runtime(self, report: Callable[[str], None] = lambda _stage: None) -> tuple[str, str]:
        """A JavaScript engine for YouTube's challenges: one already on the PC, else Clipzzz's own Deno."""
        for name in ("deno", "node"):
            found = shutil.which(name)
            if found and _runs(Path(found), lambda out: _supported_runtime(name, out)):
                return name, found
        with self._lock:
            state = self._state()
            installed = self._verified(state, "deno")
            if installed:
                return "deno", str(installed[1])
            report("Repairing the YouTube downloader" if "deno" in state
                   else "Setting up the YouTube downloader (one time)")
            tag, digests = _release(DENO, DENO_TAG)
            expected = _deno_hash(fetch_text(_asset_url(DENO, tag, DENO_ASSET + ".sha256sum")))
            if digests.get(DENO_ASSET) != expected:
                raise ToolError("Release checksum missing or inconsistent.")
            target = self.home / "deno" / tag
            self.home.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix=".download-", dir=self.home) as temp:
                work = Path(temp)
                archive = work / DENO_ASSET
                if fetch_file(_asset_url(DENO, tag, DENO_ASSET), archive) != expected:
                    raise ToolError("Download did not match its published checksum.")
                _extract(archive, work / "unpacked", only="deno.exe")
                exe = work / "unpacked" / "deno.exe"
                if not _runs(exe, lambda out: _supported_runtime("deno", out) and out.split()[1] == tag[1:]):
                    raise ToolError("The JavaScript engine failed its self-test.")
                target.mkdir(parents=True, exist_ok=True)
                os.replace(exe, target / "deno.exe")
            state = self._state()
            state["deno"] = {"version": tag, "exe_sha256": sha256_file(target / "deno.exe")}
            self._save(state)
            return "deno", str(target / "deno.exe")
