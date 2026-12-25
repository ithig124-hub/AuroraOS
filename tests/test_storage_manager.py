from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from aurora_api import db
from aurora_api.config import load_settings
from aurora_services import storage, storage_manager
from aurora_helper import policy

from conftest import upload


def _volume(**overrides) -> storage.Volume:
    data = dict(
        stable_id="fs:CHILL", name="sdb1", device="/dev/sdb1", label="CHILLDRIVE",
        fstype="exfat", size=1000, used=100, free=900, removable=True, transport="usb",
    )
    data.update(overrides)
    return storage.Volume(**data)


def test_storage_settings_are_saved_with_a_config_backup_and_event(admin):
    response = admin.get("/api/v1/storage/settings")
    assert response.status_code == 200
    assert response.json()["settings"] == {
        "automount_enabled": True,
        "auto_repair_enabled": True,
        "allow_local_writes": False,
    }

    saved = admin.post("/api/v1/storage/settings", json={"allow_local_writes": True})
    assert saved.status_code == 200, saved.text
    assert saved.json()["settings"]["allow_local_writes"] is True

    settings = load_settings()
    backups = sorted((settings.data_dir / "backups" / "storage-config").glob("storage-config-*.json"))
    assert backups, "the previous storage configuration must be backed up before a change"
    payload = json.loads(backups[-1].read_text(encoding="utf-8"))
    assert "volumes" in payload and "settings" in payload and "fstab" in payload
    assert "storage.allow_local_writes" in payload["settings"]

    events = admin.get("/api/v1/storage/events").json()["items"]
    assert any(item["kind"] == "settings" for item in events)

    manual = admin.post("/api/v1/storage/config/backup")
    assert manual.status_code == 200
    assert Path(manual.json()["path"]).exists()


def test_diagnostics_and_check_give_clear_checks_and_recommendations(admin):
    report = admin.get("/api/v1/storage/diagnostics")
    assert report.status_code == 200, report.text
    body = report.json()
    assert body["checks"]
    for check in body["checks"]:
        assert set(check) >= {"id", "label", "status", "message", "recommendation"}
        if check["status"] in {"warn", "error"}:
            assert check["recommendation"], check
    assert {row["fstype"] for row in body["filesystem_support"]} == {
        "ext4", "vfat", "exfat", "ntfs"
    }
    assert "config_backups" in body and "kernel_logs" in body and "settings" in body

    check = admin.post("/api/v1/storage/check")
    assert check.status_code == 200
    assert check.json()["ok"] in {True, False}
    assert check.json()["checks"]


def test_write_guard_blocks_writes_to_system_library_when_the_drive_is_expected(admin):
    settings = load_settings()
    with db.session(settings) as conn:
        conn.execute(
            "INSERT INTO volumes(stable_id, label, role, approved, auto_mount, read_only, "
            "first_seen, last_seen, last_mount) VALUES (?,?,?,?,?,?,?,?,?)",
            ("fs:CHILL", "CHILLDRIVE", "general", 1, 1, 0, db.utcnow(), db.utcnow(), db.utcnow()),
        )
        db.set_setting(conn, storage.LIBRARY_DRIVE_SETTING, "fs:CHILL", actor="tester")

    refused = upload(admin, "blocked.txt", b"do not write to the system disk")
    assert refused.status_code == 409, refused.text
    assert refused.json()["error"]["code"] == "system_storage_blocked"
    assert not (settings.library_root / "blocked.txt").exists()

    allowed = admin.post("/api/v1/storage/settings", json={"allow_local_writes": True})
    assert allowed.status_code == 200
    written = upload(admin, "allowed.txt", b"explicit local write")
    assert written.status_code == 200, written.text
    assert (settings.library_root / "allowed.txt").exists()


def test_write_guard_verifies_the_drive_mount_before_writing(admin, monkeypatch):
    settings = load_settings()
    mount = settings.mount_root / "CHILLDRIVE"
    mount.mkdir(parents=True, exist_ok=True)
    volume = _volume(mountpoint=str(mount), state="mounted", approved=True, auto_mount=True)
    monkeypatch.setattr(storage, "discover", lambda *args, **kwargs: [volume])
    monkeypatch.setattr(storage, "verify_mounted", lambda *args, **kwargs: (False, "not in kernel mount table"))

    refused = upload(admin, "lost.txt", b"x", root_id="vol:fs:CHILL")
    assert refused.status_code == 409, refused.text
    assert refused.json()["error"]["code"] == "drive_not_mounted"
    assert not (mount / "lost.txt").exists()


