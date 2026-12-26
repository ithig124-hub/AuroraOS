from __future__ import annotations

import os
import sqlite3
from pathlib import Path

import pytest

from aurora_helper import policy

ROOT = Path(__file__).resolve().parents[1]

# Trimmed from a real /proc/self/mountinfo on Armbian: the optional-fields
# section differs in length between mounts, and a space is escaped as \040.
MOUNTINFO = """
25 30 0:23 / /proc rw,nosuid,nodev,noexec,relatime shared:12 - proc proc rw
33 36 179:1 / / rw,relatime shared:1 - ext4 /dev/mmcblk0p1 rw,errors=remount-ro
45 36 179:2 /boot /boot rw,relatime shared:2 - vfat /dev/mmcblk0p2 rw
62 36 8:17 / /var/lib/aurora/mnt/F2B0-4563 rw,nosuid,nodev,relatime shared:44 - vfat /dev/sdb1 rw,uid=1000,gid=1000
74 33 8:49 / /media/pi/MY\\040DRIVE rw,nosuid,nodev,relatime - exfat /dev/sdc1 rw
"""

# Absolute-path handling below is Linux semantics: on Windows "/media/x" is not
# an absolute path, so those cases are meaningless there and run in Linux CI.
posix_only = pytest.mark.skipif(os.name != "posix", reason="Linux path semantics")


@pytest.fixture()
def ctx(tmp_path):
    return policy.Context(
        data_dir=tmp_path / "data",
        mount_root=tmp_path / "data" / "mnt",
        db_path=tmp_path / "data" / "aurora.db",
        dry_run=True,
    )


@pytest.mark.parametrize("action", ["run", "exec", "shell", "rm -rf /", "storage.format", "system.reboot"])
def test_unknown_actions_are_rejected(ctx, action):
    with pytest.raises(policy.HelperError) as exc:
        policy.handle(ctx, {"protocol": 1, "action": action, "params": {}}, peer="test")
    assert exc.value.code == "not_allowlisted"


def test_protocol_mismatch_is_rejected(ctx):
    with pytest.raises(policy.HelperError) as exc:
        policy.handle(ctx, {"protocol": 99, "action": "storage.mount", "params": {}})
    assert exc.value.code == "protocol_mismatch"


def test_shell_strings_in_params_cannot_execute(ctx):
    with pytest.raises(policy.HelperError):
        policy.handle(
            ctx,
            {
                "protocol": 1,
                "action": "service.action",
                "params": {"unit": "ssh.service; rm -rf /", "action": "restart"},
            },
        )


def test_service_allowlist(ctx):
    with pytest.raises(policy.HelperError) as exc:
        policy.handle(
            ctx,
            {"protocol": 1, "action": "service.action", "params": {"unit": "evil.service", "action": "restart"}},
        )
    assert exc.value.code == "not_allowlisted"

    allowed = policy.handle(
        ctx,
        {"protocol": 1, "action": "service.action", "params": {"unit": "aurora-api.service", "action": "restart"}},
    )
    assert allowed["dry_run"] is True


def test_package_allowlist(ctx):
    with pytest.raises(policy.HelperError) as exc:
        policy.handle(
            ctx,
            {"protocol": 1, "action": "package.change", "params": {"package": "not-a-package", "action": "install"}},
        )
    assert exc.value.code == "not_allowlisted"

    with pytest.raises(policy.HelperError) as exc:
        policy.handle(
            ctx,
            {"protocol": 1, "action": "package.change", "params": {"package": "samba", "action": "execute"}},
        )
    assert exc.value.code == "invalid_action"


def test_mount_target_must_be_inside_mount_root(ctx):
    with pytest.raises(policy.HelperError) as exc:
        policy.handle(
            ctx,
            {
                "protocol": 1,
                "action": "storage.mount",
                "params": {
                    "stable_id": "fs:TEST",
                    "device": "/dev/sdz1",
                    "target": "/etc",
                    "fstype": "ext4",
                    "read_only": True,
                },
            },
        )
    assert exc.value.code in {"invalid_target", "reserved_target"}


@posix_only
@pytest.mark.parametrize("target", ["/media/user/STICK", "/media/user/STICK/part", "/run/media/pi/CARD"])
def test_media_root_mounts_can_be_released(ctx, target):
    """A desktop auto-mount can be undone so the volume can be taken over."""
    assert policy._unmount_target(ctx, target) == Path(target)


