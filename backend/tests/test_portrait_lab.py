import copy
import json
import time

import pytest
from fastapi.testclient import TestClient

from backend.app.main import create_app
from backend.app.services.codex_agent import CodexAgent
from backend.app.services.portrait import VISUAL_TOOLS, signature, proof_times
from backend.app.services.timelines import TimelineError, RevisionConflict
from backend.tests.test_prior_use import config, seed


@pytest.fixture
def lab(tmp_path):
    with TestClient(create_app(config(tmp_path))) as client:
        ops = client.app.state.operations
        seed(ops)
        timeline, rev = ops.timeline_service.get_or_create("clip-new")
        timeline["camera_scenes"] = [
            {"id": "a", "start": 0, "end": 15, "crop": {"x": .2, "y": .4, "zoom": 1.2}},
            {"id": "b", "start": 15, "end": 30, "crop": {"x": .8, "y": .5, "zoom": 1}},
        ]
        ops.timeline_service.save("clip-new", timeline, actor="system", expected_revision=rev)
        yield client, ops, ops.portrait


def start_fake_job(svc, monkeypatch, ids=None):
    monkeypatch.setattr(svc.pool, "submit", lambda *args: None)
    queued = svc.queue("clip-new", "direct", ids or ["a"], "http://127.0.0.1:9999/api")
    svc.db.execute("UPDATE portrait_jobs SET status='running' WHERE id=?", (queued["id"],))
    row = svc.job(queued["id"])
    return row["id"], json.loads(row["payload_json"])["token"]


def test_studio_can_queue_visual_work_without_receiving_private_session_tokens(lab, monkeypatch):
    from backend.app import mcp_server
    from backend.app.services.codex_agent import STANLEY_TOOLS
    client, _, svc = lab
    monkeypatch.setattr(svc.pool, "submit", lambda *args: None)
    def request(method, path, payload=None, **kwargs):
        # This routing test checks a queued job without spending 55 seconds.
        if "wait_seconds=" in path:
            assert path.endswith("wait_seconds=55") and kwargs["timeout"] == 75
            path = path.replace("wait_seconds=55", "wait_seconds=0")
        response = client.request(method, "/api" + path, json=payload)
        response.raise_for_status()
        return response.json()
    monkeypatch.setattr(mcp_server, "_request", request)
    queued = mcp_server.queue_visual_framing("clip-new", ["a"])
    result = mcp_server.get_visual_framing_status(queued["id"])
    assert result["candidate_id"] == "clip-new" and result["status"] == "queued"
    assert "payload_json" not in result and "token" not in result
    assert {"queue_visual_framing", "get_visual_framing_status"} <= set(STANLEY_TOOLS)
    assert "queue_visual_framing" not in VISUAL_TOOLS  # no recursive visual tasks


def test_status_tool_does_not_repeat_child_activity_or_unfinished_prose(monkeypatch):
    from backend.app import mcp_server
    row = {"status": "running", "result": {"activity": ["large repeated history"], "summary": "working", "revision": 4}}
    monkeypatch.setattr(mcp_server, "_request", lambda *args, **kwargs: {**row})
    assert mcp_server.get_visual_framing_status("job")["result"] == {"revision": 4}
    row["status"] = "completed"
    assert mcp_server.get_visual_framing_status("job")["result"] == {"revision": 4, "summary": "working"}
    assert "activity" in row["result"]  # no mutation of the underlying history


def test_status_wait_yields_event_loop_and_returns_on_completion():
    import asyncio
    from types import SimpleNamespace
    from backend.app.portrait_api import job_status
    row = dict(id="j", candidate_id="c", kind="direct", status="running", stage="working", error=None, result_json="{}")
    svc = SimpleNamespace(job=lambda _: row.copy(), closed=SimpleNamespace(is_set=lambda: False))
    class Request:
        app = SimpleNamespace(state=SimpleNamespace(operations=SimpleNamespace(portrait=svc)))
        async def is_disconnected(self): return False
    async def run():
        async def finish():
            await asyncio.sleep(.01)
            row["status"] = "completed"
        result, _ = await asyncio.gather(job_status("j", Request(), wait_seconds=1), finish())
        assert result["status"] == "completed"
    asyncio.run(run())


