from __future__ import annotations

import copy
import dataclasses
from pathlib import Path

import pytest

from aurora_api import db
from aurora_api.config import ensure_directories, load_settings
from aurora_services import storage


def demo_settings():
    settings = dataclasses.replace(load_settings(), demo_mode=True)
    ensure_directories(settings)
    return settings


# ---------------------------------------------------------------------------
# 1.0.7: the Storage flow is simple (plug in, use; no approve or take over)
# ---------------------------------------------------------------------------

def test_an_unmounted_plug_in_drive_is_ready_to_mount_without_approval(admin, monkeypatch):
    settings = demo_settings()
    monkeypatch.setattr(storage.platform_info, "helper_available", lambda: True)
    volume = storage.Volume(
        stable_id="fs:SPARE", name="sdc1", device="/dev/sdc1", fstype="exfat", size=1,
        removable=True, transport="usb", approved=False,
    )
    storage._derive_linux_state(volume, settings)
    assert volume.state == "unmounted"
    assert volume.capabilities["mount"] is True
    assert volume.capabilities["adopt"] is False


def test_an_unapproved_plug_in_drive_mounts_with_no_approval_click(admin, monkeypatch):
    """1.0.7: plug in the stick and Aurora mounts it; no approve step exists."""
    settings = dataclasses.replace(load_settings(), demo_mode=False)
    ensure_directories(settings)
    target = settings.mount_root / "CHILLDRIVE"
    state = {"mountpoint": None}
    calls: list[dict] = []

    def fake_discover(*_args, **_kwargs):
        with db.session(settings) as conn:
            row = conn.execute(
                "SELECT approved, auto_mount, read_only FROM volumes WHERE stable_id = ?",
                ("fs:CHILL",),
            ).fetchone()
        return [storage.Volume(
            stable_id="fs:CHILL", name="sda1", device="/dev/sda1", label="CHILLDRIVE",
            fstype="exfat", size=1, removable=True, transport="usb",
            approved=bool(row["approved"]) if row else False,
            auto_mount=bool(row["auto_mount"]) if row else False,
            read_only=bool(row["read_only"]) if row else False,
            mountpoint=state["mountpoint"],
        )]

    def fake_helper(_settings, payload, timeout=20.0):
        calls.append(payload)
        if payload["action"] == "storage.mount":
            assert payload["params"]["target"] == str(target)
            assert payload["params"]["read_only"] is False
            state["mountpoint"] = str(target)
            return {"ok": True, "result": {"mounted": True}}
        raise AssertionError(f"unexpected helper action {payload['action']}")

    monkeypatch.setattr(storage, "discover", fake_discover)
    monkeypatch.setattr(storage, "_helper_call", fake_helper)
    monkeypatch.setattr(storage, "_sibling_names", lambda *_a, **_k: set())
    monkeypatch.setattr(storage.platform_info, "probe_mount_support", lambda: (True, ""))
    monkeypatch.setattr(
        storage, "probe_access",
        lambda volume, cache=True: {"checked": True, "read": True, "write": True, "reason": ""},
    )

    volume = storage.mount(settings, "fs:CHILL", "tester")
    assert volume["mountpoint"] == str(target)
    assert [call["action"] for call in calls] == ["storage.mount"]
    with db.session(settings) as conn:
        row = conn.execute(
            "SELECT approved, auto_mount, read_only FROM volumes WHERE stable_id = ?", ("fs:CHILL",)
        ).fetchone()
    assert row["approved"] == 1 and row["auto_mount"] == 1 and row["read_only"] == 0


def test_a_system_mounted_drive_counts_as_mounted_in_the_summary(admin, monkeypatch):
    settings = demo_settings()
    stick = storage.Volume(
        stable_id="fs:STICK", name="sdb1", device="/dev/sdb1", label="STICK", fstype="exfat", size=100,
        used=40, free=60, removable=True, transport="usb", mountpoint="/media/pi/STICK",
        state="mounted", access={"checked": True, "read": True, "write": True, "reason": ""},
    )
    spare = storage.Volume(
        stable_id="fs:SPARE", name="sdc1", device="/dev/sdc1", label="SPARE", fstype="exfat", size=50,
        removable=True, transport="usb", state="unmounted",
    )
    monkeypatch.setattr(storage, "discover_with_access", lambda *a, **k: [stick, spare])
    body = storage.summary(settings)
    assert body["mounted"] == 1
    assert body["mounted_external"] == 1


def test_a_drive_unmounted_by_hand_is_not_remounted_by_the_watcher(admin, monkeypatch):
    """Pressing Unmount must not be undone by the auto-mounter a few seconds later."""
    settings = dataclasses.replace(load_settings(), demo_mode=False)
    ensure_directories(settings)
    state = {"present": True, "mountpoint": str(settings.mount_root / "STICK")}
    calls: list[str] = []

    def fake_discover(*_args, **_kwargs):
        if not state["present"]:
            return []
        return [storage.Volume(
            stable_id="fs:STICK", name="sdb1", device="/dev/sdb1", label="STICK", fstype="exfat",
            size=1, removable=True, transport="usb", approved=True, auto_mount=True,
            read_only=False, mountpoint=state["mountpoint"],
        )]

    def fake_helper(_settings, payload, timeout=20.0):
        calls.append(payload["action"])
        if payload["action"] == "storage.unmount":
            state["mountpoint"] = None
            return {"ok": True, "result": {"unmounted": True}}
        raise AssertionError(f"unexpected helper action {payload['action']}")

    def fake_mount(_settings, stable_id, actor):
        calls.append("mount")
        state["mountpoint"] = str(settings.mount_root / "STICK")
        return {"mountpoint": state["mountpoint"]}

    monkeypatch.setattr(storage, "discover", fake_discover)
    monkeypatch.setattr(storage, "_helper_call", fake_helper)
    monkeypatch.setattr(storage, "mount", fake_mount)
    monkeypatch.setattr(storage.platform_info, "probe_mount_support", lambda: (True, ""))
    monkeypatch.setattr(storage.platform_info, "helper_available", lambda: True)
    monkeypatch.setattr(storage, "probe_access", lambda vol, cache=True: {"read": True, "write": True, "reason": ""})

    storage.unmount(settings, "fs:STICK", "tester")
    assert state["mountpoint"] is None
    assert storage.AutoMounter(settings).run_once() == []
    assert calls == ["storage.unmount"]

    # Unplug it and plug it in again: the watcher mounts it by itself.
    state["present"] = False
    storage.AutoMounter(settings).run_once()
    state["present"] = True
    results = storage.AutoMounter(settings).run_once()
    assert [row["outcome"] for row in results] == ["mounted"]


