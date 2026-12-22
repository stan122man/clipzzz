from __future__ import annotations

import asyncio
import json
import ipaddress
import math
import random
import re
import shutil
import struct
import os
import subprocess
import sys
import threading
import wave
from weakref import WeakValueDictionary
from .version_info import app_version
from .library_guard import install_from_env as _install_library_guard

# Clipzzz BETA shares the real library's files: make them read-only before anything runs.
_install_library_guard()
from .server_lease import library_server_lease
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, AsyncIterator, Callable, Literal, Optional
from uuid import uuid4

from fastapi import Body, FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from .media_response import MediaFileResponse
from pydantic import BaseModel, Field, field_validator

from .config import AppConfig
from .domain import ValidationError
from .frontend import Frontend
from .services.candidates import CandidateError
from .services.analytics import AnalyticsError
from .services.discovery import DiscoveryError
from .services.notifications import NotificationError
from .services.batches import BatchError
from .services.voice import VoiceCommandError
from .services.exports import ExportError
from .services.jobs import JobError
from .services.link_imports import LinkError, LinkImports
from .services.montages import MontageError
from .services.media import MediaError, resolve_local_media_path
from .services.codex_agent import CodexAgent, CodexAgentError
from .services import claude_runner, frontier_accounts, gemini_runner, grok_runner, model_catalog, usage_analytics
from .services.setup_assistant import SetupAssistant, SetupError
from .services.support import SupportError, SupportService
from .services.operations import OperationError, StudioOperations
from .services.timelines import RevisionConflict, TimelineError
from .services.templates import TemplateError
from .services.template_backups import TemplateBackupError
from .services.library_backups import LibraryBackupError
from .services.template_verification import TemplateVerificationError
from .services.fonts import FontError, MAX_CUSTOM_FONT_BYTES
from .services.transcription import TranscriptionError


def auto_clip_model(requested: Optional[str]) -> Optional[str]:
    """A requested model as a family that always runs its newest version, or None for the default."""
    catalog = model_catalog.catalog()
    return catalog.upgrade(requested) if catalog.is_supported(requested) else None


class ImportRequest(BaseModel):
    path: str
    profile_id: str = Field(min_length=1, max_length=200)
    template_id: Optional[str] = Field(default=None, min_length=1, max_length=200)
    auto_clip: bool = False
    model: Optional[str] = Field(default=None, max_length=64)


class VideoLinkRequest(BaseModel):
    url: str = Field(min_length=1, max_length=8192)
    profile_id: str = Field(min_length=1, max_length=200)
    template_id: Optional[str] = Field(default=None, min_length=1, max_length=200)
    mode: Literal["auto", "studio", "caption", "auto_reframe"] = "auto"
    model: Optional[str] = Field(default=None, max_length=64)


class PreviewSourceRange(BaseModel):
    sourceStart: float = Field(ge=0, allow_inf_nan=False)
    sourceEnd: float = Field(gt=0, allow_inf_nan=False)


class EditPreviewRequest(BaseModel):
    retry: bool = False
    segments: list[PreviewSourceRange] = Field(min_length=1, max_length=256)


class ActiveProfileRequest(BaseModel):
    profile_id: str = Field(min_length=1, max_length=200)


class ActiveSourceRequest(BaseModel):
    source_id: str = Field(min_length=1, max_length=200)


class AgentDraftRequest(BaseModel):
    profile_id: str = Field(min_length=1, max_length=200)
    text: str = Field(default="", max_length=4000)


class AgentTemplatePreferenceRequest(BaseModel):
    profile_id: str = Field(min_length=1, max_length=200)
    template_id: str = Field(min_length=1, max_length=200)


class DuplicateCheckRequest(BaseModel):
    path: str = Field(min_length=1, max_length=32767)


class SourceRelinkRequest(BaseModel):
    path: str = Field(min_length=1, max_length=32767)


class StatusRequest(BaseModel):
    status: str
    rejection_reason: Optional[str] = None
    reason: Optional[str] = None
    time_spent_ms: Optional[int] = Field(default=None, ge=0)


class ExportRequest(BaseModel):
    variant: Literal["edited", "original_16_9"] = "edited"
    quality: Optional[int] = Field(default=None, ge=12, le=35)
    resolution: Optional[Literal["720p", "1080p", "4k"]] = None
    draft: bool = False
    destination: Optional[str] = Field(default=None, min_length=1, max_length=255)


class ApprovedExportsRequest(BaseModel):
    fingerprint: str = Field(min_length=64, max_length=64)
    template_id: Optional[str] = Field(default=None, min_length=1, max_length=200)


class MontageRequest(BaseModel):
    profile_id: str = Field(min_length=1, max_length=200)
    title: str = Field(default="Montage", max_length=200)
    candidate_ids: list[str] = Field(min_length=2, max_length=60)
    auto_direct: bool = True


class MontageExtendRequest(BaseModel):
    before_s: float = Field(default=0.0, ge=0.0, le=120.0)
    after_s: float = Field(default=0.0, ge=0.0, le=120.0)


class AgentRequest(BaseModel):
    text: str
    use_ollama: bool = False
    source_ids: list[str] = Field(default_factory=list, max_length=50)
    profile_id: str = Field(min_length=1, max_length=200)
    candidate_id: Optional[str] = Field(default=None, max_length=200)
    template_id: Optional[str] = Field(default=None, max_length=200)


class EditorChatContext(BaseModel):
    candidate_id: str = Field(min_length=1, max_length=200)
    expected_revision: int = Field(ge=1)
    source_time: float = Field(ge=0, allow_inf_nan=False)
    clip_time: float = Field(ge=0, allow_inf_nan=False)
    selected_scene_ids: list[str] = Field(default_factory=list, max_length=200)


class CodexChatRequest(BaseModel):
    profile_id: str = Field(min_length=1, max_length=200)
    template_id: Optional[str] = Field(default=None, min_length=1, max_length=200)
    message: str = Field(min_length=1, max_length=20000)
    session_id: Optional[str] = Field(default=None, max_length=64)
    model: Optional[str] = Field(default=None, max_length=100)
    thinking: Optional[Literal["none", "minimal", "low", "medium", "high", "xhigh", "max", "normal", "think", "hard"]] = None
    editor_context: Optional[EditorChatContext] = None
    import_job_id: Optional[str] = Field(default=None, min_length=1, max_length=100)


class AgentTimelineRequest(BaseModel):
    timeline: dict[str, Any]
    expected_revision: Optional[int] = Field(default=None, ge=1)
    # Agents write sentence-length change reasons; clamp instead of rejecting so
    # a wordy but valid edit never costs an extra round-trip.
    reason: str = Field(default="Codex edit", min_length=1)
    # merge=true overlays only the provided top-level fields onto the current
    # revision, so partial agent edits cannot clobber the rest of the timeline.
    merge: bool = False

    @field_validator("reason")
    @classmethod
    def _clamp_reason(cls, value: str) -> str:
        return value[:500]


class AudioLevelRange(BaseModel):
    start: float = Field(ge=0)
    end: float = Field(gt=0)


class AudioLevelsRequest(BaseModel):
    # The open editor passes its current trim and volume; agents omit it and
    # the saved timeline is measured.
    timeline: Optional[dict[str, Any]] = None
    target_lufs: Optional[float] = Field(default=None, ge=-24, le=-9)
    ranges: Optional[list[AudioLevelRange]] = Field(default=None, max_length=60)


class BatchRequest(BaseModel):
    source_ids: list[str] = Field(min_length=1, max_length=50)
    profile_id: str = Field(min_length=1, max_length=200)
    name: Optional[str] = Field(default=None, max_length=140)
    target_stage: Literal["proxy", "transcript", "candidates"] = "candidates"


class MomentIndexSaveRequest(BaseModel):
    source_id: str = Field(min_length=1, max_length=200)
    profile_id: str = Field(min_length=1, max_length=200)
    moments: list[dict[str, Any]] = Field(min_length=1, max_length=60)
    model: Optional[str] = Field(default=None, max_length=80)


class MomentStatusRequest(BaseModel):
    status: Literal["rejected", "available"]
    reason: str = Field(default="", max_length=200)


class MomentIndexQueueRequest(BaseModel):
    profile_id: str = Field(min_length=1, max_length=200)
    source_ids: Optional[list[str]] = Field(default=None, max_length=50)
    model: Optional[str] = Field(default=None, max_length=80)


class ProcessRequest(BaseModel):
    profile_id: str = Field(min_length=1, max_length=200)
    template_id: Optional[str] = Field(default=None, min_length=1, max_length=200)
    model: Optional[str] = Field(default=None, max_length=64)


class CreateCandidateRequest(BaseModel):
    profile_id: str = Field(min_length=1, max_length=200)
    template_id: Optional[str] = Field(default=None, min_length=1, max_length=200)
    start: float = Field(ge=0)
    end: float = Field(gt=0)
    # Sent by the AI editor's create_clip: its own name for the moment and why
    # it picked it, and a flag so "Not funny" marks are respected.
    title: Optional[str] = Field(default=None, max_length=200)
    why: Optional[str] = Field(default=None, max_length=1000)
    agent: bool = False
    request_id: Optional[str] = Field(default=None, min_length=1, max_length=100)
    run_id: Optional[str] = Field(default=None, min_length=1, max_length=100)


class CropSuggestionRequest(BaseModel):
    profile_id: str = Field(min_length=1, max_length=200)


class CameraTrackingRequest(BaseModel):
    timeline: dict[str, Any]
    focus: Literal["auto", "face", "body"] | None = None
    movement_speed: Literal["locked", "smooth", "responsive"] | None = None


class SubjectSeed(BaseModel):
    x: float = Field(ge=0, le=1)
    y: float = Field(ge=0, le=1)
    width: float = Field(ge=0.03, le=0.9)
    height: float = Field(ge=0.03, le=0.9)


class SubjectTrackingRequest(BaseModel):
    timeline: dict[str, Any]
    scene_start: float = Field(ge=0)
    scene_end: float = Field(gt=0)
    seed_time: float | None = Field(default=None, ge=0)
    seed: SubjectSeed
    movement_speed: Literal["locked", "smooth", "responsive"] | None = None


class SpellingRequest(BaseModel):
    incorrect: str = Field(min_length=1, max_length=160)
    replacement: str = Field(min_length=1, max_length=160)


class SpeakerNameRequest(BaseModel):
    display_name: Optional[str] = Field(default=None, max_length=100)
    profile_id: Optional[str] = Field(default=None, max_length=200)
    remember_for_profile: bool = False


class SpeakerIdentifyRequest(BaseModel):
    expected_speakers: Optional[int] = Field(default=None, ge=2, le=12)
    start_s: Optional[float] = Field(default=None, ge=0, allow_inf_nan=False)
    end_s: Optional[float] = Field(default=None, gt=0, allow_inf_nan=False)


class VoiceoverGenerateRequest(BaseModel):
    script: str = Field(min_length=1, max_length=600)
    voice: Literal["Microsoft George", "Microsoft Hazel", "Microsoft Susan", "Microsoft Zira Desktop"] = "Microsoft George"
    stability: float = Field(default=0.55, ge=0, le=1)


class SoundEffectGenerateRequest(BaseModel):
    style: Literal["pop", "whoosh", "impact"] = "pop"


class TemplateRequest(BaseModel):
    profile_id: str
    name: str = Field(min_length=1, max_length=100)
    config: dict[str, Any]
    make_default: bool = False


class TemplateUpdateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    config: dict[str, Any]


class TemplateDuplicateRequest(BaseModel):
    name: Optional[str] = Field(default=None, max_length=100)
    make_default: bool = False


class TemplateCopyRequest(BaseModel):
    target_profile_id: str = Field(min_length=1, max_length=200)
    name: Optional[str] = Field(default=None, max_length=100)
    make_default: bool = False


class TemplateRolloutRequest(BaseModel):
    statuses: list[str] = Field(min_length=1, max_length=3)


class TemplateBackupRestoreRequest(BaseModel):
    target_profile_id: str = Field(min_length=1, max_length=200)
    make_default: bool = False


class AiTemplateGenerateRequest(BaseModel):
    reference_ids: list[str] = Field(default_factory=list, max_length=4)
    notes: str = Field(default="", max_length=2000)
    model: Optional[str] = Field(default=None, max_length=160)
    profile_id: Optional[str] = Field(default=None, max_length=200)
    previous_draft: Optional[dict[str, Any]] = None
    refinement: Optional[str] = Field(default=None, max_length=2000)


class ProfileCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    base_profile_id: Optional[str] = None
    preset_id: Optional[str] = Field(default=None, max_length=80)


class ProfileConfigUpdateRequest(BaseModel):
    config: dict[str, Any]


class LearningProposalApplyRequest(BaseModel):
    proposal_id: str = Field(min_length=24, max_length=24)


class PerformanceRequest(BaseModel):
    platform: str = Field(min_length=1, max_length=40)
    views: Optional[float] = Field(default=None, ge=0, le=1_000_000_000_000)
    likes: Optional[float] = Field(default=None, ge=0, le=1_000_000_000_000)
    comments: Optional[float] = Field(default=None, ge=0, le=1_000_000_000_000)
    shares: Optional[float] = Field(default=None, ge=0, le=1_000_000_000_000)
    saves: Optional[float] = Field(default=None, ge=0, le=1_000_000_000_000)
    average_watch_percent: Optional[float] = Field(default=None, ge=0, le=100)
    observed_at: Optional[str] = Field(default=None, max_length=80)


class MonitorCreateRequest(BaseModel):
    profile_id: str
    name: str = Field(min_length=1, max_length=120)
    kind: str = "rss_atom"
    locator: str = Field(min_length=1, max_length=2048)
    permission_basis: str
    check_interval_minutes: int = Field(default=360, ge=15, le=10080)


class SetupShowRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    look: str = Field(default="podcast", pattern="^(general|podcast|stand-up|tv-show)$")


class SetupLookRequest(BaseModel):
    profile_id: str = Field(min_length=1, max_length=200)
    look: str = Field(pattern="^(general|podcast|stand-up|tv-show)$")


class SetupFolderRequest(BaseModel):
    which: str = Field(pattern="^(episodes|clips)$")


class SetupLinkRequest(BaseModel):
    task: str = Field(pattern="^(chatgpt|claude-login)$")


class SupportReportRequest(BaseModel):
    description: str = Field(default="", max_length=8000)
    screenshot_id: Optional[str] = Field(default=None, max_length=40)
    recording_id: Optional[str] = Field(default=None, max_length=40)
    ai: bool = False


class SupportFixRequest(BaseModel):
    description: str = Field(default="", max_length=8000)


class SupportOpenRequest(BaseModel):
    path: str = Field(min_length=3, max_length=1000)


class SetupCompleteRequest(BaseModel):
    completed: bool = True


class MonitorEnabledRequest(BaseModel):
    enabled: bool


class DiscoveryLinkRequest(BaseModel):
    source_id: str = Field(min_length=1, max_length=200)


class NotificationReadRequest(BaseModel):
    ids: Optional[list[str]] = Field(default=None, max_length=200)


