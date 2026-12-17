from __future__ import annotations

import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from fastapi.testclient import TestClient

from backend.app import mcp_server
from backend.app.config import AppConfig
from backend.app.main import create_app
from backend.app.services import claude_runner, model_catalog, openai_compat_runner
from backend.app.services.codex_agent import (
    CodexAgent,
    MOMENT_SELECTION_TOOLS,
    STANLEY_TOOLS,
)


def _config(tmp_path) -> AppConfig:
    return AppConfig(
        data_dir=tmp_path,
        database_path=tmp_path / "test.sqlite",
        cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "outputs",
        frontend_dist=tmp_path / "dist",
        allow_fixture_sidecars=True,
    )


class _MockOpenAIServer:
    """Minimal local OpenAI-compatible HTTP server for testing discovery & streaming tool calls."""

    def __init__(self, *, models: list[dict[str, Any]], turns: list[list[str]], fail_tools_once: bool = False) -> None:
        self.models = models
        self.turns = list(turns)
        self.fail_tools_once = fail_tools_once
        self.received_requests: list[dict[str, Any]] = []
        parent = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, _format: str, *_args: Any) -> None:
                pass

            def do_GET(self) -> None:  # noqa: N802
                if self.path.endswith("/v1/models"):
                    body = json.dumps({"data": parent.models}).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self.send_response(404)
                self.end_headers()

            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length") or "0")
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
                parent.received_requests.append(payload)
                if parent.fail_tools_once and payload.get("tools"):
                    parent.fail_tools_once = False
                    err = json.dumps({"error": {"message": "model does not support tool calling"}}).encode("utf-8")
                    self.send_response(400)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(err)))
                    self.end_headers()
                    self.wfile.write(err)
                    return
                chunks = parent.turns.pop(0) if parent.turns else []
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                for line in chunks:
                    self.wfile.write(f"data: {line}\n\n".encode("utf-8"))
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self._server.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}/v1"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def __enter__(self) -> "_MockOpenAIServer":
        self._thread.start()
        return self

    def __exit__(self, *_args: Any) -> None:
        self._server.shutdown()
        self._server.server_close()


def test_local_model_discovery_filters_embeddings_and_registers_in_catalog(monkeypatch):
    openai_compat_runner.clear_discovery_cache()
    models = [
        {"id": "qwen3:14b"},
        {"id": "nomic-embed-text"},
        {"id": "llama-3.3-70b-instruct"},
        {"id": "bge-large-en"},
    ]
    with _MockOpenAIServer(models=models, turns=[]) as srv:
        monkeypatch.setenv("STANLEY_LOCAL_LLM_URL", srv.base_url)
        monkeypatch.setenv("STANLEY_OLLAMA_URL", "http://127.0.0.1:1")
        monkeypatch.setenv("STANLEY_LMSTUDIO_URL", "http://127.0.0.1:1")
        discovered = openai_compat_runner.discover_local_models(force=True)

    ids = [m["id"] for m in discovered]
    assert ids == ["local:custom:qwen3:14b", "local:custom:llama-3.3-70b-instruct"]

    cat = model_catalog.ModelCatalog()
    assert cat.is_supported("local:custom:qwen3:14b")
    assert cat.upgrade("local:custom:qwen3:14b") == "local:custom:qwen3:14b"
    assert cat.resolve("local:custom:qwen3:14b") == "qwen3:14b"
    assert cat.display_name("local:custom:qwen3:14b") == "Local qwen3:14b"
    choices = cat.choices(claude=False, codex=False, local_models=discovered)
    assert [c["id"] for c in choices] == ids
    assert all(c["provider"] == "local" for c in choices)