def test_discovery_is_read_only_and_labels_demo_volumes(admin):
    settings = demo_settings()
    volumes = storage.discover(settings, fresh=True)
    assert volumes, "demo fixtures should be present"
    assert all(volume.demo for volume in volumes)
    assert any(volume.state == "system" for volume in volumes)
    assert any(volume.state == "unformatted" for volume in volumes)
    # Every demo volume carries an explicit warning and none was mounted.
    assert all(volume.warnings for volume in volumes)
    assert all(volume.mountpoint is None for volume in volumes if not volume.system)


def test_unapproved_volume_cannot_be_approved_for_auto_mount(admin):
    settings = demo_settings()
    with pytest.raises(storage.StorageError) as exc:
        storage.approve(
            settings,
            "fs:DEMO-BACKUP-0001",
            approved=False,
            auto_mount=True,
            read_only=True,
            label="",
            role="backups",
            actor="tester",
        )
    assert exc.value.code == "invalid_policy"


def test_system_volume_cannot_be_approved(admin):
    settings = demo_settings()
    with pytest.raises(storage.StorageError) as exc:
        storage.approve(
            settings,
            "part:DEMO-SYSTEM-0001",
            approved=True,
            auto_mount=False,
            read_only=True,
            label="",
            role="general",
            actor="tester",
        )
    assert exc.value.code == "protected_device"


def test_forged_volume_identifier_is_rejected(admin):
    settings = demo_settings()
    for forged in ("/dev/sda1", "../etc", "fs:", ""):
        with pytest.raises(storage.StorageError) as exc:
            storage.find_volume(settings, forged)
        assert exc.value.code == "invalid_identity"

    with pytest.raises(storage.StorageError) as exc:
        storage.find_volume(settings, "win:abc")
    assert exc.value.code == "not_found"


def test_validate_mount_rejects_unsafe_targets(admin, tmp_path):
    settings = demo_settings()
    target = settings.mount_root / "unsafe"
    target.mkdir(parents=True, exist_ok=True)
    (target / "existing.txt").write_text("do not shadow", encoding="utf-8")

    volume = storage.Volume(
        stable_id="fs:TEST-UUID",
        name="sdz1",
        device="/dev/sdz1",
        fstype="ext4",
        size=1000,
        approved=True,
        removable=True,
        state="unmounted",
    )
    problems = storage.validate_mount(settings, volume, target)
    assert any("not empty" in problem for problem in problems)

    outside = tmp_path / "outside"
    outside.mkdir()
    problems = storage.validate_mount(settings, volume, outside)
    assert any("outside" in problem for problem in problems)

    # 1.0.7 has no approval step: an unapproved plug-in drive is mountable.
    unapproved = dataclasses.replace(volume, approved=False)
    assert not any("approved" in problem for problem in storage.validate_mount(settings, unapproved, target))

    # Internal disks and other non plug-in devices are still refused.
    fixed = dataclasses.replace(volume, removable=False, hotplug=False, transport="sata")
    assert any("not a plug-in drive" in problem for problem in storage.validate_mount(settings, fixed, target))

    unsupported = dataclasses.replace(volume, fstype="reiserfs")
    assert any("not supported" in problem for problem in storage.validate_mount(settings, unsupported, target))

    mounted = dataclasses.replace(volume, mountpoint="/mnt/elsewhere")
    assert any("already mounted" in problem for problem in storage.validate_mount(settings, mounted, target))


def test_mount_is_unavailable_without_a_linux_helper(admin):
    settings = demo_settings()
    if Path("/run/aurora/helper.sock").exists():
        pytest.skip("A real helper is present on this host")
    with pytest.raises(storage.StorageError) as exc:
        storage.mount(settings, "fs:DEMO-MEDIA-0001", "tester")
    assert exc.value.code == "not_supported"


def test_no_destructive_endpoints_exist(admin):
    paths = set(admin.app.openapi()["paths"])
    forbidden = ("format", "mkfs", "partition", "wipe", "erase", "repair")
    assert paths
    assert not any(any(word in path.lower() for word in forbidden) for path in paths)


def test_discovery_lists_mass_storage_devices_only():
    """Kernel pseudo devices, mapping layers and optical drives never appear."""
    nodes = [
        {"name": "loop0", "type": "loop", "path": "/dev/loop0", "size": 1},
        # A zram device is reported as a plain disk, so the name has to catch it.
        {"name": "zram0", "type": "disk", "path": "/dev/zram0", "size": 1},
        {"name": "ram7", "type": "disk", "path": "/dev/ram7", "size": 1},
        {"name": "sr0", "type": "rom", "path": "/dev/sr0", "size": 1},
        {"name": "nbd0", "type": "disk", "path": "/dev/nbd0", "size": 1},
        {
            "name": "dm-0", "type": "lvm", "path": "/dev/dm-0", "size": 1,
            "children": [{"name": "dm-1", "type": "crypt", "path": "/dev/dm-1", "uuid": "crypt-uuid"}],
        },
        {
            "name": "md0", "type": "raid1", "path": "/dev/md0", "size": 1,
            "children": [
                {"name": "md0p1", "type": "part", "path": "/dev/md0p1", "uuid": "raid-part", "fstype": "ext4"}
            ],
        },
        {"name": "mmcblk0boot0", "type": "disk", "path": "/dev/mmcblk0boot0", "size": 1},
        {
            "name": "sda", "type": "disk", "path": "/dev/sda", "size": 1000, "tran": "usb", "rm": True,
            "children": [
                {"name": "sda1", "type": "part", "path": "/dev/sda1", "uuid": "usb-uuid", "fstype": "exfat", "label": "STICK"}
            ],
        },
        {
            "name": "mmcblk0", "type": "disk", "path": "/dev/mmcblk0", "size": 2000,
            "children": [
                {"name": "mmcblk0p1", "type": "part", "path": "/dev/mmcblk0p1", "partuuid": "root-part",
                 "fstype": "ext4", "mountpoints": ["/"]}
            ],
        },
        {
            "name": "nvme0n1", "type": "disk", "path": "/dev/nvme0n1", "size": 4000, "tran": "nvme",
            "children": [
                {"name": "nvme0n1p1", "type": "part", "path": "/dev/nvme0n1p1", "uuid": "nvme-uuid", "fstype": "ext4"}
            ],
        },
    ]

    volumes, excluded = storage.classify_nodes(nodes, system_names={"mmcblk0p1"})

    assert {volume.name for volume in volumes} == {
        "sda", "sda1", "mmcblk0", "mmcblk0p1", "nvme0n1", "nvme0n1p1"
    }
    assert {item["name"] for item in excluded} == {
        "loop0", "zram0", "ram7", "sr0", "nbd0", "dm-0", "md0", "mmcblk0boot0"
    }
    # Nothing below an ignored device is walked: a partition of a loop or
    # device-mapper node is not storage hardware either, so it is neither
    # listed nor reported as its own device.
    assert "md0p1" not in {item["name"] for item in excluded}
    assert "dm-1" not in {item["name"] for item in excluded}
    kinds = {item["kind"] for item in excluded}
    assert "loop device (disk image)" in kinds
    assert "RAM-backed device" in kinds
    assert "optical drive" in kinds
    assert "network block device" in kinds
    assert "device-mapper layer (LVM or encryption)" in kinds
    assert "software RAID array" in kinds
    assert "eMMC boot or RPMB partition" in kinds
    # The system SD card stays visible and flagged rather than disappearing.
    assert {volume.name for volume in volumes if volume.system} == {"mmcblk0p1"}
    # Partitions of an ignored device are ignored with it, never listed alone.
    assert not any(volume.name == "md0p1" for volume in volumes)


