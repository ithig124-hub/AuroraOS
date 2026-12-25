"""Focus Mode: the sessions that actually happened, kept on this device.

The timer itself runs in the browser, which is where the person is. This module
only records what a finished session was worth, so the history survives a
reload, a different browser and a reboot — and so the numbers shown on the page
are the numbers in the database rather than whatever a tab still remembers.

Days are grouped by the *local* calendar, not UTC: a session that ends at 00:30
belongs to the day the person was working, and a streak counted in UTC would
break at the wrong hour for anyone not on Greenwich time.
"""

from __future__ import annotations

import re
import uuid
from datetime import datetime, timedelta, timezone

from aurora_api import db
from aurora_api.config import Settings

KINDS = {"focus", "short-break", "long-break"}
FOCUS_KINDS = {"focus"}
MAX_MINUTES = 300
MAX_TASK = 120
MAX_DAYS = 60
DEFAULT_DAYS = 14


class FocusError(RuntimeError):
    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def _zone():
    """The device's local timezone, whatever it is set to."""
    return datetime.now().astimezone().tzinfo


def _iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _local_day(stamp: str) -> str:
    """The local calendar day an ISO-8601 UTC timestamp falls on."""
    try:
        moment = datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return stamp[:10]
    return moment.astimezone(_zone()).strftime("%Y-%m-%d")


def _window(*, day: str = "", days: int = 1) -> tuple[str, str]:
    """UTC bounds covering one local day, or the last ``days`` local days."""
    zone = _zone()
    if day:
        try:
            start = datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=zone)
        except ValueError:
            raise FocusError("invalid_day", "Use a calendar day in the form YYYY-MM-DD.") from None
    else:
        start = datetime.now(zone).replace(hour=0, minute=0, second=0, microsecond=0)
    start = start - timedelta(days=max(0, days - 1))
    return _iso(start), _iso(start + timedelta(days=days))


def _rows(settings: Settings, start: str, end: str, *, limit: int | None = None) -> list[dict]:
    query = (
        "SELECT id, kind, planned_min, minutes, started_at, ended_at, completed, task "
        "FROM focus_sessions WHERE ended_at >= ? AND ended_at < ? ORDER BY ended_at DESC"
    )
    params: list[object] = [start, end]
    if limit:
        query += " LIMIT ?"
        params.append(limit)
    with db.session(settings) as conn:
        return [dict(row) for row in conn.execute(query, params)]


def record(
    settings: Settings,
    *,
    kind: str,
    minutes: int,
    planned_min: int | None = None,
    completed: bool = False,
    task: str = "",
    started_at: str = "",
    actor: str = "local",
) -> dict:
    """Store one finished session and return it as the interface expects it."""
    if kind not in KINDS:
        raise FocusError("invalid_kind", f"Kind must be one of: {', '.join(sorted(KINDS))}.")
    for value, name in ((minutes, "minutes"), (planned_min, "planned_min")):
        if value is None:
            continue
        if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= MAX_MINUTES:
            raise FocusError("invalid_minutes", f"{name} must be a whole number of minutes between 0 and {MAX_MINUTES}.")
    task = (task or "").strip()[:MAX_TASK]
    completed = bool(completed)
    # The plan and the actual minutes are two separate facts, stored as they
    # were reported so the history can show "12 of 25" without inventing either
    # number. Nothing here rounds one into the other.
    planned = minutes if planned_min is None else planned_min
    ended = datetime.now(timezone.utc)
    started = ended - timedelta(minutes=max(0, minutes))
    start_stamp = started_at.strip() if started_at else _iso(started)
    if len(start_stamp) != 20 or start_stamp[-1] != "Z":
        raise FocusError("invalid_start", "started_at must be an ISO-8601 UTC timestamp.")

    session_id = uuid.uuid4().hex
    with db.session(settings) as conn:
        conn.execute(
            "INSERT INTO focus_sessions(id, kind, planned_min, minutes, started_at, ended_at, "
            "completed, task, actor) VALUES (?,?,?,?,?,?,?,?,?)",
            (session_id, kind, planned, minutes, start_stamp, _iso(ended), 1 if completed else 0, task, actor),
        )
        conn.execute(
            "INSERT INTO audit_log(ts, actor, action, target, outcome, detail, ip) "
            "VALUES (?,?,?,?,?,?,?)",
            (db.utcnow(), actor, "focus.session", session_id, "ok",
             f"{kind} {minutes}/{planned} min completed={completed}", ""),
        )
        row = conn.execute(
            "SELECT id, kind, planned_min, minutes, started_at, ended_at, completed, task "
            "FROM focus_sessions WHERE id = ?",
            (session_id,),
        ).fetchone()
    return _public(dict(row))


