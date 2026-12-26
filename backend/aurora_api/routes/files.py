"""Vault routes: everything is root-scoped and streamed."""

from __future__ import annotations

import urllib.parse
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from .. import db
from ..deps import require_write, require_user
from ..errors import ApiError
from aurora_services import files, storage

router = APIRouter(prefix="/files", tags=["vault"])

INLINE_KINDS = {"image", "audio", "video", "document"}


class MkdirRequest(BaseModel):
    root_id: str = Field(min_length=1, max_length=120)
    path: str = Field(default="", max_length=4096)
    name: str = Field(min_length=1, max_length=255)


class RenameRequest(BaseModel):
    root_id: str
    path: str
    new_name: str = Field(min_length=1, max_length=255)


class DeleteRequest(BaseModel):
    root_id: str
    paths: list[str] = Field(min_length=1, max_length=200)
    permanent: bool = False


class TransferRequest(BaseModel):
    op: str = Field(pattern="^(copy|move)$")
    root_id: str
    source: str
    dest_root_id: str
    destination: str = ""


class TrashRequest(BaseModel):
    root_id: str
    ids: list[str] = Field(min_length=1, max_length=100)


class TrashRoot(BaseModel):
    root_id: str


class FavouriteRequest(BaseModel):
    root_id: str
    path: str
    add: bool = True


def _translate(exc: files.FileError):
    raise ApiError(exc.status, exc.code, exc.message)


def _vault_root(settings, root_id: str) -> str:
    """Keep the Vault on the connected drive, never on the system library.

    The phone app and the dashboard ask for the Vault; when a USB drive is
    detected, a request for the old ``library`` id is moved to that drive, so
    no Vault route can fall back to a system path while a drive is connected.
    """
    vault = files.vault_roots(settings)
    if root_id == "library" and vault and vault[0].kind == "volume":
        return vault[0].id
    return root_id


@router.get("/roots")
def roots(request: Request, current: dict = Depends(require_user)) -> dict:
    settings = request.app.state.settings
    items = []
    for root in files.vault_roots(settings):
        entry = root.to_dict()
        try:
            import shutil

            usage = shutil.disk_usage(root.path)
            entry["capacity"] = {"total": usage.total, "used": usage.used, "free": usage.free}
        except OSError:
            entry["capacity"] = None
        items.append(entry)
    # The Vault opens on the detected USB drive when one is connected, so the
    # drive itself is the Vault rather than a folder on the system disk. The
    # local library is listed only while no drive is connected.
    preferred = next(
        (item["id"] for item in items if item.get("preferred")),
        items[0]["id"] if items else "library",
    )
    return {"items": items, "library": str(settings.library_root), "preferred": preferred}


@router.get("/list")
def list_dir(
    request: Request,
    root_id: str = Query("library", max_length=120),
    path: str = Query("", max_length=4096),
    page: int = Query(1, ge=1),
    per_page: int = Query(100, ge=5, le=500),
    sort: str = Query("name", pattern="^(name|size|modified|kind)$"),
    order: str = Query("asc", pattern="^(asc|desc)$"),
    q: str = Query("", max_length=120),
    current: dict = Depends(require_user),
) -> dict:
    try:
        settings = request.app.state.settings
        return files.list_dir(
            settings, _vault_root(settings, root_id), path,
            page=page, per_page=per_page, sort=sort, order=order, query=q,
        )
    except files.FileError as exc:
        _translate(exc)


@router.get("/search")
def search(
    request: Request,
    root_id: str = Query("library", max_length=120),
    path: str = Query("", max_length=4096),
    q: str = Query(..., min_length=1, max_length=120),
    limit: int = Query(200, ge=1, le=500),
    current: dict = Depends(require_user),
) -> dict:
    try:
        settings = request.app.state.settings
        return files.search(settings, _vault_root(settings, root_id), q, rel=path, limit=limit)
    except files.FileError as exc:
        _translate(exc)


@router.get("/content-search")
def content_search(
    request: Request,
    root_id: str = Query("library", max_length=120),
    path: str = Query("", max_length=4096),
    q: str = Query(..., min_length=1, max_length=120),
    limit: int = Query(100, ge=1, le=500),
    current: dict = Depends(require_user),
) -> dict:
    """Search the text inside files, not only their names."""
    try:
        settings = request.app.state.settings
        return files.content_search(settings, _vault_root(settings, root_id), q, rel=path, limit=limit)
    except files.FileError as exc:
        _translate(exc)