def test_unknown_device_class_is_excluded_rather_than_guessed():
    volumes, excluded = storage.classify_nodes([{"name": "weird0", "type": "quantum", "size": 10}])
    assert volumes == []
    assert excluded == [
        {"name": "weird0", "kind": "unsupported device class 'quantum'", "device": "/dev/weird0"}
    ]


def test_only_plug_in_mass_storage_is_listed():
    """USB and SD hardware is offered; an internal disk never is."""
    volumes = [
        storage.Volume(stable_id="fs:STICK", name="sdb1", device="/dev/sdb1", fstype="exfat",
                       size=1, removable=True, parent="sdb"),
        storage.Volume(stable_id="", name="sdb", device="/dev/sdb", size=1, removable=True),
        storage.Volume(stable_id="fs:INTERNAL", name="sda1", device="/dev/sda1", fstype="ext4",
                       size=1, parent="sda"),
        storage.Volume(stable_id="", name="sda", device="/dev/sda", size=1),
        storage.Volume(stable_id="fs:MEDIAPART", name="sdc1", device="/dev/sdc1", fstype="vfat",
                       size=1, parent="sdc", mountpoint="/media/pi/CARD"),
        storage.Volume(stable_id="", name="sdc", device="/dev/sdc", size=1),
    ]
    kept, filtered = storage.external_mass_storage(volumes)
    assert {volume.name for volume in kept} == {"sdb", "sdb1", "sdc", "sdc1"}
    assert {item["name"] for item in filtered} == {"sda", "sda1"}
    assert {item["kind"] for item in filtered} == {"internal disk, not a plug-in drive"}
    # A partition mounted under a media root is media even when the kernel does
    # not call it removable: the desktop already treated it as plug-in storage.
    assert any(volume.mountpoint == "/media/pi/CARD" for volume in kept)


def test_internal_disks_stay_out_and_no_setting_widens_it(admin, monkeypatch):
    settings = demo_settings()
    nodes = [
        {"name": "sdb", "type": "disk", "path": "/dev/sdb", "size": 2, "tran": "usb", "rm": True,
         "children": [{"name": "sdb1", "type": "part", "path": "/dev/sdb1", "uuid": "usb-uuid",
                       "fstype": "exfat", "label": "STICK"}]},
        {"name": "sda", "type": "disk", "path": "/dev/sda", "size": 3, "tran": "sata",
         "children": [{"name": "sda1", "type": "part", "path": "/dev/sda1", "uuid": "internal-uuid",
                       "fstype": "ext4"}]},
    ]
    monkeypatch.setattr(storage, "_lsblk", lambda: copy.deepcopy(nodes))
    monkeypatch.setattr(storage, "_root_device_names", lambda: set())
    monkeypatch.setattr(storage.platform_info, "helper_available", lambda: False)
    monkeypatch.setattr(storage.sys, "platform", "linux")

    names = {volume.name for volume in storage.discover(settings, include_demo=False, fresh=True)}
    assert names == {"sdb", "sdb1"}
    report = storage.excluded_report()
    assert report["filtered_count"] == 2
    assert report["filtered"][0]["examples"] == ["sda", "sda1"]
    assert "Internal disks are never listed" in report["scope_policy"]

    # A leftover value from an older build must not widen the listing: the rule
    # is fixed, so the internal disk stays out however the database is edited.
    with db.session(settings) as conn:
        db.set_setting(conn, "storage.discovery_scope", "all")
    names = {volume.name for volume in storage.discover(settings, include_demo=False, fresh=True)}
    assert names == {"sdb", "sdb1"}
    assert storage.excluded_report()["filtered_count"] == 2

    # And the setting is no longer offered at all.
    from aurora_api.routes import settings as settings_routes

    assert "storage.discovery_scope" not in settings_routes.SCHEMA


def _patched_volume(monkeypatch, **overrides):
    """A settings object whose discovery returns one volume built from overrides."""
    settings = demo_settings()
    fields = {
        "stable_id": "fs:STICK", "name": "sdb1", "device": "/dev/sdb1", "fstype": "exfat",
        "size": 1, "approved": True, "mountpoint": "/media/pi/STICK",
    }
    fields.update(overrides)
    volume = storage.Volume(**fields)
    monkeypatch.setattr(storage, "discover", lambda *args, **kwargs: [volume])
    monkeypatch.setattr(storage.platform_info, "probe_mount_support", lambda: (True, ""))
    return settings


def test_adopt_only_releases_mounts_under_a_media_root(admin, monkeypatch):
    settings = _patched_volume(monkeypatch, mountpoint="/srv/data")
    with pytest.raises(storage.StorageError) as exc:
        storage.adopt(settings, "fs:STICK", "tester")
    assert exc.value.code == "not_managed"


