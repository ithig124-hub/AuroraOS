"""Nature Studio: themes, wallpapers and appearance preferences."""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from .. import db
from ..deps import require_write, require_user
from ..errors import ApiError
from aurora_services import wallpapers

router = APIRouter(prefix="/nature", tags=["nature"])

# Mirrors frontend/src/lib/themes.ts. Each theme bundles a photograph, a full
# palette and its default accent; the id doubles as the wallpaper id.
PRESETS = [
    {"id": "odyssey", "name": "ODYSSEY Dark", "note": "Near-black panels with crimson, teal and gold accents"},
    {"id": "graphite", "name": "Graphite Glass", "note": "Smoked glass, white accents, a blurred photograph behind the desk"},
    {"id": "aurora", "name": "Forest Aurora", "note": "Deep forest greens and cold aurora light"},
    {"id": "midnight", "name": "Midnight Space", "note": "Deep blue night with a violet starfield"},
    {"id": "ocean", "name": "Ocean Glow", "note": "Blue hour over open water, cyan highlights"},
    {"id": "moss", "name": "Moss Green", "note": "Earthy forest floor with warm accents"},
    {"id": "violet", "name": "Cosmic Violet", "note": "Purple and pink deep space"},
    {"id": "ember", "name": "Ember Ridge", "note": "Sunset over a mountain lake, burnt orange glass"},
    {"id": "autumn", "name": "Autumn Gold", "note": "Maple red over still water, honey glass"},
    {"id": "neon", "name": "Neon Nights", "note": "Wet asphalt, magenta signs, cyan reflections"},
    {"id": "reef", "name": "Coral Reef", "note": "Turquoise water and sunlit glass"},
    {"id": "storm", "name": "Storm Coast", "note": "Slate water, sea mist, graphite panels"},
    {"id": "winter", "name": "Winter Peak", "note": "Snow, starlight and cold blue shadows"},
    {"id": "rosedusk", "name": "Rose Dusk", "note": "Pink cloud light over still water"},
    {"id": "mist", "name": "Mountain Mist", "note": "Pale grey mountains and frosted glass"},
    {"id": "dawn", "name": "Golden Dawn", "note": "Sunrise over farmland, warm cream glass"},
    {"id": "dune", "name": "Desert Dune", "note": "Rippled sand, clay glass, warm ink"},
    {"id": "canyon", "name": "Canyon Red", "note": "Terracotta rock and harsh sky"},
    {"id": "meadow", "name": "Poppy Meadow", "note": "Wildflowers in full sun, fresh green glass"},
    {"id": "lavender", "name": "Lavender Fields", "note": "Purple rows at dusk, lilac glass"},
    {"id": "leaves", "name": "Fallen Leaves", "note": "Dried maple, oatmeal glass, honeyed ink"},
    {"id": "arctic", "name": "Arctic Still", "note": "Snow-buried creek and glacier blue glass"},
    {"id": "fog", "name": "Misty Pines", "note": "Fog in a beech wood, soft grey-green glass"},
]

THEME_IDS = {preset["id"] for preset in PRESETS}

# Every page the shell can route to. The dock layout is stored, so a saved row
# must never be able to point the sidebar at a destination that does not exist.
PAGE_IDS = {
    "home", "daily", "start", "vault", "apps", "xander", "command", "ambient",
    "observatory", "storage", "backups", "automation", "notebook", "focus",
    "utilities", "nature", "settings", "projects", "tasks", "ideas", "timeline",
    "engineering", "sports", "music",
    "knowledge", "memory", "workshop", "hub", "network", "chronicle",
}
DEFAULT_DOCK = [
    "home", "daily", "start", "vault", "apps", "observatory", "storage",
    "backups", "automation", "notebook", "focus", "utilities", "nature", "settings",
]
MIN_DOCK = 3
MAX_DOCK = 18

