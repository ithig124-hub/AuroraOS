"""Living World: derived state, or an explicit refusal to guess."""

from __future__ import annotations

from aurora_api import db

API = "/api/v1"


def _place(client, latitude: float, longitude: float, place: str = "Test place") -> None:
    settings = client.app.state.settings
    with db.session(settings) as conn:
        db.set_setting(conn, "home.weather_lat", latitude)
        db.set_setting(conn, "home.weather_lon", longitude)
        db.set_setting(conn, "home.weather_place", place)


def test_living_world_without_a_place_does_not_invent_the_sun(client):
    payload = client.get(f"{API}/living").json()

    assert payload["sun"]["available"] is False
    assert payload["sun"]["altitude_deg"] is None
    assert "no location" in payload["sun"]["reason"].lower()
    assert "not a solar reading" in payload["moment"]["basis"]

    assert payload["season"]["available"] is False
    assert payload["season"]["reason"], "a missing season must explain itself"

    assert payload["moment"]["id"] in {"night", "twilight", "golden", "day"}
    assert payload["scene"]["key"] == payload["moment"]["id"]
    assert payload["checked_at"]


def test_living_world_uses_real_solar_geometry_when_a_place_is_set(client):
    _place(client, 52.52, 13.405)

    payload = client.get(f"{API}/living").json()
    sun = payload["sun"]

    assert sun["available"] is True
    assert isinstance(sun["altitude_deg"], float)
    assert -90 <= sun["altitude_deg"] <= 90
    # Berlin in November: the noon sun stays low, and at night it is negative.
    assert sun["altitude_deg"] < 65

    assert payload["season"]["available"] is True
    assert payload["season"]["id"] in {"autumn", "winter", "spring", "summer"}
    assert payload["place"] == "Test place"


def test_living_world_season_follows_the_hemisphere(client):
    _place(client, 52.52, 13.405)
    north = client.get(f"{API}/living").json()["season"]["id"]
    _place(client, -33.87, 151.21)
    south = client.get(f"{API}/living").json()["season"]["id"]

    flipped = {"winter": "summer", "summer": "winter", "spring": "autumn", "autumn": "spring"}
    assert south == flipped[north]


def test_living_world_reports_load_from_the_board(client):
    payload = client.get(f"{API}/living").json()
    activity = payload["activity"]

    assert isinstance(activity["available"], bool)
    if activity["available"]:
        assert 0 <= activity["cpu_pct"] <= 100
        assert activity["state"] in {"quiet", "steady", "busy"}
        assert activity["label"]
    else:
        assert activity["reason"]
