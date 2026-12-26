"""Chronicle v1: the Android companion's archive, verified on the server.

The phone uploads in chunks to a temporary part file. Nothing is accepted as a
backup until commit re-reads the whole file, hashes it, and the SHA-256 matches
the digest the phone declared. Only then does an item appear in the archive and
only then is ``verified`` true.

Files live under ``<data_dir>/chronicle/files/<item_id>``; the phone never sends
a path. Trash is a soft flag, and emptying the trash deletes Aurora's own copy
only. Phone originals are never touched by this server.
"""

from __future__ import annotations

import calendar
import hashlib
import json
import logging
import os
import re
import secrets
import shutil
import socket
import threading
import time
import uuid
from pathlib import Path

from aurora_api import db
from aurora_api.config import Settings

from . import files as vault_files
from . import remote_access

API_VERSION = "v1"
SERVICE_NAME = "chronicle"
# Uploads live in a folder named Chronicle at the top of the chosen drive.
DRIVE_FOLDER = "Chronicle"
CHUNK_LIMIT_BYTES = 4 * 1024 * 1024
UPLOAD_TTL_SECONDS = 24 * 3600
# A paired phone counts as connected while it called the API within this window.
ONLINE_WINDOW_SECONDS = 90
# Same-Wi-Fi pairing: a request lives this long, and a declined phone is not
# asked again for a short while.
PAIR_REQUEST_TTL_SECONDS = 600
PAIR_DECLINE_COOLDOWN_SECONDS = 45
MAX_NAME = 255
MAX_TAGS = 32
MAX_TAG_LENGTH = 64
MAX_QUERY = 120
THUMB_SIZE = (480, 480)
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
NAME_RE = re.compile(r"^[^/\\\x00]{1,255}$")
FILTERS = {"", "image", "video", "folder", "file"}

log = logging.getLogger("aurora.chronicle")


def pair_code_required() -> bool:
    """True when the owner set an invite code in the server environment."""
    return bool((os.environ.get("AURORA_CHRONICLE_PAIR_CODE") or "").strip())


def _lan_ipv4() -> list[str]:
    """IPv4 addresses on the home LAN (no loopback, no link-local)."""
    from aurora_services import netinfo

    return netinfo.own_ipv4()


def public_urls(settings: Settings) -> tuple[list[str], list[str]]:
    """Stable LAN addresses the phone can use, raw IP first then .local names."""
    scheme = "https" if settings.https else "http"
    port = settings.bind_port
    urls: list[str] = []
    for ip in _lan_ipv4():
        url = f"{scheme}://{ip}:{port}"
        if url not in urls:
            urls.append(url)
    if not urls:
        urls.append(f"{scheme}://127.0.0.1:{port}")
    hostnames: list[str] = []
    try:
        host = (socket.gethostname() or "").split(".")[0].strip().lower()
    except Exception:  # noqa: BLE001
        host = ""
    if host:
        hostnames.append(f"{host}.local")
    if "homecloud.local" not in hostnames:
        hostnames.append("homecloud.local")
    for name in hostnames:
        url = f"{scheme}://{name}:{port}"
        if url not in urls:
            urls.append(url)
    return urls, hostnames


class ChronicleError(RuntimeError):
    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def _now_ms() -> int:
    return int(time.time() * 1000)


def _base_dir(settings: Settings) -> Path:
    return settings.data_dir / "chronicle"


def _files_dir(settings: Settings) -> Path:
    return _base_dir(settings) / "files"


def _uploads_dir(settings: Settings) -> Path:
    return _base_dir(settings) / "uploads"


def _thumbs_dir(settings: Settings) -> Path:
    return _base_dir(settings) / "thumbs"


def ensure_dirs(settings: Settings) -> None:
    for path in (_base_dir(settings), _files_dir(settings), _uploads_dir(settings), _thumbs_dir(settings)):
        path.mkdir(parents=True, exist_ok=True)


def _audit(settings: Settings, actor: str, action: str, target: str, detail: str = "") -> None:
    with db.session(settings) as conn:
        db.audit(conn, actor, action, target[:300], "ok", detail[:300])


# ---------- Identity ----------

def _identity(settings: Settings) -> tuple[str, str]:
    with db.session(settings) as conn:
        server_id = db.get_setting(conn, "chronicle.server_id", "")
        if not server_id:
            server_id = "aurora-" + uuid.uuid4().hex[:12]
            db.set_setting(conn, "chronicle.server_id", server_id)
        server_name = db.get_setting(conn, "chronicle.server_name", "AuroraOS")
    return str(server_id), str(server_name or "AuroraOS")


def health(settings: Settings) -> dict:
    server_id, server_name = _identity(settings)
    urls, hostnames = public_urls(settings)
    code_required = pair_code_required()
    return {
        "status": "ok",
        "service": SERVICE_NAME,
        "apiVersion": API_VERSION,
        "serverId": server_id,
        "serverName": server_name,
        # Stable discovery block: the app can read these without a token and
        # without mDNS, so a phone on the LAN can always find the raw IP and
        # the homecloud.local name.
        "apiBase": "/api/chronicle/v1",
        "port": settings.bind_port,
        "urls": urls,
        "hostnames": hostnames,
        "remote": remote_access.public(settings),
        "pairing": {
            "required": code_required,
            "mode": "code" if code_required else "lan",
            "inviteHint": (
                "Enter the pairing code set on Aurora."
                if code_required
                else "Type any invite code, for example aurora."
            ),
        },
    }


def _connected_drives(settings: Settings) -> list:
    """Connected drives that may receive uploads, preferred drive first."""
    try:
        return vault_files.drive_roots(settings)
    except Exception:  # noqa: BLE001 - discovery trouble reads as "no drive right now"
        return []


def _drive_public(root) -> dict:
    total = free = None
    try:
        usage = shutil.disk_usage(root.path)
        total, free = usage.total, usage.free
    except OSError:
        pass
    access = root.access or {}
    return {
        "id": root.id,
        "label": root.name,
        "preferred": bool(root.preferred),
        "readOnly": bool(root.read_only),
        "writable": not root.read_only and access.get("write") is not False,
        "totalBytes": total,
        "freeBytes": free,
    }


def list_drives(settings: Settings) -> dict:
    """Connected drives the phone can upload to, preferred drive first."""
    drives = [_drive_public(root) for root in _connected_drives(settings)]
    preferred = next((item["id"] for item in drives if item["preferred"]), drives[0]["id"] if drives else None)
    return {
        "drives": drives,
        "preferred": preferred,
        "configuredNames": vault_files.preferred_drive_names(settings),
    }


def _pick_drive(settings: Settings, drive_id: str | None):
    """The drive an upload goes to: the chosen one, or the preferred drive."""
    drives = _connected_drives(settings)
    wanted = (drive_id or "").strip()
    if wanted:
        for root in drives:
            if root.id == wanted or root.id == f"vol:{wanted}":
                return root
        raise ChronicleError(
            "drive_not_connected",
            "That drive is not connected to Aurora. Plug it in or choose another connected drive.",
            409,
        )
    if drives:
        return drives[0]
    raise ChronicleError(
        "no_drive",
        "No drive is connected to Aurora. Plug in a drive (for example CHILLDRIVE) and try again.",
        409,
    )


