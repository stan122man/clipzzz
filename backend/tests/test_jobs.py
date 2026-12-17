from __future__ import annotations

import json

from backend.app.config import AppConfig
from backend.app.db import Database
from backend.app.services.jobs import JobManager
from backend.app.services.operations import StudioOperations


class FixedExportService:
    def __init__(self, output):
        self.output = output

    def render(self, export_id):
        assert export_id == "export-test"
        return self.output


def test_export_completion_does_not_override_rejection_and_list_avoids_duplicates(tmp_path):
    db = Database(tmp_path / "test.sqlite")
    db.migrate()
    db.execute(
        """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height)
        VALUES ('src-test','C:/fixture.mp4','fixture.mp4','.mp4',10,'jobs-test-sha',60000,1920,1080)"""
    )
    db.execute(
        """INSERT INTO clip_candidates(
        id,source_id,profile_id,start_ms,end_ms,original_start_ms,original_end_ms,title,transcript_excerpt,
        overall_score,hook_score,clarity_score,payoff_score,context_score,relevance_score,rationale,status)
        VALUES ('clip-test','src-test','profile-comedy',0,10000,0,10000,'Test','Test',
        70,70,70,70,70,70,'rules','rejected')"""
    )
    db.execute(
        """INSERT INTO processing_jobs(id,source_id,kind,status,payload_json)
        VALUES ('job-export','src-test','export','running',?)""",
        (json.dumps({"export_id": "export-test"}),),
    )
    db.execute(
        """INSERT INTO processing_jobs(id,source_id,kind,status,payload_json)
        VALUES ('job-process','src-test','process_source','completed','{}')"""
    )
    db.execute(
        """INSERT INTO exports(id,candidate_id,job_id,timeline_revision,status,is_draft,output_path,settings_json)
        VALUES ('export-test','clip-test','job-export',1,'rendering',0,?,'{}')""",
        (str(tmp_path / "finished.mp4"),),
    )
    manager = JobManager(db, None, None, None, FixedExportService(tmp_path / "finished.mp4"), max_workers=1)
    try:
        manager._run_export("job-export", manager.get_job("job-export"))
        assert db.query_one("SELECT status FROM clip_candidates WHERE id='clip-test'")["status"] == "rejected"
        assert [job["id"] for job in manager.list_jobs()] == ["job-process"]
        assert manager.get_job("job-export")["status"] == "completed"
    finally:
        manager.shutdown()


def test_job_list_resolves_profiles_like_single_job_status_without_per_job_queries(tmp_path, monkeypatch):
    operations = StudioOperations(AppConfig(
        data_dir=tmp_path,
        database_path=tmp_path / "jobs.sqlite",
        cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "outputs",
        frontend_dist=tmp_path / "dist",
    ))
    try:
        db = operations.db
        assert operations.list_jobs() == []
        for source_id in ("src-one-page", "src-two-pages", "src-no-clips"):
            db.execute(
                """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height)
                VALUES (?,?,?,?,?,?,?,?,?)""",
                (source_id, f"C:/{source_id}.mp4", f"{source_id}.mp4", ".mp4", 10, f"sha-{source_id}", 60000, 1920, 1080),
            )
        for candidate_id, source_id, profile_id in (
            ("clip-one-a", "src-one-page", "profile-comedy"),
            ("clip-one-b", "src-one-page", "profile-comedy"),
            ("clip-two-a", "src-two-pages", "profile-comedy"),
            ("clip-two-b", "src-two-pages", "profile-stories"),
        ):
            db.execute(
                """INSERT INTO clip_candidates(
                id,source_id,profile_id,start_ms,end_ms,original_start_ms,original_end_ms,title,transcript_excerpt,
                overall_score,hook_score,clarity_score,payoff_score,context_score,relevance_score,rationale)
                VALUES (?,?,?,0,10000,0,10000,'Test','Test',70,70,70,70,70,70,'rules')""",
                (candidate_id, source_id, profile_id),
            )
        jobs = (
            ("job-payload", "src-two-pages", "process_source", '{"profile_id":"profile-stories","target_stage":"transcript"}', "{}"),
            ("job-one-page", "src-one-page", "process_source", "{}", '{"candidate_id":"clip-one-a"}'),
            ("job-two-pages", "src-two-pages", "process_source", "{}", "{}"),
            ("job-no-clips", "src-no-clips", "transcribe", "not json", "[]"),
            ("job-no-source", None, "montage", "{}", "{}"),
            ("job-draft-export", "src-two-pages", "export_candidate", "{}", "{}"),
            ("job-export-unlinked", "src-one-page", "export_candidate", "{}", "{}"),
        )
        for index, (job_id, source_id, kind, payload, result) in enumerate(jobs):
            db.execute(
                """INSERT INTO processing_jobs(id,source_id,kind,status,stage,payload_json,result_json,created_at)
                VALUES (?,?,?,'completed','complete',?,?,?)""",
                (job_id, source_id, kind, payload, result, f"2026-07-22 06:00:0{index}"),
            )
        db.execute(
            """INSERT INTO exports(id,candidate_id,job_id,timeline_revision,status,is_draft,output_path,settings_json)
            VALUES ('export-draft','clip-two-b','job-draft-export',1,'completed',1,'C:/draft.mp4','{}')"""
        )

        expected = {job_id: operations.get_job_status(job_id) for job_id, *_ in jobs}
        statements: list[str] = []
        query_one, query_all = db.query_one, db.query_all
        monkeypatch.setattr(db, "query_one", lambda sql, params=(): statements.append(sql) or query_one(sql, params))
        monkeypatch.setattr(db, "query_all", lambda sql, params=(): statements.append(sql) or query_all(sql, params))

        listed = operations.list_jobs()

        assert len(statements) == 3  # jobs + export pages + single-page sources
        assert [job["id"] for job in listed] == [job_id for job_id, *_ in reversed(jobs)]
        assert {job["id"]: job for job in listed} == expected
        assert {job["id"]: job["profile_id"] for job in listed} == {
            "job-payload": "profile-stories",
            "job-one-page": "profile-comedy",
            "job-two-pages": None,
            "job-no-clips": None,
            "job-no-source": None,
            "job-draft-export": "profile-stories",
            "job-export-unlinked": "profile-comedy",
        }
    finally:
        operations.shutdown()
