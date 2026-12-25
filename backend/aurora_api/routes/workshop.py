"""Workshop routes: components, journal entries and builds."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request

from ..deps import require_user
from . import _crud
from aurora_services import workshop

router = APIRouter(prefix="/workshop", tags=["workshop"])


@router.get("")
def overview(
    request: Request,
    limit: int = Query(200, ge=1, le=500),
    current: dict = Depends(require_user),
) -> dict:
    return workshop.overview(request.app.state.settings, limit=limit)


_crud.register(router, "/components", workshop.COMPONENTS)
_crud.register(router, "/journal", workshop.JOURNAL)
_crud.register(router, "/builds", workshop.BUILDS)
