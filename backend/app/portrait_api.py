from __future__ import annotations

import json
import asyncio
from typing import Any, Literal
from uuid import uuid4

from fastapi import APIRouter, Request, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field

from .services.portrait import PortraitService
from .services.timelines import TimelineError
from .services.agent_errors import public_agent_error

router = APIRouter(prefix="/api/portrait", tags=["portrait-editor"])


def service(request: Request) -> PortraitService:
    ops = request.app.state.operations
    # Uses this running app library; the isolated test launcher remains separate.
    return ops.portrait


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class FramingRequest(StrictModel):
    scene_ids: list[str] = Field(min_length=1, max_length=100)
    framing: dict[str, Any]
    revision: int = Field(ge=1)


class ReviewRequest(StrictModel):
    scene_id: str
    status: Literal["checked", "attention"]
    note: str = Field(min_length=1, max_length=1200)
    revision: int = Field(ge=1)


class QueueRequest(StrictModel):
    candidate_id: str
    kind: Literal["direct", "preview", "proxy"]
    scene_ids: list[str] = Field(default_factory=list, max_length=100)
    model: str | None = Field(default=None, max_length=160)


class ToolRequest(StrictModel):
    token: str
    data: dict[str, Any] = Field(default_factory=dict)


class RestoreRequest(StrictModel):
    revision: int = Field(ge=1)


class PreferenceRequest(StrictModel):
    instructions: str = Field(max_length=4000)


class PauseRequest(StrictModel):
    paused: bool


@router.get("/library")
def library(request: Request):
    svc = service(request)
    sources = svc.db.query_all("SELECT id,filename FROM sources ORDER BY created_at DESC")
    clips = svc.db.query_all("SELECT id,title,source_id,profile_id,start_ms,end_ms FROM clip_candidates WHERE building=0 ORDER BY start_ms")
    return {"sources": sources, "clips": clips, "isolated": (svc.config.data_dir / "isolation.json").is_file()}


@router.get("/clips/{candidate_id}")
def inspect(candidate_id: str, request: Request):
    return service(request).inspect(candidate_id)


@router.get("/clips/{candidate_id}/editing-status")
def editing_status(candidate_id: str, request: Request):
    svc = service(request)
    timeline = svc.db.query_one("SELECT current_revision FROM edit_timelines WHERE candidate_id=?", (candidate_id,))
    if not timeline:
        raise TimelineError("Clip timeline not found.")
    job = svc.db.query_one("""SELECT id,status,stage,error,payload_json FROM portrait_jobs
        WHERE candidate_id=? AND kind='direct'
        ORDER BY CASE WHEN status IN ('queued','running') THEN 0 ELSE 1 END, rowid DESC LIMIT 1""", (candidate_id,))
    public = None
    if job:
        from .services.codex_agent import editor_name
        # The payload holds the private session token; expose only who is editing.
        public = {key: value for key, value in dict(job).items() if key != "payload_json"}
        public["error"] = public_agent_error(job["error"]) if job["error"] else None
        public["editor"] = editor_name(json.loads(job["payload_json"] or "{}").get("model"))
    return {"revision": timeline["current_revision"], "active": bool(job and job["status"] in {"queued", "running"}),
            "job": public}


@router.get("/clips/{candidate_id}/frame")
def frame(candidate_id: str, scene_id: str, time: float, kind: Literal["source", "portrait"], revision: int, request: Request):
    return FileResponse(service(request).frame(candidate_id, scene_id, time, kind, revision), media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400, immutable"})


@router.post("/clips/{candidate_id}/framing")
def framing(candidate_id: str, payload: FramingRequest, request: Request):
    svc = service(request)
    with svc.lock:
        _, _, before, revision = svc.context(candidate_id)
        result = svc.set_framing(candidate_id, payload.scene_ids, payload.framing, payload.revision)
        svc.db.execute("INSERT INTO portrait_jobs(id,candidate_id,kind,status,stage,payload_json,result_json) VALUES (?,?,?,'completed','Human framing correction',?,?)",
            ("portrait-" + uuid4().hex, candidate_id, "manual", json.dumps({"timeline": before, "revision": revision}), json.dumps(result)))
    return result


@router.post("/clips/{candidate_id}/review")
def review(candidate_id: str, payload: ReviewRequest, request: Request):
    return service(request).review(candidate_id, payload.scene_id, payload.status, payload.note, payload.revision)


@router.get("/clips/{candidate_id}/similar")
def similar(candidate_id: str, scene_id: str, revision: int, request: Request):
    return service(request).similar(candidate_id, scene_id, revision)


@router.put("/preferences/{profile_id}")
def preferences(profile_id: str, payload: PreferenceRequest, request: Request):
    svc = service(request)
    if not svc.db.query_one("SELECT id FROM page_profiles WHERE id=?", (profile_id,)):
        raise TimelineError("Show not found.")
    svc.db.execute("INSERT INTO portrait_preferences(profile_id,instructions) VALUES (?,?) ON CONFLICT(profile_id) DO UPDATE SET instructions=excluded.instructions,updated_at=CURRENT_TIMESTAMP", (profile_id, payload.instructions.strip()))
    return {"saved": True}


@router.get("/jobs")
def jobs(request: Request):
    return service(request).jobs()


@router.post("/jobs")
def queue(payload: QueueRequest, request: Request):
    return service(request).queue(payload.candidate_id, payload.kind, payload.scene_ids, str(request.base_url).rstrip("/") + "/api", payload.model)


@router.get("/jobs/{job_id}")
async def job_status(job_id: str, request: Request, wait_seconds: float = Query(default=0, ge=0, le=60)):
    svc = service(request)
    row = svc.job(job_id)
    # Async bounded wait: one agent tool call, without occupying a thread or
    # blocking normal editing/media requests. UI status reads remain immediate.
    deadline = asyncio.get_running_loop().time() + wait_seconds
    while row["status"] in {"queued", "running"} and not svc.closed.is_set():
        remaining = deadline - asyncio.get_running_loop().time()
        if remaining <= 0 or await request.is_disconnected():
            break
        await asyncio.sleep(min(.5, remaining))
        row = svc.job(job_id)
    # Never expose the private scene-tool token or full saved baseline.
    return {**{key: row[key] for key in ("id", "candidate_id", "kind", "status", "stage", "error")},
            "error": public_agent_error(row["error"]) if row["error"] else None,
            "result": json.loads(row["result_json"])}


@router.put("/queue")
def pause(payload: PauseRequest, request: Request):
    service(request).paused = payload.paused
    return {"paused": payload.paused}


@router.post("/jobs/{job_id}/cancel")
def cancel(job_id: str, request: Request):
    svc = service(request); svc.job(job_id)
    svc.db.execute("UPDATE portrait_jobs SET cancel_requested=1 WHERE id=?", (job_id,))
    return {"requested": True}


@router.post("/jobs/{job_id}/restore")
def restore(job_id: str, payload: RestoreRequest, request: Request):
    return service(request).undo(job_id, payload.revision)


@router.get("/jobs/{job_id}/preview")
def preview(job_id: str, request: Request):
    svc = service(request); job = svc.job(job_id)
    if job["kind"] != "preview" or job["status"] != "completed":
        raise TimelineError("The draft preview is not ready.")
    return FileResponse(svc.root / (job["id"] + ".mp4"), media_type="video/mp4")


@router.post("/jobs/{job_id}/tool/{operation}")
def tool(job_id: str, operation: str, payload: ToolRequest, request: Request):
    return service(request).tool(job_id, payload.token, operation, payload.data)
