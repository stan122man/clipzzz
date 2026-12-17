from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field

from .services.story_footage import StoryFootageService

router = APIRouter(prefix="/api/story-footage", tags=["local-story-footage"])


class SearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    profile_id: str = Field(max_length=200)
    library_path: str = Field(max_length=2000)
    query: str = Field(default="", max_length=300)


class InspectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    profile_id: str = Field(max_length=200)
    library_path: str = Field(max_length=2000)
    start: float = Field(ge=0, allow_inf_nan=False)
    end: float = Field(gt=0, allow_inf_nan=False)


class AttachRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    candidate_id: str = Field(max_length=200)
    proof_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    clip_start: float = Field(ge=0, allow_inf_nan=False)
    expected_revision: int = Field(ge=1)
    reason: str = Field(min_length=5, max_length=500)


@router.post("/search")
def search(payload: SearchRequest, request: Request):
    return StoryFootageService(request.app.state.operations).search(**payload.model_dump())


@router.post("/inspect")
def inspect(payload: InspectRequest, request: Request):
    return StoryFootageService(request.app.state.operations).inspect(**payload.model_dump())


@router.post("/attach")
def attach(payload: AttachRequest, request: Request):
    return StoryFootageService(request.app.state.operations).attach(**payload.model_dump())
