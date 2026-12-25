"""Observatory: processes, services and searchable logs.

Everything here is read-only and bounded. Log lines and command output are
redacted before they leave the process, because secrets must never reach the
browser or an export.
"""

from __future__ import annotations

import re
import threading
import time
from pathlib import Path

import psutil

from aurora_api.config import Settings

from . import platform_info, proc

SECRET_PATTERNS = [
    re.compile(r"(?i)\b(password|passwd|secret|token|api[_-]?key|authorization)\b(\s*[=:]\s*)\S+"),
    re.compile(r"(?i)\b(cookie|set-cookie)\s*:\s*.*"),
    re.compile(r"(?i)bearer\s+[A-Za-z0-9._~+/=-]{8,}"),
    re.compile(r"\bscrypt\$[^\s]+"),
]

_cpu_cache: dict[int, tuple[float, float]] = {}
_cpu_lock = threading.Lock()


def redact(line: str) -> str:
    text = str(line)
    for pattern in SECRET_PATTERNS:
        text = pattern.sub(lambda m: (m.group(1) + m.group(2) + "«redacted»") if m.groups() else "«redacted»", text)
    return text[:2000]


def processes(limit: int = 25) -> dict:
    now = time.time()
    rows: list[dict] = []
    with _cpu_lock:
        fresh: dict[int, tuple[float, float]] = {}
        for process in psutil.process_iter(["pid", "name", "username", "memory_info", "create_time", "status"]):
            try:
                info = process.info
                pid = info["pid"]
                times = process.cpu_times()
                total = float(times.user + times.system)
                previous = _cpu_cache.get(pid)
                pct = 0.0
                if previous:
                    elapsed = now - previous[1]
                    if elapsed > 0.1:
                        pct = max(0.0, (total - previous[0]) / elapsed * 100.0)
                if previous is None:
                    pct = 0.0
                fresh[pid] = (total, now)
                memory = info.get("memory_info")
                rows.append(
                    {
                        "pid": pid,
                        "name": (info.get("name") or "?")[:64],
                        "user": (info.get("username") or "")[:32],
                        "status": info.get("status") or "",
                        "cpu_pct": round(min(100.0 * max(1, psutil.cpu_count() or 1), pct), 1),
                        "rss": int(memory.rss) if memory else 0,
                        "started": int(info.get("create_time") or 0),
                    }
                )
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                continue
        _cpu_cache.clear()
        _cpu_cache.update(fresh)
    rows.sort(key=lambda row: (row["cpu_pct"], row["rss"]), reverse=True)
    return {
        "available": True,
        "sampled_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)),
        "total_processes": len(rows),
        "items": rows[: max(1, min(200, limit))],
        "note": "CPU percentages are measured between two Observatory reads.",
    }


def services() -> dict:
    if not platform_info.command_available("systemctl"):
        return {
            "available": False,
            "reason": "systemd is not present on this host, so service state is unavailable.",
            "items": [],
        }
    result = proc.run(
        ["systemctl", "list-units", "--type=service", "--all", "--no-pager",
         "--plain", "--no-legend"],
        timeout=15,
    )
    if not result.ok:
        return {
            "available": False,
            "reason": (result.stderr or "systemctl failed").strip()[:200],
            "items": [],
        }
    from . import apps as apps_service

    managed = {item["unit"]: item["id"] for item in apps_service.CATALOGUE if item["unit"]}
    items = []
    for line in result.stdout.splitlines():
        parts = line.split(None, 4)
        if len(parts) < 4:
            continue
        unit, load, active, sub = parts[0], parts[1], parts[2], parts[3]
        description = parts[4] if len(parts) > 4 else ""
        items.append(
            {
                "unit": unit,
                "load": load,
                "active": active,
                "sub": sub,
                "description": description[:120],
                "aurora": unit.startswith("aurora"),
                "app_id": managed.get(unit, ""),
            }
        )
    items.sort(key=lambda row: (not row["aurora"], row["active"] != "active", row["unit"]))
    return {"available": True, "items": items, "running": sum(1 for i in items if i["active"] == "active")}


