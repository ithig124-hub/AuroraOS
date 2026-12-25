"""System self-check: the read-only answer to "is this server healthy?".

Every check here either reads the filesystem, opens the database, or looks at a
worker that is already running. Nothing mounts, writes to a device, restarts a
service or changes a setting, so the page can be opened as often as anyone
likes. A check that cannot be answered on this host says so — the helper on a
non-Linux development machine is `unavailable`, not "passing".
"""

from __future__ import annotations

import platform
import shutil
import sys
import tempfile
from pathlib import Path

from aurora_api import db
from aurora_api.config import APP_VERSION, Settings

from . import helper_client, platform_info

OK = "ok"
WARN = "warn"
ERROR = "error"
OFF = "off"
UNAVAILABLE = "unavailable"


def _writable(path: Path) -> tuple[bool, str]:
    """Answer by writing a probe file, not by reading permission bits."""
    try:
        path.mkdir(parents=True, exist_ok=True)
        handle = tempfile.NamedTemporaryFile(dir=path, prefix=".aurora-probe-", delete=False)
        handle.write(b"ok")
        handle.close()
        Path(handle.name).unlink(missing_ok=True)
        return True, "writable"
    except OSError as exc:
        return False, str(exc)[:160]


def _check(
    checks: list[dict], check_id: str, label: str, state: str, detail: str, hint: str = ""
) -> None:
    checks.append({"id": check_id, "label": label, "state": state, "detail": detail, "hint": hint})


def _space_check(checks: list[dict], check_id: str, label: str, path: Path, warn_pct: int) -> None:
    try:
        usage = shutil.disk_usage(path)
    except OSError as exc:
        _check(checks, check_id, label, UNAVAILABLE, f"Could not read free space: {exc}")
        return
    free_pct = usage.free / usage.total * 100 if usage.total else 0
    detail = f"{free_pct:.1f}% free ({usage.free / 1024**3:.1f} GB of {usage.total / 1024**3:.1f} GB)"
    state = ERROR if free_pct < 3 else WARN if free_pct < warn_pct else OK
    _check(checks, check_id, label, state, detail,
           "Free space or move something off the volume." if state != OK else "")


def run(
    settings: Settings,
    *,
    metrics=None,
    automation=None,
    notifier=None,
    low_space_pct: int = 10,
) -> dict:
    checks: list[dict] = []

    _check(
        checks, "host", "Host",
        OK,
        f"Aurora {APP_VERSION} on {platform.system()} {platform.release()}, Python {sys.version.split()[0]}",
        "" if settings.is_linux else "Mounting, service control and package changes need Linux.",
    )

    data_ok, data_detail = _writable(settings.data_dir)
    _check(checks, "data", "Data directory", OK if data_ok else ERROR,
           f"{settings.data_dir}: {data_detail}",
           "" if data_ok else "Aurora cannot write its own data directory; nothing else will work.")
    if data_ok:
        _space_check(checks, "data-space", "Space for Aurora's own data", settings.data_dir, low_space_pct)

    library_ok, library_detail = _writable(settings.library_root)
    _check(checks, "library", "Library", OK if library_ok else ERROR,
           f"{settings.library_root}: {library_detail}")
    if library_ok:
        _space_check(checks, "library-space", "Space on the library", settings.library_root, low_space_pct)

    backup_ok, backup_detail = _writable(settings.backup_root)
    _check(checks, "backups-dir", "Backup folder", OK if backup_ok else ERROR,
           f"{settings.backup_root}: {backup_detail}")

    try:
        with db.session(settings) as conn:
            applied = {
                row["version"] for row in conn.execute("SELECT version FROM schema_migrations").fetchall()
            }
        present = {path.name for path in settings.migrations_dir.glob("*.sql")}
        pending = sorted(present - applied)
        size = settings.db_path.stat().st_size if settings.db_path.exists() else 0
        state = WARN if pending else OK
        _check(
            checks, "database", "Database", state,
            f"{len(applied)} migrations applied, {size / 1024:.0f} KB"
            + (f", pending: {', '.join(pending)}" if pending else ""),
            "A pending migration is applied at the next start of the service." if pending else "",
        )
    except Exception as exc:  # noqa: BLE001 - a database that will not open is the finding
        _check(checks, "database", "Database", ERROR, f"{type(exc).__name__}: {exc}"[:160])

    report = platform_info.report()
    if not settings.is_linux:
        _check(checks, "helper", "Privileged helper", UNAVAILABLE,
               "Requires Linux; this host cannot mount devices or control services.")
    elif not report.get("helper_present"):
        _check(checks, "helper", "Privileged helper", ERROR,
               "The helper binary is not installed at its configured path.",
               "Run deploy/install.sh on the device.")
    elif not settings.helper_enabled:
        _check(checks, "helper", "Privileged helper", OFF,
               "Installed but disabled, so mounts and service actions are unavailable.",
               "Set AURORA_HELPER_ENABLED=1 for the service and restart it.")
    elif not helper_client.available():
        _check(checks, "helper", "Privileged helper", ERROR,
               f"The helper socket is missing at {helper_client.socket_path()}.",
               "Check that aurora-helper.service is running.")
    else:
        _check(checks, "helper", "Privileged helper", OK, "Socket present and reachable.")

    if metrics is None:
        _check(checks, "metrics", "Metrics collector", UNAVAILABLE, "Not running in this process.")
    else:
        alive = bool(getattr(metrics, "is_alive", lambda: False)())
        _check(checks, "metrics", "Metrics collector", OK if alive else ERROR,
               f"Sampling every {settings.metrics_interval}s" if alive else "The collector thread has stopped.")

    if automation is None:
        _check(checks, "automation", "Automation runner", UNAVAILABLE, "Not running in this process.")
    else:
        alive = bool(getattr(automation, "is_alive", lambda: False)())
        _check(checks, "automation", "Automation runner", OK if alive else ERROR,
               "Scheduled rules are being evaluated" if alive else "The automation thread has stopped.")

    try:
        from . import push

        push_state = push.status(settings, notifier)
    except Exception as exc:  # noqa: BLE001
        _check(checks, "push", "Phone push", WARN, f"Could not read its state: {exc}"[:160])
    else:
        if not push_state["enabled"]:
            _check(checks, "push", "Phone push", OFF, "Off; alerts stay on this device.")
        elif not push_state["url"]:
            _check(checks, "push", "Phone push", ERROR, "Enabled without a topic URL.",
                   "Add the ntfy topic URL in Settings.")
        elif push_state["last_error"]:
            _check(checks, "push", "Phone push", WARN,
                   f"Last delivery failed: {push_state['last_error']}",
                   "Check the topic URL and that this device can reach that host.")
        else:
            _check(checks, "push", "Phone push", OK,
                   f"On; {push_state['sent']} delivered this run.")

    if settings.is_linux:
        try:
            root_usage = shutil.disk_usage("/")
        except OSError:
            root_usage = None
        if root_usage and root_usage.total and root_usage.free / root_usage.total < 0.05:
            _check(checks, "root-space", "Root filesystem", WARN,
                   f"{root_usage.free / 1024**3:.1f} GB free on /.",
                   "A full root filesystem stops services before it stops Aurora.")

    counts = {state: 0 for state in (OK, WARN, ERROR, OFF, UNAVAILABLE)}
    for check in checks:
        counts[check["state"]] = counts.get(check["state"], 0) + 1
    return {
        "checks": checks,
        "counts": counts,
        "healthy": counts[ERROR] == 0,
        "checked_at": db.utcnow(),
    }
