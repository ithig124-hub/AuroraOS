"""Chronicle auto-connect: status, device presence, revocation and status bar.

No real phone, LAN peer or network device is used. The monitor runs its own
background thread during these tests; probes to closed local ports fail fast.
"""

from __future__ import annotations

BASE = "/api/chronicle/v1"


def test_status_reports_waiting_with_pairing_info(client):
    response = client.get(f"{BASE}/status")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "waiting"
    assert body["connected"] is False
    assert "keeps looking" in body["message"].lower()
    assert body["apiBase"] == "/api/chronicle/v1"
    assert body["service"] == "chronicle"
    assert body["intervalSeconds"] >= 1
    assert body["attempts"] >= 1
    assert body["serverId"].startswith("aurora-")
    assert isinstance(body["urls"], list)
    assert body["pairing"]["required"] is False
    assert "invite code" in body["pairing"]["hint"].lower()


def test_pairing_connects_and_revoke_disconnects(client):
    pair = client.post(
        f"{BASE}/devices/pair",
        json={
            "inviteCode": "aurora",
            "deviceLabel": "Ithiel's phone",
            "platform": "android",
            "appVersion": "1.0.0",
        },
    )
    assert pair.status_code == 200
    device_id = pair.json()["deviceId"]

    status = client.get(f"{BASE}/status").json()
    assert status["connected"] is True
    assert status["status"] == "connected"
    assert status["mode"] == "device"
    assert status["device"]["label"] == "Ithiel's phone"
    assert "connected" in status["message"].lower()

    devices = client.get(f"{BASE}/devices").json()["devices"]
    assert len(devices) == 1
    assert devices[0]["id"] == device_id
    assert devices[0]["online"] is True
    assert devices[0]["lastSeenAt"]

    bar = client.get("/api/v1/status/bar").json()
    assert bar["chronicle"]["connected"] is True
    assert bar["chronicle"]["label"] == "Ithiel's phone"

    revoked = client.post(f"{BASE}/devices/{device_id}/revoke")
    assert revoked.status_code == 200
    assert revoked.json()["ok"] is True

    after = client.get(f"{BASE}/status").json()
    assert after["connected"] is False
    assert after["status"] == "waiting"
    assert after["paired"] is False
    assert client.get(f"{BASE}/devices").json()["devices"] == []

    missing = client.post(f"{BASE}/devices/{device_id}/revoke")
    assert missing.status_code == 404


def test_authenticated_phi_calls_keep_the_device_online(client):
    pair = client.post(
        f"{BASE}/devices/pair",
        json={"inviteCode": "any-code", "deviceLabel": "Pixel test"},
    ).json()
    token = pair["deviceToken"]
    headers = {"Authorization": f"Bearer {token}"}
    # An authenticated call is recorded as device activity.
    assert client.get(f"{BASE}/capabilities", headers=headers).status_code == 200
    devices = client.get(f"{BASE}/devices").json()["devices"]
    assert devices[0]["online"] is True
    # An unknown token is ignored rather than trusted.
    assert client.get(f"{BASE}/capabilities", headers={"Authorization": "Bearer nope"}).status_code == 200
    assert len(client.get(f"{BASE}/devices").json()["devices"]) == 1


def test_check_now_returns_fresh_status(client):
    response = client.post(f"{BASE}/status/check")
    assert response.status_code == 200
    body = response.json()
    assert body["checkedAt"]
    assert body["status"] in {"connected", "waiting"}


def test_status_bar_reports_time_wifi_battery_and_chronicle(client):
    bar = client.get("/api/v1/status/bar")
    assert bar.status_code == 200
    body = bar.json()
    assert body["time"].endswith("Z")
    assert body["epoch"] > 0
    assert body["timezone"]
    assert set(("connected", "kind", "address", "label")) <= set(body["wifi"])
    assert isinstance(body["wifi"]["connected"], bool)
    assert set(("present", "percent", "charging", "label")) <= set(body["battery"])
    assert body["chronicle"]["status"] in {"connected", "waiting"}
    assert body["chronicle"]["message"]


def test_pair_code_is_required_but_never_leaked(client, monkeypatch):
    monkeypatch.setenv("AURORA_CHRONICLE_PAIR_CODE", "secret-code")
    status = client.get(f"{BASE}/status").json()
    assert status["pairing"]["required"] is True
    assert "secret-code" not in str(status)
    wrong = client.post(f"{BASE}/devices/pair", json={"inviteCode": "nope", "deviceLabel": "x"})
    assert wrong.status_code == 401
    right = client.post(f"{BASE}/devices/pair", json={"inviteCode": "secret-code", "deviceLabel": "x"})
    assert right.status_code == 200


def test_status_endpoints_never_fail_when_the_link_breaks(client, monkeypatch):
    from aurora_services import chronicle_link

    def broken(*args, **kwargs):
        raise RuntimeError("probe exploded")

    monkeypatch.setattr(chronicle_link, "status_snapshot", broken)
    status = client.get(f"{BASE}/status")
    assert status.status_code == 200
    body = status.json()
    assert body["connected"] is False
    assert isinstance(body["devices"], list)
    assert isinstance(body["urls"], list)
    assert body["serverId"].startswith("aurora-")
    assert "keeps trying" in body["message"].lower() or "could not read" in body["message"].lower()

    bar = client.get("/api/v1/status/bar")
    assert bar.status_code == 200
    assert bar.json()["chronicle"]["status"] in {"connected", "waiting"}

    checked = client.post(f"{BASE}/status/check")
    assert checked.status_code == 200
    assert isinstance(checked.json().get("devices"), list)


def test_probe_health_rejects_non_http_answers_without_raising():
    import socket
    import threading

    from aurora_services import chronicle_link

    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    port = server.getsockname()[1]

    def serve():
        try:
            conn, _ = server.accept()
            conn.sendall(b"this is not http at all\r\n\r\n")
            conn.close()
        except OSError:
            pass
        finally:
            server.close()

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    assert chronicle_link._probe_health(f"http://127.0.0.1:{port}") is None
    thread.join(timeout=2)


def test_refresh_keeps_last_good_state_when_a_check_raises(client):
    from aurora_services import chronicle_link

    link = client.app.state.chronicle_link
    assert link is not None
    before = link.snapshot()
    original = link._run_once_locked  # noqa: SLF001
    try:
        link._run_once_locked = lambda: (_ for _ in ()).throw(RuntimeError("boom"))  # type: ignore[method-assign]
        after = link.refresh(force=True)
    finally:
        link._run_once_locked = original  # type: ignore[method-assign]
    assert after["connected"] == before["connected"]
    assert isinstance(after["devices"], list)
    assert client.get(f"{BASE}/status").status_code == 200


def test_public_status_tolerates_odd_shapes(client):
    from aurora_services import chronicle_link

    settings = client.app.state.settings
    result = chronicle_link.public_status(settings, {"devices": None, "urls": "bad", "attempts": "x"})
    assert isinstance(result["devices"], list)
    assert isinstance(result["urls"], list)
    assert result["apiBase"] == "/api/chronicle/v1"
    assert result["pairing"]["hint"]


def test_status_document_reports_wifi_discovery_details(client):
    body = client.get(f"{BASE}/status").json()
    discovery = body["discovery"]
    assert "_aurora._tcp" in discovery["services"]
    assert "_chronicle._tcp" in discovery["services"]
    assert discovery["port"] == 8788
    assert "homecloud.local" in discovery["hostnames"]
    assert isinstance(discovery["advertised"], bool)
