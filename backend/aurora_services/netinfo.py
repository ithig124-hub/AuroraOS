"""LAN readings that work inside Aurora's systemd sandbox.

psutil.net_if_addrs() and net_if_stats() use getifaddrs(), which opens a
netlink socket. The Aurora service units restrict address families to AF_UNIX,
AF_INET and AF_INET6, so those calls fail on the Pi. The result was a top bar
that said "Wi-Fi Offline" while the Pi was on the home Wi-Fi, and Chronicle
health answers without LAN addresses.

This module tries psutil first and falls back to /sys/class/net and the
AF_INET SIOCGIFADDR ioctl, which the sandbox allows.
"""

from __future__ import annotations

import fcntl
import shutil
import socket
import struct
import subprocess
from pathlib import Path

_SYSFS_NET = Path("/sys/class/net")


def _interface_names() -> list[str]:
    try:
        return sorted(path.name for path in _SYSFS_NET.iterdir())
    except OSError:
        return []


def _ioctl_ipv4(name: str) -> str | None:
    """Read the IPv4 address of one interface without netlink."""
    if not name:
        return None
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    except OSError:
        return None
    try:
        request = struct.pack("256s", name.encode("utf-8")[:15])
        answer = fcntl.ioctl(sock.fileno(), 0x8915, request)  # SIOCGIFADDR
        return socket.inet_ntoa(answer[20:24])
    except (OSError, ValueError, struct.error):
        return None
    finally:
        sock.close()


def _sysfs_up(name: str) -> bool:
    try:
        text = (_SYSFS_NET / name / "flags").read_text(encoding="ascii").strip()
        return bool(int(text, 16) & 0x1)  # IFF_UP
    except (OSError, ValueError):
        return False


def _sysfs_is_wireless(name: str) -> bool:
    base = _SYSFS_NET / name
    return (base / "wireless").exists() or (base / "phy80211").exists()


def ipv4_by_interface() -> dict[str, str]:
    """Map up, non-loopback interfaces to their first IPv4 address."""
    found: dict[str, str] = {}
    try:
        import psutil

        for name, entries in psutil.net_if_addrs().items():
            if name == "lo":
                continue
            for entry in entries:
                if entry.family != socket.AF_INET:
                    continue
                address = str(entry.address)
                if address.startswith(("127.", "169.254.")):
                    continue
                found.setdefault(name, address)
                break
    except Exception:  # noqa: BLE001 - fall back to sysfs/ioctl below
        found = {}
    if found:
        return found
    for name in _interface_names():
        if name == "lo" or name.startswith(("docker", "br-", "veth", "tailscale")):
            continue
        if not _sysfs_up(name):
            continue
        address = _ioctl_ipv4(name)
        if not address or address.startswith(("127.", "169.254.")):
            continue
        found[name] = address
    return found


def interface_up(name: str) -> bool:
    try:
        import psutil

        stats = psutil.net_if_stats()
        if name in stats:
            return bool(stats[name].isup)
    except Exception:  # noqa: BLE001
        pass
    return _sysfs_up(name)


def interface_kind(name: str) -> str:
    if name.startswith(("wl", "wifi")) or _sysfs_is_wireless(name):
        return "wifi"
    if name.startswith(("eth", "en")):
        return "ethernet"
    return "network"


def own_ipv4() -> list[str]:
    """All non-loopback IPv4 addresses, with a hostname lookup last resort."""
    addresses = list(ipv4_by_interface().values())
    if not addresses:
        try:
            for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
                address = str(info[4][0])
                if not address.startswith(("127.", "169.254.")) and address not in addresses:
                    addresses.append(address)
        except OSError:
            pass
    return addresses


def _ssid(name: str) -> str | None:
    iwgetid = shutil.which("iwgetid")
    if not iwgetid:
        return None
    try:
        result = subprocess.run([iwgetid, "-r", name], capture_output=True, text=True, timeout=1, check=False)
        return (result.stdout or "").strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


def _ssid_from_iw(name: str) -> str | None:
    """Last resort SSID reading that does not need netlink sockets."""
    iw = shutil.which("iw")
    if not iw:
        return None
    try:
        result = subprocess.run([iw, "dev", name, "link"], capture_output=True, text=True, timeout=1, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    for line in (result.stdout or "").splitlines():
        line = line.strip()
        if line.startswith("SSID:"):
            value = line.split(":", 1)[1].strip()
            return value or None
    return None


def primary_link() -> dict:
    """Best honest reading of the active LAN link."""
    offline = {
        "connected": False,
        "kind": "offline",
        "interface": None,
        "address": None,
        "ssid": None,
        "label": "Offline",
    }
    addresses = ipv4_by_interface()
    candidates: list[tuple[int, str, str]] = []
    for name, address in addresses.items():
        if not interface_up(name):
            continue
        kind = interface_kind(name)
        priority = {"wifi": 0, "ethernet": 1}.get(kind, 2)
        candidates.append((priority, name, address))
    if not candidates:
        return offline
    _, name, address = sorted(candidates)[0]
    kind = interface_kind(name)
    ssid = (_ssid(name) or _ssid_from_iw(name)) if kind == "wifi" else None
    if kind == "wifi":
        label = ssid or "Wi-Fi"
    elif kind == "ethernet":
        label = "Ethernet"
    else:
        label = name
    return {
        "connected": True,
        "kind": kind,
        "interface": name,
        "address": address,
        "ssid": ssid,
        "label": label,
    }
