"""Settings: non-secret configuration only, validated on the server."""

from __future__ import annotations

import json
import shutil
import urllib.parse

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .. import db
from ..deps import require_write, require_user
from ..errors import ApiError
from aurora_services import backups, observability, platform_info, push, storage
from ..config import APP_VERSION

router = APIRouter(prefix="/settings", tags=["settings"])

SCHEMA: dict[str, dict] = {
    "general.site_name": {"type": "str", "default": "Aurora", "max": 48},
    "general.owner_name": {"type": "str", "default": "", "max": 48},
    "general.timezone_note": {"type": "str", "default": "", "max": 80},
    "storage.read_only_by_default": {"type": "bool", "default": True},
    "storage.auto_mount_approved": {"type": "bool", "default": False},
    # Drive names Aurora should prefer, in order. The Vault, the Library and
    # Chronicle uploads open the first connected drive with a matching label;
    # CHILLDRIVE is the default so a USB stick with that name is used on plug-in.
    "storage.preferred_drives": {
        "type": "list",
        "default": ["CHILLDRIVE"],
        "max_items": 8,
        "max_length": 32,
    },
    "backups.retention": {"type": "int", "default": 7, "min": 1, "max": 90},
    "backups.default_destination": {"type": "str", "default": "local", "max": 120},
    "automation.webhooks_enabled": {"type": "bool", "default": False},
    "notifications.low_space_pct": {"type": "int", "default": 10, "min": 1, "max": 50},
    "notifications.push_enabled": {"type": "bool", "default": False},
    "notifications.push_url": {"type": "url", "default": "", "max": 300},
    "vault.confirm_permanent_delete": {"type": "bool", "default": True},
    # Focus Mode: the lengths the timer offers and the ambience it may play.
    # Kept with the other settings so a preset survives a reload and follows the
    # owner to any browser that opens Aurora.
    "focus.focus_min": {"type": "int", "default": 25, "min": 1, "max": 120},
    "focus.short_min": {"type": "int", "default": 5, "min": 1, "max": 30},
    "focus.long_min": {"type": "int", "default": 15, "min": 1, "max": 60},
    "focus.daily_goal": {"type": "int", "default": 4, "min": 1, "max": 24},
    "focus.ambient": {
        "type": "str",
        "default": "off",
        "max": 12,
        "choices": ["off", "rain", "forest", "ocean", "wind", "night"],
    },
    "privacy.telemetry": {"type": "bool", "default": False},
    # The Home widget board. An empty list keeps the dashboard exactly as it was
    # before widgets existed, and the ids are validated so a stored list can only
    # ever name a widget the interface knows how to draw.
    "home.widgets": {
        "type": "list",
        "default": [],
        "choices": ["weather", "clock", "note", "storage"],
        "max_items": 4,
    },
    "home.note": {"type": "str", "default": "", "max": 400},
    # Weather is opt-in and off by default: it is the only thing Aurora's own
    # server fetches from the internet on its own behalf. Open-Meteo needs no key.
    "home.weather_enabled": {"type": "bool", "default": False},
    "home.weather_place": {"type": "str", "default": "", "max": 80},
    "home.weather_lat": {"type": "number", "default": None, "min": -90, "max": 90},
    "home.weather_lon": {"type": "number", "default": None, "min": -180, "max": 180},
    # Xander's own model, served by llama.cpp or Ollama on this board (or on
    # another machine in the house). Off by default: an install that never
    # wanted a local model must not point at a port nothing listens on. The URL
    # is http(s) only because the server is the thing that fetches it.
    "xander.local_enabled": {"type": "bool", "default": False},
    "xander.local_url": {"type": "url", "default": "http://127.0.0.1:8080/v1", "max": 200},
    "xander.local_model": {"type": "str", "default": "", "max": 120},
    # Sports tracker: the weekly distance goal and the weight used for the
    # calorie estimate. Both are plain numbers the owner can change.
    "sport.weekly_goal_km": {"type": "number", "default": 20, "min": 1, "max": 1000},
    "sport.weight_kg": {"type": "number", "default": 70, "min": 30, "max": 250},
    # Memory guard for the 2 GB board. Enabled by default: it only lowers what
    # the interface loads when RAM is tight, and logs every move.
    "memory.guard_enabled": {"type": "bool", "default": True},
    "memory.guard_soft_pct": {"type": "int", "default": 82, "min": 50, "max": 95},
    "memory.guard_hard_pct": {"type": "int", "default": 92, "min": 55, "max": 99},
}


