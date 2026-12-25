"""Home services routes: list with live probe results, add, remove."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request

from ..deps import require_user, require_write
from ..errors import ApiError
from aurora_services import home_services, records

router = APIRouter(prefix="/services", tags=["services"])


def _fail(exc: records.RecordError) -> ApiError:
    return ApiError(exc.status, exc.code, exc.message)


@router.get("")
def overview(request: Request, current: dict = Depends(require_user)) -> dict:
    return home_services.overview(request.app.state.settings)


@router.post("")
def add_service(
    payload: dict[str, Any], request: Request, current: dict = Depends(require_write)
) -> dict:
    try:
        item = records.create(
            request.app.state.settings, home_services.SERVICES, payload, current["username"]
        )
    except records.RecordError as exc:
        raise _fail(exc) from None
    return {"ok": True, "item": item}


@router.delete("/{service_id}")
def remove_service(
    service_id: str, request: Request, current: dict = Depends(require_write)
) -> dict:
    try:
        return records.delete(
            request.app.state.settings,
            home_services.SERVICES,
            service_id,
            current["username"],
        )
    except records.RecordError as exc:
        raise _fail(exc) from None
