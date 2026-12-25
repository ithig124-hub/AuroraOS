"""Xander: Aurora's assistant, with a snapshot instead of a shell.

Xander is deliberately narrow. It can read a snapshot of what Aurora already
knows — host, live metrics, storage state, notifications, recent audited
actions, running jobs — and it can talk. It cannot run a command, open a file,
mount a drive, delete anything or change a setting: there is no tool interface
here at all, so "ask before deleting" is answered by having no way to delete.
Every suggestion it makes names the Aurora page where the owner does the thing
themselves, with that page's own confirmation.

The model is optional. Without a key, Aurora reports that honestly and keeps
its briefing, which is assembled from real data and needs no model at all.
The key lives in the server environment, never in the database, the bundle,
an export or a log.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone

from aurora_api import db
from aurora_api.config import Settings

from . import command as command_service
from . import metrics as metrics_service
from . import platform_info
from . import storage as storage_service

MAX_MESSAGE = 2000
STORE_LIMIT = 200
MODEL_HISTORY = 16
REPLY_LIMIT = 4000
TIMEOUT = 30.0
TEXT_LIMIT = 6000
# llama.cpp's default port; Ollama's is 11434, which the owner can type in.
DEFAULT_LOCAL_URL = "http://127.0.0.1:8080/v1"
DISCOVER_TIMEOUT = 3.0

PERSONA = (
    "You are Xander, the assistant built into Aurora, a local-first home server "
    "on a small single-board computer. You are calm, concise and slightly witty: "
    "a competent engineer who does not perform enthusiasm. Reply in at most 120 "
    "words unless the owner asks for detail.\n"
    "You are given a snapshot of Aurora's real state as JSON. Use only what it "
    "says. If a value is null or marked unavailable, say it is unavailable; never "
    "guess a measurement, a drive name, a capacity or an error cause.\n"
    "You cannot run commands, read files, change settings, mount or delete "
    "anything. You may propose a note, task, idea or reminder, and you may name "
    "the page that does the rest; Aurora asks the owner to confirm a proposal, "
    "and nothing is written before that. Never say you did, and never pretend "
    "an action is queued or already done. "
    "When something needs doing, say what you would do and name the Aurora page "
    "where the owner can do it (Storage, Vault, Backups, Observatory, Settings, "
    "Automation, Devices). Suggest, do not instruct.\n"
    "Prefer plain language over jargon, and explain an error by what it means for "
    "the owner rather than by restating the log line."
)


class XanderError(RuntimeError):
    """A configuration or upstream problem, phrased for the page."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def is_local(base_url: str) -> bool:
    """True when the model runs beside Aurora, where an API key makes no sense.

    Ollama, llama.cpp and LM Studio all speak the same OpenAI-compatible shape
    on a loopback port and none of them wants a bearer token. Treating a local
    endpoint as configured is what makes "download a model and use it" a
    supported path rather than a half-configured one.
    """
    try:
        host = (urllib.parse.urlparse(base_url).hostname or "").lower()
    except ValueError:
        return False
    return host in {"localhost", "::1", "0.0.0.0"} or host.startswith("127.")


def model_config(settings: Settings) -> dict:
    """Where replies come from: the model chosen on the page, else the environment.

    The page's local model wins because it is the one the owner just chose; the
    environment stays the fallback, so an existing deployment behaves exactly as
    it did before this setting existed.
    """
    with db.session(settings) as conn:
        enabled = bool(db.get_setting(conn, "xander.local_enabled", False))
        url = str(db.get_setting(conn, "xander.local_url", DEFAULT_LOCAL_URL) or "").strip()
        name = str(db.get_setting(conn, "xander.local_model", "") or "").strip()

    if enabled and url:
        return {
            "base_url": url.rstrip("/"),
            "model": name or settings.xander_model,
            "key": "",
            "local": True,
            "source": "settings",
        }
    return {
        "base_url": settings.xander_base_url.rstrip("/"),
        "model": settings.xander_model,
        "key": (settings.xander_key or "").strip(),
        "local": is_local(settings.xander_base_url),
        "source": "environment",
    }


def readiness(settings: Settings) -> dict:
    cfg = model_config(settings)
    return {
        "ready": bool(cfg["key"]) or cfg["local"],
        "local": cfg["local"],
        "model": cfg["model"],
        "endpoint": cfg["base_url"],
        "source": cfg["source"],
    }


