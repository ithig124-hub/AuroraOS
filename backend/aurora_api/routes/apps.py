"""App Garden routes. Only catalogue ids and fixed actions are accepted."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request

from .. import db
from ..deps import require_write, require_user
from ..errors import ApiError
from aurora_services import apps

router = APIRouter(prefix="/apps", tags=["apps"])


@router.get("")
def catalogue(request: Request, current: dict = Depends(require_user)) -> dict:
    return apps.catalogue(request.app.state.settings)


@router.get("/{app_id}")
def detail(app_id: str, request: Request, current: dict = Depends(require_user)) -> dict:
    data = apps.catalogue(request.app.state.settings)
    for item in data["items"]:
        if item["id"] == app_id:
            return item
    raise ApiError(404, "not_found", "That application is not in the Aurora catalogue.")


@router.post("/{app_id}/{action}")
def act(
    app_id: str,
    action: str,
    request: Request,
    current: dict = Depends(require_write),
) -> dict:
    if action not in {"install", "remove", "start", "stop", "restart"}:
        raise ApiError(404, "unknown_action", "That action is not supported.")
    try:
        apps.get_item(app_id)
    except KeyError:
        raise ApiError(404, "not_found", "That application is not in the Aurora catalogue.") from None
    reply = apps.action(request.app.state.settings, request.app.state.jobs, app_id, action, current["username"])
    ok = bool(reply.get("ok"))
    message = "" if ok else (reply.get("error") or {}).get("message", "The action did not complete.")
    with db.session(request.app.state.settings) as conn:
        db.audit(conn, current["username"], f"apps.{action}", app_id, "ok" if ok else "error", message[:300])
        db.insert_notification(
            conn,
            "success" if ok else "warning",
            f"{app_id}: {action} {'completed' if ok else 'failed'}",
            message,
            source="apps",
        )
    if not ok:
        raise ApiError(409, (reply.get("error") or {}).get("code", "action_failed"), message)
    return {"ok": True, "result": reply.get("result", {})}


@router.get("/{app_id}/logs")
def logs(
    app_id: str,
    request: Request,
    lines: int = Query(120, ge=10, le=400),
    current: dict = Depends(require_user),
) -> dict:
    try:
        return apps.logs(request.app.state.settings, app_id, lines)
    except KeyError:
        raise ApiError(404, "not_found", "That application is not in the Aurora catalogue.") from None
