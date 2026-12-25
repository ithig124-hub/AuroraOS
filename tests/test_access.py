"""This build has no login: every request is the local administrator."""

from __future__ import annotations

import base64
import hashlib
import re


def test_status_reports_open_local_access(client):
    response = client.get("/api/v1/status")
    assert response.status_code == 200
    body = response.json()
    assert body["user"]["role"] == "admin"
    assert body["access"]["login"] is False
    assert "set-cookie" not in response.headers


def test_writes_need_no_cookie_or_token(client):
    assert client.get("/api/v1/system/summary").status_code == 200
    made = client.post(
        "/api/v1/files/mkdir",
        json={"root_id": "library", "path": "", "name": "OpenAccess"},
    )
    assert made.status_code == 200, made.text
    listing = client.get("/api/v1/files/list", params={"root_id": "library", "path": ""})
    assert listing.status_code == 200
    assert any(entry["name"] == "OpenAccess" for entry in listing.json()["entries"])


def test_login_endpoints_no_longer_exist(client):
    for path in (
        "/api/v1/auth/status",
        "/api/v1/auth/login",
        "/api/v1/auth/setup",
        "/api/v1/auth/logout",
        "/api/v1/auth/password",
    ):
        status = client.get(path).status_code if path.endswith("status") else client.post(path, json={}).status_code
        assert status in {404, 405}, f"{path} returned {status}"


def test_startpage_is_served_with_a_policy_of_its_own(client):
    """Aether is framed by Aurora, and its inline script is hashed, not allowed."""
    response = client.get("/aether/")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert response.headers["x-frame-options"] == "SAMEORIGIN"
    # A cached copy would keep the headers it was stored with, so a changed
    # policy could never reach the browser.
    assert response.headers["cache-control"] == "no-store"

    policy = response.headers["content-security-policy"]
    assert "frame-ancestors 'self'" in policy
    assert "object-src 'none'" in policy
    assert "'unsafe-eval'" not in policy
    assert "'unsafe-inline'" not in policy.split("script-src")[1].split(";")[0]

    # Every inline script in the served document has to be named by its hash:
    # the hash is what lets script-src stay at 'self'.
    inline = re.findall(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", response.text, re.DOTALL | re.IGNORECASE)
    assert inline, "the bundled startpage is expected to ship one inline script"
    for body in inline:
        digest = base64.b64encode(hashlib.sha256(body.encode("utf-8")).digest()).decode("ascii")
        assert f"'sha256-{digest}'" in policy


def test_aurora_itself_stays_unframeable(client):
    response = client.get("/")
    assert response.headers["x-frame-options"] == "DENY"
    assert "frame-ancestors 'none'" in response.headers["content-security-policy"]


def test_startpage_backend_paths_answer_without_data(client):
    """Aether's optional sync and finance backend is absent, and says so.

    It must never receive Aurora's SPA HTML: Aether would take it for data.
    """
    for path in (
        "/aether/undefined/api/settings/device-id",
        "/aether/undefined/api/crypto/prices",
        "/aether/undefined/api/stocks/quote",
        "/aether/undefined/api/fx/rates",
    ):
        response = client.get(path)
        assert response.status_code == 200, path
        assert response.json() == {}, path
        assert response.headers["content-type"].startswith("application/json"), path
    written = client.put("/aether/undefined/api/settings/device-id", json={"data": {}})
    assert written.status_code == 200
    assert written.json() == {}


def test_cross_origin_write_is_rejected(client):
    response = client.post(
        "/api/v1/files/mkdir",
        json={"root_id": "library", "path": "", "name": "FromElsewhere"},
        headers={"Origin": "https://evil.example"},
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "cross_origin"
