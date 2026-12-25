"""Storage routes. Every action is authorised server-side and audited."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field

from .. import db
from ..deps import client_ip, require_write, require_user
from ..errors import ApiError
from aurora_services import growth, platform_info, storage, storage_manager

router = APIRouter(prefix="/storage", tags=["storage"])


class ApprovalRequest(BaseModel):
    approved: bool
    auto_mount: bool = False
    read_only: bool = False
    label: str = Field(default="", max_length=64)
    role: str = Field(default="general", max_length=16)


class AccessRequest(BaseModel):
    read_only: bool


class GrantRequest(BaseModel):
    # Off by default: chowning a whole drive is a slower, wider change than
    # fixing its top folder, and both are explicit user actions.
    recursive: bool = False


class StorageSettingsRequest(BaseModel):
    automount_enabled: bool | None = None
    auto_repair_enabled: bool | None = None
    allow_local_writes: bool | None = None


class AutoMountRequest(BaseModel):
    auto_mount: bool


def _raise(exc: storage.StorageError):
    raise ApiError(exc.status, exc.code, exc.message)


@router.get("")
def overview(request: Request, fresh: int = 0, current: dict = Depends(require_user)) -> dict:
    """Everything the Storage Manager shows. ``?fresh=1`` bypasses the short
    discovery cache so a drive plugged in seconds ago appears immediately."""
    try:
        data = storage.summary(request.app.state.settings, fresh=bool(fresh))
    except storage.StorageError as exc:
        raise ApiError(503, exc.code, exc.message) from None
    data["platform"] = platform_info.report()
    monitor = getattr(request.app.state, "storage_monitor", None)
    data["monitor"] = monitor.status() if monitor is not None else None
    data["policy"] = {
        "auto_mount_default": False,
        "destructive_operations": "disabled",
        "supported_filesystems": sorted(storage.SUPPORTED_FILESYSTEMS),
        "roles": sorted(storage.ROLES),
        # There is no scope to choose: plug-in mass storage is the only rule.
        "scope_policy": storage.SCOPE_POLICY,
        "media_roots": [str(root) for root in storage.EXTERNAL_MOUNT_ROOTS],
    }
    return data


@router.get("/devices")
def devices(request: Request, current: dict = Depends(require_user)) -> dict:
    settings = request.app.state.settings
    try:
        volumes = storage.discover_with_access(settings)
    except storage.StorageError as exc:
        raise ApiError(503, exc.code, exc.message) from None
    supported, reason = platform_info.probe_mount_support()
    return {
        "items": [volume.to_dict() for volume in volumes],
        "mount_supported": supported,
        "mount_reason": reason,
        "mount_root": str(settings.mount_root),
        "demo_mode": settings.demo_mode,
        "discovery": storage.excluded_report(),
        "policy": {"roles": sorted(storage.ROLES),
                   "supported_filesystems": sorted(storage.SUPPORTED_FILESYSTEMS)},
    }


@router.post("/devices/{stable_id:path}/approve")
def approve(
    stable_id: str,
    payload: ApprovalRequest,
    request: Request,
    current: dict = Depends(require_write),
) -> dict:
    try:
        volume = storage.approve(
            request.app.state.settings,
            stable_id,
            approved=payload.approved,
            auto_mount=payload.auto_mount,
            read_only=payload.read_only,
            label=payload.label,
            role=payload.role,
            actor=current["username"],
        )
    except storage.StorageError as exc:
        _raise(exc)
    return {"ok": True, "volume": volume}


@router.post("/volumes/{stable_id:path}/mount")
def mount(stable_id: str, request: Request, current: dict = Depends(require_write)) -> dict:
    try:
        return {"ok": True, "volume": storage.mount(request.app.state.settings, stable_id, current["username"])}
    except storage.StorageError as exc:
        _raise(exc)


@router.post("/volumes/{stable_id:path}/adopt")
def adopt(stable_id: str, request: Request, current: dict = Depends(require_write)) -> dict:
    """Take over a mount the desktop created under /media, /run/media or /mnt."""
    try:
        return {"ok": True, "volume": storage.adopt(request.app.state.settings, stable_id, current["username"])}
    except storage.StorageError as exc:
        _raise(exc)


@router.post("/volumes/{stable_id:path}/library")
def use_for_library(stable_id: str, request: Request, current: dict = Depends(require_write)) -> dict:
    """Make this connected drive the Aurora Library and the Vault (one tap).

    A drive the desktop mounted under /media is used where it is when Aurora can
    read and write it; otherwise this tap releases the desktop mount and mounts
    the drive under Aurora's own root.
    """
    try:
        return {
            "ok": True,
            "volume": storage.use_for_library(
                request.app.state.settings, stable_id, current["username"]
            ),
        }
    except storage.StorageError as exc:
        _raise(exc)


@router.post("/volumes/{stable_id:path}/access")
def access(
    stable_id: str,
    payload: AccessRequest,
    request: Request,
    current: dict = Depends(require_write),
) -> dict:
    """Choose read-only or read/write, remounting a mounted drive to match."""
    try:
        volume = storage.set_access(
            request.app.state.settings, stable_id, read_only=payload.read_only, actor=current["username"]
        )
    except storage.StorageError as exc:
        _raise(exc)
    return {"ok": True, "volume": volume}


@router.post("/volumes/{stable_id:path}/grant-access")
def grant_access(
    stable_id: str,
    payload: GrantRequest,
    request: Request,
    current: dict = Depends(require_write),
) -> dict:
    """Give Aurora's service user ownership of a mounted drive (ext4/xfs/btrfs)."""
    try:
        return {
            "ok": True,
            **storage.grant_access(
                request.app.state.settings, stable_id, recursive=payload.recursive, actor=current["username"]
            ),
        }
    except storage.StorageError as exc:
        _raise(exc)


