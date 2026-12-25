"""Read-only system routes: metrics, history, processes, services, logs."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request

from .. import db
from ..config import APP_VERSION
from ..deps import require_write, require_user
from ..errors import ApiError
from aurora_services import apps, memory_guard, metrics, observability, platform_info, selfcheck, storage

router = APIRouter(prefix="/system", tags=["system"])


@router.get("/self-check")
def self_check(request: Request, current: dict = Depends(require_user)) -> dict:
    """Read-only health checks. Nothing here mounts, writes or restarts anything."""
    settings = request.app.state.settings
    with db.session(settings) as conn:
        low_space = int(db.get_setting(conn, "notifications.low_space_pct", 10) or 10)
    return selfcheck.run(
        settings,
        metrics=request.app.state.metrics,
        automation=request.app.state.automation_runner,
        notifier=getattr(request.app.state, "push", None),
        low_space_pct=low_space,
    )


@router.get("/summary")
def summary(request: Request, current: dict = Depends(require_user)) -> dict:
    settings = request.app.state.settings
    store = request.app.state.jobs
    metric_data = metrics.summary(settings, request.app.state.metrics)
    try:
        storage_data = storage.summary(settings)
    except storage.StorageError as exc:
        storage_data = {
            "count": 0, "volumes": [], "available": False,
            "reason": exc.message, "mount_supported": False, "mount_reason": exc.message,
        }
    with db.session(settings) as conn:
        unread = conn.execute(
            "SELECT COUNT(*) AS n FROM notifications WHERE read_at IS NULL"
        ).fetchone()["n"]
        recent = conn.execute(
            "SELECT ts, actor, action, target, outcome FROM audit_log ORDER BY id DESC LIMIT 8"
        ).fetchall()
        jobs_rows = conn.execute(
            "SELECT id, kind, title, state, progress, message, created_at FROM jobs "
            "WHERE state IN ('queued','running') ORDER BY created_at DESC LIMIT 5"
        ).fetchall()
        db.set_setting(conn, "meta.last_dashboard_at", db.utcnow(), current["username"])
    report = platform_info.report()
    return {
        "host": {
            "name": report["hostname"],
            "os": report["os_name"],
            "kernel": report["kernel"],
            "machine": report["machine"],
            "cpu_count": report["cpu_count"],
            "memory_total": report["memory_total"],
            "uptime_s": platform_info.uptime_seconds(),
        },
        "metrics": metric_data,
        "storage": storage_data,
        "unread_notifications": int(unread),
        "active_jobs": [dict(row) for row in jobs_rows],
        "recent_activity": [dict(row) for row in recent],
        "capabilities": {
            "can_mount": report["can_mount"],
            "systemd": report["systemd"],
            "temperature": report["temperature_sensor"],
            "helper_present": report["helper_present"],
            "helper_enabled": report["helper_enabled"],
            "demo_mode": settings.demo_mode,
        },
        "sampled_at": db.utcnow(),
    }


@router.get("/history")
def history(
    request: Request,
    range: str = Query("1h", pattern="^(1h|6h|24h)$"),
    current: dict = Depends(require_user),
) -> dict:
    return metrics.history(request.app.state.settings, range)


@router.get("/processes")
def processes(
    request: Request,
    limit: int = Query(25, ge=1, le=200),
    current: dict = Depends(require_user),
) -> dict:
    return observability.processes(limit)


@router.get("/services")
def services(current: dict = Depends(require_user)) -> dict:
    return observability.services()


@router.post("/services/{unit}/restart")
def restart_service(unit: str, request: Request, current: dict = Depends(require_write)) -> dict:
    """Restart a service that belongs to Aurora's curated catalogue.

    Unit names are matched against the catalogue allowlist rather than passed
    to a shell; the helper re-validates the unit against its own copy.
    """
    item = next((entry for entry in apps.CATALOGUE if entry["unit"] == unit), None)
    if item is None:
        raise ApiError(404, "not_managed", "That service is not in Aurora's curated catalogue.")
    reply = apps.action(
        request.app.state.settings, request.app.state.jobs, item["id"], "restart", current["username"]
    )
    ok = bool(reply.get("ok"))
    message = "" if ok else (reply.get("error") or {}).get("message", "The service did not restart.")
    with db.session(request.app.state.settings) as conn:
        db.audit(conn, current["username"], "system.service.restart", unit, "ok" if ok else "error", message[:300])
        db.insert_notification(
            conn, "success" if ok else "warning",
            f"{unit} {'restarted' if ok else 'restart failed'}", message, source="observatory",
        )
    if not ok:
        raise ApiError(409, (reply.get("error") or {}).get("code", "restart_failed"), message)
    return {"ok": True, "result": reply.get("result", {})}


@router.get("/network")
def network(current: dict = Depends(require_user)) -> dict:
    return observability.network()


@router.get("/memory-guard")
def memory_guard_state(request: Request, current: dict = Depends(require_user)) -> dict:
    """Current memory guard level, thresholds and its bounded action log."""
    return memory_guard.summary(request.app.state.settings)


@router.post("/memory-guard/deferred")
def memory_guard_deferred(
    payload: dict, request: Request, current: dict = Depends(require_write)
) -> dict:
    """Record that the interface kept a heavy panel from loading while memory is tight."""
    page = str(payload.get("page") or "").strip()
    try:
        result = memory_guard.note_panel_deferred(request.app.state.settings, page)
    except ValueError as exc:
        raise ApiError(400, "invalid_value", str(exc)) from None
    return {"ok": True, **result}


@router.get("/info")
def info(request: Request, current: dict = Depends(require_user)) -> dict:
    return observability.info(request.app.state.settings)


@router.get("/health")
def health(request: Request) -> dict:
    settings = request.app.state.settings
    checks = []
    try:
        with db.session(settings) as conn:
            conn.execute("SELECT 1").fetchone()
        checks.append({"name": "database", "ok": True, "detail": "writable"})
    except Exception as exc:
        checks.append({"name": "database", "ok": False, "detail": str(exc)[:120]})
    checks.append({
        "name": "metrics sampler",
        "ok": request.app.state.metrics.latest is not None,
        "detail": "collecting" if request.app.state.metrics.latest else "warming up",
    })
    helper = platform_info.probe_mount_support()
    checks.append({"name": "privileged helper", "ok": helper[0], "detail": helper[1] or "available"})
    database_ok = all(c["ok"] for c in checks if c["name"] == "database")
    return {
        "status": "ok" if database_ok else "degraded",
        "checks": checks,
        "version": APP_VERSION,
    }


@router.get("/logs")
def logs(
    request: Request,
    level: str = Query("", pattern="^(|DEBUG|INFO|WARNING|ERROR|CRITICAL)$"),
    q: str = Query("", max_length=120),
    page: int = Query(1, ge=1, le=200),
    per_page: int = Query(100, ge=10, le=500),
    current: dict = Depends(require_user),
) -> dict:
    return observability.app_logs(
        request.app.state.settings, level=level, query=q, page=page, per_page=per_page
    )


@router.get("/journal")
def journal(
    request: Request,
    unit: str = Query("aurora-api.service", max_length=64),
    lines: int = Query(120, ge=10, le=400),
    current: dict = Depends(require_user),
) -> dict:
    return observability.system_journal(request.app.state.settings, unit, lines)


@router.get("/audit")
def audit_log(
    request: Request,
    page: int = Query(1, ge=1),
    per_page: int = Query(50, ge=10, le=200),
    current: dict = Depends(require_user),
) -> dict:
    settings = request.app.state.settings
    offset = (page - 1) * per_page
    with db.session(settings) as conn:
        rows = conn.execute(
            "SELECT * FROM audit_log ORDER BY id DESC LIMIT ? OFFSET ?", (per_page, offset)
        ).fetchall()
        total = conn.execute("SELECT COUNT(*) AS n FROM audit_log").fetchone()["n"]
    return {"items": [dict(row) for row in rows], "total": total, "page": page, "per_page": per_page}
