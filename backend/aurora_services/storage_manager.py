"""Storage Manager service: periodic checks, disconnect events and diagnostics.

The web backend stays unprivileged. Mount, unmount and SMART checks go through
the allowlisted helper; everything here is read-only unless it calls the
existing storage actions. A small background thread detects drives appearing
and disappearing, watches fullness, and runs a light periodic check.
"""

from __future__ import annotations

import os
import re
import shutil
import stat
import threading
import time
from pathlib import Path

from aurora_api import db
from aurora_api.config import APP_VERSION, Settings

from . import proc, storage

LOW_SPACE_PERCENT = 90.0
DEFAULT_INTERVAL = 60.0
CHECK_EVERY = 300.0


def _disk_percent(volume: storage.Volume) -> float | None:
    if volume.used is None or not volume.size:
        return None
    return round(volume.used / volume.size * 100, 1)


def _check(checks: list[dict], check_id: str, label: str, status: str, message: str,
           recommendation: str = "") -> None:
    checks.append({
        "id": check_id, "label": label, "status": status, "message": message,
        "recommendation": recommendation,
    })


def _samba_note(settings: Settings) -> dict | None:
    """Report whether Samba is running and whether its shares use Aurora mounts."""
    if not settings.is_linux or not shutil.which("systemctl"):
        return None
    result = proc.run(["systemctl", "is-active", "smbd.service"], timeout=5)
    if not result.ok and (result.stdout or "").strip() not in {"active"}:
        # Not installed or not running is normal; no need to clutter the page.
        if (result.stdout or "").strip() not in {"inactive", "activating"}:
            return None
    active = (result.stdout or "").strip() == "active"
    if not active:
        return {"service": "smbd.service", "active": False,
                "shares_on_mount_root": [], "note": "Samba is not running."}
    shares: list[str] = []
    conf = Path("/etc/samba/smb.conf")
    try:
        text = conf.read_text(encoding="utf-8", errors="replace")
    except OSError:
        text = ""
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped.lower().startswith("path"):
            continue
        _, _, value = stripped.partition("=")
        share_path = value.strip()
        if share_path:
            try:
                if Path(share_path).resolve() == settings.mount_root.resolve() or \
                        settings.mount_root.resolve() in Path(share_path).resolve().parents:
                    shares.append(share_path)
            except OSError:
                continue
    return {
        "service": "smbd.service", "active": True, "shares_on_mount_root": sorted(set(shares)),
        "note": "Samba shares under the mount root stay readable while the drive is mounted; "
                "normal file ownership applies.",
    }