def discover(settings: Settings) -> dict:
    """Ask the model server what it can serve. Read-only, and never a guess.

    Only a local endpoint is probed. A hosted endpoint would need the owner's
    key to answer /models, and probing one on every page load would leak a
    request the owner did not ask for; sending a message tests that path.
    """
    cfg = model_config(settings)
    with db.session(settings) as conn:
        enabled = bool(db.get_setting(conn, "xander.local_enabled", False))
        url = str(db.get_setting(conn, "xander.local_url", DEFAULT_LOCAL_URL) or "")
        name = str(db.get_setting(conn, "xander.local_model", "") or "")

    result: dict = {
        "reachable": None,
        "reason": "",
        "advice": "",
        "models": [],
        "endpoint": cfg["base_url"],
        "configured_model": cfg["model"],
        "local": cfg["local"],
        "source": cfg["source"],
        "local_enabled": enabled,
        "local_url": url,
        "local_model": name,
        "checked_at": _utcnow(),
    }

    if not cfg["local"]:
        result["reason"] = (
            "This endpoint is a hosted model, so Aurora does not probe it here; "
            "send a message to test it."
        )
        return result

    request = urllib.request.Request(
        cfg["base_url"] + "/models",
        headers={"Accept": "application/json", "User-Agent": "Aurora/0.1 (Xander assistant)"},
    )
    try:
        with urllib.request.urlopen(request, timeout=DISCOVER_TIMEOUT) as response:
            data = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        result["reachable"] = False
        result["reason"] = f"The endpoint answered HTTP {exc.code} on /models."
        result["advice"] = "llama.cpp and Ollama expose /v1/models; check the URL ends in /v1."
        return result
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        result["reachable"] = False
        result["reason"] = (
            f"Nothing answered at {cfg['base_url']} within {DISCOVER_TIMEOUT:.0f} s: {exc}"
        )
        result["advice"] = (
            "Start the model server first. deploy/orange-pi/install-local-model.sh "
            "installs llama.cpp and a service that keeps it running."
        )
        return result
    except ValueError:
        result["reachable"] = False
        result["reason"] = "The endpoint answered with something that was not JSON."
        return result

    if not isinstance(data, dict):
        result["reachable"] = False
        result["reason"] = "The endpoint returned an unexpected document."
        return result

    models = [
        str(entry.get("id"))
        for entry in (data.get("data") or [])
        if isinstance(entry, dict) and entry.get("id")
    ]
    result["reachable"] = True
    result["models"] = models[:20]
    if not models:
        result["reason"] = "The endpoint answered but listed no models; load one first."
    elif cfg["model"] and cfg["model"] not in models:
        result["reason"] = (
            f"The endpoint is up, but it does not list {cfg['model']}. "
            "Pick one of the models below and save it."
        )
    return result