@posix_only
@pytest.mark.parametrize(
    "target",
    ["/etc", "/", "/media", "/run/media", "/mnt", "/srv/data", "/var/lib/aurora"],
)
def test_unmount_is_refused_outside_the_allowed_roots(ctx, target):
    with pytest.raises(policy.HelperError) as exc:
        policy._unmount_target(ctx, target)
    assert exc.value.code in {"protected_target", "invalid_target"}


def test_unmount_still_refuses_the_aurora_mount_root_itself(ctx):
    with pytest.raises(policy.HelperError) as exc:
        policy._unmount_target(ctx, str(ctx.mount_root))
    assert exc.value.code == "protected_target"

    assert policy._unmount_target(ctx, str(ctx.mount_root / "STICK")) == ctx.mount_root / "STICK"


def test_mount_fstype_uses_a_driver_the_kernel_has(monkeypatch):
    assert policy._mount_fstype("ext4") == "ext4"
    monkeypatch.setattr(policy, "_available_filesystems", lambda: {"ext4", "ntfs3"})
    assert policy._mount_fstype("ntfs") == "ntfs3"
    monkeypatch.setattr(policy, "_available_filesystems", lambda: {"ext4", "ntfs"})
    monkeypatch.setattr(policy.shutil, "which", lambda _name: None)
    assert policy._mount_fstype("ntfs") == "ntfs"
    monkeypatch.setattr(policy, "_available_filesystems", lambda: {"ext4"})
    monkeypatch.setattr(policy.shutil, "which", lambda name: "/sbin/" + name)
    assert policy._mount_fstype("ntfs") == "ntfs-3g"
    # An unreadable /proc is not a reason to guess a driver name.
    monkeypatch.setattr(policy, "_available_filesystems", lambda: set())
    assert policy._mount_fstype("ntfs") == "ntfs"


def test_mountinfo_parsing_reads_the_device_not_the_mount_root():
    mounts = policy._parse_mountinfo(MOUNTINFO)
    assert ("/var/lib/aurora/mnt/F2B0-4563", "/dev/sdb1") in mounts
    # The root field must never be mistaken for the source.
    assert ("/", "/") not in mounts
    assert ("/proc", "/") not in mounts


def test_escaped_mount_points_are_unescaped():
    mounts = dict((point, source) for point, source in policy._parse_mountinfo(MOUNTINFO))
    assert mounts["/media/pi/MY DRIVE"] == "/dev/sdc1"


def test_mountinfo_parsing_ignores_unusable_lines():
    assert policy._parse_mountinfo("garbage\nnothing here - \n") == []


def test_device_mountpoint_finds_the_mount(monkeypatch):
    monkeypatch.setattr(policy, "_list_mounts", lambda: policy._parse_mountinfo(MOUNTINFO))
    assert policy._device_mountpoint("/dev/sdb1") == "/var/lib/aurora/mnt/F2B0-4563"
    assert policy._device_mountpoint("/dev/sdc1") == "/media/pi/MY DRIVE"
    assert policy._device_mountpoint("/dev/sdz1") is None
    # The running system's own root device is reported as mounted at "/", which
    # the device guard deliberately does not treat as a user mount.
    assert policy._device_mountpoint("/dev/mmcblk0p1") is None


def test_device_mountpoint_prefers_a_mount_under_the_aurora_root(ctx, monkeypatch):
    """When a device is mounted twice, the Aurora-owned mount is the one adopted."""
    managed = str(ctx.mount_root / "CHILLDRIVE")
    monkeypatch.setattr(
        policy, "_list_mounts",
        lambda: [("/media/pi/CHILLDRIVE", "/dev/sda1"), (managed, "/dev/sda1")],
    )
    assert policy._device_mountpoint("/dev/sda1", prefer_root=ctx.mount_root) == managed
    assert policy._device_mountpoint("/dev/sda1") == "/media/pi/CHILLDRIVE"


def test_system_device_guard_recognises_the_running_system(monkeypatch):
    monkeypatch.setattr(policy, "_list_mounts", lambda: policy._parse_mountinfo(MOUNTINFO))
    assert policy._is_system_device("/dev/mmcblk0p1") is True
    assert policy._is_system_device("/dev/sdb1") is False


