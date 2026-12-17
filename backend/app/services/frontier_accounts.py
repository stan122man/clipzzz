"""Frontier AI provider accounts & credentials manager.

Handles:
- Multi-account discovery, switching, and sign-in for Codex (CODEX_HOME) and
  Claude Code (CLAUDE_CONFIG_DIR + optional .env OAuth token).
- Google Gemini (OpenAI-compatible endpoint) and xAI Grok API configuration,
  live model discovery, and connection testing.

Security: API keys and OAuth tokens are NEVER returned in HTTP responses;
only non-secret account metadata (email, plan, display name, has_api_key) is exposed.
"""
from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Optional

from ..config import AppConfig
from . import claude_runner, gemini_runner, grok_runner

GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai"
GROK_BASE_URL = "https://api.x.ai/v1"

GEMINI_FALLBACK_MODELS: list[tuple[str, str]] = [
    ("gemini-2.5-pro", "Gemini 2.5 Pro (Google best)"),
    ("gemini-2.5-flash", "Gemini 2.5 Flash (Google, faster)"),
    ("gemini-2.5-flash-lite", "Gemini 2.5 Flash-Lite (Google, fastest)"),
]

GROK_FALLBACK_MODELS: list[tuple[str, str]] = [
    ("grok-4", "Grok 4 (xAI best)"),
    ("grok-4-fast", "Grok 4 Fast (xAI, faster)"),
    ("grok-3", "Grok 3 (xAI)"),
    ("grok-3-mini", "Grok 3 Mini (xAI, fastest)"),
]

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_NEW_CONSOLE = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
_SLUG_RE = re.compile(r"[^a-z0-9]+")
_CLAUDE_STATUS_TTL_S = 20.0
_REMOTE_MODELS_TTL_S = 300.0
_cache_lock = threading.Lock()
_claude_status_cache: dict[str, tuple[float, dict[str, Any]]] = {}
_remote_models_cache: dict[str, tuple[float, list[dict[str, Any]]]] = {}


def clear_caches() -> None:
    with _cache_lock:
        _claude_status_cache.clear()
        _remote_models_cache.clear()
    grok_runner.clear_status_cache()
    gemini_runner.clear_status_cache()


def _pref_get(db: Any, key: str) -> str:
    row = db.query_one("SELECT value FROM app_preferences WHERE key = ?", (key,))
    return str((row or {}).get("value") or "").strip()


def _pref_set(db: Any, key: str, value: str) -> None:
    cleaned = value.strip()
    if cleaned:
        db.execute(
            "INSERT INTO app_preferences(key,value) VALUES (?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, cleaned),
        )
    else:
        db.execute("DELETE FROM app_preferences WHERE key = ?", (key,))


def _slugify(label: str) -> str:
    slug = _SLUG_RE.sub("-", label.strip().lower()).strip("-")
    return slug[:40] or f"account-{int(time.time())}"


def _decode_jwt_payload(token: str) -> dict[str, Any]:
    parts = str(token or "").split(".")
    if len(parts) < 2:
        return {}
    segment = parts[1]
    padding = "=" * ((4 - len(segment) % 4) % 4)
    try:
        raw = base64.urlsafe_b64decode(segment + padding)
        parsed = json.loads(raw.decode("utf-8", errors="replace"))
        return parsed if isinstance(parsed, dict) else {}
    except (ValueError, OSError):
        return {}


# ------------------------------------------------------------------ Codex accounts


def _read_codex_dir_meta(config_dir: Path) -> dict[str, Any]:
    auth_file = config_dir / "auth.json"
    if not auth_file.is_file():
        return {"connected": False, "email": None, "name": None, "plan": None}
    try:
        data = json.loads(auth_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"connected": False, "email": None, "name": None, "plan": None}
    if not isinstance(data, dict):
        return {"connected": False, "email": None, "name": None, "plan": None}
    tokens = data.get("tokens") if isinstance(data.get("tokens"), dict) else {}
    id_token = str(tokens.get("id_token") or "")
    has_creds = bool(id_token or tokens.get("access_token") or data.get("OPENAI_API_KEY"))
    payload = _decode_jwt_payload(id_token) if id_token else {}
    auth_claims = payload.get("https://api.openai.com/auth") if isinstance(payload.get("https://api.openai.com/auth"), dict) else {}
    email = str(payload.get("email") or "").strip() or None
    name = str(payload.get("name") or "").strip() or None
    plan = str(auth_claims.get("chatgpt_plan_type") or data.get("auth_mode") or "").strip() or None
    return {"connected": has_creds, "email": email, "name": name, "plan": plan}


