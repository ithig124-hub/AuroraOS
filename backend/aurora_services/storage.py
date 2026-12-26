"""Storage discovery, stable identity, approval policy and mount orchestration.

Safety rules encoded here (see docs/security.md):
  * discovery is read-only and dynamic; nothing is assumed about device names;
  * only mass-storage devices are listed: real block hardware (internal
    SATA/NVMe disks, USB drives, SD/eMMC cards). Loop, RAM, zram, device-mapper
    (LVM/encryption), software-RAID, network and optical devices are not mass
    storage, so they are excluded from discovery entirely and reported instead;
  * the listing is narrowed to plug-in mass storage only: USB drives, SD/eMMC
    cards and other removable or hotplug devices, plus anything a desktop
    already mounted under a media root. Internal disks are never listed and no
    setting widens that — an internal disk is not something you plug in;
  * a partition of an excluded device is excluded with it;
  * the identity used for approval is a filesystem UUID / PARTUUID / serial,
    never /dev/sdX;
  * a mount the computer desktop owns is never unmounted or taken over on
    Aurora's own initiative; only the owner's tap on “Use for Aurora Library”
    releases it;
  * formatting, partitioning, erasing and filesystem repair do not exist in
    this module at all;
  * a mount is only requested through the privileged helper, which re-checks
    the device identity itself before touching the kernel.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import shutil
import stat
import sys
import threading
import time
from dataclasses import dataclass, field, asdict
from pathlib import Path

import psutil

from aurora_api import db
from aurora_api.config import Settings

from . import platform_info, proc

SUPPORTED_FILESYSTEMS = {"ext2", "ext3", "ext4", "xfs", "btrfs", "vfat", "exfat", "ntfs", "ntfs3", "f2fs"}
READ_ONLY_FILESYSTEMS = {"iso9660", "udf", "squashfs"}
SYSTEM_MOUNTPOINTS = {"/", "/boot", "/boot/efi", "/usr", "/var", "/home", "/root", "/etc"}
ROLES = {"general", "media", "backups", "projects", "archive"}

# A desktop environment (or udisks) mounts plug-in drives under one of these
# roots. Aurora uses such a mount where it is. It releases the desktop mount
# and mounts under its own root only when the owner taps “Use for Aurora
# Library” for that drive; Aurora never mounts into these roots itself.
EXTERNAL_MOUNT_ROOTS = (Path("/media"), Path("/run/media"), Path("/mnt"))
REMOVABLE_TRANSPORTS = {"usb", "mmc", "sdio", "firewire", "usb-sata"}

SCOPE_POLICY = (
    "Only plug-in mass storage is listed: USB drives, SD/eMMC cards and other removable "
    "or hotplug devices, plus anything already mounted under /media, /run/media or /mnt. "
    "Internal disks are never listed, and no setting widens that."
)
DEVICE_RE = re.compile(r"^/dev/[A-Za-z0-9._/+:-]{1,120}$")
STABLE_ID_RE = re.compile(r"^(fs|part|disk|win):[A-Za-z0-9_.:+-]{1,180}$")
# The standard mount root on the Pi (deploy/aurora-*.service). A stale unit
# or an older helper can report a different root; a real mount under this path
# is still an Aurora-managed drive.
DEFAULT_MOUNT_ROOT = Path("/mnt/aurora/drives")
ALREADY_MOUNTED_RE = re.compile(r"already mounted at\s+(.+?)\.?$", re.IGNORECASE)

# Discovery is deliberately narrow: Aurora manages storage a person can plug in
# or install, and nothing else. The kernel exposes many block nodes that are not
# storage hardware at all, and offering them as volumes is noise at best and
# dangerous at worst (a loop device backing a running snap, for instance).
MASS_STORAGE_POLICY = (
    "Mass storage only, and only the kind you plug in: USB drives, SD/eMMC cards and "
    "other removable or hotplug hardware. Internal SATA/NVMe disks are never listed, and "
    "loop devices, RAM and zram, device-mapper layers (LVM/encryption), software RAID, "
    "network block devices and optical drives are excluded as well."
)

STORAGE_TYPES = {"disk", "part"}

NON_STORAGE_TYPES = {
    "rom": "optical drive",
    "loop": "loop device (disk image)",
    "ram": "RAM disk",
    "zram": "compressed RAM device",
    "lvm": "device-mapper layer (LVM or encryption)",
    "crypt": "device-mapper layer (LVM or encryption)",
    "mpath": "multipath mapping",
    "linear": "device-mapper layer (LVM or encryption)",
    "thin": "device-mapper layer (LVM or encryption)",
    "thin-pool": "device-mapper layer (LVM or encryption)",
    "snapshot": "device-mapper snapshot",
    "raid0": "software RAID array",
    "raid1": "software RAID array",
    "raid4": "software RAID array",
    "raid5": "software RAID array",
    "raid6": "software RAID array",
    "raid10": "software RAID array",
}

# Names the kernel uses for nodes that are never mass storage, whatever TYPE
# says: this catches devices lsblk reports as a plain "disk".
PSEUDO_NAME_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"^loop\d+$"), "loop device (disk image)"),
    (re.compile(r"^(?:ram|zram)\d+$"), "RAM-backed device"),
    (re.compile(r"^dm-\d+$"), "device-mapper layer (LVM or encryption)"),
    (re.compile(r"^md\d+$"), "software RAID array"),
    (re.compile(r"^(?:nbd|rbd|drbd)\d+$"), "network block device"),
    (re.compile(r"^(?:sr|sg)\d+$"), "optical or generic SCSI device"),
    (re.compile(r"^fd\d+$"), "floppy drive"),
    (re.compile(r"^(?:pmem|ubiblock|mtdblock)\d+$"), "flash or persistent-memory device"),
    (re.compile(r"^mmcblk\d+(?:boot\d+|rpmb)$"), "eMMC boot or RPMB partition"),
)


class StorageError(RuntimeError):
    def __init__(self, code: str, message: str, status: int = 409):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


@dataclass
class Volume:
    stable_id: str
    name: str
    device: str
    parent: str = ""
    label: str = ""
    model: str = ""
    serial: str = ""
    fstype: str = ""
    fsver: str = ""
    size: int = 0
    used: int | None = None
    free: int | None = None
    mountpoint: str | None = None
    # True when the helper sees the mount in the host namespace but this
    # service cannot see it (a stale sandboxed service unit). The drive is
    # mounted; its free space is unknown until the unit is updated.
    host_only_mount: bool = False
    # Saved path for this stable identity, so a drive keeps the same mount
    # location across reboots and label edits (see mount_target_for).
    mount_path: str = ""
    read_only: bool = False
    removable: bool = False
    hotplug: bool = False
    transport: str = ""
    system: bool = False
    state: str = "detected"
    identity_source: str = ""
    approved: bool = False
    auto_mount: bool = False
    # None means the default (auto-mount a plug-in drive); True/False is an
    # explicit owner choice saved per stable identity.
    auto_mount_choice: bool | None = None
    role: str = "general"
    label_override: str = ""
    warnings: list[str] = field(default_factory=list)
    capabilities: dict = field(default_factory=dict)
    # Whether Aurora's own process can read and write the mount, and why not.
    # Mounted is not the same as usable: the Vault writes as the service user.
    access: dict = field(default_factory=dict)
    health: dict = field(default_factory=dict)
    demo: bool = False

    @property
    def display_name(self) -> str:
        return self.label_override or self.label or (f"Volume {self.stable_id.split(':', 1)[-1][:8]}" if self.stable_id else self.name)

    def to_dict(self) -> dict:
        data = asdict(self)
        data["display_name"] = self.display_name
        data["percent"] = (
            round(self.used / self.size * 100, 1)
            if self.used is not None and self.size
            else None
        )
        return data


# --------------------------------------------------------------------------
# Linux discovery
# --------------------------------------------------------------------------

LSBLK_COLUMNS = (
    "NAME,KNAME,PATH,TYPE,SIZE,RO,RM,HOTPLUG,MODEL,SERIAL,FSTYPE,FSVER,"
    "LABEL,UUID,PARTUUID,MOUNTPOINTS,TRAN"
)


def _lsblk() -> list[dict]:
    result = proc.run(
        ["lsblk", "-J", "-b", "-o", LSBLK_COLUMNS], timeout=8
    )
    if not result.ok:
        # Older lsblk has no MOUNTPOINTS column.
        result = proc.run(
            ["lsblk", "-J", "-b", "-o", LSBLK_COLUMNS.replace("MOUNTPOINTS", "MOUNTPOINT")],
            timeout=8,
        )
    if not result.ok:
        raise StorageError(
            "discovery_failed",
            f"Block device discovery failed: {(result.stderr or 'lsblk unavailable').strip()[:200]}",
            503,
        )
    try:
        payload = json.loads(result.stdout or "{}")
    except json.JSONDecodeError:
        raise StorageError("discovery_failed", "lsblk returned unreadable output.", 503) from None
    return payload.get("blockdevices", []) or []


def _mountpoints(raw: dict) -> list[str]:
    points = raw.get("mountpoints") or raw.get("mountpoint") or []
    if isinstance(points, str):
        points = [points]
    return [p for p in points if p]


_MOUNT_ESCAPE_RE = re.compile(r"\\([0-7]{3})")


def _unescape_mount_field(value: str) -> str:
    """Undo the octal escaping mountinfo uses for space, tab, newline, backslash."""
    return _MOUNT_ESCAPE_RE.sub(lambda match: chr(int(match.group(1), 8)), value)


def _parse_mountinfo(text: str) -> list[dict]:
    """Mount entries from /proc/self/mountinfo, split at its `` - `` separator.

    A line reads ``id parent major:minor root mount-point options [optional
    fields] - fstype source super-options``. The optional-fields section has no
    fixed width, so the line is split around `` - `` and the filesystem type and
    source are read from the right-hand side. The helper parses the same table;
    discovery and the helper must agree on what the kernel has mounted.
    """
    entries: list[dict] = []
    for line in text.splitlines():
        head, separator, tail = line.partition(" - ")
        if not separator:
            continue
        left = head.split()
        right = tail.split()
        if len(left) < 6 or len(right) < 2:
            continue
        entries.append(
            {
                "mountpoint": _unescape_mount_field(left[4]),
                "root": _unescape_mount_field(left[3]),
                "devno": left[2],
                "fstype": right[0],
                "source": _unescape_mount_field(right[1]),
                "read_only": "ro" in left[5].split(","),
            }
        )
    return entries


def _kernel_mounts() -> list[dict]:
    """The kernel's mount table as this process sees it (empty if unreadable)."""
    try:
        text = Path("/proc/self/mountinfo").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    return _parse_mountinfo(text)


def _host_mountinfo() -> list[dict]:
    """The host mount namespace's table (/proc/1/mountinfo).

    A stale service unit can give the API its own mount namespace and hide a
    drive the kernel and the helper really have mounted. PID 1 keeps the host
    table and its mountinfo is world-readable, so discovery and the Chronicle
    drive list still see the mount and can report the truth.
    """
    if not sys.platform.startswith("linux"):
        return []
    try:
        text = Path("/proc/1/mountinfo").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    return _parse_mountinfo(text)


def _device_devno(name: str) -> str:
    """``major:minor`` of a block device from sysfs, or '' when unavailable."""
    if not name or "/" in name:
        return ""
    try:
        return (Path("/sys/class/block") / name / "dev").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _kernel_mount_matches(entry: dict, volume: Volume, devno: str) -> bool:
    """Whether a kernel mount belongs to this block device.

    Two independent signals, because one is not enough: the filesystem's device
    number matches the block device's ``major:minor`` for a kernel driver, and
    the mount source resolves to the device node for a FUSE driver (exfat-fuse,
    ntfs-3g), whose mount carries an anonymous device number instead.
    """
    source = entry.get("source") or ""
    device = volume.device or ""
    if source and device:
        if source.startswith("/"):
            try:
                if os.path.realpath(source) == os.path.realpath(device):
                    return True
            except OSError:
                pass
        # A label-based or helper-based source can carry only the device name.
        if os.path.basename(source.rstrip("/")) == os.path.basename(device.rstrip("/")):
            return True
    if devno and entry.get("devno") == devno:
        return True
    return False


