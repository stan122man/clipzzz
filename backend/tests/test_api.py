from __future__ import annotations

import json
import wave
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app.config import AppConfig
from backend.app.main import create_app
import backend.app.main as main_module


def test_source_picker_returns_real_filename_when_windows_omits_a_space(tmp_path, monkeypatch):
    config = AppConfig(
        data_dir=tmp_path,
        database_path=tmp_path / "source-picker.sqlite",
        cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "outputs",
        frontend_dist=tmp_path / "dist",
        allow_fixture_sidecars=True,
    )
    folder = tmp_path / "travel"
    folder.mkdir()
    selected = folder / "travel .mp4"
    selected.write_bytes(b"finished clip")
    monkeypatch.setattr(main_module, "_select_local_media", lambda: str(folder / "travel.mp4"))

    with TestClient(create_app(config)) as client:
        response = client.post("/api/dialog/select-source")

    assert response.status_code == 200
    assert response.json() == {"path": str(selected.resolve())}


def test_source_picker_cancel_returns_no_path(tmp_path, monkeypatch):
    config = AppConfig(
        data_dir=tmp_path,
        database_path=tmp_path / "source-picker-cancel.sqlite",
        cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "outputs",
        frontend_dist=tmp_path / "dist",
        allow_fixture_sidecars=True,
    )
    monkeypatch.setattr(main_module, "_select_local_media", lambda: None)

    with TestClient(create_app(config)) as client:
        assert client.post("/api/dialog/select-source").json() == {"path": None}


def test_pickers_use_the_real_python_and_keep_unusual_file_names(tmp_path, monkeypatch):
    script = "import json, os; print(json.loads(os.environ['CLIPZZZ_PICKER_PAYLOAD'])['title'], end='')"
    name = "‘CAN’T TIE’ ｜ Épisode 1.mp4"           # not in Windows' code page
    monkeypatch.delenv("PYTHONUTF8", raising=False)
    monkeypatch.delenv("CLIPZZZ_PYTHON_EXE", raising=False)
    assert main_module._run_tk_picker(script, {"title": name}) == name
    monkeypatch.setenv("CLIPZZZ_PYTHON_EXE", main_module.sys.executable)
    monkeypatch.setattr(main_module.sys, "executable", str(tmp_path / "Clipzzz.exe"))   # must never be started
    assert main_module._run_tk_picker(script, {"title": name}) == name


def test_pickers_ignore_another_programs_window_toolkit(monkeypatch):
    monkeypatch.setenv("TCL_LIBRARY", r"C:\OtherApp\tcl8.5")
    monkeypatch.setenv("TK_LIBRARY", r"C:\OtherApp\tk8.5")
    script = "import os; print(os.environ.get('TCL_LIBRARY'), os.environ.get('TK_LIBRARY'), end='')"
    assert main_module._run_tk_picker(script, {}) == "None None"


def test_editor_media_library_imports_only_picker_selected_files(tmp_path, monkeypatch):
    config = AppConfig(
        data_dir=tmp_path,
        database_path=tmp_path / "media-library.sqlite",
        cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "outputs",
        frontend_dist=tmp_path / "dist",
        allow_fixture_sidecars=True,
    )
    selected = tmp_path / "My supporting image!.png"
    selected.write_bytes(b"fake-png")
    monkeypatch.setattr(main_module, "_select_local_editor_media", lambda: str(selected))

    with TestClient(create_app(config)) as client:
        assert client.get("/api/editor-media").json() == []
        imported = client.post("/api/dialog/import-editor-media")
        assert imported.status_code == 200
        payload = imported.json()
        assert payload["cancelled"] is False
        assert payload["asset"]["name"] == "My-supporting-image.png"
        assert payload["asset"]["kind"] == "image"
        assert Path(payload["asset"]["asset"]).read_bytes() == b"fake-png"
        listed = client.get("/api/editor-media").json()
        assert [item["name"] for item in listed] == ["My-supporting-image.png"]
        served = client.get(listed[0]["url"])
        assert served.status_code == 200
        assert served.content == b"fake-png"


def test_editor_media_picker_cancel_does_not_change_library(tmp_path, monkeypatch):
    config = AppConfig(
        data_dir=tmp_path,
        database_path=tmp_path / "media-cancel.sqlite",
        cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "outputs",
        frontend_dist=tmp_path / "dist",
        allow_fixture_sidecars=True,
    )
    monkeypatch.setattr(main_module, "_select_local_editor_media", lambda: None)
    with TestClient(create_app(config)) as client:
        assert client.post("/api/dialog/import-editor-media").json() == {"cancelled": True}
        assert client.get("/api/editor-media").json() == []


def test_editor_media_drag_upload_streams_into_the_bounded_library(tmp_path):
    config = AppConfig(
        data_dir=tmp_path, database_path=tmp_path / "media-upload.sqlite", cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "outputs", frontend_dist=tmp_path / "dist", allow_fixture_sidecars=True,
    )
    with TestClient(create_app(config)) as client:
        response = client.post("/api/editor-media/upload", params={"filename": "Tree shot!!.webp"}, content=b"webp-bytes", headers={"content-type": "application/octet-stream"})
        assert response.status_code == 200
        asset = response.json()["asset"]
        assert asset["name"] == "Tree-shot.webp"
        assert Path(asset["asset"]).read_bytes() == b"webp-bytes"
        assert not list((config.cache_dir / "broll").glob("*.partial"))
        assert client.post("/api/editor-media/upload", params={"filename": "bad.exe"}, content=b"bad").status_code == 400


def test_voiceover_route_uses_only_bounded_local_generation_inputs(tmp_path, monkeypatch):
    config = AppConfig(
        data_dir=tmp_path, database_path=tmp_path / "voiceover.sqlite", cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "outputs", frontend_dist=tmp_path / "dist", allow_fixture_sidecars=True,
    )
    captured = {}
    monkeypatch.setattr(main_module, "_generate_voiceover", lambda cache, script, voice, stability: captured.update({"cache": cache, "script": script, "voice": voice, "stability": stability}) or {"name": "voice.wav", "kind": "audio"})
    with TestClient(create_app(config)) as client:
        response = client.post("/api/voiceover/generate", json={"script": "Here is the hook.", "voice": "Microsoft George", "stability": .6})
        assert response.status_code == 200
        assert response.json()["asset"]["name"] == "voice.wav"
        assert captured == {"cache": config.cache_dir, "script": "Here is the hook.", "voice": "Microsoft George", "stability": .6}
        assert client.post("/api/voiceover/generate", json={"script": "x", "voice": "Untrusted.exe", "stability": .5}).status_code == 422


def test_auto_sfx_route_generates_a_real_bounded_wave_file(tmp_path):
    config = AppConfig(
        data_dir=tmp_path, database_path=tmp_path / "sfx.sqlite", cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "outputs", frontend_dist=tmp_path / "dist", allow_fixture_sidecars=True,
    )
    with TestClient(create_app(config)) as client:
        response = client.post("/api/sfx/generate", json={"style": "whoosh"})
        assert response.status_code == 200
        asset = response.json()["asset"]
        path = Path(asset["asset"])
        assert path.is_file() and path.suffix == ".wav"
        with wave.open(str(path), "rb") as rendered:
            assert rendered.getnchannels() == 1
            assert rendered.getframerate() == 44_100
            assert rendered.getnframes() / rendered.getframerate() == pytest.approx(.62, abs=.01)
        assert client.post("/api/sfx/generate", json={"style": "run-a-command"}).status_code == 422


