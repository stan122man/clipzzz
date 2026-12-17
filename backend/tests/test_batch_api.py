from __future__ import annotations

import json
from uuid import uuid4

from fastapi.testclient import TestClient

from backend.app.config import AppConfig
from backend.app.main import create_app


class RouteJobs:
    def __init__(self, db) -> None:
        self.db = db

    def create_processing_job(self, source_id: str, profile_id: str, target_stage: str = "candidates") -> dict:
        job_id = f"job-{uuid4().hex}"
        self.db.execute(
            "INSERT INTO processing_jobs(id,source_id,kind,status,payload_json) VALUES (?,?,'process_source','queued',?)",
            (job_id, source_id, json.dumps({"profile_id": profile_id, "target_stage": target_stage})),
        )
        return self.db.query_one("SELECT * FROM processing_jobs WHERE id=?", (job_id,))

    def cancel(self, job_id: str) -> dict:
        self.db.execute("UPDATE processing_jobs SET status='cancelled' WHERE id=?", (job_id,))
        return self.db.query_one("SELECT * FROM processing_jobs WHERE id=?", (job_id,))

    def retry(self, job_id: str) -> dict:
        self.db.execute("UPDATE processing_jobs SET status='queued' WHERE id=?", (job_id,))
        return self.db.query_one("SELECT * FROM processing_jobs WHERE id=?", (job_id,))

    def pause(self, job_id: str) -> dict:
        self.db.execute("UPDATE processing_jobs SET pause_requested=1, status='queued', stage='Paused' WHERE id=?", (job_id,))
        return self.db.query_one("SELECT * FROM processing_jobs WHERE id=?", (job_id,))

    def resume(self, job_id: str) -> dict:
        self.db.execute("UPDATE processing_jobs SET pause_requested=0, status='queued', stage='resuming' WHERE id=?", (job_id,))
        return self.db.query_one("SELECT * FROM processing_jobs WHERE id=?", (job_id,))


def test_batch_and_agent_plan_routes(tmp_path):
    config = AppConfig(
        data_dir=tmp_path,
        database_path=tmp_path / "api.sqlite",
        cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "outputs",
        frontend_dist=tmp_path / "dist",
        allow_fixture_sidecars=True,
    )
    with TestClient(create_app(config)) as client:
        operations = client.app.state.operations
        operations.batches.jobs = RouteJobs(operations.db)
        source_ids = ["src-api-one", "src-api-two"]
        for index, source_id in enumerate(source_ids):
            operations.db.execute(
                """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                (source_id, f"C:/api-{index}.mp4", f"api-{index}.mp4", ".mp4", 1_000_000, f"api-hash-{index}", 60_000, 1920, 1080),
            )

        created = client.post("/api/batches", json={"source_ids": source_ids, "profile_id": "profile-comedy", "name": "API batch"})
        assert created.status_code == 202
        assert created.json()["source_count"] == 2
        assert created.json()["target_stage"] == "candidates"
        assert client.get(f"/api/batches/{created.json()['id']}").status_code == 200
        paused = client.post(f"/api/batches/{created.json()['id']}/pause")
        assert paused.status_code == 200
        assert paused.json()["status"] == "paused"
        resumed = client.post(f"/api/batches/{created.json()['id']}/resume")
        assert resumed.status_code == 200
        assert resumed.json()["status"] == "queued"

        preview = client.post("/api/agent/command", json={"text": "Make clips from both episodes", "source_ids": source_ids, "profile_id": "profile-comedy"})
        assert preview.status_code == 200
        assert preview.json()["job_preview"]["expected_videos"] == 2
        confirmed = client.post(f"/api/agent/plans/{preview.json()['plan_id']}/confirm")
        assert confirmed.status_code == 202
        assert confirmed.json()["plan"]["status"] == "executed"

        operations.db.execute(
            """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height)
            VALUES ('src-transcript-only','C:/transcript.mp4','transcript.mp4','.mp4',1000,'transcript-only-hash',60000,1920,1080)"""
        )
        transcript_batch = client.post("/api/batches", json={
            "source_ids": ["src-transcript-only"], "profile_id": "profile-comedy",
            "name": "Transcript only", "target_stage": "transcript",
        })
        assert transcript_batch.status_code == 202
        assert transcript_batch.json()["target_stage"] == "transcript"
        child = transcript_batch.json()["items"][0]
        payload = json.loads(operations.db.query_one("SELECT payload_json FROM processing_jobs WHERE id=?", (child["processing_job_id"],))["payload_json"])
        assert payload["target_stage"] == "transcript"
