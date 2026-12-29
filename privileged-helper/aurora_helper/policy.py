"""Validation and allowlisted operations for the Aurora privileged helper.

This module is the only place in Aurora that may change kernel or package
state. Everything it accepts is checked against a fixed allowlist; there is no
command passthrough, no shell, and no caller-supplied option string.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import stat
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

PROTOCOL = 1
DEVICE_RE = re.compile(r"^/dev/[A-Za-z0-9._+:-]{1,120}$")
STABLE_ID_RE = re.compile(r"^(fs|part|disk):[A-Za-z0-9_.:+-]{1,180}$")
UNIT_RE = re.compile(r"^[a-z0-9@:_.-]{1,80}\.service$")
FSTYPES = {"ext2", "ext3", "ext4", "xfs", "btrfs", "vfat", "exfat", "ntfs", "ntfs3", "f2fs"}
SYSTEM_TARGETS = {"/", "/boot", "/boot/efi", "/usr", "/var", "/home", "/root", "/etc", "/dev", "/proc", "/sys"}
# Standard mount root from deploy/aurora-helper.service. A stale unit without
# AURORA_MOUNT_ROOT must still recognise a drive already mounted there.
STANDARD_MOUNT_ROOT = Path("/mnt/aurora/drives")

# Mount points under these roots belong to the desktop (udisks and friends).
# Aurora may release one so it can take the volume over, but it never mounts
# into them: every mount Aurora creates lands under its own mount root.
EXTERNAL_UNMOUNT_ROOTS = tuple(
    Path(part.strip())
    for part in (os.environ.get("AURORA_UNMOUNT_ROOTS") or "/media:/run/media:/mnt").split(":")
    if part.strip()
)

SERVICE_ALLOWLIST = {
    "ssh.service", "sshd.service", "smbd.service", "nmbd.service", "syncthing@aurora.service",
    "jellyfin.service", "cockpit.service", "avahi-daemon.service", "fail2ban.service",
    "smb.service", "nfs-server.service", "docker.service", "aurora-api.service",
    "postgresql.service", "mariadb.service", "redis-server.service",
    "transmission-daemon.service", "minidlna.service", "mpd.service", "cups.service",
    "nginx.service", "mosquitto.service", "wsdd.service",
    "prometheus-node-exporter.service", "vnstat.service", "clamav-daemon.service",
}
# Must stay in step with CATALOGUE in aurora_services/apps.py: the API only
# offers catalogue ids, and the helper only accepts these package names.
PACKAGE_ALLOWLIST = {
    "samba", "openssh-server", "syncthing", "jellyfin", "cockpit", "avahi-daemon",
    "rsync", "smartmontools", "fail2ban", "nfs-kernel-server", "cifs-utils", "exfatprogs",
    "podman", "docker.io", "postgresql", "mariadb-server", "redis-server",
    "transmission-daemon", "minidlna", "mpd", "cups", "nginx", "mosquitto", "wsdd",
    "wireguard-tools", "prometheus-node-exporter", "vnstat", "rclone", "borgbackup",
    "restic", "usbutils", "lm-sensors", "i2c-tools", "ntfs-3g", "hdparm", "clamav",
    "p7zip-full", "ffmpeg", "git",
}
AUDIT_PATH = Path("/var/log/aurora/helper-audit.log")


class HelperError(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message

    def as_dict(self) -> dict:
        return {"code": self.code, "message": self.message}


@dataclass
class Context:
    data_dir: Path
    mount_root: Path
    db_path: Path
    dry_run: bool = False


def audit(ctx: Context, action: str, outcome: str, detail: str, peer: str = "") -> None:
    record = {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "action": action,
        "outcome": outcome,
        "peer": peer,
        "detail": detail[:500],
    }
    try:
        AUDIT_PATH.parent.mkdir(parents=True, exist_ok=True)
        with AUDIT_PATH.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record) + "\n")
    except OSError:
        print(json.dumps(record), file=sys.stderr)


def _resolve_inside(path: Path, root: Path) -> Path:
    root_resolved = root.resolve()
    candidate = Path(path)
    if not candidate.is_absolute():
        raise HelperError("invalid_target", "Mount target must be an absolute path.")
    resolved = candidate.resolve(strict=False)
    if resolved != root_resolved and not resolved.is_relative_to(root_resolved):
        raise HelperError("invalid_target", "Mount target escapes the Aurora mount root.")
    return resolved


def _db_approved(ctx: Context, stable_id: str) -> bool:
    if not ctx.db_path.exists():
        return False
    uri = f"file:{ctx.db_path}?mode=ro&immutable=0"
    try:
        conn = sqlite3.connect(uri, uri=True, timeout=5)
    except sqlite3.Error:
        return False
    try:
        row = conn.execute(
            "SELECT approved FROM volumes WHERE stable_id = ?", (stable_id,)
        ).fetchone()
        return bool(row and row[0] == 1)
    except sqlite3.Error:
        return False
    finally:
        conn.close()


_ESCAPE_RE = re.compile(r"\\([0-7]{3})")


def _unescape(field: str) -> str:
    """Undo the octal escaping mountinfo uses for space, tab, newline, backslash."""
    return _ESCAPE_RE.sub(lambda match: chr(int(match.group(1), 8)), field)


def _parse_mountinfo_entries(text: str) -> list[dict]:
    """Parsed /proc/self/mountinfo rows, one dict per mount."""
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
                "mountpoint": _unescape(left[4]),
                "root": _unescape(left[3]),
                "devno": left[2],
                "fstype": right[0],
                "source": _unescape(right[1]),
                "read_only": "ro" in left[5].split(","),
            }
        )
    return entries


def _parse_mountinfo(text: str) -> list[tuple[str, str]]:
    """``(mount point, source device)`` for every line of /proc/self/mountinfo.

    A line reads ``id parent major:minor root mount-point options [optional
    fields] - fstype source super-options``. The optional-fields section has no
    fixed width, so the line is split around the `` - `` separator and the
    device is taken from after the filesystem type. Reading a fixed offset from
    the start returns the *root* field instead (usually "/"), which makes every
    device look unmounted.
    """
    return [(entry["mountpoint"], entry["source"]) for entry in _parse_mountinfo_entries(text)]


def _list_mount_entries() -> list[dict]:
    try:
        text = Path("/proc/self/mountinfo").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    return _parse_mountinfo_entries(text)


def _list_mounts() -> list[tuple[str, str]]:
    return [(entry["mountpoint"], entry["source"]) for entry in _list_mount_entries()]


def _mount_entry(target: str) -> dict:
    for entry in _list_mount_entries():
        if entry["mountpoint"] == target:
            return entry
    return {}


def _is_mounted(target: str) -> bool:
    return any(mp == target for mp, _ in _list_mounts())


def _is_under(path: str | Path, root: Path) -> bool:
    """True for a path strictly inside ``root`` (the root itself is not inside)."""
    try:
        resolved = Path(path).resolve(strict=False)
        root_resolved = root.resolve()
    except OSError:
        return False
    return resolved != root_resolved and resolved.is_relative_to(root_resolved)


def _block_devno(device: str) -> str:
    """``major:minor`` of a block device from sysfs, or '' when unavailable."""
    name = os.path.basename(device.rstrip("/"))
    if not name:
        return ""
    try:
        return (Path("/sys/class/block") / name / "dev").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _device_mountpoints(device: str) -> list[str]:
    want = os.path.realpath(device)
    want_base = os.path.basename(want)
    devno = _block_devno(device)
    mounts = _list_mounts()
    mount_points = {mount_point for mount_point, _source in mounts}
    devno_points: set[str] = set()
    if devno:
        for entry in _list_mount_entries():
            if entry.get("devno") == devno and entry.get("mountpoint") in mount_points:
                devno_points.add(entry["mountpoint"])
    points: list[str] = []
    for mount_point, source in mounts:
        if not mount_point or mount_point == "/":
            continue
        matched = mount_point in devno_points
        if not matched and source and source.startswith("/"):
            try:
                matched = os.path.realpath(source) == want
            except OSError:
                matched = False
            if not matched and os.path.basename(source.rstrip("/")) == want_base:
                matched = True
        if not matched and source and not source.startswith("/") and source.strip():
            # FUSE and helper mounts can name the source by label or device
            # name only, for example CHILLDRIVE or sda1.
            if source.strip() in {want_base, os.path.basename(device.rstrip("/"))}:
                matched = True
        if matched and mount_point not in points:
            points.append(mount_point)
    return points


def _device_mountpoint(device: str, prefer_root: Path | None = None) -> str | None:
    points = _device_mountpoints(device)
    if prefer_root is not None:
        for mount_point in points:
            if _is_under(mount_point, prefer_root):
                return mount_point
    return points[0] if points else None


def _is_system_device(device: str) -> bool:
    roots = {"/", "/boot", "/boot/efi", "/usr"}
    for mp, source in _list_mounts():
        if mp in roots and os.path.realpath(source) == os.path.realpath(device):
            return True
    return False


def _device_present(device: str) -> bool:
    return Path(device).exists()


def _namespace_id(pid: str) -> str:
    try:
        return os.readlink(f"/proc/{pid}/ns/mnt")
    except OSError:
        return ""


def mount_namespace_private() -> bool:
    """Whether the helper has a mount namespace of its own.

    A service with its own mount namespace (ProtectSystem=, ProtectHome=,
    PrivateTmp=, PrivateMounts=, ProtectKernelTunables=, ProtectControlGroups=,
    ProtectKernelModules=, BindPaths= ...) is attached to the host as a *slave*.
    Mounts made inside it never propagate back out, so `mount` exits 0 while
    the drive stays unreachable to the API, to the Vault and to the desktop.
    Comparing this process's namespace against PID 1 - the host's init, which
    owns the real namespace - catches that before anything is mounted.

    Reading /proc/1/ns/mnt is a ptrace-checked readlink: PID 1 is not dumpable,
    so it needs CAP_SYS_PTRACE, which aurora-helper.service keeps in its
    CapabilityBoundingSet for exactly this check. Without it the read fails and
    this returns False ("cannot be determined"), which is why the unit must
    never give the helper its own mount namespace in the first place.
    """
    own = _namespace_id("self")
    host = _namespace_id("1")
    return bool(own and host and own != host)


_NAMESPACE_HELP = (
    "Aurora's privileged helper is running in its own mount namespace, so a drive it "
    "mounts is visible only to itself. Remove ProtectSystem=, ProtectHome=, PrivateTmp=, "
    "PrivateMounts=, ProtectKernelTunables=, ProtectControlGroups=, BindPaths= and "
    "ReadOnlyPaths= from aurora-helper.service (or reinstall the unit from "
    "deploy/aurora-helper.service), then run 'systemctl daemon-reload' and "
    "'systemctl restart aurora-helper'."
)


def _blkid(device: str) -> dict:
    result = subprocess.run(
        ["blkid", "-o", "export", device],
        capture_output=True, text=True, shell=False, timeout=10, errors="replace",
    )
    data: dict[str, str] = {}
    if result.returncode != 0:
        return data
    for line in result.stdout.splitlines():
        if "=" in line:
            key, _, value = line.partition("=")
            data[key.strip()] = value.strip()
    return data


def _lsblk_field(target: str, column: str) -> str:
    if not target:
        return ""
    try:
        result = _run(["lsblk", "-dno", column, target], timeout=8)
    except (OSError, subprocess.SubprocessError):
        return ""
    lines = [line.strip() for line in (result.stdout or "").splitlines() if line.strip()]
    return lines[0] if lines else ""


def _disk_serial(device: str) -> str:
    """Serial of the disk behind a device, straight from lsblk.

    A partition often reports no serial of its own, so its parent disk is asked
    as well; the serial is what makes ``disk:<serial>`` a stable identity.
    """
    serial = _lsblk_field(device, "SERIAL")
    if serial:
        return serial
    parent = _lsblk_field(device, "PKNAME")
    return _lsblk_field(f"/dev/{parent}", "SERIAL") if parent else ""


def _stable_id_from_probe(probe: dict, device: str) -> tuple[str, str]:
    """The same identity scheme storage.py discovers: filesystem, partition, serial."""
    if probe.get("UUID"):
        return f"fs:{probe['UUID']}", probe.get("TYPE", "")
    if probe.get("PARTUUID"):
        return f"part:{probe['PARTUUID']}", probe.get("TYPE", "")
    # blkid reports a filesystem TYPE, never "disk", so a whole-disk identity
    # has to come from the device's serial rather than from what was probed.
    serial = (probe.get("SERIAL") or "").strip() or _disk_serial(device)
    if serial:
        return f"disk:{serial}", probe.get("TYPE", "")
    return "", probe.get("TYPE", "")


def _available_filesystems() -> set[str]:
    try:
        text = Path("/proc/filesystems").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return set()
    return {line.split()[-1] for line in text.splitlines() if line.strip()}


# Filesystems that take ownership from mount options instead of from metadata.
# For these, the uid/gid/umask options are applied to read-only mounts too: a
# drive mounted read-only without them belongs to root, so the unprivileged API
# cannot even open its files, which looks like "the drive is mounted and I
# cannot see anything".
OWNER_OVERRIDE_FILESYSTEMS = {"vfat", "exfat", "ntfs", "ntfs3", "ntfs-3g"}

# A repair walks the tree; this cap keeps one request from running for minutes
# on a full 1 TB drive. The reply says when it stopped, so the caller never
# believes a partial repair was complete.
GRANT_ENTRY_LIMIT = 50_000


def _mount_fstype(fstype: str) -> str:
    """Pick a driver the running kernel actually has for this filesystem.

    NTFS is the one that matters in practice: the in-kernel 'ntfs' driver is
    read-only and often compiled out, so a drive approved as ntfs would fail to
    mount with a message about an unknown filesystem. ntfs3 or ntfs-3g are used
    when present.
    """
    if fstype != "ntfs":
        return fstype
    available = _available_filesystems()
    if "ntfs3" in available:
        return "ntfs3"
    if not available:  # unreadable /proc: let mount decide rather than guess
        return fstype
    if "ntfs" in available and not shutil.which("mount.ntfs-3g"):
        return "ntfs"
    if shutil.which("mount.ntfs-3g") or Path("/sbin/mount.ntfs-3g").exists():
        return "ntfs-3g"
    return fstype


def _run(argv: list[str], timeout: int = 60) -> subprocess.CompletedProcess:
    return subprocess.run(argv, capture_output=True, text=True, shell=False, timeout=timeout)


def _owner_ids(ctx: Context) -> tuple[int, int]:
    try:
        stat = ctx.data_dir.stat()
        return stat.st_uid, stat.st_gid
    except OSError:
        return 0, 0


# ---------------------------------------------------------------------------
# Operations
# ---------------------------------------------------------------------------

def op_storage_mount(ctx: Context, params: dict, peer: str = "") -> dict:
    device = str(params.get("device") or "")
    stable_id = str(params.get("stable_id") or "")
    fstype = str(params.get("fstype") or "")
    target_raw = str(params.get("target") or "")
    read_only = bool(params.get("read_only"))

    if not DEVICE_RE.match(device):
        raise HelperError("invalid_device", "Device path is not an acceptable block device path.")
    if not STABLE_ID_RE.match(stable_id):
        raise HelperError("invalid_identity", "Stable identity is malformed.")
    if fstype not in FSTYPES:
        raise HelperError("unsupported_filesystem", "Filesystem is not supported by Aurora.")
    if not target_raw:
        raise HelperError("invalid_target", "Mount target is required.")
    target = _resolve_inside(Path(target_raw), ctx.mount_root)
    if str(target) in SYSTEM_TARGETS:
        raise HelperError("protected_target", "Refusing to mount over a system path.")
    if _is_system_device(device):
        raise HelperError("protected_device", "Refusing to mount the running system device.")
    # Checked before anything is mounted or inspected: inside a private namespace
    # the mount would succeed, the device would look already-mounted from here,
    # and the drive would be unreachable everywhere else.
    if mount_namespace_private():
        raise HelperError("private_mount_namespace", _NAMESPACE_HELP)
    if not _db_approved(ctx, stable_id):
        raise HelperError("not_approved", "The device is not approved in Aurora.")
    # Prefer a mount under Aurora's own root when the device is mounted in more
    # than one place: that mount is the one this request wanted. A mount
    # anywhere else is refused straight away, before anything else is checked.
    mounted_at = _device_mountpoint(device, prefer_root=ctx.mount_root)
    managed_mount = bool(
        mounted_at
        and (
            _is_under(mounted_at, ctx.mount_root)
            or _is_under(mounted_at, STANDARD_MOUNT_ROOT)
        )
    )
    if mounted_at and not managed_mount:
        raise HelperError("already_mounted", f"The device is already mounted at {mounted_at}.")

    # Re-read identity from the kernel; the caller's view may be stale.
    probe = _blkid(device)
    probe_id, probe_fstype = _stable_id_from_probe(probe, device)
    # lsblk and blkid can disagree on the letter case of a GPT PARTUUID, so the
    # comparison is case-insensitive: it is still an exact identity match.
    if probe_id.lower() != stable_id.lower():
        raise HelperError(
            "identity_changed",
            f"Device identity no longer matches the approved record (kernel reports '{probe_id or 'none'}').",
        )
    if probe_fstype and probe_fstype.lower() not in {fstype.lower(), "ntfs"}:
        raise HelperError("identity_changed", "Device filesystem changed since discovery.")
    if not _device_present(device):
        raise HelperError("device_missing", "The block device has disappeared.")

    if mounted_at:
        # Already mounted under Aurora's own mount root (or the standard
        # /mnt/aurora/drives path): this is the mount the request wanted, so
        # adopt it instead of refusing. Its identity and approval were just
        # re-checked above, so the mount is really this approved device.
        # Nothing is mounted again; the existing mount is checked for
        # readability and reported as success.
        existing = Path(mounted_at).resolve(strict=False)
        try:
            with os.scandir(existing) as entries:
                next(entries, None)
        except OSError as exc:
            raise HelperError(
                "adopt_failed",
                f"The device is mounted at {mounted_at}, but the helper cannot read it: "
                f"{exc.strerror or exc}.",
            ) from None
        entry = _mount_entry(str(existing))
        audit(ctx, "storage.mount", "ok", f"adopted existing mount {device} -> {existing}", peer)
        return {
            "mounted": True,
            "adopted": True,
            "alreadyMounted": True,
            "target": str(existing),
            "read_only": bool(entry.get("read_only")) if entry else read_only,
            "dry_run": ctx.dry_run,
        }

    if not target.exists():
        target.mkdir(parents=True, exist_ok=True)
        os.chmod(target, 0o750)
    if not target.is_dir():
        raise HelperError("invalid_target", "Mount target is not a directory.")
    try:
        if any(target.iterdir()):
            raise HelperError("target_not_empty", "Mount target contains data; refusing to mount over it.")
    except OSError as exc:
        raise HelperError("invalid_target", f"Cannot inspect mount target: {exc}") from exc

    driver = _mount_fstype(fstype)
    options = ["nosuid", "nodev", "ro" if read_only else "rw"]
    # Ownership comes from the mount, for reads as much as writes. A read-only
    # mount left root-owned is a mount nobody but root can read.
    if driver in OWNER_OVERRIDE_FILESYSTEMS:
        uid, gid = _owner_ids(ctx)
        options.extend([f"uid={uid}", f"gid={gid}", "umask=0027"])
    argv = ["mount", "-t", driver, "-o", ",".join(options), device, str(target)]
    if ctx.dry_run:
        audit(ctx, "storage.mount", "dry-run", " ".join(argv), peer)
        return {"mounted": False, "dry_run": True, "argv": argv}
    try:
        result = _run(argv, timeout=60)
    except subprocess.TimeoutExpired:
        raise HelperError("mount_timeout", "The mount command timed out.") from None
    if result.returncode != 0:
        raise HelperError("mount_failed", (result.stderr or result.stdout or "mount failed").strip()[:300])
    # `mount` exiting 0 proves the kernel accepted the call, not that anyone else
    # can see the result. A mount that is not in this process's own mountinfo
    # went into a namespace that is not the host's; undo it rather than leave a
    # stranded mount that makes the next attempt report "target contains data".
    if not _is_mounted(str(target)):
        _run(["umount", "--", str(target)], timeout=30)
        audit(ctx, "storage.mount", "error", "mount not visible after mount; undone", peer)
        raise HelperError("private_mount_namespace", _NAMESPACE_HELP)
    audit(ctx, "storage.mount", "ok", f"{device} -> {target} ro={read_only}", peer)
    return {"mounted": True, "target": str(target), "read_only": read_only}


def _unmount_target(ctx: Context, raw: str) -> Path:
    """A mount point Aurora may release: its own root, or a desktop media root.

    Strictly checked in both cases (never a root itself, never a system path,
    never a path outside the allowed roots) so the wider rule cannot be used to
    unmount something the host needs.
    """
    if not raw:
        raise HelperError("invalid_target", "Unmount target is required.")
    candidate = Path(raw)
    if not candidate.is_absolute():
        raise HelperError("invalid_target", "Unmount target must be an absolute path.")
    resolved = candidate.resolve(strict=False)
    if str(resolved) in SYSTEM_TARGETS:
        raise HelperError("protected_target", "Refusing to unmount a system path.")
    for root in (ctx.mount_root, *EXTERNAL_UNMOUNT_ROOTS):
        root_resolved = root.resolve()
        if resolved == root_resolved:
            raise HelperError("protected_target", "Refusing to unmount a shared root directory.")
        if resolved.is_relative_to(root_resolved):
            return resolved
    raise HelperError(
        "invalid_target",
        "Unmount target is outside the Aurora mount root and outside the media roots Aurora manages.",
    )


def op_storage_unmount(ctx: Context, params: dict, peer: str = "") -> dict:
    target = _unmount_target(ctx, str(params.get("target") or ""))
    if not _is_mounted(str(target)):
        raise HelperError("not_mounted", "That path is not a mount point.")
    if ctx.dry_run:
        audit(ctx, "storage.unmount", "dry-run", str(target), peer)
        return {"unmounted": False, "dry_run": True}
    try:
        result = _run(["umount", "--", str(target)], timeout=45)
    except subprocess.TimeoutExpired:
        raise HelperError("busy", "Unmount timed out; the volume is probably in use.") from None
    if result.returncode != 0:
        message = (result.stderr or result.stdout or "unmount failed").strip()
        if "busy" in message.lower() or result.returncode == 32:
            raise HelperError("busy", "The volume is in use; Aurora will not force-unmount it.")
        raise HelperError("unmount_failed", message[:300])
    audit(ctx, "storage.unmount", "ok", str(target), peer)
    return {"unmounted": True}


def op_storage_eject(ctx: Context, params: dict, peer: str = "") -> dict:
    device = str(params.get("device") or "")
    if not DEVICE_RE.match(device):
        raise HelperError("invalid_device", "Device path is not an acceptable block device path.")
    if _device_mountpoint(device):
        raise HelperError("still_mounted", "Unmount the device before ejecting.")
    parent = Path("/sys/class/block") / Path(device).name
    removable = False
    try:
        node = parent
        for _ in range(4):
            flag = node / "removable"
            if flag.exists():
                removable = flag.read_text().strip() == "1"
                break
            node = node.parent
    except OSError:
        removable = False
    if not removable:
        raise HelperError("not_removable", "The kernel does not report this device as removable.")
    if ctx.dry_run:
        return {"ejected": False, "dry_run": True}
    if shutil.which("udisksctl"):
        result = _run(["udisksctl", "power-off", "-b", device], timeout=45)
    elif shutil.which("eject"):
        result = _run(["eject", device], timeout=45)
    else:
        raise HelperError("not_supported", "No eject utility (udisksctl or eject) is installed.")
    if result.returncode != 0:
        raise HelperError("eject_failed", (result.stderr or result.stdout).strip()[:300])
    audit(ctx, "storage.eject", "ok", device, peer)
    return {"ejected": True}


def _grant_tree(root: Path, uid: int, gid: int, *, recursive: bool) -> tuple[int, int, bool]:
    """Give ``uid``/``gid`` ownership of a mounted drive, without following links.

    Ownership is what decides whether the unprivileged API can write: on ext4,
    xfs, btrfs and f2fs there is no mount option to override it, so a drive
    formatted on another machine arrives owned by whatever uid that machine
    used. Only the owner bits are ever added, so an existing permission scheme
    is preserved rather than replaced with a blanket mode.

    Returns ``(changed, skipped, truncated)``.
    """
    changed = 0
    skipped = 0
    seen = 0
    stack: list[Path] = [root]
    limit = GRANT_ENTRY_LIMIT if recursive else 1
    while stack:
        current = stack.pop()
        if seen >= limit:
            return changed, skipped, True
        seen += 1
        try:
            info = os.lstat(current)
        except OSError:
            skipped += 1
            continue
        if stat.S_ISLNK(info.st_mode):
            # Never chown or follow a link: it may point anywhere.
            continue
        is_dir = stat.S_ISDIR(info.st_mode)
        try:
            if info.st_uid != uid or info.st_gid != gid:
                os.chown(current, uid, gid, follow_symlinks=False)
                changed += 1
            mode = stat.S_IMODE(info.st_mode)
            wanted = mode | (0o700 if is_dir else 0o600)
            if wanted != mode:
                os.chmod(current, wanted, follow_symlinks=False)
        except OSError:
            skipped += 1
        if recursive and is_dir:
            try:
                with os.scandir(current) as entries:
                    for entry in entries:
                        try:
                            if entry.is_symlink():
                                continue
                        except OSError:
                            continue
                        stack.append(Path(entry.path))
            except OSError:
                skipped += 1
    return changed, skipped, False


def op_storage_grant_access(ctx: Context, params: dict, peer: str = "") -> dict:
    """Make a mounted drive readable and writable by Aurora's service user.

    Only an existing mount point inside Aurora's own mount root is accepted, and
    the owner is always the data directory's owner - never a uid the caller
    names, so this cannot be used to hand a drive to an arbitrary account.
    """
    target = _resolve_inside(Path(str(params.get("target") or "")), ctx.mount_root)
    recursive = bool(params.get("recursive"))
    if not _is_mounted(str(target)):
        raise HelperError("not_mounted", "That path is not a mount point, so there is nothing to repair.")
    if not target.is_dir():
        raise HelperError("invalid_target", "The mount point is not a directory.")
    uid, gid = _owner_ids(ctx)
    if uid == 0:
        raise HelperError(
            "unknown_service_user",
            "Aurora's data directory belongs to root, so the helper cannot tell which user "
            "needs access. Run deploy/install.sh, which fixes the ownership.",
        )
    if ctx.dry_run:
        return {"changed": 0, "skipped": 0, "truncated": False, "dry_run": True, "uid": uid, "gid": gid}
    changed, skipped, truncated = _grant_tree(target, uid, gid, recursive=recursive)
    audit(
        ctx, "storage.grant_access", "ok",
        f"{target} uid={uid} gid={gid} recursive={recursive} changed={changed} skipped={skipped}",
        peer,
    )
    return {
        "changed": changed,
        "skipped": skipped,
        "truncated": truncated,
        "recursive": recursive,
        "uid": uid,
        "gid": gid,
        "target": str(target),
    }


def _smart_faults(data: dict) -> list[str]:
    """Read-only summary of the SMART counters that usually mean a failing drive."""
    faults: list[str] = []
    table = (data.get("ata_smart_attributes") or {}).get("table") or []
    labels = {
        5: "Reallocated sectors", 187: "Reported uncorrectable", 197: "Pending sectors",
        198: "Offline uncorrectable", 199: "CRC errors",
    }
    if isinstance(table, list):
        for row in table:
            if not isinstance(row, dict):
                continue
            raw = (row.get("raw") or {}).get("value")
            label = labels.get(row.get("id"))
            if label and isinstance(raw, (int, float)) and raw > 0:
                faults.append(f"{label}: {int(raw)}")
    nvme = data.get("nvme_smart_health_information_log")
    if isinstance(nvme, dict):
        if nvme.get("media_errors"):
            faults.append(f"Media errors: {nvme['media_errors']}")
        if isinstance(nvme.get("percentage_used"), (int, float)) and nvme["percentage_used"] >= 90:
            faults.append(f"Wear: {nvme['percentage_used']}% used")
    return faults


def op_storage_health(ctx: Context, params: dict, peer: str = "") -> dict:
    """Read-only SMART health check through smartctl, where the bridge allows it."""
    device = str(params.get("device") or "")
    if not DEVICE_RE.match(device):
        raise HelperError("invalid_device", "Device path is not an acceptable block device path.")
    if _is_system_device(device):
        raise HelperError("protected_device", "Refusing to probe the running system device.")
    smartctl = shutil.which("smartctl") or next(
        (path for path in ("/usr/sbin/smartctl", "/sbin/smartctl") if Path(path).exists()), ""
    )
    if not smartctl:
        return {
            "supported": False, "passed": None, "device": device,
            "summary": "Drive health needs smartmontools (smartctl), which is not installed.",
            "reason": "Install smartmontools to see SMART health where the USB bridge supports it.",
            "temperature_c": None, "power_on_hours": None, "faults": [],
        }
    if ctx.dry_run:
        return {"supported": True, "passed": None, "device": device, "dry_run": True,
                "summary": "Health check not run in dry-run mode.", "faults": []}
    try:
        result = _run([smartctl, "-H", "-j", "-A", device], timeout=20)
    except (OSError, subprocess.SubprocessError) as exc:
        return {"supported": False, "passed": None, "device": device,
                "summary": "Drive health could not be read.", "reason": str(exc)[:200], "faults": []}
    text = (result.stdout or "").strip()
    data: dict = {}
    if text.startswith("{"):
        try:
            parsed = json.loads(text)
            if isinstance(parsed, dict):
                data = parsed
        except json.JSONDecodeError:
            data = {}
    if not data:
        reason = (result.stderr or result.stdout or "smartctl could not read this drive.").strip()[:240]
        return {
            "supported": False, "passed": None, "device": device,
            "summary": "SMART health is not available for this drive.", "reason": reason, "faults": [],
        }
    status = data.get("smart_status")
    passed = status.get("passed") if isinstance(status, dict) else None
    nvme = data.get("nvme_smart_health_information_log")
    if passed is None and isinstance(nvme, dict):
        passed = nvme.get("critical_warning", 0) == 0
    temperature = data.get("temperature") if isinstance(data.get("temperature"), dict) else {}
    power = data.get("power_on_time") if isinstance(data.get("power_on_time"), dict) else {}
    faults = _smart_faults(data)
    if passed is True:
        summary = "SMART passed" + (" with warnings." if faults else ".")
    elif passed is False:
        summary = "SMART reports a failing drive. Back up its files and replace it."
    else:
        summary = "SMART is not supported by this USB bridge."
    audit(ctx, "storage.health", "ok", f"{device} passed={passed} faults={len(faults)}", peer)
    return {
        "supported": passed is not None or bool(faults),
        "passed": passed,
        "device": device,
        "summary": summary,
        "reason": "" if passed is not None else "The USB bridge did not return a SMART health status.",
        "temperature_c": temperature.get("current"),
        "power_on_hours": power.get("hours"),
        "faults": faults,
    }


def op_storage_kernel_logs(ctx: Context, params: dict, peer: str = "") -> dict:
    """Recent kernel lines about USB, block devices and filesystems (read-only)."""
    try:
        count = int(params.get("lines") or 80)
    except (TypeError, ValueError):
        count = 80
    count = max(10, min(count, 400))
    if ctx.dry_run:
        return {"lines": [], "source": "dry-run", "reason": "Dry run.", "total": 0}
    if shutil.which("journalctl"):
        argv = ["journalctl", "-k", "-n", str(count), "--no-pager", "-o", "short-iso"]
        source = "journalctl"
    elif shutil.which("dmesg"):
        argv = ["dmesg", "--time-format", "iso"]
        source = "dmesg"
    else:
        return {"lines": [], "source": "", "reason": "Neither journalctl nor dmesg is available.", "total": 0}
    try:
        result = _run(argv, timeout=12)
    except (OSError, subprocess.SubprocessError) as exc:
        return {"lines": [], "source": source, "reason": str(exc)[:200], "total": 0}
    if result.returncode != 0:
        reason = (result.stderr or result.stdout or "The kernel log is not readable.").strip()[:200]
        return {"lines": [], "source": source, "reason": reason, "total": 0}
    pattern = re.compile(
        r"(usb|mmc|sd[a-z]|ext4|vfat|exfat|ntfs|i/o error|read-only|remount|"
        r"over-current|under-voltage|voltage|reset|disconnect|failed|error)",
        re.I,
    )
    all_lines = [line for line in (result.stdout or "").splitlines() if line.strip()]
    selected = [line[:400] for line in all_lines if pattern.search(line)]
    audit(ctx, "storage.kernel_logs", "ok", f"{source}: {len(selected)} matching lines", peer)
    return {"lines": selected[-40:], "source": source, "total": len(all_lines), "reason": ""}


def op_service_action(ctx: Context, params: dict, peer: str = "") -> dict:
    unit = str(params.get("unit") or "")
    action = str(params.get("action") or "")
    if unit not in SERVICE_ALLOWLIST or not UNIT_RE.match(unit):
        raise HelperError("not_allowlisted", "That service is not in Aurora's allowlist.")
    if action not in {"start", "stop", "restart"}:
        raise HelperError("invalid_action", "Unsupported service action.")
    if ctx.dry_run:
        return {"dry_run": True, "unit": unit, "action": action}
    result = _run(["systemctl", action, unit], timeout=90)
    audit(ctx, f"service.{action}", "ok" if result.returncode == 0 else "error", unit, peer)
    if result.returncode != 0:
        raise HelperError("service_failed", (result.stderr or result.stdout).strip()[:300])
    return {"unit": unit, "action": action, "ok": True}


def op_app_package(ctx: Context, params: dict, peer: str = "") -> dict:
    package = str(params.get("package") or "")
    action = str(params.get("action") or "")
    if package not in PACKAGE_ALLOWLIST:
        raise HelperError("not_allowlisted", "That package is not in Aurora's catalogue allowlist.")
    if action not in {"install", "remove"}:
        raise HelperError("invalid_action", "Unsupported package action.")
    if not shutil.which("apt-get"):
        raise HelperError("not_supported", "apt-get is unavailable on this system.")
    if ctx.dry_run:
        return {"dry_run": True, "package": package, "action": action}
    env = dict(os.environ, DEBIAN_FRONTEND="noninteractive")
    argv = ["apt-get", "-y", "--no-install-recommends", action if action == "install" else "remove", package]
    if action == "install":
        _run(["apt-get", "update"], timeout=180)
    result = subprocess.run(argv, capture_output=True, text=True, shell=False, timeout=900, env=env)
    audit(ctx, f"package.{action}", "ok" if result.returncode == 0 else "error", package, peer)
    if result.returncode != 0:
        raise HelperError("package_failed", (result.stderr or result.stdout).strip()[-400:])
    return {"package": package, "action": action, "ok": True}


def op_helper_info(ctx: Context, params: dict, peer: str = "") -> dict:
    from . import __version__

    return {
        "version": __version__,
        "protocol": PROTOCOL,
        "mountNamespace": "private" if mount_namespace_private() else "host",
        "mountRoot": str(ctx.mount_root),
        # Update Centre reads this before it offers an update. A helper from
        # 1.0.13 and older cannot install helper/unit changes, so Update Centre
        # must not pretend a full update happened.
        "privilegedUpdate": True,
        "capabilities": ["update.apply", "update.rollback", "update.confirm"],
    }


def op_storage_mounts(ctx: Context, params: dict, peer: str = "") -> dict:
    """The helper's mount table, so the API can report a mount it cannot see."""
    return {"entries": _list_mount_entries()}


