"""Knowledge Garden routes: decisions plus the graph they build."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from ..deps import require_user
from . import _crud
from aurora_services import knowledge

router = APIRouter(prefix="/knowledge", tags=["knowledge"])


@router.get("/graph")
def graph(request: Request, current: dict = Depends(require_user)) -> dict:
    return knowledge.graph(request.app.state.settings)


_crud.register(router, "/decisions", knowledge.DECISIONS)
