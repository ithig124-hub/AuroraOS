"""Home services: the things this house runs, and whether they answer.

Aurora does not assume a NAS exists, does not scan the LAN for one and does not
show a green dot it has not earned. The owner declares what runs here — Samba on
the file server, SSH on the box in the cupboard, the media server, Home
Assistant — and this module opens a TCP connection to each declared port when
asked. Up means a connection was accepted; down carries the operating system's
own reason. Nothing is cached and nothing is invented.
"""

from __future__ import annotations

import re
import socket
import time
from typing import Any

from aurora_api import db
from aurora_api.config import Settings

from . import records

# Hostnames, IPv4 addresses and IPv6 addresses in the forms a person types.
HOST_PATTERN = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9.:_-]{0,198}[A-Za-z0-9])?$")
PROBE_TIMEOUT = 0.8

SERVICES = records.Spec(
    key="services.entry",
    table="home_services",
    label="Service",
    order="name COLLATE NOCASE ASC",
    fields=(
        records.Field("name", "Service", required=True, max_length=80),
        records.Field("host", "Host", required=True, max_length=200),
        records.Field("port", "Port", kind="int", minimum=1, maximum=65535),
        records.Field("note", "Note", max_length=200),
    ),
)


def _check_host(settings: Settings, values: dict) -> None:
    host = str(values.get("host") or "")
    if not HOST_PATTERN.match(host):
        raise records.RecordError(
            "invalid_value",
            "Host must be a name or address such as nas.local or 192.168.1.10.",
        )


SERVICES = records.Spec(
    key=SERVICES.key,
    table=SERVICES.table,
    label=SERVICES.label,
    order=SERVICES.order,
    fields=SERVICES.fields,
    validate=_check_host,
)


def probe(host: str, port: int, *, timeout: float = PROBE_TIMEOUT) -> dict[str, Any]:
    """Open one TCP connection. No ping, no banner, no guessing."""
    started = time.perf_counter()
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return {
                "status": "up",
                "latency_ms": round((time.perf_counter() - started) * 1000, 1),
                "reason": "",
            }
    except TimeoutError:
        return {
            "status": "down",
            "latency_ms": None,
            "reason": f"No answer within {timeout:.1f} s.",
        }
    except OSError as exc:
        return {
            "status": "down",
            "latency_ms": None,
            "reason": exc.strerror or str(exc) or "The connection was refused.",
        }


def overview(settings: Settings) -> dict:
    listing = records.list_records(settings, SERVICES, limit=100)
    items = []
    for row in listing["items"]:
        result = probe(row["host"], row["port"])
        items.append({**row, **result})
    up = sum(1 for item in items if item["status"] == "up")
    return {
        "items": items,
        "count": len(items),
        "up": up,
        "down": len(items) - up,
        "checked_at": db.utcnow(),
        "timeout_seconds": PROBE_TIMEOUT,
        "note": (
            "Each entry is one TCP connection opened just now. Up means the port "
            "accepted it; it does not mean the service behind it is healthy. "
            "Nothing here is scanned or guessed."
        ),
    }
