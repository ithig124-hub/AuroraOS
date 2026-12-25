"""Sports tracker: real recorded sessions, routes, splits, progress and GPX.

Every number comes from a stored row or from arithmetic on its route. A manual
session has no route, so it has no map and no splits, and the API says so
instead of inventing a track. Dates and start times are local to the device;
point timestamps are epoch milliseconds so GPX times convert cleanly.
"""

from __future__ import annotations

import json
import math
import time
import uuid
import xml.etree.ElementTree as ET
from datetime import date as date_cls, datetime, timedelta, timezone
from xml.sax.saxutils import escape as xml_escape

from aurora_api import db
from aurora_api.config import Settings

ACTIVITIES = ("run", "walk", "cycle", "gym")
ACTIVITY_LABELS = {"run": "Run", "walk": "Walk", "cycle": "Cycle", "gym": "Gym"}
METS = {"run": 9.8, "walk": 3.5, "cycle": 7.5, "gym": 5.0}
DEFAULT_WEIGHT_KG = 70.0
DEFAULT_WEEKLY_GOAL_KM = 20.0
MAX_ROUTE_POINTS = 50000
MAX_DISTANCE_M = 5_000_000.0
MAX_DURATION_S = 7 * 24 * 3600
MAX_GPX_BYTES = 5 * 1024 * 1024
EARTH_RADIUS_M = 6_371_000.0


class SportError(RuntimeError):
    def __init__(self, code: str, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


# -- dates -------------------------------------------------------------------


def local_today() -> str:
    return time.strftime("%Y-%m-%d", time.localtime())


def _local_now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime())


def _check_date(value: str, label: str = "Date") -> str:
    text = str(value or "").strip()
    if not text:
        return local_today()
    try:
        time.strptime(text, "%Y-%m-%d")
    except ValueError:
        raise SportError("invalid_value", f"{label} must be a date in the form YYYY-MM-DD.") from None
    return text


def _check_local_datetime(value: str, day: str) -> str:
    text = str(value or "").strip()
    if not text:
        return f"{day}T00:00:00"
    if len(text) == 16:
        text += ":00"
    try:
        time.strptime(text, "%Y-%m-%dT%H:%M:%S")
    except ValueError:
        raise SportError("invalid_value", "Start time must look like YYYY-MM-DDTHH:MM:SS.") from None
    return text


def _parse_iso_ms(text: str) -> int | None:
    raw = text.strip()
    if not raw:
        return None
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return int(parsed.timestamp() * 1000)


def _iso_utc_from_ms(ms: float) -> str:
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# -- geometry and route maths ------------------------------------------------


def haversine_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lng2 - lng1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.asin(min(1.0, math.sqrt(a)))


