"""mDNS advertisement for the Chronicle phone link, as an ordinary user.

The Chronicle app finds Aurora on the home Wi-Fi with Android network service
discovery: it browses ``_aurora._tcp`` and ``_chronicle._tcp`` and resolves the
address and port from the reply. deploy/install.sh and deploy/update.sh install
the Avahi service file for that, but a wireless Update Centre update only
replaces the application files (backend, migrations, frontend/dist, VERSION):
the Avahi file stays behind in the root-owned /etc/avahi/services and is never
written. On the Pi the phone then never sees an advertisement.

This module advertises the same two services itself from the Aurora service
process with a small DNS responder on UDP 5353. It needs no root, no extra
package and no file outside the data folder. When the Avahi service file is
already installed and avahi-daemon is running, announcing is left to Avahi so
there are no duplicate services.

Set ``AURORA_CHRONICLE_MDNS=0`` to disable it or ``force`` to run even when
Avahi is present. ``AURORA_MDNS_HOSTNAMES`` overrides the advertised host names
(default ``<hostname>.local`` plus ``homecloud.local`` so the app's fallback
address works too).
"""

from __future__ import annotations

import logging
import os
import random
import shutil
import socket
import struct
import subprocess
import threading
import time
from pathlib import Path

log = logging.getLogger("aurora.chronicle_mdns")

MDNS_GROUP = "224.0.0.251"
MDNS_PORT = 5353
TTL_SECONDS = 120
ANNOUNCE_EVERY_SECONDS = 30
AVAHI_SERVICE_FILE = Path("/etc/avahi/services/aurora-chronicle.service")
SERVICES_META = "_services._dns-sd._udp.local"
SERVICE_TYPES = ("_aurora._tcp.local", "_chronicle._tcp.local")

TYPE_A = 1
TYPE_PTR = 12
TYPE_TXT = 16
TYPE_SRV = 33
TYPE_ANY = 255
CLASS_IN = 1
FLUSH = 0x8000

_OFF_VALUES = {"0", "false", "no", "off", "disabled"}
_FORCE_VALUES = {"1", "true", "yes", "on", "force", "always"}

_last_status: dict = {
    "running": False,
    "reason": "not started",
    "hostnames": [],
    "addresses": [],
    "port": 8788,
    "services": ["_aurora._tcp", "_chronicle._tcp"],
    "method": "mdns",
}


def advertiser_status() -> dict:
    """Last advertiser state, for the status document and tests."""
    return dict(_last_status)


def _set_global_status(status: dict) -> None:
    global _last_status
    _last_status = dict(status)


def _encode_name(name: str) -> bytes:
    out = bytearray()
    for label in str(name).strip(".").split("."):
        if not label:
            continue
        raw = label.encode("utf-8")[:63]
        out.append(len(raw))
        out.extend(raw)
    out.append(0)
    return bytes(out)


def _decode_name(data: bytes, offset: int) -> tuple[str, int]:
    labels: list[str] = []
    seen: set[int] = set()
    end_offset = offset
    jumped = False
    while offset < len(data):
        length = data[offset]
        if length == 0:
            offset += 1
            if not jumped:
                end_offset = offset
            break
        if length & 0xC0 == 0xC0:
            if offset + 1 >= len(data):
                break
            pointer = ((length & 0x3F) << 8) | data[offset + 1]
            if pointer in seen:
                break
            seen.add(pointer)
            sub, _ = _decode_name(data, pointer)
            if sub:
                labels.extend(sub.split("."))
            if not jumped:
                end_offset = offset + 2
            jumped = True
            break
        offset += 1
        labels.append(data[offset:offset + length].decode("utf-8", "replace"))
        offset += length
        if not jumped:
            end_offset = offset
    else:
        end_offset = offset
    return ".".join(labels), end_offset


def _encode_txt(entries: list[bytes]) -> bytes:
    if not entries:
        return b"\x00"
    out = bytearray()
    for entry in entries:
        raw = entry[:255]
        out.append(len(raw))
        out.extend(raw)
    return bytes(out)


def _read_txt(rdata: bytes) -> list[str]:
    entries: list[str] = []
    index = 0
    while index < len(rdata):
        length = rdata[index]
        index += 1
        if length == 0:
            continue
        entries.append(rdata[index:index + length].decode("utf-8", "replace"))
        index += length
    return entries