# -- privileged update installation -----------------------------------------
#
# Update Centre runs as the unprivileged aurora user. The app files are owned
# by that user, but the privileged helper, systemd units, deploy scripts,
# update commands and sudo rules are owned by root. This operation installs
# those root files from a release that the API downloaded, checked against the
# GitHub SHA-256 digest and unpacked under its own update work folder.
#
# Safety rules, enforced here as well as in the API:
#   * the staging folder must be inside <data_dir>/updates/work;
#   * every file must be a regular file, never a symbolic link;
#   * the release VERSION and the staged helper version must both match;
#   * the staged helper must pass its self-test and the shell scripts their
#     bash -n syntax check before anything is replaced;
#   * the old files are copied to a root-only backup first;
#   * any failure restores that backup before the error is returned.

UPDATE_VERSION_RE = re.compile(r"^\d+(?:\.\d+){1,3}$")
BACKUP_ID_RE = re.compile(r"^\d{8}-\d{6}-[0-9A-Za-z._-]{1,64}$")
MAX_UPDATE_FILES = 600
MAX_UPDATE_FILE_BYTES = 5 * 1024 * 1024
UPDATE_DEPLOY_REQUIRED = (
    "deploy/update.sh",
    "deploy/aurora-update.sh",
    "deploy/aurora-privileged-rollback.sh",
    "deploy/aurora-remote.sh",
    "deploy/aurora-remote-setup.sh",
    "deploy/aurora-api.service",
    "deploy/aurora-helper.service",
)
UPDATE_HELPER_REQUIRED = (
    "privileged-helper/aurora-helper",
    "privileged-helper/aurora_helper/__init__.py",
    "privileged-helper/aurora_helper/policy.py",
    "privileged-helper/aurora_helper/server.py",
)


