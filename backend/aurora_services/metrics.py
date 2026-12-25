"""Live system metrics with bounded history.

One sampler thread reads psutil every few seconds. Page renders never shell out
and never run expensive commands. A sensor that the OS does not expose is
reported as `None` ("unavailable"), never as zero.
"""

from __future__ import annotations

import shutil
import sys
import threading
import time
from datetime import datetime, timedelta, timezone

import psutil

from aurora_api import db
from aurora_api.config import Settings

from . import growth, memory_guard

RANGES = {"1h": 3600, "6h": 6 * 3600, "24h": 24 * 3600}


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _temperatures() -> float | None:
    try:
        sensors = psutil.sensors_temperatures()  # type: ignore[attr-defined]
    except (AttributeError, OSError):
        return None
    values: list[float] = []
    for entries in (sensors or {}).values():
        for entry in entries:
            if entry.current is not None:
                values.append(float(entry.current))
    if not values:
        return None
    return round(max(values), 1)


class MetricsCollector(threading.Thread):
    def __init__(self, settings: Settings):
        super().__init__(name="aurora-metrics", daemon=True)
        self.settings = settings
        self.interval = settings.metrics_interval
        self._stop = threading.Event()
        self.latest: dict | None = None
        self.first_sample_at: float | None = None
        self._prev_net: tuple[float, float] | None = None
        self._prev_net_at: float | None = None

    def stop(self) -> None:
        self._stop.set()

    def run(self) -> None:
        psutil.cpu_percent(interval=None)
        last_alert = 0.0
        while not self._stop.is_set():
            try:
                sample = self.sample()
                self.persist(sample)
                # How full storage is over time. Hourly at most, and idempotent
                # per day, so this cannot grow the database with the tick rate.
                growth.maybe_record(self.settings)
                # Memory guard rides on the existing sampler: no extra thread.
                try:
                    memory_guard.evaluate(
                        self.settings,
                        mem_pct=sample["mem_pct"],
                        avail_bytes=max(0, sample["mem_total"] - sample["mem_used"]),
                    )
                except Exception as exc:  # the guard must never stop sampling
                    print(f"[aurora] memory guard tick failed: {exc}")
                self.latest = sample
                if self.first_sample_at is None:
                    self.first_sample_at = time.time()
                if time.time() - last_alert > 300:
                    self._check_alerts(sample)
                    last_alert = time.time()
            except Exception as exc:  # sampling must never kill the thread
                print(f"[aurora] metrics sample failed: {exc}")
            self._stop.wait(self.interval)

    # -- sampling ----------------------------------------------------------
    def sample(self) -> dict:
        vm = psutil.virtual_memory()
        try:
            swap = psutil.swap_memory()
            swap_used = int(swap.used)
        except Exception:
            swap_used = None
        # psutil emulates getloadavg off Linux, which is not a kernel load
        # average. Report it as unavailable rather than inventing a number.
        try:
            load1 = psutil.getloadavg()[0] if sys.platform.startswith("linux") else None
        except (AttributeError, OSError):
            load1 = None
        net = psutil.net_io_counters()
        now = time.time()
        rx_rate = tx_rate = None
        if self._prev_net and self._prev_net_at and now > self._prev_net_at:
            elapsed = now - self._prev_net_at
            rx_rate = max(0.0, (net.bytes_recv - self._prev_net[0]) / elapsed)
            tx_rate = max(0.0, (net.bytes_sent - self._prev_net[1]) / elapsed)
        self._prev_net = (float(net.bytes_recv), float(net.bytes_sent))
        self._prev_net_at = now

        try:
            usage = shutil.disk_usage(self.settings.library_root)
            disk_used, disk_total = int(usage.used), int(usage.total)
        except OSError:
            disk_used = disk_total = None

        return {
            "ts": db.utcnow(),
            "epoch": now,
            "cpu_pct": round(psutil.cpu_percent(interval=None), 1),
            "cpu_per_core": [round(v, 1) for v in psutil.cpu_percent(interval=None, percpu=True)],
            "mem_used": int(vm.used),
            "mem_total": int(vm.total),
            "mem_pct": round(vm.percent, 1),
            "swap_used": swap_used,
            "net_rx": round(rx_rate, 1) if rx_rate is not None else None,
            "net_tx": round(tx_rate, 1) if tx_rate is not None else None,
            "net_rx_total": int(net.bytes_recv),
            "net_tx_total": int(net.bytes_sent),
            "load1": round(load1, 2) if load1 is not None else None,
            "temp_c": _temperatures(),
            "disk_used": disk_used,
            "disk_total": disk_total,
            "uptime_s": max(0, int(time.time() - psutil.boot_time())),
            "unavailable": [
                label
                for label, value in (
                    ("temperature", _temperatures()),
                    ("load average", load1),
                    ("network throughput", rx_rate),
                )
                if value is None
            ],
        }

    def persist(self, sample: dict) -> None:
        with db.session(self.settings) as conn:
            conn.execute(
                "INSERT INTO metrics_samples(ts, cpu_pct, mem_used, mem_total, swap_used, "
                "net_rx, net_tx, load1, temp_c, disk_used, disk_total) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    sample["ts"], sample["cpu_pct"], sample["mem_used"], sample["mem_total"],
                    sample["swap_used"], sample["net_rx"], sample["net_tx"], sample["load1"],
                    sample["temp_c"], sample["disk_used"], sample["disk_total"],
                ),
            )
            cutoff = _iso(datetime.now(timezone.utc) - timedelta(hours=24))
            conn.execute("DELETE FROM metrics_samples WHERE ts < ?", (cutoff,))

    # -- alerts ------------------------------------------------------------
    def _check_alerts(self, sample: dict) -> None:
        with db.session(self.settings) as conn:
            if sample["disk_total"] and sample["disk_used"] is not None:
                free = sample["disk_total"] - sample["disk_used"]
                pct = free / sample["disk_total"] * 100
                if pct < 10:
                    db.insert_notification(
                        conn,
                        "warning",
                        "Storage is running low",
                        f"{pct:.1f}% free on the Aurora library volume.",
                        source="metrics",
                        dedupe_key="low-storage",
                    )
            if sample["mem_pct"] >= 95:
                db.insert_notification(
                    conn,
                    "warning",
                    "Memory pressure is high",
                    f"{sample['mem_pct']:.0f}% of RAM in use.",
                    source="metrics",
                    dedupe_key="high-memory",
                )
            if sample["temp_c"] is not None and sample["temp_c"] >= 80:
                db.insert_notification(
                    conn,
                    "critical",
                    "SoC temperature is high",
                    f"{sample['temp_c']:.0f} °C reported by the board sensor.",
                    source="metrics",
                    dedupe_key="high-temp",
                )


