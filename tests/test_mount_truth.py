"""1.0.13: the backup path and Mount read the real mount state.

The Pi bug: CHILLDRIVE was mounted at /mnt/aurora/drives/CHILLDRIVE, Chronicle
said "No drive is connected to Aurora", and Mount failed with "The device is
already mounted at /mnt/aurora/drives/CHILLDRIVE". Discovery and the helper
must agree on the kernel mount table.
"""

from __future__ import annotations

import dataclasses
import hashlib

from aurora_api import db
from aurora_api.config import load_settings
from aurora_services import files, storage

BASE = "/api/chronicle/v1"


def _settings():
    settings = dataclasses.replace(load_settings(), demo_mode=False)
    for path in (settings.data_dir, settings.mount_root):
        path.mkdir(parents=True, exist_ok=True)
    return settings


def _mount_entry(point: str, source: str = "/dev/sda1") -> dict:
    return {
        "mountpoint": point, "root": "/", "devno": "8:1", "fstype": "exfat",
        "source": source, "read_only": False,
    }


def _volume(point: str | None) -> storage.Volume:
    return storage.Volume(
        stable_id="fs:CHILL-0013", name="sda1", device="/dev/sda1", label="CHILLDRIVE",
        fstype="exfat", size=1000, approved=True, removable=True, transport="usb",
        mountpoint=point, state="mounted" if point else "unmounted",
    )


def test_drives_lists_a_kernel_mount_when_discovery_misses_it(client, monkeypatch):
    settings = _settings()
    point = settings.mount_root / "CHILLDRIVE"
    point.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(storage, "discover", lambda *a, **k: [])
    monkeypatch.setattr(storage, "_kernel_mounts", lambda: [_mount_entry(str(point))])
    monkeypatch.setattr(storage, "_host_mountinfo", lambda: [])
    monkeypatch.setattr(storage, "_raw_discover", lambda *_a, **_k: [])
    monkeypatch.setattr(storage, "_helper_mount_entries", lambda *_a, **_k: [])

    body = client.get(f"{BASE}/drives").json()
    assert [item["label"] for item in body["drives"]] == ["CHILLDRIVE"]
    assert body["preferred"] == "vol:mnt:CHILLDRIVE"
    assert body["drives"][0]["writable"] is True

    data = b"photo bytes"
    session = client.post(
        f"{BASE}/uploads",
        json={
            "name": "photo.jpg",
            "sizeBytes": len(data),
            "mimeType": "image/jpeg",
            "sha256": hashlib.sha256(data).hexdigest(),
            "idempotencyKey": "idem-mount-truth",
        },
    )
    assert session.status_code == 200, session.text
    upload_id = session.json()["uploadId"]
    assert client.put(
        f"{BASE}/uploads/{upload_id}/chunk", params={"offset": 0}, content=data
    ).status_code == 200
    commit = client.post(f"{BASE}/uploads/{upload_id}/commit")
    assert commit.status_code == 200, commit.text
    assert (point / "Chronicle" / "photo.jpg").read_bytes() == data


def test_mount_succeeds_with_already_mounted_and_ready_when_discovery_misses_it(admin, monkeypatch):
    settings = _settings()
    point = settings.mount_root / "CHILLDRIVE"
    point.mkdir(parents=True, exist_ok=True)
    volume = _volume(None)

    def fake_discover(*_a, **_k):
        return [dataclasses.replace(volume)]

    def fake_helper(_settings, payload, timeout=20.0):
        assert payload["action"] == "storage.mount"
        return {
            "ok": False,
            "error": {
                "code": "already_mounted",
                "message": f"The device is already mounted at {point}.",
            },
        }

    monkeypatch.setattr(storage, "discover", fake_discover)
    monkeypatch.setattr(storage, "_helper_call", fake_helper)
    monkeypatch.setattr(storage.platform_info, "probe_mount_support", lambda: (True, ""))
    monkeypatch.setattr(storage, "_kernel_mounts", lambda: [_mount_entry(str(point))])
    monkeypatch.setattr(storage, "_sibling_names", lambda *_a, **_k: set())
    with db.session(settings) as conn:
        conn.execute(
            "INSERT INTO volumes(stable_id, first_seen, last_seen) VALUES (?,?,?)",
            (volume.stable_id, db.utcnow(), db.utcnow()),
        )

    response = admin.post(f"/api/v1/storage/volumes/{volume.stable_id}/mount")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ok"] is True
    assert body["volume"]["mountpoint"] == str(point)
    assert body["volume"]["already_mounted"] is True
    assert "already mounted and ready" in body["volume"]["message"]
    with db.session(settings) as conn:
        row = conn.execute(
            "SELECT last_mount FROM volumes WHERE stable_id = ?", (volume.stable_id,)
        ).fetchone()
    assert row["last_mount"]


