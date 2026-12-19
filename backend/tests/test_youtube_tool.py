"""Offline tests for Clipzzz's self-updating YouTube downloader. No network, no real yt-dlp."""
from __future__ import annotations

import hashlib
import io
import json
import threading
import zipfile
from pathlib import Path

import pytest

from backend.app.services import link_imports as li
from backend.app.services import youtube_tool as yt
from backend.app.services.link_worker import LinkError

WATCH = "https://www.youtube.com/watch?v=A-bc_123Zxy"


def zipped(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as bundle:
        for name, data in files.items():
            bundle.writestr(name, data)
    return buffer.getvalue()


class FakeGitHub:
    """Serves releases for yt-dlp stable and nightly; records every request."""

    def __init__(self, monkeypatch, releases: dict[str, str], *, sums_hash=None, api_hash=None, works=True,
                 archive: bytes | None = None):
        self.releases, self.requests, self.works = releases, [], works
        self.archive = archive or zipped({"yt-dlp.exe": b"fake exe", "_internal/base_library.zip": b"lib"})
        real = hashlib.sha256(self.archive).hexdigest()
        self.sums_hash, self.api_hash = sums_hash or real, api_hash or real
        monkeypatch.setattr(yt, "fetch_text", self.fetch_text)
        monkeypatch.setattr(yt, "fetch_file", self.fetch_file)
        monkeypatch.setattr(yt, "_runs", lambda exe, expected: self.works and expected(self.version_of(exe)))
        self.installed_tags: list[str] = []

    def version_of(self, exe: Path) -> str:
        return self.installing if exe.parent.name == "unpacked" else exe.parent.name

    def fetch_text(self, url: str, limit: int = yt.MAX_TEXT) -> bytes:
        self.requests.append(url)
        if url.startswith("https://api.github.com/repos/"):
            repo = url.split("/repos/")[1].rsplit("/releases", 1)[0]
            if repo not in self.releases:
                raise yt.ToolError("offline")
            return json.dumps({"tag_name": self.releases[repo], "draft": False, "prerelease": False,
                               "assets": [{"name": yt.YTDLP_ASSET, "digest": "sha256:" + self.api_hash}]}).encode()
        assert url.endswith("/" + yt.YTDLP_SUMS)
        self.installing = url.split("/releases/download/")[1].split("/")[0]
        return f"{'0' * 64}  yt-dlp.exe\n{self.sums_hash}  {yt.YTDLP_ASSET}\n".encode()

    def fetch_file(self, url: str, destination: Path, limit: int = yt.MAX_ARCHIVE) -> str:
        self.requests.append(url)
        destination.write_bytes(self.archive)
        return hashlib.sha256(self.archive).hexdigest()


def test_first_use_installs_the_verified_stable_release(tmp_path, monkeypatch):
    github = FakeGitHub(monkeypatch, {yt.STABLE: "2026.12.12"})
    tool = yt.YouTubeTool(tmp_path)
    version, exe = tool.ensure()
    assert version == "2026.12.12" and exe == tmp_path / "yt-dlp" / "2026.12.12" / "yt-dlp.exe"
    assert (exe.parent / "_internal" / "base_library.zip").is_file()
    assert all(url.startswith(("https://api.github.com/repos/yt-dlp/yt-dlp/",
                               "https://github.com/yt-dlp/yt-dlp/releases/download/2026.12.12/"))
               for url in github.requests)
    assert tool.ensure()[0] == "2026.12.12" and len(github.requests) == 3  # no second download


@pytest.mark.parametrize("kind", ["sums", "api"])
def test_a_download_that_does_not_match_its_published_checksums_is_never_installed(tmp_path, monkeypatch, kind):
    FakeGitHub(monkeypatch, {yt.STABLE: "2026.12.12"}, **{f"{kind}_hash": "f" * 64})
    tool = yt.YouTubeTool(tmp_path)
    with pytest.raises(yt.ToolError):
        tool.ensure()
    assert tool.current() is None


def test_an_archive_cannot_write_outside_its_folder(tmp_path, monkeypatch):
    FakeGitHub(monkeypatch, {yt.STABLE: "2026.12.12"}, archive=zipped({"../escape.exe": b"x", "yt-dlp.exe": b"y"}))
    with pytest.raises(yt.ToolError, match="unsafe"):
        yt.YouTubeTool(tmp_path / "home").ensure()
    assert not (tmp_path / "escape.exe").exists()


def install(tmp_path, monkeypatch, version="2026.10.21"):
    FakeGitHub(monkeypatch, {yt.STABLE: version})
    tool = yt.YouTubeTool(tmp_path)
    tool.ensure()
    return tool


def test_routine_checks_are_daily_and_upgrade_keeping_the_previous_copy(tmp_path, monkeypatch):
    tool = install(tmp_path, monkeypatch)
    github = FakeGitHub(monkeypatch, {yt.STABLE: "2026.12.12", yt.NIGHTLY: "2026.12.17.232812"})
    assert tool.refresh(failed=False) is True
    assert tool.current()[0] == "2026.12.12"  # routine checks never use nightly
    assert tool._state()["yt-dlp-previous"]["version"] == "2026.10.21"
    assert (tmp_path / "yt-dlp" / "2026.10.21" / "yt-dlp.exe").is_file()
    before = len(github.requests)
    assert tool.refresh(failed=False) is False and len(github.requests) == before


def test_after_a_failure_nightly_is_tried_when_stable_has_nothing_newer(tmp_path, monkeypatch):
    tool = install(tmp_path, monkeypatch, "2026.12.12")
    github = FakeGitHub(monkeypatch, {yt.STABLE: "2026.12.12", yt.NIGHTLY: "2026.12.17.232812"})
    stages: list[str] = []
    assert tool.refresh(failed=True, report=stages.append) is True
    assert tool.current()[0] == "2026.12.17.232812" and tool._state()["yt-dlp"]["channel"] == "nightly"
    assert "Updating the YouTube downloader" in stages
    # A second failure soon after doesn't hammer GitHub.
    before = len(github.requests)
    assert tool.refresh(failed=True) is False and len(github.requests) == before


def test_never_downgrades_and_prunes_all_but_current_and_previous(tmp_path, monkeypatch):
    tool = install(tmp_path, monkeypatch, "2026.12.17.232812")
    FakeGitHub(monkeypatch, {yt.STABLE: "2026.12.12", yt.NIGHTLY: "2026.12.17.232812"})
    assert tool.refresh(failed=True) is False
    assert tool.current()[0] == "2026.12.17.232812"
    for tag in ("2026.12.18.1", "2026.12.19.1"):
        FakeGitHub(monkeypatch, {yt.STABLE: tag})
        tool._save({**tool._state(), "checked": 0})
        assert tool.refresh(failed=False) is True
    assert sorted(p.name for p in (tmp_path / "yt-dlp").iterdir()) == ["2026.12.18.1", "2026.12.19.1"]


def test_a_release_that_fails_its_self_test_leaves_the_working_copy_in_place(tmp_path, monkeypatch):
    tool = install(tmp_path, monkeypatch, "2026.12.12")
    FakeGitHub(monkeypatch, {yt.STABLE: "2026.12.20"}, works=False)
    assert tool.refresh(failed=False) is False
    assert tool.current()[0] == "2026.12.12"
    assert not (tmp_path / "yt-dlp" / "2026.12.20").exists()


@pytest.mark.parametrize("damage", ["empty", "changed", "missing", "bad_version", "missing_dependency"])
def test_ensure_repairs_a_damaged_install_even_when_no_newer_release_exists(tmp_path, monkeypatch, damage):
    tag = "2026.12.12"
    github = FakeGitHub(monkeypatch, {yt.STABLE: tag})
    tool = yt.YouTubeTool(tmp_path)
    _, exe = tool.ensure()
    library = exe.parent / "_internal" / "base_library.zip"
    if damage == "missing":
        exe.unlink()
    elif damage == "missing_dependency":
        library.unlink()
    elif damage == "bad_version":
        # An existing install from before Clipzzz recorded executable hashes.
        tool._save({"yt-dlp": {"version": tag}})
    else:
        exe.write_bytes(b"" if damage == "empty" else b"corrupt!")
    stages = []

    def probe(path, expected):
        assert path.read_bytes() == b"fake exe"  # never run a known damaged binary
        if path == exe and "Repairing the YouTube downloader" not in stages:
            if damage == "bad_version":
                return expected("2025.01.01")
            if not library.is_file():
                return False
        return expected(tag)

    monkeypatch.setattr(yt, "_runs", probe)
    github.requests.clear()
    assert tool.ensure(stages.append) == (tag, exe)
    assert "Repairing the YouTube downloader" in stages
    assert exe.read_bytes() == b"fake exe" and library.is_file()
    assert len(github.requests) == 3
    assert tool.ensure() == (tag, exe) and len(github.requests) == 3


def test_repair_uses_the_checked_previous_copy_even_offline(tmp_path, monkeypatch):
    tool = install(tmp_path, monkeypatch)
    github = FakeGitHub(monkeypatch, {yt.STABLE: "2026.12.12"})
    assert tool.refresh(failed=False)
    tool.current()[1].write_bytes(b"")
    github.releases.clear()
    github.requests.clear()
    restored = tool.ensure()
    assert restored[0] == "2026.10.21" and restored[1].read_bytes() == b"fake exe"
    assert yt.YouTubeTool(tmp_path).current() == restored
    assert "yt-dlp-previous" not in tool._state()
    assert github.requests == []


def test_broken_current_and_broken_previous_do_not_bypass_reinstall_checks(tmp_path, monkeypatch):
    tool = install(tmp_path, monkeypatch)
    previous = tool.current()[1]
    github = FakeGitHub(monkeypatch, {yt.STABLE: "2026.12.12"})
    assert tool.refresh(failed=False)
    previous.write_bytes(b"changed")
    tool.current()[1].write_bytes(b"changed")
    github.works = False
    with pytest.raises(yt.ToolError):
        tool.ensure()
    github.works = True
    assert tool.ensure()[1].read_bytes() == b"fake exe"
    assert "yt-dlp-previous" not in tool._state()


def test_failed_same_version_swap_leaves_the_old_directory_and_state(tmp_path, monkeypatch):
    tool = install(tmp_path, monkeypatch)
    exe = tool.current()[1]
    original_state = tool._state()
    exe.write_bytes(b"damaged")
    replace = yt.os.replace

    def refuse_new_directory(src, dst):
        if Path(src).name == "unpacked" and dst == exe.parent:
            raise PermissionError("locked")
        replace(src, dst)

    monkeypatch.setattr(yt.os, "replace", refuse_new_directory)
    with pytest.raises(yt.RepairError):
        tool.ensure()
    assert exe.read_bytes() == b"damaged"
    assert tool._state() == original_state
    assert not list(tmp_path.glob(".download-*"))


def test_corrupt_managed_deno_is_replaced_without_touching_system_tools(tmp_path, monkeypatch):
    monkeypatch.setattr(yt.shutil, "which", lambda _: None)
    tool = yt.YouTubeTool(tmp_path)
    tag = "v2.9.9"
    exe = tmp_path / "deno" / tag / "deno.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"")
    tool._save({"deno": {"version": tag}})
    github = FakeGitHub(monkeypatch, {}, archive=zipped({"deno.exe": b"good"}))
    monkeypatch.setattr(yt, "_release", lambda *args: (tag, {yt.DENO_ASSET: github.api_hash}))
    monkeypatch.setattr(yt, "fetch_text", lambda url: github.sums_hash.encode())
    monkeypatch.setattr(yt, "_runs", lambda path, expected: expected("deno 2.9.9 (stable)"))
    stages = []
    assert tool.js_runtime(stages.append) == ("deno", str(exe))
    assert stages == ["Repairing the YouTube downloader"] and exe.read_bytes() == b"good"
    assert tool.js_runtime() == ("deno", str(exe)) and len(github.requests) == 1


def test_unexpected_hosts_and_tags_are_refused(monkeypatch):
    with pytest.raises(yt.ToolError):
        yt._open("https://example.org/yt-dlp_win.zip")
    with pytest.raises(yt.ToolError):
        yt._open("http://github.com/yt-dlp/yt-dlp")
    monkeypatch.setattr(yt, "fetch_text", lambda url, limit=0: json.dumps({"tag_name": "../../evil"}).encode())
    with pytest.raises(yt.ToolError):
        yt._release(yt.STABLE, yt.YTDLP_TAG)


@pytest.mark.parametrize("engine", ["yt-dlp", "deno"])
def test_an_upstream_checksum_alone_cannot_authorize_a_download(tmp_path, monkeypatch, engine):
    monkeypatch.setattr(yt.shutil, "which", lambda _: None)
    tool = yt.YouTubeTool(tmp_path)
    tag = "v2.9.9" if engine == "deno" else "2026.12.12"
    monkeypatch.setattr(yt, "_release", lambda *args: (tag, {}))
    sums = "d" * 64 + "  " + (yt.DENO_ASSET if engine == "deno" else yt.YTDLP_ASSET)
    monkeypatch.setattr(yt, "fetch_text", lambda url: sums.encode())
    monkeypatch.setattr(yt, "fetch_file", lambda *args: pytest.fail("missing GitHub record"))
    with pytest.raises(yt.ToolError):
        (tool.js_runtime if engine == "deno" else tool.ensure)()
    assert tool.current() is None


def test_a_javascript_engine_already_on_the_pc_is_used_first(tmp_path, monkeypatch):
    monkeypatch.setattr(yt.shutil, "which", lambda name: r"C:\Tools\node.exe" if name == "node" else None)
    monkeypatch.setattr(yt, "_runs", lambda path, expected: expected("v22.0.0"))
    assert yt.YouTubeTool(tmp_path).js_runtime() == ("node", r"C:\Tools\node.exe")


def test_unusable_system_runtimes_do_not_block_the_bundled_fallback(tmp_path, monkeypatch):
    tool = yt.YouTubeTool(tmp_path)
    tag = "v2.9.9"
    managed = tmp_path / "deno" / tag / "deno.exe"
    managed.parent.mkdir(parents=True)
    managed.write_bytes(b"managed")
    tool._save({"deno": {"version": tag}})
    monkeypatch.setattr(yt.shutil, "which", lambda name: name + ".exe")
    versions = {"deno.exe": "deno 2.2.9", "node.exe": "v20.18.0", str(managed): "deno 2.9.9 (stable)"}
    monkeypatch.setattr(yt, "_runs", lambda path, expected: expected(versions[str(path)]))
    assert tool.js_runtime() == ("deno", str(managed))
    versions["node.exe"] = "v24.13.1"
    assert tool.js_runtime() == ("node", "node.exe")
    versions["deno.exe"] = "deno 2.3.0 (stable)"
    assert tool.js_runtime() == ("deno", "deno.exe")


# ---- the import side -------------------------------------------------------------------

@pytest.mark.parametrize("stderr,retry", [
    ("WARNING: x\nERROR: [youtube] A-bc_123Zxy: Requested format is not available", True),
    ("ERROR: [youtube] 429c_123Zxy: Requested format is not available", True),
    ("ERROR: [youtube] A-bc_123Zxy: Video unavailable. This content isn't available on this app", True),
    ("ERROR: unable to download video data: HTTP Error 403: Forbidden", True),
    ("ERROR: [youtube] A-bc_123Zxy: Private video. Sign in if you've been granted access", False),
    ("ERROR: [youtube] A-bc_123Zxy: Sign in to confirm your age", False),
    ("ERROR: [youtube] A-bc_123Zxy: This video is unavailable", False),
    ("ERROR: [youtube] A-bc_123Zxy: Video unavailable. This video is private", False),
    ("ERROR: [youtube] A-bc_123Zxy: This video isn't available anymore", False),
    ("ERROR: [youtube] A-bc_123Zxy: This video has been removed by the uploader", False),
    ("ERROR: [youtube] A-bc_123Zxy: The uploader has not made this video available in your country", False),
    ("", True),
])
def test_only_failures_a_newer_downloader_could_fix_trigger_an_update(stderr, retry):
    failure = li._ytdlp_failure(stderr + " https://rr1.googlevideo.com/videoplayback?sig=secret" if stderr else "")
    assert failure.retry is retry
    assert "secret" not in failure.detail


def test_deleted_video_reason_survives_a_generic_followup_error():
    failure = li._ytdlp_failure("ERROR: [youtube] A-bc_123Zxy: This video has been deleted\n"
                                "ERROR: see https://example.org/video?signature=private")
    assert not failure.retry and "unavailable" in failure.message
    assert "private" not in failure.detail and "private" not in failure.message


class FakeTool:
    def __init__(self, updates: list[bool]):
        self.updates, self.refreshes = updates, []

    def ensure(self, report):
        return "2026.12.12", Path("yt-dlp.exe")

    def current(self):
        return "2026.12.12", Path("yt-dlp.exe")

    def refresh(self, *, failed, report):
        self.refreshes.append(failed)
        return self.updates.pop(0) if failed and self.updates else False

    def js_runtime(self, report):
        return "node", "node.exe"


def importer(tool):
    links = li.LinkImports.__new__(li.LinkImports)
    links._lock, links._cancel, links._worker = threading.RLock(), threading.Event(), None
    links._status = {"state": "working"}
    links.youtube = tool
    links.stages = []

    def report(**updates):
        links._status.update(updates)
        if "stage" in updates:
            links.stages.append(updates["stage"])

    links._report = report
    return links


def test_a_refused_download_updates_the_downloader_and_retries_once(tmp_path, monkeypatch):
    tool = FakeTool([True])
    links = importer(tool)
    attempts = []

    def fetch(link, folder):
        attempts.append(link)
        if len(attempts) == 1:
            (folder / "track0.bin.part").write_bytes(b"half")
            raise li._YtDlpFailed("ERROR: Requested format is not available", retry=True)
        (folder / "track0.bin").write_bytes(b"video")

    monkeypatch.setattr(links, "_fetch_youtube", fetch)
    links._download(WATCH, tmp_path)
    assert attempts == [WATCH, WATCH] and tool.refreshes == [False, True]
    assert "Trying again with the updated downloader" in links.stages
    assert sorted(p.name for p in tmp_path.iterdir()) == ["track0.bin"]


@pytest.mark.parametrize("reason,message", [
    ("This video is unavailable", "unavailable"),
    ("Video unavailable. This video is private. Sign in", "sign-in"),
    ("The uploader has not made this video available in your country", "region"),
    ("Video unavailable. This video has been removed by the uploader", "unavailable"),
    ("This video is no longer available", "unavailable"),
    ("This video isn’t available anymore", "unavailable"),
    ("HTTP Error 429: Too Many Requests", "busy"),
])
def test_unavailable_video_does_not_trigger_a_downloader_update(tmp_path, monkeypatch, reason, message):
    tool = FakeTool([True])
    links = importer(tool)
    attempts = []

    def run(*args, **kwargs):
        attempts.append(1)
        return 1, "", f"ERROR: [youtube] A-bc_123Zxy: {reason} https://example.org/?sig=secret"

    monkeypatch.setattr(links, "_run_ytdlp", run)
    with pytest.raises(LinkError, match=message) as error:
        links._download(WATCH, tmp_path)
    assert not any(x in str(error.value) for x in ("downloader", "secret", "A-bc_123Zxy"))
    assert len(attempts) == 1 and tool.refreshes == [False]


def test_unavailable_after_a_format_retry_gets_the_real_reason(tmp_path, monkeypatch):
    links = importer(FakeTool([True]))
    errors = iter(["Requested format is not available", "This video is unavailable"])
    monkeypatch.setattr(links, "_run_ytdlp", lambda *a, **kw: (1, "", "ERROR: " + next(errors)))
    with pytest.raises(LinkError, match="unavailable"):
        links._download(WATCH, tmp_path)
    assert links.youtube.refreshes == [False, True]


def test_corrupt_cache_and_offline_setup_do_not_blame_the_video(tmp_path, monkeypatch):
    tool = install(tmp_path / "tool", monkeypatch)
    tool.current()[1].write_bytes(b"")
    github = FakeGitHub(monkeypatch, {})
    links = importer(tool)
    monkeypatch.setattr(links, "_fetch_youtube", lambda *args: pytest.fail("must not use the broken copy"))
    with pytest.raises(LinkError, match="repair.*downloader"):
        links._download(WATCH, tmp_path)
    assert len(github.requests) == 1


def test_failure_to_launch_after_preflight_repairs_and_retries_only_once(tmp_path, monkeypatch):
    home = tmp_path / "tool"
    folder = tmp_path / "media"
    folder.mkdir()
    github = FakeGitHub(monkeypatch, {yt.STABLE: "2026.12.12"})
    tool = yt.YouTubeTool(home)
    tool.ensure()
    links = importer(tool)
    monkeypatch.setattr(tool, "js_runtime", lambda report: ("node", "node.exe"))
    attempts = []

    def cannot_start(*args, **kwargs):
        assert not (folder / "track0.bin.part").exists()
        (folder / "track0.bin.part").write_bytes(b"partial")
        attempts.append(1)
        raise OSError("invalid executable")

    monkeypatch.setattr(li.subprocess, "Popen", cannot_start)
    with pytest.raises(LinkError, match="downloader"):
        links._download(WATCH, folder)
    assert len(attempts) == 2 and links.stages.count("Repairing the YouTube downloader") == 1
    assert sum(url.endswith(yt.YTDLP_ASSET) for url in github.requests) == 2
    assert not any(yt.NIGHTLY in url for url in github.requests)


@pytest.mark.parametrize("retry,updates,message", [
    (True, [False], li._YOUTUBE_BLOCKED),
    (False, [True], "requires sign-in"),
])
def test_no_retry_when_no_fix_exists_or_the_video_needs_an_account(tmp_path, monkeypatch, retry, updates, message):
    tool = FakeTool(updates)
    links = importer(tool)
    detail = "ERROR: Requested format is not available" if retry else "ERROR: Private video. Sign in"
    calls = []

    def fetch(link, folder):
        calls.append(link)
        raise li._YtDlpFailed(detail, retry=retry)

    monkeypatch.setattr(links, "_fetch_youtube", fetch)
    with pytest.raises(LinkError, match=message):
        links._download(WATCH, tmp_path)
    assert len(calls) == 1
    assert tool.refreshes == ([False, True] if retry else [False])


def test_the_link_reaches_yt_dlp_on_stdin_only_with_a_locked_down_command_line(tmp_path, monkeypatch):
    links = importer(FakeTool([]))
    runs = []
    info = {"id": WATCH.rsplit("=", 1)[-1], "title": "Episode", "requested_formats": [
        {"format_id": "137", "protocol": "https", "filesize": 10},
        {"format_id": "140", "protocol": "https", "filesize": 5}]}

    def run(cmd, folder, *, stdin="", on_line=None):
        runs.append((cmd, stdin))
        if "-J" in cmd:
            return 0, json.dumps(info), ""
        target = folder / cmd[cmd.index("-o") + 1]
        on_line(f"CLIPZZZ 4 10 NA 100\n")
        target.write_bytes(b"x" * 10)
        return 0, "", ""

    monkeypatch.setattr(links, "_run_ytdlp", run)
    links._fetch_youtube(WATCH, tmp_path)
    assert [stdin for _cmd, stdin in runs] == [WATCH + "\n", "", ""]
    for cmd, _stdin in runs:
        assert not any("youtube.com" in part for part in cmd)
        for flag in ("--ignore-config", "--no-plugin-dirs", "--no-cache-dir", "--no-playlist"):
            assert flag in cmd
        assert cmd[cmd.index("--js-runtimes") + 1] == "node:node.exe"
    assert [cmd[cmd.index("-o") + 1] for cmd, _ in runs[1:]] == ["track0.bin", "track1.bin"]
    assert links._status["title"] == "Episode" and links._status["received"] == 20
    assert not (tmp_path / "info.json").exists()


@pytest.mark.parametrize("info,error", [
    ({"_type": "playlist"}, "one video"),
    ({"title": "x", "is_live": True}, "one video"),
    ({"id": "otherVideo1", "format_id": "18", "protocol": "https"}, "requested video"),
    ({"has_drm": True, "requested_formats": [{"format_id": "1", "protocol": "https"}]}, "Protected"),
    ({"title": "x", "requested_formats": [{"format_id": "1", "protocol": "https", "has_drm": True}]}, "Protected"),
])
def test_playlists_live_streams_and_protected_videos_are_refused(tmp_path, monkeypatch, info, error):
    links = importer(FakeTool([]))
    monkeypatch.setattr(links, "_run_ytdlp", lambda cmd, folder, stdin="", on_line=None: (0, json.dumps(info), ""))
    with pytest.raises(LinkError, match=error):
        links._fetch_youtube(WATCH, tmp_path)


def test_other_sites_still_use_the_isolated_guarded_worker(tmp_path, monkeypatch):
    links = importer(FakeTool([]))
    used = []
    monkeypatch.setattr(links, "_download_worker", lambda link, folder: used.append(link))
    monkeypatch.setattr(links, "_download_youtube", lambda link, folder: pytest.fail("not YouTube"))
    links._download("https://example.org/movie.mp4", tmp_path)
    assert used == ["https://example.org/movie.mp4"]
