"""Remote Access page API: status, connect to the Worker, turn on or off."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from .. import db
from ..deps import client_ip, require_user, require_write
from ..errors import ApiError
from aurora_services import remote_access

router = APIRouter(prefix="/remote-access", tags=["remote-access"])


class ConfigureRequest(BaseModel):
    url: str = Field(default="", max_length=300)
    key: str = Field(default="", max_length=200)
    confirm: bool = False


class ToggleRequest(BaseModel):
    confirm: bool = False


class VerifyRequest(BaseModel):
    wait: int = Field(default=60, ge=1, le=120)


def _audit(settings, username: str, action: str, target: str, outcome: str, detail: str, ip: str) -> None:
    with db.session(settings) as conn:
        db.audit(conn, username, action, target[:200], outcome, detail[:300], ip)


@router.get("")
def remote_admin_status(request: Request, current: dict = Depends(require_user)) -> dict:
    settings = request.app.state.settings
    return remote_access.admin_status(settings)


@router.post("/configure")
def remote_configure(payload: ConfigureRequest, request: Request, current: dict = Depends(require_write)) -> dict:
    settings = request.app.state.settings
    ip = client_ip(request)
    username = current["username"]
    if payload.confirm is not True:
        raise ApiError(400, "confirmation_required", "Confirm that this Pi should use this remote address and key.")
    try:
        state = remote_access.write_config(settings, payload.url, payload.key)
    except ValueError as exc:
        _audit(settings, username, "remote.configure", payload.url.strip()[:200], "denied", f"invalid_config: {exc}", ip)
        raise ApiError(400, "invalid_remote_config", str(exc)) from None
    applied = remote_access.apply_tunnel(settings)
    outcome = "ok" if applied.get("ok") else "error"
    detail = f"provider={state['provider']} saved=true apply={applied.get('ok')}"
    _audit(settings, username, "remote.configure", state["url"], outcome, detail, ip)
    return {**remote_access.admin_status(settings), "apply": applied}


@router.post("/enable")
def remote_enable(payload: ToggleRequest, request: Request, current: dict = Depends(require_write)) -> dict:
    settings = request.app.state.settings
    ip = client_ip(request)
    username = current["username"]
    if payload.confirm is not True:
        raise ApiError(400, "confirmation_required", "Confirm that remote access should be turned on.")
    try:
        state = remote_access.set_enabled(settings, True)
    except ValueError as exc:
        _audit(settings, username, "remote.enable", "", "denied", str(exc), ip)
        raise ApiError(
            409,
            "remote_not_configured",
            str(exc),
            fix="Type the remote address and remote key from your Cloudflare Worker setup, then press Save and turn on.",
        ) from None
    applied = remote_access.apply_tunnel(settings)
    _audit(
        settings,
        username,
        "remote.enable",
        state["url"],
        "ok" if applied.get("ok") else "error",
        f"apply={applied.get('ok')}",
        ip,
    )
    return {**remote_access.admin_status(settings), "apply": applied}


@router.post("/verify")
def remote_verify(request: Request, payload: VerifyRequest | None = None, current: dict = Depends(require_write)) -> dict:
    """Wait for the saved https bridge address to answer through Cloudflare."""
    settings = request.app.state.settings
    ip = client_ip(request)
    username = current["username"]
    wait = payload.wait if payload is not None else 60
    result = remote_access.verify_public(settings, timeout=wait)
    _audit(
        settings,
        username,
        "remote.verify",
        str(result.get("url") or "")[:200],
        "ok" if result.get("ok") else "error",
        f"attempts={result.get('attempts', 0)} status={result.get('status_code', 0)}",
        ip,
    )
    return result


@router.post("/disable")
def remote_disable(request: Request, current: dict = Depends(require_write)) -> dict:
    settings = request.app.state.settings
    ip = client_ip(request)
    username = current["username"]
    state = remote_access.set_enabled(settings, False)
    applied = remote_access.apply_tunnel(settings)
    _audit(
        settings,
        username,
        "remote.disable",
        state["url"],
        "ok" if applied.get("ok") else "error",
        f"apply={applied.get('ok')}",
        ip,
    )
    return {**remote_access.admin_status(settings), "apply": applied}