def _number(value, label: str, *, minimum: float, maximum: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise SportError("invalid_value", f"{label} must be a number.")
    number = float(value)
    if math.isnan(number) or math.isinf(number):
        raise SportError("invalid_value", f"{label} must be a finite number.")
    if number < minimum or number > maximum:
        raise SportError("invalid_value", f"{label} must be between {minimum:g} and {maximum:g}.")
    return number


def clean_route(payload_route) -> list[dict]:
    if payload_route is None or payload_route == "":
        return []
    if not isinstance(payload_route, list):
        raise SportError("invalid_value", "Route must be a list of points.")
    if len(payload_route) > MAX_ROUTE_POINTS:
        raise SportError("invalid_value", f"Route has more than {MAX_ROUTE_POINTS} points.")
    points: list[dict] = []
    for index, entry in enumerate(payload_route):
        if not isinstance(entry, dict):
            raise SportError("invalid_value", f"Route point {index + 1} must be an object.")
        lat = _number(entry.get("lat"), f"Route point {index + 1} latitude", minimum=-90, maximum=90)
        lng = _number(entry.get("lng"), f"Route point {index + 1} longitude", minimum=-180, maximum=180)
        point: dict = {"lat": round(lat, 7), "lng": round(lng, 7)}
        t = entry.get("t")
        if t is not None and t != "":
            point["t"] = int(_number(t, f"Route point {index + 1} time", minimum=0, maximum=4_102_444_800_000))
        acc = entry.get("acc")
        if acc is not None and acc != "":
            point["acc"] = round(_number(acc, f"Route point {index + 1} accuracy", minimum=0, maximum=100000), 1)
        alt = entry.get("alt")
        if alt is not None and alt != "":
            point["alt"] = round(_number(alt, f"Route point {index + 1} altitude", minimum=-500, maximum=10000), 1)
        points.append(point)
    return points


def _segments(route: list[dict]) -> list[dict]:
    """Distance, elapsed time and climb for each consecutive pair."""
    segments: list[dict] = []
    for index in range(1, len(route)):
        a, b = route[index - 1], route[index]
        distance = haversine_m(a["lat"], a["lng"], b["lat"], b["lng"])
        dt = None
        if isinstance(a.get("t"), (int, float)) and isinstance(b.get("t"), (int, float)):
            dt = max(0.0, (b["t"] - a["t"]) / 1000.0)
        climb = 0.0
        if isinstance(a.get("alt"), (int, float)) and isinstance(b.get("alt"), (int, float)):
            diff = float(b["alt"]) - float(a["alt"])
            if diff > 1.0:  # ignore GPS altitude noise under one metre
                climb = diff
        segments.append({"distance": distance, "dt": dt, "climb": climb})
    return segments


def compute_splits(route: list[dict], interval_m: float) -> list[dict]:
    """Splits at a fixed distance, with time interpolated inside a segment."""
    segments = _segments(route)
    splits: list[dict] = []
    if not segments:
        return splits
    interval = float(interval_m)
    index = 1
    boundary = interval
    cumulative = 0.0
    split_distance = 0.0
    split_time = 0.0
    timed = all(seg["dt"] is not None for seg in segments)
    for segment in segments:
        distance = segment["distance"]
        dt = segment["dt"] or 0.0
        if distance <= 0:
            continue
        remaining = distance
        while cumulative + remaining >= boundary - 1e-6:
            need = boundary - cumulative
            fraction = need / remaining if remaining > 0 else 0.0
            piece_dt = dt * fraction
            split_distance += need
            split_time += piece_dt
            pace = split_time / (split_distance / 1000.0) if split_distance > 0 and timed else None
            splits.append(
                {
                    "index": index,
                    "distance_m": round(split_distance, 1),
                    "duration_s": round(split_time, 1) if timed else None,
                    "pace_s": round(pace, 1) if pace is not None else None,
                    "partial": False,
                }
            )
            index += 1
            boundary += interval
            cumulative += need
            remaining -= need
            dt -= piece_dt
            split_distance = 0.0
            split_time = 0.0
        cumulative += remaining
        split_distance += remaining
        split_time += dt
    # Keep the unfinished tail only when it is a meaningful part of an interval.
    # A tail within half a percent of the boundary is that boundary, not a partial.
    if split_distance >= interval * 0.05 and split_distance > 5:
        pace = split_time / (split_distance / 1000.0) if split_distance > 0 and timed else None
        splits.append(
            {
                "index": index,
                "distance_m": round(split_distance, 1),
                "duration_s": round(split_time, 1) if timed else None,
                "pace_s": round(pace, 1) if pace is not None else None,
                "partial": split_distance < interval * 0.995,
            }
        )
    return splits


def _time_to_distance(route: list[dict], target_m: float) -> float | None:
    """Seconds from the first timed point until ``target_m`` is reached."""
    segments = _segments(route)
    if not segments or any(seg["dt"] is None for seg in segments):
        return None
    cumulative = 0.0
    elapsed = 0.0
    for segment in segments:
        distance = segment["distance"]
        dt = segment["dt"] or 0.0
        if distance <= 0:
            elapsed += dt
            continue
        if cumulative + distance >= target_m:
            need = target_m - cumulative
            elapsed += dt * (need / distance)
            return elapsed
        cumulative += distance
        elapsed += dt
    return None


def route_metrics(route: list[dict]) -> dict:
    if len(route) < 2:
        return {
            "distance_m": 0.0,
            "moving_s": 0.0,
            "elevation_gain_m": 0.0,
            "km_splits": [],
            "m400_splits": [],
            "m100_splits": [],
        }
    segments = _segments(route)
    distance = sum(seg["distance"] for seg in segments)
    climb = sum(seg["climb"] for seg in segments)
    moving = 0.0
    timed_segments = [seg for seg in segments if seg["dt"] is not None]
    if timed_segments:
        for seg in timed_segments:
            dt = seg["dt"] or 0.0
            if dt <= 0:
                continue
            speed = seg["distance"] / dt if dt > 0 else 0.0
            # Ignore standing still and impossible GPS jumps when adding moving time.
            if 0.3 <= speed <= 40.0:
                moving += dt
        if moving <= 0:
            moving = sum(seg["dt"] or 0.0 for seg in timed_segments)
    return {
        "distance_m": round(distance, 1),
        "moving_s": round(moving, 1),
        "elevation_gain_m": round(climb, 1),
        "km_splits": compute_splits(route, 1000),
        "m400_splits": compute_splits(route, 400),
        "m100_splits": compute_splits(route, 100),
    }


# -- validation and storage --------------------------------------------------


def _setpoint_float(settings: Settings, key: str, default: float) -> float:
    with db.session(settings) as conn:
        value = db.get_setting(conn, key, default)
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _weight(settings: Settings) -> float:
    weight = _setpoint_float(settings, "sport.weight_kg", DEFAULT_WEIGHT_KG)
    return min(250.0, max(30.0, weight))


def _goal_m(settings: Settings) -> float:
    goal = _setpoint_float(settings, "sport.weekly_goal_km", DEFAULT_WEEKLY_GOAL_KM)
    return min(1000.0, max(1.0, goal)) * 1000.0


def _clean_payload(payload: dict, settings: Settings, *, forced_source: str = "") -> dict:
    if not isinstance(payload, dict):
        raise SportError("invalid_request", "Send the session as a JSON object.")
    activity = str(payload.get("activity") or "").strip().lower()
    if activity not in ACTIVITIES:
        raise SportError("invalid_value", f"Activity must be one of: {', '.join(ACTIVITIES)}.")
    day = _check_date(payload.get("date"), "Date")
    started_at = _check_local_datetime(payload.get("started_at"), day)
    route = clean_route(payload.get("route"))
    notes = str(payload.get("notes") or "").strip()
    if len(notes) > 2000:
        raise SportError("invalid_value", "Notes are longer than 2000 characters.")
    raw_source = str(payload.get("source") or "").strip().lower()
    if forced_source:
        source = forced_source
    else:
        if raw_source not in {"", "gps", "manual"}:
            raise SportError("invalid_value", "Source must be gps or manual.")
        source = raw_source or ("gps" if len(route) >= 2 else "manual")
    if source in {"gps", "gpx"} and len(route) < 2:
        raise SportError("invalid_value", "A GPS session needs a route with at least two points.")
    if source == "manual" and len(route) == 0:
        duration_s = payload.get("duration_s")
        duration = _number(duration_s, "Duration", minimum=1, maximum=MAX_DURATION_S)
        distance = _number(payload.get("distance_m", 0), "Distance", minimum=0, maximum=MAX_DISTANCE_M)
        moving_input = payload.get("moving_s")
        moving = duration if moving_input in (None, "") else _number(moving_input, "Moving time", minimum=0, maximum=MAX_DURATION_S)
        if moving > duration:
            raise SportError("invalid_value", "Moving time cannot be longer than the total duration.")
        elevation_input = payload.get("elevation_gain_m")
        elevation = 0.0 if elevation_input in (None, "") else _number(elevation_input, "Elevation gain", minimum=-500, maximum=20000)
        if elevation < 0:
            raise SportError("invalid_value", "Elevation gain cannot be negative.")
        return {
            "activity": activity,
            "date": day,
            "started_at": started_at,
            "distance_m": round(distance, 1),
            "duration_s": int(round(duration)),
            "moving_s": int(round(moving)),
            "elevation_gain_m": round(elevation, 1),
            "notes": notes,
            "source": "manual",
            "route": [],
        }
    if len(route) < 2:
        raise SportError("invalid_value", "A route needs at least two points.")
    metrics = route_metrics(route)
    duration_input = payload.get("duration_s")
    if duration_input in (None, ""):
        timed = [point["t"] for point in route if "t" in point]
        duration = (max(timed) - min(timed)) / 1000.0 if len(timed) >= 2 else metrics["moving_s"]
    else:
        duration = _number(duration_input, "Duration", minimum=1, maximum=MAX_DURATION_S)
    if duration <= 0:
        raise SportError("invalid_value", "Duration must be greater than zero; the route has no usable timestamps.")
    moving_input = payload.get("moving_s")
    if moving_input in (None, "", 0):
        moving = metrics["moving_s"] or duration
    else:
        moving = _number(moving_input, "Moving time", minimum=0, maximum=MAX_DURATION_S)
    moving = min(moving, duration)
    elevation_input = payload.get("elevation_gain_m")
    elevation = (
        metrics["elevation_gain_m"]
        if elevation_input in (None, "", 0)
        else _number(elevation_input, "Elevation gain", minimum=0, maximum=20000)
    )
    distance = metrics["distance_m"]
    if distance <= 0:
        raise SportError("invalid_value", "The route has no distance between its points.")
    return {
        "activity": activity,
        "date": day,
        "started_at": started_at,
        "distance_m": round(distance, 1),
        "duration_s": int(round(duration)),
        "moving_s": int(round(moving)),
        "elevation_gain_m": round(elevation, 1),
        "notes": notes,
        "source": forced_source or "gps",
        "route": route,
    }


def _calories(activity: str, moving_s: float, weight_kg: float) -> float:
    return round(METS.get(activity, 5.0) * weight_kg * (moving_s / 3600.0), 1)


def _insert(settings: Settings, values: dict, actor: str) -> dict:
    session_id = uuid.uuid4().hex
    calories = _calories(values["activity"], values["moving_s"], _weight(settings))
    with db.session(settings) as conn:
        conn.execute(
            "INSERT INTO hub_sport_sessions "
            "(id, activity, date, started_at, distance_m, duration_s, moving_s, elevation_gain_m, "
            "calories, notes, source, route, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                session_id,
                values["activity"],
                values["date"],
                values["started_at"],
                values["distance_m"],
                values["duration_s"],
                values["moving_s"],
                values["elevation_gain_m"],
                calories,
                values["notes"],
                values["source"],
                json.dumps(values["route"], separators=(",", ":")),
                db.utcnow(),
            ),
        )
        db.audit(
            conn,
            actor,
            "hub.sport.session.create",
            session_id,
            "ok",
            f"{ACTIVITY_LABELS.get(values['activity'], values['activity'])} · {values['distance_m'] / 1000:.2f} km",
        )
        row = conn.execute("SELECT * FROM hub_sport_sessions WHERE id = ?", (session_id,)).fetchone()
    return dict(row)