def _priv_root() -> Path:
    return Path(os.environ.get("AURORA_PRIV_DIR", "/var/lib/aurora-privileged"))


def _destinations() -> dict:
    app_dir = Path(os.environ.get("AURORA_APP_DIR", "/opt/aurora"))
    systemctl_bin = os.environ.get("AURORA_SYSTEMCTL_BIN")
    if not systemctl_bin:
        found = shutil.which("systemctl") or "/usr/bin/systemctl"
        systemctl_bin = os.path.realpath(found) or found
    return {
        "app_dir": app_dir,
        "helper_dir": Path(os.environ.get("AURORA_HELPER_INSTALL_DIR", "/usr/lib/aurora")),
        "unit_dir": Path(os.environ.get("AURORA_UNIT_DIR", "/etc/systemd/system")),
        "deploy_dir": Path(os.environ.get("AURORA_DEPLOY_DIR", str(app_dir / "deploy"))),
        "local_bin_dir": Path(os.environ.get("AURORA_LOCAL_BIN_DIR", "/usr/local/bin")),
        "local_sbin_dir": Path(os.environ.get("AURORA_LOCAL_SBIN_DIR", "/usr/local/sbin")),
        "sudoers": Path(os.environ.get("AURORA_SUDOERS_FILE", "/etc/sudoers.d/aurora-update")),
        "avahi_dir": Path(os.environ.get("AURORA_AVAHI_DIR", "/etc/avahi/services")),
        "systemctl": os.environ.get("AURORA_HELPER_SYSTEMCTL", "systemctl"),
        "systemctl_bin": systemctl_bin,
        "service_user": os.environ.get("AURORA_SERVICE_USER", "aurora"),
    }


