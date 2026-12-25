"""Living World: the ambient layer, derived from inputs that actually exist.

Nothing here is decorative fiction. The moment of the day comes from the local
clock, and — when the owner has picked a place for the weather widget — from the
sun's real position above the horizon. The season needs a latitude, because a
month alone does not tell you whether November is late autumn or late spring.
Load comes from the board's own readings.

Where an input is missing the answer is `available: false` with the reason, and
the interface shows that instead of a guessed sky.
"""

from __future__ import annotations

import math
import time
from datetime import datetime, timezone

from aurora_api import db
from aurora_api.config import Settings

LAT_KEY = "home.weather_lat"
LON_KEY = "home.weather_lon"
PLACE_KEY = "home.weather_place"

# Refraction, the equation of time and the observer's altitude are ignored. That
# is stated in the response so nobody reads the moment as an almanac.
SOLAR_BASIS = (
    "Solar elevation from the configured place, approximated without refraction, "
    "the equation of time or observer altitude. Within a few minutes of the real "
    "horizon; not an almanac."
)

MOMENTS = {
    "night": {"label": "Night", "note": "The sun is well below the horizon."},
    "twilight": {"label": "Twilight", "note": "The sun is below the horizon but the sky is still lit."},
    "golden": {"label": "Golden hour", "note": "The sun is low: long shadows, warm light."},
    "day": {"label": "Daylight", "note": "The sun is properly up."},
}

# A tint per moment, chosen so text keeps its contrast on top of it.
SCENES = {
    "night": {"tint": "#0a1622", "glow": "#1c4a5e", "text": "light"},
    "twilight": {"tint": "#1b2036", "glow": "#6d4f8a", "text": "light"},
    "golden": {"tint": "#2d2233", "glow": "#c07a45", "text": "light"},
    "day": {"tint": "#12241f", "glow": "#4f8a6a", "text": "light"},
}

CLOCK_MOMENTS = (
    # Used only when there is no place: these are bands of the local clock, and
    # the response says so rather than pretending they are sun positions.
    (5, "night"),
    (7, "golden"),
    (10, "day"),
    (17, "golden"),
    (19, "twilight"),
    (24, "night"),
)


def _location(settings: Settings) -> tuple[float | None, float | None, str]:
    with db.session(settings) as conn:
        latitude = db.get_setting(conn, LAT_KEY, None)
        longitude = db.get_setting(conn, LON_KEY, None)
        place = str(db.get_setting(conn, PLACE_KEY, "") or "")
    try:
        lat = float(latitude) if latitude is not None else None
        lon = float(longitude) if longitude is not None else None
    except (TypeError, ValueError):
        return None, None, place
    if lat is None or lon is None or not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None, None, place
    return lat, lon, place


def _declination(day_of_year: int) -> float:
    """Axial tilt's effect on the noon sun, in degrees (Cooper's approximation)."""
    return 23.44 * math.sin(math.radians((360 / 365) * (284 + day_of_year)))


def _elevation(latitude: float, longitude: float, moment_utc: datetime) -> float:
    day = moment_utc.timetuple().tm_yday
    declination = math.radians(_declination(day))
    lat = math.radians(latitude)
    # Mean solar time from UTC and longitude; no equation-of-time correction.
    hours = moment_utc.hour + moment_utc.minute / 60 + moment_utc.second / 3600
    solar_hours = hours + longitude / 15.0
    hour_angle = math.radians(15.0 * (solar_hours - 12.0))
    sin_altitude = math.sin(lat) * math.sin(declination) + math.cos(lat) * math.cos(
        declination
    ) * math.cos(hour_angle)
    return math.degrees(math.asin(max(-1.0, min(1.0, sin_altitude))))


def _moment_from_elevation(altitude: float) -> str:
    if altitude > 6:
        return "day"
    if altitude > 0:
        return "golden"
    if altitude > -6:
        return "twilight"
    return "night"


def _moment_from_clock(hour: int) -> str:
    for boundary, moment in CLOCK_MOMENTS:
        if hour < boundary:
            return moment
    return "night"


