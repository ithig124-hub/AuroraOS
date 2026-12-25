"""Automation: explicit, inspectable rules.

Only a small set of actions exists, and each one calls an existing service that
already validates its own inputs. Rules never contain shell commands. Webhooks
are opt-in and off by default because they send data off the device.
"""

from __future__ import annotations

import json
import threading
import time
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone

from aurora_api import db
from aurora_api.config import Settings

from . import apps, backups, files, helper_client, jobs

KINDS = {
    "backup": "Create a backup of selected locations",
    "backup-verify": "Re-check the newest backup archive and warn if it cannot be read",
    "backup-rehearse": "Extract a sample of the newest archive to prove it really restores",
    "space-check": "Warn when the library volume is nearly full",
    "trash-cleanup": "Permanently empty recycle bins",
    "service-restart": "Restart an allowlisted service that has stopped",
    "webhook": "POST a small status summary to your own endpoint (opt-in)",
}
MIN_INTERVAL = 5


class AutomationError(ValueError):
    pass


def list_rules(settings: Settings) -> list[dict]:
    with db.session(settings) as conn:
        rows = conn.execute("SELECT * FROM automation_rules ORDER BY created_at").fetchall()
    return [_rule(row) for row in rows]


def _rule(row) -> dict:
    data = dict(row)
    data["config"] = json.loads(data.get("config") or "{}")
    data["enabled"] = bool(data["enabled"])
    data["due_at"] = _due_at(data)
    return data