def local_ipv4() -> list[str]:
    """IPv4 addresses on up LAN interfaces (no loopback, no link-local)."""
    found: list[str] = []
    try:
        import psutil

        for entries in psutil.net_if_addrs().values():
            for entry in entries:
                if entry.family != socket.AF_INET:
                    continue
                address = str(entry.address)
                if address.startswith(("127.", "169.254.")):
                    continue
                if address not in found:
                    found.append(address)
    except Exception:  # noqa: BLE001 - discovery must not fail on a missing reading
        pass
    if not found:
        try:
            for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
                address = str(info[4][0])
                if not address.startswith(("127.", "169.254.")) and address not in found:
                    found.append(address)
        except OSError:
            pass
    return found


def _default_hostnames() -> list[str]:
    raw = (os.environ.get("AURORA_MDNS_HOSTNAMES") or "").strip()
    names: list[str] = []
    if raw:
        parts = [part.strip().lower() for part in raw.split(",") if part.strip()]
    else:
        base = (socket.gethostname() or "aurora").split(".")[0].strip().lower()
        base = "".join(ch for ch in base if ch.isalnum() or ch == "-") or "aurora"
        parts = [f"{base}.local", "homecloud.local"]
    for part in parts:
        host = part if part.endswith(".local") else f"{part}.local"
        if host not in names:
            names.append(host)
    return names or ["aurora.local", "homecloud.local"]


def _service_records(hostnames: list[str], addresses: list[str], port: int, instance: str = "AuroraOS") -> list[dict]:
    primary = hostnames[0] if hostnames else "aurora.local"
    records: list[dict] = []
    for service in ("_aurora._tcp", "_chronicle._tcp"):
        full_type = f"{service}.local"
        instance_fqdn = f"{instance}.{full_type}"
        records.append({"name": SERVICES_META, "type": TYPE_PTR, "ttl": TTL_SECONDS,
                        "rdata": _encode_name(full_type), "flush": False})
        records.append({"name": full_type, "type": TYPE_PTR, "ttl": TTL_SECONDS,
                        "rdata": _encode_name(instance_fqdn), "flush": False})
        records.append({"name": instance_fqdn, "type": TYPE_SRV, "ttl": TTL_SECONDS,
                        "rdata": struct.pack("!HHH", 0, 0, int(port)) + _encode_name(primary),
                        "flush": True})
        entries = [b"path=/"] if service == "_aurora._tcp" else [b"path=/api/chronicle/v1", b"version=v1"]
        records.append({"name": instance_fqdn, "type": TYPE_TXT, "ttl": TTL_SECONDS,
                        "rdata": _encode_txt(entries), "flush": True})
    for host in hostnames:
        for address in addresses:
            try:
                packed = socket.inet_aton(address)
            except OSError:
                continue
            records.append({"name": host, "type": TYPE_A, "ttl": TTL_SECONDS,
                            "rdata": packed, "flush": True})
    return records


def _pack_record(record: dict) -> bytes:
    rdata = record["rdata"]
    rclass = CLASS_IN | (FLUSH if record.get("flush") else 0)
    return (
        _encode_name(record["name"])
        + struct.pack("!HHIH", int(record["type"]), rclass, int(record.get("ttl", TTL_SECONDS)), len(rdata))
        + rdata
    )


def build_announcement(records: list[dict], *, txid: int = 0) -> bytes:
    header = struct.pack("!HHHHHH", txid & 0xFFFF, 0x8400, 0, len(records), 0, 0)
    return header + b"".join(_pack_record(record) for record in records)


def parse_query(data: bytes) -> tuple[int, int, list[tuple[str, int, int]]]:
    """Return (id, flags, [(name, type, class)]) from a DNS query packet."""
    if len(data) < 12:
        return 0, 0, []
    txid, flags, qdcount, _, _, _ = struct.unpack("!HHHHHH", data[:12])
    offset = 12
    questions: list[tuple[str, int, int]] = []
    for _ in range(min(qdcount, 32)):
        if offset >= len(data):
            break
        name, offset = _decode_name(data, offset)
        if offset + 4 > len(data):
            break
        qtype, qclass = struct.unpack("!HH", data[offset:offset + 4])
        offset += 4
        questions.append((name, qtype, qclass))
    return txid, flags, questions