def test_storage_monitor_logs_disconnect_reconnect_and_low_space(admin, monkeypatch):
    settings = load_settings()
    present = {"on": True, "used": 100}

    def fake_discover(*_args, **_kwargs):
        if not present["on"]:
            return []
        return [storage.Volume(
            stable_id="fs:CHILL", name="sdb1", device="/dev/sdb1", label="CHILLDRIVE",
            fstype="exfat", size=1000, used=present["used"], free=1000 - present["used"],
            removable=True, transport="usb", mountpoint=str(settings.mount_root / "CHILLDRIVE"),
            state="mounted",
        )]

    monkeypatch.setattr(storage, "discover", fake_discover)
    monitor = storage_manager.StorageMonitor(settings, interval=3600, check_every=10**9)

    first = monitor.run_once()
    assert first["ok"] is True
    assert first["events"] == [], "the first scan records the baseline, not a connect event"

    present["used"] = 950
    low = monitor.run_once()
    assert any(event["kind"] == "space_low" for event in low["events"])
    again = monitor.run_once()
    assert not any(event["kind"] == "space_low" for event in again["events"])

    present["on"] = False
    gone = monitor.run_once()
    assert any(event["kind"] == "disconnected" for event in gone["events"])
    assert monitor.status()["known_drives"] == 0

    present["on"] = True
    back = monitor.run_once()
    assert any(event["kind"] == "connected" for event in back["events"])

    events = storage.list_events(settings, 20)
    kinds = [item["kind"] for item in events]
    assert "space_low" in kinds and "disconnected" in kinds and "connected" in kinds
    with db.session(settings) as conn:
        notes = [dict(row) for row in conn.execute("SELECT title, level FROM notifications WHERE source = 'storage'")]
    assert any("disconnected" in row["title"] for row in notes)


def test_per_drive_and_global_auto_mount_settings(admin, monkeypatch):
    settings = load_settings()
    volume = _volume(approved=False, auto_mount=False, auto_mount_choice=False)
    mounted_calls: list[str] = []

    monkeypatch.setattr(storage.platform_info, "helper_available", lambda: True)
    monkeypatch.setattr(storage.platform_info, "probe_mount_support", lambda: (True, ""))
    monkeypatch.setattr(storage, "discover", lambda *args, **kwargs: [volume])
    monkeypatch.setattr(storage, "mount", lambda settings, stable_id, actor: mounted_calls.append(stable_id))
    monkeypatch.setattr(
        storage, "probe_access",
        lambda vol, cache=True: {"checked": True, "read": True, "write": True, "reason": ""},
    )
    monkeypatch.setattr(storage.sys, "platform", "linux")
    monkeypatch.setattr(storage, "_manual_unmounts", set())

    assert storage.AutoMounter(settings).run_once() == []
    assert mounted_calls == [], "a drive with auto-mount turned off must not mount by itself"

    volume.auto_mount_choice = None
    storage.set_storage_settings(settings, {"automount_enabled": False}, "tester")
    assert storage.AutoMounter(settings).run_once() == []
    assert mounted_calls == [], "the global auto-mount switch must stop automatic mounting"

    storage.set_storage_settings(settings, {"automount_enabled": True}, "tester")
    results = storage.AutoMounter(settings).run_once()
    assert [row["outcome"] for row in results] == ["mounted"]
    assert mounted_calls == ["fs:CHILL"]


def test_per_drive_auto_mount_choice_can_be_saved_by_api(admin, monkeypatch):
    settings = load_settings()

    def fake_discover(*_args, **_kwargs):
        with db.session(settings) as conn:
            row = conn.execute(
                "SELECT auto_mount, auto_mount_choice FROM volumes WHERE stable_id = ?", ("fs:CHILL",)
            ).fetchone()
        return [_volume(
            mountpoint="" if row and row["auto_mount"] == 0 else str(settings.mount_root / "CHILLDRIVE"),
            state="mounted", approved=True, auto_mount=bool(row["auto_mount"]) if row else True,
            auto_mount_choice=None if not row or row["auto_mount_choice"] is None else bool(row["auto_mount_choice"]),
        )]

    monkeypatch.setattr(storage, "discover", fake_discover)
    response = admin.post("/api/v1/storage/volumes/fs:CHILL/auto-mount", json={"auto_mount": False})
    assert response.status_code == 200, response.text
    assert response.json()["volume"]["auto_mount"] is False
    assert response.json()["volume"]["auto_mount_choice"] is False
    with db.session(settings) as conn:
        row = conn.execute("SELECT auto_mount, auto_mount_choice FROM volumes WHERE stable_id = ?", ("fs:CHILL",)).fetchone()
    assert row["auto_mount"] == 0 and row["auto_mount_choice"] == 0