def _resolve_drive(settings: Settings, drive_id: str, label: str = ""):
    for root in _connected_drives(settings):
        if root.id == drive_id:
            return root
    raise ChronicleError(
        "drive_disconnected",
        f"{label or 'The drive'} is not connected to Aurora. Plug it back in, then try again.",
        409,
    )


def _require_writable(root) -> None:
    access = root.access or {}
    if root.read_only or access.get("write") is False:
        reason = access.get("reason") or ""
        raise ChronicleError(
            "drive_read_only",
            f"Aurora cannot write to {root.name}. {reason}".strip(),
            403,
        )


def _inside_root(root, path: Path) -> bool:
    try:
        return str(path.resolve()).startswith(str(root.path.resolve()) + os.sep)
    except OSError:
        return False


def capabilities(settings: Settings) -> dict:
    server_id, server_name = _identity(settings)
    ensure_dirs(settings)
    drives = _connected_drives(settings)
    # Report the space of the drive uploads land on; the data folder is only
    # the fallback while no drive is connected.
    target = drives[0].path if drives else settings.data_dir
    try:
        usage = shutil.disk_usage(target)
        quota, used, free = usage.total, usage.used, usage.free
    except OSError:
        quota = used = free = None
    return {
        "apiVersion": API_VERSION,
        "serverId": server_id,
        "serverName": server_name,
        "features": ["upload", "chunks", "verify", "thumbnails", "folders", "albums", "tags", "trash", "drives"],
        "chunkLimitBytes": CHUNK_LIMIT_BYTES,
        "maxUploadBytes": settings.max_upload_bytes,
        "quotaBytes": quota,
        "usedBytes": used,
        "freeBytes": free,
        "drives": [_drive_public(root) for root in drives],
        "preferredDrive": _drive_public(drives[0]) if drives else None,
        "serverTime": _now_ms(),
    }


def _empty_pair_request(reason: str = "none") -> dict:
    return {
        "pending": False,
        "requestId": None,
        "pairToken": None,
        "state": reason if reason != "waiting" else "none",
        "createdAt": None,
        "expiresAt": None,
        "expiresInSeconds": 0,
        "reason": reason,
        "source": "",
        "deviceLabel": "",
        "platform": "",
        "appVersion": "",
        "requesterIp": "",
        "approved": False,
        "approvedAt": None,
        "requiresApproval": False,
        "codeRequired": pair_code_required(),
    }


def _pair_request_public(row: dict) -> dict:
    now = time.time()
    expires = float(row["expires_at"])
    pending = row["state"] == "pending" and expires > now
    source = str(row.get("source") or "auto")
    approved_at = row.get("approved_at")
    # Only a request that the phone itself asked for (source 'phone') waits for
    # the owner's Accept on the Aurora page. A request Aurora offered from the
    # dashboard is accepted on Aurora already, and old rows stay compatible.
    approved = bool(approved_at) or source != "phone"
    return {
        "pending": pending,
        "requestId": row["id"],
        "pairToken": row["token"] if pending else None,
        "state": row["state"],
        "createdAt": row["created_at"],
        "expiresAt": int(expires),
        "expiresInSeconds": max(0, int(expires - now)),
        "reason": "waiting" if pending else row["state"],
        "source": source,
        "deviceLabel": str(row.get("device_label") or ""),
        "platform": str(row.get("platform") or ""),
        "appVersion": str(row.get("app_version") or ""),
        "requesterIp": str(row.get("requester_ip") or ""),
        "approved": bool(approved),
        "approvedAt": approved_at,
        "requiresApproval": source == "phone" and not approved,
        "codeRequired": pair_code_required(),
    }


def _expire_pair_requests(conn, now_epoch: float) -> None:
    conn.execute(
        "UPDATE chronicle_pair_requests SET state = 'expired' "
        "WHERE state = 'pending' AND expires_at <= ?",
        (now_epoch,),
    )


def create_pair_request(
    settings: Settings,
    *,
    source: str = "auto",
    ttl_seconds: int = PAIR_REQUEST_TTL_SECONDS,
    device_label: str = "",
    platform: str = "",
    app_version: str = "",
    client_ip: str = "",
    auto_approve: bool = False,
) -> dict:
    """Offer a fresh one-time pairing request that a phone on the LAN can accept.

    A request created because a phone asked to pair (source 'phone') is
    auto-approved on the trusted home LAN when no pairing code is configured,
    so the phone's one-tap Connect works at once. If the owner set
    AURORA_CHRONICLE_PAIR_CODE, it stays unapproved until the owner taps
    Accept phone, and the phone must also send the code. A request the owner
    sends from the Aurora dashboard (source 'dashboard') is always preapproved.
    """
    now_epoch = time.time()
    request_id = "prq-" + uuid.uuid4().hex[:16]
    token = secrets.token_urlsafe(24)
    stamp = db.utcnow()
    lan_auto = bool(auto_approve) and source == "phone"
    approved_at = stamp if (source == "dashboard" or lan_auto) else None
    approved_by = "local" if source == "dashboard" else ("lan" if lan_auto else "")
    with db.session(settings) as conn:
        _expire_pair_requests(conn, now_epoch)
        conn.execute(
            "INSERT INTO chronicle_pair_requests(id, token, state, created_at, expires_at, source, "
            "device_label, platform, app_version, requester_ip, approved_at, approved_by) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (request_id, token, "pending", stamp, now_epoch + ttl_seconds, source[:40],
             str(device_label or "")[:120], str(platform or "")[:40], str(app_version or "")[:40],
             str(client_ip or "")[:64], approved_at, approved_by),
        )
        row = conn.execute("SELECT * FROM chronicle_pair_requests WHERE id = ?", (request_id,)).fetchone()
    _audit(settings, "local", "chronicle.pair_request", request_id, source[:60])
    log.info(
        "chronicle.pair_request created id=%s source=%s ip=%s label=%r app=%s autoApproved=%s",
        request_id,
        source[:40],
        str(client_ip or "")[:64],
        str(device_label or "")[:120],
        str(app_version or "")[:40],
        bool(approved_at),
    )
    return _pair_request_public(dict(row))


def latest_pair_request(settings: Settings) -> dict | None:
    with db.session(settings) as conn:
        _expire_pair_requests(conn, time.time())
        row = conn.execute(
            "SELECT * FROM chronicle_pair_requests ORDER BY created_at DESC, rowid DESC LIMIT 1"
        ).fetchone()
    return dict(row) if row is not None else None


