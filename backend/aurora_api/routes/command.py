"""The command centre's own endpoints: overview, search, rooms and capture.

These read across the other tables on purpose. One request gives the hub, the
palette and a room the same numbers, so no two surfaces can disagree.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from ..deps import require_user, require_write
from ..errors import ApiError
from aurora_services import command

router = APIRouter(prefix="/command", tags=["command"])


class Capture(BaseModel):
    kind: str = Field(max_length=20)
    text: str = Field(min_length=1, max_length=command.MAX_TEXT)
    area: str = Field(default="personal", max_length=20)
    project_id: str = Field(default="", max_length=40)
    due_at: str = Field(default="", max_length=40)
    priority: str = Field(default="normal", max_length=10)


def _guard(action):
    try:
        return action()
    except command.CommandError as exc:
        raise ApiError(exc.status, exc.code, exc.message) from None


@router.get("/areas")
def areas(current: dict = Depends(require_user)) -> dict:
    return {
        "areas": command.AREAS,
        "project_statuses": [
            {"id": key, "label": label} for key, label in command.PROJECT_STATUS_LABELS.items()
        ],
        "idea_statuses": [
            {"id": key, "label": label} for key, label in command.IDEA_STATUS_LABELS.items()
        ],
        "priorities": list(command.TASK_PRIORITIES),
        "timeline_kinds": list(command.TIMELINE_KINDS),
        "capture_kinds": list(command.CAPTURE_KINDS),
    }


@router.get("/overview")
def overview(request: Request, current: dict = Depends(require_user)) -> dict:
    return _guard(lambda: command.overview(request.app.state.settings))


@router.get("/search")
def search(request: Request, q: str = "", current: dict = Depends(require_user)) -> dict:
    hits = _guard(lambda: command.search(request.app.state.settings, q))
    return {"query": q, "count": len(hits), "hits": hits}


@router.get("/room/{area}")
def room(area: str, request: Request, current: dict = Depends(require_user)) -> dict:
    return _guard(lambda: command.room(request.app.state.settings, area))


@router.post("/capture")
def capture(payload: Capture, request: Request, current: dict = Depends(require_write)) -> dict:
    result = _guard(
        lambda: command.capture(
            request.app.state.settings,
            kind=payload.kind,
            text=payload.text,
            area=payload.area,
            project_id=payload.project_id,
            due_at=payload.due_at,
            priority=payload.priority,
            actor=current["username"],
        )
    )
    return {"ok": True, **result}


@router.get("/diagnostics")
def diagnostics(request: Request, current: dict = Depends(require_user)) -> dict:
    return _guard(
        lambda: command.diagnostics(request.app.state.settings, request.app.state.metrics)
    )