def network() -> dict:
    addresses = []
    try:
        for name, addrs in psutil.net_if_addrs().items():
            for addr in addrs:
                if addr.family.name in {"AF_INET", "AF_INET6"}:
                    addresses.append(
                        {
                            "interface": name,
                            "family": addr.family.name,
                            "address": addr.address.split("%")[0],
                            "netmask": addr.netmask or "",
                        }
                    )
    except Exception:
        pass
    stats = []
    try:
        for name, counters in psutil.net_io_counters(pernic=True).items():
            stats.append(
                {
                    "interface": name,
                    "rx": int(counters.bytes_recv),
                    "tx": int(counters.bytes_sent),
                    "errors": int(counters.errin + counters.errout),
                    "drops": int(counters.dropin + counters.dropout),
                }
            )
    except Exception:
        pass
    return {"addresses": addresses, "interfaces": stats, "hostname": platform_info.report()["hostname"]}


def info(settings: Settings) -> dict:
    return {
        "platform": platform_info.report(),
        "uptime_s": platform_info.uptime_seconds(),
        "boot_time": int(psutil.boot_time()),
        "data_dir": str(settings.data_dir),
        "database": str(settings.db_path),
        "log": str(settings.log_path),
    }


LOG_LINE = re.compile(
    r"^(?P<ts>\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}[,.0-9]*)\s+"
    r"(?P<level>[A-Z]+)\s+(?P<logger>[^:]+):\s+(?P<message>.*)$"
)


def app_logs(
    settings: Settings,
    *,
    level: str = "",
    query: str = "",
    page: int = 1,
    per_page: int = 100,
) -> dict:
    """Read Aurora's own log file, newest first, bounded and redacted."""
    path = settings.log_path
    if not path.exists():
        return {"available": False, "reason": "No log file has been written yet.", "lines": [], "total": 0}
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            raw = handle.readlines()[-5000:]
    except OSError as exc:
        return {"available": False, "reason": f"Log file unreadable: {exc}", "lines": [], "total": 0}
    lines = []
    for line in raw:
        text = line.rstrip("\n")
        match = LOG_LINE.match(text)
        if match:
            lines.append(
                {
                    "ts": match.group("ts"),
                    "level": match.group("level"),
                    "source": match.group("logger").strip()[:40],
                    "message": redact(match.group("message")),
                }
            )
        elif text.strip():
            lines.append({"ts": "", "level": "INFO", "source": "raw", "message": redact(text)})
    if level:
        wanted = level.upper()
        lines = [line for line in lines if line["level"] == wanted]
    needle = (query or "").strip().lower()
    if needle:
        lines = [line for line in lines if needle in line["message"].lower()]
    lines.reverse()
    per_page = max(10, min(500, int(per_page)))
    page = max(1, int(page))
    total = len(lines)
    start = (page - 1) * per_page
    return {
        "available": True,
        "path": str(path),
        "lines": lines[start:start + per_page],
        "total": total,
        "page": page,
        "per_page": per_page,
        "pages": max(1, (total + per_page - 1) // per_page),
    }


def system_journal(settings: Settings, unit: str, lines: int = 120) -> dict:
    if not platform_info.command_available("journalctl"):
        return {"available": False, "reason": "journalctl is not installed.", "lines": []}
    allowed = {"aurora-api.service", "aurora-helper.service", "ssh.service", "smbd.service"}
    if unit not in allowed:
        return {"available": False, "reason": "That unit is not exposed through the Observatory.", "lines": []}
    result = proc.run(
        ["journalctl", "-u", unit, "-n", str(max(10, min(400, lines))), "--no-pager", "--output=short-iso"],
        timeout=12,
    )
    if not result.ok:
        return {"available": False, "reason": (result.stderr or "journal unavailable").strip()[:200], "lines": []}
    return {"available": True, "unit": unit, "lines": [redact(line) for line in result.stdout.splitlines()]}
