from __future__ import annotations

import inspect
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from backend.app.config import AppConfig
from backend.app.db import Database
from backend.app.domain import ValidationError, validate_timeline
from backend.app.services.crop_suggestions import CropSuggestionService
from backend.app.services.jobs import JobManager
from backend.app.services.openai_compat_runner import FRONTIER_TOOL_DEFINITIONS, LOCAL_TOOL_DEFINITIONS
from backend.app.services.operations import StudioOperations
from backend.app.services.portrait import PortraitService
from backend.app.services.templates import TemplateError, TemplateService, validate_template_config


def test_c1_mapped_crop_zoom_keyword_and_positional_order():
    params = list(inspect.signature(CropSuggestionService._mapped_crop).parameters.keys())
    assert params == ["center_x", "center_y", "source_width", "source_height", "output_width", "output_height", "zoom"]
    # Normalized center_x=0.25 (left of center) with zoom=1.55 maps to x < 0.5
    x, y = CropSuggestionService._mapped_crop(0.25, 0.4, 1920, 1080, 1080, 1920, 1.55)
    assert 0.0 <= x < 0.5
    assert 0.0 <= y <= 1.0


def test_c2_mcp_suggest_camera_tracking_embeds_scene_keyframes(monkeypatch):
    from backend.app import mcp_server

    fake_result = {
        "candidate_id": "cand-1",
        "layout": "center",
        "scenes": [
            {"id": "s1", "start": 0.0, "end": 5.0, "layout": "center", "crop": {"x": 0.4, "y": 0.5, "zoom": 1.1}, "keyframe_count": 2},
            {"id": "s2", "start": 5.0, "end": 10.0, "layout": "center", "crop": {"x": 0.6, "y": 0.5, "zoom": 1.1}, "keyframe_count": 1},
        ],
        "keyframes": [
            {"id": "kf-1", "time": 1.0, "x": 0.41, "y": 0.5, "zoom": 1.1},
            {"id": "kf-2", "time": 3.5, "x": 0.45, "y": 0.5, "zoom": 1.1},
            {"id": "kf-3", "time": 7.0, "x": 0.62, "y": 0.5, "zoom": 1.1},
        ],
    }
    monkeypatch.setattr(
        mcp_server,
        "_candidate_details",
        lambda _cid: {
            "id": "cand-1",
            "profile_id": "prof-1",
            "timeline": {"clip_start": 0.0, "clip_end": 10.0, "layout": "center"},
        },
    )
    monkeypatch.setattr(mcp_server, "_request", lambda *_a, **_k: fake_result)
    out = mcp_server.suggest_camera_tracking("cand-1")
    assert "keyframes" not in out
    assert len(out["scenes"][0]["keyframes"]) == 2
    assert [kf["id"] for kf in out["scenes"][0]["keyframes"]] == ["kf-1", "kf-2"]
    assert [kf["id"] for kf in out["scenes"][1]["keyframes"]] == ["kf-3"]