def _helper_mount_entries(settings: Settings) -> list[dict]:
    """Mount entries only the privileged helper can see.

    A stale service unit can hide the helper's mounts from this process. The
    drive is still mounted, so asking the helper keeps the card honest and says
    how to fix the service unit.
    """
    if not platform_info.helper_available():
        return []
    try:
        reply = _helper_call(settings, {"action": "storage.mounts", "params": {}}, timeout=2.0)
    except Exception:  # noqa: BLE001 - discovery must not fail on a helper problem
        return []
    if not isinstance(reply, dict) or not reply.get("ok"):
        return []
    entries = (reply.get("result") or {}).get("entries")
    if not isinstance(entries, list):
        return []
    found: list[dict] = []
    for item in entries:
        if isinstance(item, dict) and item.get("mountpoint"):
            entry = dict(item)
            entry["_host_only"] = True
            found.append(entry)
    return found


def apply_kernel_mounts(settings: Settings, volumes: list[Volume]) -> list[Volume]:
    """Make mount state agree with the kernel's own mount table.

    lsblk's MOUNTPOINTS is the primary source but it can be incomplete: a mount
    the kernel has may be missing there (a FUSE mount, an older lsblk, a mount
    made after discovery started). The helper reads /proc/self/mountinfo, so a
    drive the helper reports as mounted must never look unmounted here. A mount
    inside Aurora's own mount root wins over one elsewhere, and the kernel's
    read-only flag replaces any stored policy, because an existing mount keeps
    the flags it was made with.
    """
    if not sys.platform.startswith("linux") or not volumes:
        return volumes
    mounts = [dict(entry, _host_only=False) for entry in _kernel_mounts()]
    visible = {entry.get("mountpoint") for entry in mounts}
    hidden: list[dict] | None = None

    def hidden_mounts() -> list[dict]:
        nonlocal hidden
        if hidden is None:
            hidden = []
            seen = set(visible)
            # The host's own mount table: a mount the API cannot see because
            # its service unit is stale is still a real mount on this host.
            for entry in _host_mountinfo():
                point = entry.get("mountpoint") or ""
                if point and point not in seen and (in_managed_root(point, settings) or mounted_outside(point)):
                    hidden.append(dict(entry, _host_only=True))
                    seen.add(point)
            # The helper's table: the helper shares the host mount namespace.
            for entry in _helper_mount_entries(settings):
                point = entry.get("mountpoint") or ""
                if point and point not in seen:
                    hidden.append(entry)
                    seen.add(point)
        return hidden

    root = settings.mount_root
    for volume in volumes:
        if volume.demo or volume.system:
            continue
        devno = _device_devno(volume.name)
        matches = [entry for entry in mounts if _kernel_mount_matches(entry, volume, devno)]
        if not matches:
            matches = [entry for entry in hidden_mounts() if _kernel_mount_matches(entry, volume, devno)]
        if not matches:
            # A helper mount can use a label as its source; the saved mount
            # path (or the target Aurora would choose) still identifies it.
            wanted = {p for p in (volume.mount_path, volume.mountpoint) if p}
            if wanted:
                matches = [
                    entry for entry in (mounts + hidden_mounts())
                    if entry.get("mountpoint") in wanted
                ]
        if not matches:
            continue
        managed = [
            entry for entry in matches
            if entry["mountpoint"] and Path(entry["mountpoint"]).resolve() != Path(root).resolve()
            and in_managed_root(entry["mountpoint"], settings)
        ]
        # A visible mount wins over a helper-only one at the same place.
        managed.sort(key=lambda entry: bool(entry.get("_host_only")))
        preferred = volume.mount_path or ""
        if managed:
            chosen = next(
                (entry for entry in managed if entry["mountpoint"] == volume.mountpoint),
                None,
            ) or next(
                (entry for entry in managed if preferred and entry["mountpoint"] == preferred),
                None,
            ) or managed[0]
        elif volume.mountpoint:
            chosen = next((entry for entry in matches if entry["mountpoint"] == volume.mountpoint), None)
        elif preferred:
            chosen = next((entry for entry in matches if entry["mountpoint"] == preferred), None)
        else:
            chosen = matches[0]
        if chosen is None:
            continue
        host_only = bool(chosen.get("_host_only"))
        moved = volume.mountpoint != chosen["mountpoint"]
        volume.mountpoint = chosen["mountpoint"]
        volume.host_only_mount = host_only
        if host_only:
            # Never show the size of the filesystem that happens to sit under
            # a mount this process cannot see.
            volume.used, volume.free = None, None
        elif moved or volume.used is None:
            volume.used, volume.free = _disk_usage(chosen["mountpoint"])
        volume.read_only = bool(chosen["read_only"])
        warning_prefix = "The drive is mounted at this path, but Aurora's service cannot see the mount."
        volume.warnings = [w for w in volume.warnings if not w.startswith(warning_prefix)]
        if host_only:
            volume.warnings.append(
                warning_prefix
                + " Run sudo bash deploy/update.sh on the Pi to install the current service unit, then reload this page."
            )
    return volumes


def managed_roots(settings: Settings) -> tuple[Path, ...]:
    """Mount roots Aurora manages: the configured one and the standard Pi path."""
    roots = [Path(settings.mount_root)]
    try:
        standard = Path(DEFAULT_MOUNT_ROOT)
        if standard.resolve() not in {root.resolve() for root in roots}:
            roots.append(standard)
    except OSError:
        pass
    return tuple(roots)


def in_managed_root(path: str | Path | None, settings: Settings) -> bool:
    """True when a mount point sits inside one of Aurora's mount roots."""
    if not path:
        return False
    candidate = Path(path)
    return any(_inside(candidate, root) for root in managed_roots(settings))


def managed_mounts(settings: Settings, *, fresh: bool = False) -> list[dict]:
    """Every real mount under Aurora's mount root(s), from kernel to helper.

    1.0.13: the backup path and the Storage page must never disagree about a
    drive that is really mounted at /mnt/aurora/drives/<name>. This reads the
    process mount table, the host table (/proc/1/mountinfo) and the helper's
    table, so a drive under Aurora's mount root is always reported as
    connected, even when lsblk or the helper's reply is incomplete.
    """
    if not sys.platform.startswith("linux"):
        return []
    try:
        raw_volumes = _raw_discover(settings.demo_mode, fresh=fresh)
    except StorageError:
        raw_volumes = []
    entries: list[dict] = []
    seen: set[str] = set()
    for entry in _kernel_mounts():
        point = entry.get("mountpoint") or ""
        if point and point not in seen and in_managed_root(point, settings):
            seen.add(point)
            entries.append(dict(entry, _host_only=False))
    for entry in _host_mountinfo():
        point = entry.get("mountpoint") or ""
        if point and point not in seen and in_managed_root(point, settings):
            seen.add(point)
            entries.append(dict(entry, _host_only=True))
    for entry in _helper_mount_entries(settings):
        point = entry.get("mountpoint") or ""
        if point and point not in seen and in_managed_root(point, settings):
            seen.add(point)
            entries.append(dict(entry, _host_only=True))
    results: list[dict] = []
    for entry in entries:
        point = entry["mountpoint"]
        name = Path(point).name or point
        match: Volume | None = None
        for volume in raw_volumes:
            if volume.demo or volume.system:
                continue
            devno = _device_devno(volume.name)
            if _kernel_mount_matches(entry, volume, devno):
                match = volume
                break
        stable = match.stable_id if match else ""
        results.append({
            "id": f"vol:{stable}" if stable else f"vol:mnt:{name}",
            "name": match.display_name if match else name,
            "mountpoint": point,
            "read_only": bool(entry.get("read_only")),
            "fstype": str(entry.get("fstype") or (match.fstype if match else "")),
            "device": match.device if match else str(entry.get("source") or ""),
            "stable_id": stable,
            "host_only": bool(entry.get("_host_only")),
        })
    return results


def _root_device_names() -> set[str]:
    """Kernel names of the device tree that hosts the running system."""
    names: set[str] = set()
    try:
        for mount in psutil.disk_partitions(all=False):
            if mount.mountpoint in SYSTEM_MOUNTPOINTS:
                source = mount.device
                if source.startswith("/dev/"):
                    names.add(os.path.basename(source))
    except Exception:
        pass
    for path in ("/proc/mounts",):
        try:
            for line in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
                parts = line.split()
                if len(parts) >= 2 and parts[1] in SYSTEM_MOUNTPOINTS and parts[0].startswith("/dev/"):
                    names.add(os.path.basename(parts[0]))
        except OSError:
            pass
    return names


def _identity(raw: dict) -> tuple[str, str]:
    uuid = (raw.get("uuid") or "").strip()
    partuuid = (raw.get("partuuid") or "").strip()
    serial = (raw.get("serial") or "").strip()
    if uuid:
        return f"fs:{uuid}", "filesystem UUID"
    if partuuid:
        return f"part:{partuuid}", "partition UUID"
    if serial and raw.get("type") == "disk":
        return f"disk:{serial}", "disk serial"
    return "", ""


def _slug(text: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "-", text).strip("-.")
    return cleaned[:40] or "volume"


def _disk_usage(mountpoint: str) -> tuple[int | None, int | None]:
    try:
        usage = shutil.disk_usage(mountpoint)
        return int(usage.used), int(usage.free)
    except OSError:
        return None, None


# --------------------------------------------------------------------------
# Access: can the unprivileged API actually use the mount?
# --------------------------------------------------------------------------
# A mount can succeed and still be useless. On ext4/xfs/btrfs/f2fs there is no
# mount option that overrides ownership, so a drive formatted on another machine
# arrives owned by that machine's uid: Aurora reads it and every write fails
# with "permission denied". Reporting that state honestly - and offering one
# repair - is worth more than another mount button.
ACCESS_TTL = 30.0
WRITE_PROBE_NAME = ".aurora-write-test"
_access_cache: dict[str, tuple[float, dict]] = {}
# Drives the owner unmounted (or ejected) by hand. The watcher leaves them
# alone until the drive is unplugged, mounted again, or the API restarts, so
# pressing Unmount is not undone a few seconds later.
_manual_unmounts: set[str] = set()


def _account_name(uid: int, gid: int) -> str:
    if os.name != "posix":
        return f"{uid}:{gid}"
    try:
        import grp
        import pwd

        return f"{pwd.getpwuid(uid).pw_name} ({uid}) : {grp.getgrgid(gid).gr_name} ({gid})"
    except (ImportError, KeyError):
        return f"{uid}:{gid}"


def service_account() -> str:
    if os.name != "posix":
        return "this process"
    try:
        import pwd

        return f"{pwd.getpwuid(os.getuid()).pw_name} ({os.getuid()})"
    except (ImportError, KeyError):
        return str(os.getuid())