def _route_of(row: dict) -> list[dict]:
    try:
        route = json.loads(row.get("route") or "[]")
    except (TypeError, json.JSONDecodeError):
        return []
    return route if isinstance(route, list) else []


def _summary(row: dict) -> dict:
    route = _route_of(row)
    metrics = route_metrics(route) if len(route) >= 2 else None
    distance = float(row["distance_m"] or 0)
    moving = float(row["moving_s"] or 0)
    avg_pace = round(moving / (distance / 1000.0), 1) if distance >= 1 and moving > 0 else None
    km_splits = metrics["km_splits"] if metrics else []
    full_km = [s for s in km_splits if not s["partial"] and s["pace_s"] is not None]
    best_pace = min((s["pace_s"] for s in full_km), default=None)
    return {
        "id": row["id"],
        "activity": row["activity"],
        "activity_label": ACTIVITY_LABELS.get(row["activity"], row["activity"]),
        "date": row["date"],
        "started_at": row["started_at"],
        "distance_m": round(distance, 1),
        "distance_km": round(distance / 1000.0, 3),
        "duration_s": int(row["duration_s"] or 0),
        "moving_s": int(row["moving_s"] or 0),
        "elevation_gain_m": round(float(row["elevation_gain_m"] or 0), 1),
        "calories": round(float(row["calories"] or 0), 1),
        "avg_pace_s": avg_pace,
        "best_pace_s": round(best_pace, 1) if best_pace is not None else None,
        "has_route": len(route) >= 2,
        "route_points": len(route),
        "notes": row["notes"] or "",
        "source": row["source"],
        "created_at": row["created_at"],
    }


