from __future__ import annotations

import asyncio
import base64
import json
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from backend.app.config import AppConfig
from backend.app.main import create_app
from backend.app.services import claude_runner, frontier_accounts, model_catalog
from backend.app.services.codex_agent import CodexAgent
from backend.tests.test_openai_compat_runner import _MockOpenAIServer


def _config(tmp_path: Path) -> AppConfig:
    return AppConfig(
        data_dir=tmp_path,
        database_path=tmp_path / "test.sqlite",
        cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "outputs",
        frontend_dist=tmp_path / "dist",
        allow_fixture_sidecars=True,
    )


def _fake_jwt(claims: dict[str, Any]) -> str:
    header = base64.urlsafe_b64encode(b'{"alg":"none"}').decode().rstrip("=")
    payload = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    return f"{header}.{payload}.sig"


def test_discovers_and_switches_multiple_codex_and_claude_accounts(tmp_path: Path, monkeypatch):
    frontier_accounts.clear_caches()
    fake_home = tmp_path / "home"
    (fake_home / ".codex").mkdir(parents=True)
    (fake_home / ".codex" / "auth.json").write_text(
        json.dumps({
            "auth_mode": "chatgpt",
            "tokens": {"id_token": _fake_jwt({"email": "one@example.com", "https://api.openai.com/auth": {"chatgpt_plan_type": "plus"}})},
        }),
        encoding="utf-8",
    )
    (fake_home / "CodexAccountExample" / "codex-home").mkdir(parents=True)
    (fake_home / "CodexAccountExample" / "codex-home" / "auth.json").write_text(
        json.dumps({
            "auth_mode": "chatgpt",
            "tokens": {"id_token": _fake_jwt({"email": "two@example.com", "https://api.openai.com/auth": {"chatgpt_plan_type": "pro"}})},
        }),
        encoding="utf-8",
    )

    (fake_home / ".claude").mkdir(parents=True)
    (fake_home / ".claude.json").write_text(
        json.dumps({"oauthAccount": {"emailAddress": "claude1@example.com", "displayName": "Primary"}}),
        encoding="utf-8",
    )
    (fake_home / ".claude-account2").mkdir(parents=True)
    (fake_home / ".claude-account2" / ".claude.json").write_text(
        json.dumps({"oauthAccount": {"emailAddress": "claude2@example.com", "displayName": "Secondary"}}),
        encoding="utf-8",
    )

    with TestClient(create_app(_config(tmp_path))) as client:
        db = client.app.state.operations.db
        cfg = client.app.state.config

        codex_list = frontier_accounts.list_codex_accounts(db, cfg, home_dir=fake_home)
        assert [a["email"] for a in codex_list] == ["one@example.com", "two@example.com"]
        assert codex_list[0]["active"] is True
        assert frontier_accounts.codex_env_for_active_account(db, cfg, home_dir=fake_home) is None

        # Switch to Codex Account 2 -> sets CODEX_HOME to that exact directory
        frontier_accounts.select_codex_account(db, cfg, codex_list[1]["id"], home_dir=fake_home)
        codex_env = frontier_accounts.codex_env_for_active_account(db, cfg, home_dir=fake_home)
        assert codex_env is not None
        assert codex_env["CODEX_HOME"] == str(fake_home / "CodexAccountExample" / "codex-home")

        # Claude accounts discovered with both emails; switching to Account 2 passes its config_dir & disables .env override
        claude_list = frontier_accounts.list_claude_accounts(db, cfg, home_dir=fake_home, probe_cli=False)
        emails = [a["email"] for a in claude_list if a["email"]]
        assert "claude1@example.com" in emails
        assert "claude2@example.com" in emails
        acc2 = next(a for a in claude_list if a["email"] == "claude2@example.com")
        frontier_accounts.select_claude_account(db, cfg, acc2["id"], home_dir=fake_home)
        opts = frontier_accounts.claude_runner_account_options(db, cfg, home_dir=fake_home)
        assert opts["config_dir"] == str(fake_home / ".claude-account2")
        assert opts["use_env_token"] is False

        # Adding a managed Claude account creates an isolated directory and activates it
        created = frontier_accounts.add_claude_account(db, cfg, "Studio Backup", home_dir=fake_home)
        assert created["label"] == "Studio Backup"
        assert Path(created["config_dir"]).is_dir()
        assert created["active"] is True