def test_adopt_requires_a_current_mount(admin, monkeypatch):
    settings = _patched_volume(monkeypatch, mountpoint=None)
    with pytest.raises(storage.StorageError) as exc:
        storage.adopt(settings, "fs:STICK", "tester")
    assert exc.value.code == "not_mounted"

    settings = _patched_volume(monkeypatch, mountpoint=None)
    managed = storage.Volume(
        stable_id="fs:STICK", name="sdb1", device="/dev/sdb1", fstype="exfat", size=1,
        approved=True, mountpoint=str(settings.mount_root / "STICK"),
    )
    monkeypatch.setattr(storage, "discover", lambda *args, **kwargs: [managed])
    with pytest.raises(storage.StorageError) as exc:
        storage.adopt(settings, "fs:STICK", "tester")
    assert exc.value.code == "already_managed"


def test_adopt_releases_the_system_mount_before_mounting(admin, monkeypatch):
    """Unmount where the desktop put it, then mount under Aurora's own root."""
    settings = demo_settings()
    target = settings.mount_root / "STICK"
    state = {"mountpoint": "/media/pi/STICK"}
    calls: list[str] = []

    def fake_discover(*_args, **_kwargs):
        return [storage.Volume(
            stable_id="fs:STICK", name="sdb1", device="/dev/sdb1", fstype="exfat", size=1,
            approved=True, removable=True, transport="usb", mountpoint=state["mountpoint"],
        )]

    def fake_helper(_settings, payload, timeout=20.0):
        action = payload["action"]
        calls.append(action)
        if action == "storage.unmount":
            assert payload["params"]["target"] == "/media/pi/STICK"
            state["mountpoint"] = None
            return {"ok": True, "result": {"unmounted": True}}
        if action == "storage.mount":
            assert payload["params"]["target"] == str(target)
            state["mountpoint"] = str(target)
            return {"ok": True, "result": {"mounted": True}}
        raise AssertionError(f"unexpected helper action {action}")

    monkeypatch.setattr(storage, "discover", fake_discover)
    monkeypatch.setattr(storage, "_helper_call", fake_helper)
    monkeypatch.setattr(storage.platform_info, "probe_mount_support", lambda: (True, ""))

    volume = storage.adopt(settings, "fs:STICK", "tester")
    assert calls == ["storage.unmount", "storage.mount"]
    assert volume["mountpoint"] == str(target)
    assert storage.mounted_outside("/media/pi/STICK") is True
    for path in ("/media", "/run/media", "/mnt", "/srv/data", ""):
        assert storage.mounted_outside(path) is False


def test_system_mounted_drives_are_used_where_they_are(admin, monkeypatch):
    """1.0.7: a drive the system mounted shows as mounted, with no take-over step."""
    settings = demo_settings()
    monkeypatch.setattr(storage.platform_info, "helper_available", lambda: True)
    volume = storage.Volume(
        stable_id="fs:STICK", name="sdb1", device="/dev/sdb1", fstype="exfat", size=1,
        mountpoint="/media/pi/STICK", removable=True,
    )
    storage._derive_linux_state(volume, settings)
    assert volume.state == "mounted"
    assert volume.capabilities["adopt"] is False
    assert volume.capabilities["mount"] is False
    # 1.0.8: a mount the computer desktop owns is never unmounted from the card.
    assert volume.capabilities["unmount"] is False
    assert volume.capabilities["eject"] is False
    assert "computer desktop" in volume.capabilities["reason"]

    # No approval record is needed to list the drive as mounted and usable.
    unapproved = dataclasses.replace(volume, approved=False, capabilities={})
    storage._derive_linux_state(unapproved, settings)
    assert unapproved.state == "mounted"
    assert unapproved.capabilities["adopt"] is False

    read_only = dataclasses.replace(volume, read_only=True, capabilities={})
    storage._derive_linux_state(read_only, settings)
    assert read_only.state == "read-only"

    elsewhere = dataclasses.replace(volume, mountpoint="/srv/data", capabilities={})
    storage._derive_linux_state(elsewhere, settings)
    assert elsewhere.state == "mounted"
    assert elsewhere.capabilities["adopt"] is False
    assert not elsewhere.capabilities["unmount"]
    assert "uses it where it is" in elsewhere.capabilities["reason"]



def test_discovery_reports_what_it_ignored(admin):
    settings = demo_settings()
    storage.discover(settings, fresh=True)
    report = storage.excluded_report()
    assert report["mass_storage_only"] is True
    assert "Mass storage only" in report["policy"]
    assert report["count"] == 0 and report["groups"] == []


def test_storage_api_exposes_the_discovery_policy(admin):
    response = admin.get("/api/v1/storage?fresh=1")
    assert response.status_code == 200
    body = response.json()
    assert body["discovery"]["mass_storage_only"] is True
    assert "Mass storage only" in body["discovery"]["policy"]
    assert body["count"] == len(body["volumes"])
    for group in body["discovery"]["groups"]:
        assert group["count"] >= 1 and group["examples"]


def test_storage_summary_counts_mounted_volumes(admin):
    settings = demo_settings()
    summary = storage.summary(settings)
    assert summary["count"] == len(storage.discover(settings))
    assert summary["mount_supported"] is False or isinstance(summary["mount_supported"], bool)
    assert summary["demo_mode"] is True


# ---------------------------------------------------------------------------
# Access: "mounted" is not the same as "usable"
# ---------------------------------------------------------------------------

posix_only = pytest.mark.skipif(storage.os.name != "posix", reason="POSIX permissions")
not_root = pytest.mark.skipif(
    hasattr(storage.os, "geteuid") and storage.os.geteuid() == 0,
    reason="root ignores file permissions",
)


@posix_only
def test_a_read_only_mount_is_reported_as_read_only_not_writable(admin, tmp_path):
    settings = demo_settings()
    point = tmp_path / "STICK"
    point.mkdir()
    (point / "notes.txt").write_text("hello", encoding="utf-8")
    volume = storage.Volume(
        stable_id="fs:STICK", name="sdb1", device="/dev/sdb1", fstype="exfat",
        size=1, approved=True, mountpoint=str(point), read_only=True,
    )
    access = storage.probe_access(volume, cache=False)
    assert access["checked"] is True
    assert access["read"] is True
    # The kernel would refuse the write anyway; the answer is about the flag.
    assert access["write"] is False
    assert "read/write" in access["reason"]


