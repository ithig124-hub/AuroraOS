"""Remote access for Aurora over a Cloudflare tunnel.

Aurora is designed for a trusted home LAN with no login. A tunnel puts it on
the public internet, so requests that arrive through Cloudflare must carry the
remote key: the ``X-Aurora-Key`` header (Chronicle) or the ``aurora_key``
cookie (a web browser that entered the key once on the login page).

Local requests (direct LAN address, no Cloudflare headers) are untouched, so
the home experience stays the same. The tunnel setup writes the URL and key
to ``<data_dir>/remote-access.json``. The Remote Access page can also save the
Worker URL and key there and turn the tunnel on or off; turning it off creates
``<data_dir>/remote-access.off`` so remote requests are refused at once even
before the tunnel service stops.

The Cloudflare API token is used only by ``deploy/cloudflare-tunnel.sh`` for
the one-time Worker/KV deployment. Aurora never stores it. After setup the Pi
only stores the remote URL and key; no Cloudflare token is needed on the Pi.
"""

from __future__ import annotations

import hmac
import html
import json
import os
import re
import shutil
import ssl
import subprocess
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request as UrlRequest, urlopen

from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from starlette.requests import Request

COOKIE_NAME = "aurora_key"
HEADER_NAME = "x-aurora-key"
QUERY_NAME = "aurora_key"
LOGIN_PATH = "/remote-login"
REMOTE_SCRIPT_DEFAULT = "/usr/local/sbin/aurora-remote"
KEY_RE = re.compile(r"^[A-Za-z0-9_-]{16,128}$")
HOST_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?$")


def _state_file(settings) -> Path:
    override = (os.environ.get("AURORA_REMOTE_FILE") or "").strip()
    if override:
        return Path(override)
    return Path(settings.data_dir) / "remote-access.json"


def _disabled_file(settings) -> Path:
    override = (os.environ.get("AURORA_REMOTE_OFF_FILE") or "").strip()
    if override:
        return Path(override)
    state = _state_file(settings)
    return state.with_name("remote-access.off")


def _read_file(settings) -> dict:
    try:
        payload = json.loads(_state_file(settings).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _write_state_file(settings, payload: dict) -> None:
    path = _state_file(settings)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.new-{os.getpid()}")
    tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, path)


def is_disabled(settings) -> bool:
    try:
        return _disabled_file(settings).exists()
    except OSError:
        return False


def status(settings) -> dict:
    stored = _read_file(settings)
    disabled = is_disabled(settings)
    # A key or URL saved by the Remote Access page wins over an old environment
    # value; the environment stays as the fallback for older setups and tests.
    key = (str(stored.get("key") or "") or os.environ.get("AURORA_REMOTE_KEY") or "").strip()
    url = (str(stored.get("url") or "") or os.environ.get("AURORA_REMOTE_URL") or "").strip().rstrip("/")
    provider = str(stored.get("provider") or ("cloudflare" if url else "")).strip()
    has_credentials = bool(key and url)
    enabled = bool(key) and not disabled
    return {
        "enabled": enabled,
        "configured": has_credentials and not disabled,
        "has_credentials": has_credentials,
        "disabled": disabled,
        "url": url,
        "key": key,
        "provider": provider,
    }


def public(settings) -> dict:
    """Safe to show without the key: whether remote access is ready and where."""
    state = status(settings)
    return {
        "enabled": state["enabled"],
        "configured": state["configured"],
        "disabled": state["disabled"],
        "url": state["url"],
        "provider": state["provider"],
    }


def pairing_info(settings) -> dict:
    """Remote URL and key for a device that has just paired on the LAN."""
    state = status(settings)
    return {"remoteUrl": state["url"], "remoteKey": state["key"] if state["enabled"] else ""}


def request_is_remote(request: Request) -> bool:
    headers = request.headers
    if headers.get("x-aurora-remote"):
        return True
    if headers.get("cf-connecting-ip") or headers.get("cf-ray"):
        return True
    return False


def valid_key(candidate: str, settings) -> bool:
    expected = status(settings).get("key") or ""
    candidate = (candidate or "").strip()
    if not expected or not candidate:
        return False
    return hmac.compare_digest(candidate.encode("utf-8"), expected.encode("utf-8"))


def candidate_key(connection) -> str:
    """The key presented by a request: header, session cookie or query value."""
    headers = connection.headers
    cookies = getattr(connection, "cookies", None)
    query = getattr(connection, "query_params", None)
    value = headers.get(HEADER_NAME)
    if not value and cookies is not None:
        value = cookies.get(COOKIE_NAME)
    if not value and query is not None:
        value = query.get(QUERY_NAME, "")
    return (value or "").strip()