def peek_pair_request(settings: Settings) -> dict:
    """Latest open request for the Aurora page. Never creates a request."""
    latest = latest_pair_request(settings)
    if latest is None:
        return _empty_pair_request("none")
    public = _pair_request_public(latest)
    if public["pending"]:
        return public
    return _empty_pair_request(str(latest.get("state") or "none"))


def pending_pair_request(
    settings: Settings,
    *,
    auto: bool = True,
    paired_online: bool = False,
    source: str = "auto",
    device_label: str = "",
    platform: str = "",
    app_version: str = "",
    client_ip: str = "",
) -> dict:
    """Return the open pair request, creating one when a phone may be waiting.

    A request is only offered automatically when no paired phone is connected
    to Aurora right now. A request the user declined is not re-offered during
    the short cooldown.
    """
    now_epoch = time.time()
    latest = latest_pair_request(settings)
    if latest and latest["state"] == "pending" and float(latest["expires_at"]) > now_epoch:
        return _pair_request_public(latest)
    if not auto:
        return _empty_pair_request("none")
    if paired_online:
        return _empty_pair_request("already_connected")
    if latest and latest["state"] == "declined":
        try:
            declined_epoch = calendar.timegm(
                time.strptime(str(latest.get("responded_at") or ""), "%Y-%m-%dT%H:%M:%SZ")
            )
        except (ValueError, TypeError):
            declined_epoch = 0.0
        if now_epoch - declined_epoch < PAIR_DECLINE_COOLDOWN_SECONDS:
            return _empty_pair_request("declined")
    return create_pair_request(
        settings,
        source=source,
        device_label=device_label,
        platform=platform,
        app_version=app_version,
        client_ip=client_ip,
        auto_approve=(source == "phone" and not pair_code_required()),
    )


def approve_pair_request(settings: Settings, request_id: str = "") -> dict:
    """Accept an incoming phone pair request on the Aurora page."""
    request_id = (request_id or "").strip()
    stamp = db.utcnow()
    with db.session(settings) as conn:
        _expire_pair_requests(conn, time.time())
        if request_id:
            row = conn.execute(
                "SELECT * FROM chronicle_pair_requests WHERE id = ? AND state = 'pending'", (request_id,)
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT * FROM chronicle_pair_requests WHERE state = 'pending' "
                "ORDER BY created_at DESC, rowid DESC LIMIT 1"
            ).fetchone()
        if row is None:
            return {"ok": True, "approved": False}
        if not row["approved_at"]:
            conn.execute(
                "UPDATE chronicle_pair_requests SET approved_at = ?, approved_by = ? WHERE id = ?",
                (stamp, "local", row["id"]),
            )
        row = conn.execute("SELECT * FROM chronicle_pair_requests WHERE id = ?", (row["id"],)).fetchone()
    _audit(settings, "local", "chronicle.pair_approve", row["id"], str(row["device_label"] or ""))
    log.info(
        "chronicle.pair_request approved id=%s source=%s label=%r",
        row["id"],
        str(row["source"] if "source" in row.keys() else ""),
        str(row["device_label"] if "device_label" in row.keys() else "")[:120],
    )
    result = _pair_request_public(dict(row))
    result.update({"ok": True, "approved": True})
    return result


def decline_pair_request(settings: Settings, request_id: str = "") -> dict:
    request_id = (request_id or "").strip()
    now = db.utcnow()
    with db.session(settings) as conn:
        _expire_pair_requests(conn, time.time())
        if request_id:
            row = conn.execute(
                "SELECT * FROM chronicle_pair_requests WHERE id = ? AND state = 'pending'", (request_id,)
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT * FROM chronicle_pair_requests WHERE state = 'pending' "
                "ORDER BY created_at DESC, rowid DESC LIMIT 1"
            ).fetchone()
        if row is None:
            return {"ok": True, "declined": False}
        conn.execute(
            "UPDATE chronicle_pair_requests SET state = 'declined', responded_at = ? WHERE id = ?",
            (now, row["id"]),
        )
    _audit(settings, "local", "chronicle.pair_decline", row["id"], "")
    log.info(
        "chronicle.pair_request declined id=%s source=%s ip=%s",
        row["id"],
        str(row["source"] if "source" in row.keys() else ""),
        str(row["requester_ip"] if "requester_ip" in row.keys() else ""),
    )
    return {"ok": True, "declined": True, "requestId": row["id"]}


def pair(settings: Settings, payload: dict, client_ip: str = "") -> dict:
    invite = str(payload.get("inviteCode") or "").strip()
    request_id = str(payload.get("requestId") or "").strip()[:80]
    pair_token = str(payload.get("pairToken") or "").strip()[:200]
    label = str(payload.get("deviceLabel") or "").strip()[:120] or "Android device"
    platform = str(payload.get("platform") or "android").strip()[:40] or "android"
    app_version = str(payload.get("appVersion") or "").strip()[:40]
    expected = (os.environ.get("AURORA_CHRONICLE_PAIR_CODE") or "").strip()
    request_row: dict | None = None
    if request_id or pair_token:
        # Same-Wi-Fi pairing: the phone accepts the request Aurora offered.
        now_epoch = time.time()
        with db.session(settings) as conn:
            _expire_pair_requests(conn, now_epoch)
            row = None
            if request_id:
                row = conn.execute(
                    "SELECT * FROM chronicle_pair_requests WHERE id = ?", (request_id,)
                ).fetchone()
            elif pair_token:
                row = conn.execute(
                    "SELECT * FROM chronicle_pair_requests WHERE token = ?", (pair_token,)
                ).fetchone()
            if row is not None and pair_token and row["token"] != pair_token:
                row = None
            if row is not None and row["state"] == "pending" and float(row["expires_at"]) > now_epoch:
                request_row = dict(row)
        if request_row is None:
            raise ChronicleError(
                "pair_request_expired",
                "That pairing request has expired. Wait for Aurora to send a new one.",
                409,
            )
    if request_row is None and not invite:
        raise ChronicleError("invite_required", "Enter an invite code to pair this device.")
    # Aurora has no login: the LAN is trusted. If the owner sets a pairing code
    # in the server environment, it must match; otherwise a request token (or
    # any non-empty code in the manual flow) pairs the device.
    if expected and invite != expected:
        raise ChronicleError("invalid_invite", "That invite code is not correct.", 401)
    if request_row is not None:
        source = str(request_row.get("source") or "auto")
        if source == "phone" and not request_row.get("approved_at"):
            if not expected:
                # A request created before 1.0.11 may still wait for approval.
                # Without a pairing code the LAN is trusted, so accept it now.
                now = db.utcnow()
                with db.session(settings) as conn:
                    conn.execute(
                        "UPDATE chronicle_pair_requests SET approved_at = ?, approved_by = ? WHERE id = ?",
                        (now, "lan", request_row["id"]),
                    )
                request_row["approved_at"] = now
                request_row["approved_by"] = "lan"
            else:
                raise ChronicleError(
                    "pair_request_pending",
                    "Aurora has not accepted this phone yet. Open Aurora, go to Chronicle, "
                    "tap Accept phone, then tap Connect again.",
                    409,
                )
    device_id = "dev-" + uuid.uuid4().hex[:12]
    token = secrets.token_urlsafe(32)
    now = db.utcnow()
    with db.session(settings) as conn:
        conn.execute(
            "INSERT INTO chronicle_devices(id, label, platform, app_version, token, created_at, last_seen_at, last_ip) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (device_id, label, platform, app_version, token, now, now, client_ip or ""),
        )
        if request_row is not None:
            conn.execute(
                "UPDATE chronicle_pair_requests SET state = 'accepted', responded_at = ?, "
                "device_id = ?, device_label = ? WHERE id = ?",
                (now, device_id, label, request_row["id"]),
            )
    server_id, server_name = _identity(settings)
    _audit(settings, "local", "chronicle.pair", device_id, f"{label} ({platform})")
    return {
        "deviceId": device_id,
        "deviceToken": token,
        "serverId": server_id,
        "serverName": server_name,
        "expiresAt": None,
        "requestId": request_row["id"] if request_row is not None else None,
        # Remote URL and key let a phone that paired on the home Wi-Fi keep
        # working on mobile data without typing them in by hand.
        **remote_access.pairing_info(settings),
    }