@posix_only
@not_root
def test_a_mount_aurora_cannot_write_to_says_whose_it_is(admin, tmp_path):
    """The old behaviour was a raw permission error from an upload."""
    settings = demo_settings()
    point = tmp_path / "STICK"
    point.mkdir()
    point.chmod(0o555)
    try:
        volume = storage.Volume(
            stable_id="fs:STICK", name="sdb1", device="/dev/sdb1", fstype="ext4",
            size=1, approved=True, mountpoint=str(point), read_only=False,
        )
        access = storage.probe_access(volume, cache=False)
        assert access["read"] is True
        assert access["write"] is False
        assert access["mode"] == "0555"
        assert "read-only for Aurora" in access["reason"]
        assert "Use for Aurora Library" in access["reason"]
        assert access["owner"]
    finally:
        point.chmod(0o755)


def test_read_only_switch_is_saved_without_an_approval_step(admin, monkeypatch):
    """1.0.7: the Storage switch is the only step; no approve click is needed."""
    settings = _patched_volume(monkeypatch, approved=False, mountpoint=None)
    storage.set_access(settings, "fs:STICK", read_only=True, actor="tester")
    with db.session(settings) as conn:
        row = conn.execute(
            "SELECT approved, auto_mount, read_only FROM volumes WHERE stable_id = ?", ("fs:STICK",)
        ).fetchone()
    assert row["approved"] == 1 and row["auto_mount"] == 1 and row["read_only"] == 1


def test_switching_to_read_write_remounts_the_drive(admin, monkeypatch):
    """Approving read/write on a mounted read-only drive used to change nothing."""
    settings = demo_settings()
    target = settings.mount_root / "STICK"
    state = {"mountpoint": None, "read_only": True}
    calls: list[tuple[str, dict]] = []

    def fake_discover(*_args, **_kwargs):
        with db.session(settings) as conn:
            row = conn.execute(
                "SELECT read_only FROM volumes WHERE stable_id = ?", ("fs:STICK",)
            ).fetchone()
        policy_read_only = bool(row[0]) if row else False
        mounted = state["mountpoint"] is not None
        return [storage.Volume(
            stable_id="fs:STICK", name="sdb1", device="/dev/sdb1", fstype="exfat", size=1,
            approved=True, mountpoint=state["mountpoint"], removable=True, transport="usb",
            read_only=state["read_only"] if mounted else policy_read_only,
        )]

    def fake_helper(_settings, payload, timeout=20.0):
        action, params = payload["action"], payload["params"]
        calls.append((action, params))
        if action == "storage.mount":
            assert params["read_only"] is False, "the drive was mounted read-only again"
            state.update(mountpoint=str(target), read_only=False)
            return {"ok": True, "result": {"mounted": True}}
        if action == "storage.unmount":
            state["mountpoint"] = None
            return {"ok": True, "result": {"unmounted": True}}
        raise AssertionError(f"unexpected helper action {action}")

    monkeypatch.setattr(storage, "discover", fake_discover)
    monkeypatch.setattr(storage, "_helper_call", fake_helper)
    monkeypatch.setattr(storage.platform_info, "probe_mount_support", lambda: (True, ""))
    monkeypatch.setattr(storage, "probe_access", lambda volume, cache=True: {"checked": False, "read": None, "write": None, "reason": ""})
    monkeypatch.setattr(storage, "_sibling_names", lambda *_a, **_k: set())

    # The drive is approved read-only and mounted read-only, exactly as a
    # cautious first approval leaves it. `discover` normally creates this row.
    with db.session(settings) as conn:
        conn.execute(
            "INSERT INTO volumes(stable_id, read_only, first_seen, last_seen) VALUES (?, 1, ?, ?)",
            ("fs:STICK", db.utcnow(), db.utcnow()),
        )
    state["mountpoint"] = str(target)
    volume = storage.set_access(settings, "fs:STICK", read_only=False, actor="tester")
    assert [action for action, _ in calls] == ["storage.unmount", "storage.mount"]
    assert volume["mountpoint"] == str(target)
    assert volume["read_only"] is False

    # And the choice survives a reload: the policy now says read/write.
    with db.session(settings) as conn:
        row = conn.execute(
            "SELECT read_only FROM volumes WHERE stable_id = ?", ("fs:STICK",)
        ).fetchone()
    assert row[0] == 0


def test_grant_access_needs_a_mount_aurora_manages(admin, monkeypatch):
    settings = _patched_volume(monkeypatch, mountpoint=None)
    with pytest.raises(storage.StorageError) as exc:
        storage.grant_access(settings, "fs:STICK", recursive=False, actor="tester")
    assert exc.value.code == "not_mounted"

    settings = _patched_volume(monkeypatch, mountpoint="/srv/data")
    with pytest.raises(storage.StorageError) as exc:
        storage.grant_access(settings, "fs:STICK", recursive=False, actor="tester")
    assert exc.value.code == "not_managed"


def test_grant_access_asks_the_helper_and_reports_the_result(admin, monkeypatch):
    settings = demo_settings()
    point = settings.mount_root / "STICK"
    payloads: list[dict] = []

    def fake_helper(_settings, payload, timeout=20.0):
        payloads.append(payload)
        return {"ok": True, "result": {"changed": 3, "skipped": 0, "truncated": False, "uid": 998, "gid": 998}}

    volume = storage.Volume(
        stable_id="fs:STICK", name="sdb1", device="/dev/sdb1", fstype="ext4", size=1,
        approved=True, mountpoint=str(point),
    )
    monkeypatch.setattr(storage, "discover", lambda *a, **k: [volume])
    monkeypatch.setattr(storage, "_helper_call", fake_helper)
    monkeypatch.setattr(
        storage, "probe_access",
        lambda vol, cache=True: {"checked": True, "read": True, "write": True, "reason": ""},
    )

    result = storage.grant_access(settings, "fs:STICK", recursive=True, actor="tester")
    assert payloads[0]["action"] == "storage.grant_access"
    assert payloads[0]["params"] == {"target": str(point), "recursive": True}
    assert result["repair"]["changed"] == 3
    assert result["access"]["write"] is True


def test_access_endpoints_are_wired_and_report_unknown_devices_plainly(admin):
    response = admin.post("/api/v1/storage/volumes/fs:STICK/access", json={"read_only": False})
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"

    response = admin.post("/api/v1/storage/volumes/fs:STICK/grant-access", json={"recursive": True})
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"

    body = admin.get("/api/v1/storage?fresh=1").json()
    assert isinstance(body.get("read_only"), int)


