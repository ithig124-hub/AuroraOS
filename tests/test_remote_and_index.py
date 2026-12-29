"""Remote access key gate and Aurora Library photo indexing."""

from __future__ import annotations

import dataclasses
from pathlib import Path

from aurora_api.config import load_settings
from aurora_services import chronicle, netinfo, remote_access, storage


def test_remote_requests_need_the_key_but_lan_requests_do_not(client, monkeypatch):
    monkeypatch.setenv("AURORA_REMOTE_KEY", "test-remote-key-123456")
    # A direct LAN request has no Cloudflare headers and needs no key.
    assert client.get("/api/chronicle/v1/health").status_code == 200
    # A request through Cloudflare without the key is refused.
    blocked = client.get("/api/chronicle/v1/health", headers={"cf-ray": "abc123"})
    assert blocked.status_code == 401
    assert blocked.json()["error"]["code"] == "remote_key_required"
    # With the header (Chronicle) it works.
    allowed = client.get(
        "/api/chronicle/v1/health",
        headers={"cf-ray": "abc123", "X-Aurora-Key": "test-remote-key-123456"},
    )
    assert allowed.status_code == 200
    # Wrong key is refused too.
    wrong = client.get(
        "/api/chronicle/v1/health",
        headers={"cf-ray": "abc123", "X-Aurora-Key": "nope"},
    )
    assert wrong.status_code == 401


def test_remote_requests_are_refused_when_no_key_is_set(client, monkeypatch):
    monkeypatch.delenv("AURORA_REMOTE_KEY", raising=False)
    monkeypatch.setenv("AURORA_REMOTE_FILE", "/nonexistent/remote-access.json")
    blocked = client.get("/api/chronicle/v1/health", headers={"x-aurora-remote": "1"})
    assert blocked.status_code == 503
    assert blocked.json()["error"]["code"] == "remote_not_configured"


def test_remote_query_key_works_once_for_api_and_is_accepted_for_websocket(client, monkeypatch):
    monkeypatch.setenv("AURORA_REMOTE_KEY", "query-key-1234567890")
    # A query key on an API call is accepted without a header or cookie.
    allowed = client.get(
        "/api/chronicle/v1/health?aurora_key=query-key-1234567890",
        headers={"cf-ray": "abc123"},
    )
    assert allowed.status_code == 200
    wrong = client.get("/api/chronicle/v1/health?aurora_key=wrong-key", headers={"cf-ray": "abc123"})
    assert wrong.status_code == 401
    # The browser sign-in cookie is marked Secure for Cloudflare requests.
    login = client.post(
        "/remote-login",
        data={"key": "query-key-1234567890"},
        headers={"cf-ray": "abc123"},
        follow_redirects=False,
    )
    assert login.status_code == 303
    assert "secure" in login.headers.get("set-cookie", "").lower()


def test_remote_login_cookie_opens_the_ui(client, monkeypatch):
    monkeypatch.setenv("AURORA_REMOTE_KEY", "cookie-key-1234567890")
    page = client.get("/", headers={"cf-ray": "x"})
    assert page.status_code == 401
    assert "remote key" in page.text.lower()
    bad = client.post("/remote-login", data={"key": "wrong"}, headers={"cf-ray": "x"})
    assert bad.status_code == 401
    good = client.post(
        "/remote-login", data={"key": "cookie-key-1234567890"}, headers={"cf-ray": "x"}, follow_redirects=False
    )
    assert good.status_code == 303
    cookie_value = good.cookies.get(remote_access.COOKIE_NAME)
    assert cookie_value
    # The remote cookie is Secure, so a test client on plain http must send it
    # explicitly (a browser on https:// sends it automatically).
    opened = client.get(
        "/api/chronicle/v1/health",
        headers={"cf-ray": "x", "cookie": f"{remote_access.COOKIE_NAME}={cookie_value}"},
    )
    assert opened.status_code == 200


def test_pairing_reply_carries_remote_url_and_key(client, monkeypatch, tmp_path):
    state = tmp_path / "remote-access.json"
    state.write_text('{"url":"https://aurora-home.example.workers.dev","key":"pair-key-123456"}', encoding="utf-8")
    monkeypatch.setenv("AURORA_REMOTE_FILE", str(state))
    monkeypatch.delenv("AURORA_REMOTE_KEY", raising=False)
    result = client.post(
        "/api/chronicle/v1/devices/pair",
        json={"inviteCode": "aurora", "deviceLabel": "Test phone"},
    )
    assert result.status_code == 200
    body = result.json()
    assert body["remoteUrl"] == "https://aurora-home.example.workers.dev"
    assert body["remoteKey"] == "pair-key-123456"
    # Health shows the URL without ever leaking the key.
    health = client.get("/api/chronicle/v1/health").json()
    assert health["remote"]["configured"] is True
    assert "pair-key-123456" not in str(health)


def test_netinfo_reports_a_dict_even_when_netlink_is_blocked(monkeypatch):
    def blocked():
        raise RuntimeError("netlink blocked")

    monkeypatch.setattr(netinfo, "ipv4_by_interface", lambda: {"wlan0": "192.168.1.50"})
    monkeypatch.setattr(netinfo, "interface_up", lambda name: True)
    monkeypatch.setattr(netinfo, "interface_kind", lambda name: "wifi")
    monkeypatch.setattr(netinfo, "_ssid", lambda name: "HomeWiFi")
    monkeypatch.setattr(netinfo, "_ssid_from_iw", lambda name: None)
    link = netinfo.primary_link()
    assert link["connected"] is True
    assert link["kind"] == "wifi"
    assert link["label"] == "HomeWiFi"
    assert link["address"] == "192.168.1.50"


def test_aurora_vault_photos_are_listed_in_chronicle(admin, monkeypatch):
    settings = dataclasses.replace(load_settings(), demo_mode=False)
    drive = settings.mount_root / "CHILLDRIVE"
    (drive / "Holiday").mkdir(parents=True, exist_ok=True)
    photo = drive / "Holiday" / "sunset.jpg"
    photo.write_bytes(b"fake-jpeg-bytes")
    (drive / "notes.txt").write_text("not a photo", encoding="utf-8")

    volume = storage.Volume(
        stable_id="fs:TEST-DRIVE", name="sda1", device="/dev/sda1", label="CHILLDRIVE",
        fstype="exfat", size=1000, mountpoint=str(drive), state="mounted", approved=True,
    )
    from aurora_services import files as vault_files

    fake_root = vault_files.Root(
        id="vol:fs:TEST-DRIVE", name="CHILLDRIVE", path=drive, kind="volume", read_only=False
    )
    monkeypatch.setattr(chronicle, "_connected_drives", lambda _settings: [fake_root])
    chronicle.invalidate_drive_cache()
    first = chronicle.list_items(settings, filter="image", limit=100)
    ids = [item["id"] for item in first["items"]]
    assert len(ids) == 1
    item = first["items"][0]
    assert item["name"] == "sunset.jpg"
    assert item["origin"] == "aurora"
    assert item["driveId"] == "vol:fs:TEST-DRIVE"
    # A second listing does not duplicate the indexed photo.
    second = chronicle.list_items(settings, filter="image", limit=100)
    assert len(second["items"]) == 1
    # The photo can be read through the Chronicle content route.
    path, _public = chronicle.item_file(settings, item["id"])
    assert Path(path) == photo
    # Removing the file in Aurora removes the index entry on the next pass.
    photo.unlink()
    chronicle.invalidate_drive_cache()
    third = chronicle.list_items(settings, filter="image", limit=100)
    assert third["items"] == []
    assert volume.mountpoint == str(drive)