def validate_url(value: str) -> str:
    raw = (value or "").strip()
    if not raw or len(raw) > 250:
        raise ValueError("Type the https address of your Aurora remote Worker, for example https://aurora-home.example.workers.dev.")
    try:
        parsed = urlsplit(raw)
        port = parsed.port
    except ValueError:
        raise ValueError("That remote address is not a valid https address.") from None
    if parsed.scheme != "https":
        raise ValueError("The remote address must start with https://.")
    host = (parsed.hostname or "").lower()
    if not host or "." not in host or not HOST_RE.match(host):
        raise ValueError("Type a public https hostname, for example https://aurora-home.example.workers.dev.")
    if parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.path not in ("", "/"):
        raise ValueError("Use only the https address, with no path, query or sign-in details.")
    if port is not None and not (1 <= port <= 65535):
        raise ValueError("The remote address has an invalid port.")
    return f"https://{host}" + (f":{port}" if port else "")


def validate_key(value: str) -> str:
    key = (value or "").strip()
    if not KEY_RE.match(key):
        raise ValueError("The remote key must be 16 to 128 letters, digits, dash or underscore characters.")
    return key


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def write_config(settings, url: str, key: str, provider: str = "") -> dict:
    """Save the Worker URL and remote key, and turn remote access on."""
    clean_url = validate_url(url)
    clean_key = validate_key(key)
    if not provider:
        provider = "cloudflare-worker" if clean_url.endswith(".workers.dev") else "cloudflare-tunnel"
    _write_state_file(
        settings,
        {
            "url": clean_url,
            "key": clean_key,
            "provider": provider,
            "updatedAt": _now(),
        },
    )
    try:
        _disabled_file(settings).unlink(missing_ok=True)
    except OSError:
        pass
    return status(settings)


def set_enabled(settings, enabled: bool) -> dict:
    """Turn remote access on (needs saved URL and key) or off."""
    if enabled:
        state = status(settings)
        if not state["has_credentials"]:
            raise ValueError("Connect this Pi to the Cloudflare Worker first: save the remote address and remote key.")
        try:
            _disabled_file(settings).unlink(missing_ok=True)
        except OSError:
            pass
    else:
        path = _disabled_file(settings)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"disabled {_now()}\n", encoding="utf-8")
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    return status(settings)


def apply_bin() -> str:
    return (os.environ.get("AURORA_REMOTE_APPLY_BIN") or REMOTE_SCRIPT_DEFAULT).strip() or REMOTE_SCRIPT_DEFAULT


def _remote_sudo_bin() -> str:
    return (
        os.environ.get("AURORA_REMOTE_SUDO_BIN")
        or os.environ.get("AURORA_TERMINAL_SUDO_BIN")
        or shutil.which("sudo")
        or "/usr/bin/sudo"
    ).strip()


