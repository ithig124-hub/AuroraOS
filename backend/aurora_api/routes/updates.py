"""Wireless updates from GitHub releases, with a watchdog rollback."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from ..deps import require_user, require_write
from ..errors import ApiError
from aurora_services import updater

router = APIRouter(prefix="/updates", tags=["updates"])


class ApplyRequest(BaseModel):
    confirm: bool = False
    version: str = Field(default="", max_length=32)


class TokenRequest(BaseModel):
    token: str = Field(default="", max_length=400)


@router.get("")
def update_status(request: Request, current: dict = Depends(require_user)) -> dict:
    return updater.status(request.app.state.settings)


@router.get("/check")
def update_check(request: Request, current: dict = Depends(require_user)) -> dict:
    """Read the latest release from GitHub. Nothing local changes."""
    return updater.check_update(request.app.state.settings)


@router.get("/diagnostics")
def update_diagnostics(request: Request, current: dict = Depends(require_user)) -> dict:
    """Version, service state, permissions and the last error, as text to copy."""
    return updater.diagnostics(request.app.state.settings)


@router.post("/apply")
def update_apply(
    payload: ApplyRequest, request: Request, current: dict = Depends(require_write)
) -> dict:
    try:
        return updater.apply_update(
            request.app.state.settings,
            current["username"],
            confirm=payload.confirm,
            expected_version=payload.version,
        )
    except updater.UpdateError as exc:
        raise ApiError(exc.status, exc.code, exc.message, fix=exc.fix) from None


@router.post("/restart")
def update_restart(request: Request, current: dict = Depends(require_write)) -> dict:
    """Ask the service manager to restart Aurora (used when the auto-restart failed)."""
    result = updater._request_restart()  # noqa: SLF001 - same package
    if not result.get("requested"):
        message = "Aurora could not restart itself."
        if result.get("detail"):
            message += f" Cause: {result['detail']}"
        raise ApiError(
            503,
            "restart_unavailable",
            message,
            fix=result.get("fix") or updater.RESTART_FIX,
        )
    return {"ok": True, **result}


@router.post("/token")
def update_token(payload: TokenRequest, request: Request, current: dict = Depends(require_write)) -> dict:
    """Save (or clear) an optional GitHub token for a private fork."""
    updater.save_token(request.app.state.settings, payload.token)
    return {"ok": True, "token_configured": bool(updater.saved_token(request.app.state.settings))}


@router.post("/rollback")
def update_rollback(request: Request, current: dict = Depends(require_write)) -> dict:
    try:
        return updater.rollback(
            request.app.state.settings,
            "Rollback requested from Settings.",
            actor=current["username"],
        )
    except updater.UpdateError as exc:
        raise ApiError(exc.status, exc.code, exc.message, fix=exc.fix) from None