DEFAULTS = {
    "theme": "dark",
    "look": "odyssey",
    "accent": "odyssey",
    "wallpaper": "odyssey",
    "wallpaper_custom": "",
    "glass": 78,
    "blur": 40,
    "radius": 16,
    "motion": True,
    "parallax": False,
    "font_scale": 100,
    "sidebar": "expanded",
    "density": "comfortable",
    "clock_24h": True,
    "screensaver": "off",
    "dock": DEFAULT_DOCK,
}

VALID = {
    "theme": {"dark", "light", "adaptive"},
    "look": THEME_IDS,
    "accent": {
        "odyssey", "aurora", "teal", "sky", "ice", "violet", "plum",
        "rose", "crimson", "ember", "gold", "forest", "stone", "silver",
    },
    "wallpaper": THEME_IDS | {"none", "custom"},
    "glass": None,
    "blur": None,
    "radius": None,
    "motion": None,
    "parallax": None,
    "font_scale": None,
    "sidebar": {"expanded", "compact"},
    "density": {"comfortable", "compact"},
    "clock_24h": None,
    "screensaver": {"off", "clock", "dim"},
}

# Names from earlier builds still exist in stored preferences.
LEGACY_WALLPAPERS = {"forest": "moss", "coast": "mist", "cosmos": "midnight"}


def _dock_layout(value: object) -> list[str]:
    """Validate a dock layout posted by the owner.

    Three is the floor because a dock with one icon is a broken menu, not a
    preference: every page is still reachable from the tabs, the More menu and
    the palette, so trimming is safe but emptying is not.
    """
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ApiError(400, "invalid_value", "The sidebar layout must be a list of page ids.")
    ids = list(dict.fromkeys(value))
    unknown = [item for item in ids if item not in PAGE_IDS]
    if unknown:
        raise ApiError(400, "invalid_value", f"'{unknown[0]}' is not a page in this build.")
    if not MIN_DOCK <= len(ids) <= MAX_DOCK:
        raise ApiError(
            400,
            "invalid_value",
            f"Keep between {MIN_DOCK} and {MAX_DOCK} pages in the dock.",
        )
    return ids


def _stored_dock(value: object) -> list[str]:
    """Read back a stored layout, falling back rather than emptying the rail."""
    if not isinstance(value, list):
        return list(DEFAULT_DOCK)
    ids = list(dict.fromkeys(str(item) for item in value if str(item) in PAGE_IDS))
    return ids if MIN_DOCK <= len(ids) <= MAX_DOCK else list(DEFAULT_DOCK)


class Preferences(BaseModel):
    values: dict[str, object] = Field(default_factory=dict)


def _preferences(settings) -> dict:
    with db.session(settings) as conn:
        stored = db.get_setting(conn, "nature.preferences", {}) or {}
    merged = dict(DEFAULTS)
    merged.update({k: v for k, v in stored.items() if k in DEFAULTS})
    wallpaper = LEGACY_WALLPAPERS.get(str(merged["wallpaper"]), str(merged["wallpaper"]))
    merged["wallpaper"] = wallpaper
    # Rows written before themes existed have no `look`; derive it from the
    # wallpaper they saved so upgrades keep their palette.
    if "look" not in stored or merged["look"] not in THEME_IDS:
        merged["look"] = wallpaper if wallpaper in THEME_IDS else DEFAULTS["look"]
    merged["dock"] = _stored_dock(merged.get("dock"))
    return merged


@router.get("")
def read(request: Request, current: dict = Depends(require_user)) -> dict:
    settings = request.app.state.settings
    return {
        "preferences": _preferences(settings),
        "presets": PRESETS,
        "wallpapers": wallpapers.list_wallpapers(settings),
        "storage_bytes": wallpapers.storage_usage(settings),
        "limits": {"max_bytes": wallpapers.MAX_BYTES, "types": sorted(wallpapers.ALLOWED_EXT)},
    }


