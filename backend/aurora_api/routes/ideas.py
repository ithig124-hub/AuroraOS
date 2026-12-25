"""The Idea Vault: capture, tag, park, and promote into a real project."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from ..deps import require_user, require_write
from ..errors import ApiError
from aurora_services import command

router = APIRouter(prefix="/ideas", tags=["ideas"])


class IdeaCreate(BaseModel):
    title: str = Field(min_length=1, max_length=command.MAX_NAME)
    body: str = Field(default="", max_length=command.MAX_TEXT)
    area: str = Field(default="personal", max_length=20)
    tags: list[str] = Field(default_factory=list, max_length=command.MAX_TAGS)


class IdeaPatch(BaseModel):
    title: str | None = Field(default=None, max_length=command.MAX_NAME * 2)
    body: str | None = Field(default=None, max_length=command.MAX_TEXT + 1024)
    area: str | None = Field(default=None, max_length=20)
    tags: list[str] | None = None
    status: str | None = Field(default=None, max_length=20)


class Confirm(BaseModel):
    confirm: bool = False


def _guard(action):
    try:
        return action()
    except command.CommandError as exc:
        raise ApiError(exc.status, exc.code, exc.message) from None


@router.get("")
def list_ideas(
    request: Request,
    area: str = "",
    status: str = "",
    limit: int = 200,
    current: dict = Depends(require_user),
) -> dict:
    ideas = _guard(
        lambda: command.list_ideas(request.app.state.settings, area=area, status=status, limit=limit)
    )
    return {
        "count": len(ideas),
        "ideas": ideas,
        "statuses": [
            {"id": key, "label": label} for key, label in command.IDEA_STATUS_LABELS.items()
        ],
        "areas": command.AREAS,
    }


@router.post("")
def create_idea(payload: IdeaCreate, request: Request, current: dict = Depends(require_write)) -> dict:
    idea = _guard(
        lambda: command.create_idea(
            request.app.state.settings,
            title=payload.title,
            body=payload.body,
            area=payload.area,
            tags=payload.tags,
            actor=current["username"],
        )
    )
    return {"ok": True, "idea": idea}


@router.get("/{idea_id}")
def read_idea(idea_id: str, request: Request, current: dict = Depends(require_user)) -> dict:
    return {"idea": _guard(lambda: command.get_idea(request.app.state.settings, idea_id))}


@router.patch("/{idea_id}")
def update_idea(
    idea_id: str, payload: IdeaPatch, request: Request, current: dict = Depends(require_write)
) -> dict:
    if all(
        value is None
        for value in (payload.title, payload.body, payload.area, payload.tags, payload.status)
    ):
        raise ApiError(400, "empty_update", "No idea fields were supplied.")
    idea = _guard(
        lambda: command.update_idea(
            request.app.state.settings,
            idea_id,
            title=payload.title,
            body=payload.body,
            area=payload.area,
            tags=payload.tags,
            status=payload.status,
            actor=current["username"],
        )
    )
    return {"ok": True, "idea": idea}


@router.post("/{idea_id}/delete")
def delete_idea(
    idea_id: str, payload: Confirm, request: Request, current: dict = Depends(require_write)
) -> dict:
    return _guard(
        lambda: command.delete_idea(
            request.app.state.settings, idea_id, confirm=payload.confirm, actor=current["username"]
        )
    )


@router.post("/{idea_id}/promote")
def promote_idea(
    idea_id: str, payload: Confirm, request: Request, current: dict = Depends(require_write)
) -> dict:
    """Create a project from an idea. The idea stays, linked to its project."""
    return _guard(
        lambda: command.promote_idea(
            request.app.state.settings, idea_id, confirm=payload.confirm, actor=current["username"]
        )
    )
