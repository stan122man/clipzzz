"""Headless runner for xAI's Grok Build CLI (`grok`), using a SuperGrok / X Premium+ subscription.

Mirrors claude_runner's normalized event stream ({kind: session|text|tool|tool_done|error})
using Grok CLI's native `--output-format streaming-messages-json --include-partial-messages`
(Anthropic Messages API wire format) and project-scoped `.mcp.json` / `AGENTS.md`.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, AsyncGenerator, Optional

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_SESSION_PREFIX = "grok:"
_STATUS_CACHE_TTL_S = 20.0
_cache_lock = threading.Lock()
_status_cache: dict[str, tuple[float, dict[str, Any]]] = {}

DEFAULT_SUBSCRIPTION_MODELS: list[tuple[str, str]] = [
    ("grok-4.6", "Grok 4.6 (xAI subscription)"),
    ("grok-4.5", "Grok 4.5 (xAI subscription)"),
]


class GrokRunnerError(RuntimeError):
    pass


def clear_status_cache() -> None:
    with _cache_lock:
        _status_cache.clear()


def grok_binary() -> str:
    found = shutil.which("grok.exe") or shutil.which("grok")
    if found:
        return found
    native = Path.home() / ".grok" / "bin" / ("grok.exe" if os.name == "nt" else "grok")
    return str(native) if native.is_file() else ""


def grok_available() -> bool:
    return bool(grok_binary())


def wrap_session_id(raw: str) -> str:
    return f"{_SESSION_PREFIX}{raw}"


def unwrap_session_id(stored: Optional[str]) -> Optional[str]:
    if stored and str(stored).startswith(_SESSION_PREFIX):
        return str(stored)[len(_SESSION_PREFIX):]
    return None


def is_grok_session(stored: Optional[str]) -> bool:
    return bool(stored) and str(stored).startswith(_SESSION_PREFIX)


def grok_cli_status(*, force: bool = False) -> dict[str, Any]:
    """Check if Grok Build CLI is installed, signed in via subscription, and list its models."""
    binary = grok_binary()
    if not binary:
        return {"installed": False, "connected": False, "models": [], "default_model": None}
    key = binary.lower()
    now = time.monotonic()
    if not force:
        with _cache_lock:
            cached = _status_cache.get(key)
        if cached and (now - cached[0]) < _STATUS_CACHE_TTL_S:
            return dict(cached[1])

    env = dict(os.environ)
    env.pop("XAI_API_KEY", None)
    env.pop("GROK_CODE_XAI_API_KEY", None)
    connected = False
    models: list[dict[str, Any]] = []
    default_model: Optional[str] = None
    try:
        result = subprocess.run(
            [binary, "models"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            env=env,
            creationflags=_NO_WINDOW,
            stdin=subprocess.DEVNULL,
        )
        combined = f"{result.stdout or ''}\n{result.stderr or ''}"
        not_authed = "not authenticated" in combined.lower() or "not signed in" in combined.lower()
        connected = (result.returncode == 0) and not not_authed
        for raw_line in (result.stdout or "").splitlines():
            line = raw_line.strip()
            m_def = re.match(r"^Default model:\s*(\S+)", line, re.IGNORECASE)
            if m_def:
                default_model = m_def.group(1).strip()
                continue
            m_item = re.match(r"^[\*\-]\s+([A-Za-z0-9][A-Za-z0-9._-]+)", line)
            if m_item:
                raw_id = m_item.group(1).strip()
                pretty = raw_id.replace("-", " ").title()
                note = "xAI best" if raw_id == default_model else "xAI"
                models.append({
                    "id": f"grok:{raw_id}",
                    "provider": "grok",
                    "family": "grok",
                    "runs": raw_id,
                    "label": f"{pretty} ({note})",
                    "latest": True,
                    "via": "cli",
                })
    except (OSError, subprocess.SubprocessError):
        connected = False

    if connected and not models:
        models = [
            {"id": f"grok:{raw_id}", "provider": "grok", "family": "grok", "runs": raw_id, "label": label, "latest": True, "via": "cli"}
            for raw_id, label in DEFAULT_SUBSCRIPTION_MODELS
        ]

    status = {
        "installed": True,
        "connected": connected,
        "models": models,
        "default_model": default_model,
    }
    with _cache_lock:
        _status_cache[key] = (now, status)
    return dict(status)


async def stream_turn(
    *,
    model: str,
    prompt: str,
    instructions_markdown: str,
    mcp_servers: dict[str, Any],
    session_dir: Path,
    resume_id: Optional[str] = None,
    allowed_tools: Optional[list[str]] = None,
    reasoning_effort: Optional[str] = None,
) -> AsyncGenerator[dict[str, Any], None]:
    """Run one Grok Build CLI turn headlessly and yield normalized chat events."""
    binary = grok_binary()
    if not binary:
        raise GrokRunnerError("Grok CLI is not installed. Install Grok Build CLI and sign in with your SuperGrok account.")

    session_dir.mkdir(parents=True, exist_ok=True)
    (session_dir / "AGENTS.md").write_text(instructions_markdown, encoding="utf-8")
    (session_dir / ".mcp.json").write_text(json.dumps({"mcpServers": mcp_servers}, indent=1), encoding="utf-8")

    command = [
        binary,
        "-p",
        "--output-format", "streaming-messages-json",
        "--include-partial-messages",
        "--cwd", str(session_dir),
        "--model", model,
        "--tools", "",
        "--disable-web-search",
        "--no-subagents",
        "--no-plan",
        "--always-approve",
        "--permission-mode", "bypassPermissions",
    ]
    if allowed_tools:
        command += ["--allowedTools", ",".join(f"mcp__stanley__{name}" for name in allowed_tools)]
    if reasoning_effort in {"low", "medium", "high"}:
        command += ["--reasoning-effort", reasoning_effort]
    if resume_id:
        command += ["--resume", resume_id]

    child_env = {**os.environ}
    # Use subscription OAuth session rather than a metered API key when running via Grok CLI.
    child_env.pop("XAI_API_KEY", None)
    child_env.pop("GROK_CODE_XAI_API_KEY", None)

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

    tool_names_by_id: dict[str, str] = {}
    got_result = False
    streamed_text_this_turn = False
    last_step_context = 0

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
            process.stdin.write(prompt.encode("utf-8"))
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
                yield {"kind": "error", "message": "Grok stopped responding for over 11 minutes. Saved clips are unaffected; please retry."}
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

            kind = event.get("type")
            if kind == "system" and event.get("subtype") == "init":
                raw_session = str(event.get("session_id") or "")
                if raw_session:
                    yield {"kind": "session", "id": wrap_session_id(raw_session)}
            elif kind == "stream_event":
                inner = event.get("event") or {}
                if inner.get("type") == "content_block_delta":
                    delta = inner.get("delta") or {}
                    if delta.get("type") == "text_delta" and delta.get("text"):
                        streamed_text_this_turn = True
                        yield {"kind": "text", "delta": str(delta["text"])}
            elif kind == "assistant":
                message = event.get("message") or {}
                msg_usage = message.get("usage") if isinstance(message.get("usage"), dict) else None
                if msg_usage:
                    step_ctx = (
                        int(msg_usage.get("input_tokens") or msg_usage.get("prompt_tokens") or 0)
                        + int(msg_usage.get("cache_read_input_tokens") or 0)
                        + int(msg_usage.get("cache_creation_input_tokens") or 0)
                    )
                    if step_ctx > 0:
                        last_step_context = step_ctx
                for block in message.get("content") or []:
                    if not isinstance(block, dict):
                        continue
                    block_type = block.get("type")
                    if block_type == "text" and block.get("text"):
                        if not streamed_text_this_turn:
                            yield {"kind": "text", "delta": str(block["text"])}
                    elif block_type == "tool_use":
                        raw_name = str(block.get("name") or "")
                        name = raw_name.removeprefix("mcp__stanley__")
                        tool_id = str(block.get("id") or "")
                        tool_names_by_id[tool_id] = name
                        yield {"kind": "tool", "id": tool_id, "name": name, "input": block.get("input") or {}}
                streamed_text_this_turn = False
            elif kind == "user":
                message = event.get("message") or {}
                content = message.get("content")
                if not isinstance(content, list):
                    continue
                for block in content:
                    if not isinstance(block, dict) or block.get("type") != "tool_result":
                        continue
                    name = tool_names_by_id.pop(str(block.get("tool_use_id") or ""), None)
                    if name is None:
                        continue
                    error_text = None
                    if block.get("is_error"):
                        raw = block.get("content")
                        error_text = str(raw or "tool failed")[:600]
                    yield {"kind": "tool_done", "name": name, "error": error_text}
            elif kind == "result":
                got_result = True
                usage = event.get("usage") if isinstance(event.get("usage"), dict) else {}
                if usage:
                    raw_in = int(usage.get("input_tokens") or usage.get("prompt_tokens") or 0)
                    cr = int(usage.get("cache_read_input_tokens") or usage.get("cached_tokens") or 0)
                    cw = int(usage.get("cache_creation_input_tokens") or 0)
                    out = int(usage.get("output_tokens") or usage.get("completion_tokens") or 0)
                    # OpenAI-style prompt_tokens/cached_tokens includes cached inside prompt_tokens;
                    # Anthropic-style input_tokens + cache_read_input_tokens reports them separately.
                    uses_openai_cache = "cached_tokens" in usage and "cache_read_input_tokens" not in usage
                    fresh_in = max(0, raw_in - cr) if uses_openai_cache else raw_in
                    yield {
                        "kind": "usage",
                        "input_tokens": fresh_in,
                        "cache_read_tokens": cr,
                        "cache_write_tokens": cw,
                        "output_tokens": out,
                        "thinking_tokens": int(usage.get("reasoning_tokens") or 0),
                        "total_tokens": int(usage.get("total_tokens") or (fresh_in + cr + cw + out)),
                        "context_tokens": last_step_context or (fresh_in + cr + cw),
                    }
                if event.get("is_error"):
                    errors = event.get("errors")
                    if isinstance(errors, list) and errors:
                        detail = " ".join(str(e) for e in errors)
                    else:
                        detail = str(event.get("result") or event.get("subtype") or "Grok could not complete that turn.")
                    if "not signed in" in detail.lower() or "not authenticated" in detail.lower():
                        detail = "Grok is not signed in yet. Open Settings → AI & Shows and click Sign in under xAI Grok."
                    yield {"kind": "error", "message": detail}

        return_code = await process.wait()
        stderr_bytes = await stderr_task
        if return_code != 0 and not got_result:
            detail = stderr_bytes.decode("utf-8", errors="replace").strip()[-1200:]
            if "not signed in" in detail.lower() or "not authenticated" in detail.lower():
                detail = "Grok is not signed in yet. Open Settings → AI & Shows and click Sign in under xAI Grok."
            yield {"kind": "error", "message": detail or f"Grok exited with code {return_code}"}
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