def touch_device(settings: Settings, token: str, client_ip: str = "") -> bool:
    """Record that a paired phone just called the Chronicle API.

    The token is the device's own secret from pairing. Unknown tokens are
    ignored (Aurora trusts the LAN for access, but only a paired device count
    as "connected").
    """
    token = (token or "").strip()
    if not token:
        return False
    now = db.utcnow()
    with db.session(settings) as conn:
        row = conn.execute("SELECT id FROM chronicle_devices WHERE token = ?", (token,)).fetchone()
        if row is None:
            return False
        conn.execute(
            "UPDATE chronicle_devices SET last_seen_at = ?, last_ip = ? WHERE id = ?",
            (now, (client_ip or "")[:64], row["id"]),
        )
    return True


def _device_public(row, *, now_epoch: float | None = None) -> dict:
    now_epoch = time.time() if now_epoch is None else now_epoch
    try:
        stamp = time.strptime(str(row["last_seen_at"]), "%Y-%m-%dT%H:%M:%SZ")
        seen_epoch = calendar.timegm(stamp)
    except (ValueError, TypeError):
        seen_epoch = 0.0
    return {
        "id": row["id"],
        "label": row["label"],
        "platform": row["platform"],
        "appVersion": row["app_version"],
        "lastIp": row["last_ip"] if "last_ip" in row.keys() else "",
        "createdAt": row["created_at"],
        "lastSeenAt": row["last_seen_at"],
        "online": (now_epoch - seen_epoch) <= ONLINE_WINDOW_SECONDS,
    }


def list_devices(settings: Settings) -> list[dict]:
    with db.session(settings) as conn:
        rows = conn.execute(
            "SELECT * FROM chronicle_devices ORDER BY last_seen_at DESC, created_at DESC"
        ).fetchall()
    now_epoch = time.time()
    return [_device_public(row, now_epoch=now_epoch) for row in rows]


def revoke_device(settings: Settings, device_id: str, actor: str = "local") -> bool:
    with db.session(settings) as conn:
        row = conn.execute("SELECT id, label FROM chronicle_devices WHERE id = ?", (device_id,)).fetchone()
        if row is None:
            return False
        conn.execute("DELETE FROM chronicle_devices WHERE id = ?", (device_id,))
    _audit(settings, actor, "chronicle.device.revoke", device_id, row["label"] or "")
    log.info("chronicle.device revoked id=%s label=%r by=%s", device_id, str(row["label"] or "")[:120], actor)
    return True


# ---------- Items ----------

def _item_public(row) -> dict:
    try:
        tags = json.loads(row["tags"] or "[]")
    except (TypeError, json.JSONDecodeError):
        tags = []
    return {
        "id": row["id"],
        "parentId": row["parent_id"],
        "name": row["name"],
        "mimeType": row["mime_type"],
        "type": row["type"],
        "sizeBytes": row["size_bytes"],
        "timestamp": row["timestamp"],
        "hash": row["hash"],
        "verified": bool(row["verified"]),
        "revision": row["revision"],
        "trashedAt": row["trashed_at"],
        "tags": tags,
        "driveId": (row["drive_id"] if "drive_id" in row.keys() else "") or "",
        "driveLabel": (row["drive_label"] if "drive_label" in row.keys() else "") or "",
        # "aurora" items are files that already live in the Aurora Library or
        # Vault and were indexed so Chronicle shows them too.
        "origin": "aurora" if str(row["id"]).startswith(DRIVE_ITEM_PREFIX) else "chronicle",
    }


def _get_row(conn, item_id: str, *, include_trashed: bool = False):
    row = conn.execute("SELECT * FROM chronicle_items WHERE id = ?", (item_id,)).fetchone()
    if row is None or (not include_trashed and row["trashed_at"] is not None):
        raise ChronicleError("not_found", "That item does not exist.", 404)
    return row


def _require_parent(conn, parent_id: str | None) -> str | None:
    if parent_id in (None, ""):
        return None
    parent = _get_row(conn, parent_id)
    if parent["type"] != "folder":
        raise ChronicleError("invalid_parent", "The parent must be a folder.")
    return parent_id


def _clean_name(name: str) -> str:
    clean = (name or "").strip()
    if not clean or not NAME_RE.match(clean):
        raise ChronicleError("invalid_name", "That name is not valid.")
    return clean


def _parse_offset(cursor: str | None) -> int:
    if not cursor:
        return 0
    try:
        return max(0, int(cursor))
    except ValueError:
        raise ChronicleError("invalid_cursor", "That page cursor is not valid.") from None


# ---------- Aurora Library photos in Chronicle ----------

DRIVE_ITEM_PREFIX = "drv-"
DRIVE_SYNC_INTERVAL_SECONDS = 30.0
_DRIVE_SYNC_STATE: dict[str, float] = {}
_DRIVE_SYNC_LOCK = threading.Lock()

_DRIVE_MEDIA_TYPES = {
    ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".gif": "image/gif",
    ".webp": "image/webp", ".bmp": "image/bmp", ".heic": "image/heic", ".heif": "image/heif",
    ".tif": "image/tiff", ".tiff": "image/tiff", ".mp4": "video/mp4", ".m4v": "video/mp4",
    ".mov": "video/quicktime", ".mkv": "video/x-matroska", ".webm": "video/webm",
    ".3gp": "video/3gpp", ".avi": "video/x-msvideo",
}
_DRIVE_SKIP_DIRS = {
    ".aurora-trash", ".Trash", ".Trash-1000", "$RECYCLE.BIN", "System Volume Information",
    "lost+found", ".fseventsd", ".Spotlight-V100",
}
_DRIVE_SCAN_LIMIT = 50000


