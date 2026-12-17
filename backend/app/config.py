from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _load_project_env(path: Path) -> None:
    """Load simple KEY=VALUE project settings without overriding the launcher."""

    if not path.is_file():
        return
    for raw_line in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if not key.replace("_", "").isalnum() or not key[0].isalpha():
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
            value = value[1:-1]
        os.environ.setdefault(key, value)


def _windows_known_folder(folder_guid: str) -> Path | None:
    """Resolve a Windows Known Folder (handles OneDrive Known Folder Move)."""
    if os.name != "nt":
        return None
    try:
        import ctypes
        import uuid

        class _GUID(ctypes.Structure):
            _fields_ = [
                ("Data1", ctypes.c_uint32),
                ("Data2", ctypes.c_uint16),
                ("Data3", ctypes.c_uint16),
                ("Data4", ctypes.c_ubyte * 8),
            ]

        parsed = uuid.UUID(folder_guid)
        guid = _GUID(parsed.time_low, parsed.time_mid, parsed.time_hi_version, (ctypes.c_ubyte * 8)(*parsed.bytes[8:]))
        ptr = ctypes.c_wchar_p()
        hr = ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(ptr))
        if hr != 0 or not ptr.value:
            return None
        try:
            return Path(ptr.value)
        finally:
            ctypes.windll.ole32.CoTaskMemFree(ptr)
    except Exception:
        return None


def _resolve_configured_path(raw: str) -> Path:
    text = raw.strip()
    normalized = text.replace("\\", "/")
    if normalized.startswith("~/AppData/Local/") and os.getenv("LOCALAPPDATA"):
        rel = normalized[len("~/AppData/Local/"):]
        return (Path(os.environ["LOCALAPPDATA"]) / rel).resolve()
    known_map = (
        ("~/Videos/", "{18989B1D-99B5-455B-841C-AB7C74E4DDFC}"),
        ("~/Pictures/", "{33E28130-4E1E-4676-835A-98395C3BC3BB}"),
    )
    for prefix, guid in known_map:
        if normalized.startswith(prefix):
            rel = normalized[len(prefix):]
            literal = Path(text).expanduser()
            if not literal.exists():
                known = _windows_known_folder(guid)
                if known is not None:
                    return (known / rel).resolve()
            return literal.resolve()
    return Path(text).expanduser().resolve()


