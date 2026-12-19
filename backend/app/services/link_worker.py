"""Isolated fetcher for one public video. No browser session, plug-ins or user config.

Invoked under python -I; the link travels on stdin, not in arguments or logs.
Only the parent can put a verified file into the Clipzzz library.
"""
from __future__ import annotations

import ipaddress
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit, urlunsplit


class LinkError(ValueError):
    """Safe to show to the user. Never include the submitted URL."""


YOUTUBE = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com",
           "youtu.be", "www.youtu.be", "www.youtube-nocookie.com", "youtube-nocookie.com"}
PUBLIC_ONLY = "Use a public video link, not a local address, file path or sign-in link."
UNAVAILABLE = "This video isn’t available as a public download. Try a direct video link or choose a local file."
SINGLE_VIDEO = "Paste a link to one video, not a channel, playlist or live broadcast."


def public_address(value: str) -> bool:
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return False
    if isinstance(address, ipaddress.IPv6Address):
        address = address.ipv4_mapped or address
    return address.is_global and not address.is_multicast and not address.is_reserved


def normalize_link(value: str) -> tuple[str, str | None]:
    link = value.strip()
    if not link or len(link) > 8192 or re.search(r"[\s\x00-\x1f\x7f\\]", link):
        raise LinkError("Paste one complete video link.")
    if link.split("/", 1)[0].lower() in YOUTUBE:
        link = "https://" + link
    try:
        parsed = urlsplit(link)
        host = (parsed.hostname or "").rstrip(".").encode("idna").decode().lower()
        port = parsed.port
    except (ValueError, UnicodeError) as exc:
        raise LinkError("Check the web address and try again.") from exc
    if (parsed.scheme not in ("http", "https") or not host or parsed.username is not None
            or "%" in host or host.endswith((".localhost", ".local", ".internal", ".home.arpa"))
            or host == "localhost" or port == 0):
        raise LinkError(PUBLIC_ONLY)
    if host in YOUTUBE:
        parts = parsed.path.strip("/").split("/")
        if host.endswith("youtu.be"):
            video_id = parts[0]
        elif parts[0] == "watch":
            video_id = parse_qs(parsed.query).get("v", [""])[0]
        elif len(parts) > 1 and parts[0] in {"shorts", "embed", "live", "v"}:
            video_id = parts[1]
        else:
            video_id = ""
        if not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
            raise LinkError(SINGLE_VIDEO)
        # A shared watch URL can include a playlist, start time and tracking parameters.
        return f"https://www.youtube.com/watch?v={video_id}", video_id
    if ":" in host or re.fullmatch(r"(?:0[xX][0-9A-Fa-f]+|\d+)(?:\.(?:0[xX][0-9A-Fa-f]+|\d+))*", host):
        if not public_address(host):
            raise LinkError(PUBLIC_ONLY)
    elif "." not in host or not re.fullmatch(r"[a-z0-9._-]+", host):
        raise LinkError(PUBLIC_ONLY)
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, parsed.query, "")), None


def _network_guard(event, args):
    # Check the actual address of every connection, including after DNS and redirects.
    # This hook lives only in this short-lived child; the editor stays on loopback.
    if event == "socket.connect":
        sock, target = args
        if sock.family not in (socket.AF_INET, socket.AF_INET6) or not public_address(target[0]):
            raise PermissionError(PUBLIC_ONLY)
    elif event == "subprocess.Popen":
        # No external downloaders. Node is the locally installed yt-dlp JS runtime.
        # On Windows Python may pass a null executable and a single command line.
        if args[0]:
            allowed = _node and os.path.normcase(os.path.abspath(args[0])) == os.path.normcase(_node)
        else:
            allowed = _node and isinstance(args[1], str) and args[1].startswith(subprocess.list2cmdline([_node]) + " ")
        if not allowed:
            raise PermissionError("External downloaders are disabled.")


_node = shutil.which("node")


def emit(**message):
    print(json.dumps(message, ensure_ascii=True), flush=True)


def _friendly_error(exc: Exception) -> str:
    if isinstance(exc, LinkError):
        return str(exc)
    detail = str(exc).lower()
    if "no space left" in detail or "disk full" in detail:
        return "Not enough disk space for this video. Free some space and try again."
    if "unsupported url" in detail or "not a valid url" in detail:
        return "That page doesn’t expose a supported video. Try a direct MP4 link or choose a local file."
    if "timed out" in detail or "timeout" in detail or "429" in detail:
        return "The video host is busy or not responding. Retry later or choose a local file."
    if any(x in detail for x in ("sign in", "login", "private video", "cookies", "members-only")):
        return "This host requires sign-in. Clipzzz only uses public access. Choose a local file instead."
    if "drm" in detail:
        return "Protected videos can’t be imported from a link."
    return UNAVAILABLE