def test_gemini_and_grok_api_key_routes_and_streaming_chat(tmp_path: Path, monkeypatch):
    frontier_accounts.clear_caches()
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.delenv("XAI_API_KEY", raising=False)
    monkeypatch.delenv("GROK_API_KEY", raising=False)

    turns = [
        [json.dumps({"choices": [{"delta": {"content": "Hello from frontier model."}}]})],
    ]
    with _MockOpenAIServer(
        models=[{"id": "models/gemini-2.5-pro"}, {"id": "models/gemini-2.5-flash"}, {"id": "grok-4"}, {"id": "grok-3"}],
        turns=turns,
    ) as srv:
        monkeypatch.setattr(frontier_accounts, "GEMINI_BASE_URL", srv.base_url)
        monkeypatch.setattr(frontier_accounts, "GROK_BASE_URL", srv.base_url)

        with TestClient(create_app(_config(tmp_path))) as client:
            # Save Gemini key -> never echoed back raw, models offered in /api/agent/models
            res = client.put("/api/agent/frontier/api-key", json={"provider": "gemini", "api_key": "AIza-secret-test"})
            assert res.status_code == 200
            body = res.json()
            assert body["has_api_key"] is True
            assert body["verified"] is True
            assert "AIza-secret-test" not in json.dumps(body)
            assert any(m["id"] == "gemini:gemini-2.5-pro" for m in body["models"])

            # Save Grok key
            res_g = client.put("/api/agent/frontier/api-key", json={"provider": "grok", "api_key": "xai-secret-test"})
            assert res_g.status_code == 200
            assert res_g.json()["verified"] is True
            assert any(m["id"] == "grok:grok-4" for m in res_g.json()["models"])

            # /api/agent/models exposes both Gemini and Grok
            listed = client.get("/api/agent/models?refresh=1").json()["models"]
            ids = {m["id"] for m in listed}
            assert "gemini:gemini-2.5-pro" in ids
            assert "grok:grok-4" in ids

            # Catalog support & display names
            cat = model_catalog.catalog()
            assert cat.is_supported("gemini:gemini-2.5-pro")
            assert cat.is_supported("grok:grok-4")
            assert cat.resolve("gemini:gemini-2.5-pro") == "gemini-2.5-pro"
            assert cat.resolve("grok:grok-4") == "grok-4"

            # Stream a real turn through CodexAgent on Grok
            agent = CodexAgent(client.app.state.config, client.app.state.operations)

            async def run():
                return [
                    json.loads(chunk.removeprefix("data: ").strip())
                    async for chunk in agent.chat_stream(
                        profile_id="profile-stories",
                        template_id="template-stories-gold-fade",
                        message="Quick test",
                        api_root="http://127.0.0.1:9999/api",
                        model="grok:grok-4",
                    )
                ]

            events = asyncio.run(run())
            assert events[0]["engine"] == "grok"
            assert events[0]["runs"] == "grok-4"
            assert "".join(e["delta"] for e in events if e["type"] == "text") == "Hello from frontier model."


