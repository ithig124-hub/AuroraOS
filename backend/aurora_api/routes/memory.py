"""Memory Archive routes: items and albums."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request

from ..deps import require_user
from . import _crud
from aurora_services import memory

router = APIRouter(prefix="/memory", tags=["memory"])


@router.get("")
def overview(
    request: Request,
    limit: int = Query(200, ge=1, le=500),
    current: dict = Depends(require_user),
) -> dict:
    return memory.overview(request.app.state.settings, limit=limit)


_crud.register(router, "/items", memory.ITEMS)
_crud.register(router, "/albums", memory.ALBUMS)