class _Quiet:
    # Extractors may print signed links or remote page content. Do not forward them.
    def debug(self, *args, **kwargs): pass
    info = warning = error = debug


def fetch(url: str) -> None:
    from yt_dlp import YoutubeDL

    class PublicVideo(YoutubeDL):
        def process_ie_result(self, result, download=True, extra_info=None):
            if result.get("_type") in ("playlist", "multi_video", "compat_list"):
                raise LinkError(SINGLE_VIDEO)
            return super().process_ie_result(result, download=download, extra_info=extra_info)

        def urlopen(self, req):
            address = req if isinstance(req, str) else getattr(req, "url", getattr(req, "full_url", ""))
            if urlsplit(address).scheme not in ("https", "http"):
                raise LinkError(PUBLIC_ONLY)
            return super().urlopen(req)

    # Prefer 1080p on the short edge (including vertical videos) and separate
    # audio when it improves quality. Keep the original when it's the only size.
    allowed = "[protocol~='^(https?|m3u8_native)$']"
    options = {
        "format": f"bv{allowed}+ba{allowed}/b{allowed}/bv{allowed}",
        "format_sort": ["res:1080", "vcodec:h264", "acodec:aac"],
        "noplaylist": True, "playlistend": 1, "quiet": True, "logger": _Quiet(),
        "cachedir": False, "proxy": "", "socket_timeout": 20, "retries": 2,
        "fragment_retries": 2, "extractor_retries": 1, "skip_unavailable_fragments": False,
        "hls_prefer_native": True, "fixup": "never", "noprogress": True,
        "js_runtimes": {"node": {"path": _node}} if _node else {},
        "remote_components": set(), "ffmpeg_location": str(Path.cwd() / "no-external-tools"),
    }
    with PublicVideo(options) as ydl:
        info = ydl.extract_info(url, download=False)
        if not info or info.get("is_live") or info.get("live_status") in {"is_live", "is_upcoming", "post_live"}:
            raise LinkError(SINGLE_VIDEO)
        streams = info.get("requested_formats") or [info]
        if len(streams) > 2 or any(s.get("has_drm") or s.get("protocol") not in
                                  ("http", "https", "m3u8_native") for s in streams):
            raise LinkError(UNAVAILABLE)
        estimates = [int(s.get("filesize") or s.get("filesize_approx") or 0) for s in streams]
        expected = sum(estimates) if all(estimates) else 0
        emit(title=str(info.get("title") or "Video")[:180], total=expected, separate=len(streams) > 1)
        last, previous = 0., 0

        def progress(data):
            nonlocal last
            now = time.monotonic()
            if data["status"] != "finished" and now - last < .3:
                return
            last = now
            received = previous + int(data.get("downloaded_bytes") or 0)
            total = expected or (int(data.get("total_bytes") or data.get("total_bytes_estimate") or 0)
                                 if len(streams) == 1 else 0)
            emit(received=received, total=total, speed=int(data.get("speed") or 0))

        ydl.add_progress_hook(progress)
        for index, stream in enumerate(streams):
            # Fixed private filenames. No templates, paths, metadata files or
            # external postprocessors from the source or the user's settings.
            target = Path(f"track{index}.bin")
            ok, _ = ydl.dl(str(target), stream)
            if not ok or not target.is_file() or not target.stat().st_size:
                raise LinkError(UNAVAILABLE)
            previous += target.stat().st_size
        emit(finished=True, received=previous, total=previous)


if __name__ == "__main__":
    try:
        os.environ["YTDLP_NO_PLUGINS"] = "1"
        sys.addaudithook(_network_guard)
        fetch(normalize_link(json.loads(sys.stdin.readline()))[0])
    except Exception as error:
        # The friendly text is for the user; the detail goes to the server log only,
        # with any web addresses removed so signed links and the video URL never leak.
        detail = re.sub(r"https?://\S+", "<link>", f"{type(error).__name__}: {error}")
        emit(error=_friendly_error(error), detail=" ".join(detail.split())[:600])
        sys.exit(1)
