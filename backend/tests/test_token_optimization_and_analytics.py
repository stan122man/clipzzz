from __future__ import annotations

import asyncio
import json
import os
from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from backend.app.main import create_app
from backend.app.services import portrait, usage_analytics
from backend.app.services.codex_agent import CodexAgent, MOMENT_SELECTION_TOOLS, STANLEY_TOOLS
from backend.app.services.portrait import VISUAL_TOOLS, _dedupe_scene_keyframes
from backend.tests.test_prior_use import config, seed


@pytest.fixture
def env(tmp_path):
    with TestClient(create_app(config(tmp_path))) as client:
        ops = client.app.state.operations
        seed(ops)
        yield client, ops


def test_dedupe_scene_keyframes_prevents_seam_collision():
    scenes = [
        {"id": "s1", "start": 0.0, "end": 5.0, "keyframes": [{"time": 0.0, "x": 0.5, "y": 0.5, "zoom": 1.0}, {"time": 5.0, "x": 0.4, "y": 0.5, "zoom": 1.0}]},
        {"id": "s2", "start": 5.0, "end": 10.0, "keyframes": [{"time": 5.0, "x": 0.6, "y": 0.5, "zoom": 1.0}, {"time": 8.0, "x": 0.7, "y": 0.5, "zoom": 1.0}]},
    ]
    _dedupe_scene_keyframes(scenes)
    s1_times = [k["time"] for k in scenes[0]["keyframes"]]
    s2_times = [k["time"] for k in scenes[1]["keyframes"]]
    assert s1_times == [0.0, 5.0]
    # Seam collision at 5.0 is nudged forward slightly so timestamps stay globally unique
    assert s2_times[0] > 5.0 and s2_times[0] < 5.01
    assert s2_times[1] == 8.0
    assert len(set(s1_times + s2_times)) == 4


def test_visual_framing_batches_large_clips_and_scopes_inspect(env, monkeypatch):
    client, ops = env
    svc = ops.portrait
    timeline, rev = ops.timeline_service.get_or_create("clip-new")
    step = 30.0 / 18.0
    timeline["camera_scenes"] = [
        {"id": f"sc-{i}", "start": round(i * step, 4), "end": 30.0 if i == 17 else round((i + 1) * step, 4), "crop": {"x": 0.5, "y": 0.5, "zoom": 1.0}}
        for i in range(18)
    ]
    ops.timeline_service.save("clip-new", timeline, actor="system", expected_revision=rev)

    monkeypatch.setattr(svc.pool, "submit", lambda *args: None)
    all_ids = [f"sc-{i}" for i in range(18)]
    queued = svc.queue("clip-new", "direct", all_ids, "http://127.0.0.1:9999/api", model="gpt-astra")
    job_id = queued["id"]
    svc.db.execute("UPDATE portrait_jobs SET status='running' WHERE id=?", (job_id,))
    job = svc.job(job_id)
    payload = json.loads(job["payload_json"])
    token = payload["token"]

    seen_batches: list[tuple[list[str], str, str]] = []

    async def fake_direct_codex(jid, pl, model, name, instructions, request, *, batch_tag=""):
        inspected = svc.tool(jid, token, "inspect", {})
        ids = [s["id"] for s in inspected["scenes"]]
        # Compact inspect must omit raw transcript/style bloat and keep only scoped scenes
        assert "style_rubric" in inspected
        seen_batches.append((ids, batch_tag, request))
        return f"Framed {len(ids)} scenes cleanly in Fill mode."

    monkeypatch.setattr(svc, "_direct_codex", fake_direct_codex)
    asyncio.run(svc._direct(job_id, payload))

    assert [len(b[0]) for b in seen_batches] == [8, 8, 2]
    assert [b[1] for b in seen_batches] == ["-b1", "-b2", "-b3"]
    # Batch 2 and 3 should receive carryover note from previous batch
    assert "Prior batch style note:" not in seen_batches[0][2]
    assert "Prior batch style note:" in seen_batches[1][2]
    assert "Prior batch style note:" in seen_batches[2][2]


def test_portrait_view_renders_latest_revision_without_409(env, monkeypatch):
    _, ops = env
    svc = ops.portrait
    timeline, rev = ops.timeline_service.get_or_create("clip-new")
    timeline["camera_scenes"] = [
        {"id": "s1", "start": 0.0, "end": 15.0, "crop": {"x": 0.3, "y": 0.4, "zoom": 1.0}},
        {"id": "s2", "start": 15.0, "end": 30.0, "crop": {"x": 0.7, "y": 0.5, "zoom": 1.0}},
    ]
    _, rev1 = ops.timeline_service.save("clip-new", timeline, actor="system", expected_revision=rev)

    monkeypatch.setattr(svc.pool, "submit", lambda *args: None)
    queued = svc.queue("clip-new", "direct", ["s1", "s2"], "http://127.0.0.1:9999/api")
    job_id = queued["id"]
    svc.db.execute("UPDATE portrait_jobs SET status='running' WHERE id=?", (job_id,))
    token = json.loads(svc.job(job_id)["payload_json"])["token"]

    # Advance revision on s1
    svc.set_framing("clip-new", ["s1"], {"crop": {"x": 0.5, "y": 0.5, "zoom": 1.1}}, rev1, "agent")
    _, _, _, rev2 = svc.context("clip-new")
    assert rev2 > rev1

    # Mock sheet rendering to avoid ffmpeg on synthetic source
    monkeypatch.setattr(svc, "sheet", lambda cid, sid, r: "data:image/jpeg;base64,/9j/4AAQ")

    # Viewing s2 while passing stale rev1 must succeed and return latest rev2
    viewed = svc.tool(job_id, token, "view", {"scene_id": "s2", "revision": rev1})
    assert viewed["revision"] == rev2
    assert viewed["scene_id"] == "s2"


