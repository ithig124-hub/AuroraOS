"""Network Centre route: read-only device list from the kernel neighbour table."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from ..deps import require_user
from aurora_services import network

router = APIRouter(prefix="/network", tags=["network"])


@router.get("")
def overview(request: Request, current: dict = Depends(require_user)) -> dict:
    return network.overview(request.app.state.settings)