def _env_flag(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class AppConfig:
    """Filesystem and runtime configuration.

    Source media always remains outside these managed paths and is opened read-only.
    Tests can construct this object directly so they never touch user data.
    """

    data_dir: Path
    database_path: Path
    cache_dir: Path
    output_dir: Path
    frontend_dist: Path
    ffmpeg_path: str = "ffmpeg"
    ffprobe_path: str = "ffprobe"
    whisper_model: str = "small.en"
    whisper_device: str = "cuda"
    whisper_compute_type: str = "auto"
    export_encoder: str = "h264_nvenc"
    # Bring a clip whose sound the user has not adjusted to the usual social
    # loudness when it is exported. STANLEY_AUTO_LEVEL_EXPORTS=0 turns it off.
    auto_level_exports: bool = True
    # Intermediate editor autosaves older than this many days are removed in
    # the background (first, current, exported, AI-made and named versions are
    # always kept). STANLEY_AUTOSAVE_HISTORY_DAYS=0 keeps everything.
    autosave_history_days: int = 30
    allow_fixture_sidecars: bool = False
    max_workers: int = 2
    ollama_url: str = "http://127.0.0.1:11434"
    ollama_model: str = "qwen3:14b"
    ollama_timeout_seconds: float = 45.0
    voice_whisper_model: str = "small.en"
    voice_max_bytes: int = 15 * 1024 * 1024
    automatic_library_backup_hours: float = 0.0
    codex_model: str = "gpt-sol"
    retire_demo_content: bool = False
    episode_library_dir: Path | None = None
    # "stable" or "beta" - purely a display channel so two installs running
    # side by side are unmistakable; it changes no behaviour.
    channel: str = "stable"
    generated_images_dir: Path | None = None
    # Reads public YouTube metadata (replay graph, chapters) for downloaded episodes.
    ytdlp_path: str = "yt-dlp"
    # Public builds only use starter mode. Other values do not enable extra profiles.
    show_set: str = "starter"
    # Offer the first-run welcome (PC check, AI sign-in, folders) until it is finished.
    setup_wizard: bool = False

    @classmethod
    def from_env(cls) -> "AppConfig":
        repo_root = Path(__file__).resolve().parents[2]
        _load_project_env(repo_root / ".env")
        default_root = Path(os.getenv("LOCALAPPDATA", str(repo_root / ".local"))) / "Clipzzz" / "source-data"
        data_dir = _resolve_configured_path(os.getenv("STANLEY_DATA_DIR", str(default_root)))
        default_output_dir = "~/Videos/Clipzzz Clips"
        default_episode_library = "~/Videos/Clipzzz Episodes"
        return cls(
            data_dir=data_dir,
            database_path=_resolve_configured_path(os.getenv("STANLEY_DATABASE", str(data_dir / "stanley.db"))),
            cache_dir=_resolve_configured_path(os.getenv("STANLEY_CACHE_DIR", str(data_dir / "cache"))),
            output_dir=_resolve_configured_path(os.getenv("STANLEY_OUTPUT_DIR", default_output_dir)),
            frontend_dist=_resolve_configured_path(os.getenv("STANLEY_FRONTEND_DIST", str(repo_root / "frontend" / "dist"))),
            generated_images_dir=_resolve_configured_path(os.getenv("STANLEY_IMAGES_DIR", "~/Pictures/Clipzzz Images")),
            ffmpeg_path=os.getenv("STANLEY_FFMPEG", "ffmpeg"),
            ffprobe_path=os.getenv("STANLEY_FFPROBE", "ffprobe"),
            ytdlp_path=os.getenv("STANLEY_YTDLP", "yt-dlp"),
            whisper_model=os.getenv("STANLEY_WHISPER_MODEL", "large-v3-turbo"),
            whisper_device=os.getenv("STANLEY_WHISPER_DEVICE", "auto"),
            whisper_compute_type=os.getenv("STANLEY_WHISPER_COMPUTE_TYPE", "auto"),
            export_encoder=os.getenv("STANLEY_EXPORT_ENCODER", "h264_nvenc"),
            auto_level_exports=os.getenv("STANLEY_AUTO_LEVEL_EXPORTS", "1").strip().lower() not in {"0", "false", "off", "no"},
            autosave_history_days=max(0, int(os.getenv("STANLEY_AUTOSAVE_HISTORY_DAYS", "30"))),
            allow_fixture_sidecars=_env_flag("STANLEY_ALLOW_SIDECAR_TRANSCRIPTS"),
            max_workers=max(1, int(os.getenv("STANLEY_MAX_WORKERS", "2"))),
            channel="beta" if os.getenv("STANLEY_CHANNEL", "").strip().lower() == "beta" else "stable",
            ollama_url=os.getenv("STANLEY_OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/"),
            ollama_model=os.getenv("STANLEY_OLLAMA_MODEL", "qwen3:14b"),
            ollama_timeout_seconds=max(2.0, min(120.0, float(os.getenv("STANLEY_OLLAMA_TIMEOUT_SECONDS", "45")))),
            voice_whisper_model=os.getenv("STANLEY_VOICE_WHISPER_MODEL", os.getenv("STANLEY_WHISPER_MODEL", "large-v3-turbo")),
            voice_max_bytes=max(1024, min(50 * 1024 * 1024, int(os.getenv("STANLEY_VOICE_MAX_BYTES", str(15 * 1024 * 1024))))),
            automatic_library_backup_hours=max(
                0.0,
                min(168.0, float(os.getenv("STANLEY_AUTOMATIC_BACKUP_HOURS", "24"))),
            ),
            codex_model=os.getenv("STANLEY_CODEX_MODEL", "gpt-sol").strip() or "gpt-sol",
            retire_demo_content=_env_flag("STANLEY_RETIRE_DEMO", True),
            show_set="starter",
            setup_wizard=_env_flag("STANLEY_SETUP_WIZARD", True),
            episode_library_dir=_resolve_configured_path(
                os.getenv("STANLEY_EPISODE_LIBRARY_DIR", default_episode_library)
            ),
        )

    def ensure_directories(self) -> None:
        for path in (self.data_dir, self.database_path.parent, self.cache_dir, self.output_dir):
            path.mkdir(parents=True, exist_ok=True)