def invalidate_drive_cache() -> None:
    """Make the next Chronicle listing pick up an Aurora Vault change at once."""
    with _DRIVE_SYNC_LOCK:
        _DRIVE_SYNC_STATE.clear()


def _drive_item_id(drive_id: str, rel: str) -> str:
    return DRIVE_ITEM_PREFIX + hashlib.sha1(f"{drive_id}:{rel}".encode("utf-8")).hexdigest()[:16]


def _drive_media_type(name: str) -> str:
    return _DRIVE_MEDIA_TYPES.get(Path(name).suffix.lower(), "")


def _scan_drive_media(root) -> tuple[dict[str, os.stat_result], bool]:
    found: dict[str, os.stat_result] = {}
    complete = True
    base = Path(root.path)
    try:
        for dirpath, dirnames, filenames in os.walk(base, followlinks=False):
            dirnames[:] = [name for name in dirnames if name not in _DRIVE_SKIP_DIRS and not name.startswith(".")]
            for filename in filenames:
                if filename.startswith(".") or not _drive_media_type(filename):
                    continue
                path = Path(dirpath) / filename
                try:
                    info = path.stat()
                except OSError:
                    continue
                if not os.path.isfile(path):
                    continue
                rel = path.relative_to(base).as_posix()
                found[rel] = info
                if len(found) >= _DRIVE_SCAN_LIMIT:
                    complete = False
                    break
            if not complete:
                break
    except OSError:
        return found, False
    return found, complete


def _sync_one_drive(settings: Settings, root) -> None:
    files, complete = _scan_drive_media(root)
    if not complete and not files:
        return
    stamp = db.utcnow()
    with db.session(settings) as conn:
        rows = conn.execute(
            "SELECT id, drive_path, trashed_at, size_bytes, timestamp FROM chronicle_items "
            "WHERE drive_id = ? AND type = 'file'",
            (root.id,),
        ).fetchall()
        existing = {str(row["drive_path"] or ""): row for row in rows if row["drive_path"]}
        for rel, info in files.items():
            mtime_ms = int(info.st_mtime * 1000)
            row = existing.get(rel)
            if row is not None:
                # Only Aurora-indexed rows follow the file's size and mtime.
                # Chronicle's own uploads keep the timestamp recorded at commit.
                if str(row["id"]).startswith(DRIVE_ITEM_PREFIX) and (
                    int(row["size_bytes"] or 0) != info.st_size
                    or int(row["timestamp"] or 0) != mtime_ms
                ):
                    conn.execute(
                        "UPDATE chronicle_items SET size_bytes = ?, timestamp = ?, revision = revision + 1, "
                        "updated_at = ? WHERE id = ?",
                        (info.st_size, mtime_ms, stamp, row["id"]),
                    )
                continue
            item_id = _drive_item_id(root.id, rel)
            conn.execute(
                "INSERT OR IGNORE INTO chronicle_items(id, parent_id, name, mime_type, type, size_bytes, "
                "timestamp, hash, verified, revision, trashed_at, tags, actor, created_at, updated_at, "
                "drive_id, drive_label, drive_path) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (item_id, None, Path(rel).name, _drive_media_type(rel), "file", info.st_size, mtime_ms,
                 None, 1, 1, None, "[]", "aurora", stamp, stamp, root.id, root.name, rel),
            )
        if complete:
            # A file removed from the Aurora Vault leaves Chronicle too. Only
            # synthetic drv- rows are pruned; Chronicle's own upload rows and
            # trashed rows are never touched, and no real file is deleted.
            for rel, row in existing.items():
                if rel in files or row["trashed_at"] is not None:
                    continue
                if not str(row["id"]).startswith(DRIVE_ITEM_PREFIX):
                    continue
                conn.execute("DELETE FROM chronicle_album_items WHERE item_id = ?", (row["id"],))
                conn.execute("DELETE FROM chronicle_items WHERE id = ?", (row["id"],))


def _sync_drive_items(settings: Settings, *, force: bool = False) -> None:
    """Index photos and videos already on the Aurora drives into Chronicle.

    Files uploaded through Aurora's Vault or Library are not in the Chronicle
    database, so without this pass they never appeared in the phone app.
    """
    if (os.environ.get("AURORA_CHRONICLE_INDEX_DRIVES") or "1").strip() == "0":
        return
    now = time.monotonic()
    with _DRIVE_SYNC_LOCK:
        due = [
            root for root in _connected_drives(settings)
            if force or now - _DRIVE_SYNC_STATE.get(root.id, 0.0) >= DRIVE_SYNC_INTERVAL_SECONDS
        ]
        for root in due:
            _DRIVE_SYNC_STATE[root.id] = now
    for root in due:
        try:
            _sync_one_drive(settings, root)
        except Exception as exc:  # noqa: BLE001 - an index problem must not hide the library
            log.debug("could not index Aurora files for Chronicle: %s", exc)


def list_items(
    settings: Settings,
    *,
    parent_id: str | None = None,
    cursor: str | None = None,
    query: str | None = None,
    filter: str = "",
    limit: int = 100,
) -> dict:
    """List items. A photo/video request or a search covers the archive; a
    plain listing with a parentId covers that folder only."""
    _sync_drive_items(settings)
    limit = max(1, min(200, int(limit or 100)))
    filter = (filter or "").strip().lower()
    if filter not in FILTERS:
        raise ChronicleError("invalid_filter", "Use image, video, folder or file as the filter.")
    needle = (query or "").strip().lower()[:MAX_QUERY]
    parent = parent_id if parent_id not in (None, "") else None
    clauses = ["trashed_at IS NULL"]
    params: list[object] = []
    if needle:
        clauses.append("LOWER(name) LIKE ?")
        params.append(f"%{needle}%")
        if parent is not None:
            clauses.append("parent_id = ?")
            params.append(parent)
    elif filter in {"image", "video"} and parent is None:
        clauses.append("mime_type LIKE ?")
        params.append("image/%" if filter == "image" else "video/%")
        clauses.append("type = 'file'")
    else:
        if parent is None:
            clauses.append("parent_id IS NULL")
        else:
            clauses.append("parent_id = ?")
            params.append(parent)
        if filter == "folder":
            clauses.append("type = 'folder'")
        elif filter == "file":
            clauses.append("type = 'file'")
    offset = _parse_offset(cursor)
    sql = (
        "SELECT * FROM chronicle_items WHERE " + " AND ".join(clauses)
        + " ORDER BY timestamp DESC, name COLLATE NOCASE ASC LIMIT ? OFFSET ?"
    )
    params.extend([limit + 1, offset])
    with db.session(settings) as conn:
        rows = conn.execute(sql, params).fetchall()
    page = rows[:limit]
    next_cursor = str(offset + limit) if len(rows) > limit else None
    return {"items": [_item_public(row) for row in page], "nextCursor": next_cursor}