def _due_at(rule: dict) -> str | None:
    if not rule.get("last_run_at"):
        return None
    try:
        last = datetime.strptime(rule["last_run_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    return time.strftime(
        "%Y-%m-%dT%H:%M:%SZ",
        time.gmtime(last.timestamp() + rule["interval_min"] * 60),
    )


def save_rule(settings: Settings, payload: dict, actor: str) -> dict:
    kind = payload.get("kind")
    if kind not in KINDS:
        raise AutomationError("Unknown automation kind.")
    interval = int(payload.get("interval_min") or 60)
    if interval < MIN_INTERVAL:
        raise AutomationError(f"Minimum interval is {MIN_INTERVAL} minutes.")
    name = (payload.get("name") or "").strip()[:80] or KINDS[kind]
    config = payload.get("config") or {}
    if not isinstance(config, dict):
        raise AutomationError("Config must be an object.")
    config = _validate_config(settings, kind, config)
    rule_id = payload.get("id") or uuid.uuid4().hex[:12]
    now = db.utcnow()
    with db.session(settings) as conn:
        conn.execute(
            "INSERT INTO automation_rules(id, name, kind, interval_min, enabled, config, created_at) "
            "VALUES (?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET name=excluded.name, "
            "kind=excluded.kind, interval_min=excluded.interval_min, enabled=excluded.enabled, "
            "config=excluded.config",
            (rule_id, name, kind, interval, 1 if payload.get("enabled", True) else 0,
             json.dumps(config), now),
        )
        db.audit(conn, actor, "automation.save", rule_id, detail=f"{kind} every {interval}m")
    row = next(r for r in list_rules(settings) if r["id"] == rule_id)
    return row


def _validate_config(settings: Settings, kind: str, config: dict) -> dict:
    if kind == "backup":
        root_ids = config.get("root_ids") or ["library"]
        if not isinstance(root_ids, list) or not root_ids:
            raise AutomationError("Choose at least one location to back up.")
        for root_id in root_ids:
            files.get_root(settings, str(root_id))
        destination = str(config.get("destination_id") or "local")
        backups.destination_path(settings, destination)
        return {"root_ids": root_ids, "destination_id": destination,
                "label": str(config.get("label") or "Scheduled backup")[:60]}
    if kind == "service-restart":
        app_id = str(config.get("app_id") or "")
        item = apps.get_item(app_id)  # raises KeyError for unknown ids
        if not item["unit"]:
            raise AutomationError("That catalogue item has no service to restart.")
        return {"app_id": app_id}
    if kind == "webhook":
        with db.session(settings) as conn:
            allowed = bool(db.get_setting(conn, "automation.webhooks_enabled", False))
        if not allowed:
            raise AutomationError("Webhooks are disabled. Enable them in Settings first.")
        url = str(config.get("url") or "")
        parsed = urllib.parse.urlparse(url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise AutomationError("Webhook URL must be an http(s) URL.")
        if parsed.hostname in {"localhost", "127.0.0.1", "::1", "0.0.0.0"}:
            raise AutomationError("Webhook URL must not target this device.")
        return {"url": url}
    return {}


def delete_rule(settings: Settings, rule_id: str, actor: str) -> dict:
    with db.session(settings) as conn:
        conn.execute("DELETE FROM automation_rules WHERE id = ?", (rule_id,))
        db.audit(conn, actor, "automation.delete", rule_id)
    return {"deleted": rule_id}


def run_rule(settings: Settings, manager: jobs.JobManager, rule: dict, actor: str = "automation") -> dict:
    kind = rule["kind"]
    config = rule["config"]
    outcome = "ok"
    detail = ""
    try:
        if kind == "backup":
            job_id = backups.create(
                settings, manager,
                label=config.get("label", "Scheduled backup"),
                root_ids=config.get("root_ids", ["library"]),
                destination_id=config.get("destination_id", "local"),
                actor=actor,
            )
            detail = f"queued job {job_id}"
        elif kind == "backup-verify":
            # An archive nobody has read since it was written is a hope, not a
            # backup. This re-checks the newest one on a schedule, so a drive
            # quietly corrupting its own data is noticed while the older
            # archives are still good.
            items = backups.list_backups(settings, 1)
            if not items:
                raise RuntimeError("There is no backup to verify yet.")
            newest = items[0]
            if not newest["exists"]:
                raise RuntimeError(f"The archive for '{newest['label']}' is no longer on disk.")
            result = backups.verify(settings, newest["id"], actor)
            detail = (
                f"{newest['label']}: {result['members']} members, checksum "
                f"{'ok' if result['checksum_ok'] else 'MISMATCH'}, "
                f"archive {'readable' if result['readable'] else 'UNREADABLE'}"
            )
            if not (result["checksum_ok"] and result["readable"]):
                outcome = "error"
        elif kind == "backup-rehearse":
            # Verification compares bytes with a checksum written at creation
            # time. Extracting a sample is the only check that proves the
            # archive still produces files, which is what a restore needs.
            items = backups.list_backups(settings, 1)
            if not items:
                raise RuntimeError("There is no backup to rehearse yet.")
            newest = items[0]
            report = backups.rehearse(settings, newest["id"], actor)
            detail = (
                f"{newest['label']}: checked {report['checked']} of {report['total']} files, "
                f"{'conforms' if report['conforms'] else 'FAILED'} — {report['detail']}"
            )
            if not report["conforms"]:
                outcome = "error"
        elif kind == "space-check":
            import shutil

            usage = shutil.disk_usage(settings.library_root)
            pct = usage.free / usage.total * 100 if usage.total else 0
            with db.session(settings) as conn:
                if pct < 10:
                    db.insert_notification(
                        conn, "warning", "Scheduled check: storage is low",
                        f"{pct:.1f}% free ({usage.free / 1024**3:.1f} GB).",
                        source="automation", dedupe_key="low-storage",
                    )
            detail = f"{pct:.1f}% free"
        elif kind == "trash-cleanup":
            removed = 0
            for root in files.roots(settings):
                removed += files.empty_trash(settings, root.id, actor)["removed"]
            detail = f"{removed} recycle entries removed"
        elif kind == "service-restart":
            item = apps.get_item(config.get("app_id", ""))
            reply = helper_client.call(
                settings,
                {"action": "service.action", "params": {"unit": item["unit"], "action": "restart"}},
                timeout=90,
            )
            if not reply.get("ok"):
                raise RuntimeError((reply.get("error") or {}).get("message", "restart failed"))
            detail = f"restarted {item['unit']}"
        elif kind == "webhook":
            body = json.dumps({
                "source": "aurora",
                "rule": rule["name"],
                "sent_at": db.utcnow(),
                "host": __import__("platform").node(),
            }).encode("utf-8")
            request = urllib.request.Request(
                config["url"], data=body, method="POST",
                headers={"Content-Type": "application/json", "User-Agent": "Aurora/0.1"},
            )
            with urllib.request.urlopen(request, timeout=8) as response:  # noqa: S310 - validated http(s)
                detail = f"HTTP {response.status}"
    except Exception as exc:
        outcome = "error"
        detail = f"{type(exc).__name__}: {exc}"
    with db.session(settings) as conn:
        conn.execute(
            "UPDATE automation_rules SET last_run_at=?, last_outcome=? WHERE id=?",
            (db.utcnow(), f"{outcome}: {detail}"[:200], rule["id"]),
        )
        if outcome == "error":
            db.insert_notification(
                conn, "warning", f"Automation failed · {rule['name']}", detail[:300],
                source="automation", dedupe_key=f"automation-{rule['id']}",
            )
    return {"outcome": outcome, "detail": detail}


class AutomationRunner(threading.Thread):
    def __init__(self, settings: Settings, manager: jobs.JobManager):
        super().__init__(name="aurora-automation", daemon=True)
        self.settings = settings
        self.manager = manager
        self._stop = threading.Event()

    def stop(self) -> None:
        self._stop.set()

    def run(self) -> None:
        while not self._stop.wait(30):
            try:
                self.tick()
            except Exception as exc:
                print(f"[aurora] automation tick failed: {exc}")

    def tick(self) -> None:
        now = time.time()
        for rule in list_rules(self.settings):
            if not rule["enabled"]:
                continue
            last = rule.get("last_run_at")
            if last:
                try:
                    then = datetime.strptime(last, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
                    if now - then.timestamp() < rule["interval_min"] * 60:
                        continue
                except ValueError:
                    pass
            run_rule(self.settings, self.manager, rule)


def seed_defaults(settings: Settings) -> None:
    """Create the two rules every new installation benefits from."""
    with db.session(settings) as conn:
        count = conn.execute("SELECT COUNT(*) AS n FROM automation_rules").fetchone()["n"]
    if count:
        return
    now = db.utcnow()
    with db.session(settings) as conn:
        conn.executemany(
            "INSERT INTO automation_rules(id, name, kind, interval_min, enabled, config, created_at) "
            "VALUES (?,?,?,?,?,?,?)",
            [
                ("space-watch", "Low storage watch", "space-check", 60, 1, "{}", now),
                ("nightly-backup", "Nightly library backup", "backup", 1440, 0,
                 json.dumps({"root_ids": ["library"], "destination_id": "local",
                             "label": "Nightly library"}), now),
            ],
        )
