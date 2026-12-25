"""Automation rules."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from .. import db
from ..deps import require_write, require_user
from ..errors import ApiError
from aurora_services import apps, automation, backups, files

router = APIRouter(prefix="/automation", tags=["automation"])


class RuleRequest(BaseModel):
    id: str | None = Field(default=None, max_length=32)
    name: str = Field(default="", max_length=80)
    kind: str = Field(max_length=32)
    interval_min: int = Field(default=60, ge=5, le=10080)
    enabled: bool = True
    config: dict = Field(default_factory=dict)


@router.get("")
def read(request: Request, current: dict = Depends(require_user)) -> dict:
    settings = request.app.state.settings
    with db.session(settings) as conn:
        webhooks_enabled = bool(db.get_setting(conn, "automation.webhooks_enabled", False))
    return {
        "items": automation.list_rules(settings),
        "kinds": [{"id": key, "description": text} for key, text in automation.KINDS.items()],
        "context": {
            "roots": [root.to_dict() for root in files.roots(settings)],
            "destinations": backups.destinations(settings),
            "services": [
                {"id": item["id"], "name": item["name"], "unit": item["unit"]}
                for item in apps.CATALOGUE if item["unit"]
            ],
            "webhooks_enabled": webhooks_enabled,
            "min_interval": automation.MIN_INTERVAL,
        },
    }


@router.post("")
def save(request: Request, payload: RuleRequest, current: dict = Depends(require_write)) -> dict:
    try:
        rule = automation.save_rule(request.app.state.settings, payload.model_dump(), current["username"])
    except automation.AutomationError as exc:
        raise ApiError(400, "invalid_rule", str(exc)) from None
    except KeyError:
        raise ApiError(404, "not_found", "That catalogue item does not exist.") from None
    return {"ok": True, "rule": rule}


@router.delete("/{rule_id}")
def delete(rule_id: str, request: Request, current: dict = Depends(require_write)) -> dict:
    return automation.delete_rule(request.app.state.settings, rule_id, current["username"])


@router.post("/{rule_id}/run")
def run(rule_id: str, request: Request, current: dict = Depends(require_write)) -> dict:
    rules = [r for r in automation.list_rules(request.app.state.settings) if r["id"] == rule_id]
    if not rules:
        raise ApiError(404, "not_found", "That rule does not exist.")
    result = automation.run_rule(
        request.app.state.settings, request.app.state.jobs, rules[0], current["username"]
    )
    with db.session(request.app.state.settings) as conn:
        db.audit(conn, current["username"], "automation.run", rule_id,
                 "ok" if result["outcome"] == "ok" else "error", result["detail"][:300])
    return {"ok": result["outcome"] == "ok", **result}
