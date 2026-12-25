"""The Home widget board and the opt-in weather widget.

No test here reaches the internet: Open-Meteo is replaced with a recorded
answer, and what is checked is Aurora's behaviour — that weather stays off
until the owner turns it on, that a place is validated like any other setting,
that the same place is fetched once per cache window, and that an unreachable
service becomes "unavailable" instead of a broken page.
"""

from __future__ import annotations

import pytest

from aurora_services import weather


@pytest.fixture(autouse=True)
def _clear_weather_cache():
    weather.clear_cache()
    yield
    weather.clear_cache()


def _enable(client, place="Berlin", lat=52.52, lon=13.41):
    response = client.patch(
        "/api/v1/settings",
        json={
            "values": {
                "home.weather_enabled": True,
                "home.weather_place": place,
                "home.weather_lat": lat,
                "home.weather_lon": lon,
            }
        },
    )
    assert response.status_code == 200, response.text
    return response.json()["values"]


def test_weather_is_off_and_says_so(client):
    body = client.get("/api/v1/weather").json()
    assert body["enabled"] is False
    assert "off" in body["reason"].lower()


def test_widget_board_validates_its_choices(client):
    saved = client.patch("/api/v1/settings", json={"values": {"home.widgets": ["weather", "clock"]}})
    assert saved.status_code == 200
    assert saved.json()["values"]["home.widgets"] == ["weather", "clock"]

    unknown = client.patch("/api/v1/settings", json={"values": {"home.widgets": ["shell"]}})
    assert unknown.status_code == 400

    twice = client.patch("/api/v1/settings", json={"values": {"home.widgets": ["clock", "clock"]}})
    assert twice.status_code == 400


def test_enabled_without_a_place_asks_for_one(client):
    client.patch("/api/v1/settings", json={"values": {"home.weather_enabled": True}})
    body = client.get("/api/v1/weather").json()
    assert body["enabled"] is True
    assert body["configured"] is False
    assert "place" in body["reason"].lower()


def test_a_reading_is_fetched_once_and_then_cached(client, monkeypatch):
    _enable(client)
    calls: list[dict] = []

    def fake_get(url, params):
        calls.append({"url": url, **params})
        return {
            "timezone": "Europe/Berlin",
            "current": {
                "temperature_2m": 12.4,
                "apparent_temperature": 11.0,
                "relative_humidity_2m": 78,
                "weather_code": 61,
                "wind_speed_10m": 9.5,
                "is_day": 1,
            },
            "daily": {
                "time": ["2026-11-06", "2026-11-07"],
                "weather_code": [61, 3],
                "temperature_2m_max": [13.0, 10.2],
                "temperature_2m_min": [7.1, 5.4],
            },
        }

    monkeypatch.setattr(weather, "_get", fake_get)

    first = client.get("/api/v1/weather").json()
    second = client.get("/api/v1/weather").json()

    assert first["temperature_c"] == 12.4
    assert first["label"] == "Light rain"
    assert first["high_c"] == 13.0
    assert [day["date"] for day in first["days"]] == ["2026-11-06", "2026-11-07"]
    assert first["cached"] is False
    assert second["cached"] is True
    # The widget polls; the service must not turn that into one request each.
    assert len(calls) == 1
    assert calls[0]["url"] == weather.FORECAST_URL
    assert calls[0]["latitude"] == "52.5200"


def test_an_unreachable_service_is_a_state_not_a_crash(client, monkeypatch):
    _enable(client)

    def boom(url, params):
        raise weather.WeatherError("Open-Meteo could not be reached: no route to host")

    monkeypatch.setattr(weather, "_get", boom)
    response = client.get("/api/v1/weather")
    assert response.status_code == 200
    body = response.json()
    assert body["available"] is False
    assert "no route to host" in body["error"]
    assert body["place"] == "Berlin"


def test_place_search_reports_what_it_found(client, monkeypatch):
    def fake_get(url, params):
        assert url == weather.GEOCODE_URL
        assert params["name"] == "Berl"
        return {
            "results": [
                {
                    "name": "Berlin",
                    "admin1": "Berlin",
                    "country": "Germany",
                    "latitude": 52.52437,
                    "longitude": 13.41053,
                    "timezone": "Europe/Berlin",
                }
            ]
        }

    monkeypatch.setattr(weather, "_get", fake_get)
    body = client.get("/api/v1/weather/search", params={"q": "Berl"}).json()
    assert body["places"][0]["name"] == "Berlin"
    assert body["places"][0]["country"] == "Germany"


def test_place_search_failure_is_a_502(client, monkeypatch):
    def boom(url, params):
        raise weather.WeatherError("Open-Meteo refused the request (HTTP 503).")

    monkeypatch.setattr(weather, "_get", boom)
    response = client.get("/api/v1/weather/search", params={"q": "Berlin"})
    assert response.status_code == 502
    assert response.json()["error"]["code"] == "weather_unavailable"
