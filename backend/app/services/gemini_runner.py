"""Headless runner for Google Gemini via Google Antigravity CLI (`agy`).

Google retired individual OAuth in legacy `gemini-cli` in favor of the Antigravity
suite (`antigravity.google`), which shares unified credentials across the
Antigravity Desktop App, Antigravity IDE, and Antigravity CLI (`agy`).

Mirrors claude_runner's normalized event stream ({kind: session|text|tool|tool_done|error})
using `agy --input-format stream-json --output-format stream-json`, session-scoped
`GEMINI.md`, `.agents/mcp_config.json`, and `--settings` scoped to `mcp(stanley/*)`.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, AsyncGenerator, Optional, Sequence

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_SESSION_PREFIX = "agy:"
_STATUS_CACHE_TTL_S = 30.0
_cache_lock = threading.Lock()
_status_cache: dict[str, tuple[float, dict[str, Any]]] = {}
_available_slugs: set[str] = set()

_EFFORT_SUFFIX_RE = re.compile(r"^(gemini-.+?)-(low|medium|high|xhigh|max)$", re.IGNORECASE)
_LABEL_EFFORT_RE = re.compile(r"\s*\((?:Low|Medium|High|XHigh|Max)\)\s*$", re.IGNORECASE)

DEFAULT_SUBSCRIPTION_MODELS: list[tuple[str, str]] = [
    ("gemini-4-neon-high", "Gemini 4 Neon (Antigravity)"),
    ("gemini-4-carbon-high", "Gemini 4 Carbon (Antigravity)"),
    ("gemini-4-argon-medium", "Gemini 4 Argon (Antigravity)"),
    ("gemini-4-hydrogen-medium", "Gemini 4 Hydrogen (Antigravity)"),
    ("gemini-3.8-flash-medium", "Gemini 3.8 Flash (Antigravity)"),
]


class GeminiRunnerError(RuntimeError):
    pass


def clear_status_cache() -> None:
    global _available_slugs
    with _cache_lock:
        _status_cache.clear()
        _available_slugs = set()


def agy_binary() -> str:
    found = shutil.which("agy.exe") or shutil.which("agy")
    if found:
        return found
    if os.name == "nt":
        local_app = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
        candidates = [
            local_app / "agy" / "bin" / "agy.exe",
            Path.home() / ".local" / "bin" / "agy.exe",
        ]
    else:
        candidates = [
            Path.home() / ".local" / "bin" / "agy",
            Path("/usr/local/bin/agy"),
        ]
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return ""


def antigravity_app_installed() -> bool:
    if os.name == "nt":
        local_app = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
        return any(
            p.is_file()
            for p in (
                local_app / "Programs" / "Antigravity" / "Antigravity.exe",
                local_app / "Programs" / "Antigravity IDE" / "Antigravity IDE.exe",
            )
        )
    if sys.platform == "darwin":
        return Path("/Applications/Antigravity.app").exists()
    return (Path.home() / ".gemini" / "antigravity").is_dir()


def agy_available() -> bool:
    return bool(agy_binary())


# Backward-compatible aliases used across Clipzzz modules and tests.
gemini_binary = agy_binary
gemini_available = agy_available


def wrap_session_id(raw: str) -> str:
    return f"{_SESSION_PREFIX}{raw}"


def unwrap_session_id(stored: Optional[str]) -> Optional[str]:
    if stored and str(stored).startswith(_SESSION_PREFIX):
        return str(stored)[len(_SESSION_PREFIX):]
    return None


def is_gemini_session(stored: Optional[str]) -> bool:
    return bool(stored) and str(stored).startswith(_SESSION_PREFIX)


def _preferred_effort_order(base: str) -> tuple[str, ...]:
    lower = base.lower()
    if any(token in lower for token in ("flash", "hydrogen", "lite", "argon")):
        return ("medium", "high", "low", "xhigh")
    return ("high", "medium", "xhigh", "low")


def parse_agy_models(stdout: str) -> tuple[list[dict[str, Any]], set[str]]:
    """Parse `agy models` output into deduplicated Gemini picker entries plus all valid slugs."""
    grouped: dict[str, dict[str, tuple[str, str]]] = {}
    group_order: list[str] = []
    standalone: list[tuple[str, str]] = []
    all_slugs: set[str] = set()

    for raw_line in (stdout or "").splitlines():
        line = raw_line.strip()
        if not line or line.lower().startswith("fetching "):
            continue
        parts = re.split(r"\t+|\s{2,}", line, maxsplit=1)
        slug = parts[0].strip()
        if not slug.lower().startswith("gemini-"):
            continue
        all_slugs.add(slug)
        raw_label = parts[1].strip() if len(parts) > 1 else slug.replace("-", " ").title()
        match = _EFFORT_SUFFIX_RE.match(slug)
        if match:
            base = match.group(1)
            effort = match.group(2).lower()
            clean_label = _LABEL_EFFORT_RE.sub("", raw_label).strip() or base.replace("-", " ").title()
            if base not in grouped:
                grouped[base] = {}
                group_order.append(base)
            grouped[base][effort] = (slug, clean_label)
        else:
            standalone.append((slug, raw_label))

    models: list[dict[str, Any]] = []
    seen_slugs: set[str] = set()
    for base in group_order:
        variants = grouped[base]
        chosen: Optional[tuple[str, str]] = None
        chosen_effort = "medium"
        for effort in _preferred_effort_order(base):
            if effort in variants:
                chosen = variants[effort]
                chosen_effort = effort
                break
        if chosen is None:
            chosen_effort, chosen = next(iter(variants.items()))
        slug, clean_label = chosen
        if slug in seen_slugs:
            continue
        seen_slugs.add(slug)
        effort_order = [e for e in ("low", "medium", "high", "xhigh") if e in variants]
        models.append({
            "id": f"gemini:{slug}",
            "provider": "gemini",
            "family": "gemini",
            "runs": slug,
            "label": f"{clean_label} (Antigravity)",
            "latest": True,
            "via": "antigravity",
            "efforts": effort_order,
            "default_effort": chosen_effort if chosen_effort in effort_order else (effort_order[0] if effort_order else None),
        })

    # Include primary Gemini Orchestrator (if exposed) without flooding the picker.
    for slug, raw_label in standalone:
        if slug in seen_slugs:
            continue
        if slug.startswith("gemini-pro-orchestrator") and slug not in {"gemini-pro-orchestrator-neon", "gemini-pro-orchestrator"}:
            continue
        seen_slugs.add(slug)
        pretty = raw_label if raw_label.lower().startswith("gemini") else f"Gemini {raw_label}"
        models.append({
            "id": f"gemini:{slug}",
            "provider": "gemini",
            "family": "gemini",
            "runs": slug,
            "label": f"{pretty} (Antigravity)",
            "latest": True,
            "via": "antigravity",
            "efforts": [],
            "default_effort": None,
        })

    return models, all_slugs


def resolve_model_for_effort(model: str, thinking: Optional[str]) -> str:
    """Map the selected effort level onto a verified `agy` model effort slug when available."""
    with _cache_lock:
        slugs_snapshot = _available_slugs
    if not thinking or not slugs_snapshot:
        return model
    match = _EFFORT_SUFFIX_RE.match(model)
    if not match:
        return model
    base = match.group(1)
    targets = {
        "none": ("low", "medium"),
        "minimal": ("low", "medium"),
        "low": ("low", "medium"),
        "medium": ("medium", "low", "high"),
        "normal": ("medium", "low", "high"),
        "high": ("high", "medium"),
        "think": ("high", "medium"),
        "xhigh": ("xhigh", "high", "medium"),
        "hard": ("xhigh", "high", "medium"),
        "max": ("xhigh", "high", "medium"),
    }.get(str(thinking).lower(), ())
    for target in targets:
        candidate = f"{base}-{target}"
        if candidate in slugs_snapshot:
            return candidate
    return model


def antigravity_cli_status(*, home_dir: Optional[Path] = None, force: bool = False) -> dict[str, Any]:
    """Check if Antigravity CLI (`agy`) is installed, authenticated, and list Gemini models."""
    app_installed = antigravity_app_installed() if home_dir is None else False
    binary = agy_binary() if home_dir is None else ""
    if not binary:
        return {
            "installed": False,
            "app_installed": app_installed,
            "connected": False,
            "via": "antigravity",
            "email": None,
            "models": [],
        }

    cache_key = binary.lower()
    now = time.monotonic()
    if not force:
        with _cache_lock:
            cached = _status_cache.get(cache_key)
        if cached and (now - cached[0]) < _STATUS_CACHE_TTL_S:
            return dict(cached[1])

    models: list[dict[str, Any]] = []
    slugs: set[str] = set()
    connected = False
    child_env = {**os.environ}
    child_env.pop("GEMINI_API_KEY", None)
    child_env.pop("GOOGLE_API_KEY", None)

    try:
        result = subprocess.run(
            [binary, "models"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=12,
            env=child_env,
            creationflags=_NO_WINDOW,
            stdin=subprocess.DEVNULL,
        )
        if result.returncode == 0:
            models, slugs = parse_agy_models(result.stdout or "")
            connected = bool(models)
    except (OSError, subprocess.SubprocessError):
        pass

    status = {
        "installed": True,
        "app_installed": app_installed,
        "connected": connected,
        "via": "antigravity",
        "email": None,
        "models": models,
    }
    global _available_slugs
    with _cache_lock:
        if slugs:
            _available_slugs = set(slugs)
        _status_cache[cache_key] = (now, status)
    return dict(status)


# Backward-compatible alias used by frontier_accounts and tests.
gemini_cli_status = antigravity_cli_status


def is_known_antigravity_model(raw_model: str) -> bool:
    if not raw_model:
        return False
    with _cache_lock:
        slugs_snapshot = _available_slugs
    if slugs_snapshot:
        return raw_model in slugs_snapshot
    return raw_model in {slug for slug, _ in DEFAULT_SUBSCRIPTION_MODELS}


def install_antigravity_cli() -> dict[str, Any]:
    """Install the official Google Antigravity CLI (`agy`) so Clipzzz shares desktop sign-in."""
    if sys.platform == "win32":
        cmd = [
            "powershell.exe",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-Command",
            "irm https://antigravity.google/cli/install.ps1 | iex",
        ]
    else:
        cmd = ["bash", "-lc", "curl -fsSL https://antigravity.google/cli/install.sh | bash"]
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=180,
            creationflags=_NO_WINDOW,
            stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired as exc:
        raise GeminiRunnerError("Installing Antigravity CLI timed out. Try running the installer in PowerShell.") from exc
    except OSError as exc:
        raise GeminiRunnerError(f"Could not start Antigravity CLI installer: {exc}") from exc

    clear_status_cache()
    status = antigravity_cli_status(force=True)
    if not status.get("installed"):
        detail = (result.stderr or result.stdout or "").strip()[-600:]
        raise GeminiRunnerError(detail or f"Antigravity CLI installer exited with code {result.returncode}.")
    return {
        "installed": True,
        "connected": bool(status.get("connected")),
        "models": status.get("models") or [],
        "message": (
            f"Antigravity CLI installed & connected automatically — {len(status.get('models') or [])} Gemini models ready."
            if status.get("connected")
            else "Antigravity CLI installed. Click Sign in to link your Google Antigravity account."
        ),
    }


def plain_error(detail: str) -> str:
    lower = detail.lower()
    if "authentication required" in lower or "not authenticated" in lower or "sign in" in lower and "antigravity" in lower:
        return (
            "Google Antigravity needs to sign in. Open the Antigravity app or click Sign in "
            "under Google Gemini in Settings → AI & Shows."
        )
    if "invalid model selection" in lower or "not recognized as a known model" in lower:
        return (
            "That Gemini model slug isn't enabled on this Antigravity account. "
            "Click Refresh in Settings → AI & Shows → Frontier AI & Accounts and pick one of the listed Gemini models."
        )
    if "quota" in lower or "rate limit" in lower or "429" in lower:
        return "Your Google Antigravity quota or rate limit was reached. Switch models or try again shortly."
    return detail


def _extract_mcp_tool(step: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    tool_info = step.get("tool_info") if isinstance(step.get("tool_info"), dict) else {}
    raw_name = str(step.get("tool_name") or tool_info.get("name") or "")
    params = tool_info.get("parameters") if isinstance(tool_info.get("parameters"), dict) else {}
    if raw_name == "call_mcp_tool" and params.get("ToolName"):
        tool_name = str(params.get("ToolName") or "")
        args = params.get("Arguments")
        return tool_name, args if isinstance(args, dict) else {}
    for prefix in ("mcp_stanley_", "mcp__stanley__"):
        if raw_name.startswith(prefix):
            return raw_name[len(prefix):], params
    return raw_name, params


async def stream_turn(
    *,
    model: str,
    prompt: str,
    instructions_markdown: str,
    mcp_servers: dict[str, Any],
    session_dir: Path,
    resume_id: Optional[str] = None,
    allowed_tools: Optional[Sequence[str]] = None,
    thinking: Optional[str] = None,
) -> AsyncGenerator[dict[str, Any], None]:
    """Run one Gemini turn headlessly via Antigravity CLI (`agy`) and yield normalized chat events."""
    binary = agy_binary()
    if not binary:
        raise GeminiRunnerError(
            "Google Antigravity CLI (`agy`) is not installed. Click Install Antigravity CLI "
            "under Settings → AI & Shows → Google Gemini (or add an optional Gemini API key)."
        )

    session_dir.mkdir(parents=True, exist_ok=True)
    (session_dir / "GEMINI.md").write_text(instructions_markdown, encoding="utf-8")

    agents_dir = session_dir / ".agents"
    agents_dir.mkdir(parents=True, exist_ok=True)

    mcp_config_servers: dict[str, Any] = {}
    for server_name, server_cfg in mcp_servers.items():
        entry = dict(server_cfg)
        entry.setdefault("timeoutSeconds", 600)
        if server_name == "stanley" and allowed_tools:
            tool_list = list(allowed_tools)
            entry["enabledTools"] = tool_list
            entry["tools"] = {name: {"eager": True} for name in tool_list}
        mcp_config_servers[server_name] = entry
    (agents_dir / "mcp_config.json").write_text(
        json.dumps({"mcpServers": mcp_config_servers}, indent=1),
        encoding="utf-8",
    )

    settings_path = agents_dir / "clipzzz_session_settings.json"
    session_settings = {
        "agentMode": "",
        "toolPermission": "request-review",
        "permissions": {
            "allow": ["mcp(stanley/*)"],
            "deny": [
                "run_command(*)",
                "write_file(*)",
                "edit_file(*)",
                "read_file(*)",
                "Bash(*)",
                "Edit(*)",
                "Write(*)",
                "Read(*)",
                "WebFetch(*)",
                "WebSearch(*)",
            ],
        },
    }
    settings_path.write_text(json.dumps(session_settings, indent=1), encoding="utf-8")

    chosen_model = resolve_model_for_effort(model, thinking)
    command = [
        binary,
        "--input-format", "stream-json",
        "--output-format", "stream-json",
        "--model", chosen_model,
        "--disable-slash-commands",
        "--settings", str(settings_path),
        "--print-timeout", "11m",
    ]
    if resume_id:
        command += ["--conversation", resume_id]

    child_env = {**os.environ}
    # Always use the user's shared Antigravity subscription login, never accidentally billing an ambient API key.
    child_env.pop("GEMINI_API_KEY", None)
    child_env.pop("GOOGLE_API_KEY", None)

    spawn_kwargs: dict[str, Any] = {
        "cwd": str(session_dir),
        "env": child_env,
        "stdin": asyncio.subprocess.PIPE,
        "stdout": asyncio.subprocess.PIPE,
        "stderr": asyncio.subprocess.PIPE,
        "limit": 64 * 1024 * 1024,
    }
    if os.name == "nt":
        spawn_kwargs["creationflags"] = _NO_WINDOW

    process = await asyncio.create_subprocess_exec(*command, **spawn_kwargs)
    assert process.stdin and process.stdout and process.stderr
    user_envelope = json.dumps({"event": "user", "message": {"content": prompt}}, ensure_ascii=False) + "\n"

    started_tool_steps: dict[int, str] = {}
    finished_tool_steps: set[int] = set()
    emitted_text = False
    got_result = False

    async def read_stderr() -> bytes:
        assert process.stderr
        tail = bytearray()
        while True:
            try:
                chunk = await process.stderr.read(8192)
            except TypeError:
                chunk = await process.stderr.read()
                if chunk:
                    tail.extend(chunk)
                break
            if not chunk:
                break
            tail.extend(chunk)
            if len(tail) > 65_536:
                del tail[:-65_536]
        return bytes(tail[-65_536:])

    stderr_task = asyncio.ensure_future(read_stderr())

    try:
        try:
            process.stdin.write(user_envelope.encode("utf-8"))
            await process.stdin.drain()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            try:
                process.stdin.close()
            except Exception:
                pass
        while True:
            try:
                line = await asyncio.wait_for(process.stdout.readline(), timeout=660.0)
            except asyncio.TimeoutError:
                yield {"kind": "error", "message": "Google Antigravity stopped responding for over 11 minutes. Saved clips are unaffected; please retry."}
                got_result = True
                break
            if not line:
                break
            text = line.decode("utf-8", errors="replace").strip()
            if not text or not text.startswith("{"):
                continue
            try:
                event = json.loads(text)
            except json.JSONDecodeError:
                continue

            kind = str(event.get("event") or "")
            if kind == "init":
                conv_id = str(event.get("conversation_id") or "").strip()
                if conv_id:
                    yield {"kind": "session", "id": wrap_session_id(conv_id)}
            elif kind == "step_update":
                step = event.get("step_update") if isinstance(event.get("step_update"), dict) else {}
                step_type = str(step.get("step_type") or "")
                state = str(step.get("state") or "").upper()
                step_index = int(step.get("step_index") or 0)

                if step_type == "agent_response":
                    delta = str(step.get("text_delta") or "")
                    if delta:
                        emitted_text = True
                        yield {"kind": "text", "delta": delta}
                elif step_type == "tool":
                    name, tool_input = _extract_mcp_tool(step)
                    if not name:
                        continue
                    if state == "ACTIVE":
                        if step_index not in started_tool_steps:
                            started_tool_steps[step_index] = name
                            yield {"kind": "tool", "id": f"agy-step-{step_index}", "name": name, "input": tool_input}
                    elif state in {"DONE", "ERROR"} and step_index not in finished_tool_steps:
                        if step_index not in started_tool_steps:
                            started_tool_steps[step_index] = name
                            yield {"kind": "tool", "id": f"agy-step-{step_index}", "name": name, "input": tool_input}
                        finished_tool_steps.add(step_index)
                        tool_info = step.get("tool_info") if isinstance(step.get("tool_info"), dict) else {}
                        err_obj = tool_info.get("error")
                        err_msg: Optional[str] = None
                        if isinstance(err_obj, dict):
                            err_msg = str(err_obj.get("message") or err_obj.get("type") or "tool failed")[:600]
                        elif err_obj:
                            err_msg = str(err_obj)[:600]
                        elif state == "ERROR":
                            err_msg = str(tool_info.get("output") or "tool failed")[:600]
                        yield {"kind": "tool_done", "name": started_tool_steps[step_index], "error": err_msg}
            elif kind == "result":
                got_result = True
                res = event.get("result") if isinstance(event.get("result"), dict) else {}
                conv_id = str(res.get("conversation_id") or "").strip()
                if conv_id:
                    yield {"kind": "session", "id": wrap_session_id(conv_id)}
                usage = res.get("usage") if isinstance(res.get("usage"), dict) else {}
                if usage:
                    cr = int(usage.get("cache_read_tokens") or 0)
                    raw_in = int(usage.get("input_tokens") or 0)
                    # Antigravity reports total prompt input in input_tokens alongside cache_read_tokens.
                    fresh_in = max(0, raw_in - cr) if raw_in >= cr else raw_in
                    out = int(usage.get("output_tokens") or 0)
                    think = int(usage.get("thinking_tokens") or 0)
                    tot = int(usage.get("total_tokens") or (fresh_in + cr + out))
                    yield {
                        "kind": "usage",
                        "input_tokens": fresh_in,
                        "cache_read_tokens": cr,
                        "cache_write_tokens": 0,
                        "output_tokens": out,
                        "thinking_tokens": think,
                        "total_tokens": tot,
                        "context_tokens": raw_in,
                    }
                status = str(res.get("status") or "").upper()
                if status and status != "SUCCESS":
                    detail = str(res.get("error") or res.get("response") or f"Antigravity turn ended with status {status}")
                    yield {"kind": "error", "message": plain_error(detail)}
                elif not emitted_text:
                    fallback_text = str(res.get("response") or "")
                    if fallback_text:
                        emitted_text = True
                        yield {"kind": "text", "delta": fallback_text}

        return_code = await process.wait()
        stderr_bytes = await stderr_task
        if return_code != 0 and not got_result:
            detail = stderr_bytes.decode("utf-8", errors="replace").strip()[-1200:]
            yield {"kind": "error", "message": plain_error(detail) or f"Antigravity CLI exited with code {return_code}"}
    finally:
        stderr_task.cancel()
        await asyncio.gather(stderr_task, return_exceptions=True)
        if process.returncode is None:
            pid = getattr(process, "pid", None)
            if os.name == "nt" and pid:
                try:
                    await asyncio.to_thread(
                        subprocess.run,
                        ["taskkill", "/PID", str(pid), "/T", "/F"],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        creationflags=_NO_WINDOW,
                        timeout=5,
                    )
                except Exception:
                    process.kill()
            else:
                process.kill()
            await process.wait()
