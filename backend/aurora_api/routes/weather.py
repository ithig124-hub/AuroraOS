"""Weather for the Home widget.

Two read-only endpoints. ``GET /weather`` answers the widget's question and says
plainly why it cannot when the owner has not opted in; ``GET /weather/search``
resolves a place name to coordinates, and only runs when someone types a query.
Neither one writes a setting — the widget saves its place through ``/settings``
like every other preference, so there is one validated path for configuration.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request

from .. import db
from ..deps import require_user
from ..errors import ApiError
from aurora_services import weather as weather_service

router = APIRouter(prefix="/weather", tags=["weather"])

ENABLED_KEY = "home.weather_enabled"
PLACE_KEY = "home.weather_place"
LAT_KEY = "home.weather_lat"
LON_KEY = "home.weather_lon"


def _config(settings) -> dict:
    with db.session(settings) as conn:
        return {
            "enabled": bool(db.get_setting(conn, ENABLED_KEY, False)),
            "place": str(db.get_setting(conn, PLACE_KEY, "") or ""),
            "latitude": db.get_setting(conn, LAT_KEY, None),
            "longitude": db.get_setting(conn, LON_KEY, None),
        }


@router.get("")
def read(request: Request, current: dict = Depends(require_user)) -> dict:
    config = _config(request.app.state.settings)
    if not config["enabled"]:
        return {
            "enabled": False,
            "reason": "The weather widget is off. Turn it on to fetch a forecast from Open-Meteo.",
        }
    if config["latitude"] is None or config["longitude"] is None:
        return {
            "enabled": True,
            "configured": False,
            "reason": "Choose a place before Aurora can fetch a forecast.",
        }
    try:
        reading = weather_service.reading(
            float(config["latitude"]), float(config["longitude"]), config["place"]
        )
    except weather_service.WeatherError as exc:
        # 200 with `available: false`: the widget is configured correctly, the
        # internet is not reachable. That is a state to show, not an error page.
        return {
            "enabled": True,
            "configured": True,
            "available": False,
            "error": str(exc),
            "place": config["place"],
            "source": weather_service.SOURCE,
        }
    return {"enabled": True, "configured": True, **reading}


@router.get("/search")
def search(
    request: Request,
    q: str = Query(min_length=2, max_length=80),
    current: dict = Depends(require_user),
) -> dict:
    try:
        places = weather_service.search(q)
    except weather_service.WeatherError as exc:
        raise ApiError(502, "weather_unavailable", str(exc)) from None
    return {"query": q, "places": places, "source": weather_service.SOURCE}