def probe_access(volume: Volume, *, cache: bool = True) -> dict:
    """Read and write test as the service user, with the reason when it fails.

    The write test is a single hidden byte-file that is removed again; it is
    cached for ``ACCESS_TTL`` because discovery runs on every poll. Read-only
    mounts are never write-tested: the kernel would refuse anyway, and the
    answer would be about the mount flag rather than about ownership.
    """
    result: dict = {
        "checked": False, "read": None, "write": None, "reason": "",
        "owner": "", "mode": "", "service_user": service_account(), "path": volume.mountpoint or "",
    }
    if os.name != "posix" or not volume.mountpoint:
        return result
    if volume.host_only_mount:
        # The service cannot see this mount. Never probe (or write to) the
        # folder that merely sits under the mount point on the system disk.
        result.update(
            checked=True,
            read=False,
            write=False,
            host_only=True,
            reason=(
                f"{volume.display_name} is mounted at {volume.mountpoint}, but Aurora's service "
                "cannot see the mount. Run sudo bash deploy/update.sh on the Pi to install "
                "the current service unit, then reload Storage."
            ),
        )
        return result
    point = Path(volume.mountpoint)
    key = f"{volume.stable_id}|{volume.mountpoint}|{int(bool(volume.read_only))}"
    cached = _access_cache.get(key)
    if cache and cached and time.time() - cached[0] < ACCESS_TTL:
        return copy.deepcopy(cached[1])

    try:
        info = point.stat()
    except PermissionError:
        # The computer desktop mounted the drive under /media/<user>, a folder
        # that belongs to the desktop user and is normally closed to Aurora's
        # service user. The drive is mounted and detected; Aurora just cannot
        # look inside until the owner connects it with one tap.
        result.update(
            checked=True,
            read=False,
            write=False,
            reason=(
                "The computer desktop mounted this drive in a folder Aurora is not "
                "allowed to open. Use for Aurora Library lets Aurora manage the drive."
            ),
        )
        _access_cache[key] = (time.time(), copy.deepcopy(result))
        return result
    except OSError as exc:
        result.update(reason=f"The mount point cannot be inspected: {exc.strerror or exc}.")
        return result

    result["checked"] = True
    result["owner"] = _account_name(info.st_uid, info.st_gid)
    result["mode"] = oct(stat.S_IMODE(info.st_mode))[2:].rjust(4, "0")

    try:
        with os.scandir(point) as entries:
            next(entries, None)
        result["read"] = True
    except PermissionError:
        result["read"] = False
        result["write"] = False
        result["reason"] = (
            f"Aurora's service user {service_account()} is not allowed to read {point}: "
            f"it belongs to {result['owner']} with mode {result['mode']}. "
            "This drive is read-only for Aurora. Use for Aurora Library lets Aurora manage it."
        )
    except OSError as exc:
        result["read"] = False
        result["write"] = False
        result["reason"] = f"The drive's contents could not be listed: {exc.strerror or exc}."

    if result["read"] is False:
        _access_cache[key] = (time.time(), copy.deepcopy(result))
        return result

    if volume.read_only:
        result["write"] = False
        result["reason"] = (
            "Mounted read-only, so Aurora can browse but not save. Switch this drive to "
            "read/write in Storage to put files on it."
        )
        _access_cache[key] = (time.time(), copy.deepcopy(result))
        return result

    probe = point / WRITE_PROBE_NAME
    try:
        probe.write_bytes(b"a")
        probe.unlink(missing_ok=True)
        result["write"] = True
        result["reason"] = ""
    except PermissionError:
        result["write"] = False
        result["reason"] = (
            f"Aurora can read this drive but not write to its top folder: {point} belongs to "
            f"{result['owner']} with mode {result['mode']}, while Aurora runs as "
            f"{service_account()}. This drive is read-only for Aurora. Use for Aurora "
            "Library lets Aurora manage it and give Aurora ownership of the drive's folders."
        )
    except OSError as exc:
        result["write"] = False
        result["reason"] = f"The write test failed: {exc.strerror or exc}."
    finally:
        try:
            probe.unlink(missing_ok=True)
        except OSError:
            pass
    _access_cache[key] = (time.time(), copy.deepcopy(result))
    return result


def annotate_access(volumes: list[Volume]) -> list[Volume]:
    for volume in volumes:
        if volume.mountpoint and not volume.system and not volume.demo:
            volume.access = probe_access(volume)
    return volumes


def discover_with_access(settings: Settings, *, fresh: bool = False) -> list[Volume]:
    return annotate_access(discover(settings, fresh=fresh))


def non_storage_kind(raw: dict) -> str:
    """Why a block node is not mass storage, or '' when it is.

    Checked in order: the type the kernel reports, then the kernel device name.
    An unknown type is excluded rather than guessed at, so a future kernel class
    cannot silently appear as a mountable volume.
    """
    name = str(raw.get("name") or raw.get("kname") or "").strip()
    dtype = str(raw.get("type") or "").strip().lower()
    if dtype in NON_STORAGE_TYPES:
        return NON_STORAGE_TYPES[dtype]
    for pattern, reason in PSEUDO_NAME_PATTERNS:
        if pattern.match(name):
            return reason
    if dtype not in STORAGE_TYPES:
        return f"unsupported device class '{dtype or 'unknown'}'"
    return ""


def classify_nodes(
    children: list[dict], system_names: set[str] | None = None
) -> tuple[list[Volume], list[dict]]:
    """Split raw lsblk nodes into mass-storage volumes and everything ignored.

    Children of an ignored node are ignored with it: a partition of a loop or
    device-mapper node is not storage hardware either.
    """
    excluded: list[dict] = []
    volumes = _walk_linux(children, "", system_names or set(), excluded)
    return volumes, excluded


def _walk_linux(
    children: list[dict],
    parent: str = "",
    system_names: set[str] | None = None,
    excluded: list[dict] | None = None,
) -> list[Volume]:
    system_names = system_names or set()
    excluded = excluded if excluded is not None else []
    volumes: list[Volume] = []
    for raw in children:
        name = str(raw.get("name") or raw.get("kname") or "")
        dtype = str(raw.get("type") or "")
        ignored = non_storage_kind(raw)
        if ignored:
            excluded.append(
                {
                    "name": name or str(raw.get("path") or "unknown"),
                    "kind": ignored,
                    "device": str(raw.get("path") or (f"/dev/{name}" if name else "")),
                }
            )
            continue
        points = _mountpoints(raw)
        stable, source = _identity(raw)
        system = name in system_names or bool(set(points) & SYSTEM_MOUNTPOINTS)
        mountpoint = points[0] if points else None
        used, free = _disk_usage(mountpoint) if mountpoint else (None, None)
        fstype = (raw.get("fstype") or "").strip().lower()
        ro = bool(raw.get("ro"))
        warnings: list[str] = []
        if dtype == "part" and not fstype:
            warnings.append("No filesystem detected. Aurora will not format this partition.")
        if len(points) > 1:
            warnings.append("Volume is mounted in more than one place; unmounting affects all of them.")
        demo = str(raw.get("label") or "").lower().startswith("aurora-demo")
        volume = Volume(
            stable_id=stable,
            name=name,
            device=str(raw.get("path") or f"/dev/{name}"),
            parent=parent,
            label=(raw.get("label") or "").strip(),
            model=(raw.get("model") or "").strip(),
            serial=(raw.get("serial") or "").strip(),
            fstype=fstype,
            fsver=(raw.get("fsver") or "").strip(),
            size=int(raw.get("size") or 0),
            used=used,
            free=free,
            mountpoint=mountpoint,
            read_only=ro,
            removable=bool(raw.get("rm")),
            hotplug=bool(raw.get("hotplug")),
            transport=(raw.get("tran") or "").strip(),
            system=system,
            identity_source=source,
            warnings=warnings,
            demo=demo,
        )
        volumes.append(volume)
        volumes.extend(_walk_linux(raw.get("children") or [], name, system_names, excluded))
    return volumes


def _derive_linux_state(volume: Volume, settings: Settings) -> None:
    volume.capabilities = {
        "mount": False,
        "unmount": False,
        "adopt": False,
        "eject": False,
        "reason": "",
    }
    if volume.system:
        volume.state = "system"
        volume.capabilities["reason"] = "This device hosts the running system."
        return
    if not volume.fstype:
        volume.state = "unformatted"
        volume.capabilities["reason"] = "No filesystem detected. Aurora never formats devices."
        return
    if volume.fstype not in SUPPORTED_FILESYSTEMS and volume.fstype not in READ_ONLY_FILESYSTEMS:
        volume.state = "unsupported"
        volume.capabilities["reason"] = f"Filesystem '{volume.fstype}' is not supported for mounting."
        return
    helper = platform_info.helper_available()
    if volume.mountpoint:
        # 1.0.7: a mounted drive is used where it is. Aurora mounts plug-in
        # drives under its own mount root; if the system mounted the drive
        # first (under /media or anywhere else), Aurora uses that mount and
        # shows the drive as mounted. There is no approval or take-over step.
        # 1.0.8: a mount the computer desktop owns is never unmounted from
        # here. Unmount and Eject are offered only for a mount under Aurora's
        # own root; the desktop mount is released only by the owner's tap on
        # “Use for Aurora Library”.
        inside = in_managed_root(volume.mountpoint, settings)
        volume.state = "read-only" if volume.read_only else "mounted"
        volume.capabilities["unmount"] = helper and inside
        volume.capabilities["eject"] = volume.removable and helper and inside
        if not inside:
            volume.capabilities["reason"] = (
                "Mounted by the computer desktop. Aurora uses it where it is."
            )
        return
    if not volume.stable_id:
        volume.state = "ambiguous"
        volume.capabilities["reason"] = "No stable identity is available, so Aurora will not mount it."
        return
    # A plug-in drive is mounted at once, with no approval click. The row the
    # helper reads is written by mount() itself.
    volume.capabilities["mount"] = helper
    volume.capabilities["eject"] = volume.removable and helper
    volume.state = "unmounted"
    volume.capabilities["reason"] = "" if helper else "Privileged helper unavailable on this host."


