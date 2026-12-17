from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
from contextlib import aclosing
from pathlib import Path
from typing import Any, AsyncGenerator, Optional


class ClaudeRunnerError(RuntimeError):
    pass


def is_model_refusal(detail: str) -> bool:
    # A newer model than the installed Claude Code knows is refused before any work starts.
    return "does not support this model" in detail


def plain_error(detail: str) -> str:
    if is_model_refusal(detail):
        return (
            "This Claude model needs a newer Claude Code than the one on this computer. "
            "Open a terminal, run `npm install -g @anthropic-ai/claude-code@latest`, "
            "then send your message once more. The other models keep working meanwhile."
        )
    return detail

# The in-app editor must stay inside Clipzzz's bounded MCP tools, exactly like
# the Codex integration: no shell, filesystem, web, or delegation capability.
_DISALLOWED_BUILTINS = (
    "Bash,BashOutput,KillShell,Read,Write,Edit,MultiEdit,NotebookEdit,Glob,Grep,"
    "WebFetch,WebSearch,Task,TodoWrite,ExitPlanMode,EnterPlanMode,Skill"
)

_SESSION_PREFIX = "claude:"


def claude_binary() -> str:
    # Prefer native claude.exe over claude.cmd on Windows so process termination
    # kills Claude directly instead of only killing a cmd.exe wrapper.
    found = shutil.which("claude.exe") or shutil.which("claude.cmd") or shutil.which("claude")
    if found:
        return found
    # Claude Code's own installer puts it here; a running Clipzzz has not seen the new PATH yet.
    native = Path.home() / ".local" / "bin" / ("claude.exe" if os.name == "nt" else "claude")
    return str(native) if native.is_file() else ""


def claude_available() -> bool:
    return bool(claude_binary())


def wrap_session_id(raw: str) -> str:
    return f"{_SESSION_PREFIX}{raw}"


def unwrap_session_id(stored: Optional[str]) -> Optional[str]:
    if stored and str(stored).startswith(_SESSION_PREFIX):
        return str(stored)[len(_SESSION_PREFIX):]
    return None


def is_claude_session(stored: Optional[str]) -> bool:
    return bool(stored) and str(stored).startswith(_SESSION_PREFIX)


async def stream_turn(*, model: str, fallback_model: Optional[str] = None, **options: Any) -> AsyncGenerator[dict[str, Any], None]:
    """One turn on `model`. If this Claude Code is too old to know that model, the
    same turn runs on `fallback_model` (the CLI's own alias for the family) instead
    of failing, so a new Anthropic release never breaks the editor."""

    retry = False
    started = False
    # aclosing: stopping this stream early also stops the Claude process.
    async with aclosing(_stream_turn_once(model=model, **options)) as first:
        async for event in first:
            if retry:
                continue  # let the refused run finish and clean up before retrying
            if (event.get("kind") == "error" and event.get("model_refused") and not started
                    and fallback_model and fallback_model != model):
                retry = True
                continue
            started = started or event.get("kind") in {"text", "tool"}
            yield event
    if retry:
        async with aclosing(_stream_turn_once(model=str(fallback_model), **options)) as second:
            async for event in second:
                yield event


