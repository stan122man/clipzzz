"""Human-initiated link imports. Separate from the agent and its local-file tools."""
from __future__ import annotations

import json
import logging
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from typing import Any
from uuid import uuid4

from .episode_signals import youtube_evidence
from .link_worker import LinkError, SINGLE_VIDEO, UNAVAILABLE, _friendly_error, normalize_link
from .media import CancelledError, run_cancellable, sha256_file
from .operations import SourceBusyError
from .youtube_tool import SETUP_ERRORS, RepairError, ToolError, YouTubeTool, _clean_env

# Probe only local video containers. In particular, never hand a remote playlist,
# concat file or a URL to FFmpeg, which runs outside the fetcher's network guard.
_LOCAL_INPUT = ["-protocol_whitelist", "file", "-format_whitelist",
                "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,mpegts,flv,aac,mp3,ogg"]
_SPACE = "Not enough disk space to save this video. Free some space and retry."
_BAD_VIDEO = "The link didn’t return a playable video. Try a different link or use a local file."
logger = logging.getLogger(__name__)

_YOUTUBE_WATCH = re.compile(r"https://www\.youtube\.com/watch\?v=[A-Za-z0-9_-]{11}")
_STREAM = "[protocol~='^(https?|m3u8_native)$']"
# Prefer 1080p on the short edge and separate audio when it improves quality.
_FORMAT = f"bv{_STREAM}+ba{_STREAM}/b{_STREAM}/bv{_STREAM}"
_SORT = "res:1080,vcodec:h264,acodec:aac"
_PROGRESS = ("download:CLIPZZZ %(progress.downloaded_bytes)s %(progress.total_bytes)s "
             "%(progress.total_bytes_estimate)s %(progress.speed)s")
_NO_TOOL = "Clipzzz couldn’t set up its YouTube downloader. Check your internet connection and try again."
_REPAIR_FAILED = ("Clipzzz couldn’t repair its YouTube downloader. "
                  "Check your connection and try again, or choose a local file.")
_YOUTUBE_BLOCKED = "Clipzzz couldn’t download this video from YouTube. Try again later or choose a local file."
_YOUTUBE_UNAVAILABLE = "YouTube says this video is unavailable. Check the link or choose a different video."


def _youtube_terminal_error(detail: str) -> str | None:
    """Return safe advice for failures that changing the downloader cannot fix."""
    # Ignore the video ID (it can itself contain strings like "429").
    text = re.sub(r"^ERROR:\s*\[youtube\]\s+[\w-]{11}:\s*", "", detail).lower().replace("’", "'")
    if any(word in text for word in ("sign in", "log in", "login", "private video", "video is private",
                                     "members-only", "cookies", "confirm your age", "age-restricted")):
        return "This video requires sign-in. Clipzzz only uses public access. Choose a local file instead."
    if any(word in text for word in ("in your country", "in your region", "geo-restricted")):
        return "YouTube says this video is unavailable in your region. Choose a different video or a local file."
    if "premieres in" in text or "live event" in text:
        return SINGLE_VIDEO
    # A format or playback client being unavailable is different from the video
    # being gone. Keep the update-and-retry path for those extractor failures.
    if not re.search(r"\bavailable (?:on this app|for this client)\b", text) and re.search(
        r"\b(?:video|content) (?:(?:is )?(?:unavailable|not available|no longer available)|"
        r"isn't available|(?:has been |was |is )?(?:deleted|removed)|does not exist|not found)\b", text
    ):
        return _YOUTUBE_UNAVAILABLE
    message = _friendly_error(RuntimeError(text))
    return None if message == UNAVAILABLE else message


class _YtDlpFailed(Exception):
    def __init__(self, detail: str, retry: bool = True) -> None:
        super().__init__(detail)
        self.detail = detail
        terminal = _youtube_terminal_error(detail)
        self.retry = retry and terminal is None
        self.message = terminal or _YOUTUBE_BLOCKED


def _ytdlp_failure(stderr: str) -> _YtDlpFailed:
    lines = [line.strip() for line in stderr.splitlines() if line.strip()]
    errors = [line for line in lines if line.startswith("ERROR:")]
    # An extractor can print a generic follow-up after the real reason.
    # Never log signed media links or the submitted URL.
    last = None
    for line in reversed(errors or lines[-1:]):
        failure = _YtDlpFailed(re.sub(r"https?://\S+", "<link>", line, flags=re.I)[:600])
        if not failure.retry:
            return failure
        last = last or failure
    return last or _YtDlpFailed("yt-dlp stopped without a message")