def create_folder(settings: Settings, payload: dict, actor: str = "local") -> dict:
    name = _clean_name(str(payload.get("name") or ""))
    now = _now_ms()
    stamp = db.utcnow()
    item_id = "fld-" + uuid.uuid4().hex[:16]
    with db.session(settings) as conn:
        parent_id = _require_parent(conn, payload.get("parentId"))
        conn.execute(
            "INSERT INTO chronicle_items(id, parent_id, name, mime_type, type, size_bytes, timestamp, "
            "hash, verified, revision, trashed_at, tags, actor, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (item_id, parent_id, name, "inode/directory", "folder", 0, now, None, 1, 1, None,
             "[]", actor, stamp, stamp),
        )
        row = _get_row(conn, item_id)
    _audit(settings, actor, "chronicle.folder.create", item_id, name)
    return _item_public(row)


def patch_item(settings: Settings, item_id: str, payload: dict, actor: str = "local") -> dict:
    fields = [key for key in ("name", "parentId", "tags") if key in payload and (key == "parentId" or payload.get(key) is not None)]
    if not fields:
        raise ChronicleError("empty_update", "Nothing to change.")
    with db.session(settings) as conn:
        row = _get_row(conn, item_id)
        expected_revision = payload.get("revision")
        if expected_revision is not None and int(expected_revision) != int(row["revision"]):
            raise ChronicleError(
                "stale_revision",
                "This item changed on Aurora. Refresh the list before saving.",
                409,
            )
        name = row["name"]
        parent_id = row["parent_id"]
        tags = row["tags"]
        if "name" in fields:
            name = _clean_name(str(payload.get("name") or ""))
        if "parentId" in fields:
            parent_id = _require_parent(conn, payload.get("parentId"))
        if "tags" in fields:
            raw_tags = payload.get("tags") or []
            if not isinstance(raw_tags, list) or len(raw_tags) > MAX_TAGS:
                raise ChronicleError("invalid_tags", f"Use at most {MAX_TAGS} tags.")
            cleaned: list[str] = []
            for tag in raw_tags:
                text = str(tag).strip()
                if not text:
                    continue
                if len(text) > MAX_TAG_LENGTH:
                    raise ChronicleError("invalid_tags", "A tag is too long.")
                if text not in cleaned:
                    cleaned.append(text)
            tags = json.dumps(cleaned)
        conn.execute(
            "UPDATE chronicle_items SET name = ?, parent_id = ?, tags = ?, revision = revision + 1, "
            "updated_at = ? WHERE id = ?",
            (name, parent_id, tags, db.utcnow(), item_id),
        )
        row = _get_row(conn, item_id)
    _audit(settings, actor, "chronicle.item.patch", item_id, ",".join(fields))
    return _item_public(row)


def trash_item(settings: Settings, item_id: str, actor: str = "local") -> dict:
    with db.session(settings) as conn:
        _get_row(conn, item_id)
        now = _now_ms()
        conn.execute(
            "UPDATE chronicle_items SET trashed_at = ?, revision = revision + 1, updated_at = ? WHERE id = ?",
            (now, db.utcnow(), item_id),
        )
        row = _get_row(conn, item_id, include_trashed=True)
    _audit(settings, actor, "chronicle.trash", item_id, row["name"])
    return {"ok": True, "item": _item_public(row)}


def restore_item(settings: Settings, item_id: str, actor: str = "local") -> dict:
    with db.session(settings) as conn:
        row = conn.execute("SELECT * FROM chronicle_items WHERE id = ?", (item_id,)).fetchone()
        if row is None:
            raise ChronicleError("not_found", "That item does not exist.", 404)
        conn.execute(
            "UPDATE chronicle_items SET trashed_at = NULL, revision = revision + 1, updated_at = ? WHERE id = ?",
            (db.utcnow(), item_id),
        )
        row = _get_row(conn, item_id)
    _audit(settings, actor, "chronicle.restore", item_id, row["name"])
    return {"ok": True, "item": _item_public(row)}


def empty_trash(settings: Settings, actor: str = "local") -> dict:
    removed = 0
    freed = 0
    with db.session(settings) as conn:
        rows = conn.execute("SELECT * FROM chronicle_items WHERE trashed_at IS NOT NULL").fetchall()
        for row in rows:
            if row["type"] == "file" and not str(row["id"]).startswith(DRIVE_ITEM_PREFIX):
                # Indexed Aurora Library files are real originals: emptying
                # Chronicle's trash removes only the index entry, never the file.
                try:
                    path = _item_path(settings, row)
                    if path.is_file():
                        freed += path.stat().st_size
                        path.unlink()
                except (OSError, ChronicleError):
                    # A drive that is not connected keeps its file; the item
                    # still leaves Aurora's list.
                    pass
            try:
                (_thumbs_dir(settings) / f"{row['id']}.jpg").unlink(missing_ok=True)
            except OSError:
                pass
            conn.execute("DELETE FROM chronicle_album_items WHERE item_id = ?", (row["id"],))
            conn.execute("DELETE FROM chronicle_items WHERE id = ?", (row["id"],))
            removed += 1
    _audit(settings, actor, "chronicle.trash.empty", "", f"{removed} items, {freed} bytes")
    return {"ok": True, "removed": removed, "freed": freed}


def _item_path(settings: Settings, row) -> Path:
    drive_id = (row["drive_id"] if "drive_id" in row.keys() else "") or ""
    if drive_id:
        label = (row["drive_label"] if "drive_label" in row.keys() else "") or ""
        root = _resolve_drive(settings, drive_id, label)
        rel = (row["drive_path"] if "drive_path" in row.keys() else "") or ""
        target = root.path / rel
        if not rel or not _inside_root(root, target):
            raise ChronicleError("not_found", "The stored file is missing on Aurora.", 404)
        return target
    return _files_dir(settings) / row["id"]


def item_file(settings: Settings, item_id: str) -> tuple[Path, dict]:
    with db.session(settings) as conn:
        row = _get_row(conn, item_id)
    if row["type"] != "file":
        raise ChronicleError("not_a_file", "Folders have no content to download.")
    path = _item_path(settings, row)
    if not path.is_file():
        raise ChronicleError("not_found", "The stored file is missing on Aurora.", 404)
    return path, _item_public(row)


def thumbnail(settings: Settings, item_id: str) -> Path:
    with db.session(settings) as conn:
        row = _get_row(conn, item_id)
    if row["type"] != "file" or not str(row["mime_type"]).startswith("image/"):
        raise ChronicleError("thumbnail_unavailable", "Aurora has no thumbnail for this item.", 404)
    ensure_dirs(settings)
    cached = _thumbs_dir(settings) / f"{row['id']}.jpg"
    if cached.is_file() and cached.stat().st_size > 0:
        return cached
    source = _item_path(settings, row)
    if not source.is_file():
        raise ChronicleError("thumbnail_unavailable", "The stored file is missing on Aurora.", 404)
    tmp = cached.with_suffix(".tmp")
    try:
        from PIL import Image, ImageOps

        with Image.open(source) as image:
            image = ImageOps.exif_transpose(image)
            image.thumbnail(THUMB_SIZE)
            if image.mode not in ("RGB", "L"):
                image = image.convert("RGB")
            image.save(tmp, format="JPEG", quality=82)
        os.replace(tmp, cached)
    except Exception:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise ChronicleError("thumbnail_unavailable", "Aurora could not read this image.", 404) from None
    return cached