def _run_tk_picker(script: str, payload: dict[str, Any]) -> Optional[str]:
    """Run tkinter file/folder pickers in an isolated short-lived subprocess.

    Running Tk directly inside FastAPI's multi-threaded worker pool triggers
    Windows ``Tcl_AsyncDelete`` crashes when a second picker opens on a
    different thread. An isolated child process guarantees a fresh main thread.
    """
    env = os.environ.copy()
    for name in ("TCL_LIBRARY", "TK_LIBRARY"):  # another program's copy stops ours from opening
        env.pop(name, None)
    env["CLIPZZZ_PICKER_PAYLOAD"] = json.dumps(payload)
    env["PYTHONIOENCODING"] = "utf-8"  # Windows' own code page cannot print every file name
    completed = subprocess.run(
        # Under Clipzzz.exe, sys.executable is Clipzzz.exe itself: running that
        # reopens the app and prints nothing, which looks like a cancelled pick.
        [os.getenv("CLIPZZZ_PYTHON_EXE") or sys.executable, "-c", script],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=300,
        check=False,
        creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
    )
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "dialog failed").strip()
        raise RuntimeError(detail[:300])
    out = (completed.stdout or "").strip()
    return out or None


def _select_local_folder(initial_dir: Optional[str] = None) -> Optional[str]:
    try:
        initial: Optional[str] = None
        if initial_dir:
            candidate = Path(initial_dir).expanduser()
            if candidate.is_dir():
                initial = str(candidate)
        script = (
            "import json, os, tkinter as tk; from tkinter import filedialog; "
            "p = json.loads(os.environ['CLIPZZZ_PICKER_PAYLOAD']); "
            "root = tk.Tk(); root.withdraw(); root.attributes('-topmost', True); "
            "kw = {'title': p['title']}; "
            "kw.update({'initialdir': p['initialdir']} if p.get('initialdir') else {}); "
            "sel = filedialog.askdirectory(**kw); root.destroy(); "
            "print(sel or '', end='')"
        )
        selected = _run_tk_picker(script, {"title": "Choose export folder", "initialdir": initial})
        return str(Path(selected).resolve()) if selected else None
    except Exception as exc:
        raise OperationError(f"Windows folder picker is unavailable: {exc}") from exc


class FolderDialogRequest(BaseModel):
    initial_dir: Optional[str] = Field(default=None, max_length=500)


class OpenExportFolderRequest(BaseModel):
    path: Optional[str] = Field(default=None, max_length=500)


class FrontierAccountSelectRequest(BaseModel):
    provider: str = ""
    account_id: str = ""


class FrontierAccountCreateRequest(BaseModel):
    provider: str = ""
    label: str = ""
    sign_in: bool = True


class FrontierSignInRequest(BaseModel):
    provider: str = ""
    account_id: str = ""


class FrontierInstallRequest(BaseModel):
    provider: str = ""


class FrontierApiKeyRequest(BaseModel):
    provider: str = ""
    api_key: Optional[str] = None
    clear: bool = False


class FrontierApiKeyTestRequest(BaseModel):
    provider: str = ""
    api_key: Optional[str] = None


class LocalLlmSaveRequest(BaseModel):
    custom_url: str = ""
    api_key: Optional[str] = None
    clear_api_key: bool = False


class LocalLlmTestRequest(BaseModel):
    url: str = ""
    api_key: Optional[str] = None


_SCENE_CUT_LOCKS_GUARD = threading.Lock()
_SCENE_CUT_LOCKS: WeakValueDictionary[str, threading.Lock] = WeakValueDictionary()


def _select_local_media() -> Optional[str]:
    try:
        script = (
            "import json, os, tkinter as tk; from tkinter import filedialog; "
            "p = json.loads(os.environ['CLIPZZZ_PICKER_PAYLOAD']); "
            "root = tk.Tk(); root.withdraw(); root.attributes('-topmost', True); "
            "sel = filedialog.askopenfilename(title=p['title'], filetypes=[tuple(x) for x in p['filetypes']]); "
            "root.destroy(); print(sel or '', end='')"
        )
        return _run_tk_picker(script, {
            "title": "Choose authorised source media",
            "filetypes": [
                ["Video files", "*.mp4 *.mov *.mkv *.webm"],
                ["All files", "*.*"],
            ],
        })
    except Exception as exc:
        raise OperationError(f"Windows file dialog is unavailable: {exc}") from exc


EDITOR_MEDIA_EXTENSIONS = {
    ".png": "image",
    ".jpg": "image",
    ".jpeg": "image",
    ".webp": "image",
    ".mp4": "video",
    ".mov": "video",
    ".webm": "video",
    ".mp3": "audio",
    ".wav": "audio",
    ".m4a": "audio",
    ".aac": "audio",
}


# Small, deterministic, royalty-free loops bundled by synthesis rather than
# copied from a third-party catalogue. They make the local editor's Music tab
# useful offline and avoid creating any licensing ambiguity for exported clips.
MUSIC_CATALOGUE: tuple[dict[str, Any], ...] = (
    {"id": "neon-drive", "name": "Neon Drive", "category": "Upbeat", "mood": "Energetic pulse", "bpm": 112, "color": "#a95cff", "roots": (45, 41, 48, 43), "mode": "pulse"},
    {"id": "quiet-focus", "name": "Quiet Focus", "category": "Ambient", "mood": "Soft and thoughtful", "bpm": 76, "color": "#53b9d9", "roots": (48, 45, 41, 43), "mode": "ambient"},
    {"id": "comedy-bounce", "name": "Comedy Bounce", "category": "Comedy", "mood": "Playful and light", "bpm": 104, "color": "#f1b84b", "roots": (48, 55, 53, 55), "mode": "playful"},
    {"id": "dark-tension", "name": "Dark Tension", "category": "Cinematic", "mood": "Low dramatic suspense", "bpm": 72, "color": "#de5b68", "roots": (38, 38, 41, 36), "mode": "dark"},
    {"id": "warm-story", "name": "Warm Story", "category": "Ambient", "mood": "Human and reflective", "bpm": 88, "color": "#df8b54", "roots": (48, 43, 45, 41), "mode": "warm"},
    {"id": "victory-pulse", "name": "Victory Pulse", "category": "Upbeat", "mood": "Bright and motivational", "bpm": 120, "color": "#75c86f", "roots": (48, 45, 53, 55), "mode": "victory"},
)


def _select_local_editor_media() -> Optional[str]:
    """Use a human-controlled picker instead of accepting arbitrary UI paths."""

    try:
        script = (
            "import json, os, tkinter as tk; from tkinter import filedialog; "
            "p = json.loads(os.environ['CLIPZZZ_PICKER_PAYLOAD']); "
            "root = tk.Tk(); root.withdraw(); root.attributes('-topmost', True); "
            "sel = filedialog.askopenfilename(title=p['title'], filetypes=[tuple(x) for x in p['filetypes']]); "
            "root.destroy(); print(sel or '', end='')"
        )
        return _run_tk_picker(script, {
            "title": "Add media to Clipzzz",
            "filetypes": [
                ["Supported media", "*.png *.jpg *.jpeg *.webp *.mp4 *.mov *.webm *.mp3 *.wav *.m4a *.aac"],
                ["Images", "*.png *.jpg *.jpeg *.webp"],
                ["Videos", "*.mp4 *.mov *.webm"],
                ["Audio", "*.mp3 *.wav *.m4a *.aac"],
            ],
        })
    except Exception as exc:
        raise OperationError(f"Windows file dialog is unavailable: {exc}") from exc


def _editor_media_payload(path: Path) -> dict[str, Any]:
    stat = path.stat()
    return {
        "id": path.name,
        "name": path.name,
        "kind": EDITOR_MEDIA_EXTENSIONS[path.suffix.lower()],
        "asset": str(path.resolve()),
        "url": f"/api/broll/{path.name}",
        "size_bytes": stat.st_size,
        "modified_at": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(),
    }


_EDITOR_MEDIA_LOCK = threading.Lock()
_EDITOR_WINDOWS_RESERVED = frozenset({
    "con", "prn", "aux", "nul",
    *(f"com{n}" for n in range(1, 10)),
    *(f"lpt{n}" for n in range(1, 10)),
})


