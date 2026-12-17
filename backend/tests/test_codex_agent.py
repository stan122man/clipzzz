from __future__ import annotations

import json
import asyncio
from types import SimpleNamespace

import pytest

from fastapi.testclient import TestClient

from backend.app.config import AppConfig
from backend.app.main import create_app
from backend.app.services.codex_agent import CodexAgent, MOMENT_SELECTION_TOOLS, STANLEY_TOOLS, ASTRA_VISUAL_DEFAULT_INSTRUCTIONS, INTERACTIVE_EDITING_INSTRUCTIONS


def _config(tmp_path) -> AppConfig:
    return AppConfig(
        data_dir=tmp_path,
        database_path=tmp_path / "test.sqlite",
        cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "outputs",
        frontend_dist=tmp_path / "dist",
        allow_fixture_sidecars=True,
    )


@pytest.mark.parametrize("outcome", ["timeout", "closed", "signed_out", "connected"])
def test_status_distinguishes_rpc_failure_from_signed_out(tmp_path, monkeypatch, outcome):
    import openai_codex
    from openai_codex.errors import InternalRpcError, TransportClosedError
    from backend.app.services import claude_runner

    class FakeCodex:
        def __init__(self, _config): pass
        def __enter__(self): return self
        def __exit__(self, *_): pass
        def account(self):
            if outcome == "timeout": raise InternalRpcError(-32603, "workspace routing discovery timed out")
            if outcome == "closed": raise TransportClosedError("closed")
            return SimpleNamespace(account=object() if outcome == "connected" else None)

    monkeypatch.setattr(openai_codex, "Codex", FakeCodex)
    monkeypatch.setattr(claude_runner, "claude_available", lambda: False)
    with TestClient(create_app(_config(tmp_path))) as client:
        response = client.get('/api/agent/codex/status')
    assert response.status_code == 200
    value = response.json()
    if outcome in ("timeout", "closed"):
        assert value['auth_state'] == 'unavailable'
        assert value['codex_configured'] is None
        assert 'retry automatically' in value['hint']
    else:
        assert value['auth_state'] == outcome
        assert value['codex_configured'] == (outcome == 'connected')


