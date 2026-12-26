"""Remote access for Aurora over a Cloudflare tunnel.

Aurora is designed for a trusted home LAN with no login. A tunnel puts it on
the public internet, so requests that arrive through Cloudflare must carry the
remote key: the ``X-Aurora-Key`` header (Chronicle) or the ``aurora_key``
cookie (a web browser that entered the key once on the login page).

Local requests (direct LAN address, no Cloudflare headers) are untouched, so
the home experience stays the same. The tunnel script writes the URL and key
to ``<data_dir>/remote-access.json`` and the key is also read from the
``AURORA_REMOTE_KEY`` environment variable.
"""

from __future__ import annotations

import hmac
import html
import json
import os
from pathlib import Path
from urllib.parse import parse_qs

from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from starlette.requests import Request

COOKIE_NAME = "aurora_key"
HEADER_NAME = "x-aurora-key"
LOGIN_PATH = "/remote-login"


def _state_file(settings) -> Path:
    override = (os.environ.get("AURORA_REMOTE_FILE") or "").strip()
    if override:
        return Path(override)
    return Path(settings.data_dir) / "remote-access.json"


def _read_file(settings) -> dict:
    try:
        payload = json.loads(_state_file(settings).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return payload if isinstance(payload, dict) else {}


def status(settings) -> dict:
    stored = _read_file(settings)
    key = (os.environ.get("AURORA_REMOTE_KEY") or str(stored.get("key") or "")).strip()
    url = (os.environ.get("AURORA_REMOTE_URL") or str(stored.get("url") or "")).strip().rstrip("/")
    provider = str(stored.get("provider") or ("cloudflare" if url else "")).strip()
    return {"enabled": bool(key), "url": url, "key": key, "provider": provider}


def public(settings) -> dict:
    """Safe to show without the key: whether remote access is ready and where."""
    state = status(settings)
    return {
        "enabled": state["enabled"],
        "configured": bool(state["enabled"] and state["url"]),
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


def guard(request: Request, settings) -> JSONResponse | HTMLResponse | None:
    """Return a refusal for remote traffic without the key, or None to pass."""
    if not request_is_remote(request):
        return None
    if request.url.path == LOGIN_PATH:
        return None
    state = status(settings)
    if not state["enabled"]:
        message = (
            "Remote access is not set up on Aurora yet. Run deploy/cloudflare-tunnel.sh on the Pi, "
            "then try again."
        )
        if _wants_json(request):
            return JSONResponse(
                {"error": {"code": "remote_not_configured", "message": message}},
                status_code=503,
                headers={"Cache-Control": "no-store"},
            )
        return _login_page(message, status_code=503)
    candidate = request.headers.get(HEADER_NAME) or request.cookies.get(COOKIE_NAME) or ""
    if valid_key(candidate, settings):
        return None
    message = "This Aurora link is protected. Enter the remote key to continue."
    if _wants_json(request):
        return JSONResponse(
            {"error": {"code": "remote_key_required", "message": message}},
            status_code=401,
            headers={"Cache-Control": "no-store", "WWW-Authenticate": "AuroraKey"},
        )
    return _login_page(message, status_code=401)


async def login(request: Request, settings) -> HTMLResponse | RedirectResponse:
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
    if not status(settings)["enabled"]:
        return _login_page("Remote access is not set up on Aurora yet.", status_code=503)
    if not valid_key(key, settings):
        return _login_page("That key is not correct. Check the remote key on the Pi and try again.", status_code=401)
    secure = request.headers.get("x-forwarded-proto", "").split(",")[0].strip() == "https"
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
