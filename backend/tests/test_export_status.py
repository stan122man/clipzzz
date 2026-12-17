from __future__ import annotations

import json

from fastapi.testclient import TestClient

from backend.app.config import AppConfig
from backend.app.main import create_app
from backend.app.services.operations import StudioOperations


def config(tmp_path, name: str = "export-status.sqlite") -> AppConfig:
    return AppConfig(
        data_dir=tmp_path,
        database_path=tmp_path / name,
        cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "outputs",
        frontend_dist=tmp_path / "dist",
    )


def seed_export(
    operations: StudioOperations,
    candidate_id: str,
    profile_id: str,
    export_id: str,
    job_id: str,
    status: str,
    is_draft: int,
) -> None:
    source_id = f"source-{candidate_id}"
    operations.db.execute(
        """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height)
           VALUES (?,?,?,?,?,?,?,?,?)""",
        (source_id, f"C:/{candidate_id}.mp4", f"{candidate_id}.mp4", ".mp4", 100, f"hash-{candidate_id}", 60000, 1920, 1080),
    )
    operations.db.execute(
        """INSERT INTO clip_candidates(
           id,source_id,profile_id,start_ms,end_ms,original_start_ms,original_end_ms,title,transcript_excerpt,
           overall_score,hook_score,clarity_score,payoff_score,context_score,relevance_score,rationale,warnings_json)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (candidate_id, source_id, profile_id, 0, 30000, 0, 30000, f"Export {candidate_id}", "words", 80, 80, 80, 80, 80, 80, "rules", "[]"),
    )
    job_status = "running" if status == "rendering" else status
    operations.db.execute(
        """INSERT INTO processing_jobs(id,source_id,kind,status,stage,progress,payload_json)
           VALUES (?,?,?,?,?,?,?)""",
        (job_id, source_id, "export", job_status, "Rendering" if job_status == "running" else "Export complete", .5 if job_status == "running" else 1, f'{{"export_id":"{export_id}"}}'),
    )
    output = operations.config.output_dir / profile_id / f"{candidate_id}.mp4"
    operations.db.execute(
        """INSERT INTO exports(id,candidate_id,job_id,timeline_revision,status,is_draft,output_path,settings_json)
           VALUES (?,?,?,?,?,?,?,?)""",
        (export_id, candidate_id, job_id, 1, status, is_draft, str(output), "{}"),
    )


def counts(operations: StudioOperations) -> dict[str, int]:
    return {
        table: operations.db.query_one(f"SELECT COUNT(*) AS count FROM {table}")["count"]
        for table in ("agent_plans", "clip_candidates", "edit_timelines", "timeline_revisions", "review_decisions", "exports", "processing_jobs", "clip_templates")
    }


def test_export_list_batches_status_reads_and_keeps_frozen_style(tmp_path, monkeypatch):
    operations = StudioOperations(config(tmp_path))
    for index in range(8):
        seed_export(operations, f"clip-{index}", "profile-comedy", f"export-{index}", f"job-{index}", "rendering", index % 2)
    operations.db.execute("UPDATE processing_jobs SET pause_requested=1 WHERE id='job-0'")
    operations.db.execute("UPDATE exports SET settings_json=?", (json.dumps({"render_style": {"template_name": "Frozen style", "font_family": "Arial"}}),))
    expected = {row["id"]: operations._export(row) for row in operations.db.query_all("SELECT * FROM exports")}
    reads = []
    pooled = operations.db._pooled()
    pooled.set_trace_callback(reads.append)
    try:
        actual = operations.list_exports()
    finally:
        pooled.set_trace_callback(None)
    assert len([sql for sql in reads if sql.lstrip().upper().startswith("SELECT")]) == 3
    assert operations.db._pooled() is pooled
    assert {row["id"]: row for row in actual} == expected
    assert expected["export-0"]["status"] == "paused"


def test_export_status_is_page_candidate_scoped_and_agent_read_only(tmp_path):
    operations = StudioOperations(config(tmp_path))
    seed_export(operations, "clip-comic-export", "profile-comedy", "export-comic", "job-comic", "completed", 0)
    seed_export(operations, "clip-stories-export", "profile-stories", "export-stories", "job-stories", "rendering", 1)
    before = counts(operations)

    comic = operations.list_exports("profile-comedy")
    assert len(comic) == 1
    assert comic[0]["id"] == "export-comic"
    assert comic[0]["candidate_title"] == "Export clip-comic-export"
    assert comic[0]["source_id"] == "source-clip-comic-export"
    assert comic[0]["source_name"] == "clip-comic-export.mp4"
    assert comic[0]["profile_name"] == "Comedy — Jamie Winter / Open Mic"
    assert comic[0]["is_draft"] is False
    assert operations.get_export_status("export-stories")["status"] == "running"
    assert operations.list_exports("profile-stories", "clip-stories-export")[0]["is_draft"] is True

    agent = operations.interpret_agent_command(
        "Where is my export?", False, [], "profile-comedy", "clip-comic-export"
    )
    assert agent["requires_confirmation"] is False
    assert agent["export_status"]["count"] == 1
    assert agent["export_status"]["exports"][0]["id"] == "export-comic"
    assert agent["export_status"]["read_only"] is True
    assert "plan_id" not in agent
    assert counts(operations) == before


def test_legacy_export_style_comes_from_immutable_timeline_and_frozen_candidate_name(tmp_path):
    operations = StudioOperations(config(tmp_path, "legacy-export-style.sqlite"))
    seed_export(operations, "clip-style", "profile-comedy", "export-style", "job-style", "completed", 0)
    snapshot = {"id": "template-comic-clean-pop", "name": "Historic Clean Pop", "config": {}}
    operations.db.execute(
        "UPDATE clip_candidates SET template_id=?,template_snapshot_json=? WHERE id='clip-style'",
        (snapshot["id"], json.dumps(snapshot)),
    )
    timeline = {
        "template_id": snapshot["id"], "layout": "background",
        "output": {"format": "portrait_4_5", "width": 1080, "height": 1350, "fps": 24},
        "captions": {"style": {"fontFamily": "Impact", "animation": "fade"}},
    }
    operations.db.execute(
        "INSERT INTO edit_timelines(id,candidate_id,current_revision,data_json) VALUES ('timeline-style','clip-style',1,?)",
        (json.dumps(timeline),),
    )
    operations.db.execute(
        "INSERT INTO timeline_revisions(id,timeline_id,revision,data_json,author,reason) VALUES ('revision-style','timeline-style',1,?,'system','Initial')",
        (json.dumps(timeline),),
    )
    operations.db.execute(
        "UPDATE clip_templates SET name='Current renamed template' WHERE id='template-comic-clean-pop'"
    )

    export = operations.get_export_status("export-style")
    assert export["timeline_revision"] == 1
    assert export["template_id"] == snapshot["id"]
    assert export["template_name"] == "Historic Clean Pop"
    assert export["render_style"] == {
        "template_id": snapshot["id"], "template_name": "Historic Clean Pop",
        "font_family": "Impact", "animation": "fade", "format": "portrait_4_5", "layout": "background",
    }
    assert export["style_source"] == "timeline_revision"


def test_explicit_agent_export_folder_open_uses_validated_latest_export_without_db_write(tmp_path, monkeypatch):
    operations = StudioOperations(config(tmp_path))
    seed_export(operations, "clip-open-export", "profile-comedy", "export-open", "job-open", "completed", 1)
    opened = []
    monkeypatch.setattr(operations, "_open", lambda path: opened.append(path))
    before = counts(operations)

    result = operations.interpret_agent_command(
        "Open the export folder for this clip", False, [], "profile-comedy", "clip-open-export"
    )
    expected = operations.config.output_dir / "profile-comedy"
    assert result["export_status"]["folder_opened"] is True
    assert result["export_status"]["opened_export_id"] == "export-open"
    assert opened == [expected]
    assert expected.is_dir()
    assert counts(operations) == before


def test_export_status_http_filters_and_get_are_read_only(tmp_path):
    with TestClient(create_app(config(tmp_path, "export-status-api.sqlite"))) as client:
        operations = client.app.state.operations
        seed_export(operations, "clip-export-api", "profile-comedy", "export-api", "job-api", "completed", 0)
        before = counts(operations)
        listed = client.get("/api/exports?profile_id=profile-comedy&candidate_id=clip-export-api&limit=5")
        assert listed.status_code == 200
        assert [item["id"] for item in listed.json()] == ["export-api"]
        status = client.get("/api/exports/export-api")
        assert status.status_code == 200
        assert status.json()["candidate_title"] == "Export clip-export-api"
        assert status.json()["profile_id"] == "profile-comedy"
        assert client.get("/api/exports/missing").status_code == 400
        assert counts(operations) == before
