"""The personal timeline: what happened, written down without being invented.

Events written by Aurora itself (a task finished, a milestone reached) cannot be
deleted — they record something that happened. Entries the owner typed can be.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from ..deps import require_user, require_write
from ..errors import ApiError
from aurora_services import command

router = APIRouter(prefix="/timeline", tags=["timeline"])


class EventCreate(BaseModel):
    title: str = Field(min_length=1, max_length=command.MAX_NAME)
    body: str = Field(default="", max_length=command.MAX_TEXT)
    kind: str = Field(default="note", max_length=20)
    area: str = Field(default="", max_length=20)
    project_id: str = Field(default="", max_length=40)
    ts: str = Field(default="", max_length=40)


class Confirm(BaseModel):
    confirm: bool = False


def _guard(action):
    try:
        return action()
    except command.CommandError as exc:
        raise ApiError(exc.status, exc.code, exc.message) from None


@router.get("")
def list_events(
    request: Request,
    limit: int = 60,
    before: str = "",
    area: str = "",
    project_id: str = "",
    current: dict = Depends(require_user),
) -> dict:
    events = _guard(
        lambda: command.list_events(
            request.app.state.settings, limit=limit, before=before, area=area, project_id=project_id
        )
    )
    return {
        "count": len(events),
        "events": events,
        "areas": command.AREAS,
        "kinds": list(command.TIMELINE_KINDS),
    }


@router.post("")
def add_event(payload: EventCreate, request: Request, current: dict = Depends(require_write)) -> dict:
    event = _guard(
        lambda: command.add_event(
            request.app.state.settings,
            title=payload.title,
            body=payload.body,
            kind=payload.kind,
            area=payload.area,
            project_id=payload.project_id,
            ts=payload.ts,
            actor=current["username"],
        )
    )
    return {"ok": True, "event": event}


@router.post("/{event_id}/delete")
def delete_event(
    event_id: str, payload: Confirm, request: Request, current: dict = Depends(require_write)
) -> dict:
    return _guard(
        lambda: command.delete_event(
            request.app.state.settings, event_id, confirm=payload.confirm, actor=current["username"]
        )
    )