def _own_root(path: Path, mode: int | None = None) -> None:
    if mode is not None:
        os.chmod(path, mode)
    if os.geteuid() == 0:
        os.chown(path, 0, 0)


def _staged_file(root: Path, relative: str) -> Path:
    parts = Path(relative).parts
    if not parts or Path(relative).is_absolute() or any(part in ("", "..") for part in parts):
        raise HelperError("invalid_release", "The update contains an unsafe path.")
    current = root
    info: os.stat_result | None = None
    for index, part in enumerate(parts):
        current = current / part
        try:
            info = current.lstat()
        except OSError:
            raise HelperError("invalid_release", f"The update is missing {relative}.") from None
        if stat.S_ISLNK(info.st_mode):
            raise HelperError("invalid_release", f"The update contains a link where a file is expected: {relative}.")
        if index < len(parts) - 1 and not stat.S_ISDIR(info.st_mode):
            raise HelperError("invalid_release", f"The update path {relative} is not a normal file.")
    if info is None or not stat.S_ISREG(info.st_mode):
        raise HelperError("invalid_release", f"The update path {relative} is not a normal file.")
    if info.st_size > MAX_UPDATE_FILE_BYTES:
        raise HelperError("invalid_release", f"The update file {relative} is too large.")
    return current


def _staged_dir(root: Path, relative: str) -> Path:
    parts = Path(relative).parts
    if not parts or Path(relative).is_absolute() or any(part in ("", "..") for part in parts):
        raise HelperError("invalid_release", "The update contains an unsafe path.")
    current = root
    for part in parts:
        current = current / part
        try:
            info = current.lstat()
        except OSError:
            raise HelperError("invalid_release", f"The update is missing {relative}.") from None
        if stat.S_ISLNK(info.st_mode):
            raise HelperError("invalid_release", f"The update contains a link: {relative}.")
        if not stat.S_ISDIR(info.st_mode):
            raise HelperError("invalid_release", f"The update path {relative} is not a folder.")
    return current


