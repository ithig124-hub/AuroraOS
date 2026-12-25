"""Reminders. Coming due raises a real notification, not a silent list row."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from ..deps import require_user, require_write
from ..errors import ApiError
from aurora_services import command

router = APIRouter(prefix="/reminders", tags=["reminders"])


class ReminderCreate(BaseModel):
    text: str = Field(min_length=1, max_length=command.MAX_NAME)
    # ISO timestamp; a bare date means 09:00 UTC that day.
    due_at: str = Field(min_length=4, max_length=40)
    area: str = Field(default="personal", max_length=20)


class ReminderDone(BaseModel):
    done: bool = True


class Confirm(BaseModel):
    confirm: bool = False


def _guard(action):
    try:
        return action()
    except command.CommandError as exc:
        raise ApiError(exc.status, exc.code, exc.message) from None


@router.get("")
def list_reminders(
    request: Request,
    include_done: bool = True,
    limit: int = 100,
    current: dict = Depends(require_user),
) -> dict:
    settings = request.app.state.settings
    # Reading the list is when a due reminder should reach the bell, whether or
    # not the dashboard happens to be open. The service makes it idempotent.
    raised = command.raise_due_reminders(settings)
    reminders = _guard(
        lambda: command.list_reminders(settings, include_done=include_done, limit=limit)
    )
    return {"count": len(reminders), "reminders": reminders, "raised": raised}


@router.post("")
def create_reminder(
    payload: ReminderCreate, request: Request, current: dict = Depends(require_write)
) -> dict:
    reminder = _guard(
        lambda: command.create_reminder(
            request.app.state.settings,
            text=payload.text,
            due_at=payload.due_at,
            area=payload.area,
            actor=current["username"],
        )
    )
    return {"ok": True, "reminder": reminder}


@router.post("/{reminder_id}/done")
def complete_reminder(
    reminder_id: str,
    payload: ReminderDone,
    request: Request,
    current: dict = Depends(require_write),
) -> dict:
    reminder = _guard(
        lambda: command.complete_reminder(
            request.app.state.settings, reminder_id, done=payload.done, actor=current["username"]
        )
    )
    return {"ok": True, "reminder": reminder}


@router.post("/{reminder_id}/delete")
def delete_reminder(
    reminder_id: str, payload: Confirm, request: Request, current: dict = Depends(require_write)
) -> dict:
    return _guard(
        lambda: command.delete_reminder(
            request.app.state.settings, reminder_id, confirm=payload.confirm, actor=current["username"]
        )
    )