def apply_tunnel(settings, timeout: int = 180) -> dict:
    """Ask the narrow root helper to start or stop the cloudflared tunnel.

    The Cloudflare API token is not used here and is never stored on the Pi.
    The helper only reads the saved URL/key and a local off flag.
    """
    binary = Path(apply_bin())
    if not binary.is_file() or not os.access(binary, os.X_OK):
        return {
            "ok": False,
            "available": False,
            "message": "The remote access helper is not installed yet. Finish the 1.0.16 update first.",
        }
    sudo = _remote_sudo_bin()
    try:
        result = subprocess.run(
            [sudo, "-n", str(binary)],
            capture_output=True,
            text=True,
            timeout=timeout,
            shell=False,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return {
            "ok": False,
            "available": True,
            "exit_code": -1,
            "message": "The tunnel command took too long. Check journalctl -u aurora-tunnel on the Pi.",
        }
    except OSError as exc:
        return {
            "ok": False,
            "available": True,
            "exit_code": -1,
            "message": f"The tunnel command could not start: {exc}",
        }
    output = (result.stderr or result.stdout or "").strip()
    return {
        "ok": result.returncode == 0,
        "available": True,
        "exit_code": result.returncode,
        "message": "Remote access tunnel applied." if result.returncode == 0 else (output[-300:] or f"The helper stopped with exit code {result.returncode}."),
    }


def tunnel_active() -> bool | None:
    """Best-effort reading of aurora-tunnel.service; None means unknown."""
    tool = shutil.which("systemctl")
    if not tool:
        return None
    try:
        result = subprocess.run(
            [tool, "is-active", "aurora-tunnel.service"],
            capture_output=True,
            text=True,
            timeout=2,
            shell=False,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return (result.stdout or "").strip() == "active" or result.returncode == 0


def verify_public(settings, timeout: int = 60, interval: float = 2.0) -> dict:
    """Check that the saved https bridge address answers through Cloudflare.

    Polls the public /api/chronicle/v1/health route with the saved remote key.
    The tunnel may need a few seconds after a restart to register its quick
    tunnel with the Worker, so this retries until the timeout. The key is
    never returned in the result or the message.
    """
    state = status(settings)
    url = state.get("url") or ""
    key = state.get("key") or ""
    if not state.get("enabled") or not url or not key:
        return {
            "ok": False,
            "url": url,
            "attempts": 0,
            "elapsed_seconds": 0.0,
            "message": "Remote access is not saved and turned on in Aurora yet.",
        }
    endpoint = url.rstrip("/") + "/api/chronicle/v1/health"
    started = time.monotonic()
    deadline = started + max(1, int(timeout))
    attempts = 0
    last_message = "The https link did not answer yet."
    last_status = 0
    context = ssl.create_default_context()
    while True:
        attempts += 1
        remaining = max(1.0, deadline - time.monotonic())
        request = UrlRequest(
            endpoint,
            headers={
                "X-Aurora-Key": key,
                "Accept": "application/json",
                "User-Agent": "Aurora-bridge-check/1.0",
            },
        )
        try:
            with urlopen(request, timeout=min(15.0, remaining), context=context) as response:  # noqa: S310 - saved https URL
                raw = response.read(65536)
                last_status = response.status
                try:
                    payload = json.loads(raw.decode("utf-8", "replace"))
                except ValueError:
                    payload = {}
                if isinstance(payload, dict) and payload.get("status") == "ok" and payload.get("service") == "chronicle":
                    return {
                        "ok": True,
                        "url": url,
                        "status_code": last_status,
                        "server_id": str(payload.get("serverId") or ""),
                        "attempts": attempts,
                        "elapsed_seconds": round(time.monotonic() - started, 1),
                        "message": "The https link answered through Cloudflare and reached Aurora.",
                    }
                last_message = "The https link answered, but not with Aurora's Chronicle health reply."
        except HTTPError as exc:
            last_status = exc.code
            detail = ""
            try:
                body = exc.read(16384).decode("utf-8", "replace")
                parsed = json.loads(body)
                detail = str((parsed.get("error") or {}).get("message") or "")
            except Exception:  # noqa: BLE001 - the status code is enough
                detail = ""
            if exc.code == 401:
                last_message = "The Worker or Aurora refused the bridge key (HTTP 401). Check that the saved key matches the Worker."
            elif exc.code == 503:
                last_message = detail or "Aurora is not reachable through the tunnel yet (HTTP 503)."
            else:
                last_message = detail or f"The https link answered HTTP {exc.code}."
        except (URLError, OSError, ssl.SSLError) as exc:
            reason = getattr(exc, "reason", exc)
            last_message = f"The https link could not be reached yet: {reason}"
        if time.monotonic() >= deadline:
            return {
                "ok": False,
                "url": url,
                "status_code": last_status,
                "attempts": attempts,
                "elapsed_seconds": round(time.monotonic() - started, 1),
                "message": last_message[:300],
            }
        time.sleep(min(interval, max(0.0, deadline - time.monotonic())))


def admin_status(settings) -> dict:
    """Everything the Remote Access page needs. The caller already has access."""
    state = status(settings)
    binary = Path(apply_bin())
    return {
        **state,
        "tunnel_active": tunnel_active(),
        "apply_available": binary.is_file() and os.access(binary, os.X_OK),
        "remote_login_path": LOGIN_PATH,
        "workers_dev": state["url"].endswith(".workers.dev"),
        "no_token_needed": True,
    }


def _wants_json(request: Request) -> bool:
    path = request.url.path
    if path.startswith(("/api/", "/aether/")):
        return True
    accept = request.headers.get("accept", "")
    return "application/json" in accept and "text/html" not in accept


def _login_page(message: str = "", status_code: int = 401) -> HTMLResponse:
    note = (
        f"<p style='color:#ffb4a2;margin:0 0 14px'>{html.escape(message)}</p>"
        if message
        else ""
    )
    body = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Aurora remote access</title>
<style>
body{{margin:0;min-height:100vh;display:grid;place-items:center;background:#07110f;color:#dcefe8;
font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif}}
main{{width:min(420px,90vw);background:#0d1b18;border:1px solid #1d3a33;border-radius:18px;padding:28px}}
h1{{font-size:1.35rem;margin:0 0 8px}} p{{line-height:1.5;color:#9fc3b8}}
input{{width:100%;box-sizing:border-box;padding:12px 14px;border-radius:12px;border:1px solid #24463e;
background:#07110f;color:#dcefe8;font-size:1rem;margin:10px 0 14px}}
button{{width:100%;padding:12px 14px;border-radius:12px;border:0;background:#3ddc97;color:#06231a;
font-weight:600;font-size:1rem;cursor:pointer}}
</style></head>
<body><main><h1>Aurora remote access</h1>
<p>Enter the remote key from the Aurora tunnel setup on the Pi. This device will stay signed in.</p>
{note}
<form method="post" action="{LOGIN_PATH}">
<input type="password" name="key" autocomplete="current-password" placeholder="Remote key" autofocus required>
<button type="submit">Open Aurora</button>
</form></main></body></html>"""
    return HTMLResponse(body, status_code=status_code, headers={"Cache-Control": "no-store"})


def _remote_refusal(settings, request: Request, wants_json: bool) -> JSONResponse | HTMLResponse:
    state = status(settings)
    if state["disabled"]:
        code = "remote_disabled"
        message = "Remote access is turned off in Aurora. Turn it on from the Remote Access page on the home network."
        status_code = 503
    else:
        code = "remote_not_configured"
        message = (
            "Remote access is not set up on Aurora yet. Run deploy/cloudflare-tunnel.sh on the Pi, "
            "then try again."
        )
        status_code = 503
    if wants_json:
        return JSONResponse(
            {"error": {"code": code, "message": message}},
            status_code=status_code,
            headers={"Cache-Control": "no-store"},
        )
    return _login_page(message, status_code=status_code)


def guard(request: Request, settings) -> JSONResponse | HTMLResponse | None:
    """Return a refusal for remote traffic without the key, or None to pass."""
    if not request_is_remote(request):
        return None
    if request.url.path == LOGIN_PATH:
        return None
    state = status(settings)
    if state["disabled"] or not state["enabled"]:
        return _remote_refusal(settings, request, _wants_json(request))
    if valid_key(candidate_key(request), settings):
        return None
    message = "This Aurora link is protected. Enter the remote key to continue."
    if _wants_json(request):
        return JSONResponse(
            {"error": {"code": "remote_key_required", "message": message}},
            status_code=401,
            headers={"Cache-Control": "no-store", "WWW-Authenticate": "AuroraKey"},
        )
    return _login_page(message, status_code=401)


async def login(request: Request, settings) -> HTMLResponse | RedirectResponse | JSONResponse:
    """GET shows the key form; POST sets the signed-in cookie."""
    if request.method == "GET":
        return _login_page("", status_code=200)
    raw = (await request.body()).decode("utf-8", errors="replace")
    key = ""
    if "application/json" in request.headers.get("content-type", ""):
        try:
            key = str((json.loads(raw) or {}).get("key") or "")
        except (ValueError, AttributeError):
            key = ""
    else:
        key = (parse_qs(raw).get("key") or [""])[0]
    key = key.strip() or request.query_params.get("key", "").strip()
    state = status(settings)
    if state["disabled"]:
        return _login_page(
            "Remote access is turned off in Aurora. Turn it on from the Remote Access page on the home network.",
            status_code=503,
        )
    if not state["enabled"]:
        return _login_page("Remote access is not set up on Aurora yet.", status_code=503)
    if not valid_key(key, settings):
        return _login_page("That key is not correct. Check the remote key on the Pi and try again.", status_code=401)
    secure = request_is_remote(request) or request.headers.get("x-forwarded-proto", "").split(",")[0].strip() == "https"
    if request.headers.get("accept", "").startswith("application/json") or "application/json" in request.headers.get(
        "content-type", ""
    ):
        response: HTMLResponse | JSONResponse = JSONResponse({"ok": True})
    else:
        response = RedirectResponse("/", status_code=303)
    response.set_cookie(
        COOKIE_NAME,
        key,
        max_age=365 * 24 * 3600,
        httponly=True,
        secure=secure,
        samesite="lax",
        path="/",
    )
    return response
