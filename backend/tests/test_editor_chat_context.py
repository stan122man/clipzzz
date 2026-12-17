import json
import pytest
from fastapi.testclient import TestClient
from backend.app.main import create_app
from backend.app.services.codex_agent import CodexAgent
from backend.tests.test_codex_agent import _config


@pytest.mark.parametrize("case,expected", [("valid",200),("stale",409),("wrong-show",409),("missing",404),("bad-scene",409),("negative-time",422)])
def test_editor_context_checked_before_ai_starts(tmp_path, monkeypatch, case, expected):
    calls = []
    async def chat(self, **kwargs):
        calls.append(kwargs)
        yield 'data: {"type":"done"}\n\n'
    monkeypatch.setattr(CodexAgent, "chat_stream", chat)
    with TestClient(create_app(_config(tmp_path))) as client:
        ops = client.app.state.operations
        ops.db.execute("INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height) VALUES ('source-editor','C:/episode.mp4','episode.mp4','.mp4',10,'editor-sha',60000,1920,1080)")
        ops.db.execute("INSERT INTO transcripts(id,source_id,engine,model,language,text) VALUES ('tr-editor','source-editor','local','test','en','A test phrase')")
        ops.db.execute("INSERT INTO transcript_words(id,transcript_id,ordinal,start_ms,end_ms,text,normalized_text,confidence) VALUES ('word-editor','tr-editor',0,10000,11000,'Test','test',.95)")
        candidate = ops.candidate_service.create_from_transcript_range("source-editor", "profile-stories", 10000, 20000)
        timeline, revision = ops.timeline_service.get_or_create(candidate["id"])
        context = {"candidate_id":candidate["id"], "expected_revision":revision, "source_time":12.5, "clip_time":2.5, "selected_scene_ids":[]}
        payload = {"profile_id":"profile-stories", "message":"Fix this subtitle", "editor_context":context}
        if case == "stale": context["expected_revision"] += 1
        if case == "wrong-show": payload["profile_id"] = "profile-comedy"
        if case == "missing": context["candidate_id"] = "not-real"
        if case == "bad-scene": context["selected_scene_ids"] = ["not-real"]
        if case == "negative-time": context["source_time"] = -1
        response = client.post("/api/agent/codex/chat", json=payload)
        assert response.status_code == expected, response.text
        assert len(calls) == (1 if expected == 200 else 0)
        if calls:
            assert calls[0]["editor_context"] == context
            assert calls[0]["message"] == "Fix this subtitle"
        _, final_revision = ops.timeline_service.get_or_create(candidate["id"])
        assert final_revision == revision