class SettingsPatch(BaseModel):
    values: dict[str, object] = Field(default_factory=dict)


def current_settings(settings) -> dict:
    with db.session(settings) as conn:
        stored = db.all_settings(conn)
    merged = {}
    for key, spec in SCHEMA.items():
        value = stored.get(key, spec["default"])
        # A list default is shared across every caller; hand out a copy so one
        # request cannot mutate the schema another request reads.
        merged[key] = list(value) if isinstance(value, list) else value
    for key, value in stored.items():
        merged.setdefault(key, value)
    return merged


def _validate(key: str, value) -> object:
    if key not in SCHEMA:
        raise ApiError(400, "unknown_setting", f"'{key}' is not a configurable setting.")
    spec = SCHEMA[key]
    if spec["type"] == "bool":
        if not isinstance(value, bool):
            raise ApiError(400, "invalid_value", f"{key} must be true or false.")
        return value
    if spec["type"] == "url":
        # http(s) only: this value is fetched by the server, so no file, no
        # shell scheme, and no relative path can ever be stored here.
        text = str(value or "").strip()
        if not text:
            return ""
        parsed = urllib.parse.urlparse(text)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ApiError(400, "invalid_value", f"{key} must be an http(s) URL.")
        if len(text) > spec.get("max", 300):
            raise ApiError(400, "invalid_value", f"{key} is too long.")
        return text
    if spec["type"] == "list":
        if not isinstance(value, list):
            raise ApiError(400, "invalid_value", f"{key} must be a list.")
        choices = spec.get("choices") or []
        max_length = spec.get("max_length", 64)
        items: list[str] = []
        seen: set[str] = set()
        for entry in value:
            text = str(entry).strip()
            if not text:
                raise ApiError(400, "invalid_value", f"{key} cannot contain an empty entry.")
            if choices and text not in choices:
                raise ApiError(400, "invalid_value", f"'{text}' is not a {key} option.")
            if len(text) > max_length:
                raise ApiError(400, "invalid_value",
                               f"{key} entries are limited to {max_length} characters.")
            # Drive names compare without case: CHILLDRIVE and chilldrive match
            # the same stick, so listing both would be a duplicate.
            marker = text.casefold() if not choices else text
            if marker in seen:
                raise ApiError(400, "invalid_value", f"{key} lists '{text}' twice.")
            seen.add(marker)
            items.append(text)
        if len(items) > spec.get("max_items", 10):
            raise ApiError(400, "invalid_value",
                           f"{key} takes at most {spec.get('max_items')} entries.")
        return items
    if spec["type"] == "number":
        if value is None or value == "":
            return None
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ApiError(400, "invalid_value", f"{key} must be a number.")
        if value < spec.get("min", -10**9) or value > spec.get("max", 10**9):
            raise ApiError(400, "invalid_value",
                           f"{key} must be between {spec.get('min')} and {spec.get('max')}.")
        return float(value)
    if spec["type"] == "int":
        if not isinstance(value, int) or isinstance(value, bool):
            raise ApiError(400, "invalid_value", f"{key} must be a whole number.")
        if value < spec.get("min", 0) or value > spec.get("max", 10**9):
            raise ApiError(400, "invalid_value",
                           f"{key} must be between {spec.get('min')} and {spec.get('max')}.")
        return value
    text = str(value or "")
    if len(text) > spec.get("max", 200):
        raise ApiError(400, "invalid_value", f"{key} is too long.")
    choices = spec.get("choices")
    if choices and text not in choices:
        raise ApiError(400, "invalid_value", f"{key} must be one of: {', '.join(choices)}.")
    return text


@router.get("")
def read(request: Request, current: dict = Depends(require_user)) -> dict:
    settings = request.app.state.settings
    return {
        "values": current_settings(settings),
        "schema": SCHEMA,
        "runtime": {
            "data_dir": str(settings.data_dir),
            "library": str(settings.library_root),
            "backups": str(settings.backup_root),
            "mount_root": str(settings.mount_root),
            "https": settings.https,
            "metrics_interval": settings.metrics_interval,
            "max_upload": settings.max_upload_bytes,
            "demo_mode": settings.demo_mode,
            "bind": f"{settings.bind_host}:{settings.bind_port}",
        },
        "platform": platform_info.report(),
        "push": push.status(settings, getattr(request.app.state, "push", None)),
    }