def test_standard_mount_root_is_accepted_even_when_the_configured_root_is_stale(client, monkeypatch, tmp_path):
    """A mount under /mnt/aurora/drives counts with a stale AURORA_MOUNT_ROOT."""
    settings = _settings()
    standard = tmp_path / "standard-drives"
    standard.mkdir(parents=True, exist_ok=True)
    point = standard / "CHILLDRIVE"
    point.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(storage, "DEFAULT_MOUNT_ROOT", standard)
    monkeypatch.setattr(storage, "discover", lambda *a, **k: [])
    monkeypatch.setattr(storage, "_kernel_mounts", lambda: [_mount_entry(str(point))])
    monkeypatch.setattr(storage, "_host_mountinfo", lambda: [])
    monkeypatch.setattr(storage, "_raw_discover", lambda *_a, **_k: [])
    monkeypatch.setattr(storage, "_helper_mount_entries", lambda *_a, **_k: [])

    roots = files.drive_roots(settings)
    assert [root.name for root in roots] == ["CHILLDRIVE"]
    assert roots[0].path == point
    assert roots[0].access["write"] is True


def test_host_only_mount_is_listed_but_never_written_through_the_system_disk(client, monkeypatch):
    settings = _settings()
    point = settings.mount_root / "CHILLDRIVE"
    point.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(storage, "discover", lambda *a, **k: [])
    monkeypatch.setattr(storage, "_kernel_mounts", lambda: [])
    monkeypatch.setattr(storage, "_host_mountinfo", lambda: [_mount_entry(str(point))])
    monkeypatch.setattr(storage, "_raw_discover", lambda *_a, **_k: [])
    monkeypatch.setattr(storage, "_helper_mount_entries", lambda *_a, **_k: [])

    roots = files.drive_roots(settings)
    assert [root.name for root in roots] == ["CHILLDRIVE"]
    assert roots[0].access["host_only"] is True
    assert roots[0].access["write"] is False

    data = b"must not land on the system disk"
    refused = client.post(
        f"{BASE}/uploads",
        json={
            "name": "blocked.txt",
            "sizeBytes": len(data),
            "mimeType": "text/plain",
            "sha256": hashlib.sha256(data).hexdigest(),
            "idempotencyKey": "idem-host-only",
        },
    )
    assert refused.status_code == 403
    assert refused.json()["error"]["code"] == "drive_read_only"
    assert not (point / "Chronicle").exists()
    assert not (point / ".aurora-write-test").exists()


def test_probe_access_skips_writing_into_a_host_only_mountpoint(monkeypatch):
    volume = _volume("/mnt/aurora/drives/CHILLDRIVE")
    volume.host_only_mount = True
    result = storage.probe_access(volume, cache=False)
    assert result["checked"] is True
    assert result["write"] is False
    assert result["host_only"] is True
    assert "update.sh" in result["reason"]


def test_managed_mounts_reads_the_host_table_and_matches_the_volume(client, monkeypatch):
    settings = _settings()
    point = settings.mount_root / "CHILLDRIVE"
    point.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(storage, "_kernel_mounts", lambda: [])
    monkeypatch.setattr(storage, "_host_mountinfo", lambda: [_mount_entry(str(point))])
    monkeypatch.setattr(
        storage, "_raw_discover",
        lambda *_a, **_k: [storage.Volume(
            stable_id="fs:CHILL-0013", name="sda1", device="/dev/sda1", label="CHILLDRIVE",
            fstype="exfat", size=1, removable=True, transport="usb",
        )],
    )
    monkeypatch.setattr(storage, "_helper_mount_entries", lambda *_a, **_k: [])

    items = storage.managed_mounts(settings, fresh=True)
    assert len(items) == 1
    assert items[0]["mountpoint"] == str(point)
    assert items[0]["id"] == "vol:fs:CHILL-0013"
    assert items[0]["host_only"] is True
