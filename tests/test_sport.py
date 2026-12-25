"""Sports tracker: real rows, real route maths, honest empty states, GPX."""

from __future__ import annotations

import math

API = "/api/v1"
BASE_T = 1_766_000_000_000


def build_route(distance_m: float, pace_s_per_km: float = 300.0, step_m: float = 10.0) -> list[dict]:
    """A straight north-bound route: ``distance_m`` at constant pace."""
    steps = max(2, int(round(distance_m / step_m)))
    step = distance_m / steps
    step_deg = step / 111_194.9
    speed = 1000.0 / pace_s_per_km  # m/s
    dt_ms = int(round(step / speed * 1000))
    return [
        {"lat": round(12.0 + i * step_deg, 7), "lng": 77.0, "t": BASE_T + i * dt_ms, "acc": 5, "alt": 800 + (i // 5) * 1.5}
        for i in range(steps + 1)
    ]


def test_sport_overview_starts_empty_and_honest(client):
    data = client.get(f"{API}/hub/sport/overview", params={"today": "2026-12-16"}).json()
    assert data["empty"] is True
    assert data["sessions"] == []
    assert data["week"]["distance_m"] == 0
    assert data["streak_weeks"] == 0
    assert data["records"] == {"longest_run": None, "best_1km": None, "best_5km": None, "best_400m": None}
    assert data["goal"]["weekly_goal_km"] == 20
    assert "No sessions yet" in data["empty_hint"]
    assert len(data["last_7_days"]) == 7 and len(data["last_12_weeks"]) == 12


def test_manual_session_is_saved_with_estimate_and_no_fake_splits(client):
    created = client.post(
        f"{API}/hub/sport/sessions",
        json={
            "activity": "run",
            "date": "2026-12-14",
            "distance_m": 5000,
            "duration_s": 1500,
            "notes": "Evening loop",
        },
    )
    assert created.status_code == 200, created.text
    item = created.json()["item"]
    assert item["distance_km"] == 5.0
    assert item["avg_pace_s"] == 300.0
    assert item["moving_s"] == 1500
    assert item["calories"] > 0
    assert item["has_route"] is False
    assert item["splits"] == {"km": [], "m400": [], "m100": []}
    assert "without a GPS route" in item["splits_note"]

    listing = client.get(f"{API}/hub/sport/sessions").json()
    assert listing["count"] == 1
    assert listing["items"][0]["notes"] == "Evening loop"

    missing = client.get(f"{API}/hub/sport/sessions/nope")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "not_found"


def test_manual_and_gps_validation_is_typed(client):
    cases = [
        {"activity": "swim", "date": "2026-12-14", "distance_m": 1000, "duration_s": 300},
        {"activity": "run", "date": "14/12/2026", "distance_m": 1000, "duration_s": 300},
        {"activity": "run", "date": "2026-12-14", "distance_m": -5, "duration_s": 300},
        {"activity": "run", "date": "2026-12-14", "distance_m": 1000, "duration_s": 300, "moving_s": 400},
        {"activity": "run", "date": "2026-12-14", "distance_m": 1000, "duration_s": 0},
        {"activity": "run", "date": "2026-12-14", "distance_m": "far", "duration_s": 300},
        {"activity": "run", "date": "2026-12-14", "source": "gps"},
        {"activity": "run", "date": "2026-12-14", "route": [{"lat": 200, "lng": 0}, {"lat": 1, "lng": 0}], "duration_s": 300},
    ]
    for body in cases:
        response = client.post(f"{API}/hub/sport/sessions", json=body)
        assert response.status_code == 400, body
        assert response.json()["error"]["code"] == "invalid_value", body


def test_gps_session_stores_route_and_computes_splits(client):
    route = build_route(1000, pace_s_per_km=300.0)
    created = client.post(
        f"{API}/hub/sport/sessions",
        json={
            "activity": "run",
            "date": "2026-12-16",
            "started_at": "2026-12-16T07:30:00",
            "duration_s": 300,
            "route": route,
            "notes": "Track",
        },
    )
    assert created.status_code == 200, created.text
    item = created.json()["item"]
    assert item["source"] == "gps"
    assert item["has_route"] is True
    assert item["route_points"] == len(route)
    assert math.isclose(item["distance_m"], 1000, abs_tol=2.0)
    assert math.isclose(item["moving_s"], 300, abs_tol=1.0)
    assert item["avg_pace_s"] == 300.0
    assert item["best_pace_s"] == 300.0
    assert item["elevation_gain_m"] > 0, "altitude climb is read from the route"

    splits = item["splits"]
    assert len(splits["km"]) == 1 and splits["km"][0]["partial"] is False
    assert math.isclose(splits["km"][0]["pace_s"], 300.0, abs_tol=1.0)
    # 2 full 400 m intervals + a 200 m partial, 10 full 100 m intervals.
    assert len(splits["m400"]) == 3 and splits["m400"][-1]["partial"] is True
    assert math.isclose(splits["m400"][0]["duration_s"], 120.0, abs_tol=1.0)
    assert len(splits["m100"]) == 10
    assert all(entry["partial"] is False and math.isclose(entry["duration_s"], 30.0, abs_tol=1.0) for entry in splits["m100"])

    detail = client.get(f"{API}/hub/sport/sessions/{item['id']}").json()["item"]
    assert len(detail["route"]) == len(route)
    assert detail["route"][0]["lat"] == route[0]["lat"]
    assert detail["route"][0]["acc"] == 5


def test_overview_goal_streak_charts_and_personal_records(client):
    five_k = build_route(5000, pace_s_per_km=300.0, step_m=10.0)
    created = client.post(
        f"{API}/hub/sport/sessions",
        json={
            "activity": "run",
            "date": "2026-12-14",
            "started_at": "2026-12-14T06:00:00",
            "duration_s": 1500,
            "route": five_k,
        },
    )
    assert created.status_code == 200, created.text
    client.post(
        f"{API}/hub/sport/sessions",
        json={"activity": "run", "date": "2026-12-16", "distance_m": 7000, "duration_s": 2400},
    )
    client.post(
        f"{API}/hub/sport/sessions",
        json={"activity": "cycle", "date": "2026-12-10", "distance_m": 12000, "duration_s": 1800},
    )

    data = client.get(f"{API}/hub/sport/overview", params={"today": "2026-12-16"}).json()
    # Week Mon 14 Dec - Sun 20 Dec: 5 km + 7 km = 12 km of a 20 km goal.
    assert data["week"]["start"] == "2026-12-14"
    assert data["week"]["distance_m"] == 12000
    assert data["week"]["met"] is False
    assert math.isclose(data["week"]["progress_pct"], 60.0, abs_tol=0.5)
    assert data["streak_weeks"] == 0
    assert data["month"]["distance_m"] == 24000
    assert data["month"]["sessions"] == 3
    assert data["totals"]["sessions"] == 3
    assert data["last_7_days"][-1]["date"] == "2026-12-16"
    assert data["last_7_days"][-1]["distance_m"] == 7000
    assert data["last_12_weeks"][-1]["week_start"] == "2026-12-14"
    assert data["last_12_weeks"][-1]["distance_m"] == 12000

    records = data["records"]
    assert records["longest_run"]["distance_m"] == 7000, "cycle is not a run"
    assert math.isclose(records["best_1km"]["pace_s"], 300.0, abs_tol=1.0)
    assert math.isclose(records["best_5km"]["duration_s"], 1500.0, abs_tol=2.0)
    assert math.isclose(records["best_400m"]["duration_s"], 120.0, abs_tol=1.0)

    # Meeting the goal makes the ring full and the streak one week.
    saved = client.patch(f"{API}/settings", json={"values": {"sport.weekly_goal_km": 10}})
    assert saved.status_code == 200
    after = client.get(f"{API}/hub/sport/overview", params={"today": "2026-12-16"}).json()
    assert after["week"]["met"] is True
    assert after["week"]["progress_pct"] == 100.0
    # The 12 km cycle last week (7-13 Dec) also meets the new 10 km goal, so
    # the streak is two weeks: last week and this week.
    assert after["streak_weeks"] == 2

    # A bad goal is refused like every other setting.
    bad = client.patch(f"{API}/settings", json={"values": {"sport.weekly_goal_km": 0}})
    assert bad.status_code == 400


def test_delete_requires_confirmation(client):
    created = client.post(
        f"{API}/hub/sport/sessions",
        json={"activity": "gym", "date": "2026-12-15", "duration_s": 2400},
    ).json()["item"]
    refused = client.delete(f"{API}/hub/sport/sessions/{created['id']}")
    assert refused.status_code == 400
    assert refused.json()["error"]["code"] == "confirmation_required"
    assert client.get(f"{API}/hub/sport/sessions/{created['id']}").status_code == 200

    removed = client.delete(f"{API}/hub/sport/sessions/{created['id']}", params={"confirm": "true"})
    assert removed.status_code == 200 and removed.json()["removed"] == 1
    again = client.delete(f"{API}/hub/sport/sessions/{created['id']}", params={"confirm": "true"})
    assert again.status_code == 404


def test_gpx_export_and_import_round_trip(client):
    gps = client.post(
        f"{API}/hub/sport/sessions",
        json={
            "activity": "run",
            "date": "2026-12-16",
            "started_at": "2026-12-16T07:00:00",
            "duration_s": 600,
            "route": build_route(2000, pace_s_per_km=300.0),
            "notes": "River path",
        },
    ).json()["item"]
    exported = client.get(f"{API}/hub/sport/sessions/{gps['id']}/gpx")
    assert exported.status_code == 200, exported.text
    assert exported.headers["content-type"].startswith("application/gpx+xml")
    assert "attachment" in exported.headers["content-disposition"]
    text = exported.text
    assert "<gpx" in text and "<trkpt" in text and "<time>" in text
    assert "River path" in text

    imported = client.post(f"{API}/hub/sport/import-gpx", json={"gpx": text, "activity": "run"})
    assert imported.status_code == 200, imported.text
    item = imported.json()["item"]
    assert item["source"] == "gpx"
    assert item["has_route"] is True
    assert math.isclose(item["distance_m"], gps["distance_m"], abs_tol=2.0)
    assert math.isclose(item["moving_s"], gps["moving_s"], abs_tol=1.0)
    assert len(item["splits"]["km"]) == 2

    manual = client.post(
        f"{API}/hub/sport/sessions",
        json={"activity": "run", "date": "2026-12-16", "distance_m": 3000, "duration_s": 900},
    ).json()["item"]
    no_route = client.get(f"{API}/hub/sport/sessions/{manual['id']}/gpx")
    assert no_route.status_code == 409
    assert no_route.json()["error"]["code"] == "no_route"


def test_gpx_import_rejects_bad_input(client):
    for body in (
        {"gpx": ""},
        {"gpx": "not xml at all"},
        {"gpx": '<?xml version="1.0"?><!DOCTYPE gpx [<!ENTITY x "y">]><gpx/>'},
        {"gpx": '<gpx><trk><trkseg><trkpt lat="1" lon="2"><time>2026-12-16T07:00:00Z</time></trkpt></trkseg></trk></gpx>'},
        {"gpx": '<gpx><trk><trkseg><trkpt lat="1" lon="2"/><trkpt lat="1.001" lon="2"/></trkseg></trk></gpx>'},
    ):
        response = client.post(f"{API}/hub/sport/import-gpx", json=body)
        assert response.status_code == 400, body
        assert response.json()["error"]["code"] == "invalid_value"


def test_splits_interpolate_inside_a_long_segment():
    from aurora_services import sport

    # One 1 km jump in 300 s must still produce ten 30 s 100 m splits.
    route = [
        {"lat": 0.0, "lng": 0.0, "t": 0},
        {"lat": 1.0 / 111.1949, "lng": 0.0, "t": 300_000},
    ]
    splits = sport.compute_splits(route, 100)
    assert len(splits) == 10
    assert all(math.isclose(entry["duration_s"], 30.0, abs_tol=0.1) for entry in splits)