def parse_records(data: bytes) -> list[dict]:
    """Read the answer records of an announcement (used by tests)."""
    if len(data) < 12:
        return []
    _, _, qdcount, ancount, _, _ = struct.unpack("!HHHHHH", data[:12])
    offset = 12
    for _ in range(qdcount):
        _, offset = _decode_name(data, offset)
        offset += 4
    records: list[dict] = []
    for _ in range(ancount):
        name, offset = _decode_name(data, offset)
        if offset + 10 > len(data):
            break
        rtype, rclass, ttl, rdlength = struct.unpack("!HHIH", data[offset:offset + 10])
        offset += 10
        rdata = data[offset:offset + rdlength]
        offset += rdlength
        value: object = rdata
        if rtype == TYPE_A and len(rdata) == 4:
            value = socket.inet_ntoa(rdata)
        elif rtype == TYPE_PTR:
            value, _ = _decode_name(data, offset - rdlength)
        elif rtype == TYPE_SRV and len(rdata) >= 6:
            priority, weight, port = struct.unpack("!HHH", rdata[:6])
            target, _ = _decode_name(data, offset - rdlength + 6)
            value = {"priority": priority, "weight": weight, "port": port, "target": target}
        elif rtype == TYPE_TXT:
            value = _read_txt(rdata)
        records.append({"name": name, "type": rtype, "class": rclass & 0x7FFF, "ttl": ttl, "value": value})
    return records


