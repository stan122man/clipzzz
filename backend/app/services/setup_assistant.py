"""First-run welcome for people who install Clipzzz with the installer.

It checks the PC, links the person's own AI subscription and shows where
episodes go and where finished clips appear. Every step runs hidden in the
background - no terminal windows - and the page polls `status()`:

* ChatGPT: the Codex sign-in tool ships inside Clipzzz; `codex login` opens
  the browser and finishes on its own.
* Claude: Claude Code's official installer, then `claude auth login`, which
  also finishes in the browser.
"""
from __future__ import annotations

import json
import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import re
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import urlsplit

from ..config import AppConfig
from ..domain import canonical_json
from . import claude_runner
from .templates import validate_template_config

CLAUDE_INSTALL_COMMAND = "irm https://claude.ai/install.ps1 | iex"
TASK_TIMEOUT_S = 15 * 60
STATUS_CACHE_S = 4.0
MIN_FREE_GB = 30
_URL = re.compile(r"https://[^\s\"'<>]+")
_BAD_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# Starting looks for a new show's brand template — clean, universal presets
# tailored for anyone (fonts, sizes, colours and layouts are all editable).
LOOKS = ("podcast", "stand-up", "tv-show", "general")
LOOK_LABELS = {
    "podcast": "Podcast",
    "stand-up": "Stand-up comedy",
    "tv-show": "TV show",
    "general": "TV show",
}
# Profile settings that belong to a look (names, folders and history stay the show's own).
_LOOK_PROFILE_KEYS = ("preferred_duration", "ranking", "caption_theme", "default_layout", "tracking", "timing", "style_rubric")

_STARTER_PODCAST_PROFILE: dict[str, Any] = {
    "preferred_duration": {"min_seconds": 20, "target_seconds": 55, "max_seconds": 120},
    "ranking": {
        "instructions": "Find complete podcast stories, sharp back-and-forth banter, strong opinions, and genuine laugh reactions that work standalone with a clear hook and payoff.",
        "weights": {"hook": 0.24, "clarity": 0.22, "payoff": 0.24, "context": 0.14, "relevance": 0.16},
    },
    "default_layout": {"mode": "split_50_50", "x": 0.5, "y": 0.45, "zoom": 1.0},
    "timing": {"setup_padding_ms": 600, "ending_padding_ms": 1100, "preserve_reaction": True},
}

_STARTER_PODCAST_TEMPLATE: dict[str, Any] = {
    "schema_version": 1,
    "output": {"format": "portrait_9_16", "width": 1080, "height": 1920, "fps": 30},
    "captions": {
        "font_family": "Arial Black",
        "font_size": 64,
        "primary_color": "#FFFFFF",
        "highlight_color": "#59E1FF",
        "outline_color": "#0B0E14",
        "outline_width": 6,
        "vertical_position": 54,
        "uppercase": False,
        "max_words_per_card": 4,
        "animation": "highlight",
        "animation_duration_ms": 120,
        "animation_intensity": 1.08,
    },
    "layout": {"mode": "split_50_50", "allowed_modes": ["split_50_50", "center", "background"], "x": 0.5, "y": 0.45, "zoom": 1.0},
    "export": {"quality_crf": 19, "folder_template": "{profile}/{source}", "filename_template": "{candidate}.mp4"},
}

_STARTER_STANDUP_PROFILE: dict[str, Any] = {
    "preferred_duration": {"min_seconds": 15, "target_seconds": 50, "max_seconds": 120},
    "ranking": {
        "instructions": "Find complete stand-up jokes, crowd-work exchanges, and story bits with a crisp premise, build-up, punchline, and room to let the audience laugh land.",
        "weights": {"hook": 0.26, "clarity": 0.20, "payoff": 0.28, "context": 0.10, "relevance": 0.16},
    },
    "default_layout": {"mode": "center_crop", "x": 0.5, "y": 0.46, "zoom": 1.0},
    "timing": {"setup_padding_ms": 500, "ending_padding_ms": 1300, "preserve_reaction": True},
}