def _account_label_from_dir(path: Path, default_label: str) -> str:
    meta_file = path / ".clipzzz-account.json"
    if meta_file.is_file():
        try:
            saved = json.loads(meta_file.read_text(encoding="utf-8"))
            if isinstance(saved, dict) and saved.get("label"):
                return str(saved["label"]).strip()
        except (OSError, ValueError):
            pass
    return default_label


def list_codex_accounts(db: Any, config: AppConfig, *, home_dir: Optional[Path] = None) -> list[dict[str, Any]]:
    home = home_dir or Path.home()
    candidates: list[tuple[str, str, Path, str]] = [
        ("default", "Default Codex", home / ".codex", "system"),
    ]
    seen_paths: set[str] = {str((home / ".codex").resolve()).lower()}

    if not config.allow_fixture_sidecars or home_dir is not None:
        # Discover ~/.codex-* and ~/CodexAccount*/codex-home directories automatically
        try:
            for child in sorted(home.iterdir(), key=lambda p: p.name.lower()):
                if not child.is_dir():
                    continue
                lower = child.name.lower()
                target: Optional[Path] = None
                label = child.name
                if lower.startswith(".codex-"):
                    target = child
                    label = child.name[len(".codex-"):].replace("-", " ").replace("_", " ").title()
                elif lower.startswith("codexaccount") and (child / "codex-home").is_dir():
                    target = child / "codex-home"
                    suffix = child.name[len("codexaccount"):].strip(" -_")
                    label = f"Codex Account {suffix}" if suffix else child.name
                if target is not None:
                    norm = str(target.resolve()).lower()
                    if norm not in seen_paths:
                        seen_paths.add(norm)
                        candidates.append((f"dir:{_slugify(child.name)}", label, target, "discovered"))
        except OSError:
            pass

    managed_root = config.data_dir / "accounts" / "codex"
    if managed_root.is_dir():
        for child in sorted(managed_root.iterdir(), key=lambda p: p.name.lower()):
            if not child.is_dir():
                continue
            norm = str(child.resolve()).lower()
            if norm not in seen_paths:
                seen_paths.add(norm)
                label = _account_label_from_dir(child, child.name.replace("-", " ").title())
                candidates.append((f"managed:{child.name}", label, child, "clipzzz"))

    active_id = _pref_get(db, "active_codex_account_id") or "default"
    accounts: list[dict[str, Any]] = []
    for acc_id, label, path, source in candidates:
        meta = _read_codex_dir_meta(path)
        accounts.append({
            "id": acc_id,
            "label": label,
            "email": meta["email"],
            "name": meta["name"],
            "plan": meta["plan"],
            "config_dir": str(path),
            "connected": meta["connected"],
            "source": source,
            "active": acc_id == active_id,
        })
    if accounts and not any(a["active"] for a in accounts):
        accounts[0]["active"] = True
    return accounts


def active_codex_account(db: Any, config: AppConfig, *, home_dir: Optional[Path] = None) -> dict[str, Any]:
    accounts = list_codex_accounts(db, config, home_dir=home_dir)
    for acc in accounts:
        if acc["active"]:
            return acc
    return accounts[0]


def codex_env_for_active_account(db: Any, config: AppConfig, *, home_dir: Optional[Path] = None) -> Optional[dict[str, str]]:
    """Return process env with CODEX_HOME set when a non-default Codex account is active."""
    acc = active_codex_account(db, config, home_dir=home_dir)
    if acc["id"] == "default":
        return None
    env = dict(os.environ)
    env["CODEX_HOME"] = acc["config_dir"]
    return env


def select_codex_account(db: Any, config: AppConfig, account_id: str, *, home_dir: Optional[Path] = None) -> dict[str, Any]:
    accounts = list_codex_accounts(db, config, home_dir=home_dir)
    match = next((a for a in accounts if a["id"] == account_id), None)
    if not match:
        raise ValueError(f"Unknown Codex account: {account_id}")
    _pref_set(db, "active_codex_account_id", account_id)
    return match


def add_codex_account(db: Any, config: AppConfig, label: str, *, home_dir: Optional[Path] = None) -> dict[str, Any]:
    clean_label = " ".join(str(label or "").split()).strip()
    if not clean_label:
        raise ValueError("Enter a name for the new Codex account (for example 'Work' or 'Account 2').")
    slug = _slugify(clean_label)
    target = config.data_dir / "accounts" / "codex" / slug
    suffix = 2
    while target.exists():
        target = config.data_dir / "accounts" / "codex" / f"{slug}-{suffix}"
        suffix += 1
    target.mkdir(parents=True, exist_ok=True)
    (target / ".clipzzz-account.json").write_text(json.dumps({"label": clean_label}, indent=1), encoding="utf-8")
    # Copy base config.toml (settings only, never auth.json) if present
    default_cfg = (home_dir or Path.home()) / ".codex" / "config.toml"
    if default_cfg.is_file() and not (target / "config.toml").exists():
        try:
            shutil.copy2(default_cfg, target / "config.toml")
        except OSError:
            pass
    acc_id = f"managed:{target.name}"
    _pref_set(db, "active_codex_account_id", acc_id)
    return active_codex_account(db, config, home_dir=home_dir)