def _approve(ctx, stable_id: str) -> None:
    conn = sqlite3.connect(ctx.db_path)
    try:
        conn.execute("CREATE TABLE IF NOT EXISTS volumes(stable_id TEXT PRIMARY KEY, approved INTEGER)")
        conn.execute("INSERT OR REPLACE INTO volumes(stable_id, approved) VALUES (?, 1)", (stable_id,))
        conn.commit()
    finally:
        conn.close()


def test_mount_refuses_a_device_that_is_already_mounted(ctx, monkeypatch):
    """A device the kernel already has mounted must never be mounted twice.

    This is the guard that lets Aurora explain itself: without it the helper
    walks on and reports the volume's own contents as "mount target contains
    data", which reads like a problem with the mount point. Only a mount under
    Aurora's own mount root is adopted (see the next test); a desktop or hand
    mount somewhere else is still refused.
    """
    ctx.data_dir.mkdir(parents=True, exist_ok=True)
    _approve(ctx, "fs:TEST")
    monkeypatch.setattr(policy, "mount_namespace_private", lambda: False)
    monkeypatch.setattr(policy, "_list_mounts", lambda: [("/media/pi/STICK", "/dev/sdz1")])
    request = {
        "protocol": 1,
        "action": "storage.mount",
        "params": {
            "stable_id": "fs:TEST",
            "device": "/dev/sdz1",
            "target": str(ctx.mount_root / "TEST"),
            "fstype": "ext4",
            "read_only": True,
        },
    }
    with pytest.raises(policy.HelperError) as exc:
        policy.handle(ctx, request)
    assert exc.value.code == "already_mounted"
    assert "/media/pi/STICK" in exc.value.message


def test_mount_adopts_a_device_already_mounted_under_the_aurora_root(ctx, monkeypatch):
    """A mount Aurora already owns is success, not "already mounted".

    This is the real Pi failure: the drive was mounted at
    /mnt/aurora/drives/CHILLDRIVE, the helper saw it in its own mountinfo and
    refused every attempt with already_mounted, while the API never saw the
    mount and showed the drive as unmounted. Adopting it checks identity and
    approval again, sees the mount is readable, and reports success.
    """
    ctx.data_dir.mkdir(parents=True, exist_ok=True)
    _approve(ctx, "fs:TEST")
    managed = ctx.mount_root / "TEST"
    managed.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(policy, "mount_namespace_private", lambda: False)
    monkeypatch.setattr(policy, "_list_mounts", lambda: [(str(managed), "/dev/sdz1")])
    monkeypatch.setattr(
        policy, "_mount_entry",
        lambda target: {"mountpoint": str(managed), "read_only": False},
    )
    monkeypatch.setattr(policy, "_device_present", lambda device: True)
    monkeypatch.setattr(policy, "_blkid", lambda device: {"UUID": "TEST", "TYPE": "ext4"})
    calls: list[list[str]] = []
    monkeypatch.setattr(policy, "_run", lambda argv, timeout=60: calls.append(argv))

    result = policy.handle(ctx, _mount_request(ctx), peer="test")
    assert result["mounted"] is True
    assert result["adopted"] is True
    assert result["target"] == str(managed)
    assert result["read_only"] is False
    assert calls == [], "the helper tried to mount an already-mounted device"


def test_mount_adopts_a_device_already_mounted_under_the_standard_root(ctx, monkeypatch, tmp_path):
    """A stale helper mount root must not turn a real Aurora mount into an error."""
    ctx.data_dir.mkdir(parents=True, exist_ok=True)
    _approve(ctx, "fs:TEST")
    standard = tmp_path / "standard-drives" / "TEST"
    standard.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(policy, "STANDARD_MOUNT_ROOT", standard.parent)
    monkeypatch.setattr(policy, "mount_namespace_private", lambda: False)
    monkeypatch.setattr(policy, "_list_mounts", lambda: [(str(standard), "/dev/sdz1")])
    monkeypatch.setattr(
        policy, "_mount_entry",
        lambda target: {"mountpoint": str(standard), "read_only": False, "source": "/dev/sdz1", "fstype": "ext4", "devno": "8:17", "root": "/"},
    )
    monkeypatch.setattr(policy, "_device_present", lambda device: True)
    monkeypatch.setattr(policy, "_blkid", lambda device: {"UUID": "TEST", "TYPE": "ext4"})
    calls: list[list[str]] = []
    monkeypatch.setattr(policy, "_run", lambda argv, timeout=60: calls.append(argv))

    result = policy.handle(ctx, _mount_request(ctx), peer="test")
    assert result["mounted"] is True
    assert result["adopted"] is True
    assert result["alreadyMounted"] is True
    assert result["target"] == str(standard)
    assert calls == [], "the helper tried to mount an already-mounted device"