def _detail(row: dict) -> dict:
    summary = _summary(row)
    route = _route_of(row)
    if len(route) >= 2:
        metrics = route_metrics(route)
        summary["route"] = route
        summary["splits"] = {
            "km": metrics["km_splits"],
            "m400": metrics["m400_splits"],
            "m100": metrics["m100_splits"],
        }
        summary["splits_note"] = ""
    else:
        summary["route"] = []
        summary["splits"] = {"km": [], "m400": [], "m100": []}
        summary["splits_note"] = "This session was entered without a GPS route, so there are no per-kilometre splits."
    return summary


def create_session(settings: Settings, payload: dict, actor: str) -> dict:
    values = _clean_payload(payload, settings)
    row = _insert(settings, values, actor)
    return _detail(row)


def list_sessions(settings: Settings, limit: int = 200) -> list[dict]:
    limit = max(1, min(500, int(limit)))
    with db.session(settings) as conn:
        rows = conn.execute(
            "SELECT * FROM hub_sport_sessions ORDER BY date DESC, started_at DESC, created_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [_summary(dict(row)) for row in rows]


def get_session(settings: Settings, session_id: str) -> dict:
    with db.session(settings) as conn:
        row = conn.execute("SELECT * FROM hub_sport_sessions WHERE id = ?", (session_id,)).fetchone()
    if row is None:
        raise SportError("not_found", "That session is not here.", 404)
    return _detail(dict(row))


def delete_session(settings: Settings, session_id: str, actor: str, *, confirm: bool = False) -> dict:
    if not confirm:
        raise SportError("confirmation_required", "Deleting a session must be confirmed.")
    with db.session(settings) as conn:
        row = conn.execute(
            "SELECT id, activity, date, distance_m FROM hub_sport_sessions WHERE id = ?", (session_id,)
        ).fetchone()
        if row is None:
            raise SportError("not_found", "That session is not here.", 404)
        conn.execute("DELETE FROM hub_sport_sessions WHERE id = ?", (session_id,))
        db.audit(
            conn,
            actor,
            "hub.sport.session.delete",
            session_id,
            "ok",
            f"{row['activity']} · {row['date']} · {float(row['distance_m']) / 1000:.2f} km",
        )
    return {"ok": True, "removed": 1}


# -- progress summary --------------------------------------------------------


def _week_start(day: str) -> str:
    current = date_cls.fromisoformat(day)
    return (current - timedelta(days=current.weekday())).isoformat()


def overview(settings: Settings, *, today: str = "", limit: int = 200) -> dict:
    day = _check_date(today, "Today") if today else local_today()
    sessions = list_sessions(settings, limit=limit)
    goal_m = _goal_m(settings)
    weight = _weight(settings)

    by_week: dict[str, float] = {}
    by_day: dict[str, float] = {}
    by_day_count: dict[str, int] = {}
    month_key = day[:7]
    month_distance = 0.0
    month_duration = 0
    month_sessions = 0
    totals = {
        "sessions": len(sessions),
        "distance_m": round(sum(s["distance_m"] for s in sessions), 1),
        "duration_s": sum(s["duration_s"] for s in sessions),
        "moving_s": sum(s["moving_s"] for s in sessions),
        "elevation_gain_m": round(sum(s["elevation_gain_m"] for s in sessions), 1),
        "calories": round(sum(s["calories"] for s in sessions), 1),
    }
    by_activity = {key: {"sessions": 0, "distance_m": 0.0, "duration_s": 0} for key in ACTIVITIES}
    for session in sessions:
        week = _week_start(session["date"])
        by_week[week] = by_week.get(week, 0.0) + session["distance_m"]
        by_day[session["date"]] = by_day.get(session["date"], 0.0) + session["distance_m"]
        by_day_count[session["date"]] = by_day_count.get(session["date"], 0) + 1
        if session["date"][:7] == month_key:
            month_distance += session["distance_m"]
            month_duration += session["duration_s"]
            month_sessions += 1
        bucket = by_activity.setdefault(session["activity"], {"sessions": 0, "distance_m": 0.0, "duration_s": 0})
        bucket["sessions"] += 1
        bucket["distance_m"] = round(bucket["distance_m"] + session["distance_m"], 1)
        bucket["duration_s"] += session["duration_s"]

    current_week = _week_start(day)
    week_distance = by_week.get(current_week, 0.0)
    week_met = week_distance >= goal_m
    week_dates = [(date_cls.fromisoformat(current_week) + timedelta(days=offset)).isoformat() for offset in range(7)]
    week = {
        "start": current_week,
        "end": week_dates[-1],
        "distance_m": round(week_distance, 1),
        "goal_m": round(goal_m, 1),
        "sessions": sum(by_day_count.get(item, 0) for item in week_dates),
        "progress_pct": round(min(100.0, week_distance / goal_m * 100.0), 1) if goal_m else 0.0,
        "met": week_met,
    }

    # Streak: consecutive weeks whose distance met the goal. The current week
    # counts once it is met; before that the streak shows the last finished run.
    streak_weeks = 0
    cursor = date_cls.fromisoformat(current_week)
    if not week_met:
        cursor -= timedelta(days=7)
    while by_week.get(cursor.isoformat(), 0.0) >= goal_m:
        streak_weeks += 1
        cursor -= timedelta(days=7)

    start_day = date_cls.fromisoformat(day)
    last_7 = []
    for offset in range(6, -1, -1):
        item = (start_day - timedelta(days=offset)).isoformat()
        last_7.append(
            {
                "date": item,
                "distance_m": round(by_day.get(item, 0.0), 1),
                "sessions": by_day_count.get(item, 0),
            }
        )
    last_12_weeks = []
    for offset in range(11, -1, -1):
        week_day = (start_day - timedelta(days=start_day.weekday()) - timedelta(days=offset * 7)).isoformat()
        distance = by_week.get(week_day, 0.0)
        last_12_weeks.append(
            {
                "week_start": week_day,
                "distance_m": round(distance, 1),
                "sessions": sum(
                    by_day_count.get((date_cls.fromisoformat(week_day) + timedelta(days=i)).isoformat(), 0)
                    for i in range(7)
                ),
                "goal_m": round(goal_m, 1),
                "met": distance >= goal_m,
            }
        )

    records = _personal_records(settings, sessions)
    return {
        "today": day,
        "activities": [{"id": key, "label": ACTIVITY_LABELS[key]} for key in ACTIVITIES],
        "goal": {
            "weekly_goal_km": round(goal_m / 1000.0, 2),
            "weight_kg": round(weight, 1),
            "calories_note": "Calories are an estimate from activity type, moving time and the weight in Settings.",
        },
        "week": week,
        "streak_weeks": streak_weeks,
        "month": {
            "month": month_key,
            "distance_m": round(month_distance, 1),
            "duration_s": month_duration,
            "sessions": month_sessions,
        },
        "last_7_days": last_7,
        "last_12_weeks": last_12_weeks,
        "records": records,
        "totals": totals,
        "by_activity": by_activity,
        "sessions": sessions,
        "generated_at": db.utcnow(),
        "empty": len(sessions) == 0,
        "empty_hint": (
            "No sessions yet. Record a run with GPS, add a manual session, or import a GPX file "
            "from Strava or a watch. Everything stays on this device."
        ),
    }


def _personal_records(settings: Settings, sessions: list[dict]) -> dict:
    longest_run = None
    best_1km = None
    best_5km = None
    best_400m = None
    with db.session(settings) as conn:
        rows = {row["id"]: dict(row) for row in conn.execute("SELECT * FROM hub_sport_sessions").fetchall()}
    for session in sessions:
        if session["activity"] == "run" and session["distance_m"] > 0:
            if longest_run is None or session["distance_m"] > longest_run["distance_m"]:
                longest_run = {
                    "session_id": session["id"],
                    "date": session["date"],
                    "distance_m": session["distance_m"],
                    "duration_s": session["duration_s"],
                    "moving_s": session["moving_s"],
                }
        row = rows.get(session["id"])
        if not row:
            continue
        route = _route_of(row)
        if len(route) < 2:
            continue
        metrics = route_metrics(route)
        for split in metrics["km_splits"]:
            if split["partial"] or split["pace_s"] is None:
                continue
            if best_1km is None or split["duration_s"] < best_1km["duration_s"]:
                best_1km = {
                    "session_id": session["id"],
                    "date": session["date"],
                    "duration_s": split["duration_s"],
                    "pace_s": split["pace_s"],
                }
        for split in metrics["m400_splits"]:
            if split["partial"] or split["duration_s"] is None or split["pace_s"] is None:
                continue
            if best_400m is None or split["duration_s"] < best_400m["duration_s"]:
                best_400m = {
                    "session_id": session["id"],
                    "date": session["date"],
                    "duration_s": split["duration_s"],
                    "pace_s": split["pace_s"],
                }
        seconds_5k = _time_to_distance(route, 5000.0)
        if seconds_5k is not None and (best_5km is None or seconds_5k < best_5km["duration_s"]):
            best_5km = {
                "session_id": session["id"],
                "date": session["date"],
                "duration_s": round(seconds_5k, 1),
                "pace_s": round(seconds_5k / 5.0, 1),
            }
    return {
        "longest_run": longest_run,
        "best_1km": best_1km,
        "best_5km": best_5km,
        "best_400m": best_400m,
    }


# -- GPX ---------------------------------------------------------------------


def export_gpx(settings: Settings, session_id: str) -> tuple[str, str]:
    session = get_session(settings, session_id)
    route = session["route"]
    if len(route) < 2:
        raise SportError("no_route", "This session has no GPS route, so there is no track to export.", 409)
    label = ACTIVITY_LABELS.get(session["activity"], session["activity"])
    day = session["date"]
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<gpx version="1.1" creator="Aurora" xmlns="http://www.topografix.com/GPX/1/1">',
        "  <metadata>",
        f"    <name>{xml_escape(f'{label} {day}')}</name>",
    ]
    first_t = next((p["t"] for p in route if isinstance(p.get("t"), (int, float))), None)
    if first_t is not None:
        lines.append(f"    <time>{_iso_utc_from_ms(first_t)}</time>")
    lines += ["  </metadata>", "  <trk>", f"    <name>{xml_escape(f'{label} {day}')}</name>"]
    lines.append(f"    <type>{xml_escape(session['activity'])}</type>")
    if session["notes"]:
        lines.append(f"    <desc>{xml_escape(session['notes'])}</desc>")
    lines.append("    <trkseg>")
    for point in route:
        lines.append(f'      <trkpt lat="{point["lat"]}" lon="{point["lng"]}">')
        if isinstance(point.get("alt"), (int, float)):
            lines.append(f"        <ele>{point['alt']}</ele>")
        if isinstance(point.get("t"), (int, float)):
            lines.append(f"        <time>{_iso_utc_from_ms(point['t'])}</time>")
        lines.append("      </trkpt>")
    lines += ["    </trkseg>", "  </trk>", "</gpx>", ""]
    filename = f"aurora-{session['activity']}-{day}-{session_id[:6]}.gpx"
    return "\n".join(lines), filename