async def _stream_turn_once(
    *,
    model: str,
    prompt: str,
    instructions_markdown: str,
    mcp_servers: dict[str, Any],
    session_dir: Path,
    resume_id: Optional[str],
    allowed_tools: Optional[list[str]] = None,
    config_dir: Optional[str] = None,
    use_env_token: Optional[bool] = None,
    effort: Optional[str] = None,
) -> AsyncGenerator[dict[str, Any], None]:
    """Run one Claude Code turn headlessly and yield normalized chat events.

    Events mirror the Codex stream contract: {kind: session|text|tool|tool_done|error}.
    Instructions travel via a per-session CLAUDE.md (project memory) so their size
    is never limited by the Windows command-line length.
    """

    binary = claude_binary()
    if not binary:
        raise ClaudeRunnerError(
            "Claude Code is not installed. Install it from https://claude.com/claude-code and sign in once."
        )

    session_dir.mkdir(parents=True, exist_ok=True)
    (session_dir / "CLAUDE.md").write_text(instructions_markdown, encoding="utf-8")
    mcp_path = session_dir / "mcp.json"
    mcp_path.write_text(json.dumps({"mcpServers": mcp_servers}), encoding="utf-8")

    command = [
        binary,
        "-p",
        "--output-format", "stream-json",
        "--verbose",
        "--include-partial-messages",
        "--model", model,
        "--mcp-config", str(mcp_path),
        "--strict-mcp-config",
        # A bounded task names its exact tools; Studio chat passes STANLEY_TOOLS.
        "--allowedTools", ",".join(f"mcp__stanley__{name}" for name in allowed_tools) if allowed_tools else "mcp__stanley",
        "--disallowedTools", _DISALLOWED_BUILTINS,
    ]
    if effort in {"low", "medium", "high", "xhigh", "max"}:
        command += ["--effort", effort]
    if resume_id:
        command += ["--resume", resume_id]

    child_env = {
        **os.environ, "MCP_TOOL_TIMEOUT": "600000", "MCP_TIMEOUT": "60000",
        "MAX_MCP_OUTPUT_TOKENS": os.environ.get("MAX_MCP_OUTPUT_TOKENS", "60000"),
    }
    if config_dir:
        child_env["CLAUDE_CONFIG_DIR"] = str(config_dir)
    if use_env_token is False:
        child_env.pop("CLAUDE_CODE_OAUTH_TOKEN", None)
    spawn_kwargs: dict[str, Any] = {
        "cwd": str(session_dir),
        "env": child_env,
        "stdin": asyncio.subprocess.PIPE,
        "stdout": asyncio.subprocess.PIPE,
        "stderr": asyncio.subprocess.PIPE,
        # Tool results (episode libraries, transcripts) arrive as single JSON
        # lines that easily exceed asyncio's 64KB default readline limit.
        "limit": 64 * 1024 * 1024,
    }
    if os.name == "nt":
        spawn_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    process = await asyncio.create_subprocess_exec(*command, **spawn_kwargs)

    assert process.stdin and process.stdout and process.stderr
    tool_names_by_id: dict[str, str] = {}
    got_result = False
    streamed_text_this_turn = False
    refused = ""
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
                yield {"kind": "error", "message": "Claude stopped responding for over 11 minutes. Saved clips are unaffected; please retry."}
                got_result = True
                break
            if not line:
                break
            text = line.decode("utf-8", errors="replace").strip()
            if not text:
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
                        int(msg_usage.get("input_tokens") or 0)
                        + int(msg_usage.get("cache_read_input_tokens") or 0)
                        + int(msg_usage.get("cache_creation_input_tokens") or 0)
                    )
                    if step_ctx > 0:
                        last_step_context = step_ctx
                if event.get("is_api_error_message"):
                    refused = " ".join(
                        str(block.get("text") or "") for block in message.get("content") or [] if isinstance(block, dict)
                    ).strip() or refused
                    continue
                for block in message.get("content") or []:
                    block_type = block.get("type")
                    if block_type == "text" and block.get("text"):
                        if not streamed_text_this_turn:
                            yield {"kind": "text", "delta": str(block["text"])}
                    elif block_type == "tool_use":
                        raw_name = str(block.get("name") or "")
                        if not raw_name.startswith("mcp__stanley__"):
                            continue
                        name = raw_name.removeprefix("mcp__stanley__")
                        tool_id = str(block.get("id") or "")
                        tool_names_by_id[tool_id] = name
                        yield {
                            "kind": "tool",
                            "id": tool_id,
                            "name": name,
                            "input": block.get("input") or {},
                        }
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
                        if isinstance(raw, list):
                            error_text = " ".join(
                                str(item.get("text", "")) for item in raw if isinstance(item, dict)
                            ).strip() or "tool failed"
                        else:
                            error_text = str(raw or "tool failed")
                    yield {"kind": "tool_done", "name": name, "error": error_text}
            elif kind == "result":
                got_result = True
                usage = event.get("usage") if isinstance(event.get("usage"), dict) else {}
                if usage:
                    inp = int(usage.get("input_tokens") or 0)
                    cr = int(usage.get("cache_read_input_tokens") or 0)
                    cw = int(usage.get("cache_creation_input_tokens") or 0)
                    out = int(usage.get("output_tokens") or 0)
                    cost = event.get("total_cost_usd")
                    yield {
                        "kind": "usage",
                        "input_tokens": inp,
                        "cache_read_tokens": cr,
                        "cache_write_tokens": cw,
                        "output_tokens": out,
                        "thinking_tokens": 0,
                        "total_tokens": inp + cr + cw + out,
                        "context_tokens": last_step_context or (inp + cr + cw),
                        "reported_cost_usd": float(cost) if cost is not None else None,
                    }
                if event.get("is_error") or str(event.get("subtype") or "") not in ("success", ""):
                    detail = str(event.get("result") or event.get("subtype") or "unknown error")
                    yield {"kind": "error", "message": plain_error(detail), "model_refused": is_model_refusal(detail)}
                    refused = ""

        return_code = await process.wait()
        stderr_bytes = await stderr_task
        if refused:
            yield {"kind": "error", "message": plain_error(refused), "model_refused": is_model_refusal(refused)}
        if return_code != 0 and not got_result:
            detail = stderr_bytes.decode("utf-8", errors="replace").strip()[-1200:]
            if "authenticate" in detail.lower() or "oauth" in detail.lower():
                detail = (
                    "Claude Code needs to sign in again. Open a terminal, run `claude login`, "
                    "finish the browser sign-in, then send your message once more."
                )
            yield {"kind": "error", "message": detail or f"Claude exited with code {return_code}"}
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
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                        timeout=5,
                    )
                except Exception:
                    process.kill()
            else:
                process.kill()
            await process.wait()