def snapshot(settings: Settings, runner=None) -> dict:
    """Everything Xander is allowed to see, gathered from Aurora's own sources."""
    metric_data = metrics_service.summary(settings, runner)
    sample = metric_data.get("sample") or {}
    try:
        storage_data = storage_service.summary(settings)
        volumes = [
            {
                "name": volume.get("display_name") or volume.get("name"),
                "state": volume.get("state"),
                "percent": volume.get("percent"),
                "read_only": bool(volume.get("read_only")),
                "size": volume.get("size"),
                "free": volume.get("free"),
            }
            for volume in (storage_data.get("volumes") or [])[:6]
        ]
        storage_view = {
            "available": bool(storage_data.get("available", True)),
            "count": storage_data.get("count", 0),
            "mounted": storage_data.get("mounted", 0),
            "reason": storage_data.get("reason", ""),
            "volumes": volumes,
        }
    except storage_service.StorageError as exc:
        storage_view = {"available": False, "count": 0, "mounted": 0, "reason": exc.message, "volumes": []}

    with db.session(settings) as conn:
        unread = conn.execute("SELECT COUNT(*) AS n FROM notifications WHERE read_at IS NULL").fetchone()["n"]
        notes = [
            dict(row)
            for row in conn.execute(
                "SELECT ts, level, title FROM notifications ORDER BY id DESC LIMIT 4"
            ).fetchall()
        ]
        recent = [
            dict(row)
            for row in conn.execute(
                "SELECT ts, action, target, outcome FROM audit_log ORDER BY id DESC LIMIT 5"
            ).fetchall()
        ]
        jobs = [
            dict(row)
            for row in conn.execute(
                "SELECT title, state, progress FROM jobs WHERE state IN ('queued','running') "
                "ORDER BY created_at DESC LIMIT 3"
            ).fetchall()
        ]
        owner = str(db.get_setting(conn, "general.owner_name", "") or "")
        site = str(db.get_setting(conn, "general.site_name", "Aurora") or "Aurora")

    report = platform_info.report()
    return {
        "site": site,
        "owner": owner,
        "host": {
            "name": report.get("hostname"),
            "os": report.get("os_name"),
            "machine": report.get("machine"),
            "cpu_count": report.get("cpu_count"),
        },
        "metrics": {
            "available": bool(metric_data.get("available")),
            "reason": metric_data.get("reason", ""),
            "cpu_pct": sample.get("cpu_pct"),
            "mem_pct": sample.get("mem_pct"),
            "mem_used": sample.get("mem_used"),
            "mem_total": sample.get("mem_total"),
            "temp_c": sample.get("temp_c"),
            "load1": sample.get("load1"),
            "uptime_s": sample.get("uptime_s"),
            "sampled_at": metric_data.get("sampled_at"),
        },
        "storage": storage_view,
        "notifications": {"unread": int(unread), "recent": notes},
        "activity": recent,
        "jobs": jobs,
    }


def _greeting() -> str:
    hour = datetime.now().hour
    if hour < 5:
        return "Still up"
    if hour < 12:
        return "Good morning"
    if hour < 18:
        return "Good afternoon"
    return "Good evening"


def briefing(snap: dict) -> dict:
    """A morning-paper summary built from real numbers, without a model."""
    metrics = snap.get("metrics") or {}
    storage = snap.get("storage") or {}
    owner = (snap.get("owner") or "").strip()
    facts: list[str] = []
    attention: list[str] = []
    parts: list[str] = []

    cpu = metrics.get("cpu_pct")
    memory = metrics.get("mem_pct")
    if metrics.get("available") and cpu is not None and memory is not None:
        parts.append(f"CPU {cpu:.0f}% and memory {memory:.0f}%")
        facts.append(f"CPU {cpu:.0f}%")
        facts.append(f"Memory {memory:.0f}%")
    else:
        parts.append("the metrics sampler has no reading yet")

    temperature = metrics.get("temp_c")
    if temperature is not None:
        facts.append(f"Board {temperature:.0f} °C")
        if temperature >= 80:
            attention.append(f"The board is running hot at {temperature:.0f} °C.")

    if storage.get("available") is False:
        parts.append(f"storage discovery is unavailable ({storage.get('reason') or 'no reason given'})")
    elif not storage.get("count"):
        parts.append("no drives are connected, so nothing is mounted")
    else:
        parts.append(f"{storage.get('mounted', 0)} of {storage.get('count', 0)} volumes mounted")
        facts.append(f"{storage.get('mounted', 0)}/{storage.get('count', 0)} volumes")
        for volume in storage.get("volumes") or []:
            percent = volume.get("percent")
            if percent is not None and percent >= 90:
                attention.append(
                    f"{volume.get('name') or 'A drive'} is {percent:.0f}% full — the Backups page can free space."
                )

    unread = int((snap.get("notifications") or {}).get("unread") or 0)
    if unread:
        parts.append(f"{unread} unread notification{'s' if unread != 1 else ''}")
        facts.append(f"{unread} unread")
        attention.append("Open the bell in the top bar to read what Aurora raised.")

    jobs = snap.get("jobs") or []
    if jobs:
        parts.append(f"{len(jobs)} job{'s' if len(jobs) != 1 else ''} running")
        facts.append(f"{len(jobs)} running job{'s' if len(jobs) != 1 else ''}")

    uptime = metrics.get("uptime_s")
    if uptime:
        days, rest = divmod(int(uptime), 86400)
        hours = rest // 3600
        facts.append(f"Up {days}d {hours}h" if days else f"Up {hours}h")

    text = f"{_greeting()}{', ' + owner if owner else ''}. Aurora is running: " + ", ".join(parts) + "."
    if not attention:
        text += " Nothing needs your attention right now."
    return {
        "text": text,
        "facts": facts,
        "attention": attention,
        "generated_at": _utcnow(),
    }