def test_status_wait_is_bounded_and_terminal_jobs_return_immediately(lab, monkeypatch):
    client, _, svc = lab
    job, _ = start_fake_job(svc, monkeypatch)
    assert client.get(f"/api/portrait/jobs/{job}?wait_seconds=61").status_code == 422
    assert client.get(f"/api/portrait/jobs/{job}?wait_seconds=-1").status_code == 422
    svc.db.execute("UPDATE portrait_jobs SET status='failed',error=? WHERE id=?", ('Codex process closed stdout. stderr_tail=private-diagnostics', job))
    start = time.monotonic()
    r = client.get(f"/api/portrait/jobs/{job}?wait_seconds=25").json()
    assert time.monotonic() - start < 2
    assert "private-diagnostics" not in r["error"] and "saved" in r["error"]


def test_failed_visual_turn_retains_saved_edits_and_reports_review_progress(lab, monkeypatch):
    _, ops, svc = lab
    monkeypatch.setattr(svc.pool, "submit", lambda *args: None)
    async def disconnect(job, payload):
        _, _, before, rev = svc.context("clip-new")
        svc.set_framing("clip-new", ["a"], {"layout": "background"}, rev, actor="agent")
        current = svc.inspect("clip-new")
        scene = current["scenes"][0]
        svc.db.execute("INSERT INTO portrait_reviews(candidate_id,scene_id,signature,status,note,actor) VALUES (?,?,?,?,?,?)",
                       ("clip-new", "a", scene["signature"], "checked", "Checked before interruption", "agent"))
        raise RuntimeError("Codex process closed stdout. stderr_tail=diagnostics")
    monkeypatch.setattr(svc, "_direct", disconnect)
    job = svc.queue("clip-new", "direct", [], "http://127.0.0.1:9999/api")["id"]
    svc._run(job)
    row = svc.job(job)
    assert row["status"] == "failed"
    assert "stderr_tail" not in row["error"]
    result = json.loads(row["result_json"])
    assert (result["checked"], result["unreviewed"]) == (1, 1)
    assert svc.context("clip-new")[2]["camera_scenes"][0]["layout"] == "background"
    assert ops.db.query_one("SELECT count(*) n FROM portrait_jobs")["n"] == 1


def test_framing_changes_only_requested_scene_and_preserves_everything_else(lab):
    _, ops, svc = lab
    _, _, before, rev = svc.context("clip-new")
    result = svc.set_framing("clip-new", ["a"], {"crop": {"x": .7, "y": .3, "zoom": 1.4}, "layout": "background"}, rev)
    _, _, after, _ = svc.context("clip-new")
    assert result["revision"] == rev + 1
    assert after["camera_scenes"][1] == before["camera_scenes"][1]
    assert {k:v for k,v in before.items() if k != "camera_scenes"} == {k:v for k,v in after.items() if k != "camera_scenes"}
    assert [(s["id"],s["start"],s["end"]) for s in before["camera_scenes"]] == [(s["id"],s["start"],s["end"]) for s in after["camera_scenes"]]
    assert ops.db.query_one("SELECT COUNT(*) n FROM exports")["n"] == 0


def test_main_library_lists_multiple_sources_and_uses_the_saved_show_name(lab):
    client, ops, svc = lab
    library = client.get("/api/portrait/library").json()
    assert library["isolated"] is False
    assert len(library["sources"]) == 3
    assert {c["source_id"] for c in library["clips"]} == {"source-new", "source-used", "source-same"}
    ops.db.execute("UPDATE page_profiles SET name='Comedy test show' WHERE id='profile-comedy'")
    assert svc.inspect("clip-new")["profile_name"] == "Comedy test show"


def test_astra_framing_preserves_polished_script_hidden_words_and_manual_corrections(lab):
    _, ops, svc = lab
    timeline, revision = ops.timeline_service.get_or_create("clip-new")
    word = {"id": "polish-visible", "text": "Fendt", "originalText": "fence", "start": 1.0, "end": 1.5, "lineBreakAfter": True}
    hidden = {**word, "id": "polish-hidden", "text": "um", "originalText": "um", "start": 2.0, "end": 2.3}
    timeline["captions"]["words"] = [word]
    timeline["captions"]["scriptWords"] = [word, hidden]
    before, revision = ops.timeline_service.save("clip-new", timeline, actor="human_ui", expected_revision=revision)
    svc.set_framing("clip-new", ["a"], {"layout": "background"}, revision)
    after = svc.context("clip-new")[2]
    assert after["captions"] == before["captions"]
    assert after["cuts"] == before["cuts"]
    assert after["camera_scenes"][1] == before["camera_scenes"][1]