def test_drive_health_is_read_through_the_helper_and_cached(admin, monkeypatch):
    settings = load_settings()
    volume = _volume(stable_id="fs:HEALTH", mountpoint=str(settings.mount_root / "CHILLDRIVE"))
    calls: list[dict] = []

    def fake_helper(_settings, payload, timeout=20.0):
        calls.append(payload)
        assert payload["action"] == "storage.health"
        assert payload["params"]["device"] == "/dev/sdb1"
        return {"ok": True, "result": {
            "supported": True, "passed": True, "summary": "SMART passed.",
            "temperature_c": 34, "power_on_hours": 120, "faults": [], "device": "/dev/sdb1",
        }}

    monkeypatch.setattr(storage.platform_info, "helper_available", lambda: True)
    monkeypatch.setattr(storage.sys, "platform", "linux")
    monkeypatch.setattr(storage, "_helper_call", fake_helper)
    storage._health_cache.clear()

    first = storage.drive_health(settings, volume)
    second = storage.drive_health(settings, volume)
    assert first["supported"] is True and first["passed"] is True
    assert first["summary"] == "SMART passed."
    assert first["temperature_c"] == 34
    assert len(calls) == 1, "health is cached instead of running smartctl on every poll"
    assert second == first


def test_filesystem_support_covers_the_documented_families(admin):
    rows = storage.filesystem_support()
    by_name = {row["name"]: row for row in rows}
    assert set(by_name) == {"ext4", "FAT32", "exFAT", "NTFS"}
    for row in rows:
        assert isinstance(row["available"], bool)
        assert "note" in row and "driver" in row


def test_helper_health_and_kernel_logs_are_read_only(monkeypatch):
    ctx = policy.Context(
        data_dir=Path("/tmp/aurora-test-data"), mount_root=Path("/tmp/aurora-test-data/mnt"),
        db_path=Path("/tmp/aurora-test-data/aurora.db"), dry_run=False,
    )
    monkeypatch.setattr(policy, "_is_system_device", lambda device: False)
    smart_json = json.dumps({
        "smart_status": {"passed": True},
        "temperature": {"current": 31},
        "power_on_time": {"hours": 12},
        "ata_smart_attributes": {"table": [{"id": 5, "raw": {"value": 2}}]},
    })

    def fake_run(argv, timeout=60):
        if argv[0].endswith("smartctl") or argv[0] == "smartctl":
            return subprocess.CompletedProcess(argv, 0, smart_json, "")
        return subprocess.CompletedProcess(
            argv, 0,
            "Dec 25 usb 1-1: over-current change\nDec 25 unrelated line\nDec 25 EXT4-fs (sda1): mounted filesystem\n",
            "",
        )

    monkeypatch.setattr(policy, "_run", fake_run)
    monkeypatch.setattr(policy.shutil, "which", lambda name: "/usr/sbin/smartctl" if name == "smartctl" else "/usr/bin/journalctl")

    health = policy.handle(ctx, {"protocol": 1, "action": "storage.health", "params": {"device": "/dev/sdb1"}}, peer="test")
    assert health["supported"] is True and health["passed"] is True
    assert health["temperature_c"] == 31
    assert any("Reallocated sectors: 2" in item for item in health["faults"])

    logs = policy.handle(ctx, {"protocol": 1, "action": "storage.kernel_logs", "params": {"lines": 50}}, peer="test")
    assert logs["source"] == "journalctl"
    assert any("over-current" in line for line in logs["lines"])
    assert all("unrelated" not in line for line in logs["lines"])

    with pytest.raises(policy.HelperError) as exc:
        policy.handle(ctx, {"protocol": 1, "action": "storage.health", "params": {"device": "/etc/passwd"}}, peer="test")
    assert exc.value.code == "invalid_device"