_STARTER_STANDUP_TEMPLATE: dict[str, Any] = {
    "schema_version": 1,
    "output": {"format": "portrait_9_16", "width": 1080, "height": 1920, "fps": 30},
    "captions": {
        "font_family": "Arial Black",
        "font_size": 68,
        "primary_color": "#FFFFFF",
        "highlight_color": "#FFE14A",
        "outline_color": "#000000",
        "outline_width": 6,
        "vertical_position": 72,
        "uppercase": False,
        "max_words_per_card": 3,
        "animation": "pop",
        "animation_duration_ms": 120,
        "animation_intensity": 1.12,
    },
    "layout": {"mode": "center", "allowed_modes": ["center", "background"], "x": 0.5, "y": 0.46, "zoom": 1.0},
    "export": {"quality_crf": 19, "folder_template": "{profile}/{source}", "filename_template": "{candidate}.mp4"},
}

_STARTER_TV_PROFILE: dict[str, Any] = {
    "preferred_duration": {"min_seconds": 20, "target_seconds": 65, "max_seconds": 150},
    "ranking": {
        "instructions": "Find complete standalone scenes with an instant hook, escalating tension or comedy, and a satisfying visual or verbal payoff.",
        "weights": {"hook": 0.24, "clarity": 0.20, "payoff": 0.24, "context": 0.16, "relevance": 0.16},
    },
    "default_layout": {"mode": "center_crop", "x": 0.5, "y": 0.5, "zoom": 1.0},
    "timing": {"setup_padding_ms": 500, "ending_padding_ms": 900, "preserve_reaction": True},
}

_STARTER_TV_TEMPLATE: dict[str, Any] = {
    "schema_version": 1,
    "output": {"format": "portrait_9_16", "width": 1080, "height": 1920, "fps": 30},
    "captions": {
        "font_family": "Arial Black",
        "font_size": 62,
        "primary_color": "#FFFFFF",
        "highlight_color": "#6EE7B7",
        "outline_color": "#000000",
        "outline_width": 5,
        "vertical_position": 72,
        "uppercase": True,
        "max_words_per_card": 3,
        "animation": "highlight",
        "animation_duration_ms": 120,
        "animation_intensity": 1.08,
    },
    "layout": {"mode": "center", "allowed_modes": ["center", "background", "split_50_50"], "x": 0.5, "y": 0.5, "zoom": 1.0},
    "export": {"quality_crf": 19, "folder_template": "{profile}/{source}", "filename_template": "{candidate}.mp4"},
}


def _look_configs(look: str) -> tuple[dict[str, Any], dict[str, Any]]:
    if look == "stand-up":
        return _STARTER_STANDUP_PROFILE, _STARTER_STANDUP_TEMPLATE
    if look == "podcast":
        return _STARTER_PODCAST_PROFILE, _STARTER_PODCAST_TEMPLATE
    return _STARTER_TV_PROFILE, _STARTER_TV_TEMPLATE


class SetupError(RuntimeError):
    pass


class _Task:
    """One hidden helper process (a sign-in or an install) and what it printed."""

    def __init__(self, command: list[str], env: Optional[dict[str, str]] = None) -> None:
        self.command = command
        self.state = "running"
        self.url: Optional[str] = None
        self.message = ""
        self.lines: list[str] = []
        self.started = time.time()
        self.noticed_end = False
        self.process = subprocess.Popen(
            command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            env=env, creationflags=_NO_WINDOW, text=True, encoding="utf-8", errors="replace",
        )
        threading.Thread(target=self._follow, name="stanley-setup-task", daemon=True).start()

    def _follow(self) -> None:
        assert self.process.stdout
        for raw in self.process.stdout:
            line = raw.strip()
            if not line:
                continue
            self.lines = (self.lines + [line])[-40:]
            found = _URL.search(line)
            # The sign-in page, not the local callback address the tools also print
            # (the sign-in link itself carries that address, encoded, as a parameter).
            if found and not self.url and urlsplit(found.group(0)).hostname not in {"localhost", "127.0.0.1"}:
                self.url = found.group(0).rstrip(".,)")
        code = self.process.wait()
        if self.state == "running":
            self.state = "done" if code == 0 else "failed"
            if code != 0:
                self.message = " ".join(self.lines[-3:])[-400:] or f"It stopped with code {code}."

    def view(self) -> dict[str, Any]:
        if self.state == "running" and time.time() - self.started > TASK_TIMEOUT_S:
            self.cancel("This took too long and was stopped. Please try again.")
        return {"state": self.state, "url": self.url, "message": self.message}

    def cancel(self, message: str = "") -> None:
        if self.process.poll() is None:
            self.process.kill()
        self.state = "failed"
        self.message = message