def test_stale_caption_review_cannot_overwrite_a_later_astra_frame_edit(lab):
    from backend.app.services.caption_polish import CaptionPolishService
    _, ops, svc = lab
    _, _, before, revision = svc.context("clip-new")
    ops.db.execute("INSERT INTO processing_jobs(id,source_id,kind,status,payload_json,result_json) VALUES ('caption-stale','source-new','polish_captions','completed',?,?)",
                   (json.dumps({"candidate_id": "clip-new"}), json.dumps({"candidate_id": "clip-new", "base_revision": revision, "timeline": before})))
    svc.set_framing("clip-new", ["a"], {"layout": "background"}, revision)
    with pytest.raises(RevisionConflict):
        CaptionPolishService(ops.db, ops.media, ops.transcription, ops.timeline_service).apply("clip-new", "caption-stale")
    assert svc.context("clip-new")[2]["camera_scenes"][0]["layout"] == "background"


@pytest.mark.parametrize("forbidden", ["clip_start", "clip_end", "cuts", "captions", "scene_order", "volume", "template_id", "start", "end"])
def test_framing_rejects_timing_content_and_template_changes(lab, forbidden):
    _, _, svc = lab
    _, _, _, revision = svc.context("clip-new")
    with pytest.raises(TimelineError, match="Framing-only"):
        svc.set_framing("clip-new", ["a"], {forbidden: 5}, revision)


def test_stale_edits_and_unknown_scenes_cannot_write(lab):
    _, _, svc = lab
    _, _, _, revision = svc.context("clip-new")
    with pytest.raises(RevisionConflict): svc.set_framing("clip-new", ["a"], {"layout": "background"}, revision - 1)
    with pytest.raises(TimelineError): svc.set_framing("clip-new", ["not-a-scene"], {"layout": "background"}, revision)
    with pytest.raises(TimelineError): svc.set_framing("clip-new", ["a"], {"keyframes": [{"id":"bad","time":16,"x":.5,"y":.5,"zoom":1}]}, revision)


def test_visual_scope_and_evidence_are_required_and_invalidated_after_edit(lab, monkeypatch):
    _, _, svc = lab
    job, token = start_fake_job(svc, monkeypatch)
    detail = svc.tool(job, token, "inspect", {})
    assert [s["id"] for s in detail["scenes"]] == ["a"]
    rev = detail["revision"]
    with pytest.raises(TimelineError): svc.tool(job, "wrong-token", "inspect", {})
    with pytest.raises(TimelineError): svc.tool(job, token, "view", {"scene_id":"b","revision":rev})
    with pytest.raises(TimelineError, match="View the latest"):
        svc.tool(job, token, "review", {"scene_id":"a","revision":rev,"status":"checked","note":"looks good"})
    monkeypatch.setattr(svc, "sheet", lambda *args: "jpeg-test")
    svc.tool(job, token, "view", {"scene_id":"a","revision":rev})
    svc.tool(job, token, "review", {"scene_id":"a","revision":rev,"status":"checked","note":"clear subject"})
    assert svc.inspect("clip-new")["scenes"][0]["review"] == "checked"
    result = svc.tool(job, token, "set", {"scene_id":"a","revision":rev,"framing":{"layout":"background"}})
    assert svc.inspect("clip-new")["scenes"][0]["review"] == "unreviewed"
    with pytest.raises(TimelineError, match="View the latest"):
        svc.tool(job, token, "review", {"scene_id":"a","revision":result["revision"],"status":"checked","note":"old proof"})
    svc.db.execute("UPDATE portrait_jobs SET cancel_requested=1 WHERE id=?", (job,))
    with pytest.raises(TimelineError): svc.tool(job, token, "inspect", {})


def test_manual_batch_edit_and_restore_are_explicit_and_revision_checked(lab):
    client, _, svc = lab
    _, _, before, rev = svc.context("clip-new")
    response = client.post("/api/portrait/clips/clip-new/framing", json={"scene_ids":["a","b"],"framing":{"layout":"background"},"revision":rev})
    assert response.status_code == 200
    assert all(s["layout"] == "background" for s in svc.inspect("clip-new")["scenes"])
    job = svc.jobs()["jobs"][0]
    assert job["kind"] == "manual"
    assert client.post(f"/api/portrait/jobs/{job['id']}/restore",json={"revision":rev}).status_code == 409
    response = client.post(f"/api/portrait/jobs/{job['id']}/restore",json={"revision":rev+1})
    assert response.status_code == 200
    assert svc.context("clip-new")[2] == before