def _inside(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (ValueError, OSError):
        return False


def mounted_outside(path: str | None) -> bool:
    """True when a mount point is one of the media roots a desktop uses.

    The helper may release a mount under these roots (never forced) so the
    drive can be mounted under Aurora's own root, but only when the owner taps
    “Use for Aurora Library” for that drive.
    """
    if not path:
        return False
    candidate = Path(path)
    for root in EXTERNAL_MOUNT_ROOTS:
        if candidate == root:
            return False
        if _inside(candidate, root):
            return True
    return False


def qualifies_as_media(volume: Volume) -> bool:
    """Whether a volume is plug-in mass storage: what Aurora is allowed to list.

    Three independent signals count, because each fails somewhere: the kernel's
    removable flag, its hotplug flag, and the transport (a USB or SD/eMMC bridge
    is external even when the kernel calls the device fixed). The fourth is the
    mount point: a desktop mounting something under /media has decided it is
    plug-in media, and Aurora can use that mount.
    """
    if volume.removable or volume.hotplug:
        return True
    if volume.transport.strip().lower() in REMOVABLE_TRANSPORTS:
        return True
    return mounted_outside(volume.mountpoint)


def is_plug_in(volume: Volume) -> bool:
    """True for a drive a person plugs in: USB, SD/eMMC, removable, hotplug.

    This is the group Aurora uses automatically as the Vault. An internal disk
    or a system device is never in it, whatever the mount options say.
    """
    if volume.system:
        return False
    if volume.removable or volume.hotplug:
        return True
    return volume.transport.strip().lower() in REMOVABLE_TRANSPORTS


def external_mass_storage(volumes: list[Volume]) -> tuple[list[Volume], list[dict]]:
    """Narrow discovery to plug-in mass storage, keeping whole device trees.

    This is the only listing rule Aurora has: an internal disk is not a drive
    you plug in, so it is left out here rather than offered as something to
    mount. Nothing is hidden silently — filtered volumes are returned as a
    report so the interface can say how many were left out and why. A device is
    kept together with its whole tree, so a USB stick is listed as a disk with
    its partitions rather than as a partition floating on its own.
    """
    parents = {volume.name: volume.parent for volume in volumes}
    children: dict[str, list[str]] = {}
    for volume in volumes:
        if volume.parent:
            children.setdefault(volume.parent, []).append(volume.name)
    media = {volume.name for volume in volumes if qualifies_as_media(volume)}

    # A partition of a removable disk is removable too, even when the kernel
    # reports the individual partition as fixed, and a partition that carries
    # the filesystem is shown together with its disk. So both directions are
    # walked: ancestors because the disk explains the partition, descendants
    # because the whole stick is media once any part of it is.
    keep = set(media)
    for name in media:
        ancestor = parents.get(name, "")
        while ancestor and ancestor not in keep:
            keep.add(ancestor)
            ancestor = parents.get(ancestor, "")
    pending = list(media)
    while pending:
        for child in children.get(pending.pop(), []):
            if child not in keep:
                keep.add(child)
                pending.append(child)

    kept: list[Volume] = []
    filtered: list[dict] = []
    for volume in volumes:
        if volume.name in keep:
            kept.append(volume)
        else:
            filtered.append(
                {
                    "name": volume.name,
                    "kind": "internal disk, not a plug-in drive",
                    "device": volume.device,
                }
            )
    return kept, filtered


# --------------------------------------------------------------------------
# Scope policy (persisted setting, read once per discovery pass)
# --------------------------------------------------------------------------

def _policy_snapshot(settings: Settings) -> tuple[dict[str, dict], dict]:
    """Approvals plus the storage settings, read in one connection."""
    try:
        with db.session(settings) as conn:
            rows = conn.execute("SELECT * FROM volumes").fetchall()
            auto = db.get_setting(conn, "storage.auto_mount_approved", False)
    except Exception:
        # A missing or locked database must not break read-only discovery.
        return {}, {"auto_mount_approved": False}
    return (
        {row["stable_id"]: dict(row) for row in rows},
        {"auto_mount_approved": bool(auto)},
    )


# --------------------------------------------------------------------------
# Windows discovery (development host): honest read-only volume inventory
# --------------------------------------------------------------------------

def _windows_volumes(excluded: list[dict] | None = None) -> list[Volume]:
    """Development-host inventory. Real, but Ubuntu-only mount actions stay gated.

    ``psutil.disk_partitions`` reads the mounted filesystem table directly, so
    this is fast enough for dashboard polling. Device letters are not stable
    identities, which is why approvals on Windows are not offered. Optical
    drives are dropped here for the same reason they are dropped on Linux.
    """
    excluded = excluded if excluded is not None else []
    try:
        partitions = psutil.disk_partitions(all=False)
    except OSError:
        return []
    volumes: list[Volume] = []
    for part in partitions:
        if "cdrom" in (part.opts or "").split(","):
            excluded.append({"name": part.device, "kind": "optical drive", "device": part.device})
            continue
        try:
            usage = shutil.disk_usage(part.mountpoint)
        except OSError:
            continue
        if usage.total <= 0:
            continue
        identity = part.device.strip() or part.mountpoint
        stable = f"win:{hashlib.sha1(identity.encode('utf-8')).hexdigest()[:16]}" if identity else ""
        label = part.device.replace(":\\", "").replace(":/", "") or part.mountpoint
        volume = Volume(
            stable_id=stable,
            name=part.device,
            device=part.device,
            label=label,
            fstype=(part.fstype or "").strip().lower(),
            size=int(usage.total),
            used=int(usage.used),
            free=int(usage.free),
            mountpoint=part.mountpoint,
            read_only="ro" in (part.opts or "").split(","),
            removable="removable" in (part.opts or "").split(","),
            transport="removable" if "removable" in (part.opts or "") else "fixed",
            identity_source="drive path (not stable)",
            warnings=["Windows development host: Aurora mount actions are Linux-only."],
        )
        volume.state = "mounted"
        volume.capabilities = {
            "mount": False,
            "unmount": False,
            "eject": False,
            "reason": "Windows development host. Mount actions require Linux.",
        }
        volumes.append(volume)
    return volumes


# --------------------------------------------------------------------------
# Demo fixtures (explicit opt-in, always labelled)
# --------------------------------------------------------------------------

def _demo_volumes() -> list[Volume]:
    now = time.time()
    return [
        Volume(
            stable_id="fs:DEMO-MEDIA-0001",
            name="sdb1",
            device="/dev/sdb1",
            label="Aurora Demo — Media",
            fstype="ext4",
            fsver="1.0",
            size=2 * 1024**4,
            used=1180 * 1024**3,
            free=2 * 1024**4 - 1180 * 1024**3,
            mountpoint=None,
            removable=True,
            hotplug=True,
            transport="usb",
            state="unmounted",
            identity_source="filesystem UUID",
            approved=True,
            role="media",
            warnings=["Demo data — not a real device."],
            capabilities={"mount": True, "unmount": False, "eject": False, "reason": ""},
            demo=True,
        ),
        Volume(
            stable_id="fs:DEMO-BACKUP-0001",
            name="sda1",
            device="/dev/sda1",
            label="Aurora Demo — Backups",
            fstype="ext4",
            size=4 * 1024**4,
            used=2100 * 1024**3,
            free=4 * 1024**4 - 2100 * 1024**3,
            mountpoint=None,
            removable=False,
            transport="usb",
            state="detected",
            identity_source="filesystem UUID",
            approved=False,
            role="backups",
            warnings=["Demo data — not a real device.", "Not approved. Approve before mounting."],
            capabilities={"mount": False, "unmount": False, "eject": False,
                          "reason": "Not approved. Approve the exact device before mounting."},
            demo=True,
        ),
        Volume(
            stable_id="",
            name="mmcblk0p2",
            device="/dev/mmcblk0p2",
            fstype="",
            size=28 * 1024**3,
            removable=False,
            transport="mmc",
            state="unformatted",
            system=False,
            warnings=["No filesystem detected. Aurora will not format this device.",
                      "Demo data — not a real device."],
            capabilities={"mount": False, "unmount": False, "eject": False,
                          "reason": "No filesystem detected. Aurora never formats devices."},
            demo=True,
        ),
        Volume(
            stable_id="part:DEMO-SYSTEM-0001",
            name="mmcblk0p1",
            device="/dev/mmcblk0p1",
            label="armbi_root",
            fstype="ext4",
            size=29 * 1024**3,
            used=9 * 1024**3,
            free=20 * 1024**3,
            mountpoint="/",
            system=True,
            transport="mmc",
            state="system",
            identity_source="partition UUID",
            warnings=["Demo data — not a real device."],
            capabilities={"mount": False, "unmount": False, "eject": False,
                          "reason": "This device hosts the running system."},
            demo=True,
        ),
    ]


# --------------------------------------------------------------------------
# Public API
# --------------------------------------------------------------------------

# Raw block discovery can take seconds on some hosts (PowerShell on Windows).
# Cache the unmodified result briefly so dashboard polling never stacks up
# expensive enumerations; actions call discover(fresh=True) instead.
_RAW_TTL = 20.0 if os.name == "nt" else 4.0
_raw_cache: dict[str, tuple[float, list[Volume], list[dict]]] = {}
_raw_lock = threading.Lock()

# Everything the last scan deliberately ignored, so the interface can say what
# was hidden and why instead of leaving the owner guessing.
_last_excluded: list[dict] = []
_last_filtered: list[dict] = []


def _raw_discover(demo: bool, fresh: bool = False) -> list[Volume]:
    key = f"{demo}:{sys.platform}"
    with _raw_lock:
        cached = _raw_cache.get(key)
        if cached and not fresh and time.time() - cached[0] < _RAW_TTL:
            _last_excluded[:] = cached[2]
            return copy.deepcopy(cached[1])
        excluded: list[dict] = []
        if demo:
            volumes = _demo_volumes()
        elif sys.platform.startswith("linux"):
            volumes, excluded = classify_nodes(_lsblk(), system_names=_root_device_names())
        elif os.name == "nt":
            volumes = _windows_volumes(excluded)
        else:
            volumes = []
        _last_excluded[:] = excluded
        _raw_cache[key] = (time.time(), copy.deepcopy(volumes), copy.deepcopy(excluded))
        return volumes


def _group(items: list[dict]) -> dict[str, dict]:
    groups: dict[str, dict] = {}
    for item in items:
        group = groups.setdefault(item["kind"], {"kind": item["kind"], "count": 0, "examples": []})
        group["count"] += 1
        if len(group["examples"]) < 4:
            group["examples"].append(item["name"])
    return groups


def excluded_report() -> dict:
    """What the last scan ignored, grouped, for honest reporting."""
    groups = _group(_last_excluded)
    filtered_groups = _group(_last_filtered)
    return {
        "count": len(_last_excluded),
        "groups": sorted(groups.values(), key=lambda group: (-group["count"], group["kind"])),
        "filtered_count": len(_last_filtered),
        "filtered": sorted(filtered_groups.values(), key=lambda group: (-group["count"], group["kind"])),
        "mass_storage_only": True,
        "policy": MASS_STORAGE_POLICY,
        "scope_policy": SCOPE_POLICY,
    }


def discover(
    settings: Settings, *, include_demo: bool | None = None, fresh: bool = False
) -> list[Volume]:
    """Return the current volumes. Read-only and safe to call often."""
    demo = settings.demo_mode if include_demo is None else include_demo
    volumes = _raw_discover(demo, fresh=fresh)
    approvals, _prefs = _policy_snapshot(settings)
    # Demo fixtures exist to show every state a volume can be in, so they are
    # never narrowed.
    if demo:
        _last_filtered.clear()
    else:
        volumes, filtered = external_mass_storage(volumes)
        _last_filtered[:] = filtered

    for volume in volumes:
        if volume.demo:
            continue
        record = approvals.get(volume.stable_id) if volume.stable_id else None
        if record:
            volume.approved = bool(record["approved"])
            volume.auto_mount = bool(record["auto_mount"])
            volume.mount_path = str(record.get("mount_path") or "")
            choice = record.get("auto_mount_choice")
            volume.auto_mount_choice = None if choice is None else bool(choice)
            volume.role = record["role"]
            volume.label_override = record["label"]
            # A read-only choice saved from the Storage switch applies to an
            # unmounted volume. For a mounted volume the kernel's read-only
            # flag is always reported truthfully.
            if not volume.mountpoint:
                volume.read_only = volume.read_only or bool(record["read_only"])
    if not demo:
        # After policy is attached: the saved mount_path helps identify a
        # helper-only mount whose source is a label rather than a device path.
        apply_kernel_mounts(settings, volumes)
    for volume in volumes:
        if volume.demo:
            continue
        if sys.platform.startswith("linux"):
            _derive_linux_state(volume, settings)
        else:
            volume.capabilities.setdefault("mount", False)
            volume.state = volume.state or "unsupported"
    _touch_volumes(settings, volumes)
    return volumes


def _touch_volumes(settings: Settings, volumes: list[Volume]) -> None:
    if not volumes:
        return
    now = db.utcnow()
    with db.session(settings) as conn:
        for volume in volumes:
            if volume.demo or not STABLE_ID_RE.match(volume.stable_id or ""):
                continue
            conn.execute(
                "INSERT INTO volumes(stable_id, first_seen, last_seen) VALUES (?,?,?) "
                "ON CONFLICT(stable_id) DO UPDATE SET last_seen=excluded.last_seen",
                (volume.stable_id, now, now),
            )


def find_volume(settings: Settings, stable_id: str, *, fresh: bool = False) -> Volume:
    if not STABLE_ID_RE.match(stable_id or ""):
        raise StorageError("invalid_identity", "Malformed volume identifier.", 400)
    for volume in discover(settings, fresh=fresh):
        if volume.stable_id == stable_id:
            return volume
    raise StorageError("not_found", "That volume is not connected right now.", 404)


def approve(
    settings: Settings,
    stable_id: str,
    *,
    approved: bool,
    auto_mount: bool,
    read_only: bool,
    label: str,
    role: str,
    actor: str,
) -> dict:
    if not STABLE_ID_RE.match(stable_id or ""):
        raise StorageError("invalid_identity", "Malformed volume identifier.", 400)
    volume = find_volume(settings, stable_id, fresh=True)
    if volume.system:
        raise StorageError("protected_device", "The system device cannot be approved for mounting.", 400)
    if auto_mount and not approved:
        raise StorageError("invalid_policy", "Auto-mount requires the device to be approved first.", 400)
    if auto_mount and not volume.removable and not volume.hotplug:
        raise StorageError(
            "invalid_policy",
            "Auto-mount is limited to removable or hotplug devices.",
            400,
        )
    if role not in ROLES:
        raise StorageError("invalid_role", "Unknown role.", 400)
    if label and len(label) > 64:
        raise StorageError("invalid_label", "Labels are limited to 64 characters.", 400)
    with db.session(settings) as conn:
        conn.execute(
            "INSERT INTO volumes(stable_id, label, role, approved, auto_mount, read_only, "
            "first_seen, last_seen) VALUES (?,?,?,?,?,?,?,?) "
            "ON CONFLICT(stable_id) DO UPDATE SET label=excluded.label, role=excluded.role, "
            "approved=excluded.approved, auto_mount=excluded.auto_mount, "
            "read_only=excluded.read_only, last_seen=excluded.last_seen",
            (
                stable_id,
                label.strip(),
                role,
                1 if approved else 0,
                1 if auto_mount else 0,
                1 if read_only else 0,
                db.utcnow(),
                db.utcnow(),
            ),
        )
        db.audit(
            conn,
            actor=actor,
            action="storage.approve" if approved else "storage.revoke",
            target=stable_id,
            detail=f"role={role} auto_mount={auto_mount} read_only={read_only}",
        )
        db.insert_notification(
            conn,
            "info" if approved else "warning",
            f"{'Approved' if approved else 'Revoked'} {volume.display_name}",
            "Approval is stored against the device's stable identity and revalidated on every mount.",
            source="storage",
        )
    return find_volume(settings, stable_id, fresh=True).to_dict()


def _sibling_names(settings: Settings, volume: Volume) -> set[str]:
    """Folder names already claimed by the other volumes that are connected."""
    try:
        peers = discover(settings)
    except StorageError:
        return set()
    names: set[str] = set()
    for peer in peers:
        if peer.stable_id == volume.stable_id:
            continue
        label = (peer.label_override or peer.label or "").strip()
        if label:
            names.add(_slug(label).casefold())
    return names


def mount_target_for(settings: Settings, volume: Volume) -> Path:
    """Where an approved volume mounts: ``<mount root>/<the name on the drive>``.

    The folder is named the way the drive is named everywhere else - the Vault,
    an SMB share, a terminal - rather than after its UUID, so a path reads as
    ``/mnt/aurora/drives/CHILLDRIVE`` instead of a number nobody recognises.
    The UUID stays the identity that is approved and re-checked before every
    mount; it is only used as the folder name when the drive carries no label,
    and as a suffix when two connected drives share one.
    """
    saved = (volume.mount_path or "").strip()
    if saved:
        candidate = Path(saved)
        if (
            candidate.is_absolute()
            and _inside(candidate, settings.mount_root)
            and candidate.resolve() != settings.mount_root.resolve()
        ):
            return candidate.resolve()
    label = (volume.label_override or volume.label or "").strip()
    name = _slug(label)[:32] if label else ""
    if not name:
        name = _slug(volume.stable_id.split(":", 1)[-1])[:24] or "volume"
    if name.casefold() in _sibling_names(settings, volume):
        suffix = _slug(volume.stable_id.split(":", 1)[-1])[-4:] or "2"
        name = f"{name}-{suffix}"[:40]
    target = (settings.mount_root / name).resolve()
    if not _inside(target, settings.mount_root):
        raise StorageError("unsafe_target", "Refusing a mount point outside the Aurora mount root.")
    return target


def adopt(settings: Settings, stable_id: str, actor: str) -> dict:
    """Take over a mount the system created under a media root.

    The existing mount is unmounted first and never forced: if anything is
    holding the volume open, Aurora stops and says so instead of pulling it out
    from under a running program. Only then is the volume mounted under Aurora's
    own mount root, through the same validated path as any other mount.
    """
    available, reason = platform_info.probe_mount_support()
    if not available:
        raise StorageError("not_supported", reason or "Mounting is unavailable on this host.")
    volume = find_volume(settings, stable_id, fresh=True)
    if _inside(Path(volume.mountpoint or ""), settings.mount_root):
        raise StorageError("already_managed", "Aurora already manages that mount point.", 409)
    if not volume.mountpoint:
        raise StorageError("not_mounted", "That volume is not mounted, so there is nothing to take over.", 409)
    if not mounted_outside(volume.mountpoint):
        raise StorageError(
            "not_managed",
            "That volume is mounted outside Aurora's mount root and outside the media roots it manages.",
            409,
        )
    _ensure_policy(settings, volume)
    previous = volume.mountpoint
    reply = _helper_call(settings, {"action": "storage.unmount", "params": {"target": previous}})
    if not reply.get("ok"):
        error = reply.get("error") or {}
        message = error.get("message", "The existing mount could not be released.")
        with db.session(settings) as conn:
            db.audit(conn, actor, "storage.adopt", stable_id, "error", message[:300])
        if error.get("code") == "busy":
            raise StorageError(
                "busy",
                "Something is still using the drive at its current mount point, so Aurora left it "
                "alone. Close open files (a file manager window counts) and try again.",
                409,
            )
        raise StorageError(error.get("code", "unmount_failed"), message, 409)
    with db.session(settings) as conn:
        db.audit(conn, actor, "storage.adopt", stable_id, "ok", f"released {previous}; mounting under Aurora")
    time.sleep(0.3)
    return mount(settings, stable_id, actor)


def _adopt_managed_mount(settings: Settings, volume: Volume, actor: str, *, point: str = "") -> dict:
    """Accept a mount already under Aurora's own mount root as success.

    The kernel already has the drive mounted where Aurora mounts drives: it can
    be left over from an earlier attempt, from the helper's own mount, or from
    a restart. Refusing it with "already mounted" left the page saying
    "unmounted" while the drive was mounted and unusable. Adopting it checks
    that the service user can really read and write it, records the mount and
    reports it, exactly as a fresh mount would. An explicit ``point`` is used
    when the helper reports the existing mount and discovery has not caught up
    yet.
    """
    fresh = find_volume(settings, volume.stable_id, fresh=True)
    point = point or fresh.mountpoint or volume.mountpoint or ""
    if not point or not in_managed_root(point, settings):
        raise StorageError(
            "not_managed",
            "That drive is mounted outside Aurora's mount root, so Aurora will not take it over.",
            409,
        )
    fresh.mountpoint = point
    fresh.mount_path = fresh.mount_path or point
    # A mount only the host sees is recorded honestly: the service cannot
    # write to it until its systemd unit is updated.
    visible = any(
        entry.get("mountpoint")
        and os.path.realpath(entry["mountpoint"]) == os.path.realpath(point)
        for entry in _kernel_mounts()
    )
    fresh.host_only_mount = not visible
    fresh.access = probe_access(fresh, cache=False)
    now = db.utcnow()
    if fresh.host_only_mount:
        message = (
            f"{fresh.display_name} is already mounted at {point}, but Aurora's service cannot see "
            "the mount yet. Run sudo bash deploy/update.sh on the Pi, then reload Storage."
        )
    else:
        message = f"{fresh.display_name} is already mounted and ready at {point}."
    with db.session(settings) as conn:
        conn.execute(
            "UPDATE volumes SET last_mount = ?, last_seen = ?, mount_path = ?, "
            "approved = 1 WHERE stable_id = ?",
            (now, now, point, fresh.stable_id),
        )
        db.audit(conn, actor, "storage.mount", fresh.stable_id, "ok", f"adopted existing mount at {point}")
        db.insert_notification(
            conn,
            "warning" if fresh.host_only_mount else "success",
            f"{fresh.display_name} is already mounted" if fresh.host_only_mount else f"{fresh.display_name} mounted",
            message, source="storage",
        )
        if fresh.access.get("write") is False and not fresh.read_only and not fresh.host_only_mount:
            db.insert_notification(
                conn, "warning",
                f"{fresh.display_name} is mounted but Aurora cannot write to it",
                fresh.access.get("reason") or "", source="storage",
            )
    result = fresh.to_dict()
    result["already_mounted"] = True
    result["message"] = message
    return result


def _ensure_policy(settings: Settings, volume: Volume) -> None:
    """Record a plug-in drive as usable without an approval click.

    1.0.7 removed the approval step: a plugged-in drive is mounted at once.
    The helper still re-reads the SQLite row before every mount, so the row is
    written here when it is missing, or when an old record says the drive is
    not approved. A read-only choice made with the Storage switch is kept.
    """
    stamp = db.utcnow()
    with db.session(settings) as conn:
        conn.execute(
            "INSERT INTO volumes(stable_id, label, role, approved, auto_mount, read_only, "
            "first_seen, last_seen) VALUES (?,?,?,?,?,?,?,?) "
            "ON CONFLICT(stable_id) DO UPDATE SET approved=1, "
            "auto_mount=CASE WHEN volumes.auto_mount_choice = 0 THEN 0 ELSE 1 END, "
            "last_seen=excluded.last_seen",
            (
                volume.stable_id,
                volume.label_override,
                volume.role or "general",
                1,
                1,
                1 if volume.read_only else 0,
                stamp,
                stamp,
            ),
        )
    volume.approved = True
    volume.auto_mount = True


LIBRARY_DRIVE_SETTING = "storage.library_drive"


def library_drive_id(settings: Settings) -> str:
    """Stable identity of the drive the owner picked as the Aurora Library."""
    try:
        with db.session(settings) as conn:
            value = db.get_setting(conn, LIBRARY_DRIVE_SETTING, "")
    except Exception:
        return ""
    return str(value or "").strip()


def use_for_library(settings: Settings, stable_id: str, actor: str) -> dict:
    """Make one connected drive the Aurora Library and the Vault with one tap.

    1.0.8: a drive the computer desktop mounted under /media, /run/media or
    /mnt is used where it is when Aurora can read and write it. When it is not
    usable there, this tap is the consent to release the desktop mount and
    mount the drive under Aurora's own root, with ownership so Aurora can save
    files. A bare drive is mounted first. The choice is saved by stable
    identity, so the Vault, the Aurora Library and Chronicle uploads use this
    drive at once.
    """
    available, reason = platform_info.probe_mount_support()
    if not available:
        raise StorageError("not_supported", reason or "Mounting is unavailable on this host.")
    volume = find_volume(settings, stable_id, fresh=True)
    if volume.system:
        raise StorageError("protected_device", "The system device cannot be chosen as the Aurora Library.", 400)
    if not is_plug_in(volume):
        raise StorageError("not_plug_in", "Only a plug-in drive can be the Aurora Library.", 400)
    if volume.fstype not in SUPPORTED_FILESYSTEMS:
        raise StorageError(
            "unsupported_filesystem",
            f"Filesystem '{volume.fstype or 'none'}' is not supported. Aurora never formats drives.",
            409,
        )
    _manual_unmounts.discard(volume.stable_id)
    _ensure_policy(settings, volume)
    if not volume.mountpoint:
        mount(settings, volume.stable_id, actor)
        volume = find_volume(settings, volume.stable_id, fresh=True)
    elif not in_managed_root(volume.mountpoint, settings):
        access = probe_access(volume, cache=False)
        usable = access.get("read") is True and access.get("write") is True
        if not usable:
            if not mounted_outside(volume.mountpoint):
                raise StorageError(
                    "not_managed",
                    "That drive is mounted outside Aurora's mount root and outside the media roots "
                    "Aurora manages.",
                    409,
                )
            # The tap is the consent: release the desktop mount, then mount the
            # drive under Aurora's root with its own ownership and write access.
            adopt(settings, volume.stable_id, actor)
            volume = find_volume(settings, volume.stable_id, fresh=True)
    if volume.mountpoint and not volume.read_only:
        access = probe_access(volume, cache=False)
        if access.get("write") is False:
            # Same automatic ownership repair the auto-mounter uses. A failure
            # does not hide the choice: the card reports read-only honestly.
            try:
                grant_access(settings, volume.stable_id, recursive=True, actor=actor)
            except StorageError:
                pass
    fresh = find_volume(settings, volume.stable_id, fresh=True)
    fresh.access = probe_access(fresh, cache=False)
    _forget_access(fresh.stable_id)
    with db.session(settings) as conn:
        db.set_setting(conn, LIBRARY_DRIVE_SETTING, fresh.stable_id, actor=actor)
        db.audit(conn, actor, "storage.library", fresh.stable_id, "ok", f"library at {fresh.mountpoint}")
        db.insert_notification(
            conn,
            "success",
            f"{fresh.display_name} is now the Aurora Library",
            f"The Vault, the Aurora Library and Chronicle uploads use {fresh.mountpoint or fresh.display_name}.",
            source="storage",
        )
    result = fresh.to_dict()
    result["is_library"] = True
    return result


def validate_mount(settings: Settings, volume: Volume, target: Path) -> list[str]:
    problems: list[str] = []
    if volume.system:
        problems.append("This device hosts the running system.")
    if not is_plug_in(volume):
        problems.append("This device is not a plug-in drive, so Aurora will not mount it.")
    if not volume.stable_id:
        problems.append("The device has no stable identity.")
    if volume.fstype not in SUPPORTED_FILESYSTEMS:
        problems.append(f"Filesystem '{volume.fstype or 'none'}' is not supported for mounting.")
    if volume.mountpoint:
        problems.append("The device is already mounted.")
    if not DEVICE_RE.match(volume.device):
        problems.append("The kernel device path is not a valid block device path.")
    if not _inside(target, settings.mount_root):
        problems.append("The mount point is outside the Aurora mount root.")
    if target.exists() and any(target.iterdir()):
        problems.append("The mount point is not empty; Aurora will not mount over existing data.")
    return problems


def mount(settings: Settings, stable_id: str, actor: str) -> dict:
    available, reason = platform_info.probe_mount_support()
    if not available:
        raise StorageError("not_supported", reason or "Mounting is unavailable on this host.")
    _manual_unmounts.discard(stable_id)
    # Identity is re-read from the kernel immediately before acting.
    volume = find_volume(settings, stable_id, fresh=True)
    if volume.mountpoint:
        if in_managed_root(volume.mountpoint, settings):
            return _adopt_managed_mount(settings, volume, actor)
        # The system already mounted it: Aurora uses it where it is.
        volume.access = probe_access(volume, cache=False)
        result = volume.to_dict()
        result["already_mounted"] = True
        result["message"] = f"{volume.display_name} is already mounted and ready at {volume.mountpoint}."
        return result
    # No approval click: record the drive now with the safe defaults (read/write
    # unless the drive or the Storage switch says read-only).
    _ensure_policy(settings, volume)
    volume.approved = True
    target = mount_target_for(settings, volume)
    problems = validate_mount(settings, volume, target)
    if problems:
        with db.session(settings) as conn:
            db.audit(conn, actor, "storage.mount", stable_id, "denied", "; ".join(problems))
        raise StorageError("mount_refused", " ".join(problems), 409)

    try:
        target.mkdir(parents=True, exist_ok=True)
        os.chmod(target, 0o750)
    except OSError as exc:
        # The mount root itself may be missing or owned by root (a fresh
        # install before deploy/install.sh created it). Say so plainly instead
        # of raising a 500 the interface would render as "unexpected error".
        raise StorageError(
            "mount_root_unwritable",
            f"Aurora cannot create {target}: {exc.strerror or exc}. "
            f"The mount root {settings.mount_root} must exist and belong to the service user.",
            409,
        ) from None

    request = {
        "action": "storage.mount",
        "params": {
            "stable_id": volume.stable_id,
            "device": volume.device,
            "target": str(target),
            "fstype": volume.fstype,
            "read_only": bool(volume.read_only),
        },
    }
    reply = _helper_call(settings, request)
    adopted_point = _already_mounted_point(reply)
    if not reply.get("ok"):
        error = reply.get("error") or {}
        if adopted_point and in_managed_root(adopted_point, settings):
            # The kernel already has it mounted under Aurora's mount root:
            # adopt it instead of failing on a mount that is already the one
            # Aurora wanted. The mount point comes from the helper's reply
            # because discovery may not see the mount yet.
            return _adopt_managed_mount(settings, volume, actor, point=adopted_point)
        with db.session(settings) as conn:
            db.audit(conn, actor, "storage.mount", stable_id, "error", str(error.get("message", ""))[:300])
        raise StorageError(error.get("code", "mount_failed"), error.get("message", "Mount failed."), 409)
    if adopted_point and in_managed_root(adopted_point, settings):
        return _adopt_managed_mount(settings, volume, actor, point=adopted_point)

    _save_mount_path(settings, stable_id, target)
    # Verify the resulting state instead of trusting the exit code.
    time.sleep(0.4)
    fresh = find_volume(settings, stable_id, fresh=True)
    mounted = bool(fresh.mountpoint) and in_managed_root(fresh.mountpoint, settings)
    if not mounted:
        # The helper mounted it but this process cannot see the mount (a stale
        # service unit). Adopt the target honestly instead of failing.
        result_target = str((reply.get("result") or {}).get("target") or target)
        if result_target and in_managed_root(result_target, settings):
            return _adopt_managed_mount(settings, volume, actor, point=result_target)
    with db.session(settings) as conn:
        if mounted:
            conn.execute("UPDATE volumes SET last_mount = ? WHERE stable_id = ?",
                         (db.utcnow(), stable_id))
            db.audit(conn, actor, "storage.mount", stable_id, "ok", f"mounted at {fresh.mountpoint}")
            db.insert_notification(conn, "success", f"{fresh.display_name} mounted",
                                   f"Available at {fresh.mountpoint}", source="storage")
        else:
            db.audit(conn, actor, "storage.mount", stable_id, "error", "mount point not present after mount")
    if mounted:
        # Prove the drive is usable, not only mounted. On a filesystem without
        # an ownership mount option a successful mount can still be unwritable,
        # and saying so at mount time is the difference between "it works" and
        # "it says it works".
        fresh.access = probe_access(fresh, cache=False)
        if fresh.access.get("write") is False and not fresh.read_only:
            with db.session(settings) as conn:
                db.insert_notification(
                    conn,
                    "warning",
                    f"{fresh.display_name} is mounted but Aurora cannot write to it",
                    fresh.access.get("reason") or "",
                    source="storage",
                )
    if not mounted:
        raise StorageError(
            "mount_not_verified",
            f"The mount command reported success but {target} is not a mount point. "
            "Aurora's privileged helper must run in the host mount namespace; a helper "
            "that is sandboxed with ProtectSystem=, ProtectHome=, PrivateTmp=, "
            "ProtectKernelTunables= or ProtectControlGroups= keeps its mounts private to "
            "itself, so the drive is mounted and unreachable at the same time. Run "
            "`sudo /usr/lib/aurora/aurora-helper self-test` to confirm.",
            409,
        )
    return fresh.to_dict()


def _already_mounted_point(reply: dict) -> str:
    """The existing mount point an already_mounted reply or adoption names."""
    if not isinstance(reply, dict):
        return ""
    if reply.get("ok"):
        result = reply.get("result") or {}
        if isinstance(result, dict) and result.get("adopted") and result.get("target"):
            return str(result["target"])
        return ""
    error = reply.get("error") or {}
    if error.get("code") != "already_mounted":
        return ""
    match = ALREADY_MOUNTED_RE.search(str(error.get("message") or "").strip())
    if not match:
        return ""
    candidate = match.group(1).strip().rstrip(".")
    return candidate if candidate.startswith("/") else ""


def _forget_access(stable_id: str) -> None:
    for key in [key for key in _access_cache if key.startswith(f"{stable_id}|")]:
        _access_cache.pop(key, None)


def set_access(settings: Settings, stable_id: str, *, read_only: bool, actor: str) -> dict:
    """Choose read-only or read/write for a drive, remounting it if it is mounted.

    The policy alone is not enough: a mounted drive keeps the flags it was
    mounted with, so approving read/write while it is mounted read-only changed
    nothing and left the Vault refusing every write. Here the drive is
    unmounted (never forced) and mounted again with the new mode, so what the
    interface says and what the kernel does stay the same thing.
    """
    volume = find_volume(settings, stable_id, fresh=True)
    if volume.system:
        raise StorageError("protected_device", "The system device's mount options are not Aurora's to change.", 400)
    _ensure_policy(settings, volume)
    with db.session(settings) as conn:
        conn.execute(
            "UPDATE volumes SET read_only = ?, last_seen = ? WHERE stable_id = ?",
            (1 if read_only else 0, db.utcnow(), stable_id),
        )
        db.audit(conn, actor, "storage.access", stable_id, "ok", f"read_only={read_only}")

    fresh = find_volume(settings, stable_id, fresh=True)
    if not fresh.mountpoint:
        _forget_access(stable_id)
        return annotate_access([fresh])[0].to_dict()
    if not in_managed_root(fresh.mountpoint, settings):
        raise StorageError(
            "not_managed",
            "That drive is mounted by the system outside Aurora's mount root, so Aurora cannot change its access here.",
            409,
        )

    unmount(settings, stable_id, actor)
    deadline = time.monotonic() + 4
    while time.monotonic() < deadline:
        fresh = find_volume(settings, stable_id, fresh=True)
        if not fresh.mountpoint:
            break
        time.sleep(0.2)
    if fresh.mountpoint:
        raise StorageError(
            "busy",
            "The drive is still in use, so its access mode was not changed. Close anything "
            "reading it (a Vault upload counts) and try again.",
            409,
        )

    mounted = mount(settings, stable_id, actor)
    with db.session(settings) as conn:
        db.insert_notification(
            conn,
            "success",
            f"{mounted.get('display_name', volume.display_name)} is now "
            f"{'read-only' if read_only else 'read/write'}",
            f"Mounted again at {mounted.get('mountpoint') or settings.mount_root}.",
            source="storage",
        )
    _forget_access(stable_id)
    fresh = find_volume(settings, stable_id, fresh=True)
    fresh.access = probe_access(fresh, cache=False)
    return fresh.to_dict()


def grant_access(settings: Settings, stable_id: str, *, recursive: bool, actor: str) -> dict:
    """Give Aurora's service user ownership of a mounted drive, through the helper.

    Only meaningful for filesystems without an ownership mount option (ext4,
    xfs, btrfs, f2fs). The helper validates the target, fixes ownership and
    reports whether it had to stop early; the answer is then re-probed so the
    interface shows the result instead of the intention.
    """
    volume = find_volume(settings, stable_id, fresh=True)
    if volume.system:
        raise StorageError("protected_device", "The system device is not Aurora's to change.", 400)
    if not volume.mountpoint:
        raise StorageError("not_mounted", "Mount the drive first; Aurora repairs the access of a mounted drive.", 409)
    if not in_managed_root(volume.mountpoint, settings):
        raise StorageError("not_managed", "That drive is mounted outside Aurora's mount root.", 409)

    reply = _helper_call(
        settings,
        {
            "action": "storage.grant_access",
            "params": {"target": volume.mountpoint, "recursive": recursive},
        },
        timeout=120.0,
    )
    if not reply.get("ok"):
        error = reply.get("error") or {}
        message = error.get("message", "The privileged helper could not change ownership.")
        with db.session(settings) as conn:
            db.audit(conn, actor, "storage.grant_access", stable_id, "error", message[:300])
        raise StorageError(error.get("code", "grant_failed"), message, 409)

    repair = reply.get("result") or {}
    _forget_access(stable_id)
    fresh = find_volume(settings, stable_id, fresh=True)
    fresh.access = probe_access(fresh, cache=False)
    detail = (
        f"uid={repair.get('uid')} recursive={recursive} changed={repair.get('changed')} "
        f"skipped={repair.get('skipped')} truncated={repair.get('truncated')}"
    )
    with db.session(settings) as conn:
        db.audit(conn, actor, "storage.grant_access", stable_id, "ok", detail)
        db.insert_notification(
            conn,
            "success" if fresh.access.get("write") else "warning",
            f"Access repaired on {fresh.display_name}"
            if fresh.access.get("write")
            else f"Access is still limited on {fresh.display_name}",
            fresh.access.get("reason") or "Aurora can now read and write this drive.",
            source="storage",
        )
    return {"volume": fresh.to_dict(), "repair": repair, "access": fresh.access}


def unmount(settings: Settings, stable_id: str, actor: str) -> dict:
    available, reason = platform_info.probe_mount_support()
    if not available:
        raise StorageError("not_supported", reason or "Mounting is unavailable on this host.")
    volume = find_volume(settings, stable_id, fresh=True)
    if not volume.mountpoint:
        raise StorageError("not_mounted", "That volume is not mounted.", 409)
    if not in_managed_root(volume.mountpoint, settings):
        raise StorageError(
            "not_managed",
            "Aurora only unmounts volumes it mounted under its own mount root.",
            409,
        )
    reply = _helper_call(settings, {"action": "storage.unmount", "params": {"target": volume.mountpoint}})
    if not reply.get("ok"):
        error = reply.get("error") or {}
        message = error.get("message", "Unmount failed.")
        with db.session(settings) as conn:
            db.audit(conn, actor, "storage.unmount", stable_id, "error", message[:300])
        if error.get("code") == "busy":
            raise StorageError(
                "busy",
                "The volume is in use, so Aurora left it mounted. Close open files or jobs and try again.",
                409,
            )
        raise StorageError(error.get("code", "unmount_failed"), message, 409)
    _manual_unmounts.add(stable_id)
    time.sleep(0.3)
    _forget_access(stable_id)
    fresh = find_volume(settings, stable_id, fresh=True)
    with db.session(settings) as conn:
        db.audit(conn, actor, "storage.unmount", stable_id, "ok")
        db.insert_notification(conn, "info", f"{fresh.display_name} unmounted",
                               "It is now safe to disconnect.", source="storage")
    return fresh.to_dict()


def eject(settings: Settings, stable_id: str, actor: str) -> dict:
    available, reason = platform_info.probe_mount_support()
    if not available:
        raise StorageError("not_supported", reason or "Eject is unavailable on this host.")
    volume = find_volume(settings, stable_id, fresh=True)
    if not volume.removable:
        raise StorageError("not_removable", "This device is not reported as removable.", 409)
    if volume.mountpoint:
        raise StorageError("still_mounted", "Unmount the volume before ejecting it.", 409)
    reply = _helper_call(settings, {"action": "storage.eject", "params": {"device": volume.device}})
    if not reply.get("ok"):
        error = reply.get("error") or {}
        with db.session(settings) as conn:
            db.audit(conn, actor, "storage.eject", stable_id, "error", str(error.get("message"))[:300])
        raise StorageError(error.get("code", "eject_failed"), error.get("message", "Eject failed."), 409)
    _manual_unmounts.add(stable_id)
    with db.session(settings) as conn:
        db.audit(conn, actor, "storage.eject", stable_id, "ok")
    return {"ok": True}


def summary(settings: Settings, *, fresh: bool = False) -> dict:
    volumes = discover_with_access(settings, fresh=fresh)
    mounted = [v for v in volumes if v.mountpoint and not v.system]
    managed = [v for v in mounted if in_managed_root(v.mountpoint or "", settings)]
    total = sum(v.size for v in volumes if not v.system and v.size)
    used = sum(v.used or 0 for v in volumes if not v.system)
    chosen = library_drive_id(settings)
    items = []
    for v in volumes:
        item = v.to_dict()
        # 1.0.8: the drive the owner connected to the Aurora Library, by stable
        # identity, so the card can show it and Vault and Chronicle use it first.
        item["is_library"] = bool(chosen and v.stable_id == chosen)
        # 1.0.10: health is cached and read-only; unsupported bridges say so.
        if not v.system and not v.demo:
            item["health"] = drive_health(settings, v)
        items.append(item)
    return {
        # Kept in the payload for the interface, which labels the list rather
        # than choosing it: plug-in mass storage is the only rule there is.
        "scope": "media",
        "count": len(volumes),
        "approved": sum(1 for v in volumes if v.approved),
        # 1.0.7: a drive the system mounted counts as mounted too. Aurora uses
        # it where it is, so the page and the Vault agree on what is available.
        "mounted": len(mounted),
        "mounted_external": len(mounted) - len(managed),
        "read_only": sum(1 for v in mounted if v.access.get("write") is False),
        "capacity": total,
        "used": used,
        "free": max(0, total - used) if total else None,
        "mount_root": str(settings.mount_root),
        "mount_supported": platform_info.probe_mount_support()[0],
        "mount_reason": platform_info.probe_mount_support()[1],
        "demo_mode": settings.demo_mode,
        "library_drive": chosen,
        "settings": storage_settings(settings),
        "support": filesystem_support(),
        "expected_drive": expected_external_drive(settings),
        "discovery": excluded_report(),
        "volumes": items,
    }


def mount_candidates(settings: Settings) -> list[dict]:
    """Volumes Aurora could mount automatically (explicitly approved only)."""
    return [
        v.to_dict()
        for v in discover(settings)
        if v.approved and v.auto_mount and not v.mountpoint and not v.system and v.stable_id
    ]


# ---------------------------------------------------------------------------
# Storage Manager 1.0.10: saved preferences, events, config backup, health
# ---------------------------------------------------------------------------

SETTING_AUTOMOUNT = "storage.automount_enabled"
SETTING_AUTO_REPAIR = "storage.auto_repair_enabled"
SETTING_ALLOW_LOCAL = "storage.allow_local_writes"


def storage_settings(settings: Settings) -> dict:
    """Owner choices for the automatic storage behaviour, with safe defaults."""
    defaults = {
        "automount_enabled": True,
        "auto_repair_enabled": True,
        "allow_local_writes": False,
    }
    try:
        with db.session(settings) as conn:
            return {
                "automount_enabled": bool(db.get_setting(conn, SETTING_AUTOMOUNT, True)),
                "auto_repair_enabled": bool(db.get_setting(conn, SETTING_AUTO_REPAIR, True)),
                "allow_local_writes": bool(db.get_setting(conn, SETTING_ALLOW_LOCAL, False)),
            }
    except Exception:
        return defaults


def _save_mount_path(settings: Settings, stable_id: str, target: Path) -> None:
    if not STABLE_ID_RE.match(stable_id or ""):
        return
    try:
        with db.session(settings) as conn:
            conn.execute(
                "UPDATE volumes SET mount_path = ? WHERE stable_id = ?",
                (str(target), stable_id),
            )
    except Exception:
        pass


def list_config_backups(settings: Settings) -> list[dict]:
    folder = settings.data_dir / "backups" / "storage-config"
    if not folder.is_dir():
        return []
    items = []
    for path in sorted(folder.glob("storage-config-*.json"), reverse=True)[:20]:
        try:
            stat = path.stat()
        except OSError:
            continue
        items.append({"name": path.name, "path": str(path), "size": stat.st_size,
                      "modified": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(stat.st_mtime))})
    return items


