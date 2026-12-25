"""How full storage is over time, and when it will run out.

The dashboard answers \"how full is it now?\" with a percentage. That is not the
question a small home server actually has to answer — the question is *when*
it will be full, which a single number can never say. This keeps one reading
per location per day (the library plus every mounted volume), fits a straight
line through the recent readings and turns that slope into a date.

The rows are four integers a day and are kept for 180 days, so the whole
history costs a few kB. Recording is idempotent: a second reading on the same
day replaces the first, so an hourly tick cannot inflate the series.
"""

from __future__ import annotations

import shutil
import time
from datetime import datetime, timedelta, timezone

from aurora_api import db
from aurora_api.config import Settings

from . import files

MAX_DAYS = 180
DEFAULT_DAYS = 30
_RECORD_INTERVAL = 3600.0
_last_record = 0.0


def _today() -> str:
    return time.strftime("%Y-%m-%d", time.gmtime())


def record(settings: Settings, actor: str = "system") -> dict:
    """Take today's reading for every location Aurora can see.

    A location that cannot be measured (a volume unmounted a moment ago) is
    skipped and named in `skipped`; nothing is invented for it, and yesterday's
    row is left as it was.
    """
    today = _today()
    written: list[dict] = []
    skipped: list[str] = []
    for root in files.roots(settings):
        try:
            usage = shutil.disk_usage(root.path)
        except OSError:
            skipped.append(root.name)
            continue
        with db.session(settings) as conn:
            conn.execute(
                "INSERT INTO storage_snapshots(day, root_id, name, total, used, free, ts) "
                "VALUES (?,?,?,?,?,?,?) ON CONFLICT(day, root_id) DO UPDATE SET "
                "name=excluded.name, total=excluded.total, used=excluded.used, "
                "free=excluded.free, ts=excluded.ts",
                (
                    today,
                    root.id,
                    root.name,
                    int(usage.total),
                    int(usage.used),
                    int(usage.free),
                    db.utcnow(),
                ),
            )
        written.append(
            {"root_id": root.id, "name": root.name, "used": int(usage.used), "free": int(usage.free)}
        )
    cutoff = time.strftime(
        "%Y-%m-%d", time.gmtime(time.time() - MAX_DAYS * 86400)
    )
    with db.session(settings) as conn:
        conn.execute("DELETE FROM storage_snapshots WHERE day < ?", (cutoff,))
        db.audit(conn, actor, "storage.snapshot", today, detail=f"{len(written)} locations")
    global _last_record
    _last_record = time.time()
    return {"day": today, "recorded": written, "skipped": skipped}


def maybe_record(settings: Settings) -> None:
    """Record at most once an hour; called from the metrics sampler."""
    if time.time() - _last_record < _RECORD_INTERVAL:
        return
    try:
        record(settings)
    except Exception as exc:  # a reading must never kill the sampler
        print(f"[aurora] storage snapshot failed: {exc}")


def history(settings: Settings, days: int = DEFAULT_DAYS) -> dict:
    """The recorded series per location, with a trend and a projected full date."""
    days = max(2, min(MAX_DAYS, int(days)))
    since = time.strftime("%Y-%m-%d", time.gmtime(time.time() - days * 86400))
    with db.session(settings) as conn:
        rows = conn.execute(
            "SELECT day, root_id, name, total, used, free FROM storage_snapshots "
            "WHERE day >= ? ORDER BY day",
            (since,),
        ).fetchall()
    series: dict[str, dict] = {}
    for row in rows:
        item = series.setdefault(
            row["root_id"],
            {"root_id": row["root_id"], "name": row["name"], "points": []},
        )
        item["name"] = row["name"] or item["name"]
        item["points"].append(
            {
                "day": row["day"],
                "total": row["total"],
                "used": row["used"],
                "free": row["free"],
            }
        )
    for item in series.values():
        item.update(_trend(item["points"]))
        item["latest"] = item["points"][-1] if item["points"] else None
    ordered = sorted(
        series.values(),
        key=lambda item: (item["root_id"] != "library", item["name"].lower()),
    )
    today = _today()
    return {
        "days": days,
        "since": since,
        "today": today,
        "recorded_today": any(item["latest"] and item["latest"]["day"] == today for item in ordered),
        "count": len(ordered),
        "roots": ordered,
        "max_days": MAX_DAYS,
    }


def _trend(points: list[dict]) -> dict:
    """Least-squares slope in bytes per day, and the date the space runs out.

    Two readings on the same day cannot describe a trend, so the answer is
    `null` with a reason rather than a fabricated projection. A flat or falling
    line is reported as `growing: false` — \"it is not filling\" is a real
    answer, and a negative 'days until full' would be nonsense.
    """
    usable = [p for p in points if p.get("used") is not None and p.get("day")]
    if len({p["day"] for p in usable}) < 2:
        return {"growing": False, "per_day": None, "days_until_full": None,
                "full_on": None, "basis": "needs readings from at least two days"}
    origin = datetime.fromisoformat(usable[0]["day"]).replace(tzinfo=timezone.utc)
    xs = [
        (datetime.fromisoformat(p["day"]).replace(tzinfo=timezone.utc) - origin).days
        for p in usable
    ]
    ys = [float(p["used"]) for p in usable]
    mean_x = sum(xs) / len(xs)
    mean_y = sum(ys) / len(ys)
    denominator = sum((x - mean_x) ** 2 for x in xs)
    if denominator == 0:
        return {"growing": False, "per_day": None, "days_until_full": None,
                "full_on": None, "basis": "all readings are from one day"}
    slope = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys)) / denominator
    latest = usable[-1]
    free = latest.get("free")
    result = {
        "growing": slope > 0,
        "per_day": int(round(slope)),
        "days_until_full": None,
        "full_on": None,
        "basis": f"{len(usable)} readings over {xs[-1] or 1} day(s)",
    }
    if slope > 0 and free is not None:
        days_left = free / slope
        result["days_until_full"] = int(round(days_left))
        full_on = datetime.fromisoformat(latest["day"]).replace(tzinfo=timezone.utc) + timedelta(
            days=days_left
        )
        result["full_on"] = full_on.strftime("%Y-%m-%d")
    return result