def test_queue_holds_work_and_cancelled_job_never_calls_model(lab, monkeypatch):
    _, _, svc = lab
    called=[]
    async def fake(*args): called.append(True)
    monkeypatch.setattr(svc, "_direct", fake)
    svc.paused = True
    job = svc.queue("clip-new", "direct", ["a"], "http://127.0.0.1:9999/api")
    time.sleep(.05)
    assert svc.job(job["id"])["status"] == "queued"
    svc.db.execute("UPDATE portrait_jobs SET cancel_requested=1 WHERE id=?", (job["id"],))
    for _ in range(20):
        if svc.job(job["id"])["status"] == "cancelled": break
        time.sleep(.05)
    assert svc.job(job["id"])["status"] == "cancelled"
    assert not called


def test_visual_tools_never_expose_final_export_or_arbitrary_timeline_write():
    assert set(VISUAL_TOOLS) == {"portrait_inspect","portrait_view_scene","portrait_set_framing","portrait_review_scene","portrait_track_subject","portrait_focus_subject"}


def test_proof_tool_returns_native_mcp_image_not_json_serialized_image(monkeypatch):
    import asyncio
    import base64
    from backend.app import mcp_server
    from mcp.types import ImageContent, TextContent
    monkeypatch.setattr(mcp_server, "_portrait_tool", lambda *args: {"revision": 2, "image": base64.b64encode(b"jpeg-proof").decode()})
    result = asyncio.run(mcp_server.mcp.call_tool("portrait_view_scene", {"scene_id": "shot-a", "revision": 2}))
    assert isinstance(result[0], TextContent)
    assert isinstance(result[1], ImageContent)
    assert result[1].mimeType == "image/jpeg"
    assert base64.b64decode(result[1].data) == b"jpeg-proof"


def test_proof_sampling_never_shows_deleted_footage():
    scene = {"start": 10, "end": 30}
    samples = proof_times({"cuts": [{"start": 14, "end": 27}]}, scene)
    assert len(samples) == 3
    assert all(10 <= t < 14 or 27 <= t < 30 for t in samples)
    assert proof_times({"cuts": [{"start": 0, "end": 40}]}, scene) == []


def test_visual_click_focus_is_bounded_and_preserves_other_scene(lab, monkeypatch):
    _, _, svc = lab
    job, token = start_fake_job(svc, monkeypatch)
    _, _, before, rev = svc.context("clip-new")
    svc.tool(job, token, "focus", {"scene_id":"a","revision":rev,"x":.8,"y":.3,"zoom":1.1,"lane":"primary"})
    _, _, after, new_rev = svc.context("clip-new")
    assert after["camera_scenes"][0]["crop"]["x"] > .5
    assert after["camera_scenes"][1] == before["camera_scenes"][1]
    with pytest.raises(TimelineError):
        svc.tool(job, token, "focus", {"scene_id":"a","revision":new_rev,"x":50,"y":.3})


def test_similar_shots_are_only_suggestions_and_never_save(lab, monkeypatch, tmp_path):
    from PIL import Image
    _, _, svc = lab
    image = tmp_path / "frame.jpg"
    Image.new("RGB", (80, 45), "green").save(image)
    monkeypatch.setattr(svc,"frame",lambda *args:image)
    _, _, before, rev = svc.context("clip-new")
    result = svc.similar("clip-new","a",rev)
    assert result["matches"] == [{"scene_id":"b","score":1.0}]
    assert svc.context("clip-new")[2] == before
    assert svc.context("clip-new")[3] == rev


def test_legacy_clip_gets_detected_source_shots_without_changing_content(lab, monkeypatch):
    _, ops, svc = lab
    timeline, rev = ops.timeline_service.get_or_create("clip-new")
    timeline["camera_scenes"] = []
    before, _ = ops.timeline_service.save("clip-new",timeline,actor="system",expected_revision=rev)
    job, token = start_fake_job(svc, monkeypatch, ["portrait-whole-clip"])
    monkeypatch.setattr(ops.crop_suggestions,"suggest",lambda *args:{"usable":True,"scenes":[
        {"id":"real-a","start":0,"end":12,"crop":{"x":.2,"y":.5,"zoom":1}},
        {"id":"real-b","start":12,"end":30,"crop":{"x":.8,"y":.5,"zoom":1}},
    ]})
    captured={}
    async def fake_direct(_job,payload): captured.update(payload)
    monkeypatch.setattr(svc,"_direct",fake_direct)
    svc._run(job)
    assert svc.job(job)["status"] == "completed"
    assert captured["scene_ids"] == ["real-a","real-b"]
    after=svc.context("clip-new")[2]
    assert {k:v for k,v in before.items() if k!='camera_scenes'} == {k:v for k,v in after.items() if k!='camera_scenes'}