def test_auto_mounter_prepares_a_plugged_in_usb_drive_for_the_vault(admin, monkeypatch):
    """A plugged-in USB drive is approved read/write and mounted without a click."""
    settings = dataclasses.replace(load_settings(), demo_mode=False)
    ensure_directories(settings)
    state = {"mounted": False}
    usb = storage.Volume(
        stable_id="fs:USB-AUTO", name="sdb1", device="/dev/sdb1", label="USB", fstype="exfat",
        size=1, removable=True, transport="usb",
    )
    internal = storage.Volume(
        stable_id="disk:INTERNAL", name="sda1", device="/dev/sda1", label="DATA", fstype="ext4",
        size=1, removable=False, transport="sata",
    )

    def fake_discover(*_args, **_kwargs):
        with db.session(settings) as conn:
            row = conn.execute(
                "SELECT approved, read_only, auto_mount FROM volumes WHERE stable_id = ?",
                ("fs:USB-AUTO",),
            ).fetchone()
        return [
            dataclasses.replace(
                usb,
                approved=bool(row["approved"]) if row else False,
                read_only=bool(row["read_only"]) if row else False,
                auto_mount=bool(row["auto_mount"]) if row else False,
                state="mounted" if state["mounted"] else "detected",
                mountpoint=str(settings.mount_root / "USB") if state["mounted"] else None,
            ),
            internal,
        ]

    def fake_mount(_settings, stable_id, actor):
        assert stable_id == "fs:USB-AUTO"
        state["mounted"] = True
        return {"mountpoint": str(settings.mount_root / "USB")}

    monkeypatch.setattr(storage, "discover", fake_discover)
    monkeypatch.setattr(storage, "mount", fake_mount)
    monkeypatch.setattr(storage, "probe_access", lambda vol, cache=True: {"read": True, "write": True, "reason": ""})
    monkeypatch.setattr(storage.platform_info, "helper_available", lambda: True)
    monkeypatch.setattr(storage, "grant_access", lambda *a, **k: {"access": {"write": True}})

    results = storage.AutoMounter(settings).run_once()
    assert [row["stable_id"] for row in results] == ["fs:USB-AUTO"]
    assert results[0]["outcome"] == "mounted"
    with db.session(settings) as conn:
        row = conn.execute(
            "SELECT approved, auto_mount, read_only FROM volumes WHERE stable_id = ?", ("fs:USB-AUTO",)
        ).fetchone()
    assert row["approved"] == 1 and row["auto_mount"] == 1 and row["read_only"] == 0
    assert storage.is_plug_in(usb) is True
    assert storage.is_plug_in(internal) is False


# ---------------------------------------------------------------------------
# 1.0.6: the kernel mount table is the truth (the Pi "already mounted" bug)
# ---------------------------------------------------------------------------

def test_discovery_uses_the_kernel_mount_table_when_lsblk_misses_a_mount(admin, monkeypatch):
    """The Pi bug: lsblk said unmounted while the kernel had the drive mounted.

    The helper read /proc/self/mountinfo and refused the next mount with
    already_mounted; discovery read lsblk's MOUNTPOINTS, which was empty (a FUSE
    exfat mount carries an anonymous device number there). The kernel table is
    reconciled with lsblk, so a mount the helper can see is always shown.
    """
    settings = dataclasses.replace(load_settings(), demo_mode=False)
    ensure_directories(settings)
    managed = settings.mount_root / "CHILLDRIVE"
    nodes = [
        {"name": "sda", "type": "disk", "path": "/dev/sda", "size": 30_000_000_000,
         "tran": "usb", "rm": True,
         "children": [
             {"name": "sda1", "type": "part", "path": "/dev/sda1", "uuid": "CHILL-UUID",
              "fstype": "exfat", "fsver": "1.0", "label": "CHILLDRIVE",
              "size": 30_000_000_000, "mountpoints": [None]}
         ]},
    ]
    mounts = [{
        "mountpoint": str(managed), "root": "/", "devno": "0:52", "fstype": "fuse.exfat",
        "source": "/dev/sda1", "read_only": False,
    }]
    monkeypatch.setattr(storage, "_lsblk", lambda: copy.deepcopy(nodes))
    monkeypatch.setattr(storage, "_root_device_names", lambda: set())
    monkeypatch.setattr(storage, "_kernel_mounts", lambda: copy.deepcopy(mounts))
    monkeypatch.setattr(storage, "_device_devno", lambda name: "")
    monkeypatch.setattr(storage.platform_info, "helper_available", lambda: True)
    monkeypatch.setattr(storage.sys, "platform", "linux")
    monkeypatch.setattr(storage, "_disk_usage", lambda path: (100, 200))
    monkeypatch.setattr(
        storage, "probe_access",
        lambda volume, cache=True: {"checked": True, "read": True, "write": True, "reason": ""},
    )

    volumes = storage.discover(settings, include_demo=False, fresh=True)
    stick = next(volume for volume in volumes if volume.name == "sda1")
    assert stick.mountpoint == str(managed)
    assert stick.state == "mounted"
    assert stick.capabilities["unmount"] is True
    summary = storage.summary(settings, fresh=True)
    assert summary["mounted"] == 1

    # A device mounted by a kernel driver matches on its major:minor too.
    mounts[0].update(devno="8:1", fstype="exfat")
    monkeypatch.setattr(storage, "_device_devno", lambda name: "8:1" if name == "sda1" else "")
    volumes = storage.discover(settings, include_demo=False, fresh=True)
    assert next(volume for volume in volumes if volume.name == "sda1").state == "mounted"


def test_discovery_shows_a_kernel_mount_outside_the_root_as_external(admin, monkeypatch):
    settings = dataclasses.replace(load_settings(), demo_mode=False)
    ensure_directories(settings)
    nodes = [
        {"name": "sda", "type": "disk", "path": "/dev/sda", "size": 30, "tran": "usb", "rm": True,
         "children": [
             {"name": "sda1", "type": "part", "path": "/dev/sda1", "uuid": "STICK-UUID",
              "fstype": "exfat", "label": "STICK", "size": 30, "mountpoints": [None]}
         ]},
    ]
    mounts = [{
        "mountpoint": "/media/pi/STICK", "root": "/", "devno": "8:1", "fstype": "exfat",
        "source": "/dev/sda1", "read_only": True,
    }]
    monkeypatch.setattr(storage, "_lsblk", lambda: copy.deepcopy(nodes))
    monkeypatch.setattr(storage, "_root_device_names", lambda: set())
    monkeypatch.setattr(storage, "_kernel_mounts", lambda: copy.deepcopy(mounts))
    monkeypatch.setattr(storage, "_device_devno", lambda name: "")
    monkeypatch.setattr(storage.platform_info, "helper_available", lambda: True)
    monkeypatch.setattr(storage.sys, "platform", "linux")

    volumes = storage.discover(settings, include_demo=False, fresh=True)
    stick = next(volume for volume in volumes if volume.name == "sda1")
    assert stick.mountpoint == "/media/pi/STICK"
    assert stick.read_only is True
    # 1.0.7 shows a system mount as mounted, not as a separate state.
    assert stick.state == "read-only"


def test_mount_adopts_a_drive_already_mounted_under_the_aurora_root(admin, monkeypatch):
    """An existing Aurora mount is success: record it, check it, notify."""
    settings = dataclasses.replace(load_settings(), demo_mode=False)
    ensure_directories(settings)
    point = settings.mount_root / "CHILLDRIVE"
    point.mkdir(parents=True, exist_ok=True)

    def fake_discover(*_args, **_kwargs):
        return [storage.Volume(
            stable_id="fs:CHILL", name="sda1", device="/dev/sda1", label="CHILLDRIVE",
            fstype="exfat", size=1, approved=True, mountpoint=str(point),
        )]

    def fake_helper(*_args, **_kwargs):
        raise AssertionError("the helper was asked to mount a drive that is already mounted")

    monkeypatch.setattr(storage, "discover", fake_discover)
    monkeypatch.setattr(storage, "_helper_call", fake_helper)
    monkeypatch.setattr(storage.platform_info, "probe_mount_support", lambda: (True, ""))
    monkeypatch.setattr(
        storage, "probe_access",
        lambda volume, cache=True: {"checked": True, "read": True, "write": True, "reason": ""},
    )
    with db.session(settings) as conn:
        conn.execute(
            "INSERT INTO volumes(stable_id, first_seen, last_seen) VALUES (?,?,?)",
            ("fs:CHILL", db.utcnow(), db.utcnow()),
        )

    volume = storage.mount(settings, "fs:CHILL", "tester")
    assert volume["mountpoint"] == str(point)
    with db.session(settings) as conn:
        row = conn.execute(
            "SELECT last_mount FROM volumes WHERE stable_id = ?", ("fs:CHILL",)
        ).fetchone()
    assert row["last_mount"]


def test_an_already_mounted_reply_is_adopted_when_the_mount_is_visible(admin, monkeypatch):
    """An older helper's already_mounted reply must not block a usable mount."""
    settings = dataclasses.replace(load_settings(), demo_mode=False)
    ensure_directories(settings)
    point = settings.mount_root / "CHILLDRIVE"
    point.mkdir(parents=True, exist_ok=True)
    state = {"mountpoint": None}

    def fake_discover(*_args, **_kwargs):
        return [storage.Volume(
            stable_id="fs:CHILL", name="sda1", device="/dev/sda1", label="CHILLDRIVE",
            fstype="exfat", size=1, approved=True, mountpoint=state["mountpoint"],
            removable=True, transport="usb",
        )]

    def fake_helper(_settings, payload, timeout=20.0):
        assert payload["action"] == "storage.mount"
        state["mountpoint"] = str(point)
        return {
            "ok": False,
            "error": {"code": "already_mounted", "message": f"The device is already mounted at {point}."},
        }

    monkeypatch.setattr(storage, "discover", fake_discover)
    monkeypatch.setattr(storage, "_helper_call", fake_helper)
    monkeypatch.setattr(storage, "_sibling_names", lambda *_a, **_k: set())
    monkeypatch.setattr(storage.platform_info, "probe_mount_support", lambda: (True, ""))
    monkeypatch.setattr(
        storage, "probe_access",
        lambda volume, cache=True: {"checked": True, "read": True, "write": True, "reason": ""},
    )
    with db.session(settings) as conn:
        conn.execute(
            "INSERT INTO volumes(stable_id, first_seen, last_seen) VALUES (?,?,?)",
            ("fs:CHILL", db.utcnow(), db.utcnow()),
        )

    volume = storage.mount(settings, "fs:CHILL", "tester")
    assert volume["mountpoint"] == str(point)
    with db.session(settings) as conn:
        row = conn.execute(
            "SELECT last_mount FROM volumes WHERE stable_id = ?", ("fs:CHILL",)
        ).fetchone()
    assert row["last_mount"]


# ---------------------------------------------------------------------------
# 1.0.8: pick the connected USB drive (also a desktop mount under /media)
# ---------------------------------------------------------------------------

def test_a_desktop_mount_is_never_unmounted_or_taken_over_by_the_watcher(admin, monkeypatch):
    """A mount the computer desktop owns is left alone until the owner taps."""
    settings = dataclasses.replace(load_settings(), demo_mode=False)
    ensure_directories(settings)
    volume = storage.Volume(
        stable_id="fs:CHILL", name="sdb1", device="/dev/sdb1", label="CHILLDRIVE", fstype="exfat",
        size=1, removable=True, transport="usb", approved=True, auto_mount=True,
        mountpoint="/media/pi/CHILLDRIVE", state="mounted",
    )

    def refuse(*_args, **_kwargs):
        raise AssertionError("the watcher touched a desktop mount")

    monkeypatch.setattr(storage, "discover", lambda *a, **k: [dataclasses.replace(volume)])
    monkeypatch.setattr(storage, "adopt", refuse)
    monkeypatch.setattr(storage, "_helper_call", refuse)
    monkeypatch.setattr(
        storage, "probe_access",
        lambda v, cache=True: {"checked": True, "read": False, "write": False, "reason": "read-only"},
    )
    monkeypatch.setattr(storage.platform_info, "helper_available", lambda: True)

    results = storage.AutoMounter(settings).run_once()
    assert results == [{
        "stable_id": "fs:CHILL", "outcome": "external", "mountpoint": "/media/pi/CHILLDRIVE",
    }]


def _library_stick(mountpoint):
    return storage.Volume(
        stable_id="fs:CHILL", name="sdb1", device="/dev/sdb1", label="CHILLDRIVE", fstype="exfat",
        size=1, removable=True, transport="usb", mountpoint=mountpoint, state="mounted",
    )


def test_using_a_bare_drive_for_the_library_mounts_it_and_saves_the_choice(admin, monkeypatch):
    settings = dataclasses.replace(load_settings(), demo_mode=False)
    ensure_directories(settings)
    target = settings.mount_root / "CHILLDRIVE"
    state = {"mountpoint": None}
    calls: list[str] = []

    def fake_helper(_settings, payload, timeout=20.0):
        calls.append(payload["action"])
        if payload["action"] == "storage.mount":
            assert payload["params"]["target"] == str(target)
            state["mountpoint"] = str(target)
            return {"ok": True, "result": {"mounted": True}}
        raise AssertionError(payload["action"])

    monkeypatch.setattr(storage, "discover", lambda *a, **k: [_library_stick(state["mountpoint"])])
    monkeypatch.setattr(storage, "_helper_call", fake_helper)
    monkeypatch.setattr(storage, "_sibling_names", lambda *_a, **_k: set())
    monkeypatch.setattr(storage.platform_info, "probe_mount_support", lambda: (True, ""))
    monkeypatch.setattr(
        storage, "probe_access",
        lambda v, cache=True: {"checked": True, "read": True, "write": True, "reason": ""},
    )

    response = admin.post("/api/v1/storage/volumes/fs:CHILL/library")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ok"] is True
    assert body["volume"]["is_library"] is True
    assert body["volume"]["mountpoint"] == str(target)
    assert calls == ["storage.mount"]
    assert storage.library_drive_id(settings) == "fs:CHILL"

    summary = admin.get("/api/v1/storage?fresh=1").json()
    assert summary["library_drive"] == "fs:CHILL"
    stick = next(item for item in summary["volumes"] if item["stable_id"] == "fs:CHILL")
    assert stick["is_library"] is True


def test_a_usable_desktop_mount_is_used_where_it_is_with_one_tap(admin, monkeypatch):
    """Read and write through the desktop mount: nothing is unmounted or mounted."""
    settings = dataclasses.replace(load_settings(), demo_mode=False)
    ensure_directories(settings)

    def refuse(*_args, **_kwargs):
        raise AssertionError("Aurora touched a usable desktop mount")

    monkeypatch.setattr(storage, "discover", lambda *a, **k: [_library_stick("/media/pi/CHILLDRIVE")])
    monkeypatch.setattr(storage, "_helper_call", refuse)
    monkeypatch.setattr(storage.platform_info, "probe_mount_support", lambda: (True, ""))
    monkeypatch.setattr(
        storage, "probe_access",
        lambda v, cache=True: {"checked": True, "read": True, "write": True, "reason": ""},
    )

    response = admin.post("/api/v1/storage/volumes/fs:CHILL/library")
    assert response.status_code == 200, response.text
    assert response.json()["volume"]["mountpoint"] == "/media/pi/CHILLDRIVE"
    assert storage.library_drive_id(settings) == "fs:CHILL"


def test_using_a_read_only_desktop_mount_takes_it_over_with_one_tap(admin, monkeypatch):
    """The tap is the consent: release the desktop mount, mount under Aurora."""
    settings = dataclasses.replace(load_settings(), demo_mode=False)
    ensure_directories(settings)
    target = settings.mount_root / "CHILLDRIVE"
    state = {"mountpoint": "/media/pi/CHILLDRIVE"}
    calls: list[dict] = []

    def fake_helper(_settings, payload, timeout=20.0):
        calls.append(payload)
        action = payload["action"]
        if action == "storage.unmount":
            assert payload["params"]["target"] == "/media/pi/CHILLDRIVE"
            state["mountpoint"] = None
            return {"ok": True, "result": {"unmounted": True}}
        if action == "storage.mount":
            state["mountpoint"] = str(target)
            return {"ok": True, "result": {"mounted": True}}
        raise AssertionError(action)

    def fake_probe(volume, cache=True):
        writable = str(volume.mountpoint or "") == str(target)
        return {
            "checked": True, "read": True, "write": writable,
            "reason": "" if writable else "This drive is read-only for Aurora.",
        }

    monkeypatch.setattr(storage, "discover", lambda *a, **k: [_library_stick(state["mountpoint"])])
    monkeypatch.setattr(storage, "_helper_call", fake_helper)
    monkeypatch.setattr(storage, "_sibling_names", lambda *_a, **_k: set())
    monkeypatch.setattr(storage.platform_info, "probe_mount_support", lambda: (True, ""))
    monkeypatch.setattr(storage, "probe_access", fake_probe)

    response = admin.post("/api/v1/storage/volumes/fs:CHILL/library")
    assert response.status_code == 200, response.text
    assert [call["action"] for call in calls] == ["storage.unmount", "storage.mount"]
    assert response.json()["volume"]["mountpoint"] == str(target)
    assert storage.library_drive_id(settings) == "fs:CHILL"


def test_a_busy_desktop_mount_keeps_the_old_library_choice(admin, monkeypatch):
    settings = dataclasses.replace(load_settings(), demo_mode=False)
    ensure_directories(settings)

    def fake_helper(_settings, payload, timeout=20.0):
        assert payload["action"] == "storage.unmount"
        return {
            "ok": False,
            "error": {"code": "busy", "message": "The volume is in use; Aurora will not force-unmount it."},
        }

    monkeypatch.setattr(storage, "discover", lambda *a, **k: [_library_stick("/media/pi/CHILLDRIVE")])
    monkeypatch.setattr(storage, "_helper_call", fake_helper)
    monkeypatch.setattr(storage.platform_info, "probe_mount_support", lambda: (True, ""))
    monkeypatch.setattr(
        storage, "probe_access",
        lambda v, cache=True: {"checked": True, "read": True, "write": False, "reason": "read-only"},
    )

    response = admin.post("/api/v1/storage/volumes/fs:CHILL/library")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "busy"
    assert storage.library_drive_id(settings) == ""


def test_an_internal_disk_cannot_be_the_library(admin, monkeypatch):
    settings = dataclasses.replace(load_settings(), demo_mode=False)
    ensure_directories(settings)
    internal = storage.Volume(
        stable_id="disk:INTERNAL", name="sda1", device="/dev/sda1", label="DATA", fstype="ext4",
        size=1, removable=False, transport="sata", mountpoint=str(settings.mount_root / "DATA"),
    )
    monkeypatch.setattr(storage, "discover", lambda *a, **k: [internal])
    monkeypatch.setattr(storage.platform_info, "probe_mount_support", lambda: (True, ""))

    response = admin.post("/api/v1/storage/volumes/disk:INTERNAL/library")
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "not_plug_in"
    assert storage.library_drive_id(settings) == ""
