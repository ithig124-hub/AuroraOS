"""Memory guard for the 2 GB board.

Watches RAM use (fed by the existing metrics sampler, or checked on demand),
keeps heavy interface panels from loading while memory is tight, and records
every action it takes in a bounded local log. Nothing here kills processes or
drops data: it only lowers what the interface is allowed to load.
"""

from __future__ import annotations

import logging
import time

import psutil

from aurora_api import db
from aurora_api.config import Settings

log = logging.getLogger("aurora.memory_guard")

# Interface pages that cost the most memory in the browser.
HEAVY_PANELS = {
    "vault": "Vault file browser",
    "storage": "Storage manager",
    "observatory": "Observatory",
    "notebook": "Notebook",
    "start": "Aether startpage",
    "backups": "Backup Centre",
}

DEFAULT_SOFT_PCT = 82
DEFAULT_HARD_PCT = 92
HYSTERESIS_PCT = 4
MAX_LOG_ROWS = 500
LOG_KEEP_DAYS = 14

STATE_KEY = "memory.guard.state"


def _thresholds(settings: Settings) -> dict:
    with db.session(settings) as conn:
        enabled = bool(db.get_setting(conn, "memory.guard_enabled", True))
        soft = int(db.get_setting(conn, "memory.guard_soft_pct", DEFAULT_SOFT_PCT) or DEFAULT_SOFT_PCT)
        hard = int(db.get_setting(conn, "memory.guard_hard_pct", DEFAULT_HARD_PCT) or DEFAULT_HARD_PCT)
    if hard <= soft:
        hard = min(99, soft + 5)
    return {"enabled": enabled, "soft_pct": soft, "hard_pct": hard}


def _level_for(pct: float, previous: str, soft: int, hard: int) -> str:
    if pct >= hard:
        return "critical"
    if pct >= soft:
        return "tight"
    # Hysteresis: stay reduced until memory clearly recovers, so the guard
    # does not flap on every sample around the threshold.
    if previous in {"tight", "critical"} and pct >= soft - HYSTERESIS_PCT:
        return "tight" if previous == "tight" else "tight"
    return "normal"


def _record(settings: Settings, level: str, action: str, pct: float | None, avail_mb: float | None, detail: str) -> None:
    with db.session(settings) as conn:
        conn.execute(
            "INSERT INTO memory_guard_log(ts, level, action, mem_pct, avail_mb, detail) VALUES (?,?,?,?,?,?)",
            (db.utcnow(), level, action, pct, avail_mb, detail[:300]),
        )
        # Bounded growth: keep at most MAX_LOG_ROWS rows and only LOG_KEEP_DAYS days.
        conn.execute(
            "DELETE FROM memory_guard_log WHERE id NOT IN "
            "(SELECT id FROM memory_guard_log ORDER BY id DESC LIMIT ?)",
            (MAX_LOG_ROWS,),
        )
        conn.execute(
            "DELETE FROM memory_guard_log WHERE ts < ?",
            (time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - LOG_KEEP_DAYS * 86400)),),
        )


