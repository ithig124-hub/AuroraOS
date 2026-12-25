"""My Projects: status, progress, milestones and the running update log.

Deleting needs an explicit ``confirm`` flag, and the service is what enforces
it — a page cannot talk itself past the rule by sending a different request.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field

from ..deps import require_user, require_write
from ..errors import ApiError
from aurora_services import command

router = APIRouter(prefix="/projects", tags=["projects"])


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=command.MAX_NAME)
    area: str = Field(default="personal", max_length=20)
    summary: str = Field(default="", max_length=command.MAX_TEXT)
    status: str = Field(default="active", max_length=20)
    start_date: str = Field(default="", max_length=10)
    target_date: str = Field(default="", max_length=10)
    progress: int = Field(default=0, ge=0, le=100)


class ProjectPatch(BaseModel):
    name: str | None = Field(default=None, max_length=command.MAX_NAME * 2)
    area: str | None = Field(default=None, max_length=20)
    summary: str | None = Field(default=None, max_length=command.MAX_TEXT + 1024)
    status: str | None = Field(default=None, max_length=20)
    start_date: str | None = Field(default=None, max_length=10)
    target_date: str | None = Field(default=None, max_length=10)
    progress: int | None = Field(default=None, ge=0, le=100)
    pinned: bool | None = None


class MilestoneCreate(BaseModel):
    title: str = Field(min_length=1, max_length=command.MAX_NAME)
    due_date: str = Field(default="", max_length=10)


class MilestonePatch(BaseModel):
    title: str | None = Field(default=None, max_length=command.MAX_NAME * 2)
    due_date: str | None = Field(default=None, max_length=10)
    done: bool | None = None


class UpdateNote(BaseModel):
    body: str = Field(min_length=1, max_length=command.MAX_TEXT)


class Confirm(BaseModel):
    confirm: bool = False


def _guard(action):
    try:
        return action()
    except command.CommandError as exc:
        raise ApiError(exc.status, exc.code, exc.message) from None


@router.get("")
def list_projects(
    request: Request,
    area: str = "",
    status: str = "",
    include_archived: bool = Query(default=False),
    current: dict = Depends(require_user),
) -> dict:
    projects = _guard(
        lambda: command.list_projects(
            request.app.state.settings,
            area=area,
            status=status,
            include_archived=include_archived,
        )
    )
    return {"count": len(projects), "projects": projects, "areas": command.AREAS}


@router.post("")
def create_project(
    payload: ProjectCreate, request: Request, current: dict = Depends(require_write)
) -> dict:
    project = _guard(
        lambda: command.create_project(
            request.app.state.settings,
            name=payload.name,
            area=payload.area,
            summary=payload.summary,
            status=payload.status,
            start_date=payload.start_date,
            target_date=payload.target_date,
            progress=payload.progress,
            actor=current["username"],
        )
    )
    return {"ok": True, "project": project}


@router.get("/{project_id}")
def read_project(project_id: str, request: Request, current: dict = Depends(require_user)) -> dict:
    return {"project": _guard(lambda: command.get_project(request.app.state.settings, project_id))}


@router.patch("/{project_id}")
def update_project(
    project_id: str, payload: ProjectPatch, request: Request, current: dict = Depends(require_write)
) -> dict:
    if all(
        value is None
        for value in (
            payload.name,
            payload.area,
            payload.summary,
            payload.status,
            payload.start_date,
            payload.target_date,
            payload.progress,
            payload.pinned,
        )
    ):
        raise ApiError(400, "empty_update", "No project fields were supplied.")
    project = _guard(
        lambda: command.update_project(
            request.app.state.settings,
            project_id,
            name=payload.name,
            area=payload.area,
            summary=payload.summary,
            status=payload.status,
            start_date=payload.start_date,
            target_date=payload.target_date,
            progress=payload.progress,
            pinned=payload.pinned,
            actor=current["username"],
        )
    )
    return {"ok": True, "project": project}


@router.post("/{project_id}/delete")
def delete_project(
    project_id: str, payload: Confirm, request: Request, current: dict = Depends(require_write)
) -> dict:
    return _guard(
        lambda: command.delete_project(
            request.app.state.settings, project_id, confirm=payload.confirm, actor=current["username"]
        )
    )


@router.post("/{project_id}/milestones")
def add_milestone(
    project_id: str, payload: MilestoneCreate, request: Request, current: dict = Depends(require_write)
) -> dict:
    return _guard(
        lambda: command.add_milestone(
            request.app.state.settings,
            project_id,
            title=payload.title,
            due_date=payload.due_date,
            actor=current["username"],
        )
    )


@router.patch("/{project_id}/milestones/{milestone_id}")
def update_milestone(
    project_id: str,
    milestone_id: str,
    payload: MilestonePatch,
    request: Request,
    current: dict = Depends(require_write),
) -> dict:
    if payload.title is None and payload.due_date is None and payload.done is None:
        raise ApiError(400, "empty_update", "No milestone fields were supplied.")
    return _guard(
        lambda: command.update_milestone(
            request.app.state.settings,
            project_id,
            milestone_id,
            title=payload.title,
            due_date=payload.due_date,
            done=payload.done,
            actor=current["username"],
        )
    )


@router.post("/{project_id}/milestones/{milestone_id}/delete")
def delete_milestone(
    project_id: str,
    milestone_id: str,
    payload: Confirm,
    request: Request,
    current: dict = Depends(require_write),
) -> dict:
    return _guard(
        lambda: command.delete_milestone(
            request.app.state.settings,
            project_id,
            milestone_id,
            confirm=payload.confirm,
            actor=current["username"],
        )
    )


@router.post("/{project_id}/updates")
def add_update(
    project_id: str, payload: UpdateNote, request: Request, current: dict = Depends(require_write)
) -> dict:
    project = _guard(
        lambda: command.add_update(
            request.app.state.settings, project_id, body=payload.body, actor=current["username"]
        )
    )
    return {"ok": True, "project": project}