def test_claude_turn_passes_selected_account_config_dir(tmp_path: Path, monkeypatch):
    frontier_accounts.clear_caches()
    captured: list[dict[str, Any]] = []

    async def fake_stream_turn(**kwargs: Any):
        captured.append(kwargs)
        yield {"kind": "session", "id": "claude:acc-test"}
        yield {"kind": "text", "delta": "Switched account ok."}

    monkeypatch.setattr(claude_runner, "stream_turn", fake_stream_turn)
    with TestClient(create_app(_config(tmp_path))) as client:
        db = client.app.state.operations.db
        cfg = client.app.state.config
        created = frontier_accounts.add_claude_account(db, cfg, "Second Claude")
        agent = CodexAgent(cfg, client.app.state.operations)

        async def run():
            return [
                chunk
                async for chunk in agent.chat_stream(
                    profile_id="profile-stories",
                    template_id="template-stories-gold-fade",
                    message="Hi",
                    api_root="http://127.0.0.1:9999/api",
                    model="claude-sonnet",
                )
            ]

        asyncio.run(run())

    assert captured[0]["config_dir"] == created["config_dir"]
    assert captured[0]["use_env_token"] is False


def test_portrait_framing_uses_selected_claude_account(tmp_path: Path, monkeypatch):
    frontier_accounts.clear_caches()
    captured: list[dict[str, Any]] = []

    async def fake_stream_turn(**kwargs: Any):
        captured.append(kwargs)
        yield {"kind": "text", "delta": "Framing complete."}

    monkeypatch.setattr(claude_runner, "stream_turn", fake_stream_turn)
    with TestClient(create_app(_config(tmp_path))) as client:
        ops = client.app.state.operations
        created = frontier_accounts.add_claude_account(ops.db, client.app.state.config, "Framing Claude")
        ops.db.execute(
            "INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height) "
            "VALUES ('src-pj','C:/ep.mp4','ep.mp4','.mp4',10,'pj-sha',60000,1920,1080)"
        )
        ops.db.execute(
            "INSERT INTO transcripts(id,source_id,engine,model,language,text) "
            "VALUES ('tr-pj','src-pj','local','test','en','Test line.')"
        )
        ops.db.execute(
            "INSERT INTO transcript_words(id,transcript_id,ordinal,start_ms,end_ms,text,normalized_text,confidence) "
            "VALUES ('w-pj','tr-pj',0,0,1000,'Test','test',0.95)"
        )
        candidate = ops.candidate_service.create_from_transcript_range("src-pj", "profile-stories", 0, 10000)
        ops.db.execute(
            "INSERT INTO portrait_jobs(id,candidate_id,kind,status,stage,payload_json) VALUES (?,?,?,?,?,?)",
            ("pj-test", candidate["id"], "direct", "running", "starting", json.dumps({"api_root": "http://127.0.0.1:9999/api", "token": "tok"})),
        )
        asyncio.run(ops.portrait._direct_claude(
            "pj-test",
            {"api_root": "http://127.0.0.1:9999/api", "token": "tok"},
            "claude-opus",
            "Claude Opus",
            "Frame carefully",
            "Review scene 1",
        ))

    assert captured[0]["config_dir"] == created["config_dir"]
    assert captured[0]["use_env_token"] is False