def _staged_tree(root: Path, relative: str, allow) -> list[tuple[str, Path]]:
    base = _staged_dir(root, relative)
    items: list[tuple[str, Path]] = []

    def walk(directory: Path, prefix: str) -> None:
        try:
            entries = sorted(os.scandir(directory), key=lambda entry: entry.name)
        except OSError as exc:
            raise HelperError("invalid_release", f"The update folder {relative} could not be read: {exc}") from None
        for entry in entries:
            relpath = prefix + entry.name
            if entry.name == "__pycache__" or entry.name.endswith(".pyc"):
                continue
            if entry.is_symlink():
                raise HelperError("invalid_release", f"The update contains a link: {relative}/{relpath}.")
            if entry.is_dir(follow_symlinks=False):
                walk(Path(entry.path), relpath + "/")
            elif entry.is_file(follow_symlinks=False):
                if not allow(relpath, entry.name):
                    raise HelperError("invalid_release", f"The update contains an unexpected file: {relative}/{relpath}.")
                if entry.stat(follow_symlinks=False).st_size > MAX_UPDATE_FILE_BYTES:
                    raise HelperError("invalid_release", f"The update file {relative}/{relpath} is too large.")
                items.append((relpath, Path(entry.path)))
            else:
                raise HelperError("invalid_release", f"The update contains an unsupported entry: {relative}/{relpath}.")
            if len(items) > MAX_UPDATE_FILES:
                raise HelperError("invalid_release", "The update contains too many files.")

    walk(base, "")
    return items


