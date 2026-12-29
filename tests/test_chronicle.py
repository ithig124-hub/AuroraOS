"""Chronicle v1 API tests: pairing, chunked upload, verification, listing,
albums, folders, tags and trash. No real device or network is used."""

from __future__ import annotations

import hashlib
import io
import time

import pytest
from PIL import Image

from aurora_api import db as db_mod
from aurora_api.config import load_settings
from aurora_services import storage

BASE = "/api/chronicle/v1"


def _volume(settings, label: str, stable_id: str, *, mount_name: str | None = None,
            read_only: bool = False) -> storage.Volume:
    mount = settings.mount_root / (mount_name or label)
    mount.mkdir(parents=True, exist_ok=True)
    return storage.Volume(
        stable_id=stable_id,
        name="sd1",
        device="/dev/sd1",
        label=label,
        fstype="vfat",
        mountpoint=str(mount),
        state="read-only" if read_only else "mounted",
        read_only=read_only,
        removable=True,
        hotplug=True,
        approved=True,
    )


@pytest.fixture(autouse=True)
def connected_chilldrive(client, monkeypatch):
    """Every upload test has a mounted CHILLDRIVE, the same way the Pi has."""
    settings = load_settings()
    volume = _volume(settings, "CHILLDRIVE", "fs:CHILL-0001")
    monkeypatch.setattr(storage, "discover", lambda *args, **kwargs: [volume])
    return {"mount": settings.mount_root / "CHILLDRIVE", "volume": volume, "id": "vol:fs:CHILL-0001"}


def _png_bytes() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (64, 48), (20, 120, 110)).save(buffer, format="PNG")
    return buffer.getvalue()


def _start_upload(client, name: str, data: bytes, *, parent_id: str | None = None,
                  mime: str = "application/octet-stream", idem: str = "idem-1",
                  sha: str | None = None, drive_id: str | None = None) -> dict:
    body = {
        "name": name,
        "parentId": parent_id,
        "sizeBytes": len(data),
        "mimeType": mime,
        "sha256": sha or hashlib.sha256(data).hexdigest(),
        "idempotencyKey": idem,
    }
    if drive_id is not None:
        body["driveId"] = drive_id
    response = client.post(f"{BASE}/uploads", json=body)
    assert response.status_code == 200, response.text
    return response.json()