@pytest.mark.parametrize("editor_context", [None, {"candidate_id": "clip-open", "expected_revision": 7, "source_time": 45.2, "clip_time": 3.1, "selected_scene_ids": ["scene-two"]}])
@pytest.mark.parametrize("resume", [False, True])
@pytest.mark.parametrize("model", ["gpt-6-astra", "gpt-5.6-sol"])
@pytest.mark.parametrize("moment_selection_only", [False, True])
def test_chat_model_and_visual_policy_reach_sdk_on_start_and_resume(tmp_path, monkeypatch, resume, model, moment_selection_only, editor_context):
    import openai_codex
    captured = {}

    class FakeTurn:
        async def stream(self):
            yield SimpleNamespace(method="item/agentMessage/delta", payload=SimpleNamespace(delta="Ready to clip."))

    class FakeThread:
        id = "astra-sdk-session"

        async def turn(self, _input, **kwargs):
            captured["turn"] = kwargs
            captured["turn_input"] = _input
            return FakeTurn()

    class FakeCodex:
        def __init__(self, config):
            captured["runtime"] = config.codex_bin
        async def __aenter__(self): return self
        async def __aexit__(self, *_): pass
        async def thread_start(self, **kwargs):
            captured["start"] = kwargs
            return FakeThread()
        async def thread_resume(self, session_id, **kwargs):
            captured["resume"] = {"session_id": session_id, **kwargs}
            return FakeThread()

    monkeypatch.setattr(openai_codex, "AsyncCodex", FakeCodex)
    monkeypatch.setattr(CodexAgent, "_codex_binary", staticmethod(lambda: "C:/Codex/codex.cmd"))
    with TestClient(create_app(_config(tmp_path))) as client:
        ops = client.app.state.operations
        agent = CodexAgent(client.app.state.config, ops)
        session_id = None
        if resume:
            session_id = agent._ensure_session(None, "profile-stories", "template-stories-gold-fade", "gpt-5.6-sol", "Earlier edit")
            ops.db.execute("UPDATE agent_chat_sessions SET sdk_session_id=? WHERE id=?", ("old-sdk-session", session_id))

        async def run():
            return [event async for event in agent.chat_stream(
                profile_id="profile-stories", template_id="template-stories-gold-fade", message="Make five clips",
                api_root="http://127.0.0.1:9999/api", session_id=session_id, model=model, thinking="hard",
                moment_selection_only=moment_selection_only, editor_context=editor_context,
            )]

        events = [json.loads(event.removeprefix("data: ").strip()) for event in asyncio.run(run())]
        # The chat keeps the model family; the SDK runs that family's newest model.
        family, runs = {"gpt-6-astra": ("gpt-astra", "gpt-6-astra"), "gpt-5.6-sol": ("gpt-sol", "gpt-6.1-sol")}[model]
        assert events[0]["model"] == family and events[0]["runs"] == runs
        assert not any(event["type"] == "error" for event in events)
        kwargs = captured["resume" if resume else "start"]
        assert kwargs["model"] == runs
        instructions = kwargs["developer_instructions"]
        # Volatile open-editor state rides in the user turn input so developer_instructions stays cache-stable.
        assert "CURRENT OPEN EDITOR CLIP" not in instructions
        turn_input = captured["turn_input"]
        turn_texts = [getattr(item, "text", "") for item in (turn_input if isinstance(turn_input, list) else [turn_input])]
        joined_turn = "\n".join(turn_texts)
        assert ("CURRENT OPEN EDITOR CLIP" in joined_turn) == (editor_context is not None)
        if editor_context:
            assert json.dumps(editor_context) in joined_turn
            assert "Never final-export" in joined_turn
            assert agent.get_session(events[0]["session_id"])["messages"][0]["content"][0]["text"] == "Make five clips"
        assert (ASTRA_VISUAL_DEFAULT_INSTRUCTIONS in instructions) == (model == "gpt-6-astra" and not moment_selection_only)
        assert ("Internal moment-selection stage:" in instructions) == moment_selection_only
        assert (INTERACTIVE_EDITING_INSTRUCTIONS in instructions) == (not moment_selection_only)
        assert captured["runtime"] == "C:/Codex/codex.cmd"
        assert kwargs["sandbox"] == openai_codex.Sandbox.read_only
        assert kwargs["approval_mode"] == openai_codex.ApprovalMode.deny_all
        expected_tools = MOMENT_SELECTION_TOOLS if moment_selection_only else STANLEY_TOOLS
        assert kwargs["config"]["mcp_servers"]["stanley"]["enabled_tools"] == expected_tools
        turn = agent.get_session(events[0]["session_id"])["messages"][0]["id"]
        env = kwargs["config"]["mcp_servers"]["stanley"]["env"]
        assert env.get("STANLEY_CLIP_REQUEST_ID") == (None if moment_selection_only else turn)
        assert str(captured["turn"]["effort"].value) == "xhigh"
        if moment_selection_only:
            async def follow_up():
                return [event async for event in agent.chat_stream(
                    profile_id="profile-stories", template_id="template-stories-gold-fade",
                    message="Split the completed montage at speaker changes with fixed framing",
                    api_root="http://127.0.0.1:9999/api", session_id=events[0]["session_id"], model=model,
                )]
            asyncio.run(follow_up())
            resumed = captured["resume"]["developer_instructions"]
            assert INTERACTIVE_EDITING_INSTRUCTIONS in resumed
            follow_up_id = captured["resume"]["config"]["mcp_servers"]["stanley"]["env"]["STANLEY_CLIP_REQUEST_ID"]
            assert follow_up_id != turn
            assert "Internal moment-selection stage:" not in resumed
            assert "does NOT restrict editing the completed montage" in resumed
        assert ops.db.query_one("SELECT model FROM agent_chat_sessions WHERE id=?", (events[0]["session_id"],))["model"] == family


def test_astra_visual_policy_requires_full_pass_before_draft_but_not_unrelated_edits():
    policy = ASTRA_VISUAL_DEFAULT_INSTRUCTIONS
    assert "EVERY new 9:16 clip" in policy
    assert policy.index("call queue_visual_framing") < policy.index("Use get_visual_framing_status")
    assert policy.index("Use get_visual_framing_status") < policy.index("Re-read get_candidate")
    assert policy.index("Re-read get_candidate") < policy.index("Queue a draft export")
    for safeguard in ["exact source-cut boundaries", "preserve the saved scenes", "sequentially",
                      "subtitle-only", "ordinary questions", "non-9:16", "Never final-export",
                      "Report failures", "only to that finished 9:16 montage"]:
        assert safeguard in policy
    from pathlib import Path
    skill = Path(".agents/skills/stanley-clip-editor/SKILL.md").read_text(encoding="utf-8")
    assert "ASTRA CHAT DEFAULT:" in skill and "BEFORE any draft export" in skill


