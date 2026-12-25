"""Weather for the Home widget: opt-in, cached, and honest about failure.

Aurora is local-first, so nothing in this module runs unless the owner switches
the weather widget on and picks a place. When they do, the forecast comes from
Open-Meteo — no account, no key, no tracking — and the reading is cached for ten
minutes so refreshing the dashboard is not a new outbound request.

Failures are values, not exceptions the caller has to guess at: the route turns
a ``WeatherError`` into a sentence the widget can show. A widget that silently
disappears looks like a bug, and "unavailable" is the truthful state when the
board has no route to the internet.
"""

from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
SOURCE = "Open-Meteo"
TIMEOUT = 8.0
CACHE_SECONDS = 600.0
USER_AGENT = "Aurora/0.1 (local home server; Home weather widget)"

# WMO interpretation codes, in the words a person would use. Unknown codes are
# reported as unavailable rather than mapped to a guess.
CONDITIONS = {
    0: "Clear sky",
    1: "Mainly clear",
    2: "Partly cloudy",
    3: "Overcast",
    45: "Fog",
    48: "Freezing fog",
    51: "Light drizzle",
    53: "Drizzle",
    55: "Heavy drizzle",
    56: "Freezing drizzle",
    57: "Freezing drizzle",
    61: "Light rain",
    63: "Rain",
    65: "Heavy rain",
    66: "Freezing rain",
    67: "Freezing rain",
    71: "Light snow",
    73: "Snow",
    75: "Heavy snow",
    77: "Snow grains",
    80: "Light showers",
    81: "Showers",
    82: "Heavy showers",
    85: "Snow showers",
    86: "Heavy snow showers",
    95: "Thunderstorm",
    96: "Thunderstorm with hail",
    99: "Thunderstorm with hail",
}

_cache: dict[str, tuple[float, dict]] = {}
_lock = threading.Lock()


class WeatherError(RuntimeError):
    """An unreachable service, or an answer Aurora refuses to invent around."""


def clear_cache() -> None:
    """Drop every cached reading. Used by tests and by a place change."""
    with _lock:
        _cache.clear()


def _get(url: str, params: dict) -> dict:
    query = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
    request = urllib.request.Request(
        f"{url}?{query}",
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise WeatherError(f"Open-Meteo refused the request (HTTP {exc.code}).") from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise WeatherError(f"Open-Meteo could not be reached: {exc}") from None
    except ValueError:
        raise WeatherError("Open-Meteo returned something that was not JSON.") from None
    if not isinstance(payload, dict):
        raise WeatherError("Open-Meteo returned an unexpected document.")
    return payload


def _number(value) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _label(code: float | None) -> str:
    if code is None:
        return "Unavailable"
    return CONDITIONS.get(int(round(code)), "Unavailable")


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def search(place: str, count: int = 6) -> list[dict]:
    """Resolve a place name to coordinates, so nobody has to type decimals."""
    text = (place or "").strip()
    if len(text) < 2:
        raise WeatherError("Type at least two characters of a place name.")
    payload = _get(
        GEOCODE_URL,
        {"name": text, "count": count, "language": "en", "format": "json"},
    )
    results = payload.get("results") or []
    places: list[dict] = []
    for item in results[:count]:
        if not isinstance(item, dict):
            continue
        latitude, longitude = _number(item.get("latitude")), _number(item.get("longitude"))
        if latitude is None or longitude is None:
            continue
        places.append(
            {
                "name": str(item.get("name") or ""),
                "admin1": str(item.get("admin1") or ""),
                "country": str(item.get("country") or ""),
                "latitude": latitude,
                "longitude": longitude,
                "timezone": str(item.get("timezone") or ""),
            }
        )
    if not places:
        raise WeatherError(f"No place matching '{text}' was found.")
    return places


def reading(latitude: float, longitude: float, place: str = "") -> dict:
    """Current conditions and three daily highs/lows for one point."""
    lat, lon = float(latitude), float(longitude)
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise WeatherError("Those coordinates are outside the map.")
    key = f"{lat:.3f},{lon:.3f}"
    now = time.monotonic()
    with _lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < CACHE_SECONDS:
            cached = dict(hit[1])
            cached["cached"] = True
            return cached

    payload = _get(
        FORECAST_URL,
        {
            "latitude": f"{lat:.4f}",
            "longitude": f"{lon:.4f}",
            "current": (
                "temperature_2m,apparent_temperature,relative_humidity_2m,"
                "weather_code,wind_speed_10m,is_day"
            ),
            "daily": "weather_code,temperature_2m_max,temperature_2m_min",
            "timezone": "auto",
            "forecast_days": 3,
        },
    )
    current = payload.get("current") or {}
    daily = payload.get("daily") or {}
    code = _number(current.get("weather_code"))

    dates = daily.get("time") or []
    codes = daily.get("weather_code") or []
    highs = daily.get("temperature_2m_max") or []
    lows = daily.get("temperature_2m_min") or []
    days: list[dict] = []
    for index, date in enumerate(dates[:3]):
        day_code = _number(codes[index]) if index < len(codes) else None
        days.append(
            {
                "date": str(date),
                "code": int(round(day_code)) if day_code is not None else None,
                "label": _label(day_code),
                "high_c": _number(highs[index]) if index < len(highs) else None,
                "low_c": _number(lows[index]) if index < len(lows) else None,
            }
        )

    result = {
        "available": True,
        "place": place,
        "latitude": lat,
        "longitude": lon,
        "temperature_c": _number(current.get("temperature_2m")),
        "apparent_c": _number(current.get("apparent_temperature")),
        "humidity": _number(current.get("relative_humidity_2m")),
        "wind_kmh": _number(current.get("wind_speed_10m")),
        "code": int(round(code)) if code is not None else None,
        "label": _label(code),
        "is_day": bool(current.get("is_day", 1)),
        "high_c": days[0]["high_c"] if days else None,
        "low_c": days[0]["low_c"] if days else None,
        "days": days,
        "timezone": str(payload.get("timezone") or ""),
        "source": SOURCE,
        "fetched_at": _utcnow(),
        "cached": False,
    }
    with _lock:
        _cache[key] = (time.monotonic(), result)
    return dict(result)
