"""Chronicle auto-connect: find Chronicle on the local network by itself.

Aurora serves the Chronicle v1 API, so a phone running the Chronicle app is
the other end of the link. This module keeps a small status record for the
interface (and the phone) that answers one question: is Chronicle connected?

Two signals are used, neither of which needs an address typed in:

1. **A paired phone calling the API.** Every authenticated Chronicle request
   updates ``chronicle_devices.last_seen_at``. A device seen within
   ``ONLINE_WINDOW_SECONDS`` is connected.
2. **A Chronicle service on the LAN.** A background loop probes localhost,
   remembered peer addresses, ARP neighbours and mDNS-advertised
   ``_chronicle._tcp`` services for ``/api/chronicle/v1/health`` with a
   ``serverId`` that is not Aurora's own.

When neither is present the state says so and the loop keeps trying. Nothing
here raises into the server: a failed probe is just "not connected yet".
"""

from __future__ import annotations

import concurrent.futures
import http.client
import json
import logging
import os
import shutil
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from aurora_api import db
from aurora_api.config import Settings
from aurora_services import chronicle, chronicle_mdns

log = logging.getLogger("aurora.chronicle_link")

CHECK_INTERVAL_SECONDS = 8
ONLINE_WINDOW_SECONDS = chronicle.ONLINE_WINDOW_SECONDS
PROBE_TIMEOUT = 0.7
PROBE_PORTS = (8788, 8790, 8789, 8080)
MAX_ARP_NEIGHBOURS = 8
STATE_KEY = "chronicle.link"
PEER_KEY = "chronicle.peer"
API_PATH = "/api/chronicle/v1"


def _now_iso() -> str:
    return db.utcnow()


def _own_ips() -> list[str]:
    ips: list[str] = []
    try:
        import psutil

        for entries in psutil.net_if_addrs().values():
            for entry in entries:
                if entry.family == socket.AF_INET and not entry.address.startswith("127."):
                    if entry.address not in ips:
                        ips.append(entry.address)
    except Exception:  # noqa: BLE001 - discovery must not fail on a missing reading
        pass
    return ips


def _normalise_base(value: str) -> str:
    text = (value or "").strip().rstrip("/")
    if not text:
        return ""
    if "://" not in text:
        text = "http://" + text
    return text


def _env_peers() -> list[str]:
    raw = (os.environ.get("AURORA_CHRONICLE_PEERS") or "").strip()
    if not raw:
        return []
    return [_normalise_base(part) for part in raw.split(",") if part.strip()]


def _arp_neighbours() -> list[str]:
    """IPv4 neighbours the kernel already knows about (Linux only)."""
    hosts: list[str] = []
    try:
        lines = Path("/proc/net/arp").read_text(encoding="utf-8").splitlines()[1:]
    except (OSError, UnicodeDecodeError):
        return hosts
    for line in lines:
        parts = line.split()
        if len(parts) < 4:
            continue
        ip, flags, mac = parts[0], parts[2], parts[3]
        if flags == "0x0" or mac == "00:00:00:00:00:00" or ip.startswith("127."):
            continue
        if ip not in hosts:
            hosts.append(ip)
        if len(hosts) >= MAX_ARP_NEIGHBOURS:
            break
    return hosts


def _mdns_hosts() -> list[str]:
    """Hosts advertising ``_chronicle._tcp`` over Avahi, when it is installed."""
    binary = shutil.which("avahi-browse")
    if not binary:
        return []
    try:
        result = subprocess.run(
            [binary, "-rtp", "_chronicle._tcp"],
            capture_output=True,
            text=True,
            timeout=1.5,
            check=False,
        )
    except Exception:  # noqa: BLE001 - discovery must never raise into a request
        return []
    hosts: list[str] = []
    try:
        lines = (result.stdout or "").splitlines()
    except Exception:  # noqa: BLE001
        return []
    for line in lines:
        if not line.startswith("="):
            continue
        parts = line.split(";")
        # =;iface;protocol;name;type;domain;hostname;address;port;"txt"
        if len(parts) < 9:
            continue
        address, port = parts[7], parts[8]
        if address and port.isdigit():
            url = f"http://{address}:{int(port)}"
            if url not in hosts:
                hosts.append(url)
    return hosts


def _remembered_peer(settings: Settings) -> str:
    try:
        with db.session(settings) as conn:
            peer = db.get_setting(conn, PEER_KEY, {}) or {}
        return _normalise_base(str(peer.get("url") or ""))
    except Exception:  # noqa: BLE001
        return ""


def _candidates(settings: Settings, own_ips: list[str]) -> list[str]:
    candidates: list[str] = []
    seen: set[str] = set()

    def add(url: str) -> None:
        url = _normalise_base(url)
        if url and url not in seen:
            seen.add(url)
            candidates.append(url)

    # A Chronicle companion running on this device on another port, or a desktop
    # build on the same LAN address.
    for port in PROBE_PORTS:
        add(f"http://127.0.0.1:{port}")
        for ip in own_ips:
            add(f"http://{ip}:{port}")
    add(_remembered_peer(settings))
    for url in _env_peers():
        add(url)
    for host in _arp_neighbours():
        add(f"http://{host}:8788")
    for url in _mdns_hosts():
        add(url)
    return candidates


# LAN probes must never go through an HTTP proxy (some Pi images export one
# for the whole system), and they must never raise: a random neighbour on the
# network can answer on the port with something that is not HTTP at all.
_LAN_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _probe_health(base_url: str) -> dict | None:
    url = base_url.rstrip("/") + API_PATH + "/health"
    request = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "Aurora/ChronicleLink"})
    try:
        with _LAN_OPENER.open(request, timeout=PROBE_TIMEOUT) as response:
            if response.status != 200:
                return None
            payload = json.loads(response.read(4096).decode("utf-8", errors="replace"))
    except (OSError, ValueError, urllib.error.URLError, http.client.HTTPException, Exception):  # noqa: BLE001
        return None
    if not isinstance(payload, dict):
        return None
    if payload.get("service") != "chronicle":
        return None
    return {
        "url": base_url,
        "serverId": str(payload.get("serverId") or ""),
        "serverName": str(payload.get("serverName") or "AuroraOS"),
        "apiVersion": str(payload.get("apiVersion") or "v1"),
    }


def _message(state: dict) -> str:
    if state.get("connected") and state.get("mode") == "device":
        device = state.get("device") or {}
        label = device.get("label") or "the phone"
        return f"Chronicle is connected: {label} is on the network."
    if state.get("connected"):
        peer = state.get("peer") or {}
        return f"Chronicle is connected on the local network at {peer.get('url', 'a local address')}."
    if state.get("paired"):
        return (
            "Chronicle is paired but not connected. Open the Chronicle app on the phone. "
            "Aurora keeps looking for it on the local network."
        )
    return (
        "Chronicle is not running yet. Aurora keeps looking for it on the local network. "
        "Open Chronicle on the phone and pair with this server."
    )


def with_live_devices(settings: Settings, document: dict) -> dict:
    """Merge fresh device presence into a status document.

    The background loop stores a snapshot every few seconds; a phone that just
    called the API is connected now, not at the next loop tick.
    """
    result = dict(document)
    try:
        devices = chronicle.list_devices(settings)
    except Exception:  # noqa: BLE001 - status must still answer
        devices = list(result.get("devices") or [])
    result["devices"] = devices
    result["paired"] = bool(devices)
    online = next((item for item in devices if item.get("online")), None)
    if online is not None:
        result.update({
            "connected": True,
            "status": "connected",
            "mode": "device",
            "device": online,
        })
        result["message"] = _message(result)
    elif result.get("mode") == "device":
        result.update({
            "connected": False,
            "status": "waiting",
            "mode": None,
            "device": None,
        })
        result["message"] = _message(result)
    return result


def waiting_state(settings: Settings) -> dict:
    """A harmless state before the monitor has run its first check."""
    return {
        "connected": False,
        "status": "waiting",
        "mode": None,
        "device": None,
        "peer": None,
        "paired": False,
        "devices": [],
        "message": "Chronicle is not running yet. Aurora keeps looking for it on the local network.",
        "attempts": 0,
        "checkedAt": None,
        "lastConnectedAt": None,
        "intervalSeconds": CHECK_INTERVAL_SECONDS,
        "probes": 0,
    }


def _read_state(settings: Settings) -> dict | None:
    try:
        with db.session(settings) as conn:
            stored = db.get_setting(conn, STATE_KEY, None)
    except Exception:  # noqa: BLE001
        return None
    return stored if isinstance(stored, dict) else None


def _write_state(settings: Settings, state: dict) -> None:
    try:
        with db.session(settings) as conn:
            db.set_setting(conn, STATE_KEY, state, "system")
    except Exception as exc:  # noqa: BLE001 - a status write must not stop the loop
        log.debug("could not store Chronicle link state: %s", exc)


class ChronicleLink:
    """Background loop that keeps the Chronicle connection state current."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._lock = threading.RLock()
        self._state: dict = _read_state(settings) or waiting_state(settings)
        self._last_run = 0.0
        self._thread: threading.Thread | None = None

    # -- lifecycle ---------------------------------------------------------
    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="aurora-chronicle-link", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread and thread.is_alive():
            thread.join(timeout=1.0)

    def wake(self) -> None:
        """Ask the loop to check again soon (a phone just called)."""
        self._wake.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.refresh(force=True)
            except Exception as exc:  # noqa: BLE001 - keep trying forever
                log.warning("Chronicle discovery check failed: %s", exc)
            self._wake.wait(CHECK_INTERVAL_SECONDS)
            self._wake.clear()

    # -- state -------------------------------------------------------------
    def snapshot(self) -> dict:
        with self._lock:
            state = dict(self._state)
            state["devices"] = list(state.get("devices") or [])
        return state

    def refresh(self, force: bool = False) -> dict:
        if not force and (time.time() - self._last_run) < 2.0:
            return self.snapshot()
        acquired = self._lock.acquire(timeout=0.1) if force else self._lock.acquire(blocking=False)
        if not acquired:
            return self.snapshot()
        try:
            if not force and (time.time() - self._last_run) < 2.0:
                return self.snapshot()
            try:
                state = self._run_once_locked()
            except Exception as exc:  # noqa: BLE001 - keep the last good state, never 500
                log.warning("Chronicle discovery check failed: %s", exc)
                state = self.snapshot()
            self._last_run = time.time()
            return state
        finally:
            self._lock.release()

    def _run_once_locked(self) -> dict:
        settings = self.settings
        previous = dict(self._state)
        devices = chronicle.list_devices(settings)
        online = next((device for device in devices if device.get("online")), None)

        own_server_id = chronicle.health(settings).get("serverId")
        own_ips = _own_ips()
        probes = 0
        peer: dict | None = None
        if online is None:
            candidates = _candidates(settings, own_ips)
            probes = len(candidates)
            if candidates:
                with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
                    results = list(pool.map(_probe_health, candidates))
                for result in results:
                    if result and result.get("serverId") and result.get("serverId") != own_server_id:
                        peer = result
                        break
            if peer:
                try:
                    with db.session(settings) as conn:
                        db.set_setting(conn, PEER_KEY, {"url": peer["url"], "serverId": peer["serverId"]}, "system")
                except Exception:  # noqa: BLE001
                    pass

        connected = online is not None or peer is not None
        mode = "device" if online is not None else ("lan" if peer is not None else None)
        now = _now_iso()
        state = {
            "connected": connected,
            "status": "connected" if connected else "waiting",
            "mode": mode,
            "device": online,
            "peer": peer,
            "paired": bool(devices),
            "devices": devices,
            "attempts": int(previous.get("attempts") or 0) + 1,
            "checkedAt": now,
            "lastConnectedAt": now if connected else previous.get("lastConnectedAt"),
            "intervalSeconds": CHECK_INTERVAL_SECONDS,
            "probes": probes,
        }
        state["message"] = _message(state)
        self._state = state
        _write_state(settings, state)
        return self.snapshot()


def public_status(settings: Settings, state: dict) -> dict:
    """What the interface (and the phone) sees at GET /api/chronicle/v1/status."""
    base = waiting_state(settings)
    if isinstance(state, dict):
        base.update(state)
    state = base
    try:
        server_id, server_name = chronicle._identity(settings)  # noqa: SLF001 - same package
    except Exception:  # noqa: BLE001 - a database hiccup must not break the page
        server_id, server_name = "aurora-unknown", "AuroraOS"
    port = settings.bind_port
    scheme = "https" if settings.https else "http"
    urls: list[str] = []
    for ip in _own_ips():
        url = f"{scheme}://{ip}:{port}"
        if url not in urls:
            urls.append(url)
    if not urls:
        try:
            urls.append(f"{scheme}://127.0.0.1:{port}")
        except Exception:  # noqa: BLE001
            pass
    try:
        hostname = socket.gethostname()
    except Exception:  # noqa: BLE001
        hostname = ""
    if hostname and "." not in hostname:
        mdns = f"{scheme}://{hostname}.local:{port}"
        if mdns not in urls:
            urls.append(mdns)
    # The setup script names the Pi homecloud, and the bundled mDNS responder
    # publishes this alias too; show it so the phone can always use it.
    homecloud = f"{scheme}://homecloud.local:{port}"
    if homecloud not in urls:
        urls.append(homecloud)
    pairing_required = chronicle.pair_code_required()
    mdns_info = chronicle_mdns.advertiser_status()
    advertised_hosts = mdns_info.get("hostnames") or ([f"{hostname}.local"] if hostname else [])
    result = dict(state)
    for key in ("devices", "urls"):
        if not isinstance(result.get(key), list):
            result[key] = []
    result.update(
        {
            "service": chronicle.SERVICE_NAME,
            "apiVersion": chronicle.API_VERSION,
            "serverId": server_id,
            "serverName": server_name,
            "apiBase": API_PATH,
            "port": port,
            "urls": urls,
            "pairing": {
                "required": pairing_required,
                "hint": (
                    "Enter the pairing code set on Aurora."
                    if pairing_required
                    else "Type any invite code, for example aurora."
                ),
                "qr": {
                    "url": urls[0] if urls else f"{scheme}://{hostname}.local:{port}",
                    "invite": "" if pairing_required else "aurora",
                },
            },
            "discovery": {
                "hostnames": list(advertised_hosts),
                "services": list(mdns_info.get("services") or ["_aurora._tcp", "_chronicle._tcp"]),
                "port": port,
                "advertised": bool(mdns_info.get("running")),
                "reason": str(mdns_info.get("reason") or ""),
            },
            "checkedNow": _now_iso(),
        }
    )
    return result


def status_snapshot(app) -> dict:
    """Used by both the Chronicle status route and the top status bar.

    This only reads the state the background loop last stored. It never runs
    probes inside an HTTP request, so a slow or odd network can delay a new
    result but can never delay or fail the page.
    """
    settings = app.state.settings
    try:
        link = getattr(app.state, "chronicle_link", None)
        if link is not None:
            return link.snapshot()
        stored = _read_state(settings)
        return stored if isinstance(stored, dict) else waiting_state(settings)
    except Exception as exc:  # noqa: BLE001 - status must always answer
        log.warning("could not read Chronicle status snapshot: %s", exc)
        return waiting_state(settings)
