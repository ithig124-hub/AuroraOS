"""Living World route: one read-only ambient reading."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from ..deps import require_user
from aurora_services import living

router = APIRouter(prefix="/living", tags=["living"])


@router.get("")
def overview(request: Request, current: dict = Depends(require_user)) -> dict:
    return living.overview(request.app.state.settings)
