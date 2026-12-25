"""Backup Centre routes: create, verify, preview restore, confirm restore."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field

from ..deps import require_write, require_user
from ..errors import ApiError
from aurora_services import backups

router = APIRouter(prefix="/backups", tags=["backups"])


class CreateBackup(BaseModel):
    label: str = Field(default="Aurora backup", max_length=80)
    roots: list[str] = Field(min_length=1, max_length=10)
    destination_id: str = Field(default="local", max_length=120)
    excludes: list[str] = Field(default_factory=list, max_length=40)


class PreviewRequest(BaseModel):
    filter: str = Field(default="", max_length=200)


class RestoreRequest(BaseModel):
    confirm_token: str = Field(min_length=10, max_length=120)
    root_id: str = Field(default="library", max_length=120)


def _translate(exc: backups.BackupError):
    raise ApiError(exc.status, exc.code, exc.message)


@router.get("")
def list_backups(
    request: Request,
    limit: int = Query(50, ge=1, le=200),
    current: dict = Depends(require_user),
) -> dict:
    settings = request.app.state.settings
    return {
        "items": backups.list_backups(settings, limit),
        "destinations": backups.destinations(settings),
    }


@router.get("/destinations")
def destinations(request: Request, current: dict = Depends(require_user)) -> dict:
    return {"items": backups.destinations(request.app.state.settings)}


@router.post("")
def create(request: Request, payload: CreateBackup, current: dict = Depends(require_write)) -> dict:
    try:
        job_id = backups.create(
            request.app.state.settings, request.app.state.jobs,
            label=payload.label, root_ids=payload.roots,
            destination_id=payload.destination_id, actor=current["username"],
            excludes=payload.excludes,
        )
    except backups.BackupError as exc:
        _translate(exc)
    return {"ok": True, "job_id": job_id}


@router.get("/retention")
def retention_preview(request: Request, current: dict = Depends(require_user)) -> dict:
    """What the retention policy would remove, before anything is removed."""
    return backups.retention(request.app.state.settings)


@router.post("/retention")
def retention_apply(request: Request, current: dict = Depends(require_write)) -> dict:
    return backups.retention(
        request.app.state.settings, apply=True, actor=current["username"]
    )


@router.get("/{backup_id}")
def detail(backup_id: str, request: Request, current: dict = Depends(require_user)) -> dict:
    try:
        return backups.get_backup(request.app.state.settings, backup_id)
    except backups.BackupError as exc:
        _translate(exc)


@router.post("/{backup_id}/verify")
def verify(backup_id: str, request: Request, current: dict = Depends(require_write)) -> dict:
    try:
        return backups.verify(request.app.state.settings, backup_id, current["username"])
    except backups.BackupError as exc:
        _translate(exc)


@router.get("/{backup_id}/contents")
def contents(
    backup_id: str,
    request: Request,
    limit: int = Query(500, ge=1, le=2000),
    q: str = Query("", max_length=200),
    current: dict = Depends(require_user),
) -> dict:
    """Read-only listing of what an archive holds."""
    try:
        return backups.contents(request.app.state.settings, backup_id, limit=limit, needle=q)
    except backups.BackupError as exc:
        _translate(exc)


@router.post("/{backup_id}/rehearse")
def rehearse(backup_id: str, request: Request, current: dict = Depends(require_write)) -> dict:
    """Extract a sample of the archive into a scratch folder and check it."""
    try:
        report = backups.rehearse(request.app.state.settings, backup_id, current["username"])
    except backups.BackupError as exc:
        _translate(exc)
    return {"ok": bool(report.get("conforms")), **report}


@router.post("/{backup_id}/restore-preview")
def restore_preview(
    backup_id: str, request: Request, payload: PreviewRequest | None = None,
    current: dict = Depends(require_write),
) -> dict:
    try:
        return backups.restore_preview(
            request.app.state.settings, backup_id, (payload.filter if payload else "")
        )
    except backups.BackupError as exc:
        _translate(exc)


@router.post("/{backup_id}/restore")
def restore(
    backup_id: str, request: Request, payload: RestoreRequest,
    current: dict = Depends(require_write),
) -> dict:
    try:
        preview_check = backups.get_backup(request.app.state.settings, backup_id)
        if preview_check["id"] != backup_id:
            raise backups.BackupError("invalid_confirmation", "Backup mismatch.", 409)
        job_id = backups.confirm_restore(
            request.app.state.settings, request.app.state.jobs,
            payload.confirm_token, current["username"], root_id=payload.root_id,
        )
    except backups.BackupError as exc:
        _translate(exc)
    return {"ok": True, "job_id": job_id}


@router.delete("/{backup_id}")
def delete(backup_id: str, request: Request, current: dict = Depends(require_write)) -> dict:
    try:
        return backups.delete_backup(request.app.state.settings, backup_id, current["username"])
    except backups.BackupError as exc:
        _translate(exc)