@router.post("/preferences")
def update(request: Request, payload: Preferences, current: dict = Depends(require_write)) -> dict:
    settings = request.app.state.settings
    current_prefs = _preferences(settings)
    cleaned: dict[str, object] = {}
    for key, value in payload.values.items():
        if key not in DEFAULTS:
            raise ApiError(400, "unknown_preference", f"'{key}' is not an appearance preference.")
        if key == "dock":
            cleaned[key] = _dock_layout(value)
            continue
        allowed = VALID.get(key)
        if allowed is not None and value not in allowed:
            raise ApiError(400, "invalid_value", f"'{key}' does not accept that value.")
        if key == "glass" and (not isinstance(value, int) or not 0 <= value <= 100):
            raise ApiError(400, "invalid_value", "Glass opacity must be between 0 and 100.")
        if key == "blur" and (not isinstance(value, int) or not 0 <= value <= 100):
            raise ApiError(400, "invalid_value", "Blur strength must be between 0 and 100.")
        if key == "radius" and (not isinstance(value, int) or not 6 <= value <= 28):
            raise ApiError(400, "invalid_value", "Corner radius must be between 6 and 28.")
        if key == "font_scale" and (not isinstance(value, int) or not 80 <= value <= 140):
            raise ApiError(400, "invalid_value", "Font scale must be between 80 and 140.")
        if key == "wallpaper_custom" and value:
            wallpapers.resolve(settings, str(value))
        if isinstance(value, bool) or key in {"glass", "blur", "radius", "font_scale"}:
            cleaned[key] = value
        else:
            cleaned[key] = str(value)
    current_prefs.update(cleaned)
    with db.session(settings) as conn:
        db.set_setting(conn, "nature.preferences", current_prefs, current["username"])
        db.audit(conn, current["username"], "nature.preferences", ",".join(cleaned))
    return {"ok": True, "preferences": current_prefs}


@router.post("/wallpapers")
def upload(
    request: Request,
    file: UploadFile = File(...),
    name: str = Form(""),
    current: dict = Depends(require_write),
) -> dict:
    settings = request.app.state.settings
    filename = name.strip() or (file.filename or "wallpaper")
    try:
        item = wallpapers.save(settings, filename, file.file)
    except wallpapers.WallpaperError as exc:
        raise ApiError(exc.status, exc.code, exc.message) from None
    finally:
        file.file.close()
    with db.session(settings) as conn:
        db.audit(conn, current["username"], "nature.wallpaper.upload", item["name"])
    return {"ok": True, "wallpaper": item}


@router.get("/wallpapers/{name}")
def image(
    request: Request,
    name: str,
    variant: str = Query("full", pattern="^(full|thumb)$"),
    current: dict = Depends(require_user),
) -> FileResponse:
    settings = request.app.state.settings
    try:
        path = wallpapers.resolve(settings, name)
    except wallpapers.WallpaperError as exc:
        raise ApiError(exc.status, exc.code, exc.message) from None
    if variant == "thumb":
        thumb = wallpapers.thumbnail(settings, path)
        if thumb is not None:
            path = thumb
    return FileResponse(
        path,
        media_type="image/jpeg" if variant == "thumb" else None,
        headers={
            "Cache-Control": "private, max-age=86400",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.delete("/wallpapers/{name}")
def remove(request: Request, name: str, current: dict = Depends(require_write)) -> dict:
    settings = request.app.state.settings
    try:
        result = wallpapers.delete(settings, name)
    except wallpapers.WallpaperError as exc:
        raise ApiError(exc.status, exc.code, exc.message) from None
    prefs = _preferences(settings)
    if prefs.get("wallpaper_custom") == name:
        prefs["wallpaper"] = "aurora"
        prefs["wallpaper_custom"] = ""
        with db.session(settings) as conn:
            db.set_setting(conn, "nature.preferences", prefs, current["username"])
    with db.session(settings) as conn:
        db.audit(conn, current["username"], "nature.wallpaper.delete", name)
    return {"ok": True, **result}
