"""Application status for the interface."""

from __future__ import annotations

import shutil
import socket
import subprocess
import time

from fastapi import APIRouter, Request

from .. import db
from ..config import APP_NAME, APP_VERSION
from aurora_services import chronicle_link

router = APIRouter(prefix="/status", tags=["status"])

LOCAL_USER = {"username": "local", "display_name": "", "role": "admin"}


def _identity(settings) -> tuple[str, str]:
    """The site name and owner name chosen in Settings, if any.

    There are no accounts in this build, so the only identity is the name the
    owner typed on this device. Empty stays empty: the interface then shows its
    neutral fallback instead of inventing a "local user".
    """
    try:
        with db.session(settings) as conn:
            site = str(db.get_setting(conn, "general.site_name", "Aurora") or "Aurora").strip()
            owner = str(db.get_setting(conn, "general.owner_name", "") or "").strip()
    except Exception:  # noqa: BLE001 - status must not fail on a fresh database
        return "Aurora", ""
    return site or "Aurora", owner


def _wifi_state() -> dict:
    """Best honest reading of the LAN link, from psutil only."""
    state = {
        "connected": False,
        "kind": "offline",
        "interface": None,
        "address": None,
        "ssid": None,
        "label": "Offline",
    }
    try:
        import psutil

        stats = psutil.net_if_stats()
        addrs = psutil.net_if_addrs()
    except Exception:  # noqa: BLE001 - a missing reading is reported as offline
        return state
    candidates: list[tuple[int, str, str]] = []
    for name, info in stats.items():
        if name == "lo" or not info.isup:
            continue
        v4 = next(
            (
                entry.address
                for entry in addrs.get(name, [])
                if entry.family == socket.AF_INET and not entry.address.startswith("127.")
            ),
            None,
        )
        if not v4:
            continue
        if name.startswith(("wl", "wifi")):
            priority = 0
        elif name.startswith(("eth", "en")):
            priority = 1
        else:
            priority = 2
        candidates.append((priority, name, v4))
    if not candidates:
        return state
    _, name, address = sorted(candidates)[0]
    kind = "wifi" if name.startswith(("wl", "wifi")) else ("ethernet" if name.startswith(("eth", "en")) else "network")
    ssid = None
    if kind == "wifi":
        iwgetid = shutil.which("iwgetid")
        if iwgetid:
            try:
                result = subprocess.run(
                    [iwgetid, "-r", name], capture_output=True, text=True, timeout=1, check=False
                )
                ssid = (result.stdout or "").strip() or None
            except (OSError, subprocess.SubprocessError):
                ssid = None
    if kind == "wifi":
        label = ssid or "Wi-Fi"
    elif kind == "ethernet":
        label = "Ethernet"
    else:
        label = name
    return {
        "connected": True,
        "kind": kind,
        "interface": name,
        "address": address,
        "ssid": ssid,
        "label": label,
    }


def _battery_state() -> dict:
    """A UPS or laptop battery when the OS reports one; a Pi reports AC power."""
    try:
        import psutil

        battery = psutil.sensors_battery()
    except Exception:  # noqa: BLE001
        battery = None
    if battery is None:
        return {"present": False, "percent": None, "charging": True, "label": "AC power"}
    percent = int(round(float(battery.percent)))
    charging = bool(battery.power_plugged)
    return {"present": True, "percent": percent, "charging": charging, "label": f"{percent}%"}


@router.get("/bar")
def status_bar(request: Request) -> dict:
    """One small poll for the top bar: time, Wi-Fi, battery and Chronicle."""
    app = request.app
    try:
        link_state = chronicle_link.status_snapshot(app)
    except Exception:  # noqa: BLE001 - the bar must still answer with the clock and Wi-Fi
        link_state = {}
    if not isinstance(link_state, dict):
        link_state = {}
    device = link_state.get("device") if isinstance(link_state.get("device"), dict) else {}
    chronicle = {
        "connected": bool(link_state.get("connected")),
        "status": link_state.get("status") or "waiting",
        "mode": link_state.get("mode"),
        "message": link_state.get("message") or "Chronicle is not running yet.",
        "label": device.get("label") if device else None,
        "paired": bool(link_state.get("paired")),
        "attempts": link_state.get("attempts", 0) if isinstance(link_state.get("attempts", 0), int) else 0,
        "checkedAt": link_state.get("checkedAt"),
    }
    return {
        "time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "epoch": int(time.time()),
        "timezone": time.strftime("%Z") or "local",
        "hostname": socket.gethostname(),
        "wifi": _wifi_state(),
        "battery": _battery_state(),
        "chronicle": chronicle,
    }


@router.get("")
def status(request: Request) -> dict:
    settings = request.app.state.settings
    site_name, owner = _identity(settings)
    return {
        "app": {"name": APP_NAME, "version": APP_VERSION, "site_name": site_name},
        "user": {**LOCAL_USER, "display_name": owner},
        "guest": {"demo_mode": settings.demo_mode},
        "access": {
            "login": False,
            "https": settings.https,
            "bind": f"{settings.bind_host}:{settings.bind_port}",
        },
    }