def _season(latitude: float | None, month: int) -> dict:
    if latitude is None:
        return {
            "available": False,
            "id": None,
            "label": "Unavailable",
            "reason": (
                "Season needs a latitude: without one, November could be late "
                "autumn or late spring. Choose a place for the weather widget and "
                "Aurora can say which."
            ),
        }
    northern = latitude >= 0
    table = {
        12: ("winter", "Winter"), 1: ("winter", "Winter"), 2: ("winter", "Winter"),
        3: ("spring", "Spring"), 4: ("spring", "Spring"), 5: ("spring", "Spring"),
        6: ("summer", "Summer"), 7: ("summer", "Summer"), 8: ("summer", "Summer"),
        9: ("autumn", "Autumn"), 10: ("autumn", "Autumn"), 11: ("autumn", "Autumn"),
    }
    season_id, label = table[month]
    if not northern:
        flipped = {"winter": "summer", "spring": "autumn", "summer": "winter", "autumn": "spring"}
        season_id = flipped[season_id]
        label = season_id.capitalize()
    return {
        "available": True,
        "id": season_id,
        "label": label,
        "reason": "",
        "basis": f"Calendar season for latitude {latitude:.1f}° ({'northern' if northern else 'southern'} hemisphere).",
    }


def _activity() -> dict:
    """The board's own load, sampled here rather than invented."""
    try:
        import psutil
    except ImportError:
        return {
            "available": False,
            "state": "unknown",
            "label": "Unavailable",
            "reason": "psutil is not installed, so Aurora cannot read this board's load.",
            "cpu_pct": None,
            "load1": None,
        }

    cpu = float(psutil.cpu_percent(interval=None))
    load1 = None
    try:
        if hasattr(psutil, "getloadavg"):
            load1 = round(float(psutil.getloadavg()[0]), 2)
    except (OSError, AttributeError):
        load1 = None
    state = "quiet" if cpu < 15 else "steady" if cpu < 60 else "busy"
    labels = {"quiet": "Quiet", "steady": "Steady", "busy": "Busy"}
    return {
        "available": True,
        "state": state,
        "label": labels[state],
        "reason": "",
        "cpu_pct": round(cpu, 1),
        "load1": load1,
    }


def overview(settings: Settings) -> dict:
    now_local = datetime.now().astimezone()
    now_utc = datetime.now(timezone.utc)
    latitude, longitude, place = _location(settings)

    if latitude is not None and longitude is not None:
        altitude = round(_elevation(latitude, longitude, now_utc), 1)
        moment_id = _moment_from_elevation(altitude)
        sun = {
            "available": True,
            "reason": "",
            "altitude_deg": altitude,
            "basis": SOLAR_BASIS,
        }
        moment_basis = f"Sun at {altitude:+.1f}° above the horizon at {place or 'the configured place'}."
    else:
        moment_id = _moment_from_clock(now_local.hour)
        sun = {
            "available": False,
            "reason": (
                "No location is configured, so Aurora cannot know where the sun is. "
                "The moment below is a band of the local clock, not a solar reading."
            ),
            "altitude_deg": None,
            "basis": "",
        }
        moment_basis = (
            f"Local clock band for {now_local.strftime('%H:%M')}; no location configured, "
            "so this is not a solar reading."
        )

    activity = _activity()
    scene = dict(SCENES[moment_id])
    scene["key"] = moment_id

    return {
        "clock": {
            "local": now_local.strftime("%H:%M"),
            "utc": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "day": now_local.strftime("%Y-%m-%d"),
            "timezone": str(now_local.tzinfo or ""),
        },
        "sun": sun,
        "moment": {"id": moment_id, **MOMENTS[moment_id], "basis": moment_basis},
        "season": _season(latitude, now_local.month),
        "activity": activity,
        "scene": scene,
        "place": place,
        "sources": [
            "local clock" if latitude is None else "solar elevation from the configured place",
            "psutil" if activity["available"] else "psutil unavailable",
            "calendar" if latitude is not None else "season unavailable without a latitude",
        ],
        "checked_at": db.utcnow(),
        "note": (
            "Every field names where it came from. When an input is missing the "
            "answer is unavailable, with the reason, rather than a plausible guess."
        ),
    }