def test_failed_analysis_does_not_invent_regular_chunks(lab, monkeypatch):
    client, ops, svc = lab
    timeline, rev = ops.timeline_service.get_or_create("clip-new")
    timeline["camera_scenes"] = []
    ops.timeline_service.save("clip-new",timeline,actor="system",expected_revision=rev)
    monkeypatch.setattr(ops.crop_suggestions,"suggest",lambda *args,**kwargs:{"usable":False,"tracking_usable":False})
    CodexAgent(client.app.state.config, ops)._direct_clip("clip-new")
    scenes = svc.context("clip-new")[2]["camera_scenes"]
    assert len(scenes) == 1 and scenes[0]["start"] == 0 and scenes[0]["end"] == 30


def test_camera_director_respects_wide_scene_recommendation(lab, monkeypatch):
    client, ops, svc = lab
    timeline, rev = ops.timeline_service.get_or_create("clip-new")
    timeline["layout"]="center"
    ops.timeline_service.save("clip-new",timeline,actor="system",expected_revision=rev)
    monkeypatch.setattr(ops.crop_suggestions,"suggest",lambda *args,**kwargs:{"usable":True,"tracking_usable":True,"scenes":[{"id":"wide","start":0,"end":30,"recommended_layout":"background","crop":{"x":.5,"y":.5,"zoom":1}}]})
    CodexAgent(client.app.state.config, ops)._direct_clip("clip-new")
    assert svc.context("clip-new")[2]["camera_scenes"][0]["layout"] == "background"


@pytest.mark.parametrize("requested,stored", [(None, "gpt-astra"), ("claude-opus-5-5", "claude-opus"), ("gpt-5.6-sol", "gpt-sol"), ("claude-opus", "claude-opus"), ("made-up", "gpt-astra")])
def test_framing_pass_remembers_the_model_that_asked_for_it(lab, monkeypatch, requested, stored):
    client, _, svc = lab
    monkeypatch.setattr(svc.pool, "submit", lambda *args: None)
    body = {"candidate_id": "clip-new", "kind": "direct", "scene_ids": ["a"], **({"model": requested} if requested else {})}
    queued = client.post("/api/portrait/jobs", json=body).json()
    assert json.loads(svc.job(queued["id"])["payload_json"])["model"] == stored


def test_chat_framing_requests_carry_the_selected_model(monkeypatch):
    from backend.app import mcp_server
    sent = []
    monkeypatch.setattr(mcp_server, "_request", lambda method, path, payload=None, **kwargs: sent.append(payload) or {"id": "job"})
    monkeypatch.delenv("STANLEY_EDITOR_MODEL", raising=False)
    mcp_server.queue_visual_framing("clip")
    monkeypatch.setenv("STANLEY_EDITOR_MODEL", "claude-fable-5-1")
    mcp_server.queue_visual_framing("clip")
    assert "model" not in sent[0] and sent[1]["model"] == "claude-fable-5-1"


def _queued_for(svc, monkeypatch, model):
    monkeypatch.setattr(svc.pool, "submit", lambda *args: None)
    queued = svc.queue("clip-new", "direct", ["a"], "http://127.0.0.1:9999/api", model)
    svc.db.execute("UPDATE portrait_jobs SET status='running' WHERE id=?", (queued["id"],))
    return queued["id"], json.loads(svc.job(queued["id"])["payload_json"])


