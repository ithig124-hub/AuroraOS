"""Personal Hub routes: school, sport, practice and reading."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request

from ..deps import require_user
from . import _crud
from aurora_services import hub

router = APIRouter(prefix="/hub", tags=["hub"])


@router.get("")
def overview(
    request: Request,
    limit: int = Query(200, ge=1, le=500),
    current: dict = Depends(require_user),
) -> dict:
    return hub.overview(request.app.state.settings, limit=limit)


_crud.register(router, "/school", hub.SCHOOL)
_crud.register(router, "/sport", hub.SPORT)
_crud.register(router, "/music", hub.MUSIC)
_crud.register(router, "/reading", hub.READING)