def test_music_catalogue_generates_cached_royalty_free_loops(tmp_path):
    config = AppConfig(
        data_dir=tmp_path, database_path=tmp_path / "music.sqlite", cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "outputs", frontend_dist=tmp_path / "dist", allow_fixture_sidecars=True,
    )
    with TestClient(create_app(config)) as client:
        response = client.get("/api/music/catalog")
        assert response.status_code == 200
        tracks = response.json()
        assert len(tracks) == 6
        assert {track["category"] for track in tracks} == {"Ambient", "Cinematic", "Comedy", "Upbeat"}
        first = tracks[0]
        path = Path(first["asset"])
        assert not path.exists() and path.parent == config.cache_dir / "music"
        served = client.get(first["url"])
        assert served.status_code == 200 and served.headers["content-type"].startswith("audio/wav")
        assert path.is_file()
        with wave.open(str(path), "rb") as rendered:
            assert rendered.getnchannels() == 1
            assert rendered.getframerate() == 22_050
            assert rendered.getnframes() / rendered.getframerate() == pytest.approx(16.0, abs=.01)
        assert client.get("/api/music/../secret.wav").status_code == 404
        prepared = client.post("/api/music/quiet-focus/prepare")
        assert prepared.status_code == 200 and Path(prepared.json()["asset"]["asset"]).is_file()
        assert client.post("/api/music/not-a-track/prepare").status_code == 404
        again = client.get("/api/music/catalog").json()
        assert again[0]["asset"] == first["asset"]