def _editor_media_target(cache_dir: Path, filename: str, *, reserve: bool = False) -> Path:
    suffix = Path(filename).suffix.lower()
    if suffix not in EDITOR_MEDIA_EXTENSIONS:
        raise OperationError("Choose a supported image, video, or audio file")
    target_dir = cache_dir / "broll"
    target_dir.mkdir(parents=True, exist_ok=True)
    safe_stem = re.sub(r"[^A-Za-z0-9._-]+", "-", Path(filename).stem).strip("-._ ") or "media"
    if safe_stem.split(".", 1)[0].rstrip(" ").lower() in _EDITOR_WINDOWS_RESERVED:
        safe_stem = f"_{safe_stem}"
    with _EDITOR_MEDIA_LOCK:
        target = target_dir / f"{safe_stem}{suffix}"
        counter = 2
        while True:
            if not target.exists() and not target.with_suffix(target.suffix + ".partial").exists():
                if not reserve:
                    return target
                try:
                    fd = os.open(str(target), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                    os.close(fd)
                    return target
                except FileExistsError:
                    pass
            target = target_dir / f"{safe_stem}-{counter}{suffix}"
            counter += 1


def _import_editor_media(cache_dir: Path, selected_path: str) -> dict[str, Any]:
    source = Path(selected_path).expanduser().resolve()
    if not source.is_file():
        raise OperationError("The selected media file is no longer available")
    if source.stat().st_size > 2 * 1024 * 1024 * 1024:
        raise OperationError("Added media must be smaller than 2 GB")
    target = _editor_media_target(cache_dir, source.name)
    shutil.copy2(source, target)
    return _editor_media_payload(target)


def _generate_voiceover(cache_dir: Path, script: str, voice_name: str, stability: float) -> dict[str, Any]:
    """Render a bounded local Windows SAPI voice into Clipzzz's media library."""

    target_dir = cache_dir / "broll"
    target_dir.mkdir(parents=True, exist_ok=True)
    token = uuid4().hex[:12]
    text_path = target_dir / f"voiceover-{token}.txt"
    wave_path = target_dir / f"voiceover-{token}.wav"
    text_path.write_text(script.strip(), encoding="utf-8")
    command = (
        "$text=[IO.File]::ReadAllText($env:CLIPZZZ_TTS_TEXT);"
        "Add-Type -AssemblyName System.Speech;"
        "$speaker=New-Object System.Speech.Synthesis.SpeechSynthesizer;"
        "$speaker.SelectVoice($env:CLIPZZZ_TTS_VOICE);"
        "$speaker.Rate=[int]$env:CLIPZZZ_TTS_RATE;"
        "$speaker.SetOutputToWaveFile($env:CLIPZZZ_TTS_WAVE);"
        "$speaker.Speak($text);$speaker.Dispose()"
    )
    # SAPI does not expose Opus' neural stability control. Use a deliberately
    # narrow speaking-rate change so the visible control still has a real,
    # predictable effect without producing an unnatural voice.
    rate = int(round((0.5 - stability) * 4))
    env = os.environ.copy()
    env["CLIPZZZ_TTS_TEXT"] = str(text_path)
    env["CLIPZZZ_TTS_WAVE"] = str(wave_path)
    env["CLIPZZZ_TTS_VOICE"] = voice_name
    env["CLIPZZZ_TTS_RATE"] = str(rate)
    try:
        completed = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            timeout=60,
            check=False,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
        if completed.returncode != 0 or not wave_path.is_file():
            detail = (completed.stderr or completed.stdout or "Windows speech generation failed").strip()
            raise OperationError(detail[:300])
        with wave.open(str(wave_path), "rb") as rendered:
            duration = rendered.getnframes() / max(1, rendered.getframerate())
        payload = _editor_media_payload(wave_path)
        payload["duration_seconds"] = duration
        return payload
    except (OSError, subprocess.SubprocessError, wave.Error) as exc:
        wave_path.unlink(missing_ok=True)
        raise OperationError(f"Local voice generation failed: {exc}") from exc
    finally:
        text_path.unlink(missing_ok=True)


def _generate_sound_effect(cache_dir: Path, style: str) -> dict[str, Any]:
    """Create a short, deterministic local edit sound without an external service."""

    target_dir = cache_dir / "broll"
    target_dir.mkdir(parents=True, exist_ok=True)
    token = uuid4().hex[:12]
    wave_path = target_dir / f"sfx-{style}-{token}.wav"
    duration = {"pop": .28, "whoosh": .62, "impact": .48}[style]
    sample_rate = 44_100
    random_source = random.Random(f"stanley-{style}")
    frames = bytearray()
    for index in range(int(duration * sample_rate)):
        t = index / sample_rate
        progress = t / duration
        if style == "pop":
            envelope = math.exp(-11 * progress)
            sample = math.sin(2 * math.pi * (820 - 420 * progress) * t) * envelope
        elif style == "whoosh":
            envelope = math.sin(math.pi * progress) ** 1.5
            noise = random_source.uniform(-1, 1)
            tone = math.sin(2 * math.pi * (180 + 760 * progress) * t)
            sample = (noise * .55 + tone * .45) * envelope * .68
        else:
            envelope = math.exp(-6 * progress)
            noise = random_source.uniform(-1, 1) * math.exp(-16 * progress)
            sample = (math.sin(2 * math.pi * (92 - 28 * progress) * t) * .86 + noise * .25) * envelope
        frames.extend(struct.pack("<h", int(max(-1, min(1, sample)) * 27_000)))
    try:
        with wave.open(str(wave_path), "wb") as rendered:
            rendered.setnchannels(1)
            rendered.setsampwidth(2)
            rendered.setframerate(sample_rate)
            rendered.writeframes(frames)
        payload = _editor_media_payload(wave_path)
        payload["duration_seconds"] = duration
        return payload
    except (OSError, wave.Error) as exc:
        wave_path.unlink(missing_ok=True)
        raise OperationError(f"Local sound effect generation failed: {exc}") from exc


def _midi_frequency(note: float) -> float:
    return 440.0 * (2.0 ** ((note - 69.0) / 12.0))


def _triangle(phase: float) -> float:
    return (2.0 / math.pi) * math.asin(math.sin(phase))


def _generate_music_loop(cache_dir: Path, track: dict[str, Any]) -> dict[str, Any]:
    """Synthesize one deterministic 16-second background-music loop."""

    target_dir = cache_dir / "music"
    target_dir.mkdir(parents=True, exist_ok=True)
    wave_path = target_dir / f"music-{track['id']}.wav"
    duration = 16.0
    sample_rate = 22_050
    if not wave_path.is_file():
        bpm = float(track["bpm"])
        roots = tuple(int(note) for note in track["roots"])
        mode = str(track["mode"])
        intervals = (0, 3, 7, 10) if mode in {"dark", "pulse"} else (0, 4, 7, 11)
        melody = (12, 7, 10, 7, 12, 14, 10, 7, 12, 7, 5, 7, 10, 7, 5, 2)
        frames = bytearray()
        for index in range(int(duration * sample_rate)):
            t = index / sample_rate
            beat = t * bpm / 60.0
            beat_phase = beat % 1.0
            half_phase = (beat * 2.0) % 1.0
            bar = int(beat // 4.0)
            root = roots[bar % len(roots)]
            fade = min(1.0, t / .28, (duration - t) / .28)

            chord = 0.0
            for offset in intervals:
                frequency = _midi_frequency(root + offset)
                chord += math.sin(2 * math.pi * frequency * t + offset * .07)
            chord /= len(intervals)
            bass_envelope = math.exp(-3.2 * beat_phase)
            bass = math.sin(2 * math.pi * _midi_frequency(root - 12) * t) * bass_envelope
            melody_note = root + melody[int(beat * 2.0) % len(melody)]
            melody_envelope = math.exp(-5.2 * half_phase)
            melody_phase = 2 * math.pi * _midi_frequency(melody_note) * t
            lead = (_triangle(melody_phase) if mode in {"playful", "warm"} else math.sin(melody_phase)) * melody_envelope
            kick = math.sin(2 * math.pi * (58 - 18 * beat_phase) * t) * math.exp(-13 * beat_phase)
            hat = math.sin(2 * math.pi * 6_300 * t + math.sin(t * 173.0) * 4.0) * math.exp(-22 * half_phase)

            if mode == "ambient":
                sample = chord * .34 + bass * .10 + lead * .07
            elif mode == "dark":
                drone = math.sin(2 * math.pi * _midi_frequency(root - 24) * t)
                sample = chord * .20 + drone * .22 + bass * .18 + kick * .08
            elif mode == "playful":
                sample = chord * .16 + bass * .14 + lead * .24 + kick * .10 + hat * .025
            elif mode == "warm":
                sample = chord * .24 + bass * .12 + lead * .15 + kick * .045
            elif mode == "victory":
                octave = math.sin(2 * math.pi * _midi_frequency(root + 12) * t)
                sample = chord * .20 + octave * .07 + bass * .17 + lead * .15 + kick * .16 + hat * .04
            else:
                sample = chord * .18 + bass * .18 + lead * .12 + kick * .17 + hat * .045
            sample = max(-1.0, min(1.0, sample * max(0.0, fade)))
            frames.extend(struct.pack("<h", int(sample * 25_500)))
        partial = wave_path.with_name(f".{wave_path.stem}-{uuid4().hex}.wav.partial")
        try:
            with wave.open(str(partial), "wb") as rendered:
                rendered.setnchannels(1)
                rendered.setsampwidth(2)
                rendered.setframerate(sample_rate)
                rendered.writeframes(frames)
            partial.replace(wave_path)
        except (OSError, wave.Error) as exc:
            partial.unlink(missing_ok=True)
            if not wave_path.is_file():
                raise OperationError(f"Local music generation failed: {exc}") from exc

    stat = wave_path.stat()
    return {
        "id": str(track["id"]),
        "name": str(track["name"]),
        "kind": "audio",
        "asset": str(wave_path.resolve()),
        "url": f"/api/music/{wave_path.name}",
        "size_bytes": stat.st_size,
        "modified_at": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(),
        "duration_seconds": duration,
        "category": str(track["category"]),
        "mood": str(track["mood"]),
        "bpm": int(track["bpm"]),
        "color": str(track["color"]),
    }


def _music_catalogue_entry(cache_dir: Path, track: dict[str, Any]) -> dict[str, Any]:
    target = cache_dir / "music" / f"music-{track['id']}.wav"
    stat = target.stat() if target.is_file() else None
    return {
        "id": str(track["id"]),
        "name": str(track["name"]),
        "kind": "audio",
        "asset": str(target.resolve()),
        "url": f"/api/music/{target.name}",
        "size_bytes": stat.st_size if stat else 0,
        "modified_at": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat() if stat else None,
        "duration_seconds": 16.0,
        "category": str(track["category"]),
        "mood": str(track["mood"]),
        "bpm": int(track["bpm"]),
        "color": str(track["color"]),
    }


def _music_catalogue(cache_dir: Path) -> list[dict[str, Any]]:
    return [_music_catalogue_entry(cache_dir, track) for track in MUSIC_CATALOGUE]


def _waveform_svg(payload: dict[str, Any]) -> str:
    peaks = [max(0.0, min(1.0, float(value))) for value in payload.get("peaks", [])]
    width, height = 1600, 180
    if not peaks:
        peaks = [0.0]
    center = height / 2
    upper = [
        f"{(index / max(1, len(peaks) - 1)) * width:.2f},{center - peak * (center - 3):.2f}"
        for index, peak in enumerate(peaks)
    ]
    lower = [
        f"{(index / max(1, len(peaks) - 1)) * width:.2f},{center + peak * (center - 3):.2f}"
        for index, peak in reversed(list(enumerate(peaks)))
    ]
    points = " ".join(upper + lower)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" preserveAspectRatio="none">'
        '<rect width="100%" height="100%" fill="transparent"/>'
        f'<polygon points="{points}" fill="#8aaa42" fill-opacity="0.78"/>'
        f'<line x1="0" y1="{center}" x2="{width}" y2="{center}" stroke="#d7e4b8" stroke-opacity="0.28"/>'
        "</svg>"
    )


def create_app(config: Optional[AppConfig] = None) -> FastAPI:
    runtime_config = config or AppConfig.from_env()

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        with library_server_lease(runtime_config.database_path):
            operations = StudioOperations(runtime_config)
            try:
                codex_agent = CodexAgent(runtime_config, operations)
                # Model pickers follow each provider's live list (refreshed in the background).
                model_catalog.configure(
                    runtime_config.data_dir / "model-catalog.json",
                    lambda: CodexAgent.list_codex_models(
                        frontier_accounts.codex_env_for_active_account(operations.db, runtime_config)
                    ),
                    model_catalog.list_claude_models,
                )
                operations.jobs.codex_auto_clip_runner = codex_agent.run_auto_clip
                operations.jobs.moment_index_runner = codex_agent.run_moment_index
                operations.jobs.clip_finisher = codex_agent.finish_clip
                # Montage renders finish undirected clips with the same deterministic
                # pipeline Auto Clip uses, so agent-picked moments get real cameras.
                operations.montages.direct_clip = codex_agent._direct_clip
                application.state.operations = operations
                application.state.setup = SetupAssistant(
                    runtime_config, codex_status=lambda: CodexAgent(runtime_config, operations).status(),
                    codex_binary=CodexAgent._codex_binary, db=operations.db,
                )
                if runtime_config.setup_wizard and not runtime_config.allow_fixture_sidecars and not application.state.setup.completed():
                    threading.Thread(target=application.state.setup.warm_cache, name="stanley-setup-warm", daemon=True).start()
                application.state.support = SupportService(
                    runtime_config, db=operations.db, repo_root=CodexAgent(runtime_config, operations).repo_root,
                    setup=application.state.setup, codex_binary=CodexAgent._codex_binary,
                    runtime_dir=Path(os.environ["STANLEY_RUNTIME_DIR"]) if os.environ.get("STANLEY_RUNTIME_DIR") else None,
                )
                from .services.image_maker import ImageMakerService
                application.state.image_maker = ImageMakerService(operations)
                application.state.link_imports = LinkImports(operations)
                operations.start()
                yield
            finally:
                for svc_name in ("link_imports", "support", "image_maker"):
                    svc = getattr(application.state, svc_name, None)
                    if svc is not None:
                        try:
                            svc.shutdown()
                        except Exception:
                            pass
                try:
                    operations.shutdown()
                except Exception:
                    pass

    application = FastAPI(title="Clipzzz", version=app_version(), lifespan=lifespan)
    application.state.config = runtime_config
    from .portrait_api import router as portrait_router
    application.include_router(portrait_router)
    from .story_api import router as story_router
    application.include_router(story_router)
    from .image_maker_api import router as image_maker_router
    application.include_router(image_maker_router)
    application.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=["127.0.0.1", "localhost", "[::1]", "testserver"],
    )
    # The app is served from this server (and the dev frontend reaches it through
    # Vite's same-origin proxy), so only the stock Vite address needs CORS. Any
    # other page - another local tool on its own port, or a website - is refused
    # in the middleware below.
    dev_origins = ["http://127.0.0.1:5173", "http://localhost:5173"]
    application.add_middleware(
        CORSMiddleware,
        allow_origins=dev_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type"],
    )

    _SECURITY_HEADERS: tuple[tuple[bytes, bytes], ...] = (
        (
            b"content-security-policy",
            (
                b"default-src 'self'; img-src 'self' data:; media-src 'self' blob:; "
                b"style-src 'self' 'unsafe-inline'; font-src 'self' data:; "
                b"connect-src 'self' http://127.0.0.1:5173 ws://127.0.0.1:5173; "
                b"object-src 'none'; base-uri 'self'; frame-ancestors 'none'"
            ),
        ),
        (b"x-frame-options", b"DENY"),
        (b"x-content-type-options", b"nosniff"),
        (b"referrer-policy", b"no-referrer"),
        (b"permissions-policy", b"microphone=(self)"),
    )
    _dev_origin_set = frozenset(dev_origins)

    class LocalOnlyAndSecurityHeadersMiddleware:
        """Pure ASGI middleware keeping Clipzzz loopback-only without BaseHTTPMiddleware overhead."""

        def __init__(self, asgi_app: Any) -> None:
            self.asgi_app = asgi_app

        async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
            if scope.get("type") != "http":
                await self.asgi_app(scope, receive, send)
                return

            client = scope.get("client")
            client_host = client[0] if client else ""
            local_client = client_host == "testclient"
            if not local_client:
                try:
                    addr = ipaddress.ip_address(client_host)
                    mapped = getattr(addr, "ipv4_mapped", None)
                    local_client = addr.is_loopback or (mapped is not None and mapped.is_loopback)
                except ValueError:
                    local_client = client_host.lower() == "localhost"
            if not local_client:
                response = JSONResponse(status_code=403, content={"detail": "Clipzzz accepts local clients only"})
                await response(scope, receive, send)
                return

            raw_headers = scope.get("headers") or ()
            header_map: dict[bytes, str] = {}
            for k, v in raw_headers:
                kl = k.lower()
                if kl in (b"origin", b"host", b"sec-fetch-site") and kl not in header_map:
                    header_map[kl] = v.decode("latin-1")

            origin = header_map.get(b"origin")
            method = str(scope.get("method") or "GET").upper()
            path = str(scope.get("path") or "")
            sec_fetch_site = header_map.get(b"sec-fetch-site", "").lower()

            if origin is not None:
                host = header_map.get(b"host", "").lower()
                if origin.lower() not in {f"http://{host}", f"https://{host}", *_dev_origin_set}:
                    response = JSONResponse(
                        status_code=403,
                        content={"detail": "Clipzzz accepts requests from its own window only"},
                    )
                    await response(scope, receive, send)
                    return
            elif (
                method not in {"GET", "HEAD", "OPTIONS"}
                and sec_fetch_site in {"cross-site", "same-site"}
            ) or (path.startswith("/api/") and sec_fetch_site == "cross-site"):
                response = JSONResponse(
                    status_code=403,
                    content={"detail": "Clipzzz accepts requests from its own window only"},
                )
                await response(scope, receive, send)
                return

            include_corp = not (origin and origin.lower() in _dev_origin_set)

            async def send_with_headers(message: dict[str, Any]) -> None:
                if message.get("type") == "http.response.start":
                    headers = list(message.get("headers") or ())
                    existing = {k.lower() for k, _ in headers}
                    for hk, hv in _SECURITY_HEADERS:
                        if hk not in existing:
                            headers.append((hk, hv))
                    if include_corp and b"cross-origin-resource-policy" not in existing:
                        headers.append((b"cross-origin-resource-policy", b"same-origin"))
                    message = {**message, "headers": headers}
                await send(message)

            await self.asgi_app(scope, receive, send_with_headers)

    application.add_middleware(LocalOnlyAndSecurityHeadersMiddleware)

    def operations(request: Request) -> StudioOperations:
        value = getattr(request.app.state, "operations", None)
        if value is None:
            raise HTTPException(503, "backend is still starting")
        return value

    async def service_error(_: Request, exc: Exception) -> JSONResponse:
        return JSONResponse(status_code=400, content={"detail": str(exc)})

    for error_type in (
        ValidationError,
        AnalyticsError,
        CodexAgentError,
        DiscoveryError,
        NotificationError,
        CandidateError,
        BatchError,
        VoiceCommandError,
        ExportError,
        JobError,
        LinkError,
        MediaError,
        MontageError,
        OperationError,
        TimelineError,
        TemplateError,
        FontError,
        TemplateBackupError,
        LibraryBackupError,
        TemplateVerificationError,
        TranscriptionError,
    ):
        application.add_exception_handler(error_type, service_error)

    async def revision_error(_: Request, exc: Exception) -> JSONResponse:
        return JSONResponse(status_code=409, content={
            "detail": str(exc), "code": "timeline_revision_conflict",
            "current_revision": getattr(exc, "current_revision", None),
            "expected_revision": getattr(exc, "expected_revision", None),
            "recovery_saved": getattr(exc, "recovery_saved", False),
        })

    application.add_exception_handler(RevisionConflict, revision_error)

    @application.get("/api/health")
    def health(request: Request) -> dict[str, Any]:
        from .library_guard import protected_roots
        result = operations(request).health()
        if protected_roots():  # Clipzzz BETA: the real library is read-only here
            result["library_guard"] = {"read_only_folders": len(protected_roots())}
        return result

    @application.get("/api/desktop/restart-readiness")
    def desktop_restart_readiness(request: Request) -> dict[str, Any]:
        # Read-only; desktop process management is never exposed to the page or MCP.
        from .services.codex_agent import active_chat_count
        ops = operations(request)
        jobs = ops.db.query_one("SELECT COUNT(*) AS n FROM processing_jobs WHERE status='running' OR (status='queued' AND COALESCE(pause_requested,0)=0)")["n"]
        portrait = ops.db.query_one("SELECT COUNT(*) AS n FROM portrait_jobs WHERE status IN ('running','queued')")["n"] if ops.db.query_one("SELECT name FROM sqlite_master WHERE type='table' AND name='portrait_jobs'") else 0
        chats = active_chat_count(ops.db.path)
        images = request.app.state.image_maker.active_count()
        recording = request.app.state.support.recording_active()
        importing = request.app.state.link_imports.active_id() is not None
        return {"safe": jobs + portrait + chats + images == 0 and not recording and not importing,
                "linkImport": importing,
                "jobs": jobs, "framing": portrait, "chats": chats, "images": images, "recording": recording}

    @application.get("/api/system/readiness")
    def system_readiness(
        request: Request,
        profile_id: Optional[str] = Query(default=None),
    ) -> dict[str, Any]:
        return operations(request).system_readiness(profile_id)

    @application.get("/api/bootstrap")
    def bootstrap(request: Request) -> Response:
        # Serialize directly with stdlib json to avoid Pydantic's heavyweight TypeAdapter
        # overhead on multi-megabyte libraries, and honor ETag/304 on unchanged polls.
        import hashlib

        payload = operations(request).bootstrap()
        if active_import := request.app.state.link_imports.active_id():
            payload["activeLinkImportId"] = active_import
        payload["setupOffer"] = bool(runtime_config.setup_wizard and not request.app.state.setup.completed())
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), default=str).encode("utf-8")
        etag = f'W/"{hashlib.blake2b(body, digest_size=12).hexdigest()}"'
        if request.headers.get("if-none-match") == etag:
            return Response(status_code=304, headers={"ETag": etag, "Cache-Control": "no-cache"})
        return Response(content=body, media_type="application/json", headers={"ETag": etag, "Cache-Control": "no-cache"})

    @application.get('/api/storage/playback')
    def playback_storage_status(request: Request):
        return operations(request).playback_storage.status()

    @application.put('/api/storage/playback')
    def playback_storage_limit(request: Request, limit_gb: int = Query(ge=10, le=500)):
        return operations(request).playback_storage.set_limit(limit_gb)

    @application.post('/api/storage/playback/clean')
    def playback_storage_clean(request: Request):
        return operations(request).playback_storage.cleanup()

    @application.post('/api/candidates/{candidate_id}/playback-lease')
    def playback_lease(candidate_id: str, request: Request):
        ops = operations(request)
        row = ops.db.query_one('SELECT source_id FROM clip_candidates WHERE id=?', (candidate_id,))
        if not row: raise HTTPException(404, 'Clip not found')
        ops.playback_storage.touch(row['source_id'])
        return {'protected': True}

    @application.put("/api/preferences/active-profile")
    def remember_active_profile(payload: ActiveProfileRequest, request: Request) -> dict[str, Any]:
        return operations(request).remember_active_profile(payload.profile_id)

    @application.put("/api/preferences/active-source")
    def remember_active_source(payload: ActiveSourceRequest, request: Request) -> dict[str, Any]:
        return operations(request).remember_active_source(payload.source_id)

    @application.get("/api/preferences/agent-draft")
    def agent_draft(
        request: Request,
        profile_id: str = Query(min_length=1, max_length=200),
    ) -> dict[str, Any]:
        return operations(request).agent_draft(profile_id)

    @application.put("/api/preferences/agent-draft")
    def remember_agent_draft(payload: AgentDraftRequest, request: Request) -> dict[str, Any]:
        return operations(request).remember_agent_draft(payload.profile_id, payload.text)

    @application.get("/api/preferences/agent-template")
    def agent_template_preference(
        request: Request,
        profile_id: str = Query(min_length=1, max_length=200),
    ) -> dict[str, Any]:
        return operations(request).agent_template_preference(profile_id)

    @application.put("/api/preferences/agent-template")
    def remember_agent_template(
        payload: AgentTemplatePreferenceRequest, request: Request
    ) -> dict[str, Any]:
        return operations(request).remember_agent_template(payload.profile_id, payload.template_id)

    @application.get("/api/agent/status")
    def agent_runtime_status(request: Request, refresh: bool = Query(default=False)) -> dict[str, Any]:
        return operations(request).agent_runtime_status(refresh)

    @application.get("/api/notifications")
    def list_notifications(request: Request, limit: int = Query(default=100, ge=1, le=200)) -> list[dict[str, Any]]:
        return operations(request).list_notifications(limit)

    @application.post("/api/notifications/read")
    def mark_notifications_read(payload: NotificationReadRequest, request: Request) -> dict[str, int]:
        return operations(request).mark_notifications_read(payload.ids)

    @application.get("/api/sources")
    def list_sources(request: Request) -> list[dict[str, Any]]:
        return operations(request).list_sources()

    @application.get("/api/episode-library")
    def list_episode_library(
        request: Request,
        profile_id: Optional[str] = Query(default=None, min_length=1, max_length=200),
    ) -> dict[str, Any]:
        return operations(request).list_episode_library(profile_id)

    @application.get("/api/sources/new")
    def list_new_sources(request: Request, created_after: Optional[str] = Query(default=None), limit: int = Query(default=20, ge=1, le=100)) -> list[dict[str, Any]]:
        return operations(request).list_new_sources(created_after, limit)

    @application.post("/api/sources/check-duplicate")
    def check_duplicate_source(payload: DuplicateCheckRequest, request: Request) -> dict[str, Any]:
        return operations(request).check_duplicate_source(payload.path)

    @application.get("/api/library/search")
    def search_library(
        request: Request,
        q: str = Query(min_length=1, max_length=200),
        profile_id: Optional[str] = Query(default=None),
        status: Optional[str] = Query(default=None),
        limit: int = Query(default=50, ge=1, le=100),
    ) -> dict[str, Any]:
        return operations(request).search_library(q, profile_id, status, limit)

    @application.get("/api/monitors")
    def list_monitors(request: Request, profile_id: Optional[str] = Query(default=None)) -> list[dict[str, Any]]:
        return operations(request).list_monitors(profile_id)

    @application.post("/api/monitors")
    def create_monitor(payload: MonitorCreateRequest, request: Request) -> dict[str, Any]:
        return operations(request).create_monitor(payload.profile_id, payload.name, payload.kind, payload.locator, payload.permission_basis, payload.check_interval_minutes)

    @application.put("/api/monitors/{monitor_id}/enabled")
    def set_monitor_enabled(monitor_id: str, payload: MonitorEnabledRequest, request: Request) -> dict[str, Any]:
        return operations(request).set_monitor_enabled(monitor_id, payload.enabled)

    @application.put("/api/monitors/{monitor_id}/schedule")
    def set_monitor_schedule(monitor_id: str, payload: MonitorEnabledRequest, request: Request) -> dict[str, Any]:
        return operations(request).set_monitor_schedule_enabled(monitor_id, payload.enabled)

    @application.post("/api/monitors/{monitor_id}/check")
    def check_monitor(monitor_id: str, request: Request) -> dict[str, Any]:
        return operations(request).check_monitor(monitor_id)

    @application.get("/api/discovered-items")
    def list_discovered_items(
        request: Request,
        monitor_id: Optional[str] = Query(default=None),
        profile_id: Optional[str] = Query(default=None),
        q: Optional[str] = Query(default=None, max_length=200),
        limit: int = Query(default=100, ge=1, le=200),
    ) -> list[dict[str, Any]]:
        return operations(request).list_discovered_items(monitor_id, profile_id, q, limit)

    @application.put("/api/discovered-items/{item_id}/source")
    def link_discovered_source(item_id: str, payload: DiscoveryLinkRequest, request: Request) -> dict[str, Any]:
        return operations(request).link_discovered_source(item_id, payload.source_id)

    @application.delete("/api/discovered-items/{item_id}/source")
    def unlink_discovered_source(item_id: str, request: Request) -> dict[str, Any]:
        return operations(request).unlink_discovered_source(item_id)

    @application.get("/api/templates")
    def list_templates(
        request: Request,
        profile_id: Optional[str] = Query(default=None),
        include_archived: bool = Query(default=False),
    ) -> list[dict[str, Any]]:
        return operations(request).list_templates(profile_id, include_archived)

    @application.post("/api/templates/{template_id}/archive")
    def archive_template(template_id: str, request: Request) -> dict[str, Any]:
        return operations(request).archive_template(template_id)

    @application.post("/api/templates/{template_id}/unarchive")
    def unarchive_template(template_id: str, request: Request) -> dict[str, Any]:
        return operations(request).unarchive_template(template_id)

    @application.get("/api/template-backups")
    def list_template_backups(request: Request) -> list[dict[str, Any]]:
        return operations(request).list_template_backups()

    @application.post("/api/templates/{template_id}/backup")
    def backup_template(template_id: str, request: Request) -> dict[str, Any]:
        return operations(request).backup_template(template_id)

    @application.post("/api/template-backups/{file_name}/restore")
    def restore_template_backup(file_name: str, payload: TemplateBackupRestoreRequest, request: Request) -> dict[str, Any]:
        return operations(request).restore_template_backup(file_name, payload.target_profile_id, payload.make_default)

    @application.post("/api/template-backups/open-folder")
    def open_template_backup_folder(request: Request) -> dict[str, bool]:
        operations(request).open_template_backup_folder()
        return {"opened": True}

    @application.get("/api/library-backups")
    def list_library_backups(request: Request) -> list[dict[str, Any]]:
        return operations(request).list_library_backups()

    @application.post("/api/library-backups")
    def backup_library(request: Request) -> dict[str, Any]:
        return operations(request).backup_library()

    @application.get("/api/library-backups/{file_name}/verify")
    def verify_library_backup(file_name: str, request: Request) -> dict[str, Any]:
        return operations(request).verify_library_backup(file_name)

    @application.post("/api/library-backups/open-folder")
    def open_library_backup_folder(request: Request) -> dict[str, bool]:
        operations(request).open_library_backup_folder()
        return {"opened": True}

    @application.get("/api/fonts")
    def list_fonts(request: Request) -> dict[str, Any]:
        return operations(request).list_fonts()

    async def _read_bounded_body(request: Request, max_bytes: int, too_large_message: str) -> bytes:
        raw_cl = request.headers.get("content-length")
        if raw_cl:
            try:
                declared = int(raw_cl)
            except ValueError as exc:
                raise HTTPException(400, "Invalid Content-Length header.") from exc
            if declared < 0:
                raise HTTPException(400, "Invalid Content-Length header.")
            if declared > max_bytes:
                raise HTTPException(413, too_large_message)
        buf = bytearray()
        async for chunk in request.stream():
            if len(buf) + len(chunk) > max_bytes:
                raise HTTPException(413, too_large_message)
            buf.extend(chunk)
        return bytes(buf)

    @application.post("/api/fonts/upload")
    async def upload_font(request: Request, filename: str = Query(min_length=1, max_length=255)) -> dict[str, Any]:
        body = await _read_bounded_body(request, MAX_CUSTOM_FONT_BYTES, "Custom fonts must be smaller than 25 MB")
        ops = operations(request)
        return {"font": await asyncio.to_thread(ops.import_font, filename, body)}

    @application.get("/api/fonts/custom/{font_id}")
    def custom_font(font_id: str, request: Request) -> FileResponse:
        path = operations(request).fonts.path(font_id)
        media_type = "font/otf" if path.suffix.lower() == ".otf" else "font/ttf"
        return FileResponse(path, media_type=media_type, filename=path.name)

    BRAND_LOGO_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}
    MAX_BRAND_LOGO_BYTES = 15 * 1024 * 1024

    @application.post("/api/brand-logos/upload")
    async def upload_brand_logo(request: Request, filename: str = Query(min_length=1, max_length=255)) -> dict[str, Any]:
        ext = Path(filename).suffix.lower()
        if ext not in BRAND_LOGO_TYPES:
            raise HTTPException(400, "Brand logos must be PNG, JPG, or WebP images.")
        body = await _read_bounded_body(request, MAX_BRAND_LOGO_BYTES, "Brand logos must be smaller than 15 MB.")
        if not body:
            raise HTTPException(400, "Uploaded logo file is empty.")
        logos_dir = (runtime_config.data_dir / "brand-logos").resolve()
        stored_name = f"logo-{uuid4().hex[:12]}{ext}"
        destination = (logos_dir / stored_name).resolve()
        if destination.parent != logos_dir:
            raise HTTPException(400, "Invalid logo filename.")

        def _write_logo() -> None:
            logos_dir.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(body)

        await asyncio.to_thread(_write_logo)
        return {
            "logo": {
                "filename": stored_name,
                "asset": str(destination),
                "url": f"/api/brand-logos/{stored_name}",
            }
        }

    @application.get("/api/brand-logos/{filename}")
    def serve_brand_logo(filename: str) -> FileResponse:
        ext = Path(filename).suffix.lower()
        media_type = BRAND_LOGO_TYPES.get(ext)
        if not media_type or Path(filename).name != filename:
            raise HTTPException(404, "Brand logo not found.")
        logos_dir = (runtime_config.data_dir / "brand-logos").resolve()
        path = (logos_dir / filename).resolve()
        if path.parent != logos_dir or not path.is_file():
            raise HTTPException(404, "Brand logo not found.")
        return FileResponse(path, media_type=media_type, filename=path.name)

    @application.post("/api/templates/ai-references/upload")
    async def upload_ai_template_reference(
        request: Request,
        filename: str = Query(min_length=1, max_length=255),
    ) -> dict[str, Any]:
        from .services import ai_template_builder

        ext = Path(filename).suffix.lower()
        if ext not in ai_template_builder.ALLOWED_REFERENCE_EXTENSIONS:
            raise HTTPException(400, "Upload PNG, JPG, WebP screenshots or MP4, MOV, MKV, WebM example reels.")
        max_bytes = (
            ai_template_builder.MAX_VIDEO_REFERENCE_BYTES
            if ext in ai_template_builder.VIDEO_EXTENSIONS
            else ai_template_builder.MAX_IMAGE_REFERENCE_BYTES
        )
        body = await _read_bounded_body(
            request,
            max_bytes,
            f"Reference file exceeds the {max_bytes // (1024 * 1024)} MB limit.",
        )
        try:
            ref = await asyncio.to_thread(ai_template_builder.save_reference_upload, runtime_config, filename, body)
        except ai_template_builder.TemplateBuilderError as exc:
            raise HTTPException(400, str(exc)) from exc
        return {"reference": ref}

    @application.get("/api/templates/ai-references/{ref_id}/preview")
    def serve_ai_template_reference_preview(ref_id: str) -> FileResponse:
        from .services import ai_template_builder

        try:
            path = ai_template_builder.get_reference_preview_path(runtime_config, ref_id)
        except ai_template_builder.TemplateBuilderError as exc:
            raise HTTPException(404, str(exc)) from exc
        return FileResponse(path, media_type="image/jpeg", filename=path.name)

    @application.post("/api/templates/ai-generate")
    async def generate_ai_template(
        payload: AiTemplateGenerateRequest,
        request: Request,
    ) -> dict[str, Any]:
        from .services import ai_template_builder

        ops = operations(request)
        try:
            return await ai_template_builder.generate_template_with_ai(
                config=runtime_config,
                db=ops.db,
                ops=ops,
                reference_ids=payload.reference_ids,
                notes=payload.notes,
                model=payload.model,
                profile_id=payload.profile_id,
                previous_draft=payload.previous_draft,
                refinement=payload.refinement,
            )
        except ai_template_builder.TemplateBuilderError as exc:
            raise HTTPException(400, str(exc)) from exc
        except TemplateError as exc:
            raise HTTPException(400, str(exc)) from exc
        except Exception as exc:
            raise HTTPException(502, f"AI template generation failed: {exc}") from exc

    @application.get("/api/templates/{template_id}/revisions")
    def list_template_revisions(template_id: str, request: Request) -> list[dict[str, Any]]:
        return operations(request).list_template_revisions(template_id)

    @application.get("/api/templates/{template_id}/compare/{other_template_id}")
    def compare_clip_templates(template_id: str, other_template_id: str, request: Request) -> dict[str, Any]:
        return operations(request).compare_clip_templates(template_id, other_template_id)

    @application.post("/api/templates/{template_id}/verify-render")
    def verify_clip_template(template_id: str, request: Request) -> dict[str, Any]:
        return operations(request).verify_clip_template(template_id)

    @application.get("/api/templates/{template_id}/verification")
    def get_clip_template_verification(template_id: str, request: Request) -> dict[str, Any]:
        return operations(request).get_clip_template_verification(template_id)

    @application.get("/api/profiles/{profile_id}/template-verifications")
    def list_clip_template_verifications(profile_id: str, request: Request) -> dict[str, Any]:
        return operations(request).list_clip_template_verifications(profile_id)

    @application.get("/api/templates/{template_id}/verification-frame")
    def template_verification_frame(
        template_id: str, request: Request, fingerprint: str = Query(min_length=64, max_length=64),
    ) -> FileResponse:
        return FileResponse(
            operations(request).template_verification_frame(template_id, fingerprint),
            media_type="image/jpeg",
            headers={"Cache-Control": "private, max-age=31536000, immutable"},
        )

    @application.get("/api/templates/{template_id}/verification-video")
    def template_verification_video(
        template_id: str, request: Request, fingerprint: str = Query(min_length=64, max_length=64),
    ) -> FileResponse:
        return FileResponse(
            operations(request).template_verification_video(template_id, fingerprint),
            media_type="video/mp4",
            headers={"Cache-Control": "private, max-age=31536000, immutable", "Accept-Ranges": "bytes"},
        )

    @application.get("/api/profiles/{profile_id}/template-usage")
    def get_clip_template_usage(
        profile_id: str, request: Request, template_id: Optional[str] = Query(default=None),
    ) -> dict[str, Any]:
        return operations(request).get_clip_template_usage(profile_id, template_id)

    @application.get("/api/profiles/{profile_id}/approved-export-preview")
    def approved_export_preview(
        profile_id: str,
        request: Request,
        template_id: Optional[str] = Query(default=None, min_length=1, max_length=200),
    ) -> dict[str, Any]:
        return operations(request).preview_approved_exports(profile_id, template_id)

    @application.post("/api/profiles/{profile_id}/approved-exports", status_code=202)
    def queue_approved_exports(
        profile_id: str, payload: ApprovedExportsRequest, request: Request,
    ) -> dict[str, Any]:
        return operations(request).confirm_approved_exports(
            profile_id, payload.fingerprint, payload.template_id,
        )

    @application.post("/api/templates/{template_id}/revisions/{revision}/restore")
    def restore_template_revision(template_id: str, revision: int, request: Request) -> dict[str, Any]:
        return operations(request).restore_template_revision(template_id, revision)

    @application.get("/api/profile-presets")
    def list_profile_presets(request: Request) -> list[dict[str, Any]]:
        return operations(request).list_profile_presets()

    @application.post("/api/profiles")
    def create_profile(payload: ProfileCreateRequest, request: Request) -> dict[str, Any]:
        return operations(request).create_profile(payload.name, payload.base_profile_id, payload.preset_id)

    @application.put("/api/profiles/{profile_id}/config")
    def update_profile_config(profile_id: str, payload: ProfileConfigUpdateRequest, request: Request) -> dict[str, Any]:
        return operations(request).update_profile_config(profile_id, payload.config)

    @application.post("/api/templates")
    def create_template(payload: TemplateRequest, request: Request) -> dict[str, Any]:
        return operations(request).create_template(payload.profile_id, payload.name, payload.config, payload.make_default)

    @application.put("/api/templates/{template_id}")
    def update_template(template_id: str, payload: TemplateUpdateRequest, request: Request) -> dict[str, Any]:
        return operations(request).update_template(template_id, payload.name, payload.config)

    @application.post("/api/templates/{template_id}/duplicate")
    def duplicate_template(template_id: str, payload: TemplateDuplicateRequest, request: Request) -> dict[str, Any]:
        return operations(request).duplicate_template(template_id, payload.name, payload.make_default)

    @application.post("/api/templates/{template_id}/copy-to-profile")
    def copy_template_to_profile(template_id: str, payload: TemplateCopyRequest, request: Request) -> dict[str, Any]:
        return operations(request).copy_template_to_profile(template_id, payload.target_profile_id, payload.name, payload.make_default)

    @application.put("/api/profiles/{profile_id}/default-template/{template_id}")
    def set_default_template(profile_id: str, template_id: str, request: Request) -> dict[str, Any]:
        return operations(request).set_default_template(profile_id, template_id)

    @application.post("/api/templates/{template_id}/rollout-preview")
    def preview_template_rollout(template_id: str, payload: TemplateRolloutRequest, request: Request) -> dict[str, Any]:
        return operations(request).preview_template_rollout(template_id, payload.statuses)

    @application.post("/api/templates/{template_id}/apply-to-clips")
    def apply_template_rollout(template_id: str, payload: TemplateRolloutRequest, request: Request) -> dict[str, Any]:
        return operations(request).apply_template_rollout(template_id, payload.statuses, actor="human_ui")

    @application.get("/api/profiles/{profile_id}/dictionary")
    def spelling_dictionary(profile_id: str, request: Request) -> list[dict[str, Any]]:
        return operations(request).list_spelling_dictionary(profile_id)

    @application.get("/api/profiles/{profile_id}/insights")
    def profile_insights(profile_id: str, request: Request) -> dict[str, Any]:
        return operations(request).profile_insights(profile_id)

    @application.post("/api/profiles/{profile_id}/learning-proposal/apply")
    def apply_learning_proposal(profile_id: str, payload: LearningProposalApplyRequest, request: Request) -> dict[str, Any]:
        return operations(request).apply_learning_proposal(profile_id, payload.proposal_id)

    @application.post("/api/profiles/{profile_id}/timing-learning-proposal/apply")
    def apply_timing_learning_proposal(profile_id: str, payload: LearningProposalApplyRequest, request: Request) -> dict[str, Any]:
        return operations(request).apply_timing_learning_proposal(profile_id, payload.proposal_id)

    @application.post("/api/profiles/{profile_id}/caption-dictionary-proposal/apply")
    def apply_caption_dictionary_proposal(profile_id: str, payload: LearningProposalApplyRequest, request: Request) -> dict[str, Any]:
        return operations(request).apply_caption_dictionary_proposal(profile_id, payload.proposal_id)

    @application.post("/api/profiles/{profile_id}/performance-ranking-proposal/apply")
    def apply_performance_ranking_proposal(profile_id: str, payload: LearningProposalApplyRequest, request: Request) -> dict[str, Any]:
        return operations(request).apply_performance_ranking_proposal(profile_id, payload.proposal_id)

    @application.post("/api/profiles/{profile_id}/dictionary")
    def remember_spelling(profile_id: str, payload: SpellingRequest, request: Request) -> dict[str, Any]:
        return operations(request).remember_spelling(profile_id, payload.incorrect, payload.replacement)

    @application.delete("/api/profiles/{profile_id}/dictionary/{entry_id}")
    def forget_spelling(profile_id: str, entry_id: int, request: Request) -> dict[str, bool]:
        operations(request).forget_spelling(profile_id, entry_id)
        return {"deleted": True}

    @application.get("/api/sources/{source_id}")
    def source_details(source_id: str, request: Request) -> dict[str, Any]:
        return operations(request).get_source_details(source_id)

    @application.put("/api/sources/{source_id}/relink")
    def relink_source(source_id: str, payload: SourceRelinkRequest, request: Request) -> dict[str, Any]:
        return operations(request).relink_source(source_id, payload.path)

    @application.put("/api/sources/{source_id}/speakers/{speaker_id}")
    def name_source_speaker(source_id: str, speaker_id: str, payload: SpeakerNameRequest, request: Request) -> dict[str, Any]:
        return operations(request).name_source_speaker(
            source_id, speaker_id, payload.display_name, payload.profile_id, payload.remember_for_profile,
        )

    @application.post("/api/sources/{source_id}/speakers/identify", status_code=202)
    def identify_source_speakers(source_id: str, payload: SpeakerIdentifyRequest, request: Request) -> dict[str, Any]:
        if payload.start_s is not None or payload.end_s is not None:
            if payload.start_s is None or payload.end_s is None or payload.expected_speakers is not None:
                raise HTTPException(status_code=422, detail="Provide both range boundaries without an expected whole-episode speaker count.")
            return operations(request).identify_range_speakers(source_id, payload.start_s, payload.end_s)
        return operations(request).identify_source_speakers(source_id, payload.expected_speakers)

    @application.post("/api/dialog/select-source")
    def select_source() -> dict[str, Optional[str]]:
        selected = _select_local_media()
        return {"path": str(resolve_local_media_path(selected)) if selected else None}

    @application.post("/api/dialog/select-folder")
    def select_folder(request: Request, payload: Optional[FolderDialogRequest] = None) -> dict[str, Optional[str]]:
        initial = (payload.initial_dir if payload and payload.initial_dir else None) or str(request.app.state.config.output_dir)
        selected = _select_local_folder(initial)
        return {"path": selected}

    @application.get("/api/editor-media")
    def editor_media() -> list[dict[str, Any]]:
        media_dir = runtime_config.cache_dir / "broll"
        if not media_dir.is_dir():
            return []
        entries: list[tuple[float, dict[str, Any]]] = []
        for path in media_dir.iterdir():
            if path.suffix.lower() not in EDITOR_MEDIA_EXTENSIONS:
                continue
            try:
                if not path.is_file():
                    continue
                stat = path.stat()
                entries.append((stat.st_mtime, _editor_media_payload(path)))
            except OSError:
                continue
        entries.sort(key=lambda pair: pair[0], reverse=True)
        return [item for _, item in entries]

    @application.get("/api/editor-media/{filename}/metadata")
    def editor_media_metadata(filename: str) -> dict[str, Any]:
        from .services.editor_media_metadata import video_duration
        root = (runtime_config.cache_dir / "broll").resolve()
        path = root / filename
        if Path(filename).name != filename or path.resolve().parent != root or not path.is_file():
            raise HTTPException(404, "Added video not found")
        if path.suffix.lower() not in {".mp4", ".mov", ".webm"}:
            raise HTTPException(400, "Choose a video file")
        try:
            return {"duration_seconds": video_duration(path, runtime_config.ffprobe_path)}
        except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
            raise HTTPException(400, "Could not read this video's length. Check the file plays correctly and try again.") from exc

    @application.get("/api/music/catalog")
    def music_catalog() -> list[dict[str, Any]]:
        return _music_catalogue(runtime_config.cache_dir)

    @application.post("/api/music/{track_id}/prepare")
    def prepare_music(track_id: str) -> dict[str, Any]:
        track = next((item for item in MUSIC_CATALOGUE if item["id"] == track_id), None)
        if track is None:
            raise HTTPException(404, "music track not found")
        return {"asset": _generate_music_loop(runtime_config.cache_dir, track)}

    @application.post("/api/dialog/import-editor-media")
    def import_editor_media() -> dict[str, Any]:
        selected = _select_local_editor_media()
        if not selected:
            return {"cancelled": True}
        return {"cancelled": False, "asset": _import_editor_media(runtime_config.cache_dir, selected)}

    @application.post("/api/editor-media/upload")
    async def upload_editor_media(request: Request, filename: str = Query(min_length=1, max_length=255)) -> dict[str, Any]:
        raw_cl = request.headers.get("content-length")
        maximum = 2 * 1024 * 1024 * 1024
        if raw_cl:
            try:
                declared_size = int(raw_cl)
            except ValueError as exc:
                raise HTTPException(400, "Invalid Content-Length header") from exc
            if declared_size < 0:
                raise HTTPException(400, "Invalid Content-Length header")
            if declared_size > maximum:
                raise HTTPException(413, "Added media must be smaller than 2 GB")
        target = _editor_media_target(runtime_config.cache_dir, filename, reserve=True)
        partial = target.with_name(f".{target.stem}-{uuid4().hex}.partial")
        written = 0
        committed = False
        try:
            with partial.open("wb") as handle:
                async for chunk in request.stream():
                    written += len(chunk)
                    if written > maximum:
                        raise HTTPException(413, "Added media must be smaller than 2 GB")
                    await asyncio.to_thread(handle.write, chunk)
            if written == 0:
                raise HTTPException(400, "The uploaded media file was empty")
            await asyncio.to_thread(os.replace, partial, target)
            committed = True
            return {"asset": await asyncio.to_thread(_editor_media_payload, target)}
        finally:
            if not committed:
                partial.unlink(missing_ok=True)
                target.unlink(missing_ok=True)

    @application.post("/api/voiceover/generate")
    def generate_voiceover(payload: VoiceoverGenerateRequest) -> dict[str, Any]:
        return {"asset": _generate_voiceover(runtime_config.cache_dir, payload.script, payload.voice, payload.stability)}

    @application.post("/api/sfx/generate")
    def generate_sound_effect(payload: SoundEffectGenerateRequest) -> dict[str, Any]:
        return {"asset": _generate_sound_effect(runtime_config.cache_dir, payload.style)}

    @application.post("/api/link-imports", status_code=202)
    def import_video_link(payload: VideoLinkRequest, request: Request) -> dict[str, Any]:
        return request.app.state.link_imports.start(
            url=payload.url, profile_id=payload.profile_id, mode=payload.mode,
            template_id=None if payload.mode == "studio" else payload.template_id,
            model=auto_clip_model(payload.model) if payload.mode == "auto" else None,
        )

    @application.get("/api/link-imports/{transfer_id}")
    def video_link_status(transfer_id: str, request: Request) -> dict[str, Any]:
        status = request.app.state.link_imports.get(transfer_id)
        if not status:
            raise HTTPException(404, "This import is no longer active. Check your library before retrying.")
        return status

    @application.post("/api/link-imports/{transfer_id}/cancel")
    def cancel_video_link(transfer_id: str, request: Request) -> dict[str, Any]:
        status = request.app.state.link_imports.cancel(transfer_id)
        if not status:
            raise HTTPException(404, "This import is no longer active.")
        return status

    @application.post("/api/sources/import", status_code=202)
    def import_source(payload: ImportRequest, request: Request) -> dict[str, Any]:
        if payload.auto_clip:
            model = auto_clip_model(payload.model)
            return operations(request).import_local_media(
                payload.path, payload.profile_id, payload.template_id, auto_clip=True, model=model,
            )
        return operations(request).import_local_media(payload.path, payload.profile_id, payload.template_id)

    @application.post("/api/sources/import-caption-clip", status_code=202)
    def import_caption_clip(payload: ImportRequest, request: Request) -> dict[str, Any]:
        return operations(request).import_caption_clip(payload.path, payload.profile_id, payload.template_id)

    @application.post("/api/sources/import-auto-reframe", status_code=202)
    def import_auto_reframe_clip(payload: ImportRequest, request: Request) -> dict[str, Any]:
        return operations(request).import_auto_reframe_clip(payload.path, payload.profile_id, payload.template_id)

    @application.post("/api/sources/{source_id}/process", status_code=202)
    def process_source(source_id: str, payload: ProcessRequest, request: Request) -> dict[str, Any]:
        return operations(request).process_source(source_id, payload.profile_id, payload.template_id)

    @application.post("/api/sources/{source_id}/auto-clip", status_code=202)
    def auto_clip_source(source_id: str, payload: ProcessRequest, request: Request) -> dict[str, Any]:
        model = auto_clip_model(payload.model)
        return operations(request).auto_clip_source(source_id, payload.profile_id, payload.template_id, model=model)

    @application.post("/api/sources/{source_id}/proxy", status_code=202)
    def create_source_proxy(source_id: str, request: Request) -> dict[str, Any]:
        return operations(request).create_source_proxy(source_id)

    @application.post("/api/candidates/{candidate_id}/captions/polish", status_code=202)
    def polish_captions(candidate_id: str, request: Request, timing_only: bool = False) -> dict[str, Any]:
        return operations(request).polish_captions(candidate_id, timing_only=timing_only)

    @application.get("/api/candidates/{candidate_id}/captions/polish/{job_id}")
    def caption_polish_result(candidate_id: str, job_id: str, request: Request) -> dict[str, Any]:
        return operations(request).caption_polish_result(candidate_id, job_id)

    @application.post("/api/candidates/{candidate_id}/captions/polish/{job_id}/apply")
    def apply_caption_polish(candidate_id: str, job_id: str, request: Request) -> dict[str, Any]:
        return operations(request).apply_caption_polish(candidate_id, job_id)

    @application.post("/api/candidates/{candidate_id}/audio-levels/suggest")
    def suggest_audio_levels(candidate_id: str, request: Request, payload: Optional[AudioLevelsRequest] = None) -> dict[str, Any]:
        body = payload or AudioLevelsRequest()
        return operations(request).suggest_audio_levels(
            candidate_id,
            timeline=body.timeline,
            target_lufs=body.target_lufs,
            ranges=[item.model_dump() for item in body.ranges] if body.ranges else None,
        )

    @application.post("/api/sources/{source_id}/transcribe", status_code=202)
    def transcribe_source(source_id: str, payload: ProcessRequest, request: Request) -> dict[str, Any]:
        return operations(request).transcribe_source(source_id, payload.profile_id)

    @application.post("/api/sources/{source_id}/analyze", status_code=202)
    def analyze_source(source_id: str, payload: ProcessRequest, request: Request) -> dict[str, Any]:
        return operations(request).analyze_source(source_id, payload.profile_id, payload.template_id)

    @application.post("/api/sources/{source_id}/candidates/generate")
    def generate_candidates(source_id: str, payload: ProcessRequest, request: Request) -> list[dict[str, Any]]:
        return operations(request).generate_candidates(source_id, payload.profile_id, payload.template_id)

    @application.post("/api/sources/{source_id}/candidates")
    def create_candidate(source_id: str, payload: CreateCandidateRequest, request: Request) -> dict[str, Any]:
        return operations(request).create_candidate_from_transcript(
            source_id, payload.profile_id, payload.start, payload.end, payload.template_id,
            title=payload.title, why=payload.why, respect_rejections=payload.agent,
            request_id=payload.request_id if payload.agent else None,
            run_id=payload.run_id if payload.agent else None,
        )

    @application.post("/api/candidates/{candidate_id}/edit-preview")
    def prepare_edit_preview(candidate_id: str, payload: EditPreviewRequest, request: Request):
        return operations(request).edit_previews.request(candidate_id, [item.model_dump() for item in payload.segments], retry=payload.retry)

    @application.get("/api/sources/{source_id}/edit-preview/{key}")
    def edit_preview_file(source_id: str, key: str, request: Request):
        path = operations(request).edit_previews.file(source_id, key)
        return MediaFileResponse(path, media_type="video/mp4", headers={"Cache-Control": "private, max-age=31536000, immutable"})

    @application.get("/api/sources/{source_id}/playback")
    def source_playback(source_id: str, request: Request) -> dict[str, Any]:
        operations(request).playback_storage.touch(source_id)
        return operations(request).media.playback_info(source_id)

    @application.get("/api/sources/{source_id}/media")
    def source_media(source_id: str, request: Request, proxy: bool = Query(default=True)) -> FileResponse:
        ops = operations(request)
        row = ops.media.read_source(source_id)
        ops.playback_storage.touch(source_id)
        candidates = [Path(row["proxy_path"])] if proxy and row.get("proxy_path") else []
        candidates.append(Path(row["original_path"]))
        chosen: Optional[Path] = None
        stat_result: Optional[os.stat_result] = None
        for cand in candidates:
            try:
                st = os.stat(cand)
                if cand.is_file():
                    chosen = cand
                    stat_result = st
                    break
            except OSError:
                continue
        if chosen is None:
            raise HTTPException(404, "media file is not ready")
        # A bare stream flag does not identify the current proxy. Cache only
        # URLs that carry a content version; otherwise revalidate before replay.
        cache_header = "private, max-age=3600" if request.query_params.get("v") else "no-cache"
        return MediaFileResponse(chosen, filename=None, stat_result=stat_result, headers={"Cache-Control": cache_header})

    def _thumbnail(ops: StudioOperations, source_id: str, at_seconds: float) -> FileResponse:
        try:
            path = ops.media.thumbnail(source_id, at_seconds)
        except MediaError as exc:
            raise HTTPException(404, str(exc)) from exc
        # The address carries the moment (?t=), so a still never goes stale.
        return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=604800"})

    @application.get("/api/sources/{source_id}/thumbnail")
    def source_thumbnail(source_id: str, request: Request) -> FileResponse:
        ops = operations(request)
        row = ops.media.read_source(source_id)
        duration = float(row.get("duration_ms") or 0) / 1000.0
        return _thumbnail(ops, source_id, min(3.0, duration / 5.0))

    @application.get("/api/candidates/{candidate_id}/thumbnail")
    def candidate_thumbnail(candidate_id: str, request: Request) -> FileResponse:
        ops = operations(request)
        row = ops.db.query_one("SELECT source_id, start_ms FROM clip_candidates WHERE id = ?", (candidate_id,))
        if not row:
            raise HTTPException(404, "candidate not found")
        return _thumbnail(ops, str(row["source_id"]), float(row["start_ms"]) / 1000.0 + 0.3)

    @application.get("/api/sources/{source_id}/highlights")
    def source_highlights(source_id: str, request: Request, refresh: bool = False, cached_only: bool = False) -> dict[str, Any]:
        try:
            return operations(request).source_highlights(source_id, refresh=refresh, cached_only=cached_only)
        except KeyError as exc:
            raise HTTPException(404, "source not found") from exc

    from .services.moment_index import MomentIndexError

    @application.get("/api/moments")
    def list_moments(request: Request, profile_id: Optional[str] = None, source_id: Optional[str] = None,
                     status: str = "available", limit: int = Query(default=20, ge=1, le=100)) -> dict[str, Any]:
        return operations(request).list_moments(profile_id=profile_id, source_id=source_id,
                                                statuses=[part.strip() for part in status.split(",")], limit=limit)

    @application.get("/api/moments/evaluation")
    def evaluate_moment_index(request: Request, profile_id: Optional[str] = None, details: bool = False) -> dict[str, Any]:
        """How the moment index ranks and bounds the clips that were actually exported."""
        from .services import pick_eval

        ops = operations(request)
        return pick_eval.evaluate(ops.db, ops.moment_index, profile_id, details=details)

    @application.post("/api/agent/moment-index")
    def save_moment_index(payload: MomentIndexSaveRequest, request: Request) -> dict[str, Any]:
        try:
            return operations(request).save_moment_index(payload.source_id, payload.profile_id, payload.moments, payload.model)
        except MomentIndexError as exc:
            raise HTTPException(400, str(exc)) from exc

    @application.post("/api/moments/{moment_id}/status")
    def mark_moment(moment_id: str, payload: MomentStatusRequest, request: Request) -> dict[str, Any]:
        try:
            return operations(request).mark_moment(moment_id, payload.status, payload.reason)
        except MomentIndexError as exc:
            raise HTTPException(404 if "not found" in str(exc) else 400, str(exc)) from exc

    @application.post("/api/moments/{moment_id}/clip", status_code=202)
    def make_moment_clip(moment_id: str, request: Request, payload: Optional[dict[str, Any]] = Body(default=None)) -> dict[str, Any]:
        template_id = (payload or {}).get("template_id") if isinstance(payload, dict) else None
        return operations(request).make_moment_clip(moment_id, str(template_id) if template_id else None)

    @application.post("/api/moments/index-jobs", status_code=202)
    def queue_moment_index(payload: MomentIndexQueueRequest, request: Request) -> dict[str, Any]:
        jobs = operations(request).queue_moment_index(payload.profile_id, payload.source_ids, payload.model)
        return {"queued": len(jobs), "jobs": jobs}

    @application.get("/api/sources/{source_id}/waveform")
    def source_waveform(source_id: str, request: Request, format: str = Query(default="svg")) -> Response:
        row = operations(request).media.read_source(source_id)
        path = Path(row["waveform_path"]) if row.get("waveform_path") else None
        if path is None or not path.is_file():
            raise HTTPException(404, "waveform is not ready")
        raw = path.read_text(encoding="utf-8")
        if format == "json":
            return Response(raw, media_type="application/json", headers={"Cache-Control": "private, max-age=3600"})
        payload = json.loads(raw)
        return Response(_waveform_svg(payload), media_type="image/svg+xml", headers={"Cache-Control": "private, max-age=3600"})

    @application.get("/api/sources/{source_id}/scene-cuts")
    def source_scene_cuts(
        source_id: str,
        request: Request,
        start: float = Query(default=0.0, ge=0.0, allow_inf_nan=False),
        end: float = Query(default=0.0, ge=0.0, allow_inf_nan=False),
    ) -> Response:
        ops = operations(request)
        row = ops.media.read_source(source_id)
        if runtime_config.allow_fixture_sidecars:
            return Response(json.dumps({"cuts": [], "cached": False}), media_type="application/json")
        media_path: Optional[Path] = None
        for key in ("original_path", "proxy_path"):
            raw_path = row.get(key)
            if raw_path:
                candidate_path = Path(str(raw_path))
                if candidate_path.is_file():
                    media_path = candidate_path
                    break
        if media_path is None:
            return Response(json.dumps({"cuts": [], "cached": False}), media_type="application/json")
        duration_s = max(1.0, float(row.get("duration_ms") or 0) / 1000.0)
        win_start = max(0.0, float(int(start)))
        win_end = min(duration_s, float(int(end) + 1) if end > start else min(duration_s, win_start + 120.0))
        if win_end - win_start < 0.25 or win_end - win_start > 900.0:
            return Response(json.dumps({"cuts": [], "cached": False}), media_type="application/json")
        cache_dir = runtime_config.cache_dir / "scene-cuts"
        try:
            media_st = media_path.stat()
            media_sig = f"{media_st.st_size}-{media_st.st_mtime_ns}"
        except OSError:
            media_sig = "0-0"
        cache_key = f"{source_id}-{media_sig}-{int(round(win_start * 1000))}-{int(round(win_end * 1000))}"
        cache_file = cache_dir / f"{cache_key}.json"
        if cache_file.is_file():
            try:
                cached_raw = cache_file.read_text(encoding="utf-8")
                return Response(cached_raw, media_type="application/json", headers={"Cache-Control": "private, max-age=3600"})
            except OSError:
                pass
        from .services.crop_suggestions import CropSuggestionError, CropSuggestionService

        with _SCENE_CUT_LOCKS_GUARD:
            key_lock = _SCENE_CUT_LOCKS.get(cache_key)
            if key_lock is None:
                key_lock = threading.Lock()
                _SCENE_CUT_LOCKS[cache_key] = key_lock
        with key_lock:
            if cache_file.is_file():
                try:
                    cached_raw = cache_file.read_text(encoding="utf-8")
                    return Response(cached_raw, media_type="application/json", headers={"Cache-Control": "private, max-age=3600"})
                except OSError:
                    pass
            try:
                found = CropSuggestionService._detect_exact_scene_cuts(media_path, win_start, win_end)
                cuts = sorted({round(float(item["time"]), 4) for item in found if isinstance(item, dict) and "time" in item})
                ok = True
            except (CropSuggestionError, OSError, RuntimeError, ValueError):
                cuts = []
                ok = False
            payload_text = json.dumps({"cuts": cuts, "cached": False})
            if ok:
                tmp = cache_dir / f".{cache_key}-{uuid4().hex}.partial.json"
                try:
                    cache_dir.mkdir(parents=True, exist_ok=True)
                    tmp.write_text(json.dumps({"cuts": cuts, "cached": True}), encoding="utf-8")
                    os.replace(tmp, cache_file)
                except OSError:
                    tmp.unlink(missing_ok=True)
        headers = {"Cache-Control": "private, max-age=3600"} if ok else {"Cache-Control": "no-store"}
        return Response(payload_text, media_type="application/json", headers=headers)

    @application.get("/api/jobs")
    def list_jobs(request: Request) -> list[dict[str, Any]]:
        return operations(request).list_jobs()

    @application.get("/api/batches")
    def list_batches(request: Request) -> list[dict[str, Any]]:
        return operations(request).list_batches()

    @application.post("/api/batches", status_code=202)
    def create_batch(payload: BatchRequest, request: Request) -> dict[str, Any]:
        return operations(request).create_batch(payload.source_ids, payload.profile_id, payload.name, "human_ui", payload.target_stage)

    @application.get("/api/batches/{batch_id}")
    def get_batch(batch_id: str, request: Request) -> dict[str, Any]:
        return operations(request).get_batch(batch_id)

    @application.post("/api/batches/{batch_id}/cancel")
    def cancel_batch(batch_id: str, request: Request) -> dict[str, Any]:
        return operations(request).cancel_batch(batch_id)

    @application.post("/api/batches/{batch_id}/retry")
    def retry_batch(batch_id: str, request: Request) -> dict[str, Any]:
        return operations(request).retry_batch(batch_id)

    @application.post("/api/batches/{batch_id}/pause")
    def pause_batch(batch_id: str, request: Request) -> dict[str, Any]:
        return operations(request).pause_batch(batch_id)

    @application.post("/api/batches/{batch_id}/resume")
    def resume_batch(batch_id: str, request: Request) -> dict[str, Any]:
        return operations(request).resume_batch(batch_id)

    @application.get("/api/jobs/{job_id}")
    def job_status(job_id: str, request: Request) -> dict[str, Any]:
        return operations(request).get_job_status(job_id)

    @application.post("/api/jobs/{job_id}/cancel")
    def cancel_job(job_id: str, request: Request) -> dict[str, Any]:
        return operations(request).cancel_job(job_id)

    @application.post("/api/jobs/{job_id}/retry")
    def retry_job(job_id: str, request: Request) -> dict[str, Any]:
        return operations(request).retry_job(job_id)

    @application.post("/api/jobs/{job_id}/pause")
    def pause_job(job_id: str, request: Request) -> dict[str, Any]:
        return operations(request).pause_job(job_id)

    @application.post("/api/jobs/{job_id}/resume")
    def resume_job(job_id: str, request: Request) -> dict[str, Any]:
        return operations(request).resume_job(job_id)

    @application.get("/api/candidates")
    def list_candidates(
        request: Request,
        status: Optional[str] = Query(default=None),
        source_id: Optional[str] = Query(default=None),
        profile_id: Optional[str] = Query(default=None),
        template_id: Optional[str] = Query(default=None),
    ) -> list[dict[str, Any]]:
        return operations(request).list_candidates(status, source_id, profile_id, template_id)

    @application.get("/api/candidates/{candidate_id}")
    def candidate_details(candidate_id: str, request: Request, preview_only: bool = False) -> dict[str, Any]:
        return operations(request).get_candidate(candidate_id, preview_only=preview_only)

    @application.get("/api/candidates/{candidate_id}/metadata")
    def candidate_metadata(candidate_id: str, request: Request) -> dict[str, Any]:
        return operations(request).get_candidate_metadata(candidate_id)

    @application.get("/api/candidates/{candidate_id}/export-readiness")
    def candidate_export_readiness(candidate_id: str, request: Request) -> dict[str, Any]:
        return operations(request).candidate_export_readiness(candidate_id)

    @application.get("/api/candidates/{candidate_id}/versions/compare")
    def compare_candidate_versions(
        candidate_id: str,
        request: Request,
        from_revision: Optional[int] = Query(default=None, ge=1),
        to_revision: Optional[int] = Query(default=None, ge=1),
    ) -> dict[str, Any]:
        return operations(request).compare_candidate_versions(candidate_id, from_revision, to_revision)

    @application.get("/api/candidates/{candidate_id}/review-history")
    def candidate_review_history(candidate_id: str, request: Request) -> dict[str, Any]:
        return operations(request).candidate_review_history(candidate_id)

    @application.get("/api/candidates/{candidate_id}/prior-use")
    def candidate_prior_use(candidate_id: str, request: Request) -> dict[str, Any]:
        return operations(request).candidate_prior_use(candidate_id)

    @application.post("/api/candidates/{candidate_id}/crop-suggestion/preview")
    def preview_candidate_crop_suggestion(
        candidate_id: str, payload: CropSuggestionRequest, request: Request,
    ) -> dict[str, Any]:
        return operations(request).preview_candidate_crop_suggestion(candidate_id, payload.profile_id)

    @application.post("/api/candidates/{candidate_id}/camera-tracking/analyse")
    def analyse_candidate_camera_tracking(
        candidate_id: str, payload: CameraTrackingRequest, request: Request,
    ) -> dict[str, Any]:
        return operations(request).analyse_candidate_camera_tracking(
            candidate_id, payload.timeline, payload.focus, payload.movement_speed,
        )

    @application.post("/api/candidates/{candidate_id}/camera-tracking/track-subject")
    def track_candidate_camera_subject(
        candidate_id: str, payload: SubjectTrackingRequest, request: Request,
    ) -> dict[str, Any]:
        return operations(request).track_candidate_camera_subject(
            candidate_id,
            payload.timeline,
            payload.scene_start,
            payload.scene_end,
            payload.seed.model_dump(),
            payload.movement_speed,
            payload.seed_time,
        )

    @application.post("/api/candidates/{candidate_id}/dead-air-suggestion/preview")
    def preview_candidate_dead_air_suggestion(
        candidate_id: str, payload: CropSuggestionRequest, request: Request,
    ) -> dict[str, Any]:
        return operations(request).preview_candidate_dead_air_suggestion(candidate_id, payload.profile_id)

    @application.post("/api/candidates/{candidate_id}/reaction-tail-suggestion/preview")
    def preview_candidate_reaction_tail_suggestion(
        candidate_id: str, payload: CropSuggestionRequest, request: Request,
    ) -> dict[str, Any]:
        return operations(request).preview_candidate_reaction_tail_suggestion(candidate_id, payload.profile_id)

    @application.post("/api/candidates/{candidate_id}/setup-suggestion/preview")
    def preview_candidate_setup_suggestion(
        candidate_id: str, payload: CropSuggestionRequest, request: Request,
    ) -> dict[str, Any]:
        return operations(request).preview_candidate_setup_suggestion(candidate_id, payload.profile_id)

    @application.post("/api/candidates/{candidate_id}/hook-suggestion/preview")
    def preview_candidate_hook_suggestion(
        candidate_id: str, payload: CropSuggestionRequest, request: Request,
    ) -> dict[str, Any]:
        return operations(request).preview_candidate_hook_suggestion(candidate_id, payload.profile_id)

    @application.put("/api/candidates/{candidate_id}/timeline")
    def save_timeline(
        candidate_id: str,
        request: Request,
        timeline: dict[str, Any] = Body(...),
        expected_revision: Optional[int] = Query(default=None),
    ) -> dict[str, Any]:
        return operations(request).save_timeline(candidate_id, timeline, "human_ui", expected_revision)

    @application.get("/api/candidates/{candidate_id}/timeline/revisions")
    def list_timeline_revisions(
        candidate_id: str,
        request: Request,
        limit: int = Query(default=30, ge=1, le=100),
        before_revision: Optional[int] = Query(default=None, ge=1),
        hide_autosaves: bool = False,
    ) -> list[dict[str, Any]]:
        return operations(request).list_timeline_revisions(
            candidate_id, limit, before_revision=before_revision, hide_autosaves=hide_autosaves)

    @application.post("/api/candidates/{candidate_id}/timeline/revisions/{revision}/restore")
    def restore_timeline_revision(candidate_id: str, revision: int, request: Request) -> dict[str, Any]:
        return operations(request).restore_timeline_revision(candidate_id, revision)

    @application.post("/api/candidates/{candidate_id}/status")
    def candidate_status(candidate_id: str, payload: StatusRequest, request: Request) -> dict[str, Any]:
        reason = payload.rejection_reason or payload.reason
        candidate = operations(request).review_candidate(
            candidate_id,
            payload.status,
            actor="human_ui",
            reason=reason,
            time_spent_ms=payload.time_spent_ms,
        )
        return {"candidate": candidate}

    @application.post("/api/candidates/{candidate_id}/performance")
    def record_candidate_performance(candidate_id: str, payload: PerformanceRequest, request: Request) -> dict[str, Any]:
        metrics = payload.model_dump(exclude={"platform", "observed_at"}, exclude_none=True)
        return operations(request).record_performance(candidate_id, payload.platform, metrics, payload.observed_at)

    @application.post("/api/candidates/{candidate_id}/export", status_code=202)
    def export_candidate(
        candidate_id: str,
        request: Request,
        payload: ExportRequest = Body(default=ExportRequest()),
    ) -> dict[str, Any]:
        return operations(request).queue_export(
            candidate_id,
            actor="human_ui",
            draft=payload.draft,
            quality=payload.quality,
            destination=payload.destination,
            variant=payload.variant,
            resolution=payload.resolution,
        )

    @application.post("/api/montages", status_code=202)
    def create_montage(payload: MontageRequest, request: Request) -> dict[str, Any]:
        return operations(request).create_montage(
            payload.profile_id, payload.title, payload.candidate_ids, actor="human_ui", auto_direct=payload.auto_direct,
        )

    @application.get("/api/montages")
    def list_montages(
        request: Request,
        profile_id: Optional[str] = Query(default=None, min_length=1, max_length=200),
        limit: int = Query(default=100, ge=1, le=500),
    ) -> list[dict[str, Any]]:
        return operations(request).list_montages(profile_id, limit)

    @application.get("/api/montages/{montage_id}")
    def get_montage(montage_id: str, request: Request) -> dict[str, Any]:
        return operations(request).get_montage(montage_id)

    @application.post("/api/montages/{montage_id}/render", status_code=202)
    def rerender_montage(montage_id: str, request: Request) -> dict[str, Any]:
        return operations(request).rerender_montage(montage_id)

    @application.get("/api/montages/{montage_id}/pieces/{piece_index}/context")
    def montage_piece_context(
        montage_id: str,
        piece_index: int,
        request: Request,
        before_s: float = Query(default=60.0, ge=0.0, le=120.0),
        after_s: float = Query(default=60.0, ge=0.0, le=120.0),
    ) -> dict[str, Any]:
        return operations(request).montage_piece_context(montage_id, piece_index, before_s, after_s)

    @application.post("/api/montages/{montage_id}/pieces/{piece_index}/extend", status_code=202)
    def extend_montage_piece(montage_id: str, piece_index: int, payload: MontageExtendRequest, request: Request) -> dict[str, Any]:
        return operations(request).extend_montage_piece(montage_id, piece_index, payload.before_s, payload.after_s)

    @application.delete("/api/montages/{montage_id}")
    def delete_montage(montage_id: str, request: Request) -> dict[str, bool]:
        operations(request).delete_montage(montage_id)
        return {"deleted": True}

    @application.post("/api/montages/{montage_id}/open")
    def open_montage(montage_id: str, request: Request) -> dict[str, bool]:
        operations(request).open_montage(montage_id)
        return {"opened": True}

    @application.post("/api/montages/{montage_id}/open-folder")
    def open_montage_folder(montage_id: str, request: Request) -> dict[str, bool]:
        operations(request).open_montage_folder(montage_id)
        return {"opened": True}

    @application.get("/api/export-destinations")
    def export_destinations(request: Request) -> dict[str, Any]:
        return operations(request).export_destinations()

    @application.post("/api/exports/open-folder")
    def open_export_root_folder(request: Request, payload: Optional[OpenExportFolderRequest] = None) -> dict[str, Any]:
        raw = (payload.path if payload and payload.path else "").strip()
        if raw:
            from .services.templates import _validate_output_dir
            try:
                validated = _validate_output_dir(raw)
            except TemplateError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            target = Path(validated) if validated else request.app.state.config.output_dir.resolve()
        else:
            target = request.app.state.config.output_dir.resolve()
        try:
            target.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise HTTPException(status_code=400, detail=f"Could not open export folder: {exc}") from exc
        if not target.is_dir():
            raise HTTPException(status_code=400, detail="Export path is not a folder.")
        if os.name == "nt":
            os.startfile(str(target))  # type: ignore[attr-defined]  # noqa: S606 - opens Explorer on the chosen export folder
        return {"opened": True, "path": str(target)}

    @application.get("/api/exports")
    def list_exports(
        request: Request,
        profile_id: Optional[str] = Query(default=None),
        candidate_id: Optional[str] = Query(default=None),
        limit: int = Query(default=200, ge=1, le=500),
    ) -> list[dict[str, Any]]:
        return operations(request).list_exports(profile_id, candidate_id, limit)

    @application.get("/api/exports/{export_id}")
    def get_export_status(export_id: str, request: Request) -> dict[str, Any]:
        return operations(request).get_export_status(export_id)

    @application.post("/api/exports/{export_id}/open")
    def open_export(export_id: str, request: Request) -> dict[str, bool]:
        operations(request).open_export(export_id)
        return {"opened": True}

    @application.post("/api/exports/{export_id}/open-folder")
    def open_export_folder(export_id: str, request: Request) -> dict[str, bool]:
        operations(request).open_output_folder(export_id)
        return {"opened": True}

    @application.post("/api/outputs/open-folder")
    def open_output_folder(request: Request) -> dict[str, bool]:
        operations(request).open_output_folder()
        return {"opened": True}

    @application.get("/api/agent/codex/status")
    def codex_status(request: Request) -> dict[str, Any]:
        return {**CodexAgent(runtime_config, operations(request)).status(), "editor_context_supported": True}

    @application.get("/api/agent/models")
    def agent_models(request: Request, refresh: bool = Query(default=False)) -> dict[str, Any]:
        """The model pickers' choices: each family, plus Gemini/Grok and discovered local models."""
        catalog = model_catalog.catalog()
        catalog.refresh_codex()
        catalog.refresh_in_background()
        ops = operations(request)
        agent = CodexAgent(runtime_config, ops)
        frontier_models = frontier_accounts.frontier_api_models(ops.db, runtime_config, force=refresh)
        local_models = agent._discover_local_models(force=refresh)
        return {
            "models": catalog.choices(
                claude=claude_runner.claude_available(),
                frontier_models=frontier_models,
                local_models=local_models,
            ),
            "upgrades": catalog.upgrades(),
            "default": agent.default_model(),
        }

    @application.get("/api/agent/frontier")
    def get_frontier_settings(request: Request, refresh: bool = Query(default=False)) -> dict[str, Any]:
        ops = operations(request)
        return frontier_accounts.frontier_status(ops.db, runtime_config, refresh=refresh)

    @application.put("/api/agent/frontier/account")
    def select_frontier_account(payload: FrontierAccountSelectRequest, request: Request) -> dict[str, Any]:
        provider = payload.provider.strip().lower()
        account_id = payload.account_id.strip()
        ops = operations(request)
        try:
            if provider == "codex":
                frontier_accounts.select_codex_account(ops.db, runtime_config, account_id)
                model_catalog.catalog().refresh_codex(force=True)
            elif provider == "claude":
                frontier_accounts.select_claude_account(ops.db, runtime_config, account_id)
            else:
                raise ValueError("provider must be 'codex' or 'claude'")
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return frontier_accounts.frontier_status(ops.db, runtime_config, refresh=False)

    @application.post("/api/agent/frontier/account")
    def add_frontier_account(payload: FrontierAccountCreateRequest, request: Request) -> dict[str, Any]:
        provider = payload.provider.strip().lower()
        label = payload.label.strip()
        sign_in = bool(payload.sign_in)
        ops = operations(request)
        try:
            if provider == "codex":
                created = frontier_accounts.add_codex_account(ops.db, runtime_config, label)
                binary = CodexAgent._codex_binary()
            elif provider == "claude":
                created = frontier_accounts.add_claude_account(ops.db, runtime_config, label)
                binary = claude_runner.claude_binary()
            else:
                raise ValueError("provider must be 'codex' or 'claude'")
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        launch_info = None
        if sign_in and binary and created.get("config_dir"):
            try:
                launch_info = frontier_accounts.launch_account_sign_in(provider, binary, created["config_dir"])
            except Exception as exc:  # noqa: BLE001
                launch_info = {"launched": False, "error": str(exc)}
        return {
            "account": created,
            "sign_in": launch_info,
            "status": frontier_accounts.frontier_status(ops.db, runtime_config, refresh=False),
        }

    @application.post("/api/agent/frontier/sign-in")
    def sign_in_frontier_account(payload: FrontierSignInRequest, request: Request) -> dict[str, Any]:
        provider = payload.provider.strip().lower()
        account_id = payload.account_id.strip()
        ops = operations(request)
        try:
            if provider == "codex":
                acc = frontier_accounts.select_codex_account(ops.db, runtime_config, account_id) if account_id else frontier_accounts.active_codex_account(ops.db, runtime_config)
                binary = CodexAgent._codex_binary()
                cfg_dir = str(acc.get("config_dir") or "")
            elif provider == "claude":
                acc = frontier_accounts.select_claude_account(ops.db, runtime_config, account_id) if account_id else frontier_accounts.active_claude_account(ops.db, runtime_config, probe_cli=False)
                binary = claude_runner.claude_binary()
                cfg_dir = str(acc.get("config_dir") or "")
            elif provider == "grok":
                binary = grok_runner.grok_binary()
                cfg_dir = ""
            elif provider == "gemini":
                binary = gemini_runner.gemini_binary()
                cfg_dir = ""
            else:
                raise ValueError("provider must be 'codex', 'claude', 'grok', or 'gemini'")
            return frontier_accounts.launch_account_sign_in(provider, binary, cfg_dir)
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(400, str(exc)) from exc

    @application.post("/api/agent/frontier/install")
    def install_frontier_cli(payload: FrontierInstallRequest, request: Request) -> dict[str, Any]:
        provider = payload.provider.strip().lower()
        ops = operations(request)
        try:
            if provider == "gemini":
                result = gemini_runner.install_antigravity_cli()
                frontier_accounts.clear_caches()
                return {**result, "status": frontier_accounts.frontier_status(ops.db, runtime_config, refresh=True)}
            raise ValueError("One-click CLI install is currently supported for 'gemini' (Google Antigravity).")
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(400, str(exc)) from exc

    @application.put("/api/agent/frontier/api-key")
    def save_frontier_key(payload: FrontierApiKeyRequest, request: Request) -> dict[str, Any]:
        provider = payload.provider.strip().lower()
        api_key = payload.api_key
        clear = bool(payload.clear)
        ops = operations(request)
        try:
            result = frontier_accounts.save_frontier_api_key(ops.db, provider, api_key=api_key, clear=clear)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return {**result, "status": frontier_accounts.frontier_status(ops.db, runtime_config, refresh=False)}

    @application.post("/api/agent/frontier/api-key/test")
    def test_frontier_key(payload: FrontierApiKeyTestRequest, request: Request) -> dict[str, Any]:
        provider = payload.provider.strip().lower()
        api_key = payload.api_key
        ops = operations(request)
        try:
            return frontier_accounts.test_frontier_api_key(ops.db, provider, api_key=api_key)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @application.get("/api/agent/local-llm")
    def get_local_llm(request: Request, refresh: bool = Query(default=False)) -> dict[str, Any]:
        return CodexAgent(runtime_config, operations(request)).get_local_llm_status(refresh=refresh)

    @application.put("/api/agent/local-llm")
    def save_local_llm(payload: LocalLlmSaveRequest, request: Request) -> dict[str, Any]:
        try:
            return CodexAgent(runtime_config, operations(request)).save_local_llm_config(
                custom_url=payload.custom_url,
                api_key=payload.api_key,
                clear_api_key=bool(payload.clear_api_key),
            )
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @application.post("/api/agent/local-llm/test")
    def test_local_llm(payload: LocalLlmTestRequest, request: Request) -> dict[str, Any]:
        try:
            return CodexAgent(runtime_config, operations(request)).test_local_llm_endpoint(
                url=payload.url,
                api_key=payload.api_key,
            )
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @application.get("/api/agent/codex/sessions")
    def codex_sessions(
        request: Request,
        profile_id: Optional[str] = Query(default=None, min_length=1, max_length=200),
        limit: int = Query(default=100, ge=1, le=200),
    ) -> list[dict[str, Any]]:
        return CodexAgent(runtime_config, operations(request)).list_sessions(profile_id, limit)

    @application.get("/api/agent/codex/sessions/{session_id}")
    def codex_session_detail(session_id: str, request: Request) -> dict[str, Any]:
        return CodexAgent(runtime_config, operations(request)).get_session(session_id)

    @application.delete("/api/agent/codex/sessions/{session_id}")
    def codex_session_delete(session_id: str, request: Request) -> dict[str, Any]:
        return CodexAgent(runtime_config, operations(request)).delete_session(session_id)

    @application.get("/api/broll/{filename}")
    def broll_file(filename: str) -> FileResponse:
        safe_name = Path(filename).name
        broll_root = (runtime_config.cache_dir / "broll").resolve()
        path = (broll_root / safe_name).resolve()
        ext = path.suffix.lower()
        if safe_name != filename or path.parent != broll_root or ext not in EDITOR_MEDIA_EXTENSIONS or not path.is_file():
            raise HTTPException(404, "b-roll asset not found")
        if EDITOR_MEDIA_EXTENSIONS[ext] == "video":
            return MediaFileResponse(path)
        return FileResponse(path)

    @application.get("/api/music/{filename}")
    def music_file(filename: str) -> FileResponse:
        safe_name = Path(filename).name
        path = runtime_config.cache_dir / "music" / safe_name
        if safe_name != filename or not safe_name.startswith("music-") or path.suffix.lower() != ".wav":
            raise HTTPException(404, "music asset not found")
        if not path.is_file():
            track_id = safe_name.removeprefix("music-").removesuffix(".wav")
            track = next((item for item in MUSIC_CATALOGUE if item["id"] == track_id), None)
            if track is None:
                raise HTTPException(404, "music asset not found")
            _generate_music_loop(runtime_config.cache_dir, track)
        return FileResponse(path, media_type="audio/wav", headers={"Cache-Control": "private, max-age=3600"})

    @application.delete("/api/candidates/{candidate_id}")
    def delete_candidate(candidate_id: str, request: Request) -> dict[str, Any]:
        return operations(request).delete_candidate(candidate_id)

    @application.post("/api/agent/codex/connect")
    def codex_connect(request: Request) -> dict[str, Any]:
        return CodexAgent(runtime_config, operations(request)).launch_connect()

    # -- first-run welcome (installer builds) ------------------------------
    def setup_action(request: Request, action: Callable[[SetupAssistant], dict[str, Any]]) -> dict[str, Any]:
        try:
            return action(request.app.state.setup)
        except SetupError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @application.get("/api/setup/status")
    def setup_status(request: Request) -> dict[str, Any]:
        return request.app.state.setup.status()

    @application.post("/api/setup/chatgpt/sign-in")
    def setup_chatgpt_sign_in(request: Request) -> dict[str, Any]:
        return setup_action(request, lambda setup: setup.start_chatgpt_sign_in())

    @application.post("/api/setup/claude/install")
    def setup_claude_install(request: Request) -> dict[str, Any]:
        return setup_action(request, lambda setup: setup.start_claude_install())

    @application.post("/api/setup/claude/sign-in")
    def setup_claude_sign_in(request: Request) -> dict[str, Any]:
        return setup_action(request, lambda setup: setup.start_claude_sign_in())

    @application.post("/api/setup/open-folder")
    def setup_open_folder(payload: SetupFolderRequest, request: Request) -> dict[str, Any]:
        return setup_action(request, lambda setup: setup.open_folder(payload.which))

    @application.post("/api/profiles/{profile_id}/open-folder")
    def open_profile_episode_folder(profile_id: str, request: Request) -> dict[str, Any]:
        ops = operations(request)
        row = ops.db.query_one("SELECT id, name, config_json FROM page_profiles WHERE id = ?", (profile_id,))
        if not row:
            raise HTTPException(404, "Show not found.")
        from .services.templates import _validate_output_dir
        folder: Optional[Path] = None
        try:
            cfg = json.loads(row.get("config_json") or "{}")
            raw_folder = str(cfg.get("episode_library_folder") or "").strip()
            if raw_folder:
                validated = _validate_output_dir(raw_folder)
                if validated:
                    folder = Path(validated)
        except Exception:
            folder = None
        if folder is None and runtime_config.episode_library_dir is not None:
            safe_name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", str(row.get("name") or "")).strip(" .")
            folder = Path(runtime_config.episode_library_dir) / safe_name if safe_name else Path(runtime_config.episode_library_dir)
        if folder is None:
            folder = runtime_config.data_dir / "episodes"
        try:
            folder.mkdir(parents=True, exist_ok=True)
            resolved = folder.resolve()
            if not resolved.is_dir():
                raise HTTPException(400, "Show episode path is not a folder.")
            if os.name == "nt":
                os.startfile(str(resolved))  # type: ignore[attr-defined]
            else:
                subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(resolved)])
        except OSError as exc:
            raise HTTPException(500, f"Could not open show folder: {exc}") from exc
        return {"opened": str(resolved)}

    @application.post("/api/setup/open-link")
    def setup_open_link(payload: SetupLinkRequest, request: Request) -> dict[str, Any]:
        return setup_action(request, lambda setup: setup.open_link(payload.task))

    @application.post("/api/setup/show")
    def setup_show(payload: SetupShowRequest, request: Request) -> dict[str, Any]:
        return setup_action(request, lambda setup: setup.create_show(payload.name, payload.look))

    @application.post("/api/setup/look")
    def setup_look(payload: SetupLookRequest, request: Request) -> dict[str, Any]:
        return setup_action(request, lambda setup: setup.apply_look(payload.profile_id, payload.look))

    # -- help: problem reports and "Fix it with AI" ---------------------------
    def support_action(request: Request, action: Callable[[SupportService], Any]) -> Any:
        try:
            return action(request.app.state.support)
        except SupportError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @application.get("/api/support/info")
    def support_info(request: Request) -> dict[str, Any]:
        return request.app.state.support.info()

    @application.post("/api/support/screenshot")
    def support_screenshot(request: Request) -> dict[str, Any]:
        return support_action(request, lambda support: support.capture_screenshot())

    @application.get("/api/support/captures/{capture_id}.png")
    def support_capture(capture_id: str, request: Request) -> FileResponse:
        return support_action(request, lambda support: FileResponse(support.capture_path(capture_id, ".png"), media_type="image/png"))

    @application.post("/api/support/captures/{capture_id}/discard")
    def support_discard_capture(capture_id: str, request: Request) -> dict[str, bool]:
        return request.app.state.support.discard_capture(capture_id)

    @application.post("/api/support/recording/start")
    def support_record_start(request: Request) -> dict[str, Any]:
        return support_action(request, lambda support: support.start_recording())

    @application.post("/api/support/recording/stop")
    def support_record_stop(request: Request) -> dict[str, Any]:
        return support_action(request, lambda support: support.stop_recording())

    @application.post("/api/support/report")
    def support_report(payload: SupportReportRequest, request: Request) -> dict[str, Any]:
        return support_action(request, lambda support: support.create_report(
            payload.description, screenshot_id=payload.screenshot_id, recording_id=payload.recording_id, ai=payload.ai))

    @application.post("/api/support/fix")
    def support_fix(payload: SupportFixRequest, request: Request) -> dict[str, Any]:
        return support_action(request, lambda support: support.prepare_fix(payload.description))

    @application.get("/api/support/can-open")
    def support_can_open(path: str, request: Request) -> dict[str, Any]:
        return {"ok": request.app.state.support.allowed_to_open(path)}

    @application.post("/api/support/open")
    def support_open(payload: SupportOpenRequest, request: Request) -> dict[str, Any]:
        """Fallback when there is no desktop window: open a launcher or show a saved report."""
        support = request.app.state.support
        if not support.allowed_to_open(payload.path):
            raise HTTPException(status_code=400, detail="That file can't be opened from here.")
        if "://" in payload.path:
            os.startfile(payload.path)  # type: ignore[attr-defined]  # noqa: S606 - URI scheme approved by SupportService
            return {"opened": True}
        resolved_target = str(Path(payload.path).resolve())
        if resolved_target.lower().endswith(".zip"):
            subprocess.Popen(["explorer.exe", f"/select,{resolved_target}"])
        else:
            os.startfile(resolved_target)  # type: ignore[attr-defined]  # noqa: S606 - a launcher this app just wrote
        return {"opened": True}

    @application.post("/api/setup/complete")
    def setup_complete(payload: SetupCompleteRequest, request: Request) -> dict[str, Any]:
        return request.app.state.setup.set_completed(payload.completed)

    @application.post("/api/agent/codex/chat")
    def codex_chat(payload: CodexChatRequest, request: Request) -> Response:
        agent = CodexAgent(runtime_config, operations(request))
        context = None
        imported_source_id = None
        if payload.import_job_id:
            # A Studio handoff identifies an existing local transcription, not a
            # URL or a path supplied to the model. Never mix it with editor chat.
            job = agent.db.query_one(
                """SELECT j.status,j.payload_json,s.id AS source_id FROM processing_jobs j
                   JOIN sources s ON s.id=j.source_id WHERE j.id=? AND j.kind='process_source'""",
                (payload.import_job_id,))
            if not job:
                raise HTTPException(404, "The attached video is no longer available.")
            target = json.loads(job["payload_json"])
            if (payload.editor_context or target.get("profile_id") != payload.profile_id
                    or target.get("target_stage") != "transcript"):
                raise HTTPException(409, "Choose a Studio conversation for the imported video's page.")
            if job["status"] != "completed":
                raise HTTPException(409, "The transcript isn’t ready. Check this import in Activity.")
            imported_source_id = job["source_id"]
        if payload.editor_context:
            context = payload.editor_context.model_dump()
            row = agent.db.query_one("SELECT profile_id FROM clip_candidates WHERE id=?", (context["candidate_id"],))
            if not row:
                raise HTTPException(404, "The editor clip no longer exists.")
            if row["profile_id"] != payload.profile_id:
                raise HTTPException(409, "Choose a conversation for the open clip's show before editing.")
            timeline, revision = operations(request).timeline_service.get_or_create(context["candidate_id"])
            if revision != context["expected_revision"]:
                raise HTTPException(409, "The clip changed elsewhere. Load the latest saved version before sending this edit.")
            scene_ids = {scene["id"] for scene in timeline.get("camera_scenes", [])}
            if any(scene_id not in scene_ids for scene_id in context["selected_scene_ids"]):
                raise HTTPException(409, "The selected scenes changed. Select them again before sending.")
        stream = agent.chat_stream(
            profile_id=payload.profile_id,
            template_id=payload.template_id,
            message=payload.message,
            api_root=f"{str(request.base_url).rstrip('/')}/api",
            session_id=payload.session_id,
            model=payload.model,
            thinking=payload.thinking,
            **({"editor_context": context} if context is not None else {}),
            **({"imported_source_id": imported_source_id} if imported_source_id else {}),
        )
        from fastapi.responses import StreamingResponse

        return StreamingResponse(
            stream,
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @application.get("/api/agent/profiles/{profile_id}/style")
    def codex_profile_style(profile_id: str, request: Request) -> dict[str, Any]:
        return CodexAgent(runtime_config, operations(request)).profile_style(profile_id)

    @application.put("/api/agent/candidates/{candidate_id}/timeline")
    def codex_save_timeline(
        candidate_id: str,
        payload: AgentTimelineRequest,
        request: Request,
    ) -> dict[str, Any]:
        return operations(request).save_timeline(
            candidate_id,
            payload.timeline,
            actor="agent",
            expected_revision=payload.expected_revision,
            reason=payload.reason,
            merge=payload.merge,
        )

    @application.post("/api/agent/command")
    def agent_command(payload: AgentRequest, request: Request) -> dict[str, Any]:
        return operations(request).interpret_agent_command(
            payload.text,
            payload.use_ollama,
            payload.source_ids,
            payload.profile_id,
            payload.candidate_id,
            payload.template_id,
        )

    @application.post("/api/agent/voice/transcribe")
    async def transcribe_voice_command(request: Request) -> dict[str, Any]:
        audio = await _read_bounded_body(request, 25 * 1024 * 1024, "Voice command recording must be smaller than 25 MB.")
        ops = operations(request)
        return await asyncio.to_thread(ops.transcribe_voice_command, audio, request.headers.get("content-type", ""))

    @application.get("/api/agent/plans/pending")
    def list_pending_agent_plans(
        request: Request,
        profile_id: str = Query(..., min_length=1, max_length=200),
        limit: int = Query(default=10, ge=1, le=10),
    ) -> list[dict[str, Any]]:
        return operations(request).list_pending_agent_plans(profile_id, limit)

    @application.post("/api/agent/plans/{plan_id}/confirm", status_code=202)
    def confirm_agent_plan(plan_id: str, request: Request) -> dict[str, Any]:
        return operations(request).confirm_agent_plan(plan_id)

    @application.post("/api/agent/plans/{plan_id}/dismiss")
    def dismiss_agent_plan(plan_id: str, request: Request) -> dict[str, Any]:
        return operations(request).dismiss_agent_plan(plan_id)

    @application.post("/api/agent/montages", status_code=202)
    def agent_create_montage(payload: MontageRequest, request: Request) -> dict[str, Any]:
        return operations(request).create_montage(
            payload.profile_id, payload.title, payload.candidate_ids, actor="agent", auto_direct=payload.auto_direct,
        )

    @application.get("/api/analytics/usage")
    def ai_usage_analytics(
        request: Request,
        range: str = Query(default="7d", pattern="^(today|7d|30d|all)$"),
    ) -> dict[str, Any]:
        return usage_analytics.summarize_usage(operations(request).db, range_key=range)

    @application.get("/api/analytics/usage/export")
    def export_ai_usage_analytics(
        request: Request,
        range: str = Query(default="all", pattern="^(today|7d|30d|all)$"),
    ) -> Response:
        csv_text = usage_analytics.export_usage_csv(operations(request).db, range_key=range)
        return Response(
            content=csv_text,
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="clipzzz-ai-usage.csv"'},
        )

    @application.delete("/api/analytics/usage")
    def clear_ai_usage_analytics(request: Request) -> dict[str, Any]:
        cleared = usage_analytics.clear_usage(operations(request).db)
        return {"cleared": cleared}

    @application.post("/api/agent/candidates/{candidate_id}/draft-export", status_code=202)
    def agent_draft_export(candidate_id: str, request: Request, quality: Optional[int] = Query(default=None, ge=12, le=35)) -> dict[str, Any]:
        return operations(request).queue_draft_export(candidate_id, actor="agent", quality=quality)

    # Keep the SPA fallback last, after every API route.
    frontend = Frontend(runtime_config.frontend_dist)
    application.add_api_route("/{spa_path:path}", frontend.serve, methods=["GET"], include_in_schema=False)

    return application


app = create_app()
