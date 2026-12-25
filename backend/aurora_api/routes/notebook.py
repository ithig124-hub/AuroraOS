"""Notebook routes. Every write is authorised server-side and audited."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from ..deps import require_user, require_write
from ..errors import ApiError
from aurora_services import notebook

router = APIRouter(prefix="/notebook", tags=["notebook"])


class PageCreate(BaseModel):
    title: str = Field(default="", max_length=notebook.MAX_TITLE)
    parent_id: str = Field(default="", max_length=40)
    # One of notebook.templates(), or empty for a blank page.
    template: str = Field(default="", max_length=40)


class PagePatch(BaseModel):
    # Optimistic concurrency: the revision the editor loaded.
    rev: int | None = Field(default=None, ge=1)
    title: str | None = Field(default=None, max_length=notebook.MAX_TITLE * 4)
    # The exact limit is enforced in the service so the refusal can explain it.
    body: str | None = Field(default=None, max_length=notebook.MAX_BODY + 1024)
    icon: str | None = Field(default=None, max_length=8)
    pinned: bool | None = None
    tags: list[str] | None = None


class DailyRequest(BaseModel):
    # YYYY-MM-DD; empty means today on this device.
    day: str = Field(default="", max_length=10)


class MoveRequest(BaseModel):
    parent_id: str = Field(default="", max_length=40)
    position: int | None = Field(default=None, ge=0, le=100000)


class ImportRequest(BaseModel):
    folder: str = Field(default=notebook.EXPORT_FOLDER, max_length=120)


class PurgeRequest(BaseModel):
    confirm: bool = False


def _fail(exc: notebook.NotebookError):
    raise ApiError(exc.status, exc.code, exc.message)


def _guard(action):
    try:
        return action()
    except notebook.NotebookError as exc:
        _fail(exc)


@router.get("")
def overview(request: Request, current: dict = Depends(require_user)) -> dict:
    """The whole notebook: tree, flat list, tags, links, trash and limits.

    Small enough to send in one response on a home server, and it means the
    sidebar, the tag filter, the backlink panel and the trash view never
    disagree with each other.
    """
    settings = request.app.state.settings
    try:
        pages = notebook.list_pages(settings)
        trashed = notebook.list_pages(settings, include_trash=True)
    except notebook.NotebookError as exc:
        _fail(exc)
    # One pass over the pages that are already loaded: [[links]], unresolved
    # references and backlinks are attached to each page in place.
    contexts = notebook.link_context(settings, pages)
    empty = {"links": [], "missing_links": [], "backlinks": []}
    for page in pages:
        page.update(contexts.get(page["id"], empty))
    trashed = [page for page in trashed if page["deleted_at"]]
    return {
        "count": len(pages),
        "items": pages,
        "tree": notebook.tree(pages),
        "tags": notebook.tag_counts(settings),
        "trash": trashed,
        "templates": notebook.templates(),
        "summary": notebook.summary(settings),
    }


@router.post("/daily")
def daily_page(
    payload: DailyRequest, request: Request, current: dict = Depends(require_write)
) -> dict:
    """Today's journal page, created under Journal the first time it is opened."""
    return _guard(
        lambda: notebook.daily_page(
            request.app.state.settings, day=payload.day, actor=current["username"]
        )
    )


@router.get("/search")
def search(request: Request, q: str = "", current: dict = Depends(require_user)) -> dict:
    settings = request.app.state.settings
    try:
        items = notebook.search(settings, q)
    except notebook.NotebookError as exc:
        _fail(exc)
    return {"query": q, "count": len(items), "items": items}


@router.get("/pages/{page_id}")
def read_page(page_id: str, request: Request, current: dict = Depends(require_user)) -> dict:
    """One page, with its breadcrumb, links, unresolved references and backlinks."""
    settings = request.app.state.settings
    return {"page": notebook.with_links(settings, _guard(lambda: notebook.get_page(settings, page_id)))}


@router.post("/pages")
def create_page(
    payload: PageCreate, request: Request, current: dict = Depends(require_write)
) -> dict:
    return {
        "ok": True,
        "page": _guard(
            lambda: notebook.create_page(
                request.app.state.settings,
                title=payload.title,
                parent_id=payload.parent_id,
                template=payload.template,
                actor=current["username"],
            )
        ),
    }