def test_astra_is_preserved_on_auto_clip_http_routes(tmp_path):
    with TestClient(create_app(_config(tmp_path))) as client:
        captured = []
        def fake_operation(*args, **kwargs):
            captured.append(kwargs)
            return {"id": "job-test"}
        client.app.state.operations.import_local_media = fake_operation
        client.app.state.operations.auto_clip_source = fake_operation
        payload = {"profile_id": "profile-stories", "template_id": "template-stories-gold-fade", "model": "gpt-6-astra"}
        assert client.post("/api/sources/import", json={**payload, "path": "C:/episode.mp4", "auto_clip": True}).status_code == 202
        assert client.post("/api/sources/source-test/auto-clip", json=payload).status_code == 202
        assert len(captured) == 2
        assert all(call["model"] == "gpt-astra" for call in captured)


def test_codex_sessions_are_separate_from_legacy_claude_sessions(tmp_path):
    with TestClient(create_app(_config(tmp_path))) as client:
        db = client.app.state.operations.db
        db.execute(
            "INSERT INTO agent_chat_sessions(id,profile_id,title,model,provider) VALUES (?,?,?,?,?)",
            ("legacy", "profile-stories", "Old Claude chat", "claude-opus", "claude"),
        )
        db.execute(
            "INSERT INTO agent_chat_sessions(id,profile_id,template_id,title,model,provider) VALUES (?,?,?,?,?,?)",
            ("codex", "profile-stories", "template-stories-gold-fade", "Make five clips", "gpt-5.6-sol", "codex"),
        )
        db.execute(
            "INSERT INTO agent_chat_messages(id,session_id,role,content_json) VALUES (?,?,?,?)",
            ("message", "codex", "assistant", json.dumps([{"type": "text", "text": "Done"}])),
        )

        sessions = client.get("/api/agent/codex/sessions", params={"profile_id": "profile-stories"})
        assert sessions.status_code == 200
        assert [item["id"] for item in sessions.json()] == ["codex"]
        assert sessions.json()[0]["template_id"] == "template-stories-gold-fade"
        all_sessions = client.get("/api/agent/codex/sessions")
        assert all_sessions.status_code == 200
        assert [item["id"] for item in all_sessions.json()] == ["codex"]
        detail = client.get("/api/agent/codex/sessions/codex")
        assert detail.status_code == 200
        assert detail.json()["provider"] == "codex"
        assert detail.json()["messages"][0]["content"][0]["text"] == "Done"
        assert client.get("/api/agent/codex/sessions/legacy").status_code == 400


def test_codex_mcp_configuration_exposes_only_bounded_stanley_tools(tmp_path):
    with TestClient(create_app(_config(tmp_path))) as client:
        agent = CodexAgent(client.app.state.config, client.app.state.operations)
        config = agent._mcp_config("http://127.0.0.1:9999/api")
        stanley = config["mcp_servers"]["stanley"]
        assert stanley["enabled_tools"] == STANLEY_TOOLS
        assert stanley["default_tools_approval_mode"] == "approve"
        assert stanley["env"]["STANLEY_API_URL"] == "http://127.0.0.1:9999/api"
        assert config["features"]["shell_tool"] is False
        assert config["features"]["multi_agent"] is False
        assert config["web_search"] == "disabled"


def test_codex_profile_style_route_returns_saved_rubric(tmp_path):
    with TestClient(create_app(_config(tmp_path))) as client:
        response = client.get("/api/agent/profiles/profile-stories/style")
        assert response.status_code == 200
        payload = response.json()
        assert payload["profile_id"] == "profile-stories"
        assert payload["default_template_id"] == "template-stories-gold-fade"
        assert "style_rubric" in payload
        assert payload["profile_name"]