def test_a_claude_model_runs_its_own_framing_pass_with_only_the_visual_tools(lab, monkeypatch):
    import asyncio
    from backend.app.services import claude_runner
    _, _, svc = lab
    job_id, payload = _queued_for(svc, monkeypatch, "claude-opus-5-5")
    seen = {}
    async def fake_turn(**options):
        seen.update(options)
        yield {"kind": "tool", "id": "1", "name": "portrait_view_scene", "input": {}}
        yield {"kind": "tool_done", "name": "portrait_view_scene", "error": None}
        yield {"kind": "text", "delta": "Checked scene a."}
    async def no_codex(*args): raise AssertionError("a Claude pass must not be handed to Astra")
    monkeypatch.setattr(claude_runner, "stream_turn", fake_turn)
    monkeypatch.setattr(svc, "_direct_codex", no_codex)
    asyncio.run(svc._direct(job_id, payload))
    # The Claude family runs as the CLI's "latest" alias.
    assert seen["model"] == "opus" and seen["allowed_tools"] == VISUAL_TOOLS and seen["resume_id"] is None
    env = seen["mcp_servers"]["stanley"]["env"]
    assert env["STANLEY_PORTRAIT_JOB"] == job_id and env["STANLEY_PORTRAIT_TOKEN"] == payload["token"]
    row = svc.job(job_id)
    assert row["stage"] == "Claude Opus: portrait_view_scene"
    assert json.loads(row["result_json"])["summary"] == "Checked scene a."

    async def refused(**options):
        yield {"kind": "error", "message": "This Claude model needs a newer Claude Code"}
    monkeypatch.setattr(claude_runner, "stream_turn", refused)
    with pytest.raises(TimelineError, match="newer Claude Code"):
        asyncio.run(svc._direct(job_id, payload))


def test_a_gpt_model_runs_its_own_framing_pass(lab, monkeypatch):
    import asyncio
    import openai_codex
    _, _, svc = lab
    started = {}
    class Turn:
        async def stream(self):
            return
            yield
    class Thread:
        async def turn(self, _input): return Turn()
    class FakeCodex:
        def __init__(self, _config): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *_): pass
        async def thread_start(self, **options):
            started.update(options)
            return Thread()
    monkeypatch.setattr(openai_codex, "AsyncCodex", FakeCodex)
    job_id, payload = _queued_for(svc, monkeypatch, "gpt-5.6-sol")
    asyncio.run(svc._direct(job_id, payload))
    assert started["model"] == "gpt-6.1-sol"  # newest Sol, not the pinned 5.6
    assert started["config"]["mcp_servers"]["stanley"]["enabled_tools"] == VISUAL_TOOLS


def test_library_summaries_say_when_each_clip_was_made_not_only_when_it_was_edited(lab):
    _, ops, _ = lab
    made = ops.db.query_one("SELECT created_at FROM clip_candidates WHERE id='clip-new'")["created_at"]
    listed = {item["id"]: item for item in ops.list_candidates(include_building=True)}
    assert made and listed["clip-new"]["created_at"] == made
    ops.db.execute("UPDATE clip_candidates SET updated_at='2099-01-01 00:00:00' WHERE id='clip-new'")
    after = {item["id"]: item for item in ops.list_candidates(include_building=True)}["clip-new"]
    assert after["updated_at"].startswith("2099") and after["created_at"] == made


def test_brand_template_allowed_layouts_blocks_disallowed_ai_split(lab):
    import json
    _, ops, svc = lab
    candidate, _, _, rev = svc.context("clip-new")
    prof = ops.db.query_one("SELECT default_template_id FROM page_profiles WHERE id=?", (candidate["profile_id"],))
    tpl_id = prof["default_template_id"]
    tpl_row = ops.db.query_one("SELECT config_json FROM clip_templates WHERE id=?", (tpl_id,))
    cfg = json.loads(tpl_row["config_json"])
    cfg["layout"]["mode"] = "center"
    cfg["layout"]["allowed_modes"] = ["center", "background"]
    ops.db.execute("UPDATE clip_templates SET config_json=? WHERE id=?", (json.dumps(cfg), tpl_id))

    inspected = svc.inspect("clip-new")
    assert inspected["allowed_layouts"] == ["center", "background"]

    # AI cannot split a frame when split_50_50 is not allowed on the brand template.
    with pytest.raises(TimelineError, match="not allowed on this brand template"):
        svc.set_framing("clip-new", ["a"], {"layout": "split_50_50"}, rev, actor="agent")

    # AI CAN use an allowed layout (Fit / background).
    updated = svc.set_framing("clip-new", ["a"], {"layout": "background"}, rev, actor="agent")
    assert updated["revision"] == rev + 1

    # Human UI override remains permitted.
    manual = svc.set_framing("clip-new", ["a"], {"layout": "split_50_50"}, rev + 1, actor="human_ui")
    assert manual["revision"] == rev + 2