def _upload_all(client, data: bytes, *, chunk: int = 7, **kwargs) -> str:
    session = _start_upload(client, kwargs.pop("name", "photo.png"), data, **kwargs)
    upload_id = session["uploadId"]
    offset = 0
    while offset < len(data):
        part = data[offset:offset + chunk]
        response = client.put(
            f"{BASE}/uploads/{upload_id}/chunk",
            params={"offset": offset},
            content=part,
            headers={"Content-Type": "application/octet-stream",
                     "Content-Range": f"bytes {offset}-{offset + len(part) - 1}/*"},
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["acknowledgedOffset"] == offset + len(part)
        offset += len(part)
    return upload_id


def test_health_and_capabilities(client):
    health = client.get(f"{BASE}/health")
    assert health.status_code == 200
    body = health.json()
    assert body["status"] == "ok"
    assert body["service"] == "chronicle"
    assert body["apiVersion"] == "v1"
    assert body["serverId"].startswith("aurora-")

    caps = client.get(f"{BASE}/capabilities")
    assert caps.status_code == 200
    data = caps.json()
    assert data["serverId"] == body["serverId"]
    assert data["chunkLimitBytes"] == 4 * 1024 * 1024
    assert data["quotaBytes"] > 0 and data["freeBytes"] > 0
    assert "upload" in data["features"]


def test_pair_issues_a_device_token(client):
    response = client.post(
        f"{BASE}/devices/pair",
        json={"inviteCode": "aurora", "deviceLabel": "Ithiel's phone",
              "platform": "android", "appVersion": "1.0.0"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["deviceId"].startswith("dev-")
    assert len(body["deviceToken"]) >= 20
    assert body["serverId"].startswith("aurora-")
    assert body["serverName"] == "AuroraOS"

    blank = client.post(f"{BASE}/devices/pair", json={"inviteCode": "", "deviceLabel": "x"})
    assert blank.status_code == 400
    assert blank.json()["error"]["code"] == "invite_required"


def test_pair_code_can_be_required(client, monkeypatch):
    monkeypatch.setenv("AURORA_CHRONICLE_PAIR_CODE", "secret-code")
    wrong = client.post(f"{BASE}/devices/pair", json={"inviteCode": "nope", "deviceLabel": "x"})
    assert wrong.status_code == 401
    assert wrong.json()["error"]["code"] == "invalid_invite"
    right = client.post(f"{BASE}/devices/pair", json={"inviteCode": "secret-code", "deviceLabel": "x"})
    assert right.status_code == 200


def test_chunked_upload_is_verified_and_listed(client):
    data = b"hello chronicle " * 10
    upload_id = _upload_all(client, data, idem="idem-verify")
    status = client.get(f"{BASE}/uploads/{upload_id}")
    assert status.json()["acknowledgedOffset"] == len(data)

    commit = client.post(f"{BASE}/uploads/{upload_id}/commit")
    assert commit.status_code == 200, commit.text
    result = commit.json()
    assert result["verified"] is True
    assert result["itemId"].startswith("itm-")
    assert result["sha256"] == hashlib.sha256(data).hexdigest()
    assert result["sizeBytes"] == len(data)

    # Commit is idempotent and reports the same verified item.
    again = client.post(f"{BASE}/uploads/{upload_id}/commit").json()
    assert again["itemId"] == result["itemId"] and again["verified"] is True

    page = client.get(f"{BASE}/items").json()
    assert page["nextCursor"] is None
    assert len(page["items"]) == 1
    item = page["items"][0]
    assert item["id"] == result["itemId"]
    assert item["name"] == "photo.png"
    assert item["type"] == "file"
    assert item["verified"] is True
    assert item["hash"] == result["sha256"]
    assert item["parentId"] is None
    assert item["revision"] == 1
    assert item["tags"] == []

    content = client.get(f"{BASE}/items/{item['id']}/content")
    assert content.status_code == 200
    assert content.content == data


def test_checksum_mismatch_is_not_accepted(client):
    data = b"real bytes"
    upload_id = _upload_all(client, data, idem="idem-bad", sha="0" * 64)
    response = client.post(f"{BASE}/uploads/{upload_id}/commit")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "checksum_mismatch"
    assert client.get(f"{BASE}/items").json()["items"] == []
    # A failed upload cannot be committed later.
    retry = client.post(f"{BASE}/uploads/{upload_id}/commit")
    assert retry.status_code == 409


def test_idempotent_start_returns_same_session(client):
    data = b"same file"
    first = _start_upload(client, "a.txt", data, idem="same-key")
    second = _start_upload(client, "a.txt", data, idem="same-key")
    assert first["uploadId"] == second["uploadId"]


def test_chunk_offset_incomplete_and_size_errors(client):
    data = b"0123456789"
    session = _start_upload(client, "a.bin", data, idem="idem-errors")
    upload_id = session["uploadId"]

    bad_offset = client.put(f"{BASE}/uploads/{upload_id}/chunk", params={"offset": 5}, content=b"x")
    assert bad_offset.status_code == 409
    assert bad_offset.json()["error"]["code"] == "offset_mismatch"

    incomplete = client.post(f"{BASE}/uploads/{upload_id}/commit")
    assert incomplete.status_code == 409
    assert incomplete.json()["error"]["code"] == "incomplete_upload"

    too_much = client.put(f"{BASE}/uploads/{upload_id}/chunk", params={"offset": 0}, content=b"x" * 11)
    assert too_much.status_code == 413

    ok = client.put(f"{BASE}/uploads/{upload_id}/chunk", params={"offset": 0}, content=data)
    assert ok.status_code == 200
    assert client.post(f"{BASE}/uploads/{upload_id}/commit").status_code == 200

    # A closed session refuses more bytes.
    closed = client.put(f"{BASE}/uploads/{upload_id}/chunk", params={"offset": 10}, content=b"x")
    assert closed.status_code == 409


def test_thumbnail_is_generated_for_images_only(client):
    image = _png_bytes()
    upload_id = _upload_all(client, image, name="shot.png", mime="image/png", idem="idem-png")
    item_id = client.post(f"{BASE}/uploads/{upload_id}/commit").json()["itemId"]

    thumb = client.get(f"{BASE}/items/{item_id}/thumbnail")
    assert thumb.status_code == 200
    assert thumb.headers["content-type"] == "image/jpeg"
    assert thumb.content[:2] == b"\xff\xd8"

    text_upload = _upload_all(client, b"plain text", name="note.txt", mime="text/plain", idem="idem-txt")
    text_id = client.post(f"{BASE}/uploads/{text_upload}/commit").json()["itemId"]
    missing = client.get(f"{BASE}/items/{text_id}/thumbnail")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "thumbnail_unavailable"


def test_photo_filter_and_search(client):
    png = _png_bytes()
    up = _upload_all(client, png, name="beach.png", mime="image/png", idem="idem-beach")
    client.post(f"{BASE}/uploads/{up}/commit")
    up2 = _upload_all(client, b"note text", name="receipt.txt", mime="text/plain", idem="idem-receipt")
    client.post(f"{BASE}/uploads/{up2}/commit")

    images = client.get(f"{BASE}/items", params={"filter": "image"}).json()["items"]
    assert [item["name"] for item in images] == ["beach.png"]
    videos = client.get(f"{BASE}/items", params={"filter": "video"}).json()["items"]
    assert videos == []
    search = client.get(f"{BASE}/items", params={"query": "rece"}).json()["items"]
    assert [item["name"] for item in search] == ["receipt.txt"]


def test_pagination_uses_cursor(client):
    for index in range(3):
        up = _upload_all(client, f"file {index}".encode(), name=f"f{index}.txt", idem=f"idem-p{index}")
        client.post(f"{BASE}/uploads/{up}/commit")
    first = client.get(f"{BASE}/items", params={"limit": 2}).json()
    assert len(first["items"]) == 2 and first["nextCursor"] is not None
    second = client.get(f"{BASE}/items", params={"limit": 2, "cursor": first["nextCursor"]}).json()
    assert len(second["items"]) == 1 and second["nextCursor"] is None


def test_folders_rename_move_tags_and_revision(client):
    folder = client.post(f"{BASE}/folders", json={"name": "Trips", "parentId": None})
    assert folder.status_code == 200
    folder_item = folder.json()
    assert folder_item["type"] == "folder" and folder_item["parentId"] is None

    data = b"trip photo"
    up = _upload_all(client, data, name="a.jpg", mime="image/jpeg", parent_id=folder_item["id"], idem="idem-folder")
    item_id = client.post(f"{BASE}/uploads/{up}/commit").json()["itemId"]

    root_page = client.get(f"{BASE}/items").json()["items"]
    assert [item["name"] for item in root_page if item["type"] != "folder"] == []
    folder_page = client.get(f"{BASE}/items", params={"parentId": folder_item["id"]}).json()["items"]
    assert [item["name"] for item in folder_page] == ["a.jpg"]

    patched = client.patch(
        f"{BASE}/items/{item_id}",
        json={"name": "renamed.jpg", "tags": ["summer", "summer", " beach "], "revision": 1},
    )
    assert patched.status_code == 200, patched.text
    body = patched.json()
    assert body["name"] == "renamed.jpg"
    assert body["tags"] == ["summer", "beach"]
    assert body["revision"] == 2

    stale = client.patch(f"{BASE}/items/{item_id}", json={"name": "x.jpg", "revision": 1})
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "stale_revision"

    moved = client.patch(f"{BASE}/items/{item_id}", json={"parentId": None, "revision": 2})
    assert moved.status_code == 200
    assert moved.json()["parentId"] is None


def test_albums_link_items_without_copying_or_deleting(client):
    up = _upload_all(client, b"album bytes", name="one.txt", idem="idem-album")
    item_id = client.post(f"{BASE}/uploads/{up}/commit").json()["itemId"]

    created = client.post(f"{BASE}/albums", json={"name": "Summer"})
    assert created.status_code == 200
    album = created.json()
    assert album["name"] == "Summer" and album["position"] == 0 and album["itemIds"] == []

    added = client.post(f"{BASE}/albums/{album['id']}/items", json={"itemId": item_id, "order": 0})
    assert added.status_code == 200
    assert added.json()["itemIds"] == [item_id]

    listing = client.get(f"{BASE}/albums").json()["albums"]
    assert listing[0]["id"] == album["id"] and listing[0]["itemIds"] == [item_id]
    # The original item still exists with the same bytes.
    assert client.get(f"{BASE}/items").json()["items"][0]["id"] == item_id


def test_trash_restore_and_empty(client):
    up = _upload_all(client, b"to trash", name="trash.txt", idem="idem-trash")
    item_id = client.post(f"{BASE}/uploads/{up}/commit").json()["itemId"]

    trashed = client.post(f"{BASE}/trash", json={"itemId": item_id})
    assert trashed.status_code == 200
    assert client.get(f"{BASE}/items").json()["items"] == []
    assert client.get(f"{BASE}/items/{item_id}/content").status_code == 404

    restored = client.post(f"{BASE}/restore", json={"itemId": item_id})
    assert restored.status_code == 200
    assert [item["id"] for item in client.get(f"{BASE}/items").json()["items"]] == [item_id]

    client.post(f"{BASE}/trash", json={"itemId": item_id})
    emptied = client.post(f"{BASE}/trash/empty")
    assert emptied.status_code == 200
    assert emptied.json()["removed"] == 1
    assert client.post(f"{BASE}/restore", json={"itemId": item_id}).status_code == 404


def test_chronicle_upload_download_and_delete_work_through_the_remote_bridge(client, monkeypatch):
    key = "chronicle-remote-key-123456"
    monkeypatch.setenv("AURORA_REMOTE_KEY", key)
    remote = {"cf-ray": "bridge-test"}
    # Without the bridge key, a remote request is refused before any route runs.
    blocked = client.get(f"{BASE}/health", headers=remote)
    assert blocked.status_code == 401
    headers = {**remote, "X-Aurora-Key": key}

    data = _png_bytes()
    digest = hashlib.sha256(data).hexdigest()
    start = client.post(
        f"{BASE}/uploads",
        headers=headers,
        json={
            "name": "bridge-photo.png",
            "parentId": None,
            "sizeBytes": len(data),
            "mimeType": "image/png",
            "sha256": digest,
            "idempotencyKey": "idem-bridge",
        },
    )
    assert start.status_code == 200, start.text
    upload_id = start.json()["uploadId"]
    chunk = client.put(
        f"{BASE}/uploads/{upload_id}/chunk",
        params={"offset": 0},
        headers={**headers, "Content-Type": "application/octet-stream"},
        content=data,
    )
    assert chunk.status_code == 200, chunk.text
    assert chunk.json()["acknowledgedOffset"] == len(data)
    commit = client.post(f"{BASE}/uploads/{upload_id}/commit", headers=headers)
    assert commit.status_code == 200, commit.text
    committed = commit.json()
    assert committed["verified"] is True and committed["sha256"] == digest
    item_id = committed["itemId"]

    listed = client.get(f"{BASE}/items", headers=headers)
    assert listed.status_code == 200
    assert any(item["id"] == item_id for item in listed.json()["items"])
    download = client.get(f"{BASE}/items/{item_id}/content", headers=headers)
    assert download.status_code == 200 and download.content == data

    # Delete works both with the REST DELETE alias and the existing trash routes.
    deleted = client.delete(f"{BASE}/items/{item_id}", headers=headers)
    assert deleted.status_code == 200 and deleted.json()["trashed"] is True
    assert client.get(f"{BASE}/items/{item_id}/content", headers=headers).status_code == 404
    emptied = client.delete(f"{BASE}/trash", headers=headers)
    assert emptied.status_code == 200 and emptied.json()["removed"] >= 1
    assert all(item["id"] != item_id for item in client.get(f"{BASE}/items", headers=headers).json()["items"])


def test_pair_request_can_be_accepted_without_typing_a_code(client, monkeypatch):
    monkeypatch.delenv("AURORA_CHRONICLE_PAIR_CODE", raising=False)
    first = client.get(f"{BASE}/pair-request")
    assert first.status_code == 200
    request = first.json()
    assert request["pending"] is True
    assert request["requestId"].startswith("prq-")
    assert request["pairToken"]
    assert request["serverName"] == "AuroraOS"
    assert request["codeRequired"] is False
    assert request["source"] == "phone"
    # On the trusted home LAN, with no pairing code set, the phone's request
    # is accepted at once so one-tap Connect works without a second tap.
    assert request["approved"] is True and request["approvedAt"]
    assert request["requiresApproval"] is False

    # Polling again returns the same open request, not a new one.
    again = client.get(f"{BASE}/pair-request").json()
    assert again["requestId"] == request["requestId"]
    assert again["pairToken"] == request["pairToken"]

    # Explicit owner approval still works before the phone pairs.
    accepted = client.post(f"{BASE}/pair-request/accept", json={"requestId": request["requestId"]})
    assert accepted.status_code == 200
    assert accepted.json()["approved"] is True and accepted.json()["approvedAt"]

    paired = client.post(
        f"{BASE}/devices/pair",
        json={"deviceLabel": "Ithiel's phone", "platform": "android", "appVersion": "1.2.1",
              "requestId": request["requestId"], "pairToken": request["pairToken"]},
    )
    assert paired.status_code == 200, paired.text
    body = paired.json()
    assert body["deviceId"].startswith("dev-")
    assert body["requestId"] == request["requestId"]
    device_token = body["deviceToken"]

    # The request is one-time: reusing it is refused.
    reused = client.post(
        f"{BASE}/devices/pair",
        json={"deviceLabel": "Other phone", "requestId": request["requestId"], "pairToken": request["pairToken"]},
    )
    assert reused.status_code == 409
    assert reused.json()["error"]["code"] == "pair_request_expired"

    # The phone counts as connected once it uses its new token.
    assert client.get(f"{BASE}/capabilities", headers={"Authorization": f"Bearer {device_token}"}).status_code == 200
    assert client.get(f"{BASE}/status").json()["connected"] is True
    assert client.get(f"{BASE}/pair-request").json()["pending"] is False

    # The dashboard can send a new request at any time.
    fresh = client.post(f"{BASE}/pair-request")
    assert fresh.status_code == 200
    assert fresh.json()["pending"] is True
    assert fresh.json()["requestId"] != request["requestId"]
    assert fresh.json()["source"] == "dashboard" and fresh.json()["approved"] is True


def test_pair_request_decline_and_expiry(client, monkeypatch):
    monkeypatch.delenv("AURORA_CHRONICLE_PAIR_CODE", raising=False)
    request = client.get(f"{BASE}/pair-request").json()
    declined = client.post(f"{BASE}/pair-request/decline", json={"requestId": request["requestId"]})
    assert declined.status_code == 200 and declined.json()["declined"] is True
    after = client.get(f"{BASE}/pair-request").json()
    assert after["pending"] is False
    assert after["reason"] == "declined"

    refused = client.post(
        f"{BASE}/devices/pair",
        json={"deviceLabel": "Phone", "requestId": request["requestId"], "pairToken": request["pairToken"]},
    )
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "pair_request_expired"

    # Force a fresh request, then move its expiry into the past.
    fresh = client.post(f"{BASE}/pair-request").json()
    with db_mod.session(load_settings()) as conn:
        conn.execute(
            "UPDATE chronicle_pair_requests SET expires_at = ? WHERE id = ?",
            (time.time() - 5, fresh["requestId"]),
        )
    expired = client.post(
        f"{BASE}/devices/pair",
        json={"deviceLabel": "Phone", "requestId": fresh["requestId"], "pairToken": fresh["pairToken"]},
    )
    assert expired.status_code == 409
    assert expired.json()["error"]["code"] == "pair_request_expired"


def test_pair_request_keeps_the_optional_pair_code(client, monkeypatch):
    monkeypatch.setenv("AURORA_CHRONICLE_PAIR_CODE", "secret-code")
    request = client.get(f"{BASE}/pair-request").json()
    assert request["pending"] is True
    assert request["codeRequired"] is True
    # With a pairing code set, the phone still waits for the owner's Accept.
    assert request["approved"] is False and request["requiresApproval"] is True
    pending = client.post(
        f"{BASE}/devices/pair",
        json={"deviceLabel": "Phone", "requestId": request["requestId"], "pairToken": request["pairToken"]},
    )
    assert pending.status_code == 401
    assert pending.json()["error"]["code"] == "invalid_invite"
    missing = client.post(
        f"{BASE}/devices/pair",
        json={"deviceLabel": "Phone", "requestId": request["requestId"], "pairToken": request["pairToken"]},
    )
    assert missing.status_code == 401
    assert missing.json()["error"]["code"] == "invalid_invite"
    assert client.post(f"{BASE}/pair-request/accept", json={"requestId": request["requestId"]}).json()["approved"] is True
    accepted = client.post(
        f"{BASE}/devices/pair",
        json={"deviceLabel": "Phone", "inviteCode": "secret-code",
              "requestId": request["requestId"], "pairToken": request["pairToken"]},
    )
    assert accepted.status_code == 200, accepted.text


def test_drives_lists_the_connected_drive_and_preferred_first(client, connected_chilldrive, monkeypatch):
    body = client.get(f"{BASE}/drives").json()
    assert body["preferred"] == connected_chilldrive["id"]
    assert body["configuredNames"] == ["CHILLDRIVE"]
    drive = body["drives"][0]
    assert drive["id"] == connected_chilldrive["id"]
    assert drive["label"] == "CHILLDRIVE"
    assert drive["preferred"] is True and drive["writable"] is True
    assert drive["freeBytes"] > 0 and drive["totalBytes"] > 0

    settings = load_settings()
    other = _volume(settings, "STUDIO", "fs:STUDIO-0002", mount_name="STUDIO")
    chill = connected_chilldrive["volume"]
    monkeypatch.setattr(storage, "discover", lambda *args, **kwargs: [other, chill])
    listed = client.get(f"{BASE}/drives").json()
    assert [item["label"] for item in listed["drives"]] == ["CHILLDRIVE", "STUDIO"]
    assert listed["preferred"] == connected_chilldrive["id"]


def test_upload_goes_to_the_chosen_drive(client, connected_chilldrive, monkeypatch):
    settings = load_settings()
    other = _volume(settings, "STUDIO", "fs:STUDIO-0002", mount_name="STUDIO")
    chill = connected_chilldrive["volume"]
    monkeypatch.setattr(storage, "discover", lambda *args, **kwargs: [other, chill])

    data = b"chosen drive bytes " * 4
    session = _start_upload(client, "trip.jpg", data, idem="idem-chosen", drive_id="vol:fs:STUDIO-0002")
    assert session["driveId"] == "vol:fs:STUDIO-0002"
    assert session["driveLabel"] == "STUDIO"
    upload_id = session["uploadId"]
    offset = 0
    while offset < len(data):
        part = data[offset:offset + 9]
        response = client.put(
            f"{BASE}/uploads/{upload_id}/chunk",
            params={"offset": offset},
            content=part,
        )
        assert response.status_code == 200, response.text
        assert response.json()["driveLabel"] == "STUDIO"
        offset += len(part)

    commit = client.post(f"{BASE}/uploads/{upload_id}/commit")
    assert commit.status_code == 200, commit.text
    result = commit.json()
    assert result["verified"] is True
    assert result["driveId"] == "vol:fs:STUDIO-0002"
    assert result["driveLabel"] == "STUDIO"

    # The file is on the chosen drive only, inside its Chronicle folder.
    stored = settings.mount_root / "STUDIO" / "Chronicle" / "trip.jpg"
    assert stored.read_bytes() == data
    assert not (connected_chilldrive["mount"] / "Chronicle" / "trip.jpg").exists()
    assert not (settings.data_dir / "chronicle" / "files" / result["itemId"]).exists()

    item = client.get(f"{BASE}/items").json()["items"][0]
    assert item["driveId"] == "vol:fs:STUDIO-0002"
    assert item["driveLabel"] == "STUDIO"
    content = client.get(f"{BASE}/items/{item['id']}/content")
    assert content.status_code == 200 and content.content == data


def test_upload_without_a_drive_id_uses_the_preferred_chilldrive(client, connected_chilldrive):
    data = b"auto drive"
    session = _start_upload(client, "auto.txt", data, idem="idem-auto")
    assert session["driveId"] == connected_chilldrive["id"]
    assert session["driveLabel"] == "CHILLDRIVE"
    upload_id = session["uploadId"]
    assert client.put(f"{BASE}/uploads/{upload_id}/chunk", params={"offset": 0}, content=data).status_code == 200
    commit = client.post(f"{BASE}/uploads/{upload_id}/commit").json()
    assert commit["driveLabel"] == "CHILLDRIVE"
    stored = connected_chilldrive["mount"] / "Chronicle" / "auto.txt"
    assert stored.read_bytes() == data

    # The same name again keeps both files; nothing is overwritten.
    again = _start_upload(client, "auto.txt", b"second", idem="idem-auto-2")
    assert client.put(f"{BASE}/uploads/{again['uploadId']}/chunk", params={"offset": 0}, content=b"second").status_code == 200
    assert client.post(f"{BASE}/uploads/{again['uploadId']}/commit").status_code == 200
    assert (connected_chilldrive["mount"] / "Chronicle" / "auto (2).txt").read_bytes() == b"second"
    assert stored.read_bytes() == data


def test_upload_without_a_connected_drive_is_refused(client, monkeypatch):
    monkeypatch.setattr(storage, "discover", lambda *args, **kwargs: [])
    data = b"nowhere to go"
    response = client.post(
        f"{BASE}/uploads",
        json={
            "name": "orphan.txt",
            "sizeBytes": len(data),
            "mimeType": "text/plain",
            "sha256": hashlib.sha256(data).hexdigest(),
            "idempotencyKey": "idem-orphan",
        },
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "no_drive"
    uploads = load_settings().data_dir / "chronicle" / "uploads"
    assert not (uploads.exists() and list(uploads.glob("*.part")))
    assert client.get(f"{BASE}/drives").json()["drives"] == []


def test_upload_to_a_missing_or_read_only_drive_is_refused(client, connected_chilldrive, monkeypatch):
    data = b"bytes"
    missing = client.post(
        f"{BASE}/uploads",
        json={"name": "x.txt", "sizeBytes": len(data), "mimeType": "text/plain",
              "sha256": hashlib.sha256(data).hexdigest(), "idempotencyKey": "idem-missing",
              "driveId": "vol:fs:GONE-0000"},
    )
    assert missing.status_code == 409
    assert missing.json()["error"]["code"] == "drive_not_connected"

    settings = load_settings()
    locked = _volume(settings, "LOCKED", "fs:LOCK-0003", mount_name="LOCKED", read_only=True)
    monkeypatch.setattr(storage, "discover", lambda *args, **kwargs: [locked])
    refused = client.post(
        f"{BASE}/uploads",
        json={"name": "x.txt", "sizeBytes": len(data), "mimeType": "text/plain",
              "sha256": hashlib.sha256(data).hexdigest(), "idempotencyKey": "idem-locked",
              "driveId": "vol:fs:LOCK-0003"},
    )
    assert refused.status_code == 403
    assert refused.json()["error"]["code"] == "drive_read_only"


def test_drive_unplugged_mid_upload_stops_the_upload(client, connected_chilldrive, monkeypatch):
    data = b"half sent"
    session = _start_upload(client, "cut.txt", data, idem="idem-cut")
    monkeypatch.setattr(storage, "discover", lambda *args, **kwargs: [])
    response = client.put(
        f"{BASE}/uploads/{session['uploadId']}/chunk", params={"offset": 0}, content=data[:4]
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "drive_disconnected"


def test_the_drive_chosen_for_the_library_is_the_chronicle_upload_drive(
    client, connected_chilldrive, monkeypatch
):
    settings = load_settings()
    studio = _volume(settings, "STUDIO", "fs:STUDIO-0004")
    chill = connected_chilldrive["volume"]
    monkeypatch.setattr(storage, "discover", lambda *args, **kwargs: [chill, studio])
    with db_mod.session(settings) as conn:
        db_mod.set_setting(conn, "storage.library_drive", "fs:STUDIO-0004")

    body = client.get(f"{BASE}/drives").json()
    assert body["preferred"] == "vol:fs:STUDIO-0004"
    assert [item["label"] for item in body["drives"]] == ["STUDIO", "CHILLDRIVE"]

    data = b"goes to the chosen drive"
    session = _start_upload(client, "picked.txt", data, idem="idem-picked")
    assert session["driveId"] == "vol:fs:STUDIO-0004"
    upload_id = session["uploadId"]
    assert client.put(
        f"{BASE}/uploads/{upload_id}/chunk", params={"offset": 0}, content=data
    ).status_code == 200
    commit = client.post(f"{BASE}/uploads/{upload_id}/commit").json()
    assert commit["driveLabel"] == "STUDIO"
    assert (settings.mount_root / "STUDIO" / "Chronicle" / "picked.txt").read_bytes() == data
    assert not (connected_chilldrive["mount"] / "Chronicle" / "picked.txt").exists()


def test_incoming_page_shows_a_phone_request_and_never_creates_one(client, monkeypatch):
    monkeypatch.delenv("AURORA_CHRONICLE_PAIR_CODE", raising=False)
    initial = client.get(f"{BASE}/pair-request/incoming").json()
    assert initial["pending"] is False
    with db_mod.session(load_settings()) as conn:
        count = conn.execute("SELECT COUNT(*) AS n FROM chronicle_pair_requests").fetchone()["n"]
    assert count == 0

    polled = client.get(
        f"{BASE}/pair-request",
        params={"deviceLabel": "Ithiel's phone", "platform": "android", "appVersion": "1.3.0"},
    ).json()
    assert polled["pending"] is True and polled["source"] == "phone"
    assert polled["approved"] is True and polled["requiresApproval"] is False
    assert polled["deviceLabel"] == "Ithiel's phone"
    assert polled["appVersion"] == "1.3.0"

    shown = client.get(f"{BASE}/pair-request/incoming").json()
    assert shown["pending"] is True
    assert shown["requestId"] == polled["requestId"]
    assert shown["source"] == "phone"
    assert shown["deviceLabel"] == "Ithiel's phone"
    assert shown["approved"] is True
    assert shown["requesterIp"]

    wrong = client.post(f"{BASE}/pair-request/accept", json={"requestId": "prq-missing"})
    assert wrong.status_code == 200 and wrong.json()["approved"] is False
    accepted = client.post(f"{BASE}/pair-request/accept", json={"requestId": polled["requestId"]})
    assert accepted.status_code == 200
    assert accepted.json()["ok"] is True and accepted.json()["approved"] is True
    assert accepted.json()["approvedAt"]
    assert client.get(f"{BASE}/pair-request/incoming").json()["approved"] is True


def test_remembered_phone_reconnects_without_another_approval(client, monkeypatch):
    monkeypatch.delenv("AURORA_CHRONICLE_PAIR_CODE", raising=False)
    first = client.get(f"{BASE}/pair-request").json()
    assert first["approved"] is True
    paired = client.post(
        f"{BASE}/devices/pair",
        json={"deviceLabel": "Ithiel's phone", "platform": "android", "appVersion": "1.3.0",
              "requestId": first["requestId"], "pairToken": first["pairToken"]},
    )
    assert paired.status_code == 200, paired.text
    device = paired.json()
    token = device["deviceToken"]

    # No new request is offered while the remembered phone is online.
    while_online = client.get(f"{BASE}/pair-request").json()
    assert while_online["pending"] is False
    assert while_online["reason"] == "already_connected"

    # The phone goes quiet, then comes back with its saved token.
    with db_mod.session(load_settings()) as conn:
        conn.execute(
            "UPDATE chronicle_devices SET last_seen_at = ? WHERE id = ?",
            ("2020-01-01T00:00:00Z", device["deviceId"]),
        )
    quiet = client.get(f"{BASE}/status").json()
    assert quiet["connected"] is False and quiet["paired"] is True

    back = client.get(f"{BASE}/capabilities", headers={"Authorization": f"Bearer {token}"})
    assert back.status_code == 200
    status = client.get(f"{BASE}/status").json()
    assert status["connected"] is True
    assert status["mode"] == "device"
    assert status["device"]["id"] == device["deviceId"]
    # No new request or approval was needed.
    assert client.get(f"{BASE}/pair-request/incoming").json()["pending"] is False


def test_dashboard_request_is_already_approved_and_manual_pair_still_works(client, monkeypatch):
    monkeypatch.delenv("AURORA_CHRONICLE_PAIR_CODE", raising=False)
    offered = client.post(f"{BASE}/pair-request").json()
    assert offered["pending"] is True
    assert offered["source"] == "dashboard"
    assert offered["approved"] is True
    paired = client.post(
        f"{BASE}/devices/pair",
        json={"deviceLabel": "Chronicle 1.2.0 phone", "platform": "android", "appVersion": "1.2.0",
              "requestId": offered["requestId"], "pairToken": offered["pairToken"]},
    )
    assert paired.status_code == 200, paired.text

    # A phone that pairs with a typed invite code (no request) still works.
    manual = client.post(
        f"{BASE}/devices/pair",
        json={"inviteCode": "aurora", "deviceLabel": "Manual phone", "platform": "android", "appVersion": "1.2.0"},
    )
    assert manual.status_code == 200
    assert manual.json()["deviceId"].startswith("dev-")


def test_old_pending_phone_request_is_auto_approved_on_lan(client, monkeypatch):
    monkeypatch.delenv("AURORA_CHRONICLE_PAIR_CODE", raising=False)
    request = client.get(f"{BASE}/pair-request").json()
    with db_mod.session(load_settings()) as conn:
        conn.execute(
            "UPDATE chronicle_pair_requests SET approved_at = NULL, approved_by = '' WHERE id = ?",
            (request["requestId"],),
        )
    paired = client.post(
        f"{BASE}/devices/pair",
        json={"deviceLabel": "Upgrade phone", "platform": "android", "appVersion": "1.2.0",
              "requestId": request["requestId"], "pairToken": request["pairToken"]},
    )
    assert paired.status_code == 200, paired.text
    assert paired.json()["requestId"] == request["requestId"]
    with db_mod.session(load_settings()) as conn:
        row = conn.execute(
            "SELECT approved_at, approved_by FROM chronicle_pair_requests WHERE id = ?",
            (request["requestId"],),
        ).fetchone()
    assert row["approved_at"] and row["approved_by"] == "lan"


def test_pair_attempts_are_logged_without_secrets(client, monkeypatch, caplog):
    import logging

    monkeypatch.delenv("AURORA_CHRONICLE_PAIR_CODE", raising=False)
    secret_invite = "aurora-invite-secret-123"
    with caplog.at_level(logging.INFO, logger="aurora.chronicle"):
        ok = client.post(
            f"{BASE}/devices/pair",
            json={"inviteCode": secret_invite, "deviceLabel": "Log phone", "appVersion": "1.2.1"},
        )
        assert ok.status_code == 200, ok.text
        token = ok.json()["deviceToken"]
        blank = client.post(f"{BASE}/devices/pair", json={"inviteCode": "", "deviceLabel": "Log phone"})
        assert blank.status_code == 400
        assert blank.json()["error"]["code"] == "invite_required"

        monkeypatch.setenv("AURORA_CHRONICLE_PAIR_CODE", "expected-pair-code-456")
        wrong = client.post(
            f"{BASE}/devices/pair",
            json={"inviteCode": "wrong-pair-code-789", "deviceLabel": "Log phone"},
        )
        assert wrong.status_code == 401
        assert wrong.json()["error"]["code"] == "invalid_invite"

    logged = caplog.text
    assert "chronicle.pair attempt" in logged
    assert "chronicle.pair ok" in logged
    assert "chronicle.pair rejected" in logged
    assert "code=invite_required" in logged
    assert "code=invalid_invite" in logged
    assert "invite=yes" in logged and "pairToken=no" in logged
    # Secrets (invite codes and device tokens) never go to the log.
    for secret in (secret_invite, token, "expected-pair-code-456", "wrong-pair-code-789"):
        assert secret not in logged


def test_health_reports_stable_discovery_addresses(client, monkeypatch):
    monkeypatch.delenv("AURORA_CHRONICLE_PAIR_CODE", raising=False)
    body = client.get(f"{BASE}/health").json()
    assert body["apiBase"] == BASE
    assert body["port"] == 8788
    assert isinstance(body["urls"], list) and body["urls"]
    assert any(url.startswith("http://") and url.endswith(":8788") for url in body["urls"])
    assert "homecloud.local" in body["hostnames"]
    assert any("homecloud.local" in url for url in body["urls"])
    assert body["pairing"]["required"] is False and body["pairing"]["mode"] == "lan"

    monkeypatch.setenv("AURORA_CHRONICLE_PAIR_CODE", "secret")
    coded = client.get(f"{BASE}/health").json()
    assert coded["pairing"]["required"] is True and coded["pairing"]["mode"] == "code"
    assert "secret" not in str(coded)