def test_auto_clip_prompt_limits_the_agent_to_choosing_moments(tmp_path):
    with TestClient(create_app(_config(tmp_path))) as client:
        db = client.app.state.operations.db
        db.execute(
            """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height)
            VALUES ('source-auto','C:/episode.mp4','episode.mp4','.mp4',10,'auto-prompt-sha',3600000,1920,1080)"""
        )
        agent = CodexAgent(client.app.state.config, client.app.state.operations)
        captured = {}

        async def fake_chat_stream(**kwargs):
            captured.update(kwargs)
            yield 'data: {"type":"session","session_id":"chat-auto"}\n\n'
            yield 'data: {"type":"done","session_id":"chat-auto"}\n\n'

        agent.chat_stream = fake_chat_stream
        result = agent.run_auto_clip(
            source_id="source-auto",
            profile_id="profile-comedy",
            template_id="template-comic-clean-pop",
        )

        assert result["codex_session_id"] == "chat-auto"
        assert result["model"] == "gpt-sol" and result["thinking"] == "hard"
        assert captured["model"] == "gpt-sol" and captured["thinking"] == "hard"
        assert captured["moment_selection_only"] is True
        assert "FULL episode" in captured["message"]
        assert "no fixed clip quota" in captured["message"]
        assert "ONLY job is choosing the moments" in captured["message"]
        assert "Do NOT edit timelines" in captured["message"]
        assert "completely fresh pass" in captured["message"]
        assert "deterministic pipeline" in captured["message"]
        assert "source ID source-auto" in captured["message"]
        assert result["created_count"] == 0 and result["directed_count"] == 0


def test_fallback_boundaries_use_speaker_turns_then_even_beats():
    words = []
    for start, speaker in [(0, "S1"), (4, "S1"), (8, "S2"), (12, "S2"), (16, "S1"), (20, "S1"), (24, "S1")]:
        words.append({"start": float(start), "end": float(start) + .4, "text": "w", "speaker": speaker})
    timeline = {"captions": {"words": words}}
    boundaries = CodexAgent._fallback_scene_boundaries(timeline, 0.0, 28.0)
    # Turns at 8s (S1→S2) and 16s (S2→S1) become cuts.
    assert boundaries == [0.0, 8.0, 16.0, 28.0]

    unlabelled = {"captions": {"words": [{"start": 1.0, "end": 1.4, "text": "w"}]}}
    even = CodexAgent._fallback_scene_boundaries(unlabelled, 0.0, 28.0)
    assert len(even) == 5  # four ~7s beats
    assert even[0] == 0.0 and even[-1] == 28.0


def test_near_miss_boundaries_snap_onto_the_detected_source_cut():
    scenes = [
        {"id": "a", "start": 10.0, "end": 14.08, "crop": {"x": .5, "y": .5, "zoom": 1.0}},
        # boundary 2 frames after the real cut at 14.0
        {"id": "b", "start": 14.08, "end": 18.0, "crop": {"x": .3, "y": .5, "zoom": 1.0},
         "keyframes": [{"id": "k", "time": 14.08, "x": .3, "y": .5, "zoom": 1.0}]},
        # boundary far from any cut: untouched
        {"id": "c", "start": 18.0, "end": 22.0, "crop": {"x": .6, "y": .5, "zoom": 1.0}},
    ]
    CodexAgent._snap_boundaries_to_source_cuts(scenes, {"scene_markers": [{"time": 14.0}]})
    assert scenes[0]["end"] == 14.0 and scenes[1]["start"] == 14.0
    assert scenes[1]["keyframes"][0]["time"] == 14.0  # keyframe follows the snap
    assert scenes[2]["start"] == 18.0


def test_same_shot_reframes_get_a_punch_in_but_real_cuts_do_not():
    scenes = [
        {"id": "a", "start": 10.0, "end": 14.0, "crop": {"x": .68, "y": .5, "zoom": 1.0}},
        # no source cut at 14.0: same continuous shot, same zoom -> jump cut
        {"id": "b", "start": 14.0, "end": 18.0, "crop": {"x": .42, "y": .5, "zoom": 1.0}},
        # real source cut at 18.0: the picture change sells the reframe
        {"id": "c", "start": 18.0, "end": 22.0, "crop": {"x": .55, "y": .5, "zoom": 1.0}},
    ]
    suggestion = {"scene_markers": [{"time": 18.0}]}
    CodexAgent._punch_in_same_shot_reframes(scenes, suggestion)
    assert scenes[1]["crop"]["zoom"] == 1.16  # punched in: reads as camera switch
    assert scenes[2]["crop"]["zoom"] == 1.0   # untouched: real cut at its boundary
    # A punched-in scene followed by another same-shot reframe punches back out.
    scenes2 = [
        {"id": "a", "start": 0.0, "end": 4.0, "crop": {"x": .3, "y": .5, "zoom": 1.4}},
        {"id": "b", "start": 4.0, "end": 8.0, "crop": {"x": .7, "y": .5, "zoom": 1.4}},
    ]
    CodexAgent._punch_in_same_shot_reframes(scenes2, {"scene_markers": []})
    assert scenes2[1]["crop"]["zoom"] < 1.4