def test_c3_portrait_frame_strips_brand_logo_from_single_input_ffmpeg(tmp_path, monkeypatch):
    captured_timelines: list[dict] = []

    def fake_build_video_filter(timeline, _ass_path, _fonts_dir):
        captured_timelines.append(timeline)
        return "[0:v]scale=1080:1920[vout]"

    monkeypatch.setattr("backend.app.services.portrait.build_video_filter", fake_build_video_filter)
    monkeypatch.setattr("backend.app.services.portrait.build_ass_document", lambda *_a, **_k: "[Script Info]\n")

    def fake_run(cmd, *_a, **_kwargs):
        out_path = Path(cmd[-1])
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(b"\xff\xd8\xff\xd9")
        result = MagicMock()
        result.returncode = 0
        result.stderr = ""
        return result

    monkeypatch.setattr("backend.app.services.portrait.run_cancellable", fake_run)

    source_file = tmp_path / "src.mp4"
    source_file.write_bytes(b"fake")
    db = Database(tmp_path / "portrait.sqlite")
    db.migrate()
    ops = MagicMock()
    ops.db = db
    ops.config.cache_dir = tmp_path / "cache"
    ops.config.data_dir = tmp_path
    ops.config.ffmpeg_path = "ffmpeg"

    timeline = {
        "clip_start": 0.0,
        "clip_end": 10.0,
        "layout": "center",
        "crop": {"x": 0.5, "y": 0.5, "zoom": 1.0},
        "camera_scenes": [{"id": "scene-1", "start": 0.0, "end": 10.0, "layout": "center", "crop": {"x": 0.5, "y": 0.5, "zoom": 1.0}}],
        "output": {"format": "portrait_9_16", "width": 1080, "height": 1920, "fps": 30},
        "captions": {"words": [], "style": {"fontFamily": "Arial Black", "fontSize": 54}},
        "brand_logo": {"asset": str(tmp_path / "logo.png"), "filename": "logo.png", "x": 50, "y": 14, "width": 20, "opacity": 0.9, "enabled": True},
    }
    service = PortraitService(ops)
    monkeypatch.setattr(
        service,
        "context",
        lambda _cid: ({"id": "cand-1"}, {"id": "src-1", "original_path": str(source_file), "width": 1920, "height": 1080}, timeline, 1),
    )
    try:
        jpg = service.frame("cand-1", "scene-1", 2.5, "portrait", 1)
        assert jpg.is_file()
        assert captured_timelines and captured_timelines[0].get("brand_logo") is None
    finally:
        service.shutdown()


def test_c4_openai_compat_tool_schemas_match_mcp_server_signatures():
    from backend.app import mcp_server

    local_names = {entry["function"]["name"] for entry in LOCAL_TOOL_DEFINITIONS}
    frontier_names = {entry["function"]["name"] for entry in FRONTIER_TOOL_DEFINITIONS}
    assert {"get_moment_index", "save_moment_index", "list_sources", "update_clip_timeline"} <= local_names
    assert {"name_speaker", "get_processing_status", "create_montage"} <= frontier_names

    for entry in FRONTIER_TOOL_DEFINITIONS:
        fn_spec = entry["function"]
        name = fn_spec["name"]
        target = getattr(mcp_server, name)
        sig = inspect.signature(target)
        accepted = set(sig.parameters.keys())
        declared = set(fn_spec["parameters"].get("properties", {}).keys())
        required_in_schema = set(fn_spec["parameters"].get("required", []))
        assert declared <= accepted, f"{name}: schema has unknown params {declared - accepted}"
        assert required_in_schema <= declared, f"{name}: required params missing from properties"
        for param_name, param in sig.parameters.items():
            if param.default is inspect.Parameter.empty:
                assert param_name in required_in_schema, f"{name}: required mcp param '{param_name}' missing from schema required"


def test_c5_resume_startup_paused_speaker_job(tmp_path):
    db = Database(tmp_path / "jobs.sqlite")
    db.migrate()
    db.execute(
        "INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height) VALUES ('src-1','C:/a.mp4','a.mp4','.mp4',10,'h1',60000,1920,1080)"
    )
    db.execute(
        """INSERT INTO processing_jobs(id,kind,status,stage,source_id,payload_json,pause_requested,cancel_requested)
           VALUES ('job-spk','identify_speakers','queued','Paused at startup — resume when ready','src-1','{"source_id":"src-1"}',1,0)"""
    )
    manager = JobManager(db, MagicMock(), MagicMock(), MagicMock(), MagicMock())
    submitted: list[str] = []
    manager._submit = lambda job_id: submitted.append(job_id)  # type: ignore[method-assign]
    try:
        resumed = manager.resume("job-spk")
        assert resumed["stage"] == "resuming"
        assert resumed["pause_requested"] == 0
        assert submitted == ["job-spk"]
    finally:
        manager.shutdown()


