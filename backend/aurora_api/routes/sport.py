"""Sports tracker routes (Personal Hub, phase 6).

Mounted under /hub/sport so it sits beside the older sport record list; the two
paths never collide because the record list only answers exact /hub/sport.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from ..deps import require_user, require_write
from ..errors import ApiError
from aurora_services import sport

router = APIRouter(prefix="/hub/sport", tags=["sport"])


def _fail(exc: sport.SportError) -> ApiError:
    return ApiError(exc.status, exc.code, exc.message)


class GpxImport(BaseModel):
    gpx: str = Field(default="", max_length=sport.MAX_GPX_BYTES + 1024)
    activity: str = Field(default="", max_length=16)
    date: str = Field(default="", max_length=10)


@router.get("/overview")
def sport_overview(
    request: Request,
    today: str = Query(default="", max_length=10),
    limit: int = Query(200, ge=1, le=500),
    current: dict = Depends(require_user),
) -> dict:
    try:
        return sport.overview(request.app.state.settings, today=today, limit=limit)
    except sport.SportError as exc:
        raise _fail(exc) from None


@router.get("/sessions")
def sport_sessions(
    request: Request,
    limit: int = Query(200, ge=1, le=500),
    current: dict = Depends(require_user),
) -> dict:
    items = sport.list_sessions(request.app.state.settings, limit=limit)
    return {"count": len(items), "items": items, "limit": limit}


@router.post("/sessions")
def sport_create(
    payload: dict[str, Any],
    request: Request,
    current: dict = Depends(require_write),
) -> dict:
    try:
        item = sport.create_session(request.app.state.settings, payload, current["username"])
    except sport.SportError as exc:
        raise _fail(exc) from None
    return {"ok": True, "item": item}


@router.post("/import-gpx")
def sport_import_gpx(
    payload: GpxImport,
    request: Request,
    current: dict = Depends(require_write),
) -> dict:
    try:
        item = sport.import_gpx(
            request.app.state.settings,
            payload.gpx,
            current["username"],
            activity=payload.activity,
            date=payload.date,
        )
    except sport.SportError as exc:
        raise _fail(exc) from None
    return {"ok": True, "item": item}


@router.get("/sessions/{session_id}")
def sport_read(
    session_id: str, request: Request, current: dict = Depends(require_user)
) -> dict:
    try:
        return {"item": sport.get_session(request.app.state.settings, session_id)}
    except sport.SportError as exc:
        raise _fail(exc) from None


@router.get("/sessions/{session_id}/gpx")
def sport_export_gpx(
    session_id: str, request: Request, current: dict = Depends(require_user)
) -> Response:
    try:
        text, filename = sport.export_gpx(request.app.state.settings, session_id)
    except sport.SportError as exc:
        raise _fail(exc) from None
    return Response(
        content=text,
        media_type="application/gpx+xml",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


@router.delete("/sessions/{session_id}")
def sport_delete(
    session_id: str,
    request: Request,
    confirm: bool = Query(default=False),
    current: dict = Depends(require_write),
) -> dict:
    try:
        return sport.delete_session(
            request.app.state.settings, session_id, current["username"], confirm=confirm
        )
    except sport.SportError as exc:
        raise _fail(exc) from None