def test_adoption_still_rechecks_identity_and_approval(ctx, monkeypatch):
    ctx.data_dir.mkdir(parents=True, exist_ok=True)
    managed = ctx.mount_root / "TEST"
    managed.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(policy, "mount_namespace_private", lambda: False)
    monkeypatch.setattr(policy, "_list_mounts", lambda: [(str(managed), "/dev/sdz1")])
    monkeypatch.setattr(policy, "_device_present", lambda device: True)
    monkeypatch.setattr(policy, "_blkid", lambda device: {"UUID": "OTHER", "TYPE": "ext4"})
    monkeypatch.setattr(policy, "_run", lambda argv, timeout=60: pytest.fail("mount was attempted"))

    # Not approved: refused before adoption.
    with pytest.raises(policy.HelperError) as exc:
        policy.handle(ctx, _mount_request(ctx))
    assert exc.value.code == "not_approved"

    # Approved, but the device is no longer the approved one: refused.
    _approve(ctx, "fs:TEST")
    with pytest.raises(policy.HelperError) as exc:
        policy.handle(ctx, _mount_request(ctx))
    assert exc.value.code == "identity_changed"


def test_the_installed_helper_unit_keeps_mounts_visible():
    """The helper must run in the host mount namespace.

    ProtectSystem=, ProtectHome=, PrivateTmp=, ProtectKernelTunables= and
    ProtectControlGroups= each put the service in its own mount namespace, and
    systemd attaches that namespace to the host as a slave: mounts made inside
    never propagate out. Aurora would then mount a drive that nothing else can
    see, fail its own verification, and refuse the drive forever afterwards.
    """
    unit = (ROOT / "deploy" / "aurora-helper.service").read_text(encoding="utf-8")
    forbidden = {
        "ProtectSystem",
        "ProtectHome",
        "PrivateTmp",
        "PrivateMounts",
        "ProtectKernelTunables",
        "ProtectKernelModules",
        "ProtectControlGroups",
        "BindPaths",
        "BindReadOnlyPaths",
        "ReadOnlyPaths",
        "ReadWritePaths",
        "InaccessiblePaths",
        "TemporaryFileSystem",
        "PrivateDevices",
        "MountFlags",
    }
    directives = {
        line.split("=", 1)[0].strip()
        for line in unit.splitlines()
        if "=" in line and not line.strip().startswith("#")
    }
    assert not (directives & forbidden), sorted(directives & forbidden)
    # The operation allowlist is the real boundary, so it must stay enforced.
    assert "CapabilityBoundingSet" in directives
    assert "RestrictAddressFamilies" in directives
    # Reading PID 1's mount namespace is ptrace-checked, so the early guard
    # needs CAP_SYS_PTRACE; without it a namespaced helper could not tell.
    capabilities = ""
    for line in unit.splitlines():
        if line.strip().startswith("CapabilityBoundingSet="):
            capabilities = line.split("=", 1)[1]
    assert "CAP_SYS_PTRACE" in capabilities.split()
    assert "CAP_SYS_ADMIN" in capabilities.split()


def test_namespace_detection_fails_open_when_procfs_is_missing(monkeypatch):
    """Without procfs the guard must not block mounting on a guess."""
    monkeypatch.setattr(policy, "_namespace_id", lambda pid: "")
    assert policy.mount_namespace_private() is False
    monkeypatch.setattr(policy, "_namespace_id", lambda pid: "mnt:[4026531841]")
    assert policy.mount_namespace_private() is False
    monkeypatch.setattr(policy, "_namespace_id", lambda pid: "mnt:[1]" if pid == "self" else "mnt:[2]")
    assert policy.mount_namespace_private() is True


def _mount_request(ctx) -> dict:
    return {
        "protocol": 1,
        "action": "storage.mount",
        "params": {
            "stable_id": "fs:TEST",
            "device": "/dev/sdz1",
            "target": str(ctx.mount_root / "TEST"),
            "fstype": "ext4",
            "read_only": False,
        },
    }