def run_check(settings: Settings, actor: str = "system", *, include_logs: bool = True) -> dict:
    """Run one lightweight, read-only storage check and return clear advice."""
    checks: list[dict] = []
    recommendations: list[str] = []

    # 1. Mount support and helper
    available, reason = storage.platform_info.probe_mount_support()
    if available:
        _check(checks, "helper", "Privileged storage helper", "ok",
               "The helper is installed and mount actions are enabled.")
    else:
        _check(checks, "helper", "Privileged storage helper", "error",
               reason or "The helper is not available.",
               "Run deploy/install.sh on the Pi, or check: systemctl status aurora-helper")
    helper_socket = Path(os.environ.get("AURORA_HELPER_SOCKET", "/run/aurora/helper.sock"))
    if settings.is_linux:
        if helper_socket.exists():
            _check(checks, "helper_socket", "Helper socket", "ok", f"{helper_socket} is present.")
        else:
            _check(checks, "helper_socket", "Helper socket", "warn",
                   f"{helper_socket} is missing.",
                   "Check: systemctl status aurora-helper")
        info = storage._helper_call(settings, {"action": "helper.info", "params": {}}, timeout=5.0)
        if isinstance(info, dict) and info.get("ok"):
            detail = info.get("result") or {}
            helper_version = str(detail.get("version") or "")
            namespace = str(detail.get("mountNamespace") or "unknown")
            if helper_version and APP_VERSION and helper_version != APP_VERSION:
                _check(checks, "helper_version", "Helper version", "warn",
                       f"The installed helper is {helper_version}, but Aurora is {APP_VERSION}.",
                       "Run: sudo bash deploy/update.sh   (installs the current helper and service units)")
            elif helper_version:
                _check(checks, "helper_version", "Helper version", "ok",
                       f"Helper {helper_version} matches Aurora {APP_VERSION}.")
            if namespace == "private":
                _check(checks, "helper_namespace", "Helper mount namespace", "error",
                       "The helper has a private mount namespace, so its mounts cannot be seen by Aurora.",
                       "Run: sudo bash deploy/update.sh   (installs deploy/aurora-helper.service)")
            elif namespace == "host":
                _check(checks, "helper_namespace", "Helper mount namespace", "ok",
                       "The helper shares the host mount namespace.")

    # 2. Mount root permissions
    mount_root = settings.mount_root
    try:
        info = mount_root.stat()
        owner = f"{info.st_uid}:{info.st_gid}"
        writable = os.access(mount_root, os.W_OK | os.X_OK)
        mode = oct(stat.S_IMODE(info.st_mode))[2:].rjust(4, "0")
        if not mount_root.is_dir():
            _check(checks, "mount_root", "Mount root", "error", f"{mount_root} is not a folder.",
                   "Create it as the service user: sudo install -d -o aurora -g aurora -m 0750 " + str(mount_root))
        elif not writable:
            _check(checks, "mount_root", "Mount root", "error",
                   f"{mount_root} is owner {owner} mode {mode}; Aurora's service user cannot write to it.",
                   "Run deploy/storage-repair.sh check on the Pi; fix ownership to aurora:aurora mode 0750.")
        else:
            _check(checks, "mount_root", "Mount root", "ok",
                   f"{mount_root} is a folder with mode {mode}, writable by Aurora's service user.")
    except OSError as exc:
        _check(checks, "mount_root", "Mount root", "error",
               f"{mount_root} cannot be inspected: {exc.strerror or exc}.",
               "Run: sudo install -d -o aurora -g aurora -m 0750 " + str(mount_root))

    # 3. Filesystem drivers
    support = storage.filesystem_support()
    for row in support:
        if row["available"]:
            _check(checks, f"fs_{row['fstype']}", f"{row['name']} filesystem", "ok",
                   f"Supported by {row['driver']}.")
        else:
            _check(checks, f"fs_{row['fstype']}", f"{row['name']} filesystem", "warn",
                   row["note"] or f"{row['name']} is not supported by this kernel.",
                   row["note"])

    # 4. Expected external drive
    expected = storage.expected_external_drive(settings)
    prefs = storage.storage_settings(settings)
    if expected.get("expected"):
        mounted = False
        try:
            mounted = any(
                v.stable_id == expected["stable_id"] and v.mountpoint
                for v in storage.discover(settings, fresh=True)
            )
        except storage.StorageError:
            mounted = False
        if mounted:
            _check(checks, "expected_drive", "External drive", "ok",
                   f"{expected['label']} is connected and mounted.")
        elif prefs.get("allow_local_writes"):
            _check(checks, "expected_drive", "External drive", "warn",
                   f"{expected['label']} is not mounted. Writes to system storage are allowed by a setting.",
                   "Reconnect the drive, then mount it in Storage.")
        else:
            _check(checks, "expected_drive", "External drive", "warn",
                   f"{expected['label']} is not mounted. Writes to the system disk are blocked.",
                   "Reconnect the drive. Aurora will mount it again automatically when auto-mount is on.")

    # 5. Each connected plug-in drive
    try:
        volumes = storage.discover(settings, fresh=True)
    except storage.StorageError as exc:
        volumes = []
        _check(checks, "discovery", "Drive discovery", "error", exc.message,
               "Check that lsblk is installed and the kernel reports block devices.")
    for volume in volumes:
        if volume.system or volume.demo or not storage.is_plug_in(volume):
            continue
        name = volume.display_name
        if not storage.is_plug_in(volume):
            continue
        if not volume.mountpoint:
            _check(checks, f"mount_{volume.stable_id}", f"{name} mount", "warn",
                   f"{name} is connected but not mounted.",
                   "Use Mount in Storage, or check the auto-mount setting for this drive.")
            continue
        if volume.host_only_mount:
            _check(checks, f"mount_{volume.stable_id}", f"{name} mount", "warn",
                   f"{name} is mounted at {volume.mountpoint}, but Aurora's service unit cannot see the mount. "
                   "Free space is unavailable until the service unit is updated.",
                   "Run: sudo bash deploy/update.sh   (installs the current aurora-api.service unit), then reload Storage.")
            continue
        percent = _disk_percent(volume)
        if volume.read_only:
            _check(checks, f"mount_{volume.stable_id}", f"{name} access", "warn",
                   f"{name} is mounted read-only at {volume.mountpoint}.",
                   "Switch it to read/write in Storage if you need to save files on it.")
        access = storage.probe_access(volume)
        if access.get("write") is False and not volume.read_only:
            _check(checks, f"access_{volume.stable_id}", f"{name} permissions", "warn",
                   access.get("reason") or f"Aurora cannot write to {name}.",
                   "Use for Aurora Library or Repair access in Storage; do not use chmod 777.")
        elif access.get("write") is True:
            _check(checks, f"access_{volume.stable_id}", f"{name} permissions", "ok",
                   f"Aurora can read and write {volume.mountpoint}.")
        if percent is not None and percent >= LOW_SPACE_PERCENT:
            _check(checks, f"space_{volume.stable_id}", f"{name} free space", "warn",
                   f"{name} is {percent:.0f}% full ({volume.free or 0} bytes free).",
                   "Free space or move files to another drive before it fills up.")

    # 6. Kernel log lines (read-only, through the helper when present)
    logs: dict = {"lines": [], "source": "", "reason": "Kernel logs were not requested."}
    if include_logs:
        if storage.platform_info.helper_available():
            reply = storage._helper_call(settings, {"action": "storage.kernel_logs", "params": {"lines": 120}}, timeout=15.0)
            if reply.get("ok"):
                logs = reply.get("result") or logs
            else:
                logs = {"lines": [], "source": "", "reason": (reply.get("error") or {}).get("message", "Kernel log is unavailable.")}
        else:
            logs = {"lines": [], "source": "", "reason": "The privileged helper is not available."}
        if logs.get("lines"):
            _check(checks, "kernel_log", "Kernel log", "warn",
                   f"{len(logs['lines'])} recent kernel lines mention USB, block or filesystem events.",
                   "Read them below. A failing I/O error or repeated disconnect usually means the drive, "
                   "cable or power supply needs attention.")
        elif logs.get("reason"):
            _check(checks, "kernel_log", "Kernel log", "info",
                   f"Kernel log not read: {logs['reason']}.",
                   "Run the Phase 1 command block on the Pi to read journalctl -k as root.")

    problems = [c for c in checks if c["status"] in {"warn", "error"}]
    recommendations = []
    for item in problems:
        if item["recommendation"] and item["recommendation"] not in recommendations:
            recommendations.append(item["recommendation"])
    report = {
        "ts": db.utcnow(),
        "ok": not any(c["status"] == "error" for c in checks),
        "checks": checks,
        "recommendations": recommendations,
        "kernel_logs": logs,
        "filesystem_support": support,
        "expected_drive": expected,
        "settings": prefs,
        "samba": _samba_note(settings),
        "volumes": [
            {
                "stable_id": v.stable_id, "name": v.display_name, "device": v.device,
                "fstype": v.fstype, "mountpoint": v.mountpoint, "read_only": v.read_only,
                "percent": _disk_percent(v), "state": v.state,
            }
            for v in volumes if not v.system and not v.demo
        ],
    }
    return report