def test_health_and_bootstrap(tmp_path):
    config = AppConfig(
        data_dir=tmp_path,
        database_path=tmp_path / "test.sqlite",
        cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "outputs",
        frontend_dist=tmp_path / "dist",
        allow_fixture_sidecars=True,
    )
    with TestClient(create_app(config)) as client:
        health = client.get("/api/health")
        assert health.status_code == 200
        assert health.json()["status"] == "ok"
        assert health.headers["x-frame-options"] == "DENY"
        assert "frame-ancestors 'none'" in health.headers["content-security-policy"]
        assert health.headers["x-content-type-options"] == "nosniff"
        preflight = client.options(
            "/api/health",
            headers={"Origin": "http://127.0.0.1:5173", "Access-Control-Request-Method": "GET"},
        )
        assert preflight.headers["access-control-allow-origin"] == "http://127.0.0.1:5173"
        # Only the app's own page may call the API: not another local tool on
        # its own port, not a website, not a sandboxed page.
        for foreign in ("http://127.0.0.1:8189", "https://example.com", "null"):
            assert client.get("/api/health", headers={"Origin": foreign}).status_code == 403
            assert client.post("/api/storage/playback/clean", headers={"Origin": foreign}).status_code == 403
        assert client.post("/api/storage/playback/clean", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
        assert client.post("/api/storage/playback/clean", headers={"Sec-Fetch-Site": "same-site"}).status_code == 403
        # The app's own window (same origin as the server) and header-less
        # clients such as the agents' MCP bridge still get through.
        assert client.get("/api/health", headers={"Origin": "http://testserver"}).status_code == 200
        assert client.get("/api/health").status_code == 200
        assert client.get("/api/health", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
        assert client.put(
            "/api/preferences/active-profile", json={"profile_id": "profile-comedy"},
            headers={"Origin": "http://testserver", "Sec-Fetch-Site": "same-origin"},
        ).status_code == 200
        bootstrap = client.get("/api/bootstrap")
        assert bootstrap.status_code == 200
        assert bootstrap.json()["profiles"][0]["id"] == "profile-comedy"
        assert any(profile["id"] == "profile-stories" for profile in bootstrap.json()["profiles"])
        assert any(template["id"] == "template-comic-clean-pop" for template in bootstrap.json()["templates"])
        assert any(template["id"] == "template-stories-gold-fade" for template in bootstrap.json()["templates"])
        assert bootstrap.json()["capabilities"]["fixture_sidecars"] is True
        assert bootstrap.json()["active_profile_id"] == "profile-comedy"
        remembered_profile = client.put(
            "/api/preferences/active-profile", json={"profile_id": "profile-stories"}
        )
        assert remembered_profile.status_code == 200
        assert remembered_profile.json() == {"active_profile_id": "profile-stories", "remembered": True}
        assert client.get("/api/bootstrap").json()["active_profile_id"] == "profile-stories"
        assert client.put(
            "/api/preferences/active-profile", json={"profile_id": "missing-profile"}
        ).status_code == 400
        assert client.get("/api/bootstrap").json()["active_profile_id"] == "profile-stories"
        client.app.state.operations.db.execute(
            "UPDATE app_preferences SET value='removed-profile' WHERE key='active_profile_id'"
        )
        assert client.get("/api/bootstrap").json()["active_profile_id"] == "profile-comedy"
        assert client.get("/api/bootstrap").json()["active_source_id"] is None
        client.app.state.operations.db.execute(
            """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height)
               VALUES ('source-last','C:\\missing\\last.mp4','last.mp4','.mp4',10,'last-source-hash',10000,1920,1080)"""
        )
        remembered_source = client.put(
            "/api/preferences/active-source", json={"source_id": "source-last"}
        )
        assert remembered_source.status_code == 200
        assert remembered_source.json() == {"active_source_id": "source-last", "remembered": True}
        assert client.get("/api/bootstrap").json()["active_source_id"] == "source-last"
        assert client.put(
            "/api/preferences/active-source", json={"source_id": "missing-source"}
        ).status_code == 400
        assert client.get("/api/bootstrap").json()["active_source_id"] == "source-last"
        client.app.state.operations.db.execute(
            "UPDATE app_preferences SET value='removed-source' WHERE key='active_source_id'"
        )
        assert client.get("/api/bootstrap").json()["active_source_id"] is None

        empty_draft = client.get(
            "/api/preferences/agent-draft", params={"profile_id": "profile-comedy"}
        )
        assert empty_draft.status_code == 200
        assert empty_draft.json() == {
            "profile_id": "profile-comedy", "text": "", "updated_at": None
        }
        saved_draft = client.put(
            "/api/preferences/agent-draft",
            json={"profile_id": "profile-comedy", "text": "Make the captions calmer"},
        )
        assert saved_draft.json() == {
            "profile_id": "profile-comedy",
            "text": "Make the captions calmer",
            "remembered": True,
        }
        restored_draft = client.get(
            "/api/preferences/agent-draft", params={"profile_id": "profile-comedy"}
        ).json()
        assert restored_draft["text"] == "Make the captions calmer"
        assert restored_draft["updated_at"]
        assert client.get(
            "/api/preferences/agent-draft", params={"profile_id": "profile-stories"}
        ).json()["text"] == ""
        cleared_draft = client.put(
            "/api/preferences/agent-draft",
            json={"profile_id": "profile-comedy", "text": ""},
        )
        assert cleared_draft.json()["remembered"] is False
        assert client.get(
            "/api/preferences/agent-draft", params={"profile_id": "profile-comedy"}
        ).json()["text"] == ""
        assert client.get(
            "/api/preferences/agent-draft", params={"profile_id": "missing-profile"}
        ).status_code == 400
        assert client.put(
            "/api/preferences/agent-draft",
            json={"profile_id": "profile-comedy", "text": "x" * 4001},
        ).status_code == 422
        empty_agent_template = client.get(
            "/api/preferences/agent-template",
            params={"profile_id": "profile-comedy"},
        )
        assert empty_agent_template.status_code == 200
        assert empty_agent_template.json() == {
            "profile_id": "profile-comedy",
            "template_id": None,
            "updated_at": None,
        }
        saved_agent_template = client.put(
            "/api/preferences/agent-template",
            json={
                "profile_id": "profile-comedy",
                "template_id": "template-comic-clean-pop",
            },
        )
        assert saved_agent_template.json() == {
            "profile_id": "profile-comedy",
            "template_id": "template-comic-clean-pop",
            "remembered": True,
        }
        restored_agent_template = client.get(
            "/api/preferences/agent-template",
            params={"profile_id": "profile-comedy"},
        ).json()
        assert restored_agent_template["template_id"] == "template-comic-clean-pop"
        assert restored_agent_template["updated_at"]
        assert client.get(
            "/api/preferences/agent-template", params={"profile_id": "profile-stories"}
        ).json()["template_id"] is None
        assert client.put(
            "/api/preferences/agent-template",
            json={"profile_id": "profile-stories", "template_id": "template-comic-clean-pop"},
        ).status_code == 400
        assert client.put(
            "/api/preferences/agent-template",
            json={"profile_id": "profile-comedy", "template_id": "missing-template"},
        ).status_code == 400
        assert client.get(
            "/api/preferences/agent-template", params={"profile_id": "missing-profile"}
        ).status_code == 400
        assert client.get("/api/health", headers={"Host": "example.test"}).status_code == 400

        profile_id = "profile-comedy"
        remembered = client.post(
            f"/api/profiles/{profile_id}/dictionary",
            json={"incorrect": "Chain  Winter", "replacement": "Jamie Winter"},
        )
        assert remembered.status_code == 200
        assert remembered.json()["incorrect"] == "chain winter"
        entry_id = remembered.json()["id"]
        entries = client.get(f"/api/profiles/{profile_id}/dictionary")
        assert any(item["id"] == entry_id for item in entries.json())
        assert client.delete(f"/api/profiles/{profile_id}/dictionary/{entry_id}").json() == {"deleted": True}

        templates = client.get(f"/api/templates?profile_id={profile_id}")
        assert templates.status_code == 200
        assert templates.json()[0]["id"] == "template-comic-clean-pop"
        template = templates.json()[0]
        template["name"] = "Comic Custom"
        template["config"]["captions"]["font_family"] = "Impact"
        updated = client.put(f"/api/templates/{template['id']}", json={"name": template["name"], "config": template["config"]})
        assert updated.status_code == 200
        assert updated.json()["config"]["captions"]["font_family"] == "Impact"
        copied = client.post(f"/api/templates/{template['id']}/duplicate", json={"name": "Comic Alternate", "make_default": True})
        assert copied.status_code == 200
        assert copied.json()["id"] != template["id"]
        created_profile = client.post("/api/profiles", json={"name": "Debate", "base_profile_id": profile_id})
        assert created_profile.status_code == 200
        assert created_profile.json()["name"] == "Debate"
        assert created_profile.json()["default_template_id"]
        presets = client.get("/api/profile-presets")
        assert presets.status_code == 200
        assert {item["id"] for item in presets.json()} == {"comedy", "stories-gold-story", "debate", "field-notes", "deep-dive", "stand-up-comedy", "podcast-clips"}
        stories_preset = next(item for item in presets.json() if item["id"] == "stories-gold-story")
        assert stories_preset["summary"] == {"font": "Georgia", "animation": "fade", "format": "portrait_9_16", "layout": "center", "quality": 19, "font_size": 70.0, "primary_color": "#FFF7DD", "highlight_color": "#D7B45A", "outline_color": "#17120A", "uppercase": False, "vertical_position": 76.0}
        preset_profile = client.post("/api/profiles", json={"name": "Research Notes", "preset_id": "deep-dive"})
        assert preset_profile.status_code == 200
        assert preset_profile.json()["config"]["preferred_duration"]["target_seconds"] == 90
        cross_page = client.post(
            "/api/templates/template-stories-gold-fade/copy-to-profile",
            json={"target_profile_id": preset_profile.json()["id"], "name": "Stories Gold Reference", "make_default": False},
        )
        assert cross_page.status_code == 200
        assert cross_page.json()["profile_id"] == preset_profile.json()["id"]
        assert cross_page.json()["config"]["captions"]["animation"] == "fade"
        comic_profile = next(item for item in bootstrap.json()["profiles"] if item["id"] == profile_id)
        rule_config = comic_profile["config"]
        rule_config["preferred_duration"]["target_seconds"] = 65
        updated_rules = client.put(f"/api/profiles/{profile_id}/config", json={"config": rule_config})
        assert updated_rules.status_code == 200
        assert updated_rules.json()["config"]["preferred_duration"]["target_seconds"] == 65

        client.app.state.operations.db.execute(
            """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height)
            VALUES ('src-pause-api','C:/pause.mp4','pause.mp4','.mp4',1,'pause-api-hash',10000,1920,1080)"""
        )
        client.app.state.operations.db.execute(
            """INSERT INTO processing_jobs(id,source_id,kind,status,payload_json)
            VALUES ('job-pause-api','src-pause-api','process_source','queued',?)""",
            ('{"profile_id":"profile-comedy"}',),
        )
        paused_job = client.post("/api/jobs/job-pause-api/pause")
        assert paused_job.status_code == 200
        assert paused_job.json()["status"] == "paused"
        assert client.get("/api/jobs/job-pause-api").json()["status"] == "paused"
        cancelled_paused_job = client.post("/api/jobs/job-pause-api/cancel")
        assert cancelled_paused_job.status_code == 200
        assert cancelled_paused_job.json()["status"] == "cancelled"

        for candidate_id, candidate_profile, title in (("agent-comic", profile_id, "Comic explanation"), ("agent-stories", "profile-stories", "Stories explanation")):
            client.app.state.operations.db.execute(
                """INSERT INTO clip_candidates(
                id,source_id,profile_id,start_ms,end_ms,original_start_ms,original_end_ms,title,transcript_excerpt,
                overall_score,hook_score,clarity_score,payoff_score,context_score,relevance_score,rationale,warnings_json,status)
                VALUES (?, 'src-pause-api', ?, 0, 8000, 0, 8000, ?, 'words', 82, 90, 80, 75, 78, 86,
                'Strong hook and complete payoff.', '["Ending may need more reaction"]', 'new')""",
                (candidate_id, candidate_profile, title),
            )
        before_decisions = len(client.app.state.operations.db.query_all("SELECT id FROM review_decisions"))
        queue_response = client.post("/api/agent/command", json={"text": "Show my review queue", "profile_id": profile_id})
        assert queue_response.status_code == 200
        assert [item["id"] for item in queue_response.json()["review_queue"]] == ["agent-comic"]
        assert queue_response.json()["review_queue_passage_count"] == 1
        assert "1 distinct passage" in queue_response.json()["message"]
        explanation = client.post("/api/agent/command", json={"text": "Explain why this clip was selected", "profile_id": profile_id, "candidate_id": "agent-comic"})
        assert explanation.status_code == 200
        assert explanation.json()["candidate_explanation"]["overall_score"] == 82
        assert explanation.json()["candidate_explanation"]["rationale"] == "Strong hook and complete payoff."
        assert explanation.json()["requires_confirmation"] is False
        missing_context = client.post("/api/agent/command", json={"text": "Explain this clip", "profile_id": profile_id})
        assert "Open a clip first" in missing_context.json()["message"]

        # The shared review queue is page-scopeable and resumes unfinished clips before untouched suggestions.
        client.app.state.operations.db.execute("UPDATE clip_candidates SET status='reviewing' WHERE id='agent-comic'")
        client.app.state.operations.db.execute(
            """INSERT INTO clip_candidates(
            id,source_id,profile_id,start_ms,end_ms,original_start_ms,original_end_ms,title,transcript_excerpt,
            overall_score,hook_score,clarity_score,payoff_score,context_score,relevance_score,rationale,warnings_json,status)
            VALUES ('agent-comic-new', 'src-pause-api', ?, 1000, 7000, 1000, 7000, 'Untouched suggestion',
            'more words', 99, 99, 99, 99, 99, 99, 'High score but not started.', '[]', 'new')""",
            (profile_id,),
        )
        scoped_queue = client.get(f"/api/candidates?profile_id={profile_id}")
        assert scoped_queue.status_code == 200
        assert [item["id"] for item in scoped_queue.json()][:2] == ["agent-comic", "agent-comic-new"]
        assert all(item["profile_id"] == profile_id for item in scoped_queue.json())
        assert not any(item["id"] == "agent-stories" for item in scoped_queue.json())
        assert scoped_queue.json()[0]["overlap_primary"] is True
        assert scoped_queue.json()[0]["overlap_group_size"] == 2
        assert scoped_queue.json()[1]["overlap_group_id"] == "agent-comic"
        assert scoped_queue.json()[1]["overlap_primary"] is False

        # Agent chat may create a draft render only for the open clip on the selected page.
        # Keep this API test deterministic by recording the job without starting ffmpeg.
        client.app.state.operations.jobs.submit_export = lambda export_id, job_id: None
        draft_timeline, draft_revision = client.app.state.operations.timeline_service.get_or_create("agent-comic")
        draft_timeline["export"]["quality"] = 27
        client.app.state.operations.timeline_service.save(
            "agent-comic", draft_timeline, "human_ui", draft_revision, "Template-quality contract test",
        )
        candidate_status = client.app.state.operations.db.query_one(
            "SELECT status FROM clip_candidates WHERE id='agent-comic'"
        )["status"]
        exports_before = len(client.app.state.operations.db.query_all("SELECT id FROM exports"))
        draft = client.post(
            "/api/agent/command",
            json={"text": "Queue a draft export of this clip", "profile_id": profile_id, "candidate_id": "agent-comic"},
        )
        assert draft.status_code == 200
        assert draft.json()["draft_only"] is True
        assert draft.json()["requires_confirmation"] is False
        assert draft.json()["job"]["status"] == "queued"
        assert draft.json()["job"]["profile_id"] == profile_id
        assert "stays in your library" in draft.json()["message"]
        export_rows = client.app.state.operations.db.query_all(
            "SELECT candidate_id,is_draft,status,settings_json FROM exports ORDER BY created_at"
        )
        assert len(export_rows) == exports_before + 1
        assert export_rows[-1]["candidate_id"] == "agent-comic"
        assert export_rows[-1]["is_draft"] == 1
        assert json.loads(export_rows[-1]["settings_json"])["quality"] == 27
        assert not client.app.state.operations.db.query_all("SELECT id FROM exports WHERE is_draft=0")
        assert client.app.state.operations.db.query_one(
            "SELECT status FROM clip_candidates WHERE id='agent-comic'"
        )["status"] == candidate_status

        revision_count_before = client.app.state.operations.db.query_one(
            """SELECT COUNT(*) AS count FROM timeline_revisions r JOIN edit_timelines t ON t.id=r.timeline_id
            WHERE t.candidate_id='agent-comic'"""
        )["count"]
        comparison = client.get("/api/candidates/agent-comic/versions/compare")
        assert comparison.status_code == 200
        assert comparison.json()["read_only"] is True
        assert comparison.json()["from_version"]["revision"] == 1
        assert comparison.json()["to_version"]["revision"] == 2
        assert [change["kind"] for change in comparison.json()["changes"]] == ["export"]
        assert client.app.state.operations.db.query_one(
            """SELECT COUNT(*) AS count FROM timeline_revisions r JOIN edit_timelines t ON t.id=r.timeline_id
            WHERE t.candidate_id='agent-comic'"""
        )["count"] == revision_count_before
        missing_version = client.get("/api/candidates/agent-comic/versions/compare?to_revision=99")
        assert missing_version.status_code == 400
        assert "revision was not found" in missing_version.json()["detail"]

        # A vague or profile-mismatched export request must never widen into a final export.
        plain_export = client.post(
            "/api/agent/command",
            json={"text": "Export this clip", "profile_id": profile_id, "candidate_id": "agent-comic"},
        )
        assert "only queue a draft" in plain_export.json()["message"]
        wrong_page = client.post(
            "/api/agent/command",
            json={"text": "Queue a draft render of this clip", "profile_id": "profile-stories", "candidate_id": "agent-comic"},
        )
        assert "not available in the selected page" in wrong_page.json()["message"]
        missing_draft_context = client.post(
            "/api/agent/command",
            json={"text": "Queue a draft export of this clip", "profile_id": profile_id},
        )
        assert "Open a clip first" in missing_draft_context.json()["message"]
        assert len(client.app.state.operations.db.query_all("SELECT id FROM exports")) == exports_before + 1
        assert len(client.app.state.operations.db.query_all("SELECT id FROM review_decisions")) == before_decisions


def test_episode_library_lists_every_nested_show_file_without_importing_it(tmp_path):
    library = tmp_path / "episodes"
    farm = library / "field notes"
    nested = farm / "season 5"
    cats = library / "studio team"
    travel = library / "travel"
    nested.mkdir(parents=True)
    cats.mkdir(parents=True)
    travel.mkdir(parents=True)
    first = farm / "Field.Notes.S05E01.mkv"
    second = nested / "Field.Notes.S05E02.mp4"
    first.write_bytes(b"farm-one")
    second.write_bytes(b"farm-two")
    (cats / "Studio.Team.S01E01.mkv").write_bytes(b"cats-one")
    (farm / "notes.txt").write_text("not video", encoding="utf-8")
    config = AppConfig(
        data_dir=tmp_path,
        database_path=tmp_path / "episode-library.sqlite",
        cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "outputs",
        frontend_dist=tmp_path / "dist",
        episode_library_dir=library,
        show_set="starter",
        retire_demo_content=True,
    )

    with TestClient(create_app(config)) as client:
        db = client.app.state.operations.db
        bootstrap_profiles = client.get("/api/bootstrap").json()["profiles"]
        travel_profile = next(profile for profile in bootstrap_profiles if profile["name"] == "Travel")
        assert travel_profile["id"] == "show-folder-travel"
        assert travel_profile["default_template_id"] == "template-folder-travel-default"
        db.execute(
            """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height,status)
               VALUES ('source-farm-one',?,?,?,?,?,60000,1920,1080,'ready')""",
            (str(first.resolve()), first.name, first.suffix, first.stat().st_size, "library-hash-one"),
        )
        db.execute(
            "INSERT INTO transcripts(id,source_id,engine,text) VALUES ('transcript-farm-one','source-farm-one','fixture','hello')"
        )

        response = client.get("/api/episode-library", params={"profile_id": "show-folder-field-notes"})
        assert response.status_code == 200
        payload = response.json()
        assert payload["available"] is True
        assert payload["read_only"] is True
        assert payload["episode_count"] == 2
        assert payload["imported_count"] == 1
        assert [item["name"] for item in payload["episodes"]] == [first.name, second.name]
        assert payload["episodes"][0] == {
            "name": first.name,
            "path": str(first.resolve()),
            "category": "field notes",
            "extension": ".mkv",
            "size_bytes": first.stat().st_size,
            "imported": True,
            "source_id": "source-farm-one",
            "status": "ready",
            "transcript_ready": True,
        }
        assert payload["episodes"][1]["imported"] is False
        assert payload["episodes"][1]["status"] == "not_imported"
        assert db.query_one("SELECT COUNT(*) AS count FROM sources")["count"] == 1

        all_pages = client.get("/api/episode-library").json()
        assert all_pages["episode_count"] == 3
        assert {category["name"] for category in all_pages["categories"]} == {"studio team", "field notes", "travel"}
        assert next(category for category in all_pages["categories"] if category["name"] == "travel")["profile_id"] == "show-folder-travel"


def test_template_rollout_is_profile_scoped_reversible_and_keeps_clips_available(tmp_path):
    config = AppConfig(
        data_dir=tmp_path,
        database_path=tmp_path / "rollout.sqlite",
        cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "outputs",
        frontend_dist=tmp_path / "dist",
    )
    with TestClient(create_app(config)) as client:
        operations = client.app.state.operations
        operations.db.execute(
            """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height)
            VALUES ('src-rollout','C:/rollout.mp4','rollout.mp4','.mp4',1,'rollout-hash',60000,1920,1080)"""
        )
        for candidate_id, profile_id, status in (
            ("clip-rollout-new", "profile-comedy", "new"),
            ("clip-rollout-approved", "profile-comedy", "new"),
            ("clip-rollout-rejected", "profile-comedy", "rejected"),
            ("clip-rollout-stories", "profile-stories", "new"),
        ):
            operations.db.execute(
                """INSERT INTO clip_candidates(
                id,source_id,profile_id,start_ms,end_ms,original_start_ms,original_end_ms,title,transcript_excerpt,
                overall_score,hook_score,clarity_score,payoff_score,context_score,relevance_score,rationale,warnings_json,status)
                VALUES (?, 'src-rollout', ?, 0, 8000, 0, 8000, ?, 'words', 80, 80, 80, 80, 80, 80,
                'rules', '[]', ?)""",
                (candidate_id, profile_id, candidate_id, status),
            )

        operations.timeline_service.get_or_create("clip-rollout-approved")
        operations.timeline_service.set_review_status("clip-rollout-approved", "approved", "human_ui")
        decisions_before = len(operations.db.query_all("SELECT id FROM review_decisions"))
        rollout_template = operations.copy_template_to_profile(
            "template-stories-gold-fade", "profile-comedy", "Gold existing clips"
        )

        preview = client.post(
            f"/api/templates/{rollout_template['id']}/rollout-preview",
            json={"statuses": ["new", "reviewing", "approved"]},
        )
        assert preview.status_code == 200
        assert preview.json()["candidate_count"] == 2
        assert preview.json()["status_counts"] == {"new": 1, "reviewing": 0, "approved": 1}
        assert preview.json()["approved_return_to_review"] == 0
        assert "caption_text" in preview.json()["preserves"]

        applied = client.post(
            f"/api/templates/{rollout_template['id']}/apply-to-clips",
            json={"statuses": ["new", "approved"]},
        )
        assert applied.status_code == 200
        assert applied.json()["updated"] == 2
        assert applied.json()["returned_to_review"] == 0
        assert operations.db.query_one(
            "SELECT status FROM clip_candidates WHERE id='clip-rollout-approved'"
        )["status"] == "approved"
        assert operations.db.query_one(
            "SELECT status FROM clip_candidates WHERE id='clip-rollout-rejected'"
        )["status"] == "rejected"
        assert operations.db.query_one(
            "SELECT status FROM clip_candidates WHERE id='clip-rollout-stories'"
        )["status"] == "new"
        assert len(operations.db.query_all("SELECT id FROM review_decisions")) == decisions_before
        assert not operations.db.query_all("SELECT id FROM exports")
        for candidate_id in ("clip-rollout-new", "clip-rollout-approved"):
            timeline = operations.db.query_one(
                "SELECT data_json FROM edit_timelines WHERE candidate_id=?", (candidate_id,)
            )
            assert rollout_template["id"] in timeline["data_json"]
            assert len(operations.db.query_all(
                """SELECT r.id FROM timeline_revisions r JOIN edit_timelines t ON t.id=r.timeline_id
                WHERE t.candidate_id=?""", (candidate_id,)
            )) == 2

        bootstrap_candidates = {
            item["id"]: item for item in client.get("/api/bootstrap").json()["candidates"]
        }
        for candidate_id in ("clip-rollout-new", "clip-rollout-approved"):
            assert bootstrap_candidates[candidate_id]["template_id"] == rollout_template["id"]
            assert bootstrap_candidates[candidate_id]["template_name"] == "Gold existing clips"
        assert bootstrap_candidates["clip-rollout-rejected"]["template_id"] is None

        scoped_by_template = client.get(
            f"/api/candidates?profile_id=profile-comedy&template_id={rollout_template['id']}"
        )
        assert scoped_by_template.status_code == 200
        assert {item["id"] for item in scoped_by_template.json()} == {"clip-rollout-new", "clip-rollout-approved"}
        assert all(item["template_name"] == "Gold existing clips" for item in scoped_by_template.json())
        assert [item["id"] for item in client.get(
            "/api/candidates?profile_id=profile-comedy&template_id=unassigned"
        ).json()] == ["clip-rollout-rejected"]

        read_only_counts = {
            table: operations.db.query_one(f"SELECT COUNT(*) AS count FROM {table}")["count"]
            for table in ("edit_timelines", "timeline_revisions", "review_decisions", "exports", "agent_plans")
        }
        agent_queue = client.post("/api/agent/command", json={
            "text": "Show the review queue for the selected template",
            "profile_id": "profile-comedy",
            "template_id": rollout_template["id"],
        })
        assert agent_queue.status_code == 200
        assert {item["id"] for item in agent_queue.json()["review_queue"]} == {"clip-rollout-new", "clip-rollout-approved"}
        assert "using Gold existing clips" in agent_queue.json()["message"]
        assert agent_queue.json()["requires_confirmation"] is False
        assert read_only_counts == {
            table: operations.db.query_one(f"SELECT COUNT(*) AS count FROM {table}")["count"]
            for table in read_only_counts
        }

        repeated = client.post(
            f"/api/templates/{rollout_template['id']}/apply-to-clips",
            json={"statuses": ["new", "reviewing"]},
        )
        assert repeated.json()["updated"] == 0
        assert repeated.json()["unchanged"] == 1
        invalid = client.post(
            f"/api/templates/{rollout_template['id']}/rollout-preview",
            json={"statuses": ["exported"]},
        )
        assert invalid.status_code == 400


def test_agent_template_rollout_freezes_scope_and_requires_human_confirmation(tmp_path):
    config = AppConfig(
        data_dir=tmp_path,
        database_path=tmp_path / "agent-template.sqlite",
        cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "outputs",
        frontend_dist=tmp_path / "dist",
    )
    with TestClient(create_app(config)) as client:
        operations = client.app.state.operations
        operations.db.execute(
            """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height)
            VALUES ('src-agent-template','C:/agent-template.mp4','agent-template.mp4','.mp4',1,'agent-template-hash',60000,1920,1080)"""
        )

        def add_candidate(candidate_id: str) -> None:
            operations.db.execute(
                """INSERT INTO clip_candidates(
                id,source_id,profile_id,start_ms,end_ms,original_start_ms,original_end_ms,title,transcript_excerpt,
                overall_score,hook_score,clarity_score,payoff_score,context_score,relevance_score,rationale,warnings_json,status)
                VALUES (?, 'src-agent-template', 'profile-comedy', 0, 8000, 0, 8000, ?, 'words',
                80, 80, 80, 80, 80, 80, 'rules', '[]', 'new')""",
                (candidate_id, candidate_id),
            )

        add_candidate("clip-agent-template-approved")
        operations.timeline_service.get_or_create("clip-agent-template-approved")
        operations.timeline_service.set_review_status("clip-agent-template-approved", "approved", "human_ui")
        decisions_before = len(operations.db.query_all("SELECT id FROM review_decisions"))
        gold = operations.copy_template_to_profile(
            "template-stories-gold-fade", "profile-comedy", "Comic Gold Story", make_default=True
        )

        preview = client.post(
            "/api/agent/command",
            json={
                "text": "Change every approved clip to this page's caption style",
                "profile_id": "profile-comedy",
            },
        )
        assert preview.status_code == 200
        body = preview.json()
        assert body["requires_confirmation"] is True
        assert body["template_rollout"]["phase"] == "preview"
        assert body["template_rollout"]["template"]["id"] == gold["id"]
        assert body["template_rollout"]["statuses"] == ["approved"]
        assert body["template_rollout"]["candidate_count"] == 1
        assert body["template_rollout"]["approved_return_to_review"] == 0
        assert operations.db.query_one(
            "SELECT status FROM clip_candidates WHERE id='clip-agent-template-approved'"
        )["status"] == "approved"
        assert len(operations.db.query_all(
            """SELECT r.id FROM timeline_revisions r JOIN edit_timelines t ON t.id=r.timeline_id
            WHERE t.candidate_id='clip-agent-template-approved'"""
        )) == 1

        # A clip added after the reviewed preview is never pulled into its scope.
        add_candidate("clip-agent-template-late")
        operations.timeline_service.get_or_create("clip-agent-template-late")
        operations.timeline_service.set_review_status("clip-agent-template-late", "approved", "human_ui")

        confirmed = client.post(f"/api/agent/plans/{body['plan_id']}/confirm")
        assert confirmed.status_code == 202
        applied = confirmed.json()["template_rollout"]
        assert applied["phase"] == "applied"
        assert applied["updated"] == 1
        assert applied["returned_to_review"] == 0
        assert operations.db.query_one(
            "SELECT status FROM clip_candidates WHERE id='clip-agent-template-approved'"
        )["status"] == "approved"
        assert operations.db.query_one(
            "SELECT status FROM clip_candidates WHERE id='clip-agent-template-late'"
        )["status"] == "approved"
        revision = operations.db.query_one(
            """SELECT r.author,r.reason FROM timeline_revisions r JOIN edit_timelines t ON t.id=r.timeline_id
            WHERE t.candidate_id='clip-agent-template-approved' ORDER BY r.revision DESC LIMIT 1"""
        )
        assert revision["author"] == "agent"
        assert "Comic Gold Story" in revision["reason"]
        assert len(operations.db.query_all("SELECT id FROM review_decisions")) == decisions_before + 1
        assert not operations.db.query_all("SELECT id FROM exports")

        repeated = client.post(f"/api/agent/plans/{body['plan_id']}/confirm")
        assert repeated.status_code == 400
        assert "preview plan" in repeated.json()["detail"]

        wrong_page = client.post(
            "/api/agent/command",
            json={"text": "Apply the Stories template to existing clips", "profile_id": "profile-comedy"},
        )
        assert wrong_page.json()["requires_confirmation"] is False
        assert "Switch the Page control to Stories" in wrong_page.json()["message"]

        approval = client.post(
            "/api/agent/command",
            json={"text": "Approve every clip", "profile_id": "profile-comedy"},
        )
        assert approval.json()["requires_confirmation"] is False
        assert "do not need approval" in approval.json()["message"]


def test_agent_can_preview_and_apply_page_template_to_only_the_open_clip(tmp_path):
    config = AppConfig(
        data_dir=tmp_path,
        database_path=tmp_path / "agent-current-template.sqlite",
        cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "outputs",
        frontend_dist=tmp_path / "dist",
    )
    with TestClient(create_app(config)) as client:
        operations = client.app.state.operations
        operations.db.execute(
            """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height)
            VALUES ('src-current-template','C:/current-template.mp4','current-template.mp4','.mp4',1,
            'current-template-hash',60000,1920,1080)"""
        )
        for candidate_id, title in (("clip-current-template", "Open clip"), ("clip-other-template", "Other clip")):
            operations.db.execute(
                """INSERT INTO clip_candidates(
                id,source_id,profile_id,start_ms,end_ms,original_start_ms,original_end_ms,title,transcript_excerpt,
                overall_score,hook_score,clarity_score,payoff_score,context_score,relevance_score,rationale,warnings_json,status)
                VALUES (?, 'src-current-template', 'profile-comedy', 0, 8000, 0, 8000, ?, 'words',
                80, 80, 80, 80, 80, 80, 'rules', '[]', 'new')""",
                (candidate_id, title),
            )

        current, current_revision = operations.timeline_service.get_or_create("clip-current-template")
        other, other_revision = operations.timeline_service.get_or_create("clip-other-template")
        current["captions"]["style"]["fontSize"] += 8
        _current, current_revision = operations.timeline_service.save(
            "clip-current-template", current, "human_ui", current_revision, "Custom font size",
        )
        operations.review_candidate("clip-current-template", "approved", actor="human_ui", time_spent_ms=1000)

        missing_clip = client.post(
            "/api/agent/command",
            json={"text": "Apply this page's template to this clip", "profile_id": "profile-comedy"},
        ).json()
        assert missing_clip["requires_confirmation"] is False
        assert "Open a clip first" in missing_clip["message"]

        verified_noop = client.post(
            "/api/agent/command",
            json={
                "text": "Apply this page's template to this clip",
                "profile_id": "profile-comedy",
                "candidate_id": "clip-other-template",
            },
        ).json()
        assert verified_noop["requires_confirmation"] is False
        assert verified_noop["template_rollout"]["scope"] == "current_clip"
        assert verified_noop["template_rollout"]["already_applied"] == 1
        assert "already matches" in verified_noop["message"]

        before_preview_count = operations.db.query_one(
            """SELECT COUNT(*) AS count FROM timeline_revisions r JOIN edit_timelines t ON t.id=r.timeline_id
            WHERE t.candidate_id='clip-current-template'"""
        )["count"]
        preview = client.post(
            "/api/agent/command",
            json={
                "text": "Apply this page's template to this clip",
                "profile_id": "profile-comedy",
                "candidate_id": "clip-current-template",
            },
        )
        assert preview.status_code == 200
        body = preview.json()
        rollout = body["template_rollout"]
        assert body["requires_confirmation"] is True
        assert rollout["scope"] == "current_clip"
        assert rollout["candidate_id"] == "clip-current-template"
        assert rollout["candidate_title"] == "Open clip"
        assert rollout["candidate_count"] == 1
        assert rollout["statuses"] == ["approved"]
        assert rollout["approved_return_to_review"] == 0
        plan = operations.batches.get_agent_plan(body["plan_id"])
        assert plan["payload"]["candidate_ids"] == ["clip-current-template"]
        assert plan["payload"]["scope"] == "current_clip"
        assert operations.db.query_one(
            """SELECT COUNT(*) AS count FROM timeline_revisions r JOIN edit_timelines t ON t.id=r.timeline_id
            WHERE t.candidate_id='clip-current-template'"""
        )["count"] == before_preview_count

        confirmed = client.post(f"/api/agent/plans/{body['plan_id']}/confirm")
        assert confirmed.status_code == 202
        applied = confirmed.json()["template_rollout"]
        assert applied["scope"] == "current_clip"
        assert applied["candidate_id"] == "clip-current-template"
        assert applied["updated"] == 1
        assert applied["returned_to_review"] == 0
        assert operations.db.query_one(
            "SELECT status FROM clip_candidates WHERE id='clip-current-template'"
        )["status"] == "approved"
        assert operations.db.query_one(
            "SELECT status FROM clip_candidates WHERE id='clip-other-template'"
        )["status"] == "new"
        saved_other, saved_other_revision = operations.timeline_service.get_or_create("clip-other-template")
        assert saved_other == other
        assert saved_other_revision == other_revision

        # Keeping the same template ID is not enough for a no-op after its saved
        # configuration changes: the actual projected fields are compared.
        template = operations.template_service.get("template-comic-clean-pop")
        changed_config = json.loads(json.dumps(template["config"]))
        changed_config["captions"]["font_size"] += 1
        operations.update_template(template["id"], template["name"], changed_config)
        edited_template_preview = client.post(
            "/api/agent/command",
            json={
                "text": "Apply this page's template to this clip",
                "profile_id": "profile-comedy",
                "candidate_id": "clip-other-template",
            },
        ).json()
        assert edited_template_preview["requires_confirmation"] is True
        assert edited_template_preview["template_rollout"]["already_applied"] == 0


def test_agent_uses_an_explicit_saved_template_without_changing_the_page_default(tmp_path):
    config = AppConfig(
        data_dir=tmp_path,
        database_path=tmp_path / "agent-selected-template.sqlite",
        cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "outputs",
        frontend_dist=tmp_path / "dist",
    )
    with TestClient(create_app(config)) as client:
        operations = client.app.state.operations
        operations.db.execute(
            """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height)
            VALUES ('src-selected-template','C:/selected-template.mp4','selected-template.mp4','.mp4',1,
            'selected-template-hash',60000,1920,1080)"""
        )
        operations.db.execute(
            """INSERT INTO clip_candidates(
            id,source_id,profile_id,start_ms,end_ms,original_start_ms,original_end_ms,title,transcript_excerpt,
            overall_score,hook_score,clarity_score,payoff_score,context_score,relevance_score,rationale,warnings_json,status)
            VALUES ('clip-selected-template', 'src-selected-template', 'profile-comedy', 0, 8000, 0, 8000,
            'Selected template clip', 'words', 80, 80, 80, 80, 80, 80, 'rules', '[]', 'new')"""
        )
        operations.timeline_service.get_or_create("clip-selected-template")
        alternate = operations.copy_template_to_profile(
            "template-stories-gold-fade", "profile-comedy", "Comic Gold Story",
        )

        preview = client.post(
            "/api/agent/command",
            json={
                "text": "Apply the selected template to this clip",
                "profile_id": "profile-comedy",
                "candidate_id": "clip-selected-template",
                "template_id": alternate["id"],
            },
        ).json()
        assert preview["requires_confirmation"] is True
        assert preview["template_rollout"]["template"]["id"] == alternate["id"]
        assert preview["template_rollout"]["template"]["name"] == "Comic Gold Story"
        assert operations.batches.get_agent_plan(preview["plan_id"])["payload"]["template_id"] == alternate["id"]
        assert len(operations.batches.get_agent_plan(preview["plan_id"])["payload"]["template_hash"]) == 64
        assert operations.db.query_one(
            "SELECT default_template_id FROM page_profiles WHERE id='profile-comedy'"
        )["default_template_id"] == "template-comic-clean-pop"

        applied = client.post(f"/api/agent/plans/{preview['plan_id']}/confirm").json()["template_rollout"]
        assert applied["updated"] == 1
        timeline, _revision = operations.timeline_service.get_or_create("clip-selected-template")
        assert timeline["template_id"] == alternate["id"]

        timeline["captions"]["style"]["fontSize"] += 2
        timeline, custom_revision = operations.timeline_service.save(
            "clip-selected-template", timeline, "human_ui", _revision, "Customised after applying template",
        )
        stale_preview = client.post(
            "/api/agent/command",
            json={
                "text": "Apply the selected template to this clip",
                "profile_id": "profile-comedy",
                "candidate_id": "clip-selected-template",
                "template_id": alternate["id"],
            },
        ).json()
        assert stale_preview["requires_confirmation"] is True
        edited_config = json.loads(json.dumps(alternate["config"]))
        edited_config["captions"]["font_size"] += 1
        operations.update_template(alternate["id"], alternate["name"], edited_config)
        stale_confirm = client.post(f"/api/agent/plans/{stale_preview['plan_id']}/confirm")
        assert stale_confirm.status_code == 400
        assert "template changed" in stale_confirm.json()["detail"]
        assert operations.batches.get_agent_plan(stale_preview["plan_id"])["status"] == "preview"
        _unchanged, unchanged_revision = operations.timeline_service.get_or_create("clip-selected-template")
        assert unchanged_revision == custom_revision

        plans_before = operations.db.query_one("SELECT COUNT(*) AS count FROM agent_plans")["count"]
        wrong_page = client.post(
            "/api/agent/command",
            json={
                "text": "Apply the selected template to this clip",
                "profile_id": "profile-comedy",
                "candidate_id": "clip-selected-template",
                "template_id": "template-stories-gold-fade",
            },
        ).json()
        assert wrong_page["requires_confirmation"] is False
        assert "belongs to another page" in wrong_page["message"]
        missing = client.post(
            "/api/agent/command",
            json={
                "text": "Apply the selected template to this clip",
                "profile_id": "profile-comedy",
                "candidate_id": "clip-selected-template",
                "template_id": "template-does-not-exist",
            },
        ).json()
        assert missing["requires_confirmation"] is False
        assert "no longer exists" in missing["message"]
        assert operations.db.query_one("SELECT COUNT(*) AS count FROM agent_plans")["count"] == plans_before

        archive_preview = client.post(
            "/api/agent/command",
            json={
                "text": "Apply the selected template to this clip",
                "profile_id": "profile-comedy",
                "candidate_id": "clip-selected-template",
                "template_id": alternate["id"],
            },
        ).json()
        assert archive_preview["requires_confirmation"] is True
        archived = operations.archive_template(alternate["id"])
        assert archived["archived"] is True
        archived_confirm = client.post(f"/api/agent/plans/{archive_preview['plan_id']}/confirm")
        assert archived_confirm.status_code == 400
        assert "reviewed template no longer exists" in archived_confirm.json()["detail"]
        assert operations.batches.get_agent_plan(archive_preview["plan_id"])["status"] == "preview"
        plans_after_preview = operations.db.query_one("SELECT COUNT(*) AS count FROM agent_plans")["count"]
        archived_request = client.post(
            "/api/agent/command",
            json={
                "text": "Apply the selected template to this clip",
                "profile_id": "profile-comedy",
                "candidate_id": "clip-selected-template",
                "template_id": alternate["id"],
            },
        ).json()
        assert archived_request["requires_confirmation"] is False
        assert "is archived" in archived_request["message"]
        assert operations.db.query_one("SELECT COUNT(*) AS count FROM agent_plans")["count"] == plans_after_preview


def test_agent_default_template_change_uses_the_shared_confirmation_api(tmp_path):
    config = AppConfig(
        data_dir=tmp_path,
        database_path=tmp_path / "agent-default-template.sqlite",
        cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "outputs",
        frontend_dist=tmp_path / "dist",
    )
    with TestClient(create_app(config)) as client:
        operations = client.app.state.operations
        alternate = operations.copy_template_to_profile(
            "template-stories-gold-fade", "profile-comedy", "Comic Gold Story",
        )
        original_default = operations.db.query_one(
            "SELECT default_template_id FROM page_profiles WHERE id='profile-comedy'"
        )["default_template_id"]
        preview = client.post(
            "/api/agent/command",
            json={
                "text": "Use the selected template as the default for future clips",
                "profile_id": "profile-comedy",
                "template_id": alternate["id"],
            },
        )
        assert preview.status_code == 200
        body = preview.json()
        assert body["requires_confirmation"] is True
        assert body["template_default_change"]["phase"] == "preview"
        assert body["template_default_change"]["previous_template"]["id"] == original_default
        assert body["template_default_change"]["template"]["id"] == alternate["id"]
        assert body["template_default_change"]["existing_clips_changed"] == 0
        assert operations.db.query_one(
            "SELECT default_template_id FROM page_profiles WHERE id='profile-comedy'"
        )["default_template_id"] == original_default

        confirmed = client.post(f"/api/agent/plans/{body['plan_id']}/confirm")
        assert confirmed.status_code == 202
        result = confirmed.json()
        assert result["template_default_change"]["phase"] == "applied"
        assert result["template_default_change"]["future_clips_only"] is True
        assert operations.db.query_one(
            "SELECT default_template_id FROM page_profiles WHERE id='profile-comedy'"
        )["default_template_id"] == alternate["id"]


def test_agent_template_settings_update_uses_shared_validation_and_history_api(tmp_path):
    config = AppConfig(
        data_dir=tmp_path,
        database_path=tmp_path / "agent-template-settings.sqlite",
        cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "outputs",
        frontend_dist=tmp_path / "dist",
    )
    with TestClient(create_app(config)) as client:
        operations = client.app.state.operations
        template_id = "template-comic-clean-pop"
        before = operations.template_service.get(template_id)
        revisions_before = len(operations.template_service.list_revisions(template_id))
        preview = client.post(
            "/api/agent/command",
            json={
                "text": "Customize the selected template: Impact font, fade captions, square format, wide with background layout, export quality 22",
                "profile_id": "profile-comedy",
                "template_id": template_id,
            },
        )
        assert preview.status_code == 200
        body = preview.json()
        assert body["requires_confirmation"] is True
        assert body["template_update"]["phase"] == "preview"
        assert {change["key"] for change in body["template_update"]["changes"]} == {
            "captions.font_family", "captions.animation", "output.format", "layout.mode", "export.quality_crf",
        }
        assert body["template_update"]["existing_clips_changed"] == 0
        assert operations.template_service.get(template_id) == before
        assert len(operations.template_service.list_revisions(template_id)) == revisions_before

        confirmed = client.post(f"/api/agent/plans/{body['plan_id']}/confirm")
        assert confirmed.status_code == 202
        result = confirmed.json()["template_update"]
        assert result["phase"] == "applied"
        assert result["created_revision"] == revisions_before + 1
        updated = operations.template_service.get(template_id)
        assert updated["config"]["captions"]["font_family"] == "Impact"
        assert updated["config"]["captions"]["animation"] == "fade"
        assert updated["config"]["output"]["format"] == "square_1_1"
        assert updated["config"]["layout"]["mode"] == "background"
        assert updated["config"]["export"]["quality_crf"] == 22
        assert operations.template_service.list_revisions(template_id)[0]["actor"] == "agent"


def test_agent_clip_style_capture_uses_shared_timeline_template_and_confirmation_api(tmp_path):
    config = AppConfig(
        data_dir=tmp_path,
        database_path=tmp_path / "agent-clip-style-template.sqlite",
        cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "outputs",
        frontend_dist=tmp_path / "dist",
    )
    with TestClient(create_app(config)) as client:
        operations = client.app.state.operations
        operations.db.execute(
            """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height)
            VALUES ('src-style-api','C:/style-api.mp4','style-api.mp4','.mp4',1,'style-api-hash',60000,1920,1080)"""
        )
        operations.db.execute(
            """INSERT INTO clip_candidates(
            id,source_id,profile_id,start_ms,end_ms,original_start_ms,original_end_ms,title,transcript_excerpt,
            overall_score,hook_score,clarity_score,payoff_score,context_score,relevance_score,rationale,warnings_json,status)
            VALUES ('clip-style-api','src-style-api','profile-comedy',0,8000,0,8000,
            'Styled joke','words',80,80,80,80,80,80,'rules','[]','new')"""
        )
        timeline, revision = operations.timeline_service.get_or_create("clip-style-api")
        timeline["captions"]["style"]["fontFamily"] = "Impact"
        timeline["captions"]["style"]["highlightColor"] = "#00FF99"
        timeline["layout"] = "background"
        timeline, revision = operations.timeline_service.save(
            "clip-style-api", timeline, "human_ui", revision, "Made a reusable look",
        )
        templates_before = len(operations.template_service.list("profile-comedy"))
        default_before = operations.db.query_one(
            "SELECT default_template_id FROM page_profiles WHERE id='profile-comedy'"
        )["default_template_id"]

        preview = client.post(
            "/api/agent/command",
            json={
                "text": "Save this clip's style as a reusable template named \"Podcast Green\"",
                "profile_id": "profile-comedy",
                "candidate_id": "clip-style-api",
            },
        )
        assert preview.status_code == 200
        body = preview.json()
        assert body["requires_confirmation"] is True
        assert body["template_capture"]["name"] == "Podcast Green"
        assert body["template_capture"]["source_revision"] == revision
        assert body["template_capture"]["existing_clip_changed"] is False
        assert len(operations.template_service.list("profile-comedy")) == templates_before

        confirmed = client.post(f"/api/agent/plans/{body['plan_id']}/confirm")
        assert confirmed.status_code == 202
        capture = confirmed.json()["template_capture"]
        assert capture["phase"] == "created"
        assert capture["created_revision"] == 1
        assert capture["template"]["name"] == "Podcast Green"
        assert capture["template"]["config"]["captions"]["font_family"] == "Impact"
        assert capture["template"]["config"]["captions"]["highlight_color"] == "#00FF99"
        assert capture["template"]["config"]["layout"]["mode"] == "background"
        assert operations.db.query_one(
            "SELECT default_template_id FROM page_profiles WHERE id='profile-comedy'"
        )["default_template_id"] == default_before
        saved, saved_revision = operations.timeline_service.get_or_create("clip-style-api")
        assert saved == timeline and saved_revision == revision


def test_template_backup_api_preserves_history_and_restores_without_touching_clips(tmp_path, monkeypatch):
    config = AppConfig(
        data_dir=tmp_path,
        database_path=tmp_path / "template-backup-api.sqlite",
        cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "outputs",
        frontend_dist=tmp_path / "dist",
    )
    with TestClient(create_app(config)) as client:
        operations = client.app.state.operations
        template = operations.template_service.get("template-comic-clean-pop")
        edited = json.loads(json.dumps(template["config"]))
        edited["captions"]["font_family"] = "Impact"
        operations.template_service.update(template["id"], template["name"], edited, reason="Backup API history")
        protected_before = {
            table: operations.db.query_one(f"SELECT COUNT(*) AS count FROM {table}")["count"]
            for table in ("clip_candidates", "edit_timelines", "timeline_revisions", "review_decisions", "exports", "processing_jobs")
        }

        backed_up = client.post(f"/api/templates/{template['id']}/backup")
        assert backed_up.status_code == 200
        body = backed_up.json()
        assert body["backup"]["valid"] is True
        assert body["backup"]["revision_count"] == 3
        file_name = body["backup"]["file_name"]
        assert (tmp_path / "template-backups" / file_name).is_file()
        listed = client.get("/api/template-backups")
        assert listed.status_code == 200
        assert listed.json()[0]["file_name"] == file_name

        restored = client.post(
            f"/api/template-backups/{file_name}/restore",
            json={"target_profile_id": "profile-stories", "make_default": False},
        )
        assert restored.status_code == 200
        result = restored.json()
        assert result["restored"] is True
        assert result["template"]["profile_id"] == "profile-stories"
        assert result["revision_count"] == 3
        assert result["made_default"] is False
        repeated = client.post(
            f"/api/template-backups/{file_name}/restore",
            json={"target_profile_id": "profile-stories", "make_default": False},
        )
        assert repeated.json()["matched_existing"] is True
        assert {
            table: operations.db.query_one(f"SELECT COUNT(*) AS count FROM {table}")["count"]
            for table in protected_before
        } == protected_before

        opened = []
        monkeypatch.setattr(operations, "_open", lambda path: opened.append(path))
        assert client.post("/api/template-backups/open-folder").json() == {"opened": True}
        assert opened == [tmp_path / "template-backups"]


def test_candidate_reprocessing_uses_agent_preview_and_confirmation_api(tmp_path):
    config = AppConfig(
        data_dir=tmp_path,
        database_path=tmp_path / "candidate-reprocess-api.sqlite",
        cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "outputs",
        frontend_dist=tmp_path / "dist",
    )
    with TestClient(create_app(config)) as client:
        operations = client.app.state.operations
        operations.db.execute(
            """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height,status)
               VALUES ('source-rerank-api','C:/story.mp4','story.mp4','.mp4',100,'rerank-api-hash',65000,1920,1080,'ready')"""
        )
        operations.db.execute(
            """INSERT INTO transcripts(id,source_id,engine,text)
               VALUES ('transcript-rerank-api','source-rerank-api','fixture','Complete story')"""
        )
        operations.db.executemany(
            """INSERT INTO transcript_segments(id,transcript_id,ordinal,start_ms,end_ms,text)
               VALUES (?,'transcript-rerank-api',?,?,?,?)""",
            [
                ("segment-api-1", 0, 0, 14500, "Listen, Merlin begins a complete story about Northport."),
                ("segment-api-2", 1, 15000, 29500, "Rowan and Morgan provide the necessary setup."),
                ("segment-api-3", 2, 30000, 44500, "Arden explains the surprising the valley argument."),
                ("segment-api-4", 3, 45000, 60000, "Then the ancient key story reaches a clear payoff!"),
            ],
        )
        before = {
            table: operations.db.query_one(f"SELECT COUNT(*) AS count FROM {table}")["count"]
            for table in ("edit_timelines", "timeline_revisions", "review_decisions", "exports", "processing_jobs", "clip_templates", "clip_template_revisions")
        }
        preview = client.post(
            "/api/agent/command",
            json={
                "text": "Reprocess these clips using the Stories profile",
                "source_ids": ["source-rerank-api"],
                "profile_id": "profile-stories",
                "use_ollama": False,
            },
        )
        assert preview.status_code == 200
        body = preview.json()
        assert body["requires_confirmation"] is True
        assert body["candidate_reprocessing"]["new_count"] > 0
        assert operations.db.query_one(
            "SELECT COUNT(*) AS count FROM clip_candidates WHERE profile_id='profile-stories'"
        )["count"] == 0

        confirmed = client.post(f"/api/agent/plans/{body['plan_id']}/confirm")
        assert confirmed.status_code == 202
        result = confirmed.json()["candidate_reprocessing"]
        assert result["phase"] == "applied"
        assert operations.db.query_one(
            "SELECT COUNT(*) AS count FROM clip_candidates WHERE profile_id='profile-stories'"
        )["count"] == result["new_count"]
        assert {
            table: operations.db.query_one(f"SELECT COUNT(*) AS count FROM {table}")["count"]
            for table in before
        } == before