def test_local_turn_streams_tool_calls_with_json_repair_and_compact_prompt(tmp_path, monkeypatch):
    openai_compat_runner.clear_discovery_cache()
    tool_calls_turn = [
        json.dumps({"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "call_1", "function": {"name": "get_candidate", "arguments": '{"candidate_id": "clip-42",}'}}]}}]}),
    ]
    final_turn = [
        json.dumps({"choices": [{"delta": {"content": "Checked clip-42 "}}]}),
        json.dumps({"choices": [{"delta": {"content": "and it is ready."}}]}),
    ]
    captured_tool_args: list[dict[str, Any]] = []

    def fake_get_candidate(**kwargs: Any) -> dict[str, Any]:
        captured_tool_args.append(kwargs)
        return {"id": kwargs["candidate_id"], "revision": 3, "timeline": {"captions": {}}}

    monkeypatch.setitem(openai_compat_runner._TOOL_HANDLERS, "get_candidate", fake_get_candidate)

    with _MockOpenAIServer(models=[{"id": "qwen3:14b"}], turns=[tool_calls_turn, final_turn]) as srv:
        monkeypatch.setenv("STANLEY_LOCAL_LLM_URL", srv.base_url)
        with TestClient(create_app(_config(tmp_path))) as client:
            agent = CodexAgent(client.app.state.config, client.app.state.operations)

            async def run():
                return [
                    json.loads(chunk.removeprefix("data: ").strip())
                    async for chunk in agent.chat_stream(
                        profile_id="profile-stories",
                        template_id="template-stories-gold-fade",
                        message="Inspect clip-42 please",
                        api_root="http://127.0.0.1:9999/api",
                        model="local:custom:qwen3:14b",
                    )
                ]

            events = asyncio.run(run())

    assert events[0]["type"] == "session"
    assert events[0]["engine"] == "local"
    assert events[0]["runs"] == "qwen3:14b"
    assert any(e["type"] == "tool" and e["name"] == "get_candidate" for e in events)
    assert any(e["type"] == "tool_done" and e["name"] == "get_candidate" and e["error"] is None for e in events)
    text_out = "".join(e["delta"] for e in events if e["type"] == "text")
    assert text_out == "Checked clip-42 and it is ready."
    assert captured_tool_args == [{"candidate_id": "clip-42", "include_caption_words": False}]
    # Verify compact local prompt is dramatically smaller than the cloud skill prompt
    system_prompt = srv.received_requests[0]["messages"][0]["content"]
    assert len(system_prompt) < 4000
    assert "template-stories-gold-fade" in system_prompt


def test_local_turn_falls_back_cleanly_when_model_rejects_tools(tmp_path, monkeypatch):
    final_turn = [
        json.dumps({"choices": [{"delta": {"content": "Plain reply without tools."}}]}),
    ]
    with _MockOpenAIServer(models=[{"id": "tiny-chat"}], turns=[final_turn], fail_tools_once=True) as srv:
        monkeypatch.setenv("STANLEY_LOCAL_LLM_URL", srv.base_url)

        async def run():
            return [
                ev
                async for ev in openai_compat_runner.stream_turn(
                    model_id="local:custom:tiny-chat",
                    system_prompt="You are helpful.",
                    history_messages=[],
                    prompt="Hello",
                    api_root="http://127.0.0.1:9999/api",
                )
            ]

        events = asyncio.run(run())

    assert "".join(e["delta"] for e in events if e["kind"] == "text") == "Plain reply without tools."
    assert len(srv.received_requests) == 2
    assert "tools" in srv.received_requests[0]
    assert "tools" not in srv.received_requests[1]


def test_claude_turn_passes_bounded_allowed_tools_and_skips_skill_on_moment_selection(tmp_path, monkeypatch):
    captured: list[dict[str, Any]] = []

    async def fake_stream_turn(**kwargs: Any):
        captured.append(kwargs)
        yield {"kind": "session", "id": "claude:test-1"}
        yield {"kind": "text", "delta": "Picked moments."}

    monkeypatch.setattr(claude_runner, "stream_turn", fake_stream_turn)
    with TestClient(create_app(_config(tmp_path))) as client:
        agent = CodexAgent(client.app.state.config, client.app.state.operations)

        async def run(moment_only: bool):
            return [
                chunk
                async for chunk in agent.chat_stream(
                    profile_id="profile-stories",
                    template_id="template-stories-gold-fade",
                    message="Find moments",
                    api_root="http://127.0.0.1:9999/api",
                    model="claude-sonnet",
                    moment_selection_only=moment_only,
                )
            ]

        asyncio.run(run(True))
        asyncio.run(run(False))

    assert captured[0]["allowed_tools"] == MOMENT_SELECTION_TOOLS
    assert "## Clipzzz clip-editor skill" not in captured[0]["instructions_markdown"]
    assert captured[1]["allowed_tools"] == STANLEY_TOOLS
    assert "## Clipzzz clip-editor skill" in captured[1]["instructions_markdown"]


def test_mcp_search_transcript_and_get_transcript_budget_truncation(monkeypatch):
    fake_segments = [
        {
            "start": float(i * 5),
            "end": float((i + 1) * 5),
            "speaker": f"SPEAKER_0{i % 2}",
            "text": f"Segment {i} talking about " + ("dragons " if i == 4 else "comedy ") + ("x" * 240),
        }
        for i in range(10)
    ]

    def fake_request(method: str, path: str, payload=None, *, timeout=60):
        assert method == "GET"
        if "/signals" in path:
            return {}
        return {
            "id": "src-1",
            "filename": "ep1.mp4",
            "duration": 50.0,
            "transcript": {"segments": fake_segments},
        }

    monkeypatch.setattr(mcp_server, "_request", fake_request)

    # Budget truncation should NOT skip ahead past included segments.
    page = mcp_server.get_transcript("src-1", start_s=0.0, end_s=50.0, max_chars=1000)
    assert page["has_more"] is True
    assert page["segment_count"] < 10
    assert page["next_start_s"] is not None
    assert page["next_start_s"] < 50.0
    assert page["window_end_s"] == page["next_start_s"]
    assert page["next_start_s"] == round(page["segment_count"] * 5.0, 2)

    # Keyword search finds the exact dragon segment with surrounding context.
    found = mcp_server.search_transcript("src-1", "dragons", context_s=6.0)
    assert found["match_count"] == 1
    assert "dragons" in found["matches"][0]["match_text"]
    assert "Segment 3" in found["matches"][0]["context"]
    assert found["matches"][0]["start_s"] <= 20.0 <= found["matches"][0]["end_s"]


def test_mcp_get_candidate_strips_both_words_and_script_words_when_requested(monkeypatch):
    def fake_request(method: str, path: str, payload=None, *, timeout=60):
        return {
            "id": "cand-1",
            "timeline": {
                "captions": {
                    "words": [{"text": "hi", "start": 0, "end": 1}],
                    "scriptWords": [{"text": "hi", "start": 0, "end": 1}],
                }
            },
        }

    monkeypatch.setattr(mcp_server, "_request", fake_request)
    slim = mcp_server.get_candidate("cand-1", include_caption_words=False)
    assert "words" not in slim["timeline"]["captions"]
    assert "scriptWords" not in slim["timeline"]["captions"]
    assert slim["summary"]["caption_word_count"] == 1
    assert "not included" in slim["caption_words"]


def test_local_llm_settings_http_endpoints_persist_and_test(tmp_path, monkeypatch):
    openai_compat_runner.clear_discovery_cache()
    monkeypatch.setenv("STANLEY_OLLAMA_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("STANLEY_LMSTUDIO_URL", "http://127.0.0.1:1")
    monkeypatch.delenv("STANLEY_LOCAL_LLM_URL", raising=False)
    monkeypatch.delenv("STANLEY_LOCAL_LLM_API_KEY", raising=False)

    with _MockOpenAIServer(models=[{"id": "qwen3:14b"}, {"id": "nomic-embed-text"}], turns=[]) as srv:
        with TestClient(create_app(_config(tmp_path))) as client:
            # Invalid scheme rejected cleanly
            bad = client.put("/api/agent/local-llm", json={"custom_url": "ftp://example.com"})
            assert bad.status_code == 400

            # Active test before saving
            tested = client.post("/api/agent/local-llm/test", json={"url": srv.base_url})
            assert tested.status_code == 200
            assert tested.json()["ok"] is True
            assert [m["runs"] for m in tested.json()["models"]] == ["qwen3:14b"]

            # Save endpoint + secret key; response must NEVER echo the raw key
            saved = client.put("/api/agent/local-llm", json={"custom_url": srv.base_url, "api_key": "secret-token-123"})
            assert saved.status_code == 200
            body = saved.json()
            assert body["custom_url"] == srv.base_url
            assert body["has_api_key"] is True
            assert "secret-token-123" not in json.dumps(body)
            assert any(m["id"] == "local:custom:qwen3:14b" for m in body["models"])

            # /api/agent/models now exposes the saved local model
            models_resp = client.get("/api/agent/models?refresh=1")
            assert models_resp.status_code == 200
            assert any(m["id"] == "local:custom:qwen3:14b" for m in models_resp.json()["models"])

            # Clearing the endpoint clears both URL and stored key
            cleared = client.put("/api/agent/local-llm", json={"custom_url": ""})
            assert cleared.status_code == 200
            assert cleared.json()["custom_url"] == ""
            assert cleared.json()["has_api_key"] is False