def _tag_name(element: ET.Element) -> str:
    return element.tag.rsplit("}", 1)[-1].lower()


def _child_text(element: ET.Element, name: str) -> str:
    for child in element:
        if _tag_name(child) == name and child.text:
            return child.text.strip()
    return ""


def _activity_from_gpx(text: str) -> str:
    value = text.strip().lower()
    if any(word in value for word in ("run", "jog", "trail")):
        return "run"
    if any(word in value for word in ("walk", "hike")):
        return "walk"
    if any(word in value for word in ("bike", "cycl", "ride", "bicycl")):
        return "cycle"
    if any(word in value for word in ("gym", "strength", "workout", "fitness")):
        return "gym"
    return ""


def import_gpx(settings: Settings, gpx_text: str, actor: str, *, activity: str = "", date: str = "") -> dict:
    if not isinstance(gpx_text, str) or not gpx_text.strip():
        raise SportError("invalid_value", "Paste or choose a GPX file first.")
    if len(gpx_text.encode("utf-8", errors="replace")) > MAX_GPX_BYTES:
        raise SportError("invalid_value", "That GPX file is larger than 5 MB.")
    if "<!DOCTYPE" in gpx_text.upper():
        raise SportError("invalid_value", "GPX files with a DOCTYPE are not accepted.")
    try:
        root = ET.fromstring(gpx_text)
    except ET.ParseError as exc:
        raise SportError("invalid_value", f"That file is not valid GPX: {exc}.") from None
    track_type = ""
    for element in root.iter():
        if _tag_name(element) == "type" and element.text:
            track_type = element.text
            break
    points: list[dict] = []
    for element in root.iter():
        if _tag_name(element) not in {"trkpt", "rtept"}:
            continue
        lat_raw, lng_raw = element.attrib.get("lat"), element.attrib.get("lon")
        if lat_raw is None or lng_raw is None:
            continue
        try:
            lat = float(lat_raw)
            lng = float(lng_raw)
        except ValueError:
            raise SportError("invalid_value", "A GPX point has a latitude or longitude that is not a number.") from None
        point: dict = {"lat": round(lat, 7), "lng": round(lng, 7)}
        ele_text = _child_text(element, "ele")
        if ele_text:
            try:
                point["alt"] = round(float(ele_text), 1)
            except ValueError:
                pass
        time_text = _child_text(element, "time")
        if time_text:
            ms = _parse_iso_ms(time_text)
            if ms is not None:
                point["t"] = ms
        points.append(point)
        if len(points) > MAX_ROUTE_POINTS:
            raise SportError("invalid_value", f"Route has more than {MAX_ROUTE_POINTS} points.")
    if len(points) < 2:
        raise SportError("invalid_value", "That GPX file has no track with at least two points.")
    times = [point["t"] for point in points if "t" in point]
    if len(times) < 2:
        raise SportError("invalid_value", "That GPX file has no timestamps, so the duration cannot be read.")
    first_ms = min(times)
    last_ms = max(times)
    duration = (last_ms - first_ms) / 1000.0
    if duration <= 0:
        raise SportError("invalid_value", "That GPX file's timestamps do not span any time.")
    local_start = datetime.fromtimestamp(first_ms / 1000).replace(microsecond=0)
    chosen_day = _check_date(date, "Date") if date else local_start.strftime("%Y-%m-%d")
    chosen_activity = (activity or _activity_from_gpx(track_type) or "run").strip().lower()
    if chosen_activity not in ACTIVITIES:
        raise SportError("invalid_value", f"Activity must be one of: {', '.join(ACTIVITIES)}.")
    notes = ""
    for element in root.iter():
        if _tag_name(element) in {"desc", "name"} and element.text and element.text.strip():
            notes = element.text.strip()[:2000]
            break
    payload = {
        "activity": chosen_activity,
        "date": chosen_day,
        "started_at": local_start.strftime("%Y-%m-%dT%H:%M:%S"),
        "duration_s": duration,
        "route": points,
        "notes": f"Imported from GPX. {notes}".strip()[:2000],
        "source": "gpx",
    }
    values = _clean_payload(payload, settings, forced_source="gpx")
    row = _insert(settings, values, actor)
    return _detail(row)
