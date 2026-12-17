from typing import Literal
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

router = APIRouter(prefix="/api/candidates/{candidate_id}/image-maker", tags=["image-maker"])


class ImageRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    message: str = Field(min_length=1, max_length=6000)
    timeline: dict
    aspect: Literal["9:16", "16:9", "1:1"] = "9:16"
    include_video: bool = False
    source_time: float | None = Field(default=None, ge=0, allow_inf_nan=False)


@router.get("")
def history(candidate_id: str, request: Request):
    return request.app.state.image_maker.history(candidate_id)


@router.post("")
def submit(candidate_id: str, payload: ImageRequest, request: Request):
    try:
        return request.app.state.image_maker.submit(candidate_id, **payload.model_dump())
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/{turn_id}/stop")
def stop(candidate_id: str, turn_id: str, request: Request):
    request.app.state.image_maker.cancel(candidate_id, turn_id)
    return {"stopped": True}
