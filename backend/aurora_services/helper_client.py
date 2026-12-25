"""Client for the Aurora privileged helper.

The API process is unprivileged. The only way it can touch the kernel is by
sending one structured JSON request over a unix socket to aurora-helper, which
validates the peer uid, the operation allowlist and the device identity.
"""

from __future__ import annotations

import json
import os
import socket
from pathlib import Path

from aurora_api.config import Settings

DEFAULT_SOCKET = "/run/aurora/helper.sock"


def socket_path() -> Path:
    return Path(os.environ.get("AURORA_HELPER_SOCKET", DEFAULT_SOCKET))


def available() -> bool:
    path = socket_path()
    return path.exists() and os.name == "posix"


def call(settings: Settings, payload: dict, timeout: float = 20.0) -> dict:
    path = socket_path()
    if os.name != "posix":
        return {
            "ok": False,
            "error": {
                "code": "not_supported",
                "message": "The privileged helper requires Linux; this host cannot mount devices.",
            },
        }
    if not path.exists():
        return {
            "ok": False,
            "error": {
                "code": "helper_unavailable",
                "message": "The Aurora privileged helper is not running.",
            },
        }
    request = dict(payload)
    request.setdefault("protocol", 1)
    request.setdefault("data_dir", str(settings.data_dir))
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(timeout)
            sock.connect(str(path))
            sock.sendall((json.dumps(request) + "\n").encode("utf-8"))
            buffer = b""
            while b"\n" not in buffer:
                chunk = sock.recv(65536)
                if not chunk:
                    break
                buffer += chunk
                if len(buffer) > 4 * 1024 * 1024:
                    return {"ok": False, "error": {"code": "protocol_error", "message": "Helper response too large."}}
    except (OSError, socket.timeout) as exc:
        return {
            "ok": False,
            "error": {"code": "helper_unreachable", "message": f"Helper connection failed: {exc}"},
        }
    try:
        reply = json.loads(buffer.decode("utf-8").strip() or "{}")
    except json.JSONDecodeError:
        return {"ok": False, "error": {"code": "protocol_error", "message": "Helper returned unreadable output."}}
    if not isinstance(reply, dict):
        return {"ok": False, "error": {"code": "protocol_error", "message": "Helper returned an unexpected payload."}}
    return reply