def test_direct_clip_applies_template_and_analyser_scenes_deterministically(tmp_path):
    with TestClient(create_app(_config(tmp_path))) as client:
        ops = client.app.state.operations
        db = ops.db
        db.execute(
            """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height)
            VALUES ('source-direct','C:/episode.mp4','episode.mp4','.mp4',10,'direct-sha',60000,1920,1080)"""
        )
        db.execute(
            """INSERT INTO transcripts(id,source_id,engine,model,language,text)
            VALUES ('tr-direct','source-direct','local','test','en','Listen to this complete joke.')"""
        )
        for ordinal, (text, start, end) in enumerate([
            ("Listen", 10000, 10400), ("to", 10400, 10600), ("this", 10600, 10900),
            ("complete", 10900, 11400), ("joke.", 11400, 12000),
        ]):
            db.execute(
                """INSERT INTO transcript_words(id,transcript_id,ordinal,start_ms,end_ms,text,normalized_text,confidence)
                VALUES (?,?,?,?,?,?,?,?)""",
                (f"word-{ordinal}", "tr-direct", ordinal, start, end, text, text.lower(), .95),
            )
        candidate = ops.candidate_service.create_from_transcript_range(
            "source-direct", "profile-comedy", 10000, 12000,
        )
        agent = CodexAgent(client.app.state.config, ops)

        def fake_suggest(candidate_id, timeline, **_kwargs):
            return {
                "usable": True,
                "tracking_usable": True,
                "keyframes": [],
                "scenes": [
                    {"id": "scene-a", "start": 10.0, "end": 11.0, "crop": {"x": 0.5, "y": 0.1, "zoom": 1.2},
                     "speaker_crop": {"x": 0.22, "y": 0.3, "zoom": 1.55, "speaker": "S1"}},
                    {"id": "scene-b", "start": 11.0, "end": 12.0, "crop": {"x": 0.6, "y": 0.1, "zoom": 1.2}},
                ],
            }

        ops.crop_suggestions.suggest = fake_suggest
        summary = agent._direct_clip(str(candidate["id"]))
        assert summary["scene_count"] == 2

        timeline, _revision = ops.timeline_service.get_or_create(str(candidate["id"]))
        scenes = timeline["camera_scenes"]
        assert len(scenes) == 2
        # The speaker's face position, not the averaged framing, pans scene one.
        assert scenes[0]["crop"]["x"] == 0.22
        assert scenes[1]["crop"]["x"] == 0.6
        # The template's caption words survived and legacy keyframes stay empty.
        assert timeline["captions"]["words"]
        assert timeline["crop_keyframes"] == []


def test_pickers_offer_model_families_that_run_the_newest_model(tmp_path, monkeypatch):
    import openai_codex
    from backend.app.main import auto_clip_model
    from backend.app.services import claude_runner

    class SignedOutCodex:
        def __init__(self, _config): pass
        def __enter__(self): return self
        def __exit__(self, *_): pass
        def account(self): return SimpleNamespace(account=None)

    monkeypatch.setattr(openai_codex, "Codex", SignedOutCodex)
    monkeypatch.setattr(claude_runner, "claude_available", lambda: True)
    with TestClient(create_app(_config(tmp_path))) as client:
        status = client.get('/api/agent/codex/status').json()
    offered = {entry["id"]: entry for entry in status["models"]}
    assert ["gpt-sol", "gpt-astra", "gpt-terra", "gpt-luna", "claude-fable", "claude-opus", "claude-sonnet"] == list(offered)
    # Offline (no live list) Claude runs as the CLI alias, so the label claims no version.
    assert offered["claude-opus"]["runs"] == "opus" and offered["claude-opus"]["label"] == "Claude Opus (Anthropic)"
    assert offered["gpt-sol"]["runs"] == "gpt-6.1-sol"
    assert status["model"] == "gpt-sol"
    # Choices saved by older versions move onto their family instead of staying pinned.
    assert status["model_upgrades"]["claude-fable-5-1"] == "claude-fable"
    assert status["model_upgrades"]["gpt-5.6-sol"] == "gpt-sol"
    assert auto_clip_model("claude-opus-5-5") == "claude-opus"
    assert auto_clip_model("gpt-6-astra") == "gpt-astra"
    assert auto_clip_model("not-a-model") is None