def test_mount_is_refused_before_anything_happens_in_a_private_namespace(ctx, monkeypatch):
    """The guard must fire before mkdir, not after the drive is already mounted.

    Every step the mount would take is replaced with something that fails the
    test, so a single flag change cannot quietly reintroduce a mount that only
    the helper can see.
    """
    ctx.data_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(policy, "mount_namespace_private", lambda: True)
    monkeypatch.setattr(policy, "_db_approved", lambda *_: True)
    calls: list[list[str]] = []
    monkeypatch.setattr(policy, "_run", lambda argv, timeout=60: calls.append(argv))

    with pytest.raises(policy.HelperError) as exc:
        policy.handle(ctx, _mount_request(ctx))
    assert exc.value.code == "private_mount_namespace"
    assert "aurora-helper.service" in exc.value.message
    assert calls == [], "the helper tried to mount anyway"
    assert not (ctx.mount_root / "TEST").exists(), "the mount target was created anyway"


def test_an_invisible_mount_is_undone_instead_of_stranding_the_drive(ctx, monkeypatch):
    """A successful `mount` that this process cannot see is rolled back.

    This is the second line of defence: if the namespace differs for any reason
    the PID 1 comparison does not catch, the helper unmounts what it just did
    rather than leaving a mount that makes the next attempt claim the target
    "contains data".
    """
    ctx.data_dir.mkdir(parents=True, exist_ok=True)
    ctx.dry_run = False
    monkeypatch.setattr(policy, "mount_namespace_private", lambda: False)
    monkeypatch.setattr(policy, "_db_approved", lambda *_: True)
    monkeypatch.setattr(policy, "_is_system_device", lambda device: False)
    monkeypatch.setattr(policy, "_device_mountpoint", lambda device, prefer_root=None: None)
    monkeypatch.setattr(policy, "_device_present", lambda device: True)
    monkeypatch.setattr(policy, "_blkid", lambda device: {"UUID": "TEST", "TYPE": "ext4"})
    monkeypatch.setattr(policy, "_list_mounts", lambda: [])
    calls: list[list[str]] = []

    class Done:
        returncode = 0
        stdout = ""
        stderr = ""

    def fake_run(argv, timeout=60):
        calls.append(argv)
        return Done()

    monkeypatch.setattr(policy, "_run", fake_run)

    with pytest.raises(policy.HelperError) as exc:
        policy.handle(ctx, _mount_request(ctx))
    assert exc.value.code == "private_mount_namespace"
    assert calls[0][0] == "mount"
    assert calls[1][:2] == ["umount", "--"], calls[1]


def test_helper_policy_has_no_destructive_operations():
    forbidden = {"format", "mkfs", "partition", "wipe", "fsck.repair", "erase"}
    assert not (set(policy.OPERATIONS) & forbidden)
    source = Path(policy.__file__).read_text(encoding="utf-8")
    for token in ("mkfs", "wipefs", "parted", "shred"):
        assert token not in source


def test_a_read_only_mount_is_readable_by_the_service(ctx, monkeypatch):
    """exFAT/NTFS/vfat take ownership from mount options - in both modes.

    Mounted read-only without uid/gid the drive belongs to root, so the
    unprivileged API cannot open a single file on a drive the interface says is
    mounted. The options are therefore applied whether the mount is ro or rw.
    """
    ctx.data_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(policy, "mount_namespace_private", lambda: False)
    monkeypatch.setattr(policy, "_db_approved", lambda *_: True)
    monkeypatch.setattr(policy, "_is_system_device", lambda device: False)
    monkeypatch.setattr(policy, "_device_mountpoint", lambda device, prefer_root=None: None)
    monkeypatch.setattr(policy, "_device_present", lambda device: True)
    monkeypatch.setattr(policy, "_blkid", lambda device: {"UUID": "TEST", "TYPE": "exfat"})

    result = policy.handle(
        ctx,
        {
            "protocol": 1,
            "action": "storage.mount",
            "params": {
                "stable_id": "fs:TEST",
                "device": "/dev/sdz1",
                "target": str(ctx.mount_root / "TEST"),
                "fstype": "exfat",
                "read_only": True,
            },
        },
        peer="test",
    )
    options = result["argv"][result["argv"].index("-o") + 1].split(",")
    assert "ro" in options
    assert f"uid={ctx.data_dir.stat().st_uid}" in options
    assert f"gid={ctx.data_dir.stat().st_gid}" in options
    assert "umask=0027" in options