class ChronicleMdns:
    """Small mDNS responder for ``_aurora._tcp`` and ``_chronicle._tcp``."""

    def __init__(
        self,
        settings,
        *,
        hostnames: list[str] | None = None,
        port: int | None = None,
        bind_address: str = "0.0.0.0",
        mdns_port: int = MDNS_PORT,
        multicast_group: str | None = MDNS_GROUP,
        join_multicast: bool = True,
        instance: str = "AuroraOS",
    ):
        self.settings = settings
        self.hostnames = list(hostnames) if hostnames else _default_hostnames()
        self.port = int(port if port is not None else settings.bind_port)
        self.instance = instance or "AuroraOS"
        self.bind_address = bind_address
        self.mdns_port = int(mdns_port)
        self.multicast_group = multicast_group
        self.join_multicast = bool(join_multicast) and bool(multicast_group)
        self._sock: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._state = {
            "running": False,
            "reason": "not started",
            "hostnames": list(self.hostnames),
            "addresses": [],
            "port": self.port,
            "services": ["_aurora._tcp", "_chronicle._tcp"],
            "method": "mdns",
        }

    # -- state -------------------------------------------------------------
    def status(self) -> dict:
        return dict(self._state)

    def _set_status(self, running: bool, reason: str, addresses: list[str] | None = None) -> None:
        fresh = list(addresses) if addresses is not None else (local_ipv4() if running else [])
        self._state = {
            "running": bool(running),
            "reason": reason,
            "hostnames": list(self.hostnames),
            "addresses": fresh,
            "port": self.port,
            "services": ["_aurora._tcp", "_chronicle._tcp"],
            "method": "mdns",
        }
        _set_global_status(self._state)

    # -- lifecycle ---------------------------------------------------------
    def _should_skip_for_avahi(self) -> bool:
        if not AVAHI_SERVICE_FILE.is_file():
            return False
        systemctl = shutil.which("systemctl")
        if not systemctl:
            return False
        try:
            result = subprocess.run(
                [systemctl, "is-active", "--quiet", "avahi-daemon"],
                timeout=1.5,
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return result.returncode == 0
        except Exception:  # noqa: BLE001
            return False

    def start(self) -> bool:
        setting = (os.environ.get("AURORA_CHRONICLE_MDNS") or "").strip().lower()
        if setting in _OFF_VALUES:
            self._set_status(False, "disabled", [])
            return False
        if setting not in _FORCE_VALUES and self._should_skip_for_avahi():
            self._set_status(False, "avahi-service", local_ipv4())
            return False
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            if hasattr(socket, "SO_REUSEPORT"):
                try:
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
                except OSError:
                    pass
            sock.bind((self.bind_address, self.mdns_port))
            self.mdns_port = int(sock.getsockname()[1])
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 255)
            if self.join_multicast and self.multicast_group:
                joined = False
                for address in local_ipv4() or ["0.0.0.0"]:
                    mreq = socket.inet_aton(self.multicast_group) + socket.inet_aton(address)
                    try:
                        sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)
                        joined = True
                    except OSError:
                        continue
                if not joined:
                    try:
                        mreq = socket.inet_aton(self.multicast_group) + socket.inet_aton("0.0.0.0")
                        sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)
                        joined = True
                    except OSError:
                        pass
                if not joined:
                    sock.close()
                    self._set_status(False, "multicast-unavailable")
                    return False
            sock.settimeout(0.5)
            self._sock = sock
            self._stop.clear()
            self._set_status(True, "advertising")
            self._thread = threading.Thread(target=self._loop, name="aurora-mdns", daemon=True)
            self._thread.start()
            return True
        except OSError as exc:
            self._set_status(False, f"bind-failed: {exc}", [])
            return False

    def stop(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread and thread.is_alive():
            thread.join(timeout=1.2)
        self._thread = None
        sock = self._sock
        self._sock = None
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
        if self._state.get("running"):
            self._set_status(False, "stopped", self._state.get("addresses") or [])

    # -- packets -----------------------------------------------------------
    def _records(self) -> list[dict]:
        addresses = local_ipv4()
        if addresses:
            self._state["addresses"] = addresses
        return _service_records(self.hostnames, addresses, self.port, self.instance)

    def _is_ours(self, name: str, qtype: int) -> bool:
        wanted = (name or "").strip(".").lower()
        if not wanted:
            return False
        ours = {SERVICES_META}
        ours.update(service.lower() for service in SERVICE_TYPES)
        ours.update(host.lower() for host in self.hostnames)
        for service in SERVICE_TYPES:
            ours.add(f"{self.instance}.{service}".lower())
        if wanted in ours:
            return True
        return qtype == TYPE_ANY and wanted.endswith(".local")

    def response_for(self, data: bytes, *, unicast: bool = False) -> bytes | None:
        """Return the DNS response for a query, or None when it is not ours."""
        txid, flags, questions = parse_query(data)
        if flags & 0x8000:
            return None
        if not questions:
            return None
        if not any(self._is_ours(name, qtype) for name, qtype, _ in questions):
            return None
        records = self._records()
        if not records:
            return None
        # Echo the question in query responses (multicast and unicast alike),
        # the way Avahi does; Android's NsdManager matches the reply to it.
        header = struct.pack("!HHHHHH", txid if unicast else 0, 0x8400, len(questions), len(records), 0, 0)
        questions_wire = b"".join(
            _encode_name(name) + struct.pack("!HH", qtype, qclass)
            for name, qtype, qclass in questions
        )
        return header + questions_wire + b"".join(_pack_record(record) for record in records)

    def _announce(self) -> None:
        sock = self._sock
        if sock is None or not self.multicast_group:
            return
        records = self._records()
        if not records:
            return
        packet = build_announcement(records)
        target = (self.multicast_group, self.mdns_port)
        try:
            sock.sendto(packet, target)
            # A second copy a moment later helps phones that just joined Wi-Fi.
            time.sleep(0.05)
            sock.sendto(packet, target)
        except OSError:
            pass

    def _handle_packet(self, data: bytes, addr) -> None:
        sock = self._sock
        if sock is None:
            return
        source_is_mdns = addr[1] == self.mdns_port
        reply = self.response_for(data, unicast=not source_is_mdns)
        if not reply:
            return
        try:
            if source_is_mdns and self.multicast_group:
                time.sleep(random.uniform(0.02, 0.09))
                sock.sendto(reply, (self.multicast_group, self.mdns_port))
            else:
                sock.sendto(reply, addr)
        except OSError:
            pass

    def _loop(self) -> None:
        try:
            if self.multicast_group:
                self._announce()
            last_announce = time.time()
            while not self._stop.is_set():
                try:
                    data, addr = self._sock.recvfrom(9000) if self._sock is not None else (b"", None)
                except socket.timeout:
                    data, addr = b"", None
                except OSError:
                    if self._stop.is_set():
                        break
                    time.sleep(0.2)
                    continue
                if data and addr is not None:
                    self._handle_packet(data, addr)
                if self.multicast_group and time.time() - last_announce >= ANNOUNCE_EVERY_SECONDS:
                    self._announce()
                    last_announce = time.time()
        finally:
            sock = self._sock
            self._sock = None
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass
