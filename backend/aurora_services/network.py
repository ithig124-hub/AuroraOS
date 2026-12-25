"""Network Centre: who is on the network, from the neighbour table only.

There is no scanning, no name resolution and no vendor guessing. A device whose
MAC could not be resolved is labelled unknown — the honest answer — rather than
given a friendly name that would be fiction. On a system without the Linux
neighbour table the page says so instead of showing an empty room as if the
network were empty.
"""

from __future__ import annotations

from pathlib import Path

from aurora_api import db
from aurora_api.config import Settings

ARP = Path("/proc/net/arp")


def overview(settings: Settings) -> dict:
    if not settings.is_linux or not ARP.exists():
        return {
            "available": False,
            "reason": (
                "This system does not expose the Linux neighbour table "
                "(/proc/net/arp), so connected devices cannot be listed here. "
                "Aurora will not invent them."
            ),
            "devices": [],
            "count": 0,
            "checked_at": db.utcnow(),
        }

    try:
        lines = ARP.read_text(encoding="utf-8").splitlines()[1:]
    except OSError as exc:
        return {
            "available": False,
            "reason": f"The neighbour table could not be read: {exc.strerror or exc}.",
            "devices": [],
            "count": 0,
            "checked_at": db.utcnow(),
        }

    devices: list[dict] = []
    for line in lines:
        parts = line.split()
        if len(parts) < 6:
            continue
        address, flags, mac, interface = parts[0], parts[2], parts[3], parts[5]
        unresolved = mac == "00:00:00:00:00:00"
        devices.append(
            {
                "ip": address,
                "mac": "" if unresolved else mac,
                "interface": interface,
                "state": "unknown" if unresolved else ("stale" if flags == "0x0" else "reachable"),
                "label": "" if not unresolved else "Unknown device",
            }
        )

    return {
        "available": True,
        "reason": "",
        "devices": devices,
        "count": len(devices),
        "checked_at": db.utcnow(),
        "note": (
            "Read from the kernel neighbour table. Devices that have not spoken "
            "recently may be missing, and unresolved addresses are labelled "
            "unknown rather than named."
        ),
    }