def test_h1_config_from_timeline_preserves_resolution_and_vertical_source():
    cfg_4k = TemplateService.config_from_timeline({
        "output": {"format": "portrait_9_16", "width": 2160, "height": 3840, "fps": 60},
        "captions": {"style": {"fontFamily": "Arial Black", "fontSize": 54}},
        "layout": "center",
        "crop": {"x": 0.5, "y": 0.5, "zoom": 1.0},
        "export": {"quality": 19},
    })
    assert cfg_4k["output"] == {"format": "portrait_9_16", "width": 2160, "height": 3840, "fps": 60}

    cfg_vertical_source = TemplateService.config_from_timeline({
        "output": {"format": "source", "width": 1080, "height": 1920, "fps": 30},
        "captions": {"style": {"fontFamily": "Arial Black", "fontSize": 54}},
        "layout": "center",
        "crop": {"x": 0.5, "y": 0.5, "zoom": 1.0},
        "export": {"quality": 19},
    })
    assert cfg_vertical_source["output"]["format"] == "portrait_9_16"


def test_h2_prior_use_matches_isolated_by_profile_id(tmp_path):
    cfg = AppConfig(
        data_dir=tmp_path,
        database_path=tmp_path / "prior-use.sqlite",
        cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "outputs",
        frontend_dist=tmp_path / "dist",
    )
    ops = StudioOperations(cfg)
    try:
        excerpt = "this is a long enough shared transcript excerpt with more than twelve unique words to trigger shingle overlap cleanly"
        cand = {"id": "c1", "source_id": "s1", "profile_id": "profile-a", "transcript_excerpt": excerpt}
        refs = [
            {"id": "c2", "source_id": "s2", "profile_id": "profile-b", "title": "Other Show", "matched_source_name": "b.mp4", "status": "exported", "transcript_excerpt": excerpt},
            {"id": "c3", "source_id": "s3", "profile_id": "profile-a", "title": "Same Show", "matched_source_name": "a2.mp4", "status": "exported", "transcript_excerpt": excerpt},
        ]
        matches = ops._prior_use_matches(cand, refs)
        assert [m["candidate_id"] for m in matches] == ["c3"]
    finally:
        ops.shutdown()


def test_h6_mcp_get_transcript_advances_next_start_on_truncation(monkeypatch):
    from backend.app import mcp_server

    long_text = "word " * 800
    fake_transcript = {
        "source_id": "src-1",
        "language": "en",
        "segments": [
            {"start": 0.0, "end": 5.0, "text": "intro line"},
            {"start": 4.0, "end": 20.0, "text": long_text},
            {"start": 20.0, "end": 30.0, "text": "after line"},
        ],
    }
    monkeypatch.setattr(
        mcp_server,
        "_source_details",
        lambda _sid: {"source": {"id": "src-1", "duration": 60.0}, "transcript": fake_transcript},
    )
    out = mcp_server.get_transcript("src-1", start_s=5.0, max_chars=200)
    assert out["has_more"] is True
    assert out["next_start_s"] > 5.0


def test_h10_and_m14_reject_unc_output_dir_and_traversal_logo():
    with pytest.raises(TemplateError, match="UNC"):
        validate_template_config({
            "output": {"format": "portrait_9_16", "fps": 30},
            "captions": {"font_family": "Arial Black"},
            "layout": {"mode": "center"},
            "export": {"output_dir": r"\\server\share\exports"},
        })

    with pytest.raises(TemplateError, match="traversal|local image"):
        validate_template_config({
            "output": {"format": "portrait_9_16", "fps": 30},
            "captions": {"font_family": "Arial Black"},
            "layout": {"mode": "center"},
            "export": {},
            "logo": {"asset": r"C:\tmp\..\secret\logo.png", "filename": "logo.png"},
        })

    with pytest.raises(ValidationError, match="traversal|local image"):
        validate_timeline({
            "clip_start": 0.0,
            "clip_end": 10.0,
            "layout": "center",
            "crop": {"x": 0.5, "y": 0.5, "zoom": 1.0},
            "crop_keyframes": [],
            "volume": 1.0,
            "cuts": [],
            "output": {"format": "portrait_9_16", "width": 1080, "height": 1920, "fps": 30},
            "export": {"quality": 19, "folderTemplate": "{profile}/{source}", "filenameTemplate": "{candidate}.mp4"},
            "captions": {"words": [], "style": {"fontFamily": "Arial Black", "fontSize": 64}},
            "keep_pauses": True,
            "brand_logo": {"asset": r"\\evil\share\logo.png", "filename": "logo.png"},
        }, 60.0)