@router.get("/duplicates")
def duplicates(
    request: Request,
    root_id: str = Query("library", max_length=120),
    path: str = Query("", max_length=4096),
    min_bytes: int = Query(1024, ge=1, le=1024 * 1024 * 1024),
    limit: int = Query(50, ge=1, le=200),
    current: dict = Depends(require_user),
) -> dict:
    """Identical files, proven by full hash, with the space they waste."""
    try:
        settings = request.app.state.settings
        return files.duplicates(
            settings, _vault_root(settings, root_id), rel=path, min_bytes=min_bytes, limit=limit
        )
    except files.FileError as exc:
        _translate(exc)


@router.get("/inventory")
def inventory(
    request: Request,
    root_id: str = Query("library", max_length=120),
    path: str = Query("", max_length=4096),
    largest: int = Query(20, ge=1, le=100),
    folders: int = Query(12, ge=1, le=60),
    current: dict = Depends(require_user),
) -> dict:
    try:
        settings = request.app.state.settings
        return files.inventory(
            settings, _vault_root(settings, root_id), rel=path, largest=largest, folders=folders
        )
    except files.FileError as exc:
        _translate(exc)


@router.get("/stat")
def stat(
    request: Request,
    root_id: str = Query(...),
    path: str = Query(...),
    current: dict = Depends(require_user),
) -> dict:
    try:
        settings = request.app.state.settings
        return files.stat(settings, _vault_root(settings, root_id), path)
    except files.FileError as exc:
        _translate(exc)


@router.get("/preview")
def preview(
    request: Request,
    root_id: str = Query(...),
    path: str = Query(...),
    current: dict = Depends(require_user),
) -> dict:
    try:
        settings = request.app.state.settings
        return files.read_text_preview(settings, _vault_root(settings, root_id), path)
    except files.FileError as exc:
        _translate(exc)


@router.get("/download")
def download(
    request: Request,
    root_id: str = Query(...),
    path: str = Query(...),
    current: dict = Depends(require_user),
) -> FileResponse:
    settings = request.app.state.settings
    try:
        _root, target = files.resolve(settings, _vault_root(settings, root_id), path, must_exist=True)
    except files.FileError as exc:
        _translate(exc)
    if target.is_dir():
        raise ApiError(400, "not_a_file", "Folders cannot be downloaded directly.")
    return FileResponse(
        target,
        filename=target.name,
        media_type="application/octet-stream",
        headers={"X-Content-Type-Options": "nosniff"},
    )


@router.get("/raw")
def raw(
    request: Request,
    root_id: str = Query(...),
    path: str = Query(...),
    current: dict = Depends(require_user),
) -> FileResponse:
    settings = request.app.state.settings
    try:
        _root, target = files.resolve(settings, _vault_root(settings, root_id), path, must_exist=True)
    except files.FileError as exc:
        _translate(exc)
    kind = files.preview_kind(target)
    if kind not in INLINE_KINDS:
        raise ApiError(415, "unsupported_preview", "This file type opens with Download instead.")
    inline_name = urllib.parse.quote(target.name)
    return FileResponse(
        target,
        media_type=files.media_type(target),
        headers={
            "Content-Disposition": f"inline; filename*=UTF-8''{inline_name}",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "sandbox; default-src 'none'; img-src 'self' data: blob:; "
                                       "media-src 'self' blob:; style-src 'unsafe-inline'",
            "Cache-Control": "private, max-age=60",
        },
    )


@router.post("/upload")
def upload(
    request: Request,
    root_id: str = Form(...),
    path: str = Form(""),
    file: UploadFile = File(...),
    current: dict = Depends(require_write),
) -> dict:
    settings = request.app.state.settings
    name = Path(file.filename or "").name
    try:
        result = files.upload(settings, _vault_root(settings, root_id), path, name, file.file, current["username"])
    except files.FileError as exc:
        _translate(exc)
    finally:
        file.file.close()
    try:
        from aurora_services import chronicle as chronicle_service

        chronicle_service.invalidate_drive_cache()
    except Exception:  # noqa: BLE001 - indexing refresh is best effort
        pass
    return {"ok": True, **result}