# ---------- Uploads ----------

def _session_public(row) -> dict:
    return {
        "uploadId": row["id"],
        "acknowledgedOffset": row["acknowledged_offset"],
        "state": row["state"],
        "expectedBytes": row["size_bytes"],
        "expiresAt": row["expires_at"],
        "itemId": row["item_id"],
        "driveId": (row["drive_id"] if "drive_id" in row.keys() else "") or "",
        "driveLabel": (row["drive_label"] if "drive_label" in row.keys() else "") or "",
    }


def _upload_row(conn, upload_id: str):
    row = conn.execute("SELECT * FROM chronicle_uploads WHERE id = ?", (upload_id,)).fetchone()
    if row is None:
        raise ChronicleError("not_found", "That upload session does not exist.", 404)
    return row


def _part_path(settings: Settings, row) -> Path:
    """Where the bytes of this session go: the chosen drive, or legacy local."""
    drive_id = (row["drive_id"] if "drive_id" in row.keys() else "") or ""
    if drive_id:
        label = (row["drive_label"] if "drive_label" in row.keys() else "") or ""
        root = _resolve_drive(settings, drive_id, label)
        rel = (row["drive_path"] if "drive_path" in row.keys() else "") or ""
        target = root.path / rel
        if not rel or not _inside_root(root, target):
            raise ChronicleError("not_found", "That upload file is missing on the drive.", 404)
        return target
    return _uploads_dir(settings) / f"{row['id']}.part"


def _purge_expired(settings: Settings) -> None:
    now = _now_ms()
    with db.session(settings) as conn:
        rows = conn.execute(
            "SELECT * FROM chronicle_uploads WHERE state = 'open' AND expires_at < ?", (now,)
        ).fetchall()
        for row in rows:
            conn.execute("DELETE FROM chronicle_uploads WHERE id = ?", (row["id"],))
            try:
                _part_path(settings, row).unlink(missing_ok=True)
            except (OSError, ChronicleError):
                pass


def _unique_target(folder: Path, name: str) -> Path:
    """The file name on the drive, keeping the owner's name when it is free."""
    candidate = folder / name
    if not candidate.exists():
        return candidate
    stem, suffix = Path(name).stem, Path(name).suffix
    for index in range(2, 10000):
        candidate = folder / f"{stem} ({index}){suffix}"
        if not candidate.exists():
            return candidate
    return folder / f"{uuid.uuid4().hex[:8]}-{name}"


def start_upload(settings: Settings, payload: dict, actor: str = "local") -> dict:
    ensure_dirs(settings)
    _purge_expired(settings)
    name = _clean_name(str(payload.get("name") or ""))
    try:
        size_bytes = int(payload.get("sizeBytes"))
    except (TypeError, ValueError):
        raise ChronicleError("invalid_size", "sizeBytes must be a whole number.") from None
    if size_bytes < 0:
        raise ChronicleError("invalid_size", "sizeBytes cannot be negative.")
    if size_bytes > settings.max_upload_bytes:
        raise ChronicleError("too_large", "The file is larger than Aurora accepts.", 413)
    mime_type = str(payload.get("mimeType") or "application/octet-stream").strip()[:120] or "application/octet-stream"
    sha256 = str(payload.get("sha256") or "").strip().lower()
    if not SHA256_RE.match(sha256):
        raise ChronicleError("invalid_checksum", "sha256 must be 64 hexadecimal characters.")
    idem = str(payload.get("idempotencyKey") or "").strip()[:120]
    if not idem:
        raise ChronicleError("idempotency_required", "idempotencyKey is required.")
    with db.session(settings) as conn:
        existing = conn.execute(
            "SELECT * FROM chronicle_uploads WHERE idempotency_key = ?", (idem,)
        ).fetchone()
        if existing is not None:
            return _session_public(existing)
        parent_id = _require_parent(conn, payload.get("parentId"))
    # Choose the connected drive first, then write inside it. An upload never
    # falls back to another path: no drive means no upload.
    root = _pick_drive(settings, payload.get("driveId"))
    _require_writable(root)
    upload_id = "up-" + uuid.uuid4().hex[:16]
    drive_rel = f"{DRIVE_FOLDER}/.aurora-{upload_id}.part"
    try:
        (root.path / DRIVE_FOLDER).mkdir(exist_ok=True)
        (root.path / drive_rel).write_bytes(b"")
    except OSError as exc:
        raise ChronicleError(
            "drive_unwritable",
            f"Aurora could not write to {root.name}: {exc.strerror or exc}.",
            409,
        ) from None
    with db.session(settings) as conn:
        now = db.utcnow()
        expires = _now_ms() + UPLOAD_TTL_SECONDS * 1000
        conn.execute(
            "INSERT INTO chronicle_uploads(id, name, parent_id, size_bytes, mime_type, sha256, "
            "idempotency_key, acknowledged_offset, state, item_id, actor, created_at, updated_at, expires_at, "
            "drive_id, drive_label, drive_path) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (upload_id, name, parent_id, size_bytes, mime_type, sha256, idem, 0, "open", None,
             actor, now, now, expires, root.id, root.name, drive_rel),
        )
        row = _upload_row(conn, upload_id)
    _audit(settings, actor, "chronicle.upload.start", upload_id, f"{name} ({size_bytes} bytes) -> {root.name}")
    return _session_public(row)


def upload_chunk(settings: Settings, upload_id: str, offset: int, data: bytes) -> dict:
    ensure_dirs(settings)
    with db.session(settings) as conn:
        row = _upload_row(conn, upload_id)
        if row["state"] == "committed":
            raise ChronicleError("upload_closed", "This upload is already committed.", 409)
        if row["state"] != "open":
            raise ChronicleError("upload_closed", "This upload is no longer open.", 409)
        if row["expires_at"] < _now_ms():
            raise ChronicleError("upload_expired", "This upload expired. Start it again.", 409)
        if offset != row["acknowledged_offset"]:
            raise ChronicleError(
                "offset_mismatch",
                f"Aurora expects the next chunk at offset {row['acknowledged_offset']}.",
                409,
            )
        if not data:
            raise ChronicleError("empty_chunk", "A chunk cannot be empty.")
        if len(data) > CHUNK_LIMIT_BYTES:
            raise ChronicleError("chunk_too_large", "Each chunk must be 4 MiB or smaller.", 413)
        if offset + len(data) > row["size_bytes"]:
            raise ChronicleError("too_large", "Chunks exceed the declared file size.", 413)
        part = _part_path(settings, row)
        try:
            with part.open("ab") as handle:
                handle.write(data)
        except OSError as exc:
            raise ChronicleError("write_failed", f"Aurora could not store the chunk: {exc}.", 500) from None
        new_offset = offset + len(data)
        conn.execute(
            "UPDATE chronicle_uploads SET acknowledged_offset = ?, updated_at = ? WHERE id = ?",
            (new_offset, db.utcnow(), upload_id),
        )
        row = _upload_row(conn, upload_id)
    return _session_public(row)