def backup_storage_config(settings: Settings, actor: str = "system", reason: str = "") -> dict:
    """Save the current drive configuration before Aurora changes it.

    Keeps one small JSON file (volume rows, storage settings, and a copy of
    /etc/fstab when it is readable) under backups/storage-config. No drive is
    touched and no existing backup is replaced.
    """
    folder = settings.data_dir / "backups" / "storage-config"
    folder.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S") + f"-{int(time.time() * 1000) % 1000:03d}"
    payload: dict = {"ts": db.utcnow(), "actor": actor, "reason": reason[:200]}
    try:
        with db.session(settings) as conn:
            payload["volumes"] = [dict(row) for row in conn.execute("SELECT * FROM volumes ORDER BY stable_id")]
            payload["settings"] = {
                key: db.get_setting(conn, key)
                for key in (
                    SETTING_AUTOMOUNT, SETTING_AUTO_REPAIR, SETTING_ALLOW_LOCAL,
                    LIBRARY_DRIVE_SETTING, "storage.preferred_drives", "storage.auto_mount_approved",
                )
            }
    except Exception as exc:
        payload["volumes"] = []
        payload["error"] = str(exc)[:200]
    try:
        payload["fstab"] = Path("/etc/fstab").read_text(encoding="utf-8", errors="replace")[:20000]
    except OSError:
        payload["fstab"] = ""
    path = folder / f"storage-config-{stamp}.json"
    path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    # Keep the folder small: only the twenty newest snapshots stay.
    for old in sorted(folder.glob("storage-config-*.json"), reverse=True)[20:]:
        try:
            old.unlink()
        except OSError:
            pass
    return {"path": str(path), "name": path.name, "ts": payload["ts"], "reason": reason,
            "volumes": len(payload.get("volumes") or [])}