def test_grok_and_gemini_cli_runners_stream_subscription_turns(tmp_path: Path, monkeypatch):
    from backend.app.services import gemini_runner, grok_runner

    frontier_accounts.clear_caches()
    grok_calls: list[dict[str, Any]] = []
    gemini_calls: list[dict[str, Any]] = []

    async def fake_grok_stream(**kwargs: Any):
        grok_calls.append(kwargs)
        yield {"kind": "session", "id": "grok:sess-1"}
        yield {"kind": "text", "delta": "Grok sub reply."}

    async def fake_gemini_stream(**kwargs: Any):
        gemini_calls.append(kwargs)
        yield {"kind": "session", "id": "gemini:sess-2"}
        yield {"kind": "text", "delta": "Gemini sub reply."}

    monkeypatch.setattr(grok_runner, "grok_available", lambda: True)
    monkeypatch.setattr(grok_runner, "grok_cli_status", lambda **_kw: {"installed": True, "connected": True, "models": [], "default_model": "grok-4.6"})
    monkeypatch.setattr(grok_runner, "stream_turn", fake_grok_stream)
    monkeypatch.setattr(gemini_runner, "gemini_available", lambda: True)
    monkeypatch.setattr(gemini_runner, "stream_turn", fake_gemini_stream)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.delenv("XAI_API_KEY", raising=False)
    monkeypatch.delenv("GROK_API_KEY", raising=False)

    with TestClient(create_app(_config(tmp_path))) as client:
        agent = CodexAgent(client.app.state.config, client.app.state.operations)

        async def run_model(model_id: str):
            return [
                json.loads(chunk.removeprefix("data: ").strip())
                async for chunk in agent.chat_stream(
                    profile_id="profile-stories",
                    template_id="template-stories-gold-fade",
                    message="Find a great clip",
                    api_root="http://127.0.0.1:9999/api",
                    model=model_id,
                )
            ]

        grok_events = asyncio.run(run_model("grok:grok-4.6"))
        gemini_events = asyncio.run(run_model("gemini:gemini-2.5-pro"))

    assert grok_events[0]["engine"] == "grok"
    assert "".join(e["delta"] for e in grok_events if e["type"] == "text") == "Grok sub reply."
    assert grok_calls[0]["model"] == "grok-4.6"

    assert gemini_events[0]["engine"] == "gemini"
    assert "".join(e["delta"] for e in gemini_events if e["type"] == "text") == "Gemini sub reply."
    assert gemini_calls[0]["model"] == "gemini-2.5-pro"


def test_antigravity_gemini_model_parsing_and_effort_mapping():
    from backend.app.services import gemini_runner

    sample_stdout = "\n".join([
        "Fetching available models...",
        "gemini-4-neon-high\tGemini 4 Neon (High)",
        "gemini-4-neon-xhigh\tGemini 4 Neon (XHigh)",
        "gemini-4-neon-medium\tGemini 4 Neon (Medium)",
        "gemini-4-neon-low\tGemini 4 Neon (Low)",
        "gemini-3.8-flash-high\tGemini 3.8 Flash (High)",
        "gemini-3.8-flash-medium\tGemini 3.8 Flash (Medium)",
        "gemini-pro-orchestrator-neon\tOrchestrator (Neon)",
        "claude-opus-5-5-high\tClaude Opus 5.5 (High)",
    ])
    models, slugs = gemini_runner.parse_agy_models(sample_stdout)
    ids = [m["id"] for m in models]
    assert "gemini:gemini-4-neon-high" in ids
    assert "gemini:gemini-3.8-flash-medium" in ids
    assert "gemini:gemini-pro-orchestrator-neon" in ids
    assert not any("claude" in mid for mid in ids)
    assert all(m["via"] == "antigravity" for m in models)

    # Effort resolution uses verified slugs and never invents an unknown slug.
    gemini_runner._available_slugs.clear()
    gemini_runner._available_slugs.update(slugs)
    try:
        assert gemini_runner.resolve_model_for_effort("gemini-4-neon-high", "max") == "gemini-4-neon-xhigh"
        assert gemini_runner.resolve_model_for_effort("gemini-4-neon-high", "normal") == "gemini-4-neon-medium"
        assert gemini_runner.resolve_model_for_effort("gemini-3.8-flash-medium", "max") == "gemini-3.8-flash-high"
        assert gemini_runner.resolve_model_for_effort("gemini-pro-orchestrator-neon", "max") == "gemini-pro-orchestrator-neon"
    finally:
        gemini_runner.clear_status_cache()