@router.patch("/pages/{page_id}")
def update_page(
    page_id: str, payload: PagePatch, request: Request, current: dict = Depends(require_write)
) -> dict:
    if all(
        value is None
        for value in (payload.title, payload.body, payload.icon, payload.pinned, payload.tags)
    ):
        raise ApiError(400, "empty_update", "No page fields were supplied.")
    return {
        "ok": True,
        "page": _guard(
            lambda: notebook.update_page(
                request.app.state.settings,
                page_id,
                actor=current["username"],
                rev=payload.rev,
                title=payload.title,
                body=payload.body,
                icon=payload.icon,
                pinned=payload.pinned,
                tags=payload.tags,
            )
        ),
    }


@router.get("/pages/{page_id}/revisions")
def page_revisions(
    page_id: str,
    request: Request,
    limit: int = notebook.MAX_REVISIONS,
    current: dict = Depends(require_user),
) -> dict:
    """The kept versions of a page, newest first, without their full bodies."""
    return _guard(lambda: notebook.list_revisions(request.app.state.settings, page_id, limit))


@router.get("/pages/{page_id}/revisions/{rev}")
def read_revision(
    page_id: str, rev: int, request: Request, current: dict = Depends(require_user)
) -> dict:
    """One kept version in full, so it can be read before it is restored."""
    return {
        "ok": True,
        "revision": _guard(lambda: notebook.read_revision(request.app.state.settings, page_id, rev)),
    }


@router.post("/pages/{page_id}/revisions/{rev}/restore")
def restore_revision(
    page_id: str, rev: int, request: Request, current: dict = Depends(require_write)
) -> dict:
    """Put an old version back. It is saved as a new revision, so it is undoable."""
    return {
        "ok": True,
        "page": _guard(
            lambda: notebook.restore_revision(
                request.app.state.settings, page_id, rev, actor=current["username"]
            )
        ),
    }


@router.post("/pages/{page_id}/move")
def move_page(
    page_id: str, payload: MoveRequest, request: Request, current: dict = Depends(require_write)
) -> dict:
    return {
        "ok": True,
        "page": _guard(
            lambda: notebook.move_page(
                request.app.state.settings,
                page_id,
                parent_id=payload.parent_id,
                position=payload.position,
                actor=current["username"],
            )
        ),
    }


@router.post("/pages/{page_id}/duplicate")
def duplicate_page(page_id: str, request: Request, current: dict = Depends(require_write)) -> dict:
    return {
        "ok": True,
        "page": _guard(
            lambda: notebook.duplicate_page(
                request.app.state.settings, page_id, actor=current["username"]
            )
        ),
    }


@router.post("/pages/{page_id}/export")
def export_page(page_id: str, request: Request, current: dict = Depends(require_write)) -> dict:
    return _guard(
        lambda: notebook.export_page(
            request.app.state.settings, page_id, actor=current["username"]
        )
    )


@router.post("/import")
def import_pages(
    payload: ImportRequest, request: Request, current: dict = Depends(require_write)
) -> dict:
    return _guard(
        lambda: notebook.import_pages(
            request.app.state.settings, folder=payload.folder, actor=current["username"]
        )
    )


@router.delete("/pages/{page_id}")
def trash_page(page_id: str, request: Request, current: dict = Depends(require_write)) -> dict:
    return _guard(
        lambda: notebook.trash_page(request.app.state.settings, page_id, actor=current["username"])
    )


@router.post("/pages/{page_id}/restore")
def restore_page(page_id: str, request: Request, current: dict = Depends(require_write)) -> dict:
    return {
        "ok": True,
        "page": _guard(
            lambda: notebook.restore_page(
                request.app.state.settings, page_id, actor=current["username"]
            )
        ),
    }


@router.post("/pages/{page_id}/purge")
def purge_page(
    page_id: str, payload: PurgeRequest, request: Request, current: dict = Depends(require_write)
) -> dict:
    """Permanently delete a page and everything under it. Needs an explicit flag."""
    if not payload.confirm:
        raise ApiError(400, "confirmation_required", "Permanent deletion must be confirmed.")
    return _guard(
        lambda: notebook.purge_page(request.app.state.settings, page_id, actor=current["username"])
    )
