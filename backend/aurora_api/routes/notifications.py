"""Notifications."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field

from .. import db
from ..deps import require_write, require_user
from ..errors import ApiError

router = APIRouter(prefix="/notifications", tags=["notifications"])


class ReadRequest(BaseModel):
    ids: list[int] = Field(default_factory=list, max_length=200)
    all: bool = False


@router.get("")
def list_notifications(
    request: Request,
    unread: bool = Query(False),
    limit: int = Query(50, ge=1, le=200),
    current: dict = Depends(require_user),
) -> dict:
    query = "SELECT * FROM notifications"
    if unread:
        query += " WHERE read_at IS NULL"
    query += " ORDER BY id DESC LIMIT ?"
    with db.session(request.app.state.settings) as conn:
        rows = conn.execute(query, (limit,)).fetchall()
        unread_count = conn.execute(
            "SELECT COUNT(*) AS n FROM notifications WHERE read_at IS NULL"
        ).fetchone()["n"]
    return {"items": [dict(row) for row in rows], "unread": int(unread_count)}


@router.post("/read")
def mark_read(request: Request, payload: ReadRequest, current: dict = Depends(require_write)) -> dict:
    with db.session(request.app.state.settings) as conn:
        if payload.all:
            conn.execute("UPDATE notifications SET read_at = ? WHERE read_at IS NULL", (db.utcnow(),))
        elif payload.ids:
            placeholders = ",".join("?" for _ in payload.ids[:200])
            conn.execute(
                f"UPDATE notifications SET read_at = ? WHERE id IN ({placeholders})",
                [db.utcnow(), *payload.ids[:200]],
            )
        remaining = conn.execute(
            "SELECT COUNT(*) AS n FROM notifications WHERE read_at IS NULL"
        ).fetchone()["n"]
    return {"ok": True, "unread": int(remaining)}


@router.delete("/{notification_id}")
def delete(notification_id: int, request: Request, current: dict = Depends(require_write)) -> dict:
    with db.session(request.app.state.settings) as conn:
        cur = conn.execute("DELETE FROM notifications WHERE id = ?", (notification_id,))
        if cur.rowcount == 0:
            raise ApiError(404, "not_found", "That notification no longer exists.")
    return {"ok": True}
