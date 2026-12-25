"""Tasks across the five areas, with a project link when one applies."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from ..deps import require_user, require_write
from ..errors import ApiError
from aurora_services import command

router = APIRouter(prefix="/tasks", tags=["tasks"])


class TaskCreate(BaseModel):
    title: str = Field(min_length=1, max_length=command.MAX_NAME)
    area: str = Field(default="personal", max_length=20)
    project_id: str = Field(default="", max_length=40)
    priority: str = Field(default="normal", max_length=10)
    due_date: str = Field(default="", max_length=10)
    notes: str = Field(default="", max_length=command.MAX_NOTES)


class TaskPatch(BaseModel):
    title: str | None = Field(default=None, max_length=command.MAX_NAME * 2)
    notes: str | None = Field(default=None, max_length=command.MAX_NOTES + 512)
    area: str | None = Field(default=None, max_length=20)
    project_id: str | None = Field(default=None, max_length=40)
    priority: str | None = Field(default=None, max_length=10)
    due_date: str | None = Field(default=None, max_length=10)
    done: bool | None = None


class Confirm(BaseModel):
    confirm: bool = False


def _guard(action):
    try:
        return action()
    except command.CommandError as exc:
        raise ApiError(exc.status, exc.code, exc.message) from None


@router.get("")
def list_tasks(
    request: Request,
    area: str = "",
    status: str = "open",
    project_id: str = "",
    limit: int = 300,
    current: dict = Depends(require_user),
) -> dict:
    tasks = _guard(
        lambda: command.list_tasks(
            request.app.state.settings, area=area, status=status, project_id=project_id, limit=limit
        )
    )
    return {"count": len(tasks), "tasks": tasks, "areas": command.AREAS}


@router.post("")
def create_task(payload: TaskCreate, request: Request, current: dict = Depends(require_write)) -> dict:
    task = _guard(
        lambda: command.create_task(
            request.app.state.settings,
            title=payload.title,
            area=payload.area,
            project_id=payload.project_id,
            priority=payload.priority,
            due_date=payload.due_date,
            notes=payload.notes,
            actor=current["username"],
        )
    )
    return {"ok": True, "task": task}


@router.get("/{task_id}")
def read_task(task_id: str, request: Request, current: dict = Depends(require_user)) -> dict:
    return {"task": _guard(lambda: command.get_task(request.app.state.settings, task_id))}


@router.patch("/{task_id}")
def update_task(
    task_id: str, payload: TaskPatch, request: Request, current: dict = Depends(require_write)
) -> dict:
    if all(
        value is None
        for value in (
            payload.title,
            payload.notes,
            payload.area,
            payload.project_id,
            payload.priority,
            payload.due_date,
            payload.done,
        )
    ):
        raise ApiError(400, "empty_update", "No task fields were supplied.")
    task = _guard(
        lambda: command.update_task(
            request.app.state.settings,
            task_id,
            title=payload.title,
            notes=payload.notes,
            area=payload.area,
            project_id=payload.project_id,
            priority=payload.priority,
            due_date=payload.due_date,
            done=payload.done,
            actor=current["username"],
        )
    )
    return {"ok": True, "task": task}


@router.post("/{task_id}/delete")
def delete_task(
    task_id: str, payload: Confirm, request: Request, current: dict = Depends(require_write)
) -> dict:
    return _guard(
        lambda: command.delete_task(
            request.app.state.settings, task_id, confirm=payload.confirm, actor=current["username"]
        )
    )
