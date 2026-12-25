"""Persistent job routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request

from .. import db
from ..deps import require_write, require_user
from ..errors import ApiError

router = APIRouter(prefix="/jobs", tags=["jobs"])


@router.get("")
def list_jobs(
    request: Request,
    limit: int = Query(40, ge=1, le=200),
    kind: str = Query("", max_length=40),
    current: dict = Depends(require_user),
) -> dict:
    return {"items": request.app.state.jobs.list(limit=limit, kind=kind or None)}


@router.get("/{job_id}")
def get_job(job_id: str, request: Request, current: dict = Depends(require_user)) -> dict:
    job = request.app.state.jobs.get(job_id)
    if job is None:
        raise ApiError(404, "not_found", "That job does not exist.")
    return job


@router.post("/{job_id}/cancel")
def cancel(job_id: str, request: Request, current: dict = Depends(require_write)) -> dict:
    result = request.app.state.jobs.cancel(job_id)
    if not result.get("ok") and result.get("reason") == "not_found":
        raise ApiError(404, "not_found", "That job does not exist.")
    with db.session(request.app.state.settings) as conn:
        db.audit(conn, current["username"], "jobs.cancel", job_id, detail=str(result.get("state", "")))
    return result