def diagnose(settings: Settings, actor: str = "system") -> dict:
    """Full Storage diagnostics for the web page: checks, advice, backups."""
    report = run_check(settings, actor=actor, include_logs=True)
    report["config_backups"] = storage.list_config_backups(settings)
    report["mount_root"] = str(settings.mount_root)
    report["data_dir"] = str(settings.data_dir)
    return report


class StorageMonitor:
    """Lightweight periodic storage watcher (run inside the API service).

    It detects drives appearing and disappearing, records events, warns once a
    day when a drive is nearly full, and runs a full check every five minutes.
    It never mounts or writes to a drive; AutoMounter owns mounting.
    """

    def __init__(self, settings: Settings, interval: float = DEFAULT_INTERVAL,
                 check_every: float = CHECK_EVERY):
        self._settings = settings
        self._interval = interval
        self._check_every = check_every
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._known: dict[str, dict] = {}
        self._low: dict[str, str] = {}
        self._first = True
        self._started_at = time.time()
        self._last_check_at = time.time()
        self._last_report: dict | None = None
        self._last_problem_key = ""
        self._lock = threading.Lock()

    def start(self) -> None:
        if os.name != "posix":
            return
        self._thread = threading.Thread(target=self._loop, name="aurora-storage-monitor", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None:
            thread.join(timeout=3)

    def _loop(self) -> None:
        while not self._stop.wait(self._interval):
            try:
                self.run_once()
            except Exception:
                continue

    def run_once(self) -> dict:
        settings = self._settings
        try:
            volumes = storage.discover(settings, fresh=True)
        except storage.StorageError as exc:
            with self._lock:
                self._last_report = {"ts": db.utcnow(), "error": exc.message}
            return {"ok": False, "error": exc.message, "events": []}
        now = time.time()
        today = time.strftime("%Y-%m-%d", time.gmtime(now))
        current: dict[str, dict] = {}
        emitted: list[dict] = []
        for volume in volumes:
            if volume.system or volume.demo or not volume.stable_id or not storage.is_plug_in(volume):
                continue
            sid = volume.stable_id
            snapshot = {
                "label": volume.display_name, "mountpoint": volume.mountpoint,
                "read_only": volume.read_only, "percent": _disk_percent(volume),
                "state": volume.state, "fstype": volume.fstype,
            }
            current[sid] = snapshot
            previous = self._known.get(sid)
            if previous is None:
                if not self._first:
                    message = f"Drive connected: {volume.display_name}"
                    storage.log_event(settings, "connected", message, stable_id=sid,
                                      detail=f"{volume.device} {volume.fstype} at {volume.mountpoint or 'unmounted'}")
                    emitted.append({"kind": "connected", "stable_id": sid})
            else:
                had_mount = bool(previous.get("mountpoint"))
                has_mount = bool(volume.mountpoint)
                if had_mount and not has_mount and not _manual_unmount_here(sid):
                    message = f"{volume.display_name} is no longer mounted"
                    storage.log_event(settings, "mount_lost", message, severity="warning",
                                      stable_id=sid, detail="Reconnect the drive or mount it again from Storage.",
                                      notify=True)
                    emitted.append({"kind": "mount_lost", "stable_id": sid})
                elif bool(previous.get("read_only")) != bool(volume.read_only) and volume.mountpoint:
                    mode = "read-only" if volume.read_only else "read/write"
                    storage.log_event(settings, "access_changed", f"{volume.display_name} is now {mode}",
                                      stable_id=sid, detail=f"mountpoint={volume.mountpoint}")
                    emitted.append({"kind": "access_changed", "stable_id": sid})
            percent = snapshot["percent"]
            if percent is not None and percent >= LOW_SPACE_PERCENT and self._low.get(sid) != today:
                self._low[sid] = today
                storage.log_event(
                    settings, "space_low", f"{volume.display_name} is {percent:.0f}% full",
                    severity="warning", stable_id=sid,
                    detail=f"{volume.free or 0} bytes free on {volume.mountpoint}.",
                    notify=True,
                )
                emitted.append({"kind": "space_low", "stable_id": sid})

        for sid, previous in self._known.items():
            if sid in current:
                continue
            label = previous.get("label") or sid
            message = f"Drive disconnected: {label}"
            storage.log_event(
                settings, "disconnected", message, severity="warning", stable_id=sid,
                detail="If a write was in progress it may be incomplete. Reconnect the drive; "
                       "Aurora does not write to the system disk while it is missing.",
                notify=True,
            )
            emitted.append({"kind": "disconnected", "stable_id": sid})
            self._low.pop(sid, None)

        self._known = current
        self._first = False

        # Periodic deeper check: record an event when the set of problems changes.
        if now - self._last_check_at >= self._check_every:
            self._last_check_at = now
            report = run_check(settings, actor="system", include_logs=False)
            self._last_report = report
            problems = [c for c in report["checks"] if c["status"] in {"warn", "error"}]
            key = "|".join(sorted(f"{c['id']}:{c['status']}" for c in problems))
            if key != self._last_problem_key:
                self._last_problem_key = key
                if problems:
                    storage.log_event(
                        settings, "check", "Storage check found problems",
                        severity="warning", stable_id="",
                        detail="; ".join(c["message"] for c in problems)[:900],
                        notify=False,
                    )
                    emitted.append({"kind": "check", "problems": len(problems)})
                elif not report["ok"]:
                    storage.log_event(settings, "check", "Storage check has an error", severity="error")
        return {"ok": True, "volumes": len(current), "events": emitted,
                "last_check": self._last_report.get("ts") if self._last_report else ""}

    def status(self) -> dict:
        with self._lock:
            report = self._last_report or {}
        return {
            "running": bool(self._thread and self._thread.is_alive()),
            "interval_seconds": self._interval,
            "started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self._started_at)),
            "known_drives": len(self._known),
            "last_check_at": report.get("ts") or "",
            "last_ok": report.get("ok"),
            "last_problems": [
                c["message"] for c in (report.get("checks") or []) if c.get("status") in {"warn", "error"}
            ][:10],
        }


def _manual_unmount_here(stable_id: str) -> bool:
    """True when the owner unmounted this drive on purpose (not a unplug)."""
    return stable_id in storage._manual_unmounts  # noqa: SLF001