@router.post("/volumes/{stable_id:path}/unmount")
def unmount(stable_id: str, request: Request, current: dict = Depends(require_write)) -> dict:
    try:
        return {"ok": True, "volume": storage.unmount(request.app.state.settings, stable_id, current["username"])}
    except storage.StorageError as exc:
        _raise(exc)


@router.post("/volumes/{stable_id:path}/eject")
def eject(stable_id: str, request: Request, current: dict = Depends(require_write)) -> dict:
    try:
        return {**storage.eject(request.app.state.settings, stable_id, current["username"]), "ok": True}
    except storage.StorageError as exc:
        _raise(exc)


@router.get("/growth")
def growth_history(
    request: Request,
    days: int = Query(30, ge=2, le=growth.MAX_DAYS),
    current: dict = Depends(require_user),
) -> dict:
    """Daily fullness per location, with a projected full date."""
    return growth.history(request.app.state.settings, days)


@router.post("/growth/record")
def growth_record(request: Request, current: dict = Depends(require_write)) -> dict:
    """Take today's reading now instead of waiting for the hourly tick."""
    try:
        return {"ok": True, **growth.record(request.app.state.settings, current["username"])}
    except Exception as exc:
        raise ApiError(503, "snapshot_failed", f"The reading could not be taken: {exc}") from None


@router.get("/policy")
def policy(request: Request, current: dict = Depends(require_user)) -> dict:
    settings = request.app.state.settings
    supported, reason = platform_info.probe_mount_support()
    with db.session(settings) as conn:
        approved = conn.execute(
            "SELECT stable_id, label, role, auto_mount, read_only, last_mount FROM volumes "
            "WHERE approved = 1 ORDER BY last_seen DESC"
        ).fetchall()
    return {
        "mount_supported": supported,
        "mount_reason": reason,
        "mount_root": str(settings.mount_root),
        "approved": [dict(row) for row in approved],
        "mount_candidates": storage.mount_candidates(settings),
        "platform": platform_info.report(),
        "client": client_ip(request),
    }


@router.get("/events")
def events(
    request: Request,
    limit: int = Query(50, ge=1, le=200),
    current: dict = Depends(require_user),
) -> dict:
    """Recent Storage Manager events: connects, disconnects, checks, errors."""
    settings = request.app.state.settings
    return {"items": storage.list_events(settings, limit), "limit": limit}


@router.get("/settings")
def get_storage_settings(request: Request, current: dict = Depends(require_user)) -> dict:
    return {"settings": storage.storage_settings(request.app.state.settings)}


@router.post("/settings")
def save_storage_settings(
    payload: StorageSettingsRequest, request: Request, current: dict = Depends(require_write)
) -> dict:
    """Save auto-mount and write-safety choices. The old config is backed up first."""
    changes = payload.model_dump(exclude_none=True)
    try:
        settings = storage.set_storage_settings(request.app.state.settings, changes, current["username"])
    except storage.StorageError as exc:
        _raise(exc)
    return {"ok": True, "settings": settings}


@router.post("/volumes/{stable_id:path}/auto-mount")
def set_auto_mount(
    stable_id: str, payload: AutoMountRequest, request: Request, current: dict = Depends(require_write)
) -> dict:
    """Turn auto-mount on or off for one exact drive (by stable UUID identity)."""
    try:
        volume = storage.set_auto_mount(
            request.app.state.settings, stable_id, auto_mount=payload.auto_mount, actor=current["username"]
        )
    except storage.StorageError as exc:
        _raise(exc)
    return {"ok": True, "volume": volume}


@router.post("/config/backup")
def backup_config(request: Request, current: dict = Depends(require_write)) -> dict:
    """Save the current drive configuration before any manual repair."""
    try:
        saved = storage.backup_storage_config(
            request.app.state.settings, current["username"], reason="manual backup"
        )
    except OSError as exc:
        raise ApiError(409, "backup_failed", f"The configuration backup could not be written: {exc}") from None
    return {"ok": True, **saved}


@router.get("/diagnostics")
def diagnostics(request: Request, current: dict = Depends(require_user)) -> dict:
    """Read-only diagnostics: checks, clear advice, health and recent kernel lines."""
    return storage_manager.diagnose(request.app.state.settings, actor=current["username"])


@router.post("/check")
def run_check(request: Request, current: dict = Depends(require_write)) -> dict:
    """Run the lightweight storage check now and return its result."""
    report = storage_manager.run_check(request.app.state.settings, actor=current["username"])
    storage.log_event(
        request.app.state.settings, "check",
        "Manual storage check completed",
        severity="info" if report["ok"] else "warning",
        detail=f"{len(report['checks'])} checks, {len(report['recommendations'])} recommendations",
    )
    return {"ok": True, **report}