def _fetch_python() -> str:
    """Python that runs the link fetcher.

    YouTube changes often and current yt-dlp needs Python 3.11+, newer than the
    app's own. A separate .venv-linkfetch keeps the fetcher current without
    touching the app's environment; without it, the app's Python is used."""
    override = os.getenv("STANLEY_LINK_PYTHON")
    if override:
        return override
    default = Path(__file__).resolve().parents[3] / ".venv-linkfetch" / (
        "Scripts/python.exe" if os.name == "nt" else "bin/python")
    if default.is_file():
        return str(default)
    return os.environ.get("CLIPZZZ_PYTHON_EXE") or sys.executable


def _title(text: str) -> str:
    # Never turn an extractor-provided name into a path, URL or a second YouTube ID.
    value = re.sub(r"https?://\S+|\[[a-zA-Z0-9_-]{11}\]", " ", str(text), flags=re.I)
    value = re.sub(r'[<>:"/\\|?*\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]', " ", value)
    value = " ".join(value.split()).strip(". ")[:110].rstrip(". ") or "Video"
    if Path(value).is_reserved():
        value = "_" + value
    return value


def _check_space(directory: Path, required: int = 0) -> None:
    if shutil.disk_usage(directory).free < required + 128 * 1024**2:
        raise LinkError(_SPACE)


def _probe(path, config, cancelled):
    result = run_cancellable([config.ffprobe_path, "-v", "error", *_LOCAL_INPUT, "-show_entries",
                              "format=format_name,duration:stream=codec_type,codec_name,width,height,duration:"
                              "stream_disposition=attached_pic", "-of", "json", str(path)], cancelled, timeout=120)
    if result.returncode:
        raise LinkError(_BAD_VIDEO)
    return json.loads(result.stdout)


def _validated_video(path: Path, config, cancelled) -> str:
    probe = _probe(path, config, cancelled)
    fmt = probe.get("format", {})
    video = next((s for s in probe.get("streams", []) if s.get("codec_type") == "video"
                  and not s.get("disposition", {}).get("attached_pic")), None)
    if not video or not video.get("width") or not video.get("height"):
        raise LinkError(_BAD_VIDEO)
    duration = float(fmt.get("duration") or video.get("duration") or 0)
    if not math.isfinite(duration) or duration <= 0:
        raise LinkError(_BAD_VIDEO)
    if not any(s.get("codec_type") == "audio" for s in probe["streams"]):
        raise LinkError("This video has no audio track to transcribe. Choose a video with sound.")
    return str(fmt.get("format_name") or "")


def _assemble(folder: Path, config, cancelled, report) -> Path:
    video, audio = folder / "track0.bin", folder / "track1.bin"
    report(stage="Checking video", speed=0)
    if not audio.exists():
        fmt = _validated_video(video, config, cancelled)
        if "mp4" in fmt or "matroska" in fmt:
            return video.rename(folder / ("source.mp4" if "mp4" in fmt else "source.mkv"))
    report(stage="Joining video and sound")
    size = video.stat().st_size + (audio.stat().st_size if audio.exists() else 0)
    _check_space(folder, size)
    inputs = [*_LOCAL_INPUT, "-i", str(video)]
    suffix = ".mkv"
    if audio.exists():
        inputs += [*_LOCAL_INPUT, "-i", str(audio)]
        # The editor can play these directly in WebView2. Keep newer formats at
        # their original quality in Matroska rather than spending time encoding.
        if (any(s.get("codec_name") == "h264" for s in _probe(video, config, cancelled)["streams"])
                and any(s.get("codec_name") == "aac" for s in _probe(audio, config, cancelled)["streams"])):
            suffix = ".mp4"
    target = folder / ("source" + suffix)
    result = run_cancellable(
        [config.ffmpeg_path, "-nostdin", "-v", "error", *inputs,
         "-map", "0:V:0", "-map", "1:a:0" if audio.exists() else "0:a:0",
         "-map_metadata", "-1", "-map_chapters", "-1", "-c", "copy", "-n", str(target)],
        cancelled, timeout=1800)
    if result.returncode:
        raise LinkError("Couldn’t join this video and its audio. Try a direct MP4 or a local file.")
    _validated_video(target, config, cancelled)
    return target


