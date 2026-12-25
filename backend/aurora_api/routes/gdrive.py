"""Google Drive routes: connect from the web UI, find CHILLDRIVE and upload."""

from __future__ import annotations

import urllib.parse

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field

from ..deps import require_user, require_write
from ..errors import ApiError
from aurora_services import gdrive

router = APIRouter(prefix="/gdrive", tags=["gdrive"])


def _translate(exc: gdrive.DriveError):
    raise ApiError(exc.status, exc.code, exc.message) from None


def _base_url(request: Request) -> str:
    host = (request.headers.get("x-forwarded-host") or request.headers.get("host") or "").strip()
    proto = (request.headers.get("x-forwarded-proto") or request.url.scheme or "http").split(",")[0].strip()
    if host:
        return f"{proto}://{host}".rstrip("/")
    return str(request.base_url).rstrip("/")


class ClientConfig(BaseModel):
    clientId: str = Field(default="", max_length=400)
    clientSecret: str = Field(default="", max_length=400)


class ConnectRequest(BaseModel):
    mode: str = Field(default="auto", max_length=16)


class CompleteRequest(BaseModel):
    redirectUrl: str = Field(default="", max_length=4000)
    code: str = Field(default="", max_length=4000)
    state: str = Field(default="", max_length=400)


class UploadStart(BaseModel):
    name: str = Field(min_length=1, max_length=300)
    size: int = Field(ge=0)
    mimeType: str = Field(default="application/octet-stream", max_length=120)


@router.get("/status")
def drive_status(request: Request, current: dict = Depends(require_user)) -> dict:
    return gdrive.status(request.app.state.settings, _base_url(request))


@router.post("/config")
def drive_config(payload: ClientConfig, request: Request, current: dict = Depends(require_write)) -> dict:
    try:
        gdrive.configure(request.app.state.settings, payload.clientId, payload.clientSecret)
    except gdrive.DriveError as exc:
        _translate(exc)
    return gdrive.status(request.app.state.settings, _base_url(request))


@router.post("/disconnect")
def drive_disconnect(request: Request, current: dict = Depends(require_write)) -> dict:
    gdrive.disconnect(request.app.state.settings)
    return gdrive.status(request.app.state.settings, _base_url(request))


@router.post("/connect")
def drive_connect(payload: ConnectRequest, request: Request, current: dict = Depends(require_write)) -> dict:
    settings = request.app.state.settings
    mode = (payload.mode or "auto").strip().lower()
    if mode == "loopback":
        redirect_uri = f"http://127.0.0.1:{settings.bind_port}/api/v1/gdrive/callback"
    else:
        redirect_uri = f"{_base_url(request)}/api/v1/gdrive/callback"
    try:
        result = gdrive.start_auth(settings, redirect_uri)
    except gdrive.DriveError as exc:
        _translate(exc)
    return {**result, "mode": "loopback" if mode == "loopback" else "auto"}


@router.get("/callback")
def drive_callback(
    request: Request,
    code: str = Query(default="", max_length=4000),
    state: str = Query(default="", max_length=400),
    error: str = Query(default="", max_length=200),
):
    """Google sends the browser here after sign-in. Always lands back on the page."""
    if error:
        message = "Google sign-in was cancelled. Press Connect Google Drive to try again."
        return RedirectResponse("/#/gdrive?gdrive=error&message=" + urllib.parse.quote(message), status_code=303)
    try:
        gdrive.complete_auth(request.app.state.settings, code, state)
    except gdrive.DriveError as exc:
        return RedirectResponse("/#/gdrive?gdrive=error&message=" + urllib.parse.quote(exc.message), status_code=303)
    return RedirectResponse("/#/gdrive?gdrive=connected", status_code=303)


@router.post("/complete")
def drive_complete(payload: CompleteRequest, request: Request, current: dict = Depends(require_write)) -> dict:
    code = payload.code.strip()
    state = payload.state.strip()
    if payload.redirectUrl.strip() and (not code or not state):
        parsed = urllib.parse.urlparse(payload.redirectUrl.strip())
        query = urllib.parse.parse_qs(parsed.query)
        code = (query.get("code") or [code])[0]
        state = (query.get("state") or [state])[0]
        if query.get("error"):
            raise ApiError(400, "access_denied", "Google sign-in was cancelled. Press Connect Google Drive to try again.")
    try:
        gdrive.complete_auth(request.app.state.settings, code, state)
    except gdrive.DriveError as exc:
        _translate(exc)
    return gdrive.status(request.app.state.settings, _base_url(request))


@router.post("/folder/detect")
def drive_detect_folder(request: Request, current: dict = Depends(require_write)) -> dict:
    settings = request.app.state.settings
    try:
        result = gdrive.detect_folder(settings)
    except gdrive.DriveError as exc:
        _translate(exc)
    return {"ok": True, **result, "status": gdrive.status(settings, _base_url(request))}


@router.post("/uploads")
def drive_start_upload(payload: UploadStart, request: Request, current: dict = Depends(require_write)) -> dict:
    try:
        return gdrive.start_upload(
            request.app.state.settings,
            payload.name,
            payload.size,
            payload.mimeType,
        )
    except gdrive.DriveError as exc:
        _translate(exc)


@router.get("/uploads/{upload_id}")
def drive_upload_status(upload_id: str, request: Request, current: dict = Depends(require_user)) -> dict:
    try:
        return gdrive.upload_status(request.app.state.settings, upload_id)
    except gdrive.DriveError as exc:
        _translate(exc)


@router.put("/uploads/{upload_id}")
async def drive_put_chunk(
    upload_id: str,
    request: Request,
    offset: int = Query(..., ge=0),
    current: dict = Depends(require_write),
) -> dict:
    body = await request.body()
    if len(body) > gdrive.CHUNK_SIZE:
        raise ApiError(413, "chunk_too_large", "That upload chunk is too large. Use chunks of 4 MB or less.")
    try:
        return gdrive.put_chunk(request.app.state.settings, upload_id, offset, body)
    except gdrive.DriveError as exc:
        _translate(exc)