def test_antigravity_stream_turn_parses_ndjson_and_mcp_tools(tmp_path: Path, monkeypatch):
    from backend.app.services import gemini_runner

    class _FakeStdin:
        def __init__(self) -> None:
            self.written = bytearray()
            self.closed = False

        def write(self, data: bytes) -> None:
            self.written.extend(data)

        async def drain(self) -> None:
            return None

        def close(self) -> None:
            self.closed = True

    class _FakeStdout:
        def __init__(self, lines: list[bytes]) -> None:
            self._lines = list(lines)

        async def readline(self) -> bytes:
            return self._lines.pop(0) if self._lines else b""

    class _FakeStderr:
        async def read(self, _n: int = -1) -> bytes:
            return b""

    class _FakeProc:
        def __init__(self, lines: list[bytes]) -> None:
            self.stdin = _FakeStdin()
            self.stdout = _FakeStdout(lines)
            self.stderr = _FakeStderr()
            self.returncode: int | None = 0
            self.pid = 99999

        async def wait(self) -> int:
            return 0

    ndjson = [
        (json.dumps({"event": "init", "conversation_id": "conv-agy-1"}) + "\n").encode(),
        (json.dumps({
            "event": "step_update",
            "step_update": {
                "step_index": 2,
                "state": "ACTIVE",
                "step_type": "tool",
                "tool_name": "call_mcp_tool",
                "tool_info": {"name": "call_mcp_tool", "parameters": {"ServerName": "stanley", "ToolName": "list_sources", "Arguments": {}}},
            },
        }) + "\n").encode(),
        (json.dumps({
            "event": "step_update",
            "step_update": {
                "step_index": 2,
                "state": "DONE",
                "step_type": "tool",
                "tool_name": "call_mcp_tool",
                "tool_info": {"name": "call_mcp_tool", "parameters": {"ServerName": "stanley", "ToolName": "list_sources", "Arguments": {}}},
            },
        }) + "\n").encode(),
        (json.dumps({
            "event": "step_update",
            "step_update": {
                "step_index": 3,
                "state": "ACTIVE",
                "step_type": "agent_response",
                "text_delta": "Found 3 sources.",
            },
        }) + "\n").encode(),
        (json.dumps({
            "event": "result",
            "result": {"conversation_id": "conv-agy-1", "status": "SUCCESS", "response": "Found 3 sources."},
        }) + "\n").encode(),
    ]
    proc = _FakeProc(ndjson)
    spawned: dict[str, Any] = {}

    async def fake_exec(*cmd: str, **kwargs: Any):
        spawned["cmd"] = list(cmd)
        spawned["kwargs"] = kwargs
        return proc

    monkeypatch.setattr(gemini_runner, "agy_binary", lambda: "C:/fake/agy.exe")
    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)

    session_dir = tmp_path / "agy-session"
    events: list[dict[str, Any]] = []

    async def run():
        async for ev in gemini_runner.stream_turn(
            model="gemini-4-neon-high",
            prompt="List my sources",
            instructions_markdown="Use only stanley tools.",
            mcp_servers={"stanley": {"command": "python", "args": ["-m", "backend.app.mcp_server"]}},
            session_dir=session_dir,
            allowed_tools=["list_sources"],
        ):
            events.append(ev)

    asyncio.run(run())

    assert "--input-format" in spawned["cmd"]
    assert "stream-json" in spawned["cmd"]
    assert (session_dir / "GEMINI.md").is_file()
    mcp_cfg = json.loads((session_dir / ".agents" / "mcp_config.json").read_text(encoding="utf-8"))
    assert mcp_cfg["mcpServers"]["stanley"]["enabledTools"] == ["list_sources"]
    assert mcp_cfg["mcpServers"]["stanley"]["tools"]["list_sources"] == {"eager": True}
    settings_cfg = json.loads((session_dir / ".agents" / "clipzzz_session_settings.json").read_text(encoding="utf-8"))
    assert settings_cfg["permissions"]["allow"] == ["mcp(stanley/*)"]
    sent_payload = json.loads(proc.stdin.written.decode("utf-8").strip())
    assert sent_payload == {"event": "user", "message": {"content": "List my sources"}}

    assert {"kind": "session", "id": "agy:conv-agy-1"} in events
    assert any(e["kind"] == "tool" and e["name"] == "list_sources" for e in events)
    assert any(e["kind"] == "tool_done" and e["name"] == "list_sources" and e["error"] is None for e in events)
    assert "".join(e["delta"] for e in events if e["kind"] == "text") == "Found 3 sources."
