"""Chronicle v1 routes for the Android companion app.

Mounted at ``/api/chronicle/v1`` (not under the ``/api/v1`` prefix). The app's
contract layer lives in Chronicle's ``AuroraV1HttpClient.kt``; these routes and
that file are kept in step.

Access follows Aurora's model: one local administrator on the trusted LAN, no
login. The app sends its device token as ``Authorization: Bearer ...``; Aurora
records the device at pairing and does not require a secret from a LAN caller.
Set ``AURORA_CHRONICLE_PAIR_CODE`` in the server environment to require a
specific pairing code.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from ..deps import require_user, require_write
from ..errors import ApiError
from aurora_services import chronicle, chronicle_link

log = logging.getLogger("aurora.chronicle")


def _client_ip(request: Request) -> str:
    """Caller address, including the real client behind the nginx TLS proxy."""
    forwarded = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
    real = (request.headers.get("x-real-ip") or "").strip()
    direct = request.client.host if request.client else ""
    return (forwarded or real or direct)[:64]


def mark_seen(request: Request) -> None:
    """Remember a paired device when its app calls the Chronicle API."""
    header = request.headers.get("authorization", "")
    token = header[7:].strip() if header.lower().startswith("bearer ") else ""
    if not token:
        return
    ip = _client_ip(request)
    settings = request.app.state.settings
    if chronicle.touch_device(settings, token, ip):
        link = getattr(request.app.state, "chronicle_link", None)
        if link is not None:
            link.wake()


router = APIRouter(prefix="/api/chronicle/v1", tags=["chronicle"], dependencies=[Depends(mark_seen)])


class PairRequest(BaseModel):
    inviteCode: str = Field(default="", max_length=120)
    deviceLabel: str = Field(default="", max_length=120)
    platform: str = Field(default="android", max_length=40)
    appVersion: str = Field(default="", max_length=40)
    requestId: str = Field(default="", max_length=80)
    pairToken: str = Field(default="", max_length=200)


class PairDeclineRequest(BaseModel):
    requestId: str = Field(default="", max_length=80)


class PairAcceptRequest(BaseModel):
    requestId: str = Field(default="", max_length=80)


class UploadStartRequest(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    parentId: str | None = None
    sizeBytes: int = Field(ge=0)
    mimeType: str = Field(default="application/octet-stream", max_length=120)
    sha256: str = Field(min_length=64, max_length=64)
    idempotencyKey: str = Field(min_length=1, max_length=120)
    # Connected drive to upload to. Omitted means the preferred drive.
    driveId: str | None = Field(default=None, max_length=200)


class PatchItemRequest(BaseModel):
    name: str | None = Field(default=None, max_length=255)
    parentId: str | None = None
    revision: int | None = None
    tags: list[str] | None = None


class CreateFolderRequest(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    parentId: str | None = None


class CreateAlbumRequest(BaseModel):
    name: str = Field(min_length=1, max_length=255)


class AlbumItemRequest(BaseModel):
    itemId: str = Field(min_length=1, max_length=120)
    order: int = 0


class ItemIdRequest(BaseModel):
    itemId: str = Field(min_length=1, max_length=120)


def _translate(exc: chronicle.ChronicleError):
    raise ApiError(exc.status, exc.code, exc.message)


@router.get("/health")
def health(request: Request) -> dict:
    return chronicle.health(request.app.state.settings)


@router.get("/capabilities")
def capabilities(request: Request, current: dict = Depends(require_user)) -> dict:
    return chronicle.capabilities(request.app.state.settings)


@router.get("/drives")
def list_drives(request: Request, current: dict = Depends(require_user)) -> dict:
    """Connected drives the phone can upload to, preferred drive first."""
    return chronicle.list_drives(request.app.state.settings)


@router.post("/devices/pair")
def pair(payload: PairRequest, request: Request) -> dict:
    ip = _client_ip(request)
    log.info(
        "chronicle.pair attempt ip=%s label=%r platform=%s app=%s requestId=%s pairToken=%s invite=%s",
        ip,
        payload.deviceLabel,
        payload.platform,
        payload.appVersion,
        payload.requestId or "-",
        "yes" if payload.pairToken else "no",
        "yes" if payload.inviteCode.strip() else "no",
    )
    try:
        result = chronicle.pair(request.app.state.settings, payload.model_dump(), client_ip=ip)
    except chronicle.ChronicleError as exc:
        log.warning(
            "chronicle.pair rejected ip=%s code=%s status=%s message=%s",
            ip, exc.code, exc.status, exc.message,
        )
        _translate(exc)
    except Exception as exc:  # noqa: BLE001 - log the reason before the 500 handler
        log.exception("chronicle.pair failed ip=%s error=%r", ip, exc)
        raise
    log.info(
        "chronicle.pair ok ip=%s deviceId=%s requestId=%s serverId=%s",
        ip,
        result.get("deviceId", ""),
        result.get("requestId") or "-",
        result.get("serverId", ""),
    )
    link = getattr(request.app.state, "chronicle_link", None)
    if link is not None:
        link.refresh(force=True)
    return result


def _pair_request_document(request: Request, state: dict | None = None) -> dict:
    """What a phone on the LAN needs to show and accept a pairing request."""
    settings = request.app.state.settings
    devices = chronicle.list_devices(settings)
    online = any(item.get("online") for item in devices)
    if state is None:
        state = chronicle.pending_pair_request(settings, auto=True, paired_online=online)
    status_doc = _status_response(request)
    pairing = status_doc.get("pairing") if isinstance(status_doc.get("pairing"), dict) else {}
    document = {
        "service": chronicle.SERVICE_NAME,
        "apiVersion": chronicle.API_VERSION,
        "serverId": status_doc.get("serverId", ""),
        "serverName": status_doc.get("serverName", "AuroraOS"),
        "apiBase": status_doc.get("apiBase", "/api/chronicle/v1"),
        "urls": status_doc.get("urls", []),
        "codeRequired": bool(pairing.get("required")),
        "inviteHint": pairing.get("hint", ""),
        "paired": bool(devices),
        "connected": online,
    }
    document.update(state)
    return document


@router.get("/pair-request")
def get_pair_request(
    request: Request,
    deviceLabel: str = Query(default="", max_length=120),
    platform: str = Query(default="", max_length=40),
    appVersion: str = Query(default="", max_length=40),
) -> dict:
    """Current same-Wi-Fi pairing request. A free phone on the LAN polls this.

    When no phone is connected, the phone's poll creates a short-lived request
    with source ``phone``. The Aurora page shows it as an incoming request and
    the owner taps Accept phone; the phone then completes pairing with the
    request token and no typed code.
    """
    settings = request.app.state.settings
    devices = chronicle.list_devices(settings)
    online = any(item.get("online") for item in devices)
    state = chronicle.pending_pair_request(
        settings,
        auto=True,
        paired_online=online,
        source="phone",
        device_label=deviceLabel,
        platform=platform,
        app_version=appVersion,
        client_ip=_client_ip(request),
    )
    return _pair_request_document(request, state)


@router.get("/pair-request/incoming")
def incoming_pair_request(request: Request) -> dict:
    """Latest open request for the Aurora page. It never creates a request."""
    state = chronicle.peek_pair_request(request.app.state.settings)
    return _pair_request_document(request, state)


@router.post("/pair-request/accept")
def accept_pair_request(payload: PairAcceptRequest, request: Request) -> dict:
    """Accept an incoming phone pair request on the Aurora page."""
    result = chronicle.approve_pair_request(request.app.state.settings, payload.requestId)
    link = getattr(request.app.state, "chronicle_link", None)
    if link is not None:
        try:
            link.wake()
        except Exception:  # noqa: BLE001 - the request exists either way
            pass
    return result


@router.post("/pair-request")
def offer_pair_request(request: Request) -> dict:
    """Send a new preapproved pair request now (Chronicle page button)."""
    settings = request.app.state.settings
    state = chronicle.create_pair_request(settings, source="dashboard")
    link = getattr(request.app.state, "chronicle_link", None)
    if link is not None:
        try:
            link.wake()
        except Exception:  # noqa: BLE001 - the request exists either way
            pass
    return _pair_request_document(request, state)


@router.post("/pair-request/decline")
def decline_pair_request(payload: PairDeclineRequest, request: Request) -> dict:
    return chronicle.decline_pair_request(request.app.state.settings, payload.requestId)


def _status_response(request: Request) -> dict:
    """Always return a full, readable status document, even on a bad day."""
    settings = request.app.state.settings
    try:
        state = chronicle_link.status_snapshot(request.app)
        document = chronicle_link.public_status(settings, state)
    except Exception as exc:  # noqa: BLE001 - the page must load with a real message
        fallback = chronicle_link.waiting_state(settings)
        fallback["message"] = "Aurora could not read the Chronicle status right now. It keeps trying in the background."
        fallback["error"] = str(exc)[:200]
        try:
            document = chronicle_link.public_status(settings, fallback)
        except Exception:  # noqa: BLE001
            return fallback
    try:
        document = chronicle_link.with_live_devices(settings, document)
    except Exception:  # noqa: BLE001 - status must always answer
        pass
    mdns = getattr(request.app.state, "chronicle_mdns", None)
    if mdns is not None:
        try:
            info = mdns.status()
            discovery = dict(document.get("discovery") or {})
            discovery.update({
                "hostnames": list(info.get("hostnames") or discovery.get("hostnames") or []),
                "services": list(info.get("services") or discovery.get("services") or ["_aurora._tcp", "_chronicle._tcp"]),
                "port": info.get("port") or discovery.get("port"),
                "advertised": bool(info.get("running")),
                "reason": str(info.get("reason") or ""),
                "addresses": list(info.get("addresses") or []),
            })
            document["discovery"] = discovery
        except Exception:  # noqa: BLE001
            pass
    return document


@router.get("/status")
def link_status(request: Request) -> dict:
    """Auto-connect state for the dashboard, with no address typed in."""
    return _status_response(request)


@router.post("/status/check")
def link_check(request: Request) -> dict:
    """Look for Chronicle right now instead of waiting for the next loop."""
    link = getattr(request.app.state, "chronicle_link", None)
    if link is not None:
        try:
            link.refresh(force=True)
        except Exception:  # noqa: BLE001 - report the stored state instead of failing
            pass
    return _status_response(request)


@router.get("/devices")
def list_devices(request: Request) -> dict:
    settings = request.app.state.settings
    return {"devices": chronicle.list_devices(settings)}


@router.post("/devices/{device_id}/revoke")
def revoke_device(device_id: str, request: Request, current: dict = Depends(require_write)) -> dict:
    removed = chronicle.revoke_device(request.app.state.settings, device_id, current["username"])
    if not removed:
        raise ApiError(404, "not_found", "That paired device does not exist.")
    link = getattr(request.app.state, "chronicle_link", None)
    if link is not None:
        link.refresh(force=True)
    return {"ok": True, "removed": device_id}


@router.get("/items")
def list_items(
    request: Request,
    parentId: str | None = Query(default=None, max_length=120),
    cursor: str | None = Query(default=None, max_length=40),
    query: str | None = Query(default=None, max_length=120),
    filter: str = Query(default="", max_length=20),
    limit: int = Query(100, ge=1, le=200),
    current: dict = Depends(require_user),
) -> dict:
    try:
        return chronicle.list_items(
            request.app.state.settings,
            parent_id=parentId,
            cursor=cursor,
            query=query,
            filter=filter,
            limit=limit,
        )
    except chronicle.ChronicleError as exc:
        _translate(exc)


@router.get("/items/{item_id}/content")
def item_content(item_id: str, request: Request, current: dict = Depends(require_user)):
    try:
        path, item = chronicle.item_file(request.app.state.settings, item_id)
    except chronicle.ChronicleError as exc:
        _translate(exc)
    return FileResponse(
        path,
        filename=item["name"],
        media_type=item["mimeType"] or "application/octet-stream",
        headers={"X-Content-Type-Options": "nosniff"},
    )


@router.get("/items/{item_id}/thumbnail")
def item_thumbnail(item_id: str, request: Request, current: dict = Depends(require_user)):
    try:
        path = chronicle.thumbnail(request.app.state.settings, item_id)
    except chronicle.ChronicleError as exc:
        _translate(exc)
    return FileResponse(
        path,
        media_type="image/jpeg",
        headers={
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, max-age=3600",
        },
    )


@router.patch("/items/{item_id}")
def patch_item(
    item_id: str, payload: PatchItemRequest, request: Request, current: dict = Depends(require_write)
) -> dict:
    try:
        # Keep only the fields the app actually sent: an explicit parentId of
        # null means "move to the top level".
        return chronicle.patch_item(
            request.app.state.settings, item_id, payload.model_dump(exclude_unset=True), current["username"]
        )
    except chronicle.ChronicleError as exc:
        _translate(exc)


@router.post("/folders")
def create_folder(
    payload: CreateFolderRequest, request: Request, current: dict = Depends(require_write)
) -> dict:
    try:
        return chronicle.create_folder(request.app.state.settings, payload.model_dump(), current["username"])
    except chronicle.ChronicleError as exc:
        _translate(exc)


@router.post("/uploads")
def start_upload(
    payload: UploadStartRequest, request: Request, current: dict = Depends(require_write)
) -> dict:
    try:
        return chronicle.start_upload(request.app.state.settings, payload.model_dump(), current["username"])
    except chronicle.ChronicleError as exc:
        _translate(exc)


@router.put("/uploads/{upload_id}/chunk")
async def upload_chunk(
    upload_id: str,
    request: Request,
    offset: int = Query(..., ge=0),
    current: dict = Depends(require_write),
) -> dict:
    # A chunk is small (capped at 4 MiB) and raw octet-stream, so reading the
    # body here is bounded and avoids a multipart wrapper.
    body = await request.body()
    try:
        return chronicle.upload_chunk(request.app.state.settings, upload_id, offset, body)
    except chronicle.ChronicleError as exc:
        _translate(exc)


@router.get("/uploads/{upload_id}")
def upload_status(upload_id: str, request: Request, current: dict = Depends(require_user)) -> dict:
    try:
        return chronicle.upload_status(request.app.state.settings, upload_id)
    except chronicle.ChronicleError as exc:
        _translate(exc)


@router.post("/uploads/{upload_id}/commit")
def commit_upload(upload_id: str, request: Request, current: dict = Depends(require_write)) -> dict:
    try:
        return chronicle.commit_upload(request.app.state.settings, upload_id, current["username"])
    except chronicle.ChronicleError as exc:
        _translate(exc)


@router.post("/trash")
def trash_item(payload: ItemIdRequest, request: Request, current: dict = Depends(require_write)) -> dict:
    try:
        return chronicle.trash_item(request.app.state.settings, payload.itemId, current["username"])
    except chronicle.ChronicleError as exc:
        _translate(exc)


@router.delete("/items/{item_id}")
def delete_item(item_id: str, request: Request, current: dict = Depends(require_write)) -> dict:
    """Soft-delete one item (the REST form of POST /trash)."""
    try:
        result = chronicle.trash_item(request.app.state.settings, item_id, current["username"])
    except chronicle.ChronicleError as exc:
        _translate(exc)
    return {"ok": True, "trashed": True, "item": result.get("item")}


@router.post("/restore")
def restore_item(payload: ItemIdRequest, request: Request, current: dict = Depends(require_write)) -> dict:
    try:
        return chronicle.restore_item(request.app.state.settings, payload.itemId, current["username"])
    except chronicle.ChronicleError as exc:
        _translate(exc)


@router.post("/trash/empty")
def empty_trash(request: Request, current: dict = Depends(require_write)) -> dict:
    return chronicle.empty_trash(request.app.state.settings, current["username"])


@router.delete("/trash")
def delete_all_trashed(request: Request, current: dict = Depends(require_write)) -> dict:
    """Delete Aurora's own copies of every trashed item (REST alias)."""
    return chronicle.empty_trash(request.app.state.settings, current["username"])


@router.get("/albums")
def list_albums(request: Request, current: dict = Depends(require_user)) -> dict:
    return chronicle.list_albums(request.app.state.settings)


@router.post("/albums")
def create_album(
    payload: CreateAlbumRequest, request: Request, current: dict = Depends(require_write)
) -> dict:
    try:
        return chronicle.create_album(request.app.state.settings, payload.model_dump(), current["username"])
    except chronicle.ChronicleError as exc:
        _translate(exc)


@router.post("/albums/{album_id}/items")
def add_album_item(
    album_id: str, payload: AlbumItemRequest, request: Request, current: dict = Depends(require_write)
) -> dict:
    try:
        return chronicle.add_album_item(
            request.app.state.settings, album_id, payload.model_dump(), current["username"]
        )
    except chronicle.ChronicleError as exc:
        _translate(exc)
