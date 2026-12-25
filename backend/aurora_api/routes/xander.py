"""Xander's endpoints: briefing, conversation, proposals and diagnostics.

Nothing here executes on Xander's behalf. A request that implies a write
becomes a *pending* proposal, and ``/xander/actions/{id}/confirm`` is the only
route that carries it out. The model key is still never part of a response —
the page only needs to know whether one is configured.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from .. import db
from ..deps import require_user, require_write
from ..errors import ApiError
from aurora_services import command as command_service
from aurora_services import xander, xander_actions

router = APIRouter(prefix="/xander", tags=["xander"])


class Message(BaseModel):
    message: str = Field(min_length=1, max_length=xander.MAX_MESSAGE)


class ActionRequest(BaseModel):
    kind: str = Field(max_length=20)
    title: str = Field(default="", max_length=200)
    text: str = Field(default="", max_length=xander.MAX_MESSAGE)
    body: str = Field(default="", max_length=command_service.MAX_TEXT)
    area: str = Field(default="personal", max_length=20)
    priority: str = Field(default="normal", max_length=10)
    due_at: str = Field(default="", max_length=40)
    project_id: str = Field(default="", max_length=40)


def _action_error(exc: xander_actions.ActionError):
    raise ApiError(exc.status, exc.code, exc.message)


@router.get("")
def read(request: Request, current: dict = Depends(require_user)) -> dict:
    settings = request.app.state.settings
    snap = xander.snapshot(settings, request.app.state.metrics)
    return {
        **xander.readiness(settings),
        "messages": xander.history(settings, 60),
        "briefing": xander.briefing(snap),
        "limits": {"message": xander.MAX_MESSAGE, "stored": xander.STORE_LIMIT},
        "persona": "Calm, concise, slightly witty. Suggests, never acts alone.",
        "actions": xander_actions.list_actions(settings),
        "capabilities": {
            "voice": True,
            "navigation": [{"id": page["id"], "label": page["label"]} for page in xander_actions.NAVIGATION],
            "action_kinds": list(xander_actions.ACTION_KINDS),
            "action_ttl": xander_actions.ACTION_TTL,
            "diagnostics": True,
        },
    }


@router.get("/briefing")
def briefing(request: Request, current: dict = Depends(require_user)) -> dict:
    settings = request.app.state.settings
    return xander.briefing(xander.snapshot(settings, request.app.state.metrics))


@router.get("/diagnostics")
def diagnostics(request: Request, current: dict = Depends(require_user)) -> dict:
    """Plain-language diagnostics, from readings rather than a model."""
    try:
        return command_service.diagnostics(request.app.state.settings, request.app.state.metrics)
    except command_service.CommandError as exc:
        raise ApiError(exc.status, exc.code, exc.message) from None


@router.get("/model")
def model_status(request: Request, current: dict = Depends(require_user)) -> dict:
    """What the configured endpoint can serve. Probes a local model only."""
    return xander.discover(request.app.state.settings)


@router.get("/actions")
def list_actions(request: Request, pending_only: bool = True, current: dict = Depends(require_user)) -> dict:
    actions = xander_actions.list_actions(request.app.state.settings, pending_only=pending_only)
    return {"count": len(actions), "actions": actions}


@router.post("/actions")
def propose(payload: ActionRequest, request: Request, current: dict = Depends(require_write)) -> dict:
    """Describe what Xander would do. Nothing is written outside the proposal."""
    try:
        action = xander_actions.propose_action(
            request.app.state.settings,
            kind=payload.kind,
            payload=payload.model_dump(),
        )
    except xander_actions.ActionError as exc:
        _action_error(exc)
    with db.session(request.app.state.settings) as conn:
        db.audit(conn, current["username"], "xander.action.propose", action["id"], "ok", action["kind"])
    return {"ok": True, "action": action}


@router.post("/actions/{action_id}/confirm")
def confirm(action_id: str, request: Request, current: dict = Depends(require_write)) -> dict:
    """The only path that turns a proposal into a row somewhere else."""
    settings = request.app.state.settings
    try:
        result = xander_actions.confirm_action(settings, action_id, actor=current["username"])
    except xander_actions.ActionError as exc:
        _action_error(exc)
    return {"ok": True, **result}


@router.post("/actions/{action_id}/cancel")
def cancel(action_id: str, request: Request, current: dict = Depends(require_write)) -> dict:
    try:
        result = xander_actions.cancel_action(
            request.app.state.settings, action_id, actor=current["username"]
        )
    except xander_actions.ActionError as exc:
        _action_error(exc)
    return {"ok": True, **result}


@router.post("/messages")
def send(payload: Message, request: Request, current: dict = Depends(require_write)) -> dict:
    settings = request.app.state.settings
    text = payload.message.strip()
    if not text:
        raise ApiError(400, "invalid_message", "Write a message first.")

    # A locally understood request is answered here, with no model. This is
    # what keeps "remind me…" and "take me to Storage" working on a board that
    # has no key and no downloaded model — and the write still needs confirm.
    local = xander_actions.local_turn(settings, text)
    if local is not None:
        xander_actions.record_turn(settings, text, local["reply"])
        with db.session(settings) as conn:
            db.audit(conn, current["username"], "xander.ask", "", "ok", f"local {len(text)} chars")
        return {
            "reply": local["reply"],
            "messages": xander.history(settings, 60),
            "navigation": local.get("navigation"),
            "action": local.get("action"),
            "diagnostics": local.get("diagnostics"),
        }

    try:
        reply = xander.ask(settings, request.app.state.metrics, text)
    except xander.XanderError as exc:
        status = 409 if exc.code == "not_configured" else 502
        raise ApiError(status, exc.code, str(exc)) from None
    with db.session(settings) as conn:
        # The audit records that a question was asked, never what it said.
        db.audit(conn, current["username"], "xander.ask", "", "ok", f"{len(text)} chars")
    return {
        "reply": reply,
        "messages": xander.history(settings, 60),
        "navigation": None,
        "action": None,
        "diagnostics": None,
    }


@router.delete("/messages")
def clear(request: Request, current: dict = Depends(require_write)) -> dict:
    settings = request.app.state.settings
    removed = xander.clear(settings)
    with db.session(settings) as conn:
        db.audit(conn, current["username"], "xander.clear", "", "ok", f"{removed} messages")
    return {"cleared": removed, "messages": []}