def history(settings: Settings, limit: int = 60) -> list[dict]:
    with db.session(settings) as conn:
        rows = conn.execute(
            "SELECT id, role, content, created_at FROM xander_messages ORDER BY id DESC LIMIT ?",
            (max(1, min(limit, STORE_LIMIT)),),
        ).fetchall()
    return [dict(row) for row in reversed(rows)]


def _append(conn, role: str, content: str) -> int:
    cursor = conn.execute(
        "INSERT INTO xander_messages(role, content, created_at) VALUES (?, ?, ?)",
        (role, content[:TEXT_LIMIT], _utcnow()),
    )
    conn.execute(
        "DELETE FROM xander_messages WHERE id NOT IN "
        "(SELECT id FROM xander_messages ORDER BY id DESC LIMIT ?)",
        (STORE_LIMIT,),
    )
    return int(cursor.lastrowid)


def clear(settings: Settings) -> int:
    with db.session(settings) as conn:
        removed = conn.execute("SELECT COUNT(*) AS n FROM xander_messages").fetchone()["n"]
        conn.execute("DELETE FROM xander_messages")
    return int(removed)


def _post(url: str, payload: dict, key: str) -> dict:
    body = json.dumps(payload).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": "Aurora/0.1 (Xander assistant)",
    }
    # A local server has no account to authenticate; sending an empty bearer
    # header would only make it look like a failed login.
    if key:
        headers["Authorization"] = f"Bearer {key}"
    request = urllib.request.Request(url, data=body, method="POST", headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            data = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            detail = exc.read().decode("utf-8", "replace")[:200]
        except Exception:  # noqa: BLE001 - the body is optional diagnostics
            detail = ""
        raise XanderError("upstream_error", f"The model endpoint answered HTTP {exc.code}. {detail}".strip()) from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise XanderError("unreachable", f"The model endpoint could not be reached: {exc}") from None
    except ValueError:
        raise XanderError("bad_response", "The model endpoint returned something that was not JSON.") from None
    if not isinstance(data, dict):
        raise XanderError("bad_response", "The model endpoint returned an unexpected document.")
    return data


def parse_reply(data: dict) -> str:
    choices = data.get("choices") or []
    if not choices:
        raise XanderError("bad_response", "The model answered without a message.")
    content = str(((choices[0] or {}).get("message") or {}).get("content") or "").strip()
    if not content:
        raise XanderError("bad_response", "The model returned an empty reply.")
    return content[:REPLY_LIMIT]


def ask(settings: Settings, runner, message: str) -> str:
    """Send one turn, store both sides, and return Xander's reply."""
    cfg = model_config(settings)
    if not cfg["key"] and not cfg["local"]:
        raise XanderError(
            "not_configured",
            "Xander has no model yet. On the Xander page, enable a local model and "
            "point it at llama.cpp or Ollama (http://127.0.0.1:8080/v1 or "
            "http://127.0.0.1:11434/v1); for a hosted model set AURORA_XANDER_KEY "
            "and AURORA_XANDER_BASE_URL. deploy/orange-pi/install-local-model.sh "
            "sets up the local one.",
        )
    text = (message or "").strip()
    if not text:
        raise XanderError("invalid_message", "Write a message first.")
    if len(text) > MAX_MESSAGE:
        raise XanderError("invalid_message", f"Keep a message under {MAX_MESSAGE} characters.")

    past = history(settings, MODEL_HISTORY)
    context = snapshot(settings, runner)
    messages = [
        {
            "role": "system",
            "content": PERSONA + "\n\nAurora snapshot (JSON):\n" + json.dumps(context, separators=(",", ":")),
        }
    ]
    messages.extend({"role": row["role"], "content": row["content"]} for row in past)
    messages.append({"role": "user", "content": text})

    data = _post(
        cfg["base_url"] + "/chat/completions",
        {
            "model": cfg["model"],
            "messages": messages,
            "temperature": 0.4,
            "max_tokens": 500,
        },
        cfg["key"],
    )
    reply = parse_reply(data)
    with db.session(settings) as conn:
        _append(conn, "user", text)
        _append(conn, "assistant", reply)
    return reply