def _selftest_staged_helper(ctx: Context, staging: Path) -> None:
    launcher = _staged_file(staging, "privileged-helper/aurora-helper")
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["AURORA_DATA_DIR"] = str(ctx.data_dir)
    env["AURORA_MOUNT_ROOT"] = str(ctx.mount_root)
    try:
        result = subprocess.run(
            [sys.executable, str(launcher), "self-test"],
            capture_output=True, text=True, timeout=30, env=env, shell=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise HelperError("helper_selftest_failed", f"The new helper could not be tested: {exc}. Nothing was changed.") from None
    if result.returncode != 0 or "allowlist loaded:" not in (result.stdout or ""):
        detail = ((result.stderr or result.stdout or "").strip())[-300:]
        raise HelperError("helper_selftest_failed", f"The new helper failed its self-test, so it was not installed. {detail}")


def _check_staged_scripts(staging: Path) -> None:
    bash = shutil.which("bash")
    if not bash:
        return
    for relative in (
        "deploy/update.sh",
        "deploy/aurora-update.sh",
        "deploy/aurora-privileged-rollback.sh",
        "deploy/aurora-remote-setup.sh",
    ):
        script = _staged_file(staging, relative)
        try:
            result = subprocess.run([bash, "-n", str(script)], capture_output=True, text=True, timeout=15)
        except (OSError, subprocess.SubprocessError) as exc:
            raise HelperError("invalid_release", f"The new {relative} could not be checked: {exc}. Nothing was changed.") from None
        if result.returncode != 0:
            detail = (result.stderr or result.stdout or "").strip()[:240]
            raise HelperError("invalid_release", f"The new {relative} has a syntax error. Nothing was changed. {detail}")


def _new_backup_id(backups: Path, version: str) -> str:
    base = time.strftime("%Y%m%d-%H%M%S", time.gmtime()) + "-" + re.sub(r"[^0-9A-Za-z._-]", "-", version)
    candidate = base
    number = 2
    while (backups / candidate).exists():
        candidate = f"{base}-{number}"
        number += 1
    return candidate


def _backup_targets(backup: Path, targets: list[dict]) -> None:
    files_dir = backup / "files"
    files_dir.mkdir(parents=True, exist_ok=True)
    manifest = {"created": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "targets": {}}
    for item in targets:
        key = str(item["key"])
        dest: Path = item["dest"]
        kind = str(item["kind"])
        existed = dest.exists() or dest.is_symlink()
        manifest["targets"][key] = {"path": str(dest), "kind": kind, "existed": existed}
        if not existed:
            continue
        saved = files_dir / key
        if kind == "dir":
            if dest.is_symlink() or not dest.is_dir():
                raise HelperError("update_failed", f"The install path {dest} is not a normal folder.")
            shutil.copytree(dest, saved, symlinks=True)
        else:
            if dest.is_symlink() or not dest.is_file():
                raise HelperError("update_failed", f"The install path {dest} is not a normal file.")
            saved.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(dest, saved, follow_symlinks=False)
    (backup / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")


def _pending_path() -> Path:
    return _priv_root() / "pending"


def _load_pending() -> dict | None:
    path = _pending_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not BACKUP_ID_RE.match(str(data.get("id") or "")):
        return None
    return data


def _clear_pending() -> None:
    try:
        _pending_path().unlink()
    except FileNotFoundError:
        pass


def _write_pending(backup_id: str, version: str, from_version: str) -> None:
    root = _priv_root()
    root.mkdir(parents=True, exist_ok=True)
    _own_root(root, 0o700)
    path = root / "pending"
    tmp = root / ".pending-new"
    payload = {
        "id": backup_id,
        "version": version,
        "from": from_version,
        "backup": str(root / "backups" / backup_id),
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    _own_root(tmp, 0o600)
    os.replace(tmp, path)


def _restore_backup(backup_id: str) -> dict:
    if not isinstance(backup_id, str) or not BACKUP_ID_RE.match(backup_id):
        raise HelperError("invalid_backup", "That backup name is not valid.")
    backups = (_priv_root() / "backups").resolve()
    backup = (backups / backup_id).resolve()
    if backup.parent != backups or not backup.is_dir():
        raise HelperError("backup_missing", f"Backup {backup_id} was not found.")
    try:
        manifest = json.loads((backup / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise HelperError("backup_incomplete", f"Backup {backup_id} has no readable manifest: {exc}") from None
    targets = manifest.get("targets")
    if not isinstance(targets, dict) or not targets:
        raise HelperError("backup_incomplete", f"Backup {backup_id} does not list any files.")
    restored: list[str] = []
    for key, item in targets.items():
        if not isinstance(item, dict):
            raise HelperError("backup_incomplete", f"Backup entry {key} is not valid.")
        dest = Path(str(item.get("path") or ""))
        if not dest.is_absolute():
            raise HelperError("backup_incomplete", f"Backup entry {key} has an unsafe path.")
        saved = backup / "files" / str(key)
        kind = item.get("kind")
        existed = bool(item.get("existed"))
        if existed:
            if kind == "dir":
                if not saved.is_dir() or saved.is_symlink():
                    raise HelperError("backup_incomplete", f"Backup {backup_id} is missing the folder for {key}.")
                if dest.exists() or dest.is_symlink():
                    if dest.is_dir() and not dest.is_symlink():
                        shutil.rmtree(dest)
                    else:
                        dest.unlink()
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copytree(saved, dest, symlinks=True)
            else:
                if not saved.is_file() or saved.is_symlink():
                    raise HelperError("backup_incomplete", f"Backup {backup_id} is missing the file for {key}.")
                if dest.exists() or dest.is_symlink():
                    if dest.is_dir() and not dest.is_symlink():
                        shutil.rmtree(dest)
                    else:
                        dest.unlink()
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(saved, dest, follow_symlinks=False)
        else:
            if dest.is_dir() and not dest.is_symlink():
                shutil.rmtree(dest)
            elif dest.exists() or dest.is_symlink():
                dest.unlink()
        restored.append(str(dest))
    pending = _load_pending()
    if pending and str(pending.get("id") or "") == backup_id:
        _clear_pending()
    return {"restored": restored}


def _install_tree(entries: list[tuple[str, Path]], dest: Path, mode_for) -> list[str]:
    if dest.exists() and (dest.is_symlink() or not dest.is_dir()):
        raise HelperError("update_failed", f"The install path {dest} is not a folder.")
    dest.mkdir(parents=True, exist_ok=True)
    for child in list(dest.iterdir()):
        if child.is_dir() and not child.is_symlink():
            shutil.rmtree(child)
        else:
            child.unlink()
    changed: list[str] = []
    for relative, source in entries:
        target = dest / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        os.chmod(target, mode_for(relative))
        if os.geteuid() == 0:
            os.chown(target, 0, 0)
        changed.append(str(target))
    for current, _dirs, _files in os.walk(dest):
        os.chmod(current, 0o755)
        if os.geteuid() == 0:
            os.chown(current, 0, 0)
    return changed


def _install_file(source: Path, dest: Path, mode: int) -> str:
    if dest.exists() and dest.is_dir() and not dest.is_symlink():
        raise HelperError("update_failed", f"The install path {dest} is a folder.")
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.parent / f".{dest.name}.aurora-new-{os.getpid()}"
    shutil.copyfile(source, tmp)
    os.chmod(tmp, mode)
    if os.geteuid() == 0:
        os.chown(tmp, 0, 0)
    os.replace(tmp, dest)
    return str(dest)


def _sudoers_text() -> str:
    dest = _destinations()
    user = str(dest["service_user"])
    if not re.match(r"^[a-z_][a-z0-9_-]{0,31}$", user):
        user = "aurora"
    systemctl_bin = str(dest["systemctl_bin"])
    rollback = str(dest["local_sbin_dir"] / "aurora-privileged-rollback")
    remote_bin = str(dest["local_sbin_dir"] / "aurora-remote")
    remote_setup_bin = str(dest["local_sbin_dir"] / "aurora-remote-setup")
    update_bin = str(dest["local_bin_dir"] / "aurora-update")
    for value in (systemctl_bin, rollback, remote_bin, remote_setup_bin, update_bin):
        if not value.startswith("/") or re.search(r"\s", value):
            raise HelperError("sudoers_invalid", f"An update command path is not safe for sudoers: {value}")
    lines = [
        "# Aurora update rules. Written by aurora-helper; do not edit by hand.",
        f"{user} ALL=(root) NOPASSWD: {systemctl_bin} --no-block restart aurora-api.service",
        f"{user} ALL=(root) NOPASSWD: {systemctl_bin} --no-block restart aurora-helper.service",
        f"{user} ALL=(root) NOPASSWD: {rollback}",
        f"{user} ALL=(root) NOPASSWD: {rollback} *",
        # The Remote Access page turns the Cloudflare tunnel on or off through
        # this fixed root-owned script. It takes no arguments and uses only
        # the URL and key saved in Aurora's data directory; no Cloudflare API
        # token is stored or accepted here.
        f"{user} ALL=(root) NOPASSWD: {remote_bin}",
        # The Terminal page's one-time remote access setup command. It takes
        # no arguments and reads the saved bridge address and key.
        f"{user} ALL=(root) NOPASSWD: {remote_setup_bin}",
        # The web terminal runs commands as aurora. This rule lets it run only
        # the root-owned aurora-update script (and its two read-only modes)
        # without a password. The script itself validates every argument.
        f"{user} ALL=(root) NOPASSWD: {update_bin}",
        f"{user} ALL=(root) NOPASSWD: {update_bin} --allow-downgrade",
        f"{user} ALL=(root) NOPASSWD: {update_bin} --check",
        f"{user} ALL=(root) NOPASSWD: {update_bin} --dry-run",
        "",
    ]
    return "\n".join(lines)


def _install_sudoers(dest: Path) -> str:
    content = _sudoers_text()
    if dest.exists() and dest.is_dir() and not dest.is_symlink():
        raise HelperError("update_failed", f"The sudoers path {dest} is a folder.")
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.parent / f".{dest.name}.aurora-new-{os.getpid()}"
    tmp.write_text(content, encoding="utf-8")
    _own_root(tmp, 0o440)
    visudo = os.environ.get("AURORA_HELPER_VISUDO")
    if visudo is None:
        visudo = shutil.which("visudo") or ""
    if visudo and visudo.lower() not in ("off", "0", "no", "false"):
        try:
            result = subprocess.run([visudo, "-cf", str(tmp)], capture_output=True, text=True, timeout=15)
        except (OSError, subprocess.SubprocessError) as exc:
            tmp.unlink(missing_ok=True)
            raise HelperError("sudoers_invalid", f"The new sudo rule could not be checked: {exc}") from None
        if result.returncode != 0:
            tmp.unlink(missing_ok=True)
            detail = (result.stderr or result.stdout or "").strip()[:240]
            raise HelperError("sudoers_invalid", f"visudo rejected the new sudo rule: {detail}")
    os.replace(tmp, dest)
    return str(dest)


def _reload_systemd() -> None:
    tool = str(_destinations()["systemctl"])
    try:
        result = subprocess.run([tool, "daemon-reload"], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as exc:
        raise HelperError("systemd_reload_failed", f"systemd could not reload its units: {exc}") from None
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()[:240]
        raise HelperError("systemd_reload_failed", f"systemd could not reload its units: {detail}")


def op_update_apply(ctx: Context, params: dict, peer: str = "") -> dict:
    raw_staging = str(params.get("staging") or "").strip()
    version = str(params.get("version") or "").strip()
    if not UPDATE_VERSION_RE.match(version):
        raise HelperError("invalid_release", "The update version is not a valid version number.")
    if not raw_staging or not Path(raw_staging).is_absolute():
        raise HelperError("invalid_target", "The update staging folder must be an absolute path.")
    work_root = (ctx.data_dir / "updates" / "work").resolve()
    try:
        staging = Path(raw_staging).resolve(strict=True)
    except OSError:
        raise HelperError("invalid_target", "The update staging folder does not exist.") from None
    if staging != work_root and not staging.is_relative_to(work_root):
        raise HelperError("invalid_target", "The update staging folder must be inside Aurora's own update work folder.")
    if not staging.is_dir() or staging.is_symlink():
        raise HelperError("invalid_target", "The update staging folder is not a normal folder.")

    for relative in UPDATE_HELPER_REQUIRED + UPDATE_DEPLOY_REQUIRED:
        _staged_file(staging, relative)
    version_file = _staged_file(staging, "VERSION").read_text(encoding="utf-8", errors="replace").strip()
    if version_file != version:
        raise HelperError("version_mismatch", f"The staged release says version {version_file}, but the update asked for {version}. Nothing was changed.")
    init_text = _staged_file(staging, "privileged-helper/aurora_helper/__init__.py").read_text(encoding="utf-8", errors="replace")
    match = re.search(r'^__version__\s*=\s*["\']([^"\']+)["\']', init_text, re.M)
    if not match or match.group(1).strip() != version:
        raise HelperError("version_mismatch", f"The helper in this update is version {match.group(1) if match else 'unknown'}, but the release is {version}. Nothing was changed.")

    helper_files = _staged_tree(staging, "privileged-helper", lambda _rel, name: name == "aurora-helper" or name.endswith(".py"))
    deploy_files = _staged_tree(staging, "deploy", lambda _rel, _name: True)
    _check_staged_scripts(staging)
    if ctx.dry_run:
        return {"dry_run": True, "version": version, "helper_files": len(helper_files), "deploy_files": len(deploy_files)}
    _selftest_staged_helper(ctx, staging)

    dest = _destinations()
    target_list: list[dict] = [
        {"key": "helper", "dest": dest["helper_dir"], "kind": "dir"},
        {"key": "deploy", "dest": dest["deploy_dir"], "kind": "dir"},
        {"key": "unit_api", "dest": dest["unit_dir"] / "aurora-api.service", "kind": "file"},
        {"key": "unit_helper", "dest": dest["unit_dir"] / "aurora-helper.service", "kind": "file"},
        {"key": "aurora_update", "dest": dest["local_bin_dir"] / "aurora-update", "kind": "file"},
        {"key": "rollback_bin", "dest": dest["local_sbin_dir"] / "aurora-privileged-rollback", "kind": "file"},
        {"key": "remote_bin", "dest": dest["local_sbin_dir"] / "aurora-remote", "kind": "file"},
        {"key": "remote_setup_bin", "dest": dest["local_sbin_dir"] / "aurora-remote-setup", "kind": "file"},
        {"key": "sudoers", "dest": dest["sudoers"], "kind": "file"},
    ]
    avahi_source: Path | None = None
    avahi_target = dest["avahi_dir"] / "aurora-chronicle.service"
    if dest["avahi_dir"].is_dir() and (staging / "deploy" / "avahi" / "aurora-chronicle.service").is_file():
        avahi_source = _staged_file(staging, "deploy/avahi/aurora-chronicle.service")
        target_list.append({"key": "avahi", "dest": avahi_target, "kind": "file"})

    from_version = ""
    try:
        from_version = (dest["app_dir"] / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        pass

    priv = _priv_root()
    backups = priv / "backups"
    backups.mkdir(parents=True, exist_ok=True)
    _own_root(priv, 0o700)
    _own_root(backups, 0o700)
    backup_id = _new_backup_id(backups, version)
    backup = backups / backup_id
    try:
        backup.mkdir(parents=True, exist_ok=False)
        _own_root(backup, 0o700)
        _backup_targets(backup, target_list)
    except Exception as exc:  # noqa: BLE001 - keep the old install untouched
        shutil.rmtree(backup, ignore_errors=True)
        raise HelperError("update_failed", f"Could not back up the current helper and unit files: {exc}. Nothing was changed.") from None

    _write_pending(backup_id, version, from_version)
    changed: list[str] = []
    try:
        changed.extend(_install_tree(helper_files, dest["helper_dir"], lambda rel: 0o755 if rel == "aurora-helper" else 0o644))
        changed.extend(_install_tree(deploy_files, dest["deploy_dir"], lambda rel: 0o755 if rel.endswith(".sh") else 0o644))
        changed.append(_install_file(_staged_file(staging, "deploy/aurora-api.service"), dest["unit_dir"] / "aurora-api.service", 0o644))
        changed.append(_install_file(_staged_file(staging, "deploy/aurora-helper.service"), dest["unit_dir"] / "aurora-helper.service", 0o644))
        changed.append(_install_file(_staged_file(staging, "deploy/aurora-update.sh"), dest["local_bin_dir"] / "aurora-update", 0o755))
        changed.append(_install_file(_staged_file(staging, "deploy/aurora-privileged-rollback.sh"), dest["local_sbin_dir"] / "aurora-privileged-rollback", 0o755))
        changed.append(_install_file(_staged_file(staging, "deploy/aurora-remote.sh"), dest["local_sbin_dir"] / "aurora-remote", 0o755))
        changed.append(_install_file(_staged_file(staging, "deploy/aurora-remote-setup.sh"), dest["local_sbin_dir"] / "aurora-remote-setup", 0o755))
        if avahi_source is not None:
            changed.append(_install_file(avahi_source, avahi_target, 0o644))
        changed.append(_install_sudoers(dest["sudoers"]))
        _reload_systemd()
    except Exception as exc:  # noqa: BLE001 - restore the previous helper and units
        try:
            _restore_backup(backup_id)
        except Exception as restore_exc:  # noqa: BLE001
            raise HelperError(
                "update_failed",
                f"Could not install the new helper and unit files: {exc}. "
                f"The automatic restore also failed: {restore_exc}. "
                f"Restore by hand: sudo /usr/local/sbin/aurora-privileged-rollback {backup_id}",
            ) from None
        raise HelperError(
            "update_failed",
            f"Could not install the new helper and unit files: {exc}. The previous files were restored.",
        ) from None

    audit(ctx, "update.apply", "ok", f"{from_version or '?'} -> {version}, backup {backup_id}", peer)
    return {
        "version": version,
        "from": from_version,
        "backup": backup_id,
        "changed": changed,
        "restart_required": True,
    }


def op_update_rollback(ctx: Context, params: dict, peer: str = "") -> dict:
    backup_id = str(params.get("backup") or "").strip()
    if not backup_id:
        pending = _load_pending() or {}
        backup_id = str(pending.get("id") or "")
    if not backup_id:
        return {"ok": True, "rolled_back": False, "detail": "There is no privileged update to roll back."}
    if not BACKUP_ID_RE.match(backup_id):
        raise HelperError("invalid_backup", "That backup name is not valid.")
    if ctx.dry_run:
        return {"dry_run": True, "rolled_back": True, "backup": backup_id}
    result = _restore_backup(backup_id)
    _reload_systemd()
    audit(ctx, "update.rollback", "ok", backup_id, peer)
    return {"ok": True, "rolled_back": True, "backup": backup_id, **result}


def op_update_confirm(ctx: Context, params: dict, peer: str = "") -> dict:
    backup_id = str(params.get("backup") or "").strip()
    pending = _load_pending()
    if not pending:
        return {"ok": True, "cleared": False}
    if backup_id and str(pending.get("id") or "") != backup_id:
        return {"ok": True, "cleared": False}
    if ctx.dry_run:
        return {"dry_run": True, "cleared": False}
    _clear_pending()
    audit(ctx, "update.confirm", "ok", backup_id or str(pending.get("id") or ""), peer)
    return {"ok": True, "cleared": True}


OPERATIONS = {
    "helper.info": op_helper_info,
    "storage.mounts": op_storage_mounts,
    "storage.mount": op_storage_mount,
    "storage.unmount": op_storage_unmount,
    "storage.eject": op_storage_eject,
    "storage.grant_access": op_storage_grant_access,
    "storage.health": op_storage_health,
    "storage.kernel_logs": op_storage_kernel_logs,
    "service.action": op_service_action,
    "package.change": op_app_package,
    "update.apply": op_update_apply,
    "update.rollback": op_update_rollback,
    "update.confirm": op_update_confirm,
}


def handle(ctx: Context, request: dict, peer: str = "") -> dict:
    if not isinstance(request, dict):
        raise HelperError("invalid_request", "Request must be a JSON object.")
    if int(request.get("protocol") or 0) != PROTOCOL:
        raise HelperError("protocol_mismatch", "Unsupported helper protocol version.")
    action = str(request.get("action") or "")
    handler = OPERATIONS.get(action)
    if handler is None:
        raise HelperError("not_allowlisted", "Unknown or disallowed operation.")
    params = request.get("params") or {}
    if not isinstance(params, dict):
        raise HelperError("invalid_request", "Params must be an object.")
    return handler(ctx, params, peer)