@router.post("/push/test")
def push_test(request: Request, current: dict = Depends(require_write)) -> dict:
    """Send one message so the owner knows the topic works before trusting it."""
    settings = request.app.state.settings
    config = push.current(settings)
    if not config["url"]:
        raise ApiError(400, "not_configured", "Add a push topic URL first.")
    try:
        result = push.send(
            config["url"],
            "Aurora test message",
            f"Sent from {platform_info.report()['hostname']}. Alerts will arrive like this.",
            "info",
        )
    except push.PushError as exc:
        with db.session(settings) as conn:
            db.audit(conn, current["username"], "settings.push_test", "push", "error", str(exc)[:300])
        raise ApiError(502, "push_failed", str(exc)) from None
    with db.session(settings) as conn:
        db.audit(conn, current["username"], "settings.push_test", "push", "ok", f"HTTP {result['status']}")
    return {"ok": True, "status": result["status"], "message": "Test message sent."}


@router.patch("")
def update(request: Request, payload: SettingsPatch, current: dict = Depends(require_write)) -> dict:
    settings = request.app.state.settings
    cleaned = {key: _validate(key, value) for key, value in payload.values.items()}
    if not cleaned:
        raise ApiError(400, "invalid_request", "No settings were supplied.")
    with db.session(settings) as conn:
        for key, value in cleaned.items():
            db.set_setting(conn, key, value, current["username"])
        db.audit(conn, current["username"], "settings.update", ",".join(cleaned), detail=json.dumps(cleaned)[:300])
    return {"ok": True, "values": current_settings(settings)}


@router.get("/network")
def network(request: Request, current: dict = Depends(require_user)) -> dict:
    settings = request.app.state.settings
    data = observability.network()
    data["bind"] = f"{settings.bind_host}:{settings.bind_port}"
    data["https"] = settings.https
    data["notes"] = [
        "Aurora binds to the intended interface only; change AURORA_BIND to expose it on the LAN.",
        "HTTP does not encrypt traffic. Put Aurora behind HTTPS before using it outside a trusted network.",
        "aurora.local requires the mDNS module; an IP address is always a valid fallback.",
    ]
    return data


@router.get("/export")
def export(request: Request, current: dict = Depends(require_user)) -> JSONResponse:
    settings = request.app.state.settings
    with db.session(settings) as conn:
        policy = [dict(row) for row in conn.execute(
            "SELECT stable_id, label, role, approved, auto_mount, read_only FROM volumes"
        ).fetchall()]
        rules = [dict(row) for row in conn.execute("SELECT * FROM automation_rules").fetchall()]
    for rule in rules:
        rule["config"] = json.loads(rule["config"] or "{}")
    payload = {
        "exported_at": db.utcnow(),
        "app": "Aurora",
        "version": APP_VERSION,
        "settings": current_settings(settings),
        "volume_policy": policy,
        "automation": rules,
        "backups": [
            {k: b[k] for k in ("id", "label", "created_at", "archive_path", "size_bytes", "state")}
            for b in backups.list_backups(settings, 200)
        ],
        "secrets": "This export intentionally contains no passwords, session tokens or keys.",
    }
    filename = "aurora-config-" + db.utcnow().replace(":", "").replace("-", "") + ".json"
    return JSONResponse(
        payload,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/compatibility")
def compatibility(request: Request, current: dict = Depends(require_user)) -> dict:
    settings = request.app.state.settings
    try:
        usage = shutil.disk_usage(settings.data_dir)
        disk = {"total": usage.total, "free": usage.free}
    except OSError:
        disk = None
    report = platform_info.report()
    verdicts = []
    for name, ok, detail in (
        ("Linux host", report["linux"], report["os_name"]),
        ("systemd", report["systemd"], "service management available" if report["systemd"] else "not present"),
        ("Block discovery (lsblk)", report["utilities"]["lsblk"], "lsblk"),
        ("Mount helper", report["helper_present"] and report["helper_enabled"],
         "installed and enabled" if report["can_mount"] else "not active"),
        ("Temperature sensor", report["temperature_sensor"], "exposed by the kernel" if report["temperature_sensor"] else "unavailable"),
    ):
        verdicts.append({"name": name, "ok": bool(ok), "detail": detail})
    return {
        "platform": report,
        "disk": disk,
        "checks": verdicts,
        "filesystems": sorted(storage.SUPPORTED_FILESYSTEMS),
    }