def test_mcp_toolset_filtering_and_tool_reliability(monkeypatch):
    from backend.app import mcp_server

    # Verify toolset filter sets
    assert set(VISUAL_TOOLS) == {
        "portrait_inspect",
        "portrait_view_scene",
        "portrait_set_framing",
        "portrait_review_scene",
        "portrait_track_subject",
        "portrait_focus_subject",
    }

    # Verify update_clip_timeline auto-merges partial patch and clamps long reason
    captured: list[dict] = []

    def fake_request(method, path, payload=None, **kwargs):
        captured.append({"method": method, "path": path, "payload": payload})
        return {"revision": 3}

    monkeypatch.setattr(mcp_server, "_request", fake_request)
    long_reason = "x" * 260
    mcp_server.update_clip_timeline(
        candidate_id="clip-1",
        expected_revision=2,
        timeline={"layout": "fit"},
        reason=long_reason,
        merge=False,
    )
    assert captured[-1]["payload"]["merge"] is True
    assert len(captured[-1]["payload"]["reason"]) <= 180

    # Verify identify_speakers handles already-identified 400 gracefully
    def fake_400(method, path, payload=None, **kwargs):
        raise RuntimeError("This source already has speaker evidence.")

    monkeypatch.setattr(mcp_server, "_request", fake_400)
    res = mcp_server.identify_speakers("src-1", user_confirmed=True)
    assert res["already_identified"] is True

    # Verify suggest_camera_tracking omits duplicate top-level keyframe lists when scenes are present
    def fake_suggest(method, path, payload=None, **kwargs):
        if method == "GET":
            return {"id": "clip-1", "timeline": {"clip_start": 0.0, "clip_end": 10.0, "layout": "center"}}
        return {
            "usable": True,
            "scenes": [
                {
                    "id": "sc1",
                    "start": 0.0,
                    "end": 10.0,
                    "crop": {"x": 0.5, "y": 0.5, "zoom": 1.0},
                    "keyframes": [{"time": 0.0, "x": 0.5, "y": 0.5, "zoom": 1.0}],
                }
            ],
            "keyframes": [{"time": 0.0, "x": 0.5, "y": 0.5, "zoom": 1.0}],
            "crop_keyframes": [{"time": 0.0, "x": 0.5, "y": 0.5, "zoom": 1.0}],
            "scene_markers": [0.0, 10.0],
        }

    monkeypatch.setattr(mcp_server, "_request", fake_suggest)
    suggested = mcp_server.suggest_camera_tracking("clip-1")
    assert "scenes" in suggested
    assert "keyframes" not in suggested
    assert "crop_keyframes" not in suggested
    assert "scene_markers" not in suggested


def test_usage_analytics_storage_summary_export_and_api(env):
    client, ops = env
    db = ops.db

    # Create a chat session so get_session can attach context_tokens
    agent = CodexAgent(client.app.state.config, ops)
    profile_row = db.query_one("SELECT id FROM page_profiles LIMIT 1")
    profile_id = str(profile_row["id"])
    sid = agent._ensure_session(None, profile_id, None, "gpt-sol", "Test usage session")

    r1 = usage_analytics.record_usage(
        db,
        provider="codex",
        billing_mode="subscription",
        account_label="sample@example.com",
        model="gpt-6.2-sol",
        task_kind="chat",
        profile_id=profile_id,
        session_id=sid,
        input_tokens=12_000,
        cache_read_tokens=48_000,
        output_tokens=1_500,
        context_tokens=60_000,
        duration_ms=4200,
    )
    r2 = usage_analytics.record_usage(
        db,
        provider="claude",
        billing_mode="subscription",
        account_label="sample-claude@example.com",
        model="claude-opus-4-7",
        task_kind="visual_framing",
        profile_id=profile_id,
        candidate_id="clip-new",
        input_tokens=20_000,
        cache_read_tokens=180_000,
        cache_write_tokens=15_000,
        output_tokens=3_000,
        duration_ms=18500,
    )
    r3 = usage_analytics.record_usage(
        db,
        provider="local",
        billing_mode="local",
        account_label="Ollama Qwen",
        model="local:ollama:qwen3",
        task_kind="auto_clip",
        profile_id=profile_id,
        input_tokens=8_000,
        output_tokens=900,
        duration_ms=3100,
    )
    assert r1 and r2 and r3

    # Session detail returns latest context_tokens
    session_detail = agent.get_session(sid)
    assert session_detail["context_tokens"] == 60_000

    # API summary endpoint
    resp = client.get("/api/analytics/usage?range=7d")
    assert resp.status_code == 200
    body = resp.json()
    assert body["summary"]["runs"] == 3
    assert body["summary"]["cache_read_tokens"] == 228_000
    assert body["summary"]["cache_hit_pct"] > 70.0
    assert body["summary"]["estimated_api_usd"] > 0.0
    assert len(body["by_provider"]) == 3
    assert len(body["by_task"]) == 3
    assert len(body["recent"]) == 3

    # Local provider is $0.00
    local_row = next(r for r in body["by_provider"] if r["provider"] == "local")
    assert local_row["estimated_api_usd"] == 0.0

    # CSV export
    csv_resp = client.get("/api/analytics/usage/export?range=all")
    assert csv_resp.status_code == 200
    assert "text/csv" in csv_resp.headers["content-type"]
    assert "gpt-6.2-sol" in csv_resp.text
    assert "claude-opus-4-7" in csv_resp.text

    # Clear history
    del_resp = client.delete("/api/analytics/usage")
    assert del_resp.status_code == 200
    assert del_resp.json()["cleared"] == 3

    empty_resp = client.get("/api/analytics/usage?range=all")
    assert empty_resp.json()["summary"]["runs"] == 0
