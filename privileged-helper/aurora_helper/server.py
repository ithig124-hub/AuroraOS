"""Unix socket server for the Aurora privileged helper.

Only one local peer may talk to it: the uid that owns Aurora's data directory
(usually the dedicated `aurora` service user). Root is accepted for diagnostics.
Requests are newline-delimited JSON and are handled one at a time; the helper
never forks a shell.
"""

from __future__ import annotations

import json
import os
import socket
import struct
import sys
import threading
from pathlib import Path

from . import policy

MAX_REQUEST = 64 * 1024
SOCKET_PATH = Path(os.environ.get("AURORA_HELPER_SOCKET", "/run/aurora/helper.sock"))
_META: dict | None = None


def log(message: str) -> None:
    print(f"aurora-helper: {message}", file=sys.stderr, flush=True)


def _allowed_uid(data_dir: Path) -> int | None:
    """The uid permitted to issue requests: owner of the data directory."""
    override = os.environ.get("AURORA_HELPER_UID")
    if override:
        try:
            return int(override)
        except ValueError:
            return None
    try:
        return data_dir.stat().st_uid
    except OSError:
        return None


def _peer_uid(sock: socket.socket) -> int | None:
    if not hasattr(socket, "SO_PEERCRED"):  # pragma: no cover - non Linux
        return None
    try:
        creds = sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
        _pid, uid, _gid = struct.unpack("3i", creds)
        return uid
    except OSError:
        return None


def _context(request: dict) -> policy.Context:
    data_dir = Path(str(request.get("data_dir") or "/var/lib/aurora")).resolve()
    mount_root = Path(os.environ.get("AURORA_MOUNT_ROOT") or (data_dir / "mnt")).resolve()
    db_path = Path(os.environ.get("AURORA_DB") or (data_dir / "aurora.db"))
    return policy.Context(
        data_dir=data_dir,
        mount_root=mount_root,
        db_path=db_path,
        dry_run=os.environ.get("AURORA_HELPER_DRY_RUN") == "1",
    )


def handle_connection(conn: socket.socket, address: str) -> None:
    conn.settimeout(30)
    buffer = b""
    try:
        while len(buffer) < MAX_REQUEST:
            chunk = conn.recv(4096)
            if not chunk:
                break
            buffer += chunk
            if b"\n" in buffer:
                break
        line = buffer.split(b"\n", 1)[0].strip()
        if not line:
            return
        try:
            request = json.loads(line.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            _send(conn, {"ok": False, "error": {"code": "invalid_json", "message": "Malformed request."}})
            return

        context = _context(request if isinstance(request, dict) else {})
        allowed = _allowed_uid(context.data_dir)
        peer_uid = _peer_uid(conn)
        if peer_uid is None or (peer_uid != 0 and peer_uid != allowed):
            log(f"rejected request from uid {peer_uid}")
            _send(conn, {"ok": False, "error": {"code": "unauthorised", "message": "Caller is not permitted."}})
            return

        try:
            result = policy.handle(context, request, peer=str(peer_uid))
            _send(conn, {"ok": True, "result": result})
        except policy.HelperError as exc:
            policy.audit(context, str(request.get("action")), "denied", exc.message, peer=str(peer_uid))
            _send(conn, {"ok": False, "error": exc.as_dict()})
        except Exception as exc:  # never leak a traceback to the client
            log(f"operation failed: {exc!r}")
            _send(conn, {"ok": False, "error": {"code": "internal", "message": "Helper operation failed."}})
    finally:
        try:
            conn.close()
        except OSError:
            pass


def _helper_meta() -> dict:
    """Version and mount namespace, attached to every reply for diagnostics."""
    global _META
    if _META is None:
        try:
            from . import __version__
        except Exception:  # noqa: BLE001
            __version__ = "unknown"
        namespace = "unknown"
        try:
            if os.name == "posix":
                namespace = "private" if policy.mount_namespace_private() else "host"
        except Exception:  # noqa: BLE001
            pass
        _META = {"version": __version__, "protocol": policy.PROTOCOL, "mountNamespace": namespace}
    return dict(_META)


def _send(conn: socket.socket, payload: dict) -> None:
    try:
        payload.setdefault("helper", _helper_meta())
        conn.sendall((json.dumps(payload) + "\n").encode("utf-8"))
    except OSError:
        pass


def serve(socket_path: Path = SOCKET_PATH) -> None:
    if os.name != "posix":
        raise SystemExit("aurora-helper requires Linux.")
    socket_path.parent.mkdir(parents=True, exist_ok=True)
    if socket_path.exists():
        socket_path.unlink()
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(socket_path))
    try:
        os.chmod(socket_path, 0o660)
        group = os.environ.get("AURORA_GROUP", "aurora")
        try:
            import grp

            gid = grp.getgrnam(group).gr_gid
            os.chown(socket_path, 0, gid)
        except (KeyError, PermissionError):
            pass
    except OSError:
        pass
    server.listen(8)
    log(f"listening on {socket_path}")
    try:
        while True:
            conn, _ = server.accept()
            thread = threading.Thread(target=handle_connection, args=(conn, "local"), daemon=True)
            thread.start()
    finally:
        server.close()
        try:
            socket_path.unlink()
        except OSError:
            pass
