"""Focus Mode routes. Sessions are recorded here; the timer runs in the browser."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field

from ..deps import require_user, require_write
from ..errors import ApiError
from aurora_services import focus

router = APIRouter(prefix="/focus", tags=["focus"])


class SessionRequest(BaseModel):
    kind: str = "focus"
    minutes: int = 25
    planned_min: int | None = None
    completed: bool = True
    task: str = Field(default="", max_length=120)
    started_at: str = ""


def _raise(exc: focus.FocusError):
    raise ApiError(exc.status, exc.code, exc.message)


@router.get("")
def overview(
    request: Request,
    days: int = Query(focus.DEFAULT_DAYS, ge=1, le=focus.MAX_DAYS),
    day: str = Query(default=""),
    current: dict = Depends(require_user),
) -> dict:
    try:
        return focus.overview(request.app.state.settings, days=days, day=day)
    except focus.FocusError as exc:
        _raise(exc)


@router.post("/sessions")
def record_session(
    payload: SessionRequest,
    request: Request,
    current: dict = Depends(require_write),
) -> dict:
    try:
        session = focus.record(
            request.app.state.settings,
            kind=payload.kind,
            minutes=payload.minutes,
            planned_min=payload.planned_min,
            completed=payload.completed,
            task=payload.task,
            started_at=payload.started_at,
            actor=current["username"],
        )
    except focus.FocusError as exc:
        _raise(exc)
    return {"ok": True, "session": session}


@router.delete("/sessions/{session_id}")
def forget(session_id: str, request: Request, current: dict = Depends(require_write)) -> dict:
    """Remove one recorded session without touching the rest of the history."""
    try:
        return focus.forget(request.app.state.settings, session_id, current["username"])
    except focus.FocusError as exc:
        _raise(exc)


@router.post("/clear")
def clear(request: Request, current: dict = Depends(require_write)) -> dict:
    return focus.clear(request.app.state.settings, current["username"])
