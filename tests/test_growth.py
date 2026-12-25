from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone

from aurora_api import db
from aurora_api.config import load_settings
from aurora_services import growth


def _day(offset: int) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=offset)).strftime("%Y-%m-%d")


def _insert(settings, day: str, used: int, free: int, root_id: str = "library") -> None:
    with db.session(settings) as conn:
        conn.execute(
            "INSERT INTO storage_snapshots(day, root_id, name, total, used, free, ts) "
            "VALUES (?,?,?,?,?,?,?) ON CONFLICT(day, root_id) DO UPDATE SET used=excluded.used, free=excluded.free",
            (day, root_id, "Aurora Library", used + free, used, free, db.utcnow()),
        )


def test_recording_is_idempotent_per_day(admin):
    first = admin.post("/api/v1/storage/growth/record")
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["ok"] is True
    assert any(item["root_id"] == "library" for item in body["recorded"])

    # A second reading on the same day replaces the first instead of adding
    # another point, so an hourly tick cannot inflate the series.
    assert admin.post("/api/v1/storage/growth/record").status_code == 200
    history = admin.get("/api/v1/storage/growth").json()
    assert history["recorded_today"] is True
    library = next(item for item in history["roots"] if item["root_id"] == "library")
    assert len(library["points"]) == 1
    assert library["latest"]["day"] == time.strftime("%Y-%m-%d", time.gmtime())

    # One day is not a trend, and the answer says so rather than inventing a date.
    assert library["growing"] is False
    assert library["days_until_full"] is None
    assert "two days" in library["basis"]


def test_projection_turns_a_slope_into_a_full_date(admin):
    settings = load_settings()
    _insert(settings, _day(2), used=10 * 1024**3, free=10 * 1024**3)
    _insert(settings, _day(0), used=12 * 1024**3, free=8 * 1024**3)

    result = growth.history(settings, 30)
    library = next(item for item in result["roots"] if item["root_id"] == "library")
    assert library["growing"] is True
    assert library["per_day"] == 1024**3
    # 8 GiB free at 1 GiB a day is eight days, and the date is a real date.
    assert library["days_until_full"] == 8
    assert library["full_on"] == (
        datetime.now(timezone.utc) + timedelta(days=8)
    ).strftime("%Y-%m-%d")


def test_a_shrinking_location_is_not_reported_as_filling(admin):
    settings = load_settings()
    _insert(settings, _day(2), used=20 * 1024**3, free=4 * 1024**3)
    _insert(settings, _day(0), used=18 * 1024**3, free=6 * 1024**3)

    result = growth.history(settings, 30)
    library = next(item for item in result["roots"] if item["root_id"] == "library")
    assert library["growing"] is False
    assert library["days_until_full"] is None
    assert library["full_on"] is None


def test_old_readings_are_pruned(admin):
    settings = load_settings()
    _insert(settings, "2000-01-01", used=1, free=1)
    growth.record(settings)
    result = growth.history(settings, growth.MAX_DAYS)
    assert all(point["day"] != "2000-01-01" for item in result["roots"] for point in item["points"])