@router.post("/mkdir")
def mkdir(request: Request, payload: MkdirRequest, current: dict = Depends(require_write)) -> dict:
    settings = request.app.state.settings
    try:
        entry = files.new_folder(
            settings, _vault_root(settings, payload.root_id), payload.path, payload.name, current["username"]
        )
    except files.FileError as exc:
        _translate(exc)
    return {"ok": True, "entry": entry}


@router.post("/rename")
def rename(request: Request, payload: RenameRequest, current: dict = Depends(require_write)) -> dict:
    settings = request.app.state.settings
    try:
        entry = files.rename(
            settings, _vault_root(settings, payload.root_id), payload.path, payload.new_name, current["username"]
        )
    except files.FileError as exc:
        _translate(exc)
    return {"ok": True, "entry": entry}


@router.post("/delete")
def delete(request: Request, payload: DeleteRequest, current: dict = Depends(require_write)) -> dict:
    settings = request.app.state.settings
    try:
        result = files.delete(
            settings, _vault_root(settings, payload.root_id), payload.paths,
            current["username"], permanent=payload.permanent,
        )
    except files.FileError as exc:
        _translate(exc)
    return {"ok": True, **result}


@router.post("/transfer")
def transfer(request: Request, payload: TransferRequest, current: dict = Depends(require_write)) -> dict:
    manager = request.app.state.jobs
    settings = request.app.state.settings
    try:
        job_id = files.start_transfer(
            settings, manager,
            op=payload.op, root_id=_vault_root(settings, payload.root_id), source=payload.source,
            dest_root_id=_vault_root(settings, payload.dest_root_id), destination=payload.destination,
            actor=current["username"],
        )
    except files.FileError as exc:
        _translate(exc)
    return {"ok": True, "job_id": job_id}


@router.get("/trash")
def trash(
    request: Request,
    root_id: str = Query("library"),
    current: dict = Depends(require_user),
) -> dict:
    try:
        settings = request.app.state.settings
        return files.list_trash(settings, _vault_root(settings, root_id))
    except files.FileError as exc:
        _translate(exc)


@router.post("/trash/restore")
def trash_restore(request: Request, payload: TrashRequest, current: dict = Depends(require_write)) -> dict:
    settings = request.app.state.settings
    try:
        result = files.restore_trash(
            settings, _vault_root(settings, payload.root_id), payload.ids, current["username"]
        )
    except files.FileError as exc:
        _translate(exc)
    return {"ok": True, **result}


@router.post("/trash/empty")
def trash_empty(request: Request, payload: TrashRoot, current: dict = Depends(require_write)) -> dict:
    settings = request.app.state.settings
    try:
        result = files.empty_trash(settings, _vault_root(settings, payload.root_id), current["username"])
    except files.FileError as exc:
        _translate(exc)
    return {"ok": True, **result}


@router.get("/favourites")
def favourites(request: Request, current: dict = Depends(require_user)) -> dict:
    with db.session(request.app.state.settings) as conn:
        items = db.get_setting(conn, "vault.favourites", [])
    return {"items": items}


@router.post("/favourites")
def favourite(request: Request, payload: FavouriteRequest, current: dict = Depends(require_write)) -> dict:
    settings = request.app.state.settings
    root_id = _vault_root(settings, payload.root_id)
    try:
        files.resolve(settings, root_id, payload.path, must_exist=True)
    except files.FileError as exc:
        _translate(exc)
    with db.session(settings) as conn:
        items = db.get_setting(conn, "vault.favourites", [])
        entry = {"root_id": root_id, "path": payload.path,
                 "name": Path(payload.path).name or "Library"}
        items = [item for item in items if not (item["root_id"] == root_id and item["path"] == payload.path)]
        if payload.add:
            items.append(entry)
        db.set_setting(conn, "vault.favourites", items[:24], current["username"])
    return {"ok": True, "items": items}


@router.get("/capacity")
def capacity(
    request: Request,
    root_id: str = Query("library"),
    current: dict = Depends(require_user),
) -> dict:
    try:
        settings = request.app.state.settings
        return files.disk_free(settings, _vault_root(settings, root_id))
    except files.FileError as exc:
        _translate(exc)