def test_outdated_claude_code_is_explained_in_plain_words():
    from backend.app.services.claude_runner import plain_error

    message = plain_error("API Error: 400 Claude Code 2.1.261 does not support this model; version 2.1.280 or newer is required.")
    assert "newer Claude Code" in message and "npm install -g @anthropic-ai/claude-code@latest" in message
    assert plain_error("Rate limit reached") == "Rate limit reached"


def test_a_refused_claude_model_is_reported_once_as_a_plain_error(tmp_path, monkeypatch):
    from backend.app.services import claude_runner

    refusal = "API Error: 400 Claude Code 2.1.261 does not support this model; version 2.1.280 or newer is required."
    lines = [
        {"type": "system", "subtype": "init", "session_id": "abc"},
        {"type": "assistant", "is_api_error_message": True, "error": "invalid_request",
         "message": {"model": "<synthetic>", "content": [{"type": "text", "text": refusal}]}},
        {"type": "result", "subtype": "success", "is_error": True, "result": refusal},
    ]

    class Pipe:
        def __init__(self, chunks): self.chunks = list(chunks)
        async def readline(self): return self.chunks.pop(0) if self.chunks else b""
        async def read(self): return b""
        def write(self, _data): pass
        async def drain(self): pass
        def close(self): pass

    class Process:
        returncode = 1
        stdin, stderr = Pipe([]), Pipe([])
        stdout = Pipe([(json.dumps(line) + "\n").encode() for line in lines])
        async def wait(self): return 1

    async def fake_exec(*_command, **_options): return Process()

    monkeypatch.setattr(claude_runner, "claude_binary", lambda: "claude.cmd")
    monkeypatch.setattr(claude_runner.asyncio, "create_subprocess_exec", fake_exec)

    async def collect():
        return [event async for event in claude_runner.stream_turn(
            model="claude-opus-5-5", prompt="hi", instructions_markdown="", mcp_servers={}, session_dir=tmp_path / "s", resume_id=None)]

    events = asyncio.run(collect())
    assert [event["kind"] for event in events] == ["session", "error"]
    assert "newer Claude Code" in events[1]["message"]


def test_a_model_this_claude_code_is_too_old_for_falls_back_to_its_alias(tmp_path, monkeypatch):
    from backend.app.services import claude_runner

    runs = []

    async def fake_once(*, model, **_options):
        runs.append(model)
        yield {"kind": "session", "id": f"claude:{model}"}
        if model == "claude-fable-5-2":
            yield {"kind": "error", "message": "needs a newer Claude Code", "model_refused": True}
        else:
            yield {"kind": "text", "delta": "Done."}

    monkeypatch.setattr(claude_runner, "_stream_turn_once", fake_once)

    async def collect(model, fallback):
        return [event async for event in claude_runner.stream_turn(
            model=model, fallback_model=fallback, prompt="hi", instructions_markdown="", mcp_servers={},
            session_dir=tmp_path / "s", resume_id=None)]

    events = asyncio.run(collect("claude-fable-5-2", "fable"))
    assert runs == ["claude-fable-5-2", "fable"]
    assert [event["kind"] for event in events] == ["session", "session", "text"]
    # Without an alias to fall back to, the refusal is reported as before.
    runs.clear()
    events = asyncio.run(collect("claude-fable-5-2", None))
    assert runs == ["claude-fable-5-2"] and events[-1]["kind"] == "error"


def test_chat_tools_are_told_which_model_is_selected(tmp_path):
    from backend.app.services.codex_agent import editor_name

    with TestClient(create_app(_config(tmp_path))) as client:
        agent = CodexAgent(client.app.state.config, client.app.state.operations)
        env = agent._mcp_config("http://127.0.0.1:9/api", "claude-fable-5-1")["mcp_servers"]["stanley"]["env"]
        assert env["STANLEY_EDITOR_MODEL"] == "claude-fable-5-1"
        assert "STANLEY_EDITOR_MODEL" not in agent._mcp_config("http://127.0.0.1:9/api")["mcp_servers"]["stanley"]["env"]
    assert [editor_name(model) for model in ("gpt-6-astra", None, "gpt-5.6-sol", "claude-opus-5-5", "claude-fable-5-1",
                                            "gpt-astra", "gpt-sol", "claude-opus")] == [
        "Astra", "Astra", "GPT Sol 5.6", "Claude Opus 5.5", "Claude Fable 5.1", "Astra", "GPT Sol", "Claude Opus"]
    assert {"queue_visual_framing", "get_visual_framing_status"} <= set(STANLEY_TOOLS)
    assert not {"queue_astra_framing", "get_astra_framing_status"} & set(STANLEY_TOOLS)