def _publish(path: Path, directory: Path, title: str, youtube_id: str | None) -> Path:
    """Publish without ever overwriting another import, even on a title collision."""
    tag = f" [{youtube_id}]" if youtube_id else ""
    for n in range(1, 10001):
        suffix = "" if n == 1 else f" ({n})"
        dest = directory / f"{title}{suffix}{tag}{path.suffix}"
        try:
            if os.name == "nt":
                return path.rename(dest)  # Windows refuses to overwrite an existing destination.
            os.link(path, dest)
            return dest
        except FileExistsError:
            continue
    raise LinkError("Too many files with this name in the link imports folder.")


class LinkImports:
    """One foreground transfer per desktop; normal processing jobs take over afterwards."""

    def __init__(self, operations) -> None:
        self.ops = operations
        self.config = operations.config
        root = self.config.episode_library_dir
        # Keep long episodes on the user's video drive, outside watched show folders
        # and disposable caches. Never change or migrate any existing originals.
        self.directory = (root.parent if root else self.config.data_dir) / "Clipzzz Imports"
        self._lock = threading.RLock()
        self._cancel = threading.Event()
        self._thread: threading.Thread | None = None
        self._worker: subprocess.Popen | None = None
        self._status: dict[str, Any] = {}
        self.youtube = YouTubeTool(self.config.data_dir / "youtube-downloader")

    def start(self, *, url: str, profile_id: str, template_id: str | None, mode: str, model: str | None):
        link, youtube_id = normalize_link(url)
        if not self.ops.db.query_one("SELECT id FROM page_profiles WHERE id=?", (profile_id,)):
            raise LinkError("Select a show before importing.")
        if mode != "studio" and not self.ops.db.query_one(
            "SELECT id FROM clip_templates WHERE id=? AND profile_id=? AND archived_at IS NULL",
            (template_id, profile_id),
        ):
            raise LinkError("Choose a saved brand template for this show.")
        with self._lock:
            if self._thread and self._thread.is_alive():
                raise LinkError("A video is already importing. Finish or cancel that import first.")
            self._cancel.clear()
            self._status = {
                "id": uuid4().hex, "mode": mode, "profileId": profile_id, "templateId": template_id,
                "model": model, "state": "working", "stage": "Checking link", "title": "",
                "received": 0, "total": 0, "speed": 0, "directory": str(self.directory),
            }
            self._thread = threading.Thread(target=self._run, args=(link, youtube_id),
                                            name="clipzzz-link-import", daemon=True)
            self._thread.start()
            return self._status.copy()

    def get(self, task_id: str):
        with self._lock:
            if self._status.get("id") != task_id:
                return None
            return self._status.copy()

    def active_id(self) -> str | None:
        with self._lock:
            if self._status.get("state") in {"working", "adding", "cancelling"}:
                return self._status["id"]
            return None

    def cancel(self, task_id: str):
        with self._lock:
            if self._status.get("id") == task_id and self._status.get("state") == "working":
                self._cancel.set()
                self._status.update(state="cancelling", stage="Cancelling download")
                if self._worker and self._worker.poll() is None:
                    self._worker.terminate()
            return self.get(task_id)

    def shutdown(self):
        self.cancel(self._status.get("id", ""))
        if self._thread:
            self._thread.join()

    def _report(self, **updates):
        with self._lock:
            if self._cancel.is_set() and updates.get("state") != "cancelled":
                raise CancelledError("Cancelled")
            self._status.update(updates)

    def _download(self, link: str, folder: Path) -> dict[str, Any] | None:
        if _YOUTUBE_WATCH.fullmatch(link):
            return self._download_youtube(link, folder)
        self._download_worker(link, folder)
        return None

    # ---- YouTube: Clipzzz's own self-updating yt-dlp ------------------------------
    def _download_youtube(self, link: str, folder: Path) -> dict[str, Any]:
        """Retry once after a repair or extractor update, never for an unavailable video."""
        _check_space(folder)

        def stage(text: str) -> None:
            self._report(stage=text)

        try:
            self.youtube.ensure(stage)
        except RepairError as exc:
            logger.warning("YouTube downloader repair failed: %s", exc)
            raise LinkError(_REPAIR_FAILED) from exc
        except SETUP_ERRORS as exc:
            logger.warning("YouTube downloader setup failed: %s", exc)
            raise LinkError(_NO_TOOL) from exc
        try:
            self.youtube.refresh(failed=False, report=stage)
        except SETUP_ERRORS as exc:
            logger.info("YouTube downloader check skipped: %s", exc)
        for attempt in range(2):
            try:
                return self._fetch_youtube(link, folder)
            except ToolError as exc:
                # The executable can disappear between preflight and any of the
                # metadata/video/audio invocations. Repair once, not a nightly update.
                if attempt:
                    raise LinkError(_REPAIR_FAILED) from exc
                try:
                    self.youtube.ensure(stage, force_repair=True)
                except SETUP_ERRORS as repair:
                    raise LinkError(_REPAIR_FAILED) from repair
                retry_stage = "Trying again with the repaired downloader"
            except _YtDlpFailed as failure:
                logger.warning("YouTube download failed with yt-dlp %s: %s", self._ytdlp_version(), failure.detail)
                if attempt or not failure.retry:
                    raise LinkError(failure.message) from None
                try:
                    updated = self.youtube.refresh(failed=True, report=stage)
                except SETUP_ERRORS as exc:
                    logger.info("YouTube downloader update failed: %s", exc)
                    updated = False
                if not updated:
                    raise LinkError(failure.message) from None
                retry_stage = "Trying again with the updated downloader"
            for leftover in folder.iterdir():
                if leftover.is_file():
                    leftover.unlink()
            self._report(stage=retry_stage, received=0, total=0, speed=0)

    def _ytdlp_version(self) -> str:
        found = self.youtube.current()
        return found[0] if found else "none"

    def _run_ytdlp(self, cmd: list[str], folder: Path, *, stdin: str = "", on_line=None) -> tuple[int, str, str]:
        """Run yt-dlp with a clean environment; stdout lines go to ``on_line`` or are returned."""
        with tempfile.TemporaryFile(dir=folder) as errors:
            with self._lock:
                if self._cancel.is_set():
                    raise CancelledError("Cancelled")
                try:
                    self._worker = proc = subprocess.Popen(
                        cmd, cwd=folder, env=_clean_env(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                        stderr=errors, text=True, encoding="utf-8", errors="replace",
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                except OSError as exc:
                    raise ToolError("The YouTube downloader could not start.") from exc
            output: list[str] = []
            try:
                with proc:
                    try:
                        try:
                            proc.stdin.write(stdin)
                            proc.stdin.close()
                        except BrokenPipeError:
                            pass  # yt-dlp already stopped; its exit code and stderr say why.
                        for line in proc.stdout:
                            if on_line:
                                on_line(line)
                            else:
                                output.append(line)
                    except BaseException:
                        # Before the context manager waits: a raised progress check must stop yt-dlp.
                        if proc.poll() is None:
                            proc.terminate()
                        raise
            finally:
                with self._lock:
                    self._worker = None
            if self._cancel.is_set():
                raise CancelledError("Cancelled")
            errors.seek(0)
            return proc.returncode, "".join(output), errors.read().decode("utf-8", "replace")

    def _fetch_youtube(self, link: str, folder: Path) -> dict[str, Any]:
        found = self.youtube.current()
        if not found:
            raise ToolError("The YouTube downloader is missing.")
        exe = found[1]
        try:
            runtime, runtime_path = self.youtube.js_runtime(lambda text: self._report(stage=text))
        except SETUP_ERRORS as exc:
            logger.warning("JavaScript engine setup failed: %s", exc)
            raise LinkError(_NO_TOOL) from exc
        # No configuration, plug-ins, cache, proxy, cookies or external tools; the
        # link travels on stdin, never on the command line.
        base = [str(exe), "--ignore-config", "--no-plugin-dirs", "--no-cache-dir", "--no-playlist",
                "--proxy", "", "--socket-timeout", "20", "--retries", "2", "--fragment-retries", "2",
                "--extractor-retries", "1", "--abort-on-unavailable-fragments", "--downloader", "m3u8:native",
                "--fixup", "never", "--ffmpeg-location", str(folder / "no-external-tools"), "--no-mtime",
                "--no-js-runtimes", "--js-runtimes", f"{runtime}:{runtime_path}"]
        self._report(stage="Finding the best quality")
        code, out, err = self._run_ytdlp(
            base + ["-f", _FORMAT, "-S", _SORT, "-J", "--no-progress", "-a", "-"], folder, stdin=link + "\n")
        if code:
            raise _ytdlp_failure(err)
        try:
            info = json.loads(out)
        except ValueError:
            raise _YtDlpFailed("yt-dlp returned no video details", retry=True) from None
        if not isinstance(info, dict) or info.get("_type") in ("playlist", "multi_video", "compat_list"):
            raise LinkError(SINGLE_VIDEO)
        if info.get("is_live") or info.get("live_status") in {"is_live", "is_upcoming", "post_live"}:
            raise LinkError(SINGLE_VIDEO)
        streams = info.get("requested_formats") or [info]
        if info.get("has_drm") or any(s.get("has_drm") for s in streams):
            raise LinkError("Protected videos can’t be imported from a link.")
        if info.get("id") != link.rsplit("=", 1)[-1]:
            raise LinkError("YouTube didn’t return the requested video. Check the link and try again.")
        if len(streams) > 2 or any(s.get("protocol") not in ("http", "https", "m3u8_native") for s in streams) \
                or any(not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", str(s.get("format_id") or "")) for s in streams):
            raise _YtDlpFailed("YouTube offered no stream Clipzzz can download", retry=True)
        (folder / "info.json").write_text(out, encoding="utf-8")
        estimates = [int(s.get("filesize") or s.get("filesize_approx") or 0) for s in streams]
        expected = sum(estimates) if all(estimates) else 0
        if len(streams) > 1 and expected:
            _check_space(folder, 2 * expected)
        self._report(title=_title(str(info.get("title") or "Video")[:180]), stage="Downloading video",
                     received=0, total=expected, speed=0)
        previous = 0
        for index, stream in enumerate(streams):
            target = folder / f"track{index}.bin"

            def progress(line: str, done=previous, single=len(streams) == 1) -> None:
                parts = line.split()
                if len(parts) < 5 or parts[0] != "CLIPZZZ":
                    return
                number = lambda text: int(float(text)) if re.fullmatch(r"\d+(?:\.\d+)?", text) else 0
                total = expected or ((number(parts[2]) or number(parts[3])) if single else 0)
                received = done + number(parts[1])
                _check_space(folder, max(0, total - received))
                self._report(received=received, total=total, speed=number(parts[4]))

            code, _out, err = self._run_ytdlp(
                base + ["--load-info-json", "info.json", "-f", str(stream["format_id"]), "-o", target.name,
                        "--newline", "--progress-template", _PROGRESS], folder, on_line=progress)
            if code:
                raise _ytdlp_failure(err)
            if not target.is_file() or not target.stat().st_size:
                raise _YtDlpFailed("yt-dlp finished without saving the video", retry=True)
            previous += target.stat().st_size
        (folder / "info.json").unlink(missing_ok=True)
        self._report(received=previous, total=previous, speed=0)
        return youtube_evidence(info)

    # ---- Other sites: isolated Python worker with a network guard ---------------
    def _download_worker(self, link: str, folder: Path):
        _check_space(folder)
        python = _fetch_python()
        # No credentials, account environment or URL on the command line.
        keep = {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "PROGRAMFILES", "PATHEXT",
                "SYSTEMDRIVE", "LOCALAPPDATA", "USERPROFILE", "APPDATA", "LANG"}
        env = {k: v for k, v in os.environ.items() if k.upper() in keep}
        cmd = [python, "-I", "-B", "-X", "utf8", str(Path(__file__).with_name("link_worker.py"))]
        with self._lock:
            self._report(stage="Finding the best quality")
            self._worker = proc = subprocess.Popen(
                cmd, cwd=folder, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                text=True, encoding="utf-8", errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        finished = False
        try:
            with proc:
                try:
                    proc.stdin.write(json.dumps(link) + "\n")
                    proc.stdin.close()
                    for line in proc.stdout:
                        msg = json.loads(line)
                        if msg.get("error"):
                            logger.warning("Link import failed: %s", msg.get("detail") or msg["error"])
                            raise LinkError(msg["error"])
                        if "title" in msg:
                            if msg.get("separate") and msg.get("total"):
                                _check_space(folder, 2 * int(msg["total"]))
                            self._report(title=_title(msg["title"]), stage="Downloading video")
                        received, total = int(msg.get("received", 0)), int(msg.get("total", 0))
                        _check_space(folder, max(0, total - received))
                        self._report(received=received, total=total, speed=msg.get("speed", 0))
                        finished = bool(msg.get("finished"))
                finally:
                    if not finished and proc.poll() is None:
                        proc.terminate()
            if proc.returncode or not finished:
                raise LinkError(UNAVAILABLE)
        finally:
            with self._lock:
                self._worker = None

    def _verified(self, row) -> bool:
        path = Path(row["original_path"])
        return (not path.is_symlink() and path.is_file() and path.stat().st_size == row["size_bytes"]
                and sha256_file(path, cancelled=self._cancel.is_set) == row["sha256"])

    def _cached(self, video_id: str | None):
        if not video_id:
            return None
        rows = self.ops.db.query_all(
            "SELECT id,original_path,sha256,size_bytes FROM sources WHERE instr(filename,?)>0", (f"[{video_id}]",))
        for row in rows:
            path = Path(row["original_path"])
            if path.parent == self.directory:
                self._report(stage="Checking saved video", title=_title(path.stem))
                if self._verified(row):
                    return row
        return None

    def _match(self, path: Path):
        # Registration already hashes new originals. Avoid reading a long episode
        # twice unless its size actually matches something in this library.
        if not self.ops.db.query_one("SELECT 1 FROM sources WHERE size_bytes=? LIMIT 1", (path.stat().st_size,)):
            return None
        digest = sha256_file(path, cancelled=self._cancel.is_set)
        prior = self.ops.db.query_one(
            "SELECT id,original_path,sha256,size_bytes FROM sources WHERE sha256=?", (digest,))
        if prior and not self._verified(prior):
            raise LinkError("This video is in Clipzzz, but its original has moved or changed. "
                            "Relink the original in your library before importing again.")
        return prior

    def _reuse(self, existing):
        self._report(state="adding", stage="Opening saved source")
        if self._status["mode"] == "auto":
            return dict(state="duplicate", stage="Already in your library", sourceId=existing["id"])
        return self._import(Path(existing["original_path"]))

    def _run(self, link: str, video_id: str | None):
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            existing = self._cached(video_id)
            if existing:
                result = self._reuse(existing)
            else:
                with tempfile.TemporaryDirectory(prefix=".pending-", dir=self.directory) as temp:
                    folder = Path(temp)
                    evidence = self._download(link, folder)
                    path = _assemble(folder, self.config, self._cancel.is_set, self._report)
                    self._report(stage="Checking for duplicates")
                    prior = self._match(path)
                    if prior:
                        result = self._reuse(prior)
                    else:
                        self._report(state="adding", stage="Adding to your show")
                        saved = _publish(path, self.directory, self._status["title"], video_id)
                        result = self._import(saved)
                        if video_id and evidence and result["state"] == "completed":
                            self.ops.episode_signals.remember_youtube_import(result["sourceId"], evidence)
            self._report(**result)
        except Exception as exc:
            with self._lock:
                if self._cancel.is_set() or isinstance(exc, CancelledError):
                    self._report(state="cancelled", stage="Download cancelled", speed=0)
                    return
                if isinstance(exc, (LinkError, SourceBusyError)):
                    detail = str(exc)
                elif isinstance(exc, OSError) and exc.errno == 28:
                    detail = _SPACE
                elif isinstance(exc, PermissionError):
                    detail = "Clipzzz couldn’t save the video. Check access to the imports folder."
                elif self._status.get("state") == "adding":
                    detail = "The video is on disk but processing couldn’t start. Check Activity or choose the saved file."
                else:
                    detail = UNAVAILABLE
                self._report(state="failed", stage="Couldn’t import this video", error=detail, speed=0)

    def _import(self, path: Path) -> dict[str, Any]:
        data = self._status
        mode, profile, template = data["mode"], data["profileId"], data["templateId"]
        if mode == "auto":
            source, duplicate = self.ops.media.import_local_media(str(path))
            if duplicate:
                return dict(state="duplicate", stage="Already in your library", sourceId=source["id"])
            job = self.ops.auto_clip_source(source["id"], profile, template, model=data["model"])
        else:
            handler = {"studio": self.ops.import_local_media, "caption": self.ops.import_caption_clip,
                       "auto_reframe": self.ops.import_auto_reframe_clip}[mode]
            result = handler(str(path), profile, template)
            source, job = result["source"], result["job"]
        return dict(state="completed", stage="Video imported", jobId=job["id"], sourceId=source["id"])
