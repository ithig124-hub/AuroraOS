"""Google Drive: sign in from the Aurora web UI, find CHILLDRIVE, upload to it.

The owner creates an OAuth client in Google Cloud (a "Web application" client
with Aurora's callback address, or a "Desktop app" client) and pastes its
Client ID and Client Secret into the Google Drive page. Aurora then runs the
standard authorization-code flow with PKCE, stores the refresh token in its
data folder (mode 0600, never returned to the browser), searches the account's
Drive for a folder named ``CHILLDRIVE`` and remembers its ID.

Uploads use Drive's resumable protocol. The browser sends the file to Aurora
in chunks; Aurora forwards each chunk to Google and reports how many bytes
Google acknowledged, so the progress bar reflects the real upload.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import re
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

from aurora_api import db
from aurora_api.config import Settings

log = logging.getLogger("aurora.gdrive")

FOLDER_NAME = "CHILLDRIVE"
SCOPE = "https://www.googleapis.com/auth/drive"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
DRIVE_API = "https://www.googleapis.com/drive/v3"
UPLOAD_API = "https://www.googleapis.com/upload/drive/v3"
FOLDER_MIME = "application/vnd.google-apps.folder"
CHUNK_SIZE = 4 * 1024 * 1024
USER_AGENT = "Aurora"
PENDING_TTL_SECONDS = 15 * 60
UPLOAD_TTL_SECONDS = 6 * 3600
MAX_NAME_LENGTH = 255
MAX_FILE_BYTES = 512 * 1024 * 1024 * 1024  # 512 GB, well under Drive's limit


class DriveError(RuntimeError):
    def __init__(self, code: str, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


_PENDING: dict[str, dict] = {}
_UPLOADS: dict[str, dict] = {}
_LOCK = threading.RLock()
_TOKEN_LOCK = threading.RLock()


def _now_iso() -> str:
    return db.utcnow()


# -- local storage -----------------------------------------------------------


def _store_dir(settings: Settings) -> Path:
    path = settings.data_dir / "gdrive"
    path.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass
    return path


def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, path)


def _client_file(settings: Settings) -> Path:
    return _store_dir(settings) / "client.json"


def _account_file(settings: Settings) -> Path:
    return _store_dir(settings) / "account.json"


def _client(settings: Settings) -> dict:
    return _read_json(_client_file(settings))


def _account(settings: Settings) -> dict:
    return _read_json(_account_file(settings))


def _save_account(settings: Settings, account: dict) -> None:
    _write_json(_account_file(settings), account)


def _require_client(settings: Settings) -> dict:
    client = _client(settings)
    if not client.get("client_id") or not client.get("client_secret"):
        raise DriveError(
            "not_configured",
            "Add your Google OAuth Client ID and Client Secret on the Google Drive page first.",
            400,
        )
    return client


# -- HTTP helpers ------------------------------------------------------------


def _parse_json(body: bytes) -> object:
    if not body:
        return None
    try:
        return json.loads(body.decode("utf-8", errors="replace"))
    except ValueError:
        return None


def _http(method: str, url: str, *, headers: dict[str, str] | None = None, data: bytes | None = None, timeout: float = 45) -> tuple[int, dict[str, str], bytes]:
    """One HTTP call. Returns (status, lower-case headers, body) for every status."""
    request = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, {key.lower(): value for key, value in response.headers.items()}, response.read()
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read() or b""
        except OSError:
            body = b""
        return exc.code, {key.lower(): value for key, value in (exc.headers.items() if exc.headers else [])}, body
    except (urllib.error.URLError, OSError) as exc:
        raise DriveError(
            "network",
            "Aurora could not reach Google. Check that the Pi is connected to the internet, then try again.",
            502,
        ) from exc


def _google_error(status: int, parsed: object, body: bytes) -> DriveError:
    """Translate a Google API error into plain words the owner can act on."""
    message = ""
    reason = ""
    if isinstance(parsed, dict):
        error = parsed.get("error")
        if isinstance(error, dict):
            message = str(error.get("message") or error.get("status") or "")
            errors = error.get("errors")
            if isinstance(errors, list) and errors and isinstance(errors[0], dict):
                reason = str(errors[0].get("reason") or "")
        elif isinstance(error, str):
            message = str(parsed.get("error_description") or error)
    lower = f"{message} {reason}".lower()
    if status == 401:
        return DriveError("unauthorized", "Google sign-in expired. Press Connect Google Drive again.", 401)
    if status == 429 or "ratelimit" in lower or "rate limit" in lower:
        return DriveError("rate_limited", "Google Drive is busy right now. Try again in a moment.", 429)
    if "storagequota" in lower or "quota exceeded" in lower or "quotaexceeded" in lower:
        return DriveError("quota", "Google Drive storage is full for this account. Free some space or use another account.", 413)
    if status == 403:
        return DriveError(
            "forbidden",
            "Google Drive refused the request (permission denied). Make sure the signed-in account can edit the CHILLDRIVE folder. " + (message[:180] if message else ""),
            403,
        )
    if status == 404:
        return DriveError("not_found", "That item was not found in Google Drive. It may have been deleted or moved.", 404)
    if status >= 500:
        return DriveError("google_unavailable", f"Google Drive is having trouble right now (HTTP {status}). Try again in a moment.", 502)
    detail = message[:180] if message else (body[:120].decode("utf-8", errors="replace") if body else "")
    return DriveError("google_error", "Google Drive refused the request. " + (detail or f"HTTP {status}"), 400)


def _token_request(form: dict[str, str]) -> dict:
    data = urllib.parse.urlencode(form).encode("utf-8")
    status, _headers, body = _http(
        "POST",
        TOKEN_URL,
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
        },
        data=data,
        timeout=30,
    )
    parsed = _parse_json(body)
    if status >= 400 or not isinstance(parsed, dict):
        raw_error = ""
        if isinstance(parsed, dict):
            raw_error = str(parsed.get("error") or "")
        if raw_error == "invalid_client":
            raise DriveError(
                "invalid_client",
                "Google did not accept the OAuth Client ID or Client Secret. Check both values in Google Cloud and save them again.",
                400,
            )
        if raw_error == "invalid_grant":
            raise DriveError(
                "invalid_grant",
                "Google did not accept that sign-in. It may have expired or already been used. Press Connect Google Drive again.",
                400,
            )
        if raw_error == "redirect_uri_mismatch":
            raise DriveError(
                "redirect_uri_mismatch",
                "Google says the sign-in return address does not match your OAuth client. Add the callback address shown on this page to your Google OAuth client, or use the Desktop app option.",
                400,
            )
        if raw_error == "invalid_scope":
            raise DriveError("invalid_scope", "Google refused the Drive permission. Check that the Google Drive API is enabled in your Google Cloud project.", 400)
        description = ""
        if isinstance(parsed, dict):
            description = str(parsed.get("error_description") or parsed.get("error") or "")
        raise DriveError(
            "token_failed",
            "Google did not finish the sign-in. " + (description[:200] or f"(HTTP {status})"),
            400,
        )
    if not parsed.get("access_token"):
        raise DriveError("token_failed", "Google did not send an access token. Try connecting again.", 400)
    return parsed


def _access_token(settings: Settings, force: bool = False) -> str:
    with _TOKEN_LOCK:
        account = _account(settings)
        token = account.get("token") if isinstance(account.get("token"), dict) else {}
        if not token.get("refresh_token"):
            raise DriveError("not_connected", "Connect Google Drive first.", 401)
        if not force and token.get("access_token") and float(token.get("expires_at") or 0) - time.time() > 90:
            return str(token["access_token"])
        client = _require_client(settings)
        try:
            payload = _token_request(
                {
                    "grant_type": "refresh_token",
                    "refresh_token": str(token["refresh_token"]),
                    "client_id": str(client["client_id"]),
                    "client_secret": str(client["client_secret"]),
                }
            )
        except DriveError as exc:
            if exc.code == "invalid_grant":
                account["needs_reauth"] = True
                token.pop("access_token", None)
                account["token"] = token
                _save_account(settings, account)
                raise DriveError(
                    "reauth",
                    "Your Google sign-in expired or was removed. Press Connect Google Drive again.",
                    401,
                ) from None
            raise
        token["access_token"] = payload["access_token"]
        token["expires_at"] = time.time() + int(payload.get("expires_in") or 3600)
        if payload.get("refresh_token"):
            token["refresh_token"] = payload["refresh_token"]
        if payload.get("scope"):
            token["scope"] = payload["scope"]
        account["token"] = token
        account["needs_reauth"] = False
        _save_account(settings, account)
        return str(token["access_token"])


def _drive_json(settings: Settings, method: str, url: str, *, params: dict | None = None, payload: dict | None = None, timeout: float = 45) -> object:
    if params:
        url = url + ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
    body = None
    last_error: DriveError | None = None
    for attempt in (0, 1):
        access = _access_token(settings, force=attempt == 1)
        headers = {
            "Authorization": f"Bearer {access}",
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
        }
        data = None
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=UTF-8"
        status, _headers, raw = _http(method, url, headers=headers, data=data, timeout=timeout)
        parsed = _parse_json(raw)
        if 200 <= status < 300:
            return parsed
        error = _google_error(status, parsed, raw)
        if error.code == "unauthorized" and attempt == 0:
            last_error = error
            continue
        raise error
    raise last_error or DriveError("unauthorized", "Google sign-in expired. Press Connect Google Drive again.", 401)


# -- configuration and OAuth -------------------------------------------------


def configure(settings: Settings, client_id: str, client_secret: str) -> dict:
    client_id = (client_id or "").strip()
    client_secret = (client_secret or "").strip()
    if not client_id or not client_secret:
        raise DriveError(
            "invalid_client",
            "Enter both the Client ID and the Client Secret from your Google OAuth client.",
            400,
        )
    if len(client_id) > 400 or len(client_secret) > 400:
        raise DriveError("invalid_client", "The Client ID or Client Secret is too long. Copy them again from Google Cloud.", 400)
    if not client_id.endswith(".apps.googleusercontent.com"):
        raise DriveError(
            "invalid_client",
            "That does not look like a Google OAuth Client ID. It ends with .apps.googleusercontent.com.",
            400,
        )
    _write_json(
        _client_file(settings),
        {"client_id": client_id, "client_secret": client_secret, "updated_at": _now_iso()},
    )
    return status(settings)


def start_auth(settings: Settings, redirect_uri: str) -> dict:
    client = _require_client(settings)
    redirect_uri = (redirect_uri or "").strip()
    parsed = urllib.parse.urlparse(redirect_uri)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise DriveError("invalid_redirect", "Aurora could not build the sign-in return address. Open Aurora from its LAN address and try again.", 400)
    verifier = secrets.token_urlsafe(64)[:96]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")
    state = secrets.token_urlsafe(24)
    now = time.time()
    with _LOCK:
        for key in [key for key, value in _PENDING.items() if now - float(value.get("created") or 0) > PENDING_TTL_SECONDS]:
            _PENDING.pop(key, None)
        _PENDING[state] = {"redirect_uri": redirect_uri, "verifier": verifier, "created": now}
    params = {
        "client_id": client["client_id"],
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": SCOPE,
        "access_type": "offline",
        "prompt": "consent",
        "include_granted_scopes": "true",
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    return {
        "authUrl": AUTH_URL + "?" + urllib.parse.urlencode(params),
        "redirectUri": redirect_uri,
        "state": state,
    }


def _account_info(settings: Settings, account: dict) -> None:
    try:
        parsed = _drive_json(settings, "GET", f"{DRIVE_API}/about", params={"fields": "user(displayName,emailAddress)"})
    except DriveError:
        return
    if isinstance(parsed, dict) and isinstance(parsed.get("user"), dict):
        user = parsed["user"]
        account["email"] = str(user.get("emailAddress") or "")
        account["name"] = str(user.get("displayName") or "")


def complete_auth(settings: Settings, code: str, state: str) -> dict:
    code = (code or "").strip()
    state = (state or "").strip()
    if not code or not state:
        raise DriveError("missing_code", "Google did not send a sign-in code. Press Connect Google Drive again.", 400)
    with _LOCK:
        pending = _PENDING.pop(state, None)
    if not pending:
        raise DriveError(
            "invalid_state",
            "This sign-in link is old or was already used. Press Connect Google Drive to get a new one.",
            400,
        )
    if time.time() - float(pending.get("created") or 0) > PENDING_TTL_SECONDS:
        raise DriveError("expired_state", "This sign-in link expired. Press Connect Google Drive again.", 400)
    client = _require_client(settings)
    payload = _token_request(
        {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": str(pending["redirect_uri"]),
            "client_id": str(client["client_id"]),
            "client_secret": str(client["client_secret"]),
            "code_verifier": str(pending["verifier"]),
        }
    )
    account = _account(settings)
    old_token = account.get("token") if isinstance(account.get("token"), dict) else {}
    refresh_token = str(payload.get("refresh_token") or old_token.get("refresh_token") or "")
    if not refresh_token:
        raise DriveError(
            "no_refresh_token",
            "Google did not send a long-lived sign-in. Remove Aurora from your Google account permissions at myaccount.google.com/permissions, then press Connect Google Drive again.",
            400,
        )
    account["token"] = {
        "access_token": str(payload["access_token"]),
        "refresh_token": refresh_token,
        "expires_at": time.time() + int(payload.get("expires_in") or 3600),
        "scope": str(payload.get("scope") or SCOPE),
        "token_type": str(payload.get("token_type") or "Bearer"),
    }
    account["needs_reauth"] = False
    account["connected_at"] = _now_iso()
    _save_account(settings, account)
    _account_info(settings, account)
    _save_account(settings, account)
    try:
        detect_folder(settings)
    except DriveError as exc:
        account = _account(settings)
        account["folder_error"] = exc.message
        _save_account(settings, account)
    return status(settings)


def disconnect(settings: Settings) -> dict:
    try:
        _account_file(settings).unlink()
    except FileNotFoundError:
        pass
    with _LOCK:
        _UPLOADS.clear()
    return status(settings)


# -- folder detection --------------------------------------------------------


def detect_folder(settings: Settings) -> dict:
    """Search the signed-in account for CHILLDRIVE and remember its ID."""
    account = _account(settings)
    query = f"name = '{FOLDER_NAME}' and mimeType = '{FOLDER_MIME}' and trashed = false"
    parsed = _drive_json(
        settings,
        "GET",
        f"{DRIVE_API}/files",
        params={
            "q": query,
            "fields": "files(id,name,mimeType,modifiedTime,webViewLink)",
            "spaces": "drive",
            "pageSize": 20,
            "orderBy": "modifiedTime desc",
            "supportsAllDrives": "true",
            "includeItemsFromAllDrives": "true",
        },
    )
    files = parsed.get("files") if isinstance(parsed, dict) else None
    entries = [entry for entry in (files if isinstance(files, list) else []) if isinstance(entry, dict) and entry.get("id")]
    exact = [entry for entry in entries if str(entry.get("name") or "") == FOLDER_NAME]
    chosen = (exact or entries or [None])[0]
    account = _account(settings) or account
    if chosen is not None:
        folder_id = str(chosen["id"])
        account["folder"] = {
            "id": folder_id,
            "name": str(chosen.get("name") or FOLDER_NAME),
            "url": str(chosen.get("webViewLink") or f"https://drive.google.com/drive/folders/{folder_id}"),
        }
        account["folder_error"] = ""
        message = f"Found the Google Drive folder {FOLDER_NAME}."
    else:
        account["folder"] = None
        account["folder_error"] = (
            f"Signed in, but no folder named {FOLDER_NAME} was found in this Google account. "
            f"Create a folder called {FOLDER_NAME} in Google Drive, then press Find {FOLDER_NAME} again."
        )
        message = account["folder_error"]
    account["folder_checked_at"] = _now_iso()
    _save_account(settings, account)
    return {"found": chosen is not None, "folder": account.get("folder"), "message": message}


# -- status ------------------------------------------------------------------


def status(settings: Settings, redirect_base: str = "") -> dict:
    client = _client(settings)
    account = _account(settings)
    token = account.get("token") if isinstance(account.get("token"), dict) else {}
    folder = account.get("folder") if isinstance(account.get("folder"), dict) else None
    configured = bool(client.get("client_id") and client.get("client_secret"))
    connected = bool(token.get("refresh_token")) and not bool(account.get("needs_reauth"))
    base = (redirect_base or "").rstrip("/")
    folder_public = None
    if connected and folder and folder.get("id"):
        folder_public = {
            "id": str(folder["id"]),
            "name": str(folder.get("name") or FOLDER_NAME),
            "url": str(folder.get("url") or f"https://drive.google.com/drive/folders/{folder['id']}"),
        }
    if not configured:
        message = "Add your Google OAuth Client ID and Client Secret to connect Google Drive."
    elif not connected:
        message = (
            "Your Google sign-in expired. Press Connect Google Drive again."
            if account.get("needs_reauth")
            else "Press Connect Google Drive and sign in with your Google account."
        )
    elif folder_public:
        message = f"Connected. Uploads go into the {FOLDER_NAME} folder in your Google Drive."
    else:
        message = str(account.get("folder_error") or f"No folder named {FOLDER_NAME} was found yet. Press Find {FOLDER_NAME} to search again.")
    return {
        "available": True,
        "configured": configured,
        "connected": connected,
        "needsReauth": bool(account.get("needs_reauth")),
        "clientId": str(client.get("client_id") or ""),
        "account": {"email": str(account.get("email") or ""), "name": str(account.get("name") or "")} if connected else None,
        "folder": folder_public,
        "folderName": FOLDER_NAME,
        "folderError": str(account.get("folder_error") or "") if connected and not folder_public else "",
        "folderCheckedAt": account.get("folder_checked_at"),
        "message": message,
        "redirectUris": {
            "web": f"{base}/api/v1/gdrive/callback" if base else "",
            "loopback": f"http://127.0.0.1:{settings.bind_port}/api/v1/gdrive/callback",
        },
        "scope": SCOPE,
        "chunkSize": CHUNK_SIZE,
        "connectedAt": account.get("connected_at"),
    }


# -- uploads -----------------------------------------------------------------


def _clean_name(name: str) -> str:
    cleaned = (name or "").strip().replace("\\", "/").split("/")[-1].replace("\x00", "")
    cleaned = re.sub(r"[\r\n\t]", " ", cleaned).strip()
    if not cleaned:
        raise DriveError("invalid_name", "The file needs a name before it can be uploaded.", 400)
    return cleaned[:MAX_NAME_LENGTH]


def _folder_public(folder: dict) -> dict:
    folder_id = str(folder["id"])
    return {
        "id": folder_id,
        "name": str(folder.get("name") or FOLDER_NAME),
        "url": str(folder.get("url") or f"https://drive.google.com/drive/folders/{folder_id}"),
    }


def _cleanup_sessions() -> None:
    now = time.time()
    for key in [key for key, session in _UPLOADS.items() if now - float(session.get("created") or 0) > UPLOAD_TTL_SECONDS]:
        _UPLOADS.pop(key, None)


def start_upload(settings: Settings, name: str, size: int, mime_type: str = "") -> dict:
    if not isinstance(size, int) or size < 0:
        raise DriveError("invalid_size", "The file size could not be read. Choose the file again.", 400)
    if size > MAX_FILE_BYTES:
        raise DriveError("too_large", "That file is larger than Aurora can send to Google Drive.", 413)
    clean = _clean_name(name)
    account = _account(settings)
    token = account.get("token") if isinstance(account.get("token"), dict) else {}
    if not token.get("refresh_token"):
        raise DriveError("not_connected", "Connect Google Drive first.", 401)
    folder = account.get("folder") if isinstance(account.get("folder"), dict) else None
    if not folder or not folder.get("id"):
        result = detect_folder(settings)
        folder = result.get("folder") if isinstance(result.get("folder"), dict) else None
    if not folder or not folder.get("id"):
        raise DriveError(
            "folder_missing",
            f"Google Drive is connected, but Aurora has not found the folder named {FOLDER_NAME}. "
            f"Create {FOLDER_NAME} in Google Drive, then press Find {FOLDER_NAME} again on this page.",
            409,
        )
    mime = (mime_type or "").strip()[:120] or "application/octet-stream"
    folder_id = str(folder["id"])
    upload_id = "gd-" + uuid.uuid4().hex[:16]

    if size == 0:
        # An empty file needs no resumable session: create the metadata directly.
        created = _drive_json(
            settings,
            "POST",
            f"{DRIVE_API}/files",
            params={"supportsAllDrives": "true", "fields": "id,name,size,webViewLink,mimeType"},
            payload={"name": clean, "parents": [folder_id], "mimeType": mime},
        )
        if not isinstance(created, dict) or not created.get("id"):
            raise DriveError("upload_failed", "Google Drive did not confirm the empty file. Try again.", 502)
        file = _file_public(created, clean, 0)
        result = {"uploadId": upload_id, "chunkSize": CHUNK_SIZE, "folder": _folder_public(folder), "name": clean, "size": 0, "done": True, "offset": 0, "file": file}
        with _LOCK:
            _cleanup_sessions()
            _UPLOADS[upload_id] = {
                "id": upload_id,
                "url": "",
                "name": clean,
                "size": 0,
                "mime": mime,
                "offset": 0,
                "folder_id": folder_id,
                "created": time.time(),
                "done": True,
                "file": file,
            }
        _audit_upload(settings, file, clean)
        return result

    access = _access_token(settings)
    headers = {
        "Authorization": f"Bearer {access}",
        "Content-Type": "application/json; charset=UTF-8",
        "Accept": "application/json",
        "X-Upload-Content-Type": mime,
        "X-Upload-Content-Length": str(size),
        "User-Agent": USER_AGENT,
    }
    params = urllib.parse.urlencode({"uploadType": "resumable", "supportsAllDrives": "true", "fields": "id,name,size,webViewLink,mimeType"})
    url = f"{UPLOAD_API}/files?{params}"
    data = json.dumps({"name": clean, "parents": [folder_id]}).encode("utf-8")
    status_code, response_headers, body = _http("POST", url, headers=headers, data=data, timeout=45)
    if status_code == 401:
        access = _access_token(settings, force=True)
        headers["Authorization"] = f"Bearer {access}"
        status_code, response_headers, body = _http("POST", url, headers=headers, data=data, timeout=45)
    if status_code == 404:
        raise DriveError(
            "folder_missing",
            f"The {FOLDER_NAME} folder could not be found in Google Drive. It may have been deleted. Create it again, then press Find {FOLDER_NAME}.",
            409,
        )
    if status_code < 200 or status_code >= 300:
        raise _google_error(status_code, _parse_json(body), body)
    session_url = response_headers.get("location") or ""
    if not session_url:
        raise DriveError("upload_failed", "Google Drive did not start the upload. Try again.", 502)
    with _LOCK:
        _cleanup_sessions()
        _UPLOADS[upload_id] = {
            "id": upload_id,
            "url": session_url,
            "name": clean,
            "size": size,
            "mime": mime,
            "offset": 0,
            "folder_id": folder_id,
            "created": time.time(),
            "done": False,
            "file": None,
        }
    return {"uploadId": upload_id, "chunkSize": CHUNK_SIZE, "folder": _folder_public(folder), "name": clean, "size": size, "done": False, "offset": 0}


def _file_public(parsed: dict, fallback_name: str, fallback_size: int) -> dict:
    file_id = str(parsed.get("id") or "")
    return {
        "id": file_id,
        "name": str(parsed.get("name") or fallback_name),
        "size": int(parsed.get("size") or fallback_size),
        "url": str(parsed.get("webViewLink") or f"https://drive.google.com/open?id={file_id}"),
    }


def _audit_upload(settings: Settings, file: dict, name: str) -> None:
    try:
        with db.session(settings) as conn:
            db.audit(conn, "local", "gdrive.upload", str(file.get("id") or name)[:120], "ok", f"{name} ({file.get('size', 0)} bytes)")
    except Exception:  # noqa: BLE001 - an audit failure must not undo a finished upload
        pass


def put_chunk(settings: Settings, upload_id: str, offset: int, data: bytes) -> dict:
    with _LOCK:
        session = _UPLOADS.get(upload_id)
    if session is None:
        raise DriveError("upload_expired", "This upload session has expired. Choose the file again.", 404)
    if session.get("done"):
        return {"uploadId": upload_id, "done": True, "offset": session["offset"], "size": session["size"], "file": session.get("file")}
    if offset != session["offset"]:
        raise DriveError(
            "offset_mismatch",
            f"Aurora expected the upload to continue at byte {session['offset']}, not {offset}. Choose the file again.",
            409,
        )
    size = int(session["size"])
    if len(data) > CHUNK_SIZE:
        raise DriveError("chunk_too_large", "That upload chunk is too large. Use chunks of 4 MB or less.", 413)
    if len(data) == 0:
        raise DriveError("empty_chunk", "Aurora received an empty piece of the file. Try again.", 400)
    if offset + len(data) > size:
        raise DriveError("too_much_data", "More data arrived than the file size Aurora was told. Choose the file again.", 400)

    start = offset
    end = offset + len(data) - 1
    content_range = f"bytes {start}-{end}/{size}"
    body = data
    last_error: DriveError | None = None
    status_code = 0
    response_headers: dict[str, str] = {}
    raw = b""
    for attempt in (0, 1):
        access = _access_token(settings, force=attempt == 1)
        headers = {
            "Authorization": f"Bearer {access}",
            "Content-Type": str(session["mime"]),
            "Content-Length": str(len(body)),
            "Content-Range": content_range,
            "User-Agent": USER_AGENT,
        }
        status_code, response_headers, raw = _http("PUT", str(session["url"]), headers=headers, data=body, timeout=180)
        if status_code == 401 and attempt == 0:
            last_error = DriveError("unauthorized", "Google sign-in expired. Press Connect Google Drive again.", 401)
            continue
        break
    if status_code == 401:
        raise last_error or DriveError("unauthorized", "Google sign-in expired. Press Connect Google Drive again.", 401)
    if status_code == 308:
        range_header = response_headers.get("range") or ""
        match = re.match(r"bytes=0-(\d+)", range_header)
        accepted = int(match.group(1)) + 1 if match else session["offset"]
        if accepted <= session["offset"]:
            raise DriveError(
                "upload_stalled",
                "Google Drive did not accept this part of the upload. Check the internet connection and try again.",
                502,
            )
        session["offset"] = min(accepted, size)
        return {"uploadId": upload_id, "done": False, "offset": session["offset"], "size": size}
    if 200 <= status_code < 300:
        parsed = _parse_json(raw)
        if not isinstance(parsed, dict) or not parsed.get("id"):
            raise DriveError(
                "upload_failed",
                "Google Drive finished the upload but did not confirm the file. Check Google Drive before trying again.",
                502,
            )
        file = _file_public(parsed, str(session["name"]), size)
        session["offset"] = size
        session["done"] = True
        session["file"] = file
        _audit_upload(settings, file, str(session["name"]))
        return {"uploadId": upload_id, "done": True, "offset": size, "size": size, "file": file}
    raise _google_error(status_code, _parse_json(raw), raw)


def upload_status(settings: Settings, upload_id: str) -> dict:
    with _LOCK:
        session = _UPLOADS.get(upload_id)
    if session is None:
        raise DriveError("upload_expired", "This upload session has expired. Choose the file again.", 404)
    return {
        "uploadId": upload_id,
        "name": session["name"],
        "size": session["size"],
        "offset": session["offset"],
        "done": bool(session.get("done")),
        "file": session.get("file"),
        "folder": _folder_public({"id": session.get("folder_id") or ""}),
    }