def _public(row: dict) -> dict:
    return {
        "id": row["id"],
        "kind": row["kind"],
        "planned_min": row["planned_min"],
        "minutes": row["minutes"],
        "started_at": row["started_at"],
        "ended_at": row["ended_at"],
        "completed": bool(row["completed"]),
        "task": row["task"],
        "day": _local_day(row["ended_at"]),
    }


def _strength(per_day: dict[str, int]) -> int:
    """Consecutive local days with at least one completed focus session.

    Today not having started yet does not break a streak until the day is over:
    the count walks back from today, and if today is still empty it starts from
    yesterday instead.
    """
    zone = _zone()
    today = datetime.now(zone).replace(hour=0, minute=0, second=0, microsecond=0)
    streak = 0
    for offset in range(0, 366):
        day = (today - timedelta(days=offset)).strftime("%Y-%m-%d")
        if per_day.get(day, 0) > 0:
            streak += 1
        elif offset == 0:
            continue
        else:
            break
    return streak


def overview(settings: Settings, *, days: int = DEFAULT_DAYS, day: str = "") -> dict:
    """Today, the recent days and the streak, computed from stored sessions."""
    try:
        days = int(days)
    except (TypeError, ValueError):
        raise FocusError("invalid_range", "days must be a whole number.") from None
    days = max(1, min(MAX_DAYS, days))

    start, end = _window(days=days)
    rows = [_public(row) for row in _rows(settings, start, end)]
    today_key = day or datetime.now(_zone()).strftime("%Y-%m-%d")

    per_day: dict[str, dict[str, int]] = {}
    for row in rows:
        bucket = per_day.setdefault(
            row["day"], {"focus_minutes": 0, "breaks_minutes": 0, "sessions": 0, "completed": 0}
        )
        if row["kind"] in FOCUS_KINDS:
            bucket["focus_minutes"] += row["minutes"]
            bucket["sessions"] += 1
            bucket["completed"] += 1 if row["completed"] else 0
        else:
            bucket["breaks_minutes"] += row["minutes"]

    history = [
        {"day": key, **values}
        for key, values in sorted(per_day.items(), reverse=True)
    ]
    today = per_day.get(today_key, {"focus_minutes": 0, "breaks_minutes": 0, "sessions": 0, "completed": 0})
    focus_minutes = [row["minutes"] for row in rows if row["kind"] in FOCUS_KINDS and row["completed"]]

    return {
        "today": {"day": today_key, **today},
        "history": history,
        "sessions": rows[:40],
        "streak_days": _strength({key: values["completed"] for key, values in per_day.items()}),
        "totals": {
            "focus_minutes": sum(focus_minutes),
            "sessions": len(focus_minutes),
            "average_minutes": round(sum(focus_minutes) / len(focus_minutes), 1) if focus_minutes else 0,
            "days": days,
        },
        "kinds": sorted(KINDS),
    }


def forget(settings: Settings, session_id: str, actor: str) -> dict:
    """Remove one session. A mistyped entry should not require wiping history."""
    if not re.fullmatch(r"[0-9a-f]{32}", session_id or ""):
        raise FocusError("invalid_id", "That is not a session identifier.")
    with db.session(settings) as conn:
        removed = conn.execute("DELETE FROM focus_sessions WHERE id = ?", (session_id,)).rowcount
        if not removed:
            raise FocusError("not_found", "That session is not in the history.", 404)
        db.audit(conn, actor, "focus.forget", session_id, "ok", "one session removed")
    return {"ok": True, "removed": int(removed)}


def clear(settings: Settings, actor: str) -> dict:
    """Forget the history. The owner's own record, so the owner may delete it."""
    with db.session(settings) as conn:
        removed = conn.execute("DELETE FROM focus_sessions").rowcount
        db.audit(conn, actor, "focus.clear", "focus", "ok", f"removed {removed} sessions")
    return {"ok": True, "removed": int(removed)}