class SetupAssistant:
    def __init__(self, config: AppConfig, *, codex_status: Callable[[], dict[str, Any]],
                 codex_binary: Callable[[], str], db: Any = None) -> None:
        self.config = config
        self.codex_status = codex_status
        self.codex_binary = codex_binary
        self.db = db
        self.state_file = config.data_dir / "setup.json"
        self.tasks: dict[str, _Task] = {}
        self._lock = threading.Lock()
        self._cache: dict[str, tuple[float, Any]] = {}
        self._cache_locks: dict[str, threading.Lock] = {}

    # -- state ---------------------------------------------------------------
    def _saved(self) -> dict[str, Any]:
        try:
            return json.loads(self.state_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def completed(self) -> bool:
        return bool(self._saved().get("completed_at"))

    def set_completed(self, completed: bool) -> dict[str, Any]:
        data = self._saved()
        if completed:
            data["completed_at"] = datetime.now(timezone.utc).isoformat()
        else:
            data.pop("completed_at", None)
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        self.state_file.write_text(json.dumps(data, indent=1), encoding="utf-8")
        return {"completed": completed}

    def _cached(self, key: str, compute: Callable[[], Any], ttl: float = STATUS_CACHE_S) -> Any:
        stamp, value = self._cache.get(key, (0.0, None))
        if time.time() - stamp < ttl and value is not None:
            return value
        with self._lock:
            key_lock = self._cache_locks.setdefault(key, threading.Lock())
        with key_lock:
            stamp, value = self._cache.get(key, (0.0, None))
            if time.time() - stamp < ttl and value is not None:
                return value
            value = compute()
            self._cache[key] = (time.time(), value)
            return value

    # -- checks --------------------------------------------------------------
    def pc(self) -> dict[str, Any]:
        def check() -> dict[str, Any]:
            gpu = None
            smi = shutil.which("nvidia-smi")
            if smi:
                try:
                    result = subprocess.run([smi, "--query-gpu=name", "--format=csv,noheader"], capture_output=True,
                                            text=True, timeout=4, creationflags=_NO_WINDOW)
                    gpu = (result.stdout or "").strip().splitlines()[0].strip() if result.returncode == 0 and result.stdout.strip() else None
                except (OSError, subprocess.SubprocessError, IndexError):
                    gpu = None
            folder = self.config.data_dir if self.config.data_dir.exists() else Path.home()
            try:
                free_gb = shutil.disk_usage(folder).free / 1e9
            except OSError:
                free_gb = 0.0
            return {"nvidia_gpu": gpu, "free_gb": round(free_gb, 1), "drive": Path(folder).anchor,
                    "enough_space": free_gb >= MIN_FREE_GB, "min_free_gb": MIN_FREE_GB}
        return self._cached("pc", check, ttl=300.0)

    def folders(self) -> dict[str, str]:
        result = {}
        for key, path in (("episodes", self.config.episode_library_dir), ("clips", self.config.output_dir)):
            if path is None:
                continue
            try:
                Path(path).mkdir(parents=True, exist_ok=True)
            except OSError:
                pass
            result[key] = str(path)
        return result

    def chatgpt_connected(self, fresh: bool = False) -> Optional[bool]:
        """True/False once Codex answers; None while it can't be reached."""
        def check() -> dict[str, Any]:
            try:
                return {"state": self.codex_status().get("auth_state")}
            except Exception:  # noqa: BLE001 - an unreachable check is not "signed out"
                return {"state": "unavailable"}
        if fresh:
            self._cache.pop("chatgpt", None)
        state = self._cached("chatgpt", check)["state"]
        return True if state == "connected" else False if state == "signed_out" else None

    def claude_status(self) -> dict[str, Any]:
        def check() -> dict[str, Any]:
            binary = claude_runner.claude_binary()
            if not binary:
                return {"installed": False, "connected": False}
            try:
                result = subprocess.run(
                    [binary, "auth", "status", "--json"],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=8,
                    creationflags=_NO_WINDOW,
                    stdin=subprocess.DEVNULL,
                )
                info = json.loads(result.stdout or "{}")
                return {"installed": True, "connected": bool(info.get("loggedIn")),
                        "plan": info.get("subscriptionType") if info.get("loggedIn") else None}
            except (OSError, subprocess.SubprocessError, ValueError):
                return {"installed": True, "connected": False}
        return self._cached("claude", check)

    def warm_cache(self) -> None:
        """Pre-populate slow PC and CLI checks in the background right after startup."""
        with ThreadPoolExecutor(max_workers=3, thread_name_prefix="setup-warm") as pool:
            futures = (pool.submit(self.pc), pool.submit(self.claude_status), pool.submit(self.chatgpt_connected))
            for fut in futures:
                try:
                    fut.result()
                except Exception:  # noqa: BLE001 - best-effort warmup only
                    pass

    def status(self) -> dict[str, Any]:
        # A sign-in or install that just ended changes the answer: check again now.
        for key, cache_key in (("chatgpt", "chatgpt"), ("claude-install", "claude"), ("claude-login", "claude")):
            task = self.tasks.get(key)
            if task and task.view()["state"] != "running" and not task.noticed_end:
                task.noticed_end = True
                self._cache.pop(cache_key, None)
        with ThreadPoolExecutor(max_workers=3, thread_name_prefix="setup-check") as pool:
            pc_fut = pool.submit(self.pc)
            claude_fut = pool.submit(self.claude_status)
            chatgpt_fut = pool.submit(self.chatgpt_connected)
            pc_info = pc_fut.result()
            claude = claude_fut.result()
            chatgpt_ok = chatgpt_fut.result()
        return {
            "offer": bool(self.config.setup_wizard) and not self.completed(),
            "completed": self.completed(),
            "pc": pc_info,
            "folders": self.folders(),
            "shows": self.shows(),
            "chatgpt": {"connected": chatgpt_ok, "task": self._task_view("chatgpt")},
            "claude": {**claude, "install_task": self._task_view("claude-install"),
                       "sign_in_task": self._task_view("claude-login")},
        }

    # -- actions -------------------------------------------------------------
    def _task_view(self, key: str) -> Optional[dict[str, Any]]:
        task = self.tasks.get(key)
        return task.view() if task else None

    def _start(self, key: str, command: list[str], env: Optional[dict[str, str]] = None) -> dict[str, Any]:
        with self._lock:
            current = self.tasks.get(key)
            if current and current.view()["state"] == "running":
                return current.view()
            try:
                self.tasks[key] = _Task(command, env)
            except OSError as exc:
                raise SetupError(f"Could not start: {exc}") from exc
            return self.tasks[key].view()

    def start_chatgpt_sign_in(self) -> dict[str, Any]:
        binary = self.codex_binary()
        if not binary:
            raise SetupError("The ChatGPT sign-in tool is missing. Reinstall Clipzzz.")
        self._cache.pop("chatgpt", None)
        return self._start("chatgpt", [binary, "login"])

    def start_claude_install(self) -> dict[str, Any]:
        if claude_runner.claude_binary():
            return {"state": "done", "url": None, "message": ""}
        if os.name != "nt":
            raise SetupError("Install Claude Code from https://claude.com/claude-code, then come back.")
        self._cache.pop("claude", None)
        return self._start("claude-install", ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
                                              "-Command", CLAUDE_INSTALL_COMMAND])

    def start_claude_sign_in(self) -> dict[str, Any]:
        binary = claude_runner.claude_binary()
        if not binary:
            raise SetupError("Install Claude first.")
        self._cache.pop("claude", None)
        return self._start("claude-login", [binary, "auth", "login", "--claudeai"])

    def open_link(self, key: str) -> dict[str, Any]:
        """Open a running sign-in's own page again (only links the sign-in tool printed)."""
        task = self.tasks.get(key)
        if not task or not task.url:
            raise SetupError("The sign-in page is not ready yet. Wait a moment and try again.")
        import webbrowser

        webbrowser.open(task.url)
        return {"opened": True}

    def open_folder(self, which: str) -> dict[str, Any]:
        path = self.folders().get(which)
        if not path:
            raise SetupError("Unknown folder.")
        if os.name == "nt":
            os.startfile(path)  # type: ignore[attr-defined]  # noqa: S606 - opens Explorer on Clipzzz's own folder
        else:
            subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", path])
        return {"opened": path}

    def shows(self) -> list[dict[str, Any]]:
        if self.db is None:
            return []
        result = []
        for row in self.db.query_all("SELECT id, name, config_json FROM page_profiles ORDER BY created_at, id"):
            try:
                look = json.loads(row.get("config_json") or "{}").get("setup_look")
            except ValueError:
                look = None
            result.append({"id": row["id"], "name": row["name"], "look": look})
        return result

    def apply_look(self, profile_id: str, look: str) -> dict[str, Any]:
        """Give a show one of the starting looks: its caption style, layout and clip-picking rules."""
        if look not in LOOKS:
            raise SetupError("Unknown look.")
        if self.db is None:
            raise SetupError("Library database is not available.")
        row = self.db.query_one("SELECT id, name, config_json, default_template_id FROM page_profiles WHERE id=?", (profile_id,))
        if not row:
            raise SetupError("That show no longer exists.")
        profile_look, template_look = _look_configs(look)
        try:
            config = json.loads(row.get("config_json") or "{}")
        except ValueError:
            config = {}
        for key in _LOOK_PROFILE_KEYS:
            if key in profile_look:
                if not (key == "ranking" and look == "general" and "ranking" in config):
                    config[key] = deepcopy(profile_look[key])
            elif not (key == "ranking" and look == "general"):
                config.pop(key, None)
        config["speaker_chunks"] = look == "podcast"
        config["setup_look"] = look
        template_id = row.get("default_template_id")
        template_name = f"{row['name']} — {LOOK_LABELS[look]} 9:16"
        template_json = canonical_json(validate_template_config(deepcopy(template_look)))
        with self.db.transaction() as connection:
            connection.execute("UPDATE page_profiles SET config_json=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                               (json.dumps(config), profile_id))
            if template_id:
                connection.execute("UPDATE clip_templates SET name=?, config_json=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                                   (template_name, template_json, template_id))
                revision = connection.execute("SELECT COALESCE(MAX(revision), 0) + 1 FROM clip_template_revisions WHERE template_id=?",
                                              (template_id,)).fetchone()[0]
                connection.execute(
                    "INSERT INTO clip_template_revisions(id,template_id,revision,name,config_json,actor,reason) VALUES (?,?,?,?,?,?,?)",
                    (uuid.uuid4().hex, template_id, revision, template_name, template_json, "human_ui", f"Setup: {LOOK_LABELS[look]} look"),
                )
        return {"profile_id": profile_id, "look": look, "template_id": template_id}

    def create_show(self, name: str, look: str = "general") -> dict[str, Any]:
        """A show is a folder in the episode library; Clipzzz turns it into a show with a starter template."""
        clean = " ".join(_BAD_NAME.sub(" ", str(name or "")).split()).strip(" .")
        if not clean or len(clean) > 60:
            raise SetupError("Give the show a name (up to 60 letters).")
        library = self.config.episode_library_dir
        if library is None:
            raise SetupError("No episode folder is set up.")
        folder = Path(library) / clean
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise SetupError(f"Could not create show folder: {exc}") from exc
        from .show_seed import create_folder_show, ensure_episode_folder_shows

        ensure_episode_folder_shows(self.db, Path(library))
        slug_row = None
        if self.db is not None:
            for row in self.db.query_all("SELECT id, name, config_json FROM page_profiles"):
                try:
                    config = json.loads(row.get("config_json") or "{}")
                except ValueError:
                    config = {}
                if config.get("episode_library_folder") == str(folder.resolve()) or row.get("name") == clean:
                    slug_row = row
                    break
        profile_id = slug_row["id"] if slug_row else None
        if profile_id is None and self.db is not None:
            # The folder scan skips names made only of filler words ("Clips",
            # "Videos", "Show"); a name typed here is always meant as a show.
            profile_id = create_folder_show(self.db, folder.resolve(), clean)[0]
        if profile_id and look in LOOKS and look != "general":
            self.apply_look(profile_id, look)
        return {"name": clean, "folder": str(folder), "profile_id": profile_id}
