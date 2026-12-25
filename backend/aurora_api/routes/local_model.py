"""The model Aurora installs for itself: status, install, start, stop, remove.

Installing downloads a model and a llama.cpp build; it is a write, so it is a
POST, and the page asks first. Removing a downloaded model is also a write and
is confirmed in the interface. Nothing here accepts a URL from the client: a
request may name one of the models Aurora knows, never a place to fetch from.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from .. import db
from ..deps import require_user, require_write
from ..errors import ApiError
from aurora_services import local_model

router = APIRouter(prefix="/xander/local", tags=["xander"])


class InstallRequest(BaseModel):
    model: str = Field(default="qwen2.5-0.5b", max_length=60)


def _fail(exc: local_model.LocalModelError) -> ApiError:
    return ApiError(exc.status, exc.code, exc.message)


def _audit(request: Request, actor: str, action: str, detail: str) -> None:
    with db.session(request.app.state.settings) as conn:
        db.audit(conn, actor, action, "local-model", "ok", detail[:200])


@router.get("")
def status(request: Request, current: dict = Depends(require_user)) -> dict:
    return local_model.status(request.app.state.settings)


@router.post("/install")
def install(
    payload: InstallRequest, request: Request, current: dict = Depends(require_write)
) -> dict:
    settings = request.app.state.settings
    try:
        result = local_model.install(settings, payload.model)
    except local_model.LocalModelError as exc:
        raise _fail(exc) from None
    _audit(request, current["username"], "model.install", payload.model)
    return result


@router.post("/start")
def start(request: Request, current: dict = Depends(require_write)) -> dict:
    settings = request.app.state.settings
    try:
        result = local_model.start(settings)
    except local_model.LocalModelError as exc:
        raise _fail(exc) from None
    _audit(request, current["username"], "model.start", str(result.get("port")))
    return {"ok": True, **result, "status": local_model.status(settings)}


@router.post("/stop")
def stop(request: Request, current: dict = Depends(require_write)) -> dict:
    settings = request.app.state.settings
    result = local_model.stop(settings)
    _audit(request, current["username"], "model.stop", "")
    return {**result, "status": local_model.status(settings)}


@router.delete("/model")
def remove(request: Request, current: dict = Depends(require_write)) -> dict:
    settings = request.app.state.settings
    try:
        result = local_model.remove_model(settings)
    except local_model.LocalModelError as exc:
        raise _fail(exc) from None
    _audit(request, current["username"], "model.remove", str(result.get("removed")))
    return {**result, "status": local_model.status(settings)}