def log_event(
    settings: Settings,
    kind: str,
    message: str,
    *,
    severity: str = "info",
    stable_id: str = "",
    detail: str = "",
    notify: bool = False,
) -> int | None:
    """Append one row to the storage event log, and optionally notify."""
    level = {"success": "success", "warning": "warning", "error": "error"}.get(severity, "info")
    try:
        with db.session(settings) as conn:
            cur = conn.execute(
                "INSERT INTO storage_events(ts, stable_id, kind, severity, message, detail) "
                "VALUES (?,?,?,?,?,?)",
                (db.utcnow(), stable_id or "", kind, severity, message[:300], detail[:1000]),
            )
            event_id = int(cur.lastrowid) if cur.lastrowid else None
            if notify:
                db.insert_notification(conn, level, message[:120], detail[:500] or message, source="storage")
            return event_id
    except Exception:
        return None


def list_events(settings: Settings, limit: int = 50) -> list[dict]:
    limit = max(1, min(int(limit or 50), 200))
    try:
        with db.session(settings) as conn:
            rows = conn.execute(
                "SELECT id, ts, stable_id, kind, severity, message, detail "
                "FROM storage_events ORDER BY ts DESC, id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(row) for row in rows]
    except Exception:
        return []


def set_storage_settings(settings: Settings, changes: dict, actor: str) -> dict:
    """Save storage behaviour choices, backing up the old configuration first."""
    keys = {
        "automount_enabled": SETTING_AUTOMOUNT,
        "auto_repair_enabled": SETTING_AUTO_REPAIR,
        "allow_local_writes": SETTING_ALLOW_LOCAL,
    }
    clean: dict[str, bool] = {}
    for name, value in (changes or {}).items():
        if name not in keys:
            raise StorageError("invalid_setting", f"Unknown storage setting '{name}'.", 400)
        if not isinstance(value, bool):
            raise StorageError("invalid_setting", f"'{name}' must be true or false.", 400)
        clean[name] = value
    if not clean:
        return storage_settings(settings)
    before = storage_settings(settings)
    if any(before.get(name) != value for name, value in clean.items()):
        backup_storage_config(settings, actor, reason="storage settings " + ", ".join(sorted(clean)))
    with db.session(settings) as conn:
        for name, value in clean.items():
            db.set_setting(conn, keys[name], value, actor=actor)
        db.audit(conn, actor, "storage.settings", detail=json.dumps(clean, sort_keys=True))
    detail = ", ".join(f"{name}={value}" for name, value in sorted(clean.items()))
    log_event(settings, "settings", "Storage settings changed", stable_id="", detail=detail)
    return storage_settings(settings)


def set_auto_mount(settings: Settings, stable_id: str, *, auto_mount: bool, actor: str) -> dict:
    """Save one drive's auto-mount choice, keyed by its stable identity."""
    if not STABLE_ID_RE.match(stable_id or ""):
        raise StorageError("invalid_identity", "Malformed volume identifier.", 400)
    volume = find_volume(settings, stable_id, fresh=True)
    if volume.system:
        raise StorageError("protected_device", "The system device cannot be auto-mounted.", 400)
    backup_storage_config(settings, actor, reason=f"auto-mount {stable_id}={auto_mount}")
    stamp = db.utcnow()
    with db.session(settings) as conn:
        conn.execute(
            "INSERT INTO volumes(stable_id, label, role, approved, auto_mount, read_only, "
            "auto_mount_choice, first_seen, last_seen) VALUES (?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(stable_id) DO UPDATE SET approved=1, auto_mount=excluded.auto_mount, "
            "auto_mount_choice=excluded.auto_mount_choice, last_seen=excluded.last_seen",
            (
                stable_id, volume.label_override, volume.role or "general", 1,
                1 if auto_mount else 0, 1 if volume.read_only else 0,
                1 if auto_mount else 0, stamp, stamp,
            ),
        )
        db.audit(conn, actor, "storage.auto_mount", stable_id, detail=f"auto_mount={auto_mount}")
    if not auto_mount:
        _manual_unmounts.add(stable_id)
    else:
        _manual_unmounts.discard(stable_id)
    log_event(settings, "auto_mount", f"Auto-mount is {'on' if auto_mount else 'off'} for {volume.display_name}",
              stable_id=stable_id, detail=f"actor={actor}")
    fresh = find_volume(settings, stable_id, fresh=True)
    return fresh.to_dict()


def expected_external_drive(settings: Settings) -> dict:
    """The external drive Aurora expects for the Vault, and why it matters.

    The chosen Aurora Library drive comes first; otherwise the drive mounted
    most recently is the one that was in use. When either is missing, writes
    must not silently land on the system disk.
    """
    chosen = library_drive_id(settings)
    try:
        with db.session(settings) as conn:
            if chosen:
                row = conn.execute("SELECT label, mount_path FROM volumes WHERE stable_id = ?", (chosen,)).fetchone()
                label = (row["label"] if row and row["label"] else "") or chosen
                return {"expected": True, "stable_id": chosen, "label": label, "reason": "library_drive"}
            row = conn.execute(
                "SELECT stable_id, label FROM volumes WHERE last_mount IS NOT NULL AND last_mount <> '' "
                "ORDER BY last_mount DESC LIMIT 1"
            ).fetchone()
            if row is not None:
                return {"expected": True, "stable_id": row["stable_id"],
                        "label": row["label"] or row["stable_id"], "reason": "last_mounted"}
    except Exception:
        pass
    return {"expected": False, "stable_id": "", "label": "", "reason": ""}


def verify_mounted(settings: Settings, path: str) -> tuple[bool, str]:
    """Whether the kernel mount table really has a mount at this path."""
    if not path:
        return False, "No mount point was given."
    if not sys.platform.startswith("linux"):
        return True, ""
    target = os.path.realpath(path)
    for entry in _kernel_mounts():
        if entry.get("mountpoint") and os.path.realpath(entry["mountpoint"]) == target:
            return True, entry.get("source") or ""
    return False, f"{path} is not a mount point in the kernel mount table."


def _kernel_filesystems() -> set[str]:
    try:
        text = Path("/proc/filesystems").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return set()
    return {line.split()[-1] for line in text.splitlines() if line.strip()}


def filesystem_support() -> list[dict]:
    """Support for the four filesystem families the Storage Manager documents."""
    kernel = _kernel_filesystems()
    ntfs3 = "ntfs3" in kernel
    ntfs3g = bool(
        shutil.which("mount.ntfs-3g")
        or Path("/sbin/mount.ntfs-3g").exists()
        or Path("/usr/sbin/mount.ntfs-3g").exists()
    )
    exfat_kernel = "exfat" in kernel
    exfat_fuse = bool(shutil.which("mount.exfat-fuse") or Path("/sbin/mount.exfat-fuse").exists())
    rows = [
        {
            "name": "ext4", "fstype": "ext4", "available": "ext4" in kernel,
            "driver": "ext4 kernel driver" if "ext4" in kernel else "",
            "note": "" if "ext4" in kernel else "The kernel ext4 driver is not listed in /proc/filesystems.",
        },
        {
            "name": "FAT32", "fstype": "vfat", "available": "vfat" in kernel,
            "driver": "vfat kernel driver" if "vfat" in kernel else "",
            "note": "" if "vfat" in kernel else "The kernel vfat driver is not listed in /proc/filesystems.",
        },
        {
            "name": "exFAT", "fstype": "exfat", "available": exfat_kernel or exfat_fuse,
            "driver": "exfat kernel driver" if exfat_kernel else ("exfat-fuse" if exfat_fuse else ""),
            "note": "" if (exfat_kernel or exfat_fuse)
                    else "Install exfatprogs (or a kernel with exFAT support) to mount exFAT drives.",
        },
        {
            "name": "NTFS", "fstype": "ntfs", "available": ntfs3 or ntfs3g,
            "driver": "ntfs3 kernel driver" if ntfs3 else ("ntfs-3g" if ntfs3g else ""),
            "note": "" if (ntfs3 or ntfs3g)
                    else "Install ntfs-3g or use a kernel with the ntfs3 driver to mount NTFS drives.",
        },
    ]
    return rows


_HEALTH_TTL = 600.0
_health_cache: dict[str, tuple[float, dict]] = {}


def drive_health(settings: Settings, volume: Volume, *, cache: bool = True) -> dict:
    """Read-only drive health. Returns an honest 'not supported' answer too.

    SMART is not available on every USB bridge; when smartctl cannot read the
    drive the result says so with the reason instead of inventing a status.
    """
    unavailable = {
        "supported": False, "passed": None, "source": "none",
        "summary": "Drive health is not available on this host.",
        "temperature_c": None, "power_on_hours": None, "faults": [], "checked": False,
    }
    if volume.demo or volume.system or not volume.stable_id:
        return unavailable
    if not settings.is_linux or not platform_info.helper_available():
        return {**unavailable, "summary": "The privileged helper is not available, so health cannot be read."}
    key = volume.stable_id
    cached = _health_cache.get(key)
    if cache and cached and time.time() - cached[0] < _HEALTH_TTL:
        return copy.deepcopy(cached[1])
    reply = _helper_call(
        settings,
        {"action": "storage.health", "params": {"device": volume.device}},
        timeout=25.0,
    )
    if not reply.get("ok"):
        error = reply.get("error") or {}
        result = {
            **unavailable, "checked": True, "source": "smartctl",
            "summary": error.get("message") or "Drive health could not be read.",
            "reason": error.get("message") or "",
        }
    else:
        raw = reply.get("result") or {}
        result = {
            "supported": bool(raw.get("supported")),
            "passed": raw.get("passed"),
            "source": "smartctl",
            "summary": raw.get("summary") or raw.get("reason") or "SMART status is not available for this drive.",
            "reason": raw.get("reason") or "",
            "temperature_c": raw.get("temperature_c"),
            "power_on_hours": raw.get("power_on_hours"),
            "faults": raw.get("faults") or [],
            "device": raw.get("device") or volume.device,
            "checked": True,
            "checked_at": db.utcnow(),
        }
    _health_cache[key] = (time.time(), copy.deepcopy(result))
    return result


# ---------------------------------------------------------------------------
# Auto-mount (opt-in twice: a global setting and a per-device policy)
# ---------------------------------------------------------------------------

def _auto_approve_for_vault(settings: Settings, volume: Volume, actor: str = "system") -> None:
    """Record a plug-in drive as approved read/write so it can be the Vault.

    The owner asked for a detected drive to be usable without extra steps, so
    no approval click is needed for plug-in media. The record is still written
    because the helper re-reads it before mounting, and because the Storage
    page should show the same truth the kernel is about to act on.
    """
    stamp = db.utcnow()
    with db.session(settings) as conn:
        conn.execute(
            "INSERT INTO volumes(stable_id, label, role, approved, auto_mount, read_only, "
            "first_seen, last_seen) VALUES (?,?,?,?,?,?,?,?) "
            "ON CONFLICT(stable_id) DO UPDATE SET approved=1, "
            "auto_mount=CASE WHEN volumes.auto_mount_choice = 0 THEN 0 ELSE 1 END, "
            "last_seen=excluded.last_seen",
            (volume.stable_id, volume.label_override, "general", 1, 1, 0, stamp, stamp),
        )
        db.audit(conn, actor, "storage.auto_approve", volume.stable_id, "ok",
                 f"plug-in drive {volume.display_name}")
        db.insert_notification(
            conn,
            "info",
            f"{volume.display_name} is ready in the Vault",
            "Aurora mounts a plugged-in drive automatically so it can be used as the Vault.",
            source="storage",
        )


class AutoMounter:
    """Uses a detected plug-in drive as the Vault automatically.

    1.0.3: when a USB drive is plugged into the Pi, this watcher approves it as
    read/write, mounts it if needed, and repairs ownership so the service user
    can read and write files. Only plug-in media is touched; a system device or
    an internal disk is never mounted here. A failure is recorded and retried
    after a delay rather than in a tight loop. 1.0.8: a drive the computer
    desktop already mounted is left exactly where it is; the owner connects it
    to the Aurora Library with one tap in Storage.
    """

    def __init__(self, settings: Settings, interval: float = 8.0):
        self._settings = settings
        self._interval = interval
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._failed: dict[str, float] = {}
        self._granted: dict[str, float] = {}
        self._retry_after = 120.0
        self._grant_retry_after = 600.0

    def start(self) -> None:
        if os.name != "posix":
            return
        self._thread = threading.Thread(target=self._loop, name="aurora-automount", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None:
            thread.join(timeout=3)

    def _loop(self) -> None:
        # Give the API a moment to finish starting before the first scan.
        while not self._stop.wait(self._interval):
            try:
                self.run_once()
            except Exception:  # never let the watcher take the API down
                continue

    def run_once(self) -> list[dict]:
        settings = self._settings
        if not settings.is_linux or not platform_info.helper_available():
            return []
        prefs = storage_settings(settings)
        if not prefs["automount_enabled"]:
            return []
        try:
            volumes = discover(settings, fresh=True)
        except StorageError:
            return []
        # A drive that is gone (unplugged) forgets its manual unmount, so the
        # next time it is plugged in Aurora mounts it again.
        present = {volume.stable_id for volume in volumes if volume.stable_id}
        _manual_unmounts.intersection_update(present)
        results: list[dict] = []
        now = time.time()
        for volume in volumes:
            if volume.demo or not volume.stable_id or not is_plug_in(volume):
                continue
            if volume.fstype not in SUPPORTED_FILESYSTEMS:
                continue
            stable_id = volume.stable_id
            if stable_id in _manual_unmounts:
                # The owner pressed Unmount or Eject; leave the drive alone.
                continue
            if volume.auto_mount_choice is False:
                # The owner turned off auto-mount for this exact drive.
                continue
            if not volume.approved:
                _auto_approve_for_vault(settings, volume)
                volume.approved = True
                volume.read_only = False
            if now - self._failed.get(stable_id, 0.0) < self._retry_after:
                continue
            try:
                fresh = volume
                if not fresh.mountpoint:
                    mount(settings, stable_id, "system")
                    fresh = find_volume(settings, stable_id, fresh=True)
                    results.append({"stable_id": stable_id, "outcome": "mounted",
                                    "mountpoint": fresh.mountpoint})
                elif not _inside(Path(fresh.mountpoint), settings.mount_root):
                    # 1.0.8: a mount the computer desktop owns is left exactly
                    # where it is. Aurora never unmounts or takes it over on
                    # its own; the owner does that with one tap on “Use for
                    # Aurora Library” in Storage.
                    self._failed.pop(stable_id, None)
                    results.append({"stable_id": stable_id, "outcome": "external",
                                    "mountpoint": fresh.mountpoint})
                    continue
                # Under Aurora's own mount root: confirm the service user can write.
                if fresh.mountpoint and not fresh.read_only:
                    access = probe_access(fresh, cache=False)
                    if (
                        access.get("write") is False
                        and prefs["auto_repair_enabled"]
                        and now - self._granted.get(stable_id, 0.0) >= self._grant_retry_after
                    ):
                        self._granted[stable_id] = now
                        try:
                            repaired = grant_access(settings, stable_id, recursive=True, actor="system")
                            if (repaired.get("access") or {}).get("write"):
                                results.append({"stable_id": stable_id, "outcome": "access_repaired"})
                        except StorageError as exc:
                            results.append({"stable_id": stable_id, "outcome": "access_error",
                                            "detail": exc.message})
                self._failed.pop(stable_id, None)
            except StorageError as exc:
                self._failed[stable_id] = now
                results.append({"stable_id": stable_id, "outcome": "error", "detail": exc.message})
                with db.session(settings) as conn:
                    db.audit(conn, "system", "storage.auto_mount", stable_id, "error", exc.message[:300])
        return results


def _helper_call(settings: Settings, payload: dict, timeout: float = 20.0) -> dict:
    """Send one structured request to the privileged helper.

    The helper listens on a unix socket, checks the peer uid, validates the
    operation against a fixed allowlist and re-verifies device identity.
    There is no shell involved on either side.
    """
    from .helper_client import call

    return call(settings, payload, timeout=timeout)
