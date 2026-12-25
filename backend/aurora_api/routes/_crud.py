"""Register the four validated CRUD routes for a module's record spec.

Every personal module exposes the same shape: list, create, patch one field set,
delete. Only the spec changes, and the spec lives in the service module, so the
HTTP layer cannot invent a column the table does not declare.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, Request

from ..deps import require_user, require_write
from ..errors import ApiError
from aurora_services import records


def _fail(exc: records.RecordError) -> ApiError:
    return ApiError(exc.status, exc.code, exc.message)


def register(router: APIRouter, path: str, spec: records.Spec) -> None:
    """Attach GET/POST/PATCH/DELETE for ``spec`` under ``path``."""

    @router.get(path, name=f"{spec.key}.list")
    def list_items(
        request: Request,
        limit: int = Query(200, ge=1, le=records.MAX_LIMIT),
        q: str = Query(default=""),
        current: dict = Depends(require_user),
    ) -> dict:
        try:
            return records.list_records(request.app.state.settings, spec, limit=limit, search=q)
        except records.RecordError as exc:
            raise _fail(exc) from None

    @router.post(path, name=f"{spec.key}.create")
    def create_item(
        payload: dict[str, Any], request: Request, current: dict = Depends(require_write)
    ) -> dict:
        try:
            item = records.create(
                request.app.state.settings, spec, payload, current["username"]
            )
        except records.RecordError as exc:
            raise _fail(exc) from None
        return {"ok": True, "item": item, "module": spec.key}

    @router.patch(path + "/{record_id}", name=f"{spec.key}.update")
    def update_item(
        record_id: str,
        payload: dict[str, Any],
        request: Request,
        current: dict = Depends(require_write),
    ) -> dict:
        try:
            item = records.update(
                request.app.state.settings, spec, record_id, payload, current["username"]
            )
        except records.RecordError as exc:
            raise _fail(exc) from None
        return {"ok": True, "item": item, "module": spec.key}

    @router.delete(path + "/{record_id}", name=f"{spec.key}.delete")
    def delete_item(
        record_id: str, request: Request, current: dict = Depends(require_write)
    ) -> dict:
        try:
            result = records.delete(
                request.app.state.settings, spec, record_id, current["username"]
            )
        except records.RecordError as exc:
            raise _fail(exc) from None
        return result