def upload_status(settings: Settings, upload_id: str) -> dict:
    with db.session(settings) as conn:
        return _session_public(_upload_row(conn, upload_id))


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def commit_upload(settings: Settings, upload_id: str, actor: str = "local") -> dict:
    ensure_dirs(settings)
    with db.session(settings) as conn:
        row = _upload_row(conn, upload_id)
        if row["state"] == "committed" and row["item_id"]:
            item = _get_row(conn, row["item_id"], include_trashed=True)
            return {
                "itemId": item["id"],
                "verified": bool(item["verified"]),
                "sizeBytes": item["size_bytes"],
                "sha256": item["hash"],
                "driveId": (item["drive_id"] if "drive_id" in item.keys() else "") or "",
                "driveLabel": (item["drive_label"] if "drive_label" in item.keys() else "") or "",
            }
        if row["state"] != "open":
            raise ChronicleError("upload_closed", "This upload is no longer open.", 409)
        part = _part_path(settings, row)
        if not part.is_file() or part.stat().st_size != row["size_bytes"]:
            actual = part.stat().st_size if part.is_file() else 0
            raise ChronicleError(
                "incomplete_upload",
                f"Aurora has {actual} of {row['size_bytes']} bytes. Send the rest before commit.",
                409,
            )
        digest = _sha256_file(part)
        if digest != row["sha256"]:
            conn.execute(
                "UPDATE chronicle_uploads SET state = 'failed', updated_at = ? WHERE id = ?",
                (db.utcnow(), upload_id),
            )
            try:
                part.unlink(missing_ok=True)
            except OSError:
                pass
            raise ChronicleError(
                "checksum_mismatch",
                "The received bytes do not match the checksum. Aurora did not accept this file.",
                409,
            )
        item_id = "itm-" + uuid.uuid4().hex[:16]
        drive_id = (row["drive_id"] if "drive_id" in row.keys() else "") or ""
        drive_label = (row["drive_label"] if "drive_label" in row.keys() else "") or ""
        drive_rel = ""
        if drive_id:
            # The drive was chosen at start; confirm it is still connected and
            # move the verified file into its Chronicle folder only.
            root = _resolve_drive(settings, drive_id, drive_label)
            folder = root.path / DRIVE_FOLDER
            try:
                folder.mkdir(exist_ok=True)
                target = _unique_target(folder, row["name"])
                os.replace(part, target)
            except OSError as exc:
                raise ChronicleError(
                    "write_failed",
                    f"Aurora could not store the file on {root.name}: {exc.strerror or exc}.",
                    500,
                ) from None
            drive_rel = target.relative_to(root.path).as_posix()
        else:
            target = _files_dir(settings) / item_id
            try:
                os.replace(part, target)
            except OSError as exc:
                raise ChronicleError("write_failed", f"Aurora could not store the file: {exc}.", 500) from None
        stamp = db.utcnow()
        now = _now_ms()
        conn.execute(
            "INSERT INTO chronicle_items(id, parent_id, name, mime_type, type, size_bytes, timestamp, "
            "hash, verified, revision, trashed_at, tags, actor, created_at, updated_at, "
            "drive_id, drive_label, drive_path) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (item_id, row["parent_id"], row["name"], row["mime_type"], "file", row["size_bytes"],
             now, digest, 1, 1, None, "[]", actor, stamp, stamp, drive_id, drive_label, drive_rel),
        )
        conn.execute(
            "UPDATE chronicle_uploads SET state = 'committed', item_id = ?, drive_path = ?, updated_at = ? WHERE id = ?",
            (item_id, drive_rel or ((row["drive_path"] if "drive_path" in row.keys() else "") or ""), stamp, upload_id),
        )
    _audit(settings, actor, "chronicle.upload.commit", item_id, f"{row['name']} sha256={digest[:16]} drive={drive_label or 'local'}")
    return {
        "itemId": item_id,
        "verified": True,
        "sizeBytes": row["size_bytes"],
        "sha256": digest,
        "driveId": drive_id,
        "driveLabel": drive_label,
    }


# ---------- Albums ----------

def _album_public(conn, row) -> dict:
    items = conn.execute(
        "SELECT item_id FROM chronicle_album_items WHERE album_id = ? ORDER BY sort_order ASC, added_at ASC",
        (row["id"],),
    ).fetchall()
    return {
        "id": row["id"],
        "name": row["name"],
        "position": row["position"],
        "itemIds": [item["item_id"] for item in items],
    }


def list_albums(settings: Settings) -> dict:
    with db.session(settings) as conn:
        rows = conn.execute("SELECT * FROM chronicle_albums ORDER BY position ASC, created_at ASC").fetchall()
        return {"albums": [_album_public(conn, row) for row in rows]}


def create_album(settings: Settings, payload: dict, actor: str = "local") -> dict:
    name = _clean_name(str(payload.get("name") or ""))
    album_id = "alb-" + uuid.uuid4().hex[:12]
    with db.session(settings) as conn:
        row = conn.execute("SELECT COALESCE(MAX(position), -1) + 1 AS next FROM chronicle_albums").fetchone()
        position = int(row["next"])
        conn.execute(
            "INSERT INTO chronicle_albums(id, name, position, created_at) VALUES (?,?,?,?)",
            (album_id, name, position, db.utcnow()),
        )
        album = _album_public(conn, conn.execute("SELECT * FROM chronicle_albums WHERE id = ?", (album_id,)).fetchone())
    _audit(settings, actor, "chronicle.album.create", album_id, name)
    return album


def add_album_item(settings: Settings, album_id: str, payload: dict, actor: str = "local") -> dict:
    item_id = str(payload.get("itemId") or "").strip()
    if not item_id:
        raise ChronicleError("item_required", "itemId is required.")
    try:
        order = int(payload.get("order") or 0)
    except (TypeError, ValueError):
        raise ChronicleError("invalid_order", "order must be a whole number.") from None
    with db.session(settings) as conn:
        album = conn.execute("SELECT * FROM chronicle_albums WHERE id = ?", (album_id,)).fetchone()
        if album is None:
            raise ChronicleError("not_found", "That album does not exist.", 404)
        _get_row(conn, item_id)
        conn.execute(
            "INSERT INTO chronicle_album_items(album_id, item_id, sort_order, added_at) VALUES (?,?,?,?) "
            "ON CONFLICT(album_id, item_id) DO UPDATE SET sort_order = excluded.sort_order",
            (album_id, item_id, order, db.utcnow()),
        )
        result = _album_public(conn, album)
    _audit(settings, actor, "chronicle.album.add", album_id, item_id)
    return result
