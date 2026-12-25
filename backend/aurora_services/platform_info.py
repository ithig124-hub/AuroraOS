"""Read-only inventory of the host Aurora is running on.

The report is deliberately honest: every capability is either detected or
reported as missing, with the reason. This is what the Storage Manager and the
App Garden consult before offering an action.
"""

from __future__ import annotations

import os
import platform
import shutil
import sys
import time
from functools import lru_cache
from pathlib import Path

import psutil

from . import proc

UTILITIES = ("lsblk", "blkid", "findmnt", "mount", "umount", "udisksctl", "eject",
             "systemctl", "journalctl", "apt-get", "dpkg-query", "tar", "sh", "sudo")


def _os_release() -> dict[str, str]:
    path = Path("/etc/os-release")
    data: dict[str, str] = {}
    if not path.exists():
        return data
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if "=" not in line or line.startswith("#"):
            continue
        key, _, value = line.partition("=")
        data[key.strip()] = value.strip().strip('"')
    return data


def _has_systemd() -> bool:
    return Path("/run/systemd/system").is_dir() and shutil.which("systemctl") is not None


def _has_temperature() -> bool:
    try:
        temps = psutil.sensors_temperatures()  # type: ignore[attr-defined]
    except (AttributeError, OSError):
        return False
    return bool(temps)


@lru_cache(maxsize=1)
def _report_cached() -> dict:
    osr = _os_release()
    linux = sys.platform.startswith("linux")
    help_present = Path(os.environ.get("AURORA_HELPER", "/usr/lib/aurora/aurora-helper")).exists()
    helper_enabled = os.environ.get("AURORA_HELPER_ENABLED", "").strip().lower() in {
        "1", "true", "yes", "on",
    }
    utils = {name: shutil.which(name) for name in UTILITIES}
    mount_capable = linux and help_present and helper_enabled
    reasons: list[str] = []
    if not linux:
        reasons.append(
            f"Storage mounting is only implemented for Linux; this host is {sys.platform}."
        )
    elif not help_present:
        reasons.append("The privileged helper is not installed, so mount actions are disabled.")
    elif not helper_enabled:
        reasons.append("The privileged helper is installed but disabled in configuration.")
    if linux and not utils.get("lsblk"):
        reasons.append("lsblk is missing; device discovery cannot enumerate block devices.")

    return {
        "platform": sys.platform,
        "linux": linux,
        "os_name": osr.get("PRETTY_NAME") or platform.platform(),
        "os_id": osr.get("ID", ""),
        "os_version": osr.get("VERSION_ID", ""),
        "kernel": platform.release(),
        "machine": platform.machine(),
        "python": platform.python_version(),
        "hostname": platform.node(),
        "cpu_count": psutil.cpu_count(logical=True) or 1,
        "memory_total": psutil.virtual_memory().total,
        "disk_total": shutil.disk_usage(Path.home()).total,
        "systemd": _has_systemd(),
        "temperature_sensor": _has_temperature(),
        "can_mount": mount_capable,
        "helper_present": help_present,
        "helper_enabled": helper_enabled,
        "utilities": {name: bool(path) for name, path in utils.items()},
        "capability_notes": reasons,
        "demo_mode": os.environ.get("AURORA_DEMO", "").strip().lower() in {"1", "true", "yes", "on"},
    }


def report() -> dict:
    return _report_cached()


def capability(name: str) -> bool:
    return bool(_report_cached().get(name))


def helper_available() -> bool:
    rep = _report_cached()
    return bool(rep["can_mount"] and rep["helper_present"])


def reset_cache() -> None:
    _report_cached.cache_clear()


def probe_mount_support() -> tuple[bool, str]:
    rep = report()
    if not rep["linux"]:
        return False, rep["capability_notes"][0] if rep["capability_notes"] else "Not supported on this platform."
    if not rep["helper_present"]:
        return False, "The Aurora privileged helper is not installed."
    if not rep["helper_enabled"]:
        return False, "Mounting is disabled in Aurora configuration."
    return True, ""


def uptime_seconds() -> float:
    try:
        return max(0.0, time.time() - psutil.boot_time())
    except Exception:  # pragma: no cover - platform quirk
        return 0.0


def command_available(name: str) -> bool:
    return shutil.which(name) is not None


def sudo_probe() -> dict:
    """Read-only check of whether the API may run the helper without a password."""
    helper = os.environ.get("AURORA_HELPER", "/usr/lib/aurora/aurora-helper")
    if not shutil.which("sudo") or not Path(helper).exists():
        return {"ok": False, "detail": "sudo or helper binary absent"}
    result = proc.run(["sudo", "-n", helper, "status", "--json"], timeout=5)
    return {
        "ok": result.ok,
        "detail": (result.stdout or result.stderr).strip()[:400],
        "code": result.code,
    }