# ----------------------------------------------------------------- Claude accounts


def _read_claude_json_meta(config_dir: Path, is_default: bool, home: Path) -> dict[str, Any]:
    # Claude Code stores default oauthAccount in ~/.claude.json, and custom config_dir metadata in <dir>/.claude.json
    candidates = [config_dir / ".claude.json"]
    if is_default:
        candidates.insert(0, home / ".claude.json")
    for path in candidates:
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        oauth = data.get("oauthAccount") if isinstance(data, dict) else None
        if isinstance(oauth, dict) and (oauth.get("emailAddress") or oauth.get("displayName")):
            return {
                "email": str(oauth.get("emailAddress") or "").strip() or None,
                "name": str(oauth.get("displayName") or "").strip() or None,
                "org": str(oauth.get("organizationName") or "").strip() or None,
            }
    return {"email": None, "name": None, "org": None}


def _probe_claude_cli_status(config_dir: Path, *, is_default: bool = False, force: bool = False) -> dict[str, Any]:
    binary = claude_runner.claude_binary()
    if not binary:
        return {"installed": False, "logged_in": False, "plan": None}
    key = "default" if is_default else str(config_dir.resolve()).lower()
    now = time.monotonic()
    if not force:
        with _cache_lock:
            cached = _claude_status_cache.get(key)
        if cached and (now - cached[0]) < _CLAUDE_STATUS_TTL_S:
            return dict(cached[1])
    env = dict(os.environ)
    if is_default:
        # Never force CLAUDE_CONFIG_DIR on the default profile; Claude Code reads ~/.claude.json natively.
        env.pop("CLAUDE_CONFIG_DIR", None)
    else:
        env["CLAUDE_CONFIG_DIR"] = str(config_dir)
    # Strip .env OAuth token when probing a specific config_dir so we check that exact account's CLI login!
    env.pop("CLAUDE_CODE_OAUTH_TOKEN", None)
    try:
        result = subprocess.run(
            [binary, "auth", "status", "--json"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            env=env,
            creationflags=_NO_WINDOW,
            stdin=subprocess.DEVNULL,
        )
        info = json.loads(result.stdout or "{}")
        status = {
            "installed": True,
            "logged_in": bool(info.get("loggedIn")),
            "plan": info.get("subscriptionType") if info.get("loggedIn") else None,
        }
    except (OSError, subprocess.SubprocessError, ValueError):
        status = {"installed": True, "logged_in": False, "plan": None}
    with _cache_lock:
        _claude_status_cache[key] = (now, status)
    return dict(status)


def list_claude_accounts(
    db: Any,
    config: AppConfig,
    *,
    home_dir: Optional[Path] = None,
    probe_cli: bool = True,
    force: bool = False,
) -> list[dict[str, Any]]:
    home = home_dir or Path.home()
    candidates: list[tuple[str, str, Path, str, bool]] = [
        ("default", "Default Claude", home / ".claude", "system", True),
    ]
    seen_paths: set[str] = {str((home / ".claude").resolve()).lower()}

    if not config.allow_fixture_sidecars or home_dir is not None:
        try:
            for child in sorted(home.iterdir(), key=lambda p: p.name.lower()):
                if not child.is_dir():
                    continue
                lower = child.name.lower()
                if lower.startswith(".claude-"):
                    norm = str(child.resolve()).lower()
                    if norm not in seen_paths:
                        seen_paths.add(norm)
                        suffix = child.name[len(".claude-"):].replace("-", " ").replace("_", " ").title()
                        candidates.append((f"dir:{_slugify(child.name)}", f"Claude ({suffix})", child, "discovered", False))
        except OSError:
            pass

    managed_root = config.data_dir / "accounts" / "claude"
    if managed_root.is_dir():
        for child in sorted(managed_root.iterdir(), key=lambda p: p.name.lower()):
            if not child.is_dir():
                continue
            norm = str(child.resolve()).lower()
            if norm not in seen_paths:
                seen_paths.add(norm)
                label = _account_label_from_dir(child, child.name.replace("-", " ").title())
                candidates.append((f"managed:{child.name}", label, child, "clipzzz", False))

    has_env_token = bool(os.environ.get("CLAUDE_CODE_OAUTH_TOKEN", "").strip())
    saved_active = _pref_get(db, "active_claude_account_id")
    # If the user hasn't picked a specific account yet and has an env token, default to env token when default CLI isn't logged in.
    cli_statuses: dict[str, dict[str, Any]] = {}
    should_probe = probe_cli and not (config.allow_fixture_sidecars and home_dir is None)
    if should_probe and claude_runner.claude_binary():
        with ThreadPoolExecutor(max_workers=min(4, max(1, len(candidates))), thread_name_prefix="clipzzz-claude-auth") as pool:
            futures = {
                acc_id: pool.submit(_probe_claude_cli_status, path, is_default=is_default, force=force)
                for acc_id, _l, path, _s, is_default in candidates
            }
            for acc_id, fut in futures.items():
                cli_statuses[acc_id] = fut.result()
    else:
        now = time.monotonic()
        with _cache_lock:
            for acc_id, _l, path, _s, is_default in candidates:
                key = "default" if is_default else str(path.resolve()).lower()
                cached = _claude_status_cache.get(key)
                if cached and (now - cached[0]) < _CLAUDE_STATUS_TTL_S:
                    cli_statuses[acc_id] = dict(cached[1])

    accounts: list[dict[str, Any]] = []
    for acc_id, label, path, source, is_default in candidates:
        meta = _read_claude_json_meta(path, is_default, home)
        cli_state = cli_statuses.get(acc_id, {"logged_in": False, "plan": None})
        accounts.append({
            "id": acc_id,
            "label": label,
            "email": meta["email"],
            "name": meta["name"],
            "plan": cli_state.get("plan"),
            "config_dir": str(path),
            "connected": bool(cli_state.get("logged_in")),
            "has_saved_profile": bool(meta["email"] or path.is_dir()),
            "source": source,
            "active": False,
        })

    if has_env_token:
        accounts.append({
            "id": "env",
            "label": "Environment token (.env)",
            "email": None,
            "name": "CLAUDE_CODE_OAUTH_TOKEN",
            "plan": "OAuth token",
            "config_dir": "",
            "connected": True,
            "has_saved_profile": True,
            "source": "env",
            "active": False,
        })

    # Choose active account
    active_id = saved_active
    if not active_id:
        first_connected = next((a["id"] for a in accounts if a["connected"] and a["id"] != "env"), None)
        active_id = first_connected or ("env" if has_env_token else "default")

    for acc in accounts:
        if acc["id"] == active_id:
            acc["active"] = True
            break
    else:
        if accounts:
            accounts[0]["active"] = True
    return accounts


def active_claude_account(db: Any, config: AppConfig, *, home_dir: Optional[Path] = None, probe_cli: bool = False) -> dict[str, Any]:
    accounts = list_claude_accounts(db, config, home_dir=home_dir, probe_cli=probe_cli)
    for acc in accounts:
        if acc["active"]:
            return acc
    return accounts[0]


def claude_runner_account_options(db: Any, config: AppConfig, *, home_dir: Optional[Path] = None) -> dict[str, Any]:
    """Return {config_dir, use_env_token} kwargs for claude_runner.stream_turn."""
    acc = active_claude_account(db, config, home_dir=home_dir, probe_cli=False)
    if acc["id"] == "env":
        return {"config_dir": None, "use_env_token": True}
    if acc["id"] == "default":
        # Never set CLAUDE_CONFIG_DIR for the default profile (lets Claude Code read ~/.claude.json natively).
        explicit = bool(_pref_get(db, "active_claude_account_id"))
        return {"config_dir": None, "use_env_token": not explicit}
    return {"config_dir": acc["config_dir"], "use_env_token": False}


def select_claude_account(db: Any, config: AppConfig, account_id: str, *, home_dir: Optional[Path] = None) -> dict[str, Any]:
    accounts = list_claude_accounts(db, config, home_dir=home_dir, probe_cli=False)
    match = next((a for a in accounts if a["id"] == account_id), None)
    if not match:
        raise ValueError(f"Unknown Claude account: {account_id}")
    _pref_set(db, "active_claude_account_id", account_id)
    return match


def add_claude_account(db: Any, config: AppConfig, label: str, *, home_dir: Optional[Path] = None) -> dict[str, Any]:
    clean_label = " ".join(str(label or "").split()).strip()
    if not clean_label:
        raise ValueError("Enter a name for the new Claude account (for example 'Account 2' or 'Work').")
    slug = _slugify(clean_label)
    target = config.data_dir / "accounts" / "claude" / slug
    suffix = 2
    while target.exists():
        target = config.data_dir / "accounts" / "claude" / f"{slug}-{suffix}"
        suffix += 1
    target.mkdir(parents=True, exist_ok=True)
    (target / ".clipzzz-account.json").write_text(json.dumps({"label": clean_label}, indent=1), encoding="utf-8")
    acc_id = f"managed:{target.name}"
    _pref_set(db, "active_claude_account_id", acc_id)
    return active_claude_account(db, config, home_dir=home_dir, probe_cli=False)


def launch_account_sign_in(provider: str, binary: str, config_dir: str = "") -> dict[str, Any]:
    """Launch the CLI browser sign-in flow scoped to one specific account or subscription app."""
    if not binary:
        install_hint = {
            "grok": "Install Grok CLI (`curl -fsSL https://x.ai/cli/install.sh | bash`) first.",
            "gemini": "Install Google Antigravity CLI (`irm https://antigravity.google/cli/install.ps1 | iex`) first.",
            "claude": "Install Claude Code (`irm https://claude.ai/install.ps1 | iex`) first.",
            "codex": "Install Codex CLI first.",
        }.get(provider, f"{provider.title()} CLI is not installed on this PC.")
        raise RuntimeError(install_hint)
    env = dict(os.environ)
    interactive_console = False
    if provider == "claude":
        if config_dir:
            Path(config_dir).mkdir(parents=True, exist_ok=True)
            env["CLAUDE_CONFIG_DIR"] = config_dir
            env.pop("CLAUDE_CODE_OAUTH_TOKEN", None)
        cmd = [binary, "auth", "login"]
    elif provider == "codex":
        if config_dir:
            Path(config_dir).mkdir(parents=True, exist_ok=True)
            env["CODEX_HOME"] = config_dir
        cmd = [binary, "login"]
    elif provider == "grok":
        env.pop("XAI_API_KEY", None)
        env.pop("GROK_CODE_XAI_API_KEY", None)
        cmd = [binary, "login", "--oauth"]
        interactive_console = True
    elif provider == "gemini":
        env.pop("GEMINI_API_KEY", None)
        env.pop("GOOGLE_API_KEY", None)
        cmd = [binary]
        interactive_console = True
    else:
        raise ValueError(f"Unsupported sign-in provider: {provider}")

    display_name = "Antigravity" if provider == "gemini" else provider.title()
    if sys.platform == "win32":
        if interactive_console:
            subprocess.Popen(
                cmd,
                env=env,
                creationflags=_NEW_CONSOLE,
                close_fds=True,
            )
        else:
            subprocess.Popen(
                cmd,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=_NO_WINDOW,
                close_fds=True,
            )
    else:
        subprocess.Popen(cmd, env=env, stdin=subprocess.DEVNULL, close_fds=True)
    clear_caches()
    return {
        "launched": True,
        "provider": provider,
        "config_dir": config_dir,
        "next": f"Complete the {display_name} sign-in in your browser, then return to Clipzzz.",
    }


# ------------------------------------------------------- Gemini & Grok (API)


def gemini_api_key(db: Any) -> str:
    return (
        _pref_get(db, "gemini_api_key")
        or os.environ.get("GEMINI_API_KEY", "").strip()
        or os.environ.get("GOOGLE_API_KEY", "").strip()
    )


def grok_api_key(db: Any) -> str:
    return (
        _pref_get(db, "grok_api_key")
        or os.environ.get("XAI_API_KEY", "").strip()
        or os.environ.get("GROK_API_KEY", "").strip()
    )


def gemini_cli_info(*, home_dir: Optional[Path] = None) -> dict[str, Any]:
    home = home_dir or Path.home()
    binary = shutil.which("gemini.cmd") or shutil.which("gemini.exe") or shutil.which("gemini") or ""
    email = None
    accounts_file = home / ".gemini" / "google_accounts.json"
    if accounts_file.is_file():
        try:
            data = json.loads(accounts_file.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("active"):
                email = str(data["active"]).strip()
        except (OSError, ValueError):
            pass
    return {"installed": bool(binary), "email": email}


def _fetch_provider_models(
    provider: str,
    base_url: str,
    api_key: str,
    *,
    timeout: float = 4.0,
) -> tuple[bool, list[dict[str, Any]], str]:
    if not api_key:
        return False, [], "No API key saved."
    url = f"{base_url.rstrip('/')}/models"
    request = urllib.request.Request(
        url,
        headers={"Accept": "application/json", "Authorization": f"Bearer {api_key}"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as exc:
        if exc.code in {401, 403}:
            return False, [], f"API key rejected (HTTP {exc.code}). Check your key and try again."
        return False, [], f"Provider returned HTTP {exc.code}."
    except (OSError, urllib.error.URLError, ValueError) as exc:
        return False, [], str(exc) or "Could not connect to provider."

    raw_items = payload.get("data") if isinstance(payload, dict) else payload
    if not isinstance(raw_items, list):
        return True, [], ""

    models: list[dict[str, Any]] = []
    seen: set[str] = set()
    skip_markers = ("embed", "imagen", "veo", "tts", "audio", "aqa", "bison", "gecko", "vision-only", "image")
    for item in raw_items:
        raw_id = str(item.get("id") if isinstance(item, dict) else item or "").strip()
        if raw_id.startswith("models/"):
            raw_id = raw_id[len("models/"):]
        lower = raw_id.lower()
        if not raw_id or raw_id in seen:
            continue
        if provider == "gemini" and not lower.startswith("gemini-"):
            continue
        if provider == "grok" and not lower.startswith("grok-"):
            continue
        if any(marker in lower for marker in skip_markers):
            continue
        seen.add(raw_id)
        pretty = raw_id.replace("-", " ").title()
        if provider == "gemini":
            pretty = pretty.replace("Gemini ", "Gemini ")
            label = f"{pretty} (Google)"
        else:
            label = f"{pretty} (xAI)"
        models.append({
            "id": f"{provider}:{raw_id}",
            "provider": provider,
            "family": provider,
            "runs": raw_id,
            "label": label,
            "latest": True,
        })
    return True, models, ""


def _curated_entries(provider: str, fallback: list[tuple[str, str]], live: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_runs = {m["runs"]: m for m in live}
    ordered: list[dict[str, Any]] = []
    used: set[str] = set()
    # Curated flagship models first (preserving nice labels)
    for raw_id, label in fallback:
        if not live or raw_id in by_runs:
            ordered.append({
                "id": f"{provider}:{raw_id}",
                "provider": provider,
                "family": provider,
                "runs": raw_id,
                "label": label,
                "latest": True,
            })
            used.add(raw_id)
    # Include up to 8 additional live flagship chat models (newest/most relevant first)
    extras = [m for m in live if m["runs"] not in used]
    extras.sort(key=lambda m: m["runs"], reverse=True)
    ordered.extend(extras[:8])
    return ordered


def frontier_api_models(
    db: Any,
    config: AppConfig,
    *,
    force: bool = False,
    gem_cli_override: Optional[dict[str, Any]] = None,
    grk_cli_override: Optional[dict[str, Any]] = None,
) -> list[dict[str, Any]]:
    """Return selectable model picker entries for Gemini & Grok (subscription app first, API key fallback)."""
    entries: list[dict[str, Any]] = []
    now = time.monotonic()

    # 1. Google Gemini: Antigravity subscription first if connected, else API key fallback.
    gem_cli = (
        gem_cli_override
        if gem_cli_override is not None
        else (
            gemini_runner.gemini_cli_status(force=force)
            if not config.allow_fixture_sidecars
            else {"installed": False, "app_installed": False, "connected": False, "via": "antigravity", "models": []}
        )
    )
    gem_key = gemini_api_key(db)
    if gem_cli.get("connected"):
        entries.extend(gem_cli.get("models") or [])
    elif gem_key:
        with _cache_lock:
            cached = _remote_models_cache.get("gemini")
        if not force and cached and (now - cached[0]) < _REMOTE_MODELS_TTL_S:
            entries.extend(cached[1])
        else:
            live: list[dict[str, Any]] = []
            if not config.allow_fixture_sidecars:
                ok, fetched, _err = _fetch_provider_models("gemini", GEMINI_BASE_URL, gem_key, timeout=2.5)
                if ok:
                    live = fetched
            curated = _curated_entries("gemini", GEMINI_FALLBACK_MODELS, live)
            with _cache_lock:
                _remote_models_cache["gemini"] = (now, curated)
            entries.extend(curated)

    # 2. xAI Grok: Subscription CLI first if signed in, else API key fallback.
    grk_cli = (
        grk_cli_override
        if grk_cli_override is not None
        else (
            grok_runner.grok_cli_status(force=force)
            if not config.allow_fixture_sidecars
            else {"installed": False, "connected": False, "models": []}
        )
    )
    grk_key = grok_api_key(db)
    if grk_cli.get("connected"):
        entries.extend(grk_cli.get("models") or [])
    elif grk_key:
        with _cache_lock:
            cached = _remote_models_cache.get("grok")
        if not force and cached and (now - cached[0]) < _REMOTE_MODELS_TTL_S:
            entries.extend(cached[1])
        else:
            live = []
            if not config.allow_fixture_sidecars:
                ok, fetched, _err = _fetch_provider_models("grok", GROK_BASE_URL, grk_key, timeout=2.5)
                if ok:
                    live = fetched
            curated = _curated_entries("grok", GROK_FALLBACK_MODELS, live)
            with _cache_lock:
                _remote_models_cache["grok"] = (now, curated)
            entries.extend(curated)
    return entries


def save_frontier_api_key(db: Any, provider: str, *, api_key: Optional[str] = None, clear: bool = False) -> dict[str, Any]:
    if provider not in {"gemini", "grok"}:
        raise ValueError(f"Unsupported API provider: {provider}")
    pref_key = f"{provider}_api_key"
    if clear:
        _pref_set(db, pref_key, "")
    elif api_key is not None and api_key.strip():
        _pref_set(db, pref_key, api_key.strip())
    with _cache_lock:
        _remote_models_cache.pop(provider, None)
    current_key = gemini_api_key(db) if provider == "gemini" else grok_api_key(db)
    base_url = GEMINI_BASE_URL if provider == "gemini" else GROK_BASE_URL
    fallback = GEMINI_FALLBACK_MODELS if provider == "gemini" else GROK_FALLBACK_MODELS
    if not current_key:
        return {"provider": provider, "configured": False, "has_api_key": False, "models": [], "message": f"Removed {provider.title()} API key."}
    ok, live, err = _fetch_provider_models(provider, base_url, current_key)
    models = _curated_entries(provider, fallback, live) if ok else _curated_entries(provider, fallback, [])
    if ok:
        with _cache_lock:
            _remote_models_cache[provider] = (time.monotonic(), models)
    return {
        "provider": provider,
        "configured": True,
        "has_api_key": True,
        "verified": ok,
        "models": models,
        "message": (
            f"Saved & verified — {len(models)} {provider.title()} model{'s' if len(models) != 1 else ''} ready."
            if ok
            else f"Key saved, but verification returned: {err}"
        ),
    }


def test_frontier_api_key(db: Any, provider: str, *, api_key: Optional[str] = None) -> dict[str, Any]:
    if provider not in {"gemini", "grok"}:
        raise ValueError(f"Unsupported API provider: {provider}")
    key = (api_key or "").strip() or (gemini_api_key(db) if provider == "gemini" else grok_api_key(db))
    if not key:
        return {"ok": False, "models": [], "message": f"Paste your {provider.title()} API key first."}
    base_url = GEMINI_BASE_URL if provider == "gemini" else GROK_BASE_URL
    fallback = GEMINI_FALLBACK_MODELS if provider == "gemini" else GROK_FALLBACK_MODELS
    ok, live, err = _fetch_provider_models(provider, base_url, key)
    if not ok:
        return {"ok": False, "models": [], "message": err}
    models = _curated_entries(provider, fallback, live)
    return {
        "ok": True,
        "models": models,
        "message": f"Connected — found {len(models)} {provider.title()} model{'s' if len(models) != 1 else ''}.",
    }


def resolve_frontier_route(db: Any, config: AppConfig, model_id: str) -> tuple[str, str, str, str, str]:
    """Return (provider, mode['cli'|'api'], base_url, api_key, raw_model) for Gemini or Grok.

    Prefers subscription CLI apps (Google Antigravity CLI / Grok Build CLI) over metered API keys,
    using a saved API key when configured as fallback.
    """
    text = str(model_id or "")
    if text.startswith("gemini:"):
        raw = text[len("gemini:"):].strip()
        key = gemini_api_key(db)
        if not config.allow_fixture_sidecars and gemini_runner.gemini_available():
            st = gemini_runner.gemini_cli_status()
            if st.get("connected"):
                if not key or gemini_runner.is_known_antigravity_model(raw):
                    return "gemini", "cli", "", "", raw
            elif not key:
                return "gemini", "cli", "", "", raw
        if key:
            return "gemini", "api", GEMINI_BASE_URL, key, raw
        if gemini_runner.gemini_available():
            return "gemini", "cli", "", "", raw
        raise RuntimeError("Install and sign in to Google Antigravity CLI (or add an optional API key) in Settings → AI & Shows.")
    if text.startswith("grok:"):
        raw = text[len("grok:"):].strip()
        key = grok_api_key(db)
        if not config.allow_fixture_sidecars and grok_runner.grok_available():
            st = grok_runner.grok_cli_status()
            if st.get("connected"):
                cli_slugs = {str(m.get("runs") or "") for m in (st.get("models") or [])} or {
                    slug for slug, _ in grok_runner.DEFAULT_SUBSCRIPTION_MODELS
                }
                if not key or raw in cli_slugs:
                    return "grok", "cli", "", "", raw
            elif not key:
                return "grok", "cli", "", "", raw
        if key:
            return "grok", "api", GROK_BASE_URL, key, raw
        if grok_runner.grok_available():
            return "grok", "cli", "", "", raw
        raise RuntimeError("Install and sign in to Grok CLI (or add an optional API key) in Settings → AI & Shows.")
    raise ValueError(f"Not a Gemini/Grok model ID: {model_id}")


def resolve_frontier_api_endpoint(db: Any, model_id: str) -> tuple[str, str, str, str]:
    """Return (provider, base_url, api_key, raw_model) for 'gemini:<model>' or 'grok:<model>'."""
    text = str(model_id or "")
    if text.startswith("gemini:"):
        raw = text[len("gemini:"):].strip()
        key = gemini_api_key(db)
        if not key:
            raise RuntimeError("Add your Google Gemini API key in Settings → AI & Shows first.")
        return "gemini", GEMINI_BASE_URL, key, raw
    if text.startswith("grok:"):
        raw = text[len("grok:"):].strip()
        key = grok_api_key(db)
        if not key:
            raise RuntimeError("Add your xAI Grok API key in Settings → AI & Shows first.")
        return "grok", GROK_BASE_URL, key, raw
    raise ValueError(f"Not a Gemini/Grok model ID: {model_id}")


def frontier_status(
    db: Any,
    config: AppConfig,
    *,
    home_dir: Optional[Path] = None,
    refresh: bool = False,
) -> dict[str, Any]:
    """Complete frontier provider & account status payload for Settings → AI & Shows."""
    if refresh:
        clear_caches()
    codex_accounts = list_codex_accounts(db, config, home_dir=home_dir)
    gem_key = gemini_api_key(db)
    grk_key = grok_api_key(db)

    def _get_claude() -> list[dict[str, Any]]:
        return list_claude_accounts(db, config, home_dir=home_dir, probe_cli=True, force=refresh)

    def _get_gem_cli() -> dict[str, Any]:
        if not config.allow_fixture_sidecars or home_dir is not None:
            return gemini_runner.gemini_cli_status(home_dir=home_dir, force=refresh)
        return {"installed": False, "app_installed": False, "connected": False, "via": "antigravity", "email": None, "models": []}

    def _get_grk_cli() -> dict[str, Any]:
        if not config.allow_fixture_sidecars:
            return grok_runner.grok_cli_status(force=refresh)
        return {"installed": False, "connected": False, "models": [], "default_model": None}

    with ThreadPoolExecutor(max_workers=3, thread_name_prefix="clipzzz-frontier-probe") as pool:
        f_claude = pool.submit(_get_claude)
        f_gem = pool.submit(_get_gem_cli)
        f_grk = pool.submit(_get_grk_cli)
        claude_accounts = f_claude.result()
        gem_cli = f_gem.result()
        grk_cli = f_grk.result()

    api_models = frontier_api_models(
        db,
        config,
        force=refresh,
        gem_cli_override=gem_cli,
        grk_cli_override=grk_cli,
    )
    gem_models = [m for m in api_models if m["provider"] == "gemini"]
    grk_models = [m for m in api_models if m["provider"] == "grok"]
    gem_mode = "cli" if gem_cli.get("connected") else ("api" if gem_key else "none")
    grk_mode = "cli" if grk_cli.get("connected") else ("api" if grk_key else "none")
    return {
        "codex": {
            "accounts": codex_accounts,
            "active_account_id": next((a["id"] for a in codex_accounts if a["active"]), "default"),
            "connected": any(a["connected"] and a["active"] for a in codex_accounts),
        },
        "claude": {
            "installed": claude_runner.claude_available(),
            "accounts": claude_accounts,
            "active_account_id": next((a["id"] for a in claude_accounts if a["active"]), "default"),
            "connected": any(a["connected"] and a["active"] for a in claude_accounts),
        },
        "gemini": {
            "configured": bool(gem_cli.get("connected") or gem_key),
            "mode": gem_mode,
            "has_api_key": bool(gem_key),
            "base_url": GEMINI_BASE_URL,
            "models": gem_models,
            "cli": {
                "installed": bool(gem_cli.get("installed")),
                "app_installed": bool(gem_cli.get("app_installed")),
                "connected": bool(gem_cli.get("connected")),
                "via": str(gem_cli.get("via") or "antigravity"),
                "email": gem_cli.get("email"),
            },
        },
        "grok": {
            "configured": bool(grk_cli.get("connected") or grk_key),
            "mode": grk_mode,
            "has_api_key": bool(grk_key),
            "base_url": GROK_BASE_URL,
            "models": grk_models,
            "cli": {
                "installed": bool(grk_cli.get("installed")),
                "connected": bool(grk_cli.get("connected")),
                "default_model": grk_cli.get("default_model"),
            },
        },
    }