def evaluate(
    settings: Settings,
    *,
    mem_pct: float | None = None,
    avail_bytes: int | None = None,
    persist: bool = True,
) -> dict:
    """Check memory use and move the guard between normal, tight and critical.

    ``mem_pct`` and ``avail_bytes`` can be supplied by the metrics sampler; when
    omitted they are read from the OS now. State changes are logged once per
    transition, never per sample.
    """
    config = _thresholds(settings)
    if mem_pct is None or avail_bytes is None:
        try:
            vm = psutil.virtual_memory()
            mem_pct = round(float(vm.percent), 1) if mem_pct is None else mem_pct
            avail_bytes = int(vm.available) if avail_bytes is None else avail_bytes
        except Exception:  # noqa: BLE001 - a missing reading must not stop the sampler
            return {**summary(settings), "available": False, "reason": "Memory readings are unavailable on this host."}
    avail_mb = round(avail_bytes / (1024 * 1024), 1) if avail_bytes is not None else None
    with db.session(settings) as conn:
        previous = db.get_setting(conn, STATE_KEY, {}) or {}
    prev_level = previous.get("level", "normal")
    if not config["enabled"]:
        level = "normal"
        action = "disabled"
    else:
        level = _level_for(float(mem_pct), prev_level, config["soft_pct"], config["hard_pct"])
        action = "none"
    now = db.utcnow()
    state = {
        "level": level,
        "since": previous.get("since", now) if level == prev_level else now,
        "mem_pct": round(float(mem_pct), 1),
        "avail_mb": avail_mb,
        "updated_at": now,
        "enabled": config["enabled"],
        "soft_pct": config["soft_pct"],
        "hard_pct": config["hard_pct"],
    }
    if level != prev_level or previous.get("updated_at") is None:
        if persist:
            with db.session(settings) as conn:
                db.set_setting(conn, STATE_KEY, state, "system")
        if level != prev_level:
            if level == "normal":
                detail = f"Memory recovered to {mem_pct:.0f}% used; heavy panels load again."
                if config["enabled"]:
                    _record(settings, level, "cleared", mem_pct, avail_mb, detail)
                    log.info("memory guard cleared: %.0f%% used, %.0f MB free", mem_pct, avail_mb or 0)
            else:
                limit = "critical" if level == "critical" else "tight"
                detail = (
                    f"Memory at {mem_pct:.0f}% used ({avail_mb:.0f} MB available). "
                    f"Guard level {limit}; heavy panels stay unloaded."
                )
                _record(settings, level, f"entered_{level}", mem_pct, avail_mb, detail)
                log.warning("memory guard %s: %s", level, detail)
                if persist:
                    with db.session(settings) as conn:
                        db.insert_notification(
                            conn,
                            "warning" if level == "tight" else "critical",
                            f"Memory guard: {level}",
                            detail,
                            source="memory",
                            dedupe_key=f"memory-guard-{level}",
                        )
    elif persist:
        with db.session(settings) as conn:
            db.set_setting(conn, STATE_KEY, state, "system")
    return {**state, "available": True, "heavy_panels": [{"page": key, "label": label} for key, label in HEAVY_PANELS.items()]}


def current_level(settings: Settings) -> str:
    with db.session(settings) as conn:
        state = db.get_setting(conn, STATE_KEY, {}) or {}
    return str(state.get("level", "normal"))


def note_panel_deferred(settings: Settings, page: str) -> dict:
    """Record that a heavy panel was kept from loading. Only while tight."""
    if page not in HEAVY_PANELS:
        raise ValueError("That is not a heavy panel.")
    level = current_level(settings)
    if level in {"tight", "critical"}:
        with db.session(settings) as conn:
            state = db.get_setting(conn, STATE_KEY, {}) or {}
        _record(
            settings,
            level,
            "panel_deferred",
            state.get("mem_pct"),
            state.get("avail_mb"),
            f"{HEAVY_PANELS[page]} was not loaded while memory is {level}.",
        )
        return {"logged": True, "level": level}
    return {"logged": False, "level": level}


def summary(settings: Settings) -> dict:
    config = _thresholds(settings)
    with db.session(settings) as conn:
        state = db.get_setting(conn, STATE_KEY, {}) or {}
        rows = conn.execute(
            "SELECT ts, level, action, mem_pct, avail_mb, detail FROM memory_guard_log ORDER BY id DESC LIMIT 30"
        ).fetchall()
    level = state.get("level", "normal" if config["enabled"] else "disabled")
    merged = {
        "level": level,
        "enabled": config["enabled"],
        "soft_pct": config["soft_pct"],
        "hard_pct": config["hard_pct"],
        "mem_pct": state.get("mem_pct"),
        "avail_mb": state.get("avail_mb"),
        "since": state.get("since"),
        "updated_at": state.get("updated_at"),
    }
    return {
        **merged,
        "available": True,
        "heavy_panels": [{"page": key, "label": label} for key, label in HEAVY_PANELS.items()],
        "log": [dict(row) for row in rows],
        "rules": {
            "tight_action": "Heavy panels show a notice instead of loading. An explicit 'Load anyway' is allowed.",
            "critical_action": "Heavy panels stay unloaded until memory recovers. Nothing is killed.",
            "hysteresis_pct": HYSTERESIS_PCT,
        },
    }