def summary(settings: Settings, collector: MetricsCollector | None) -> dict:
    sample = collector.latest if collector and collector.latest else None
    if sample is None:
        return {
            "available": False,
            "reason": "The metrics sampler has not produced a reading yet.",
            "sample": None,
        }
    data = dict(sample)
    data.pop("epoch", None)
    return {"available": True, "sample": data, "sampled_at": data["ts"]}


def history(settings: Settings, range_key: str = "1h", max_points: int = 180) -> dict:
    seconds = RANGES.get(range_key)
    if seconds is None:
        raise ValueError("Unknown history range.")
    since = _iso(datetime.now(timezone.utc) - timedelta(seconds=seconds))
    with db.session(settings) as conn:
        rows = conn.execute(
            "SELECT ts, cpu_pct, mem_used, mem_total, net_rx, net_tx, temp_c, "
            "disk_used, disk_total FROM metrics_samples WHERE ts >= ? ORDER BY ts",
            (since,),
        ).fetchall()
    points = [dict(row) for row in rows]
    if len(points) > max_points:
        bucket = len(points) / max_points
        reduced: list[dict] = []
        index = 0.0
        while int(index) < len(points):
            chunk = points[int(index): int(index + bucket)]
            index += bucket
            if not chunk:
                continue
            reduced.append(_average(chunk))
        points = reduced
    return {
        "range": range_key,
        "interval": settings.metrics_interval,
        "count": len(points),
        "points": points,
    }


def _average(chunk: list[dict]) -> dict:
    def avg(key: str):
        values = [row[key] for row in chunk if row.get(key) is not None]
        return round(sum(values) / len(values), 2) if values else None

    return {
        "ts": chunk[-1]["ts"],
        "cpu_pct": avg("cpu_pct"),
        "mem_used": avg("mem_used"),
        "mem_total": chunk[-1]["mem_total"],
        "net_rx": avg("net_rx"),
        "net_tx": avg("net_tx"),
        "temp_c": avg("temp_c"),
        "disk_used": avg("disk_used"),
        "disk_total": chunk[-1]["disk_total"],
    }


def skip_first_seconds(collector: MetricsCollector | None) -> int:
    """CPU percentages are meaningless until the second sample."""
    if collector is None or collector.first_sample_at is None:
        return 0
    return max(0, int(collector.settings.metrics_interval * 2 - (time.time() - collector.first_sample_at)))