def test_grant_access_only_accepts_a_mount_inside_the_mount_root(ctx, monkeypatch):
    monkeypatch.setattr(policy, "_is_mounted", lambda target: True)
    outside = ctx.mount_root.parent / "ELSEWHERE"
    with pytest.raises(policy.HelperError) as exc:
        policy.handle(
            ctx,
            {"protocol": 1, "action": "storage.grant_access", "params": {"target": str(outside)}},
        )
    assert exc.value.code == "invalid_target"

    relative = "relative/path"
    with pytest.raises(policy.HelperError) as exc:
        policy.handle(
            ctx,
            {"protocol": 1, "action": "storage.grant_access", "params": {"target": relative}},
        )
    assert exc.value.code == "invalid_target"


def test_grant_access_refuses_something_that_is_not_a_mount_point(ctx, monkeypatch):
    target = ctx.mount_root / "TEST"
    target.mkdir(parents=True)
    monkeypatch.setattr(policy, "_is_mounted", lambda _target: False)
    with pytest.raises(policy.HelperError) as exc:
        policy.handle(
            ctx,
            {"protocol": 1, "action": "storage.grant_access", "params": {"target": str(target)}},
        )
    assert exc.value.code == "not_mounted"


@posix_only
def test_ownership_repair_never_follows_a_symlink_out_of_the_drive(tmp_path, monkeypatch):
    """A link on a borrowed drive must not become a chown of the host's files."""
    mount = tmp_path / "mount"
    (mount / "photos").mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    (mount / "shortcut").symlink_to(outside, target_is_directory=True)

    touched: list[Path] = []
    monkeypatch.setattr(policy.os, "chown", lambda path, uid, gid, **kw: touched.append(Path(path)))
    monkeypatch.setattr(policy.os, "chmod", lambda path, mode, **kw: touched.append(Path(path)))

    changed, skipped, truncated = policy._grant_tree(mount, 1234, 1234, recursive=True)
    assert truncated is False
    assert changed == 3 and skipped == 0, (changed, skipped)
    assert outside not in touched and not any(outside in path.parents for path in touched)
    assert mount / "shortcut" not in touched, "the symlink itself was chowned"


@posix_only
def test_ownership_repair_stops_at_the_limit_and_says_so(tmp_path, monkeypatch):
    mount = tmp_path / "mount"
    for index in range(5):
        (mount / f"d{index}").mkdir(parents=True)
    monkeypatch.setattr(policy, "GRANT_ENTRY_LIMIT", 2)
    monkeypatch.setattr(policy.os, "chown", lambda *a, **k: None)
    monkeypatch.setattr(policy.os, "chmod", lambda *a, **k: None)

    _changed, _skipped, truncated = policy._grant_tree(mount, 1234, 1234, recursive=True)
    assert truncated is True, "a partial repair must never look complete"


def test_the_api_unit_shares_the_host_mount_namespace_with_the_helper():
    """The API and the helper must see the same kernel mount table.

    1.0.5 and earlier gave the API its own mount namespace (ProtectSystem=,
    PrivateTmp=, ReadWritePaths= ...). A namespace attached to the host as a
    slave should receive host mounts, but a bind mount does not include
    subdirectories mounted later, and when propagation does not reach the host
    the helper's mount is invisible to lsblk, /proc/self/mountinfo and the
    Vault: the drive is mounted in the kernel while Storage says "unmounted"
    and the next mount request answers "already mounted". The API therefore
    runs in the host mount namespace, like the helper.
    """
    unit = (ROOT / "deploy" / "aurora-api.service").read_text(encoding="utf-8")
    directives = {
        line.split("=", 1)[0].strip()
        for line in unit.splitlines()
        if "=" in line and not line.strip().startswith("#")
    }
    forbidden = {
        "ProtectSystem", "ProtectHome", "PrivateTmp", "PrivateMounts",
        "ProtectKernelTunables", "ProtectKernelModules", "ProtectControlGroups",
        "ReadWritePaths", "ReadOnlyPaths", "InaccessiblePaths", "BindPaths",
        "BindReadOnlyPaths", "TemporaryFileSystem", "PrivateDevices", "MountFlags",
    }
    assert not (directives & forbidden), sorted(directives & forbidden)
    assert "RestrictAddressFamilies" in directives
    assert "KillMode" in directives
