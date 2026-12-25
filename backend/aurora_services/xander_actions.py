"""What Xander can do besides talk: propose, navigate and explain.

Two kinds of turn live here, and both work with no model configured.

**Proposals.** "Remind me to call mum in two hours" becomes a *pending* row in
``xander_actions``: a one-sentence summary, the exact payload, an expiry and an
id. Nothing is written to the Notebook, the task list or the reminders until the
owner presses confirm, and only then is the result recorded. A cancelled or
expired proposal leaves the rest of the database untouched.

**Local answers.** "Take me to Storage" returns a navigation target the page
can follow. "What's wrong?" returns Azure's own plain-language diagnostics,
built from live readings rather than a guess.

Everything else falls through to the conversation, or to an honest refusal when
there is no model. That keeps the useful half of the assistant working on a
board with no key and no local model, without pretending the model exists.
"""

from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timedelta, timezone

from aurora_api import db
from aurora_api.config import Settings

from . import command as command_service

ACTION_KINDS = ("note", "reminder", "task", "idea")
ACTION_TTL = 900  # seconds a proposal stays confirmable
ACTION_LIMIT = 40

# Pages Xander may point at. The ids are the interface's own routes, so a
# navigation answer can never send the owner somewhere that does not exist.
NAVIGATION = [
    {"id": "home", "label": "Home", "words": ("home", "dashboard")},
    {"id": "command", "label": "Command centre", "words": ("command centre", "command center", "command")},
    {"id": "projects", "label": "Projects", "words": ("projects", "project")},
    {"id": "tasks", "label": "Tasks", "words": ("tasks", "task list", "todo", "to-do")},
    {"id": "ideas", "label": "Idea Vault", "words": ("ideas", "idea vault")},
    {"id": "timeline", "label": "Timeline", "words": ("timeline", "history")},
    {"id": "ambient", "label": "Ambient Mode", "words": ("ambient", "ambient mode")},
    {"id": "engineering", "label": "Engineering Lab", "words": ("engineering", "engineering lab", "lab")},
    {
        "id": "sports",
        "label": "Sports Centre",
        "words": ("sports", "sports centre", "sports center", "basketball"),
    },
    {"id": "music", "label": "Music Room", "words": ("music", "music room")},
    {"id": "notebook", "label": "Notebook", "words": ("notebook", "notes")},
    {"id": "vault", "label": "Vault", "words": ("vault", "files")},
    {"id": "storage", "label": "Storage", "words": ("storage", "drives", "devices")},
    {"id": "backups", "label": "Backups", "words": ("backups", "backup")},
    {"id": "apps", "label": "Apps", "words": ("apps", "app garden")},
    {"id": "observatory", "label": "Observatory", "words": ("observatory", "metrics", "logs")},
    {"id": "focus", "label": "Focus", "words": ("focus", "timer")},
    {"id": "utilities", "label": "Utilities", "words": ("utilities", "calculator")},
    {"id": "nature", "label": "Nature Studio", "words": ("nature", "appearance", "theme", "themes")},
    {"id": "settings", "label": "Settings", "words": ("settings", "preferences")},
    {"id": "daily", "label": "Daily", "words": ("daily",)},
    {"id": "start", "label": "Aether", "words": ("aether", "startpage")},
]

_DIAGNOSTIC_PHRASES = (
    "diagnose",
    "diagnostics",
    "what's wrong",
    "what is wrong",
    "anything wrong",
    "is anything broken",
    "anything broken",
    "anything failing",
    "is anything failing",
    "health check",
    "check the system",
    "plain language",
)


class ActionError(RuntimeError):
    """A refusal about a proposal, phrased for the page."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


def _utcnow() -> str:
    return db.utcnow()


def _utc_iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _action_id() -> str:
    return f"xact_{uuid.uuid4().hex[:12]}"


def _expiry() -> str:
    return _utc_iso(datetime.now(timezone.utc) + timedelta(seconds=ACTION_TTL))


def _action_view(row) -> dict:
    try:
        payload = json.loads(row["payload"] or "{}")
    except json.JSONDecodeError:
        payload = {}
    try:
        result = json.loads(row["result"] or "{}")
    except json.JSONDecodeError:
        result = {}
    return {
        "id": row["id"],
        "kind": row["kind"],
        "summary": row["summary"],
        "payload": payload,
        "state": row["state"],
        "result": result,
        "created_at": row["created_at"],
        "expires_at": row["expires_at"],
        "decided_at": row["decided_at"],
        "needs_confirmation": row["state"] == "pending",
    }


def _expire_actions(conn) -> None:
    conn.execute(
        "UPDATE xander_actions SET state = 'expired', decided_at = ? "
        "WHERE state = 'pending' AND expires_at < ?",
        (_utcnow(), _utcnow()),
    )


def _area(value: object) -> str:
    area = str(value or "personal").strip().lower()
    if area not in command_service.AREA_IDS:
        raise ActionError(
            400,
            "unknown_area",
            "Choose an area: " + ", ".join(item["label"] for item in command_service.AREAS) + ".",
        )
    return area


def _timestamp(value: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise ActionError(400, "missing_time", "A reminder needs a time.")
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        raise ActionError(400, "invalid_time", "That is not a time Aurora can read.") from None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return _utc_iso(parsed)


def _summary(kind: str, payload: dict) -> str:
    """One sentence the owner can read before saying yes."""
    if kind == "note":
        return f"Save a Notebook page called “{payload['title']}”."
    if kind == "reminder":
        when = payload["due_at"].replace("T", " ")[:16]
        return f"Set a reminder “{payload['text']}” for {when} UTC."
    if kind == "task":
        area = command_service.AREA_LABELS.get(payload.get("area", "personal"), "Personal")
        suffix = " as a high priority" if payload.get("priority") == "high" else ""
        return f"Add the task “{payload['title']}” to {area}{suffix}."
    if kind == "idea":
        return f"Put “{payload['title']}” in the Idea Vault."
    return "Do something Xander cannot name."


def _clean_payload(kind: str, payload: dict) -> dict:
    """Validate just enough to write an honest summary; the service re-checks."""
    if kind == "note":
        title = str(payload.get("title") or payload.get("text") or "").strip()
        body = str(payload.get("body") or "").strip()
        if not title:
            raise ActionError(400, "missing_title", "A note needs a title.")
        return {"title": title[:120], "body": body[: command_service.MAX_TEXT]}
    if kind == "reminder":
        text = str(payload.get("text") or payload.get("title") or "").strip()
        if not text:
            raise ActionError(400, "missing_text", "A reminder needs something to say.")
        when = _timestamp(str(payload.get("due_at") or ""))
        return {
            "text": text[:120],
            "due_at": when,
            "area": _area(payload.get("area") or "personal"),
        }
    if kind == "task":
        title = str(payload.get("title") or payload.get("text") or "").strip()
        if not title:
            raise ActionError(400, "missing_title", "A task needs a title.")
        return {
            "title": title[:120],
            "notes": str(payload.get("notes") or payload.get("body") or "")[: command_service.MAX_NOTES],
            "area": _area(payload.get("area") or "personal"),
            "priority": str(payload.get("priority") or "normal"),
            "project_id": str(payload.get("project_id") or ""),
        }
    if kind == "idea":
        title = str(payload.get("title") or payload.get("text") or "").strip()
        if not title:
            raise ActionError(400, "missing_title", "An idea needs a title.")
        return {
            "title": title[:120],
            "body": str(payload.get("body") or "")[: command_service.MAX_TEXT],
            "area": _area(payload.get("area") or "personal"),
        }
    raise ActionError(400, "unknown_action", "Xander can propose a note, task, idea or reminder.")


def propose_action(settings: Settings, *, kind: str, payload: dict) -> dict:
    """Record what Xander *would* do. Nothing else happens here."""
    kind_value = str(kind or "").strip().lower()
    if kind_value not in ACTION_KINDS:
        raise ActionError(400, "unknown_action", "Xander can propose a note, task, idea or reminder.")
    cleaned = _clean_payload(kind_value, payload or {})
    summary = _summary(kind_value, cleaned)
    action_id = _action_id()
    with db.session(settings) as conn:
        _expire_actions(conn)
        pending = conn.execute(
            "SELECT COUNT(*) AS n FROM xander_actions WHERE state = 'pending'"
        ).fetchone()["n"]
        if int(pending) >= ACTION_LIMIT:
            raise ActionError(
                409,
                "too_many_actions",
                "There are already plenty of proposals waiting. Confirm or cancel one first.",
            )
        conn.execute(
            "INSERT INTO xander_actions(id, kind, summary, payload, state, result, "
            "created_at, expires_at, decided_at) VALUES (?,?,?,?,'pending','{}',?,?,NULL)",
            (action_id, kind_value, summary, json.dumps(cleaned), _utcnow(), _expiry()),
        )
    return get_action(settings, action_id)


def get_action(settings: Settings, action_id: str) -> dict:
    with db.session(settings) as conn:
        _expire_actions(conn)
        row = conn.execute("SELECT * FROM xander_actions WHERE id = ?", (action_id,)).fetchone()
    if row is None:
        raise ActionError(404, "unknown_action", "That proposal no longer exists.")
    return _action_view(row)


def list_actions(settings: Settings, *, pending_only: bool = True) -> list[dict]:
    with db.session(settings) as conn:
        _expire_actions(conn)
        clause = "WHERE state = 'pending' " if pending_only else ""
        rows = conn.execute(
            f"SELECT * FROM xander_actions {clause}ORDER BY created_at DESC, id DESC LIMIT 20"
        ).fetchall()
    return [_action_view(row) for row in rows]


def _execute(settings: Settings, kind: str, payload: dict, actor: str) -> dict:
    if kind == "note":
        from . import notebook

        page = notebook.create_page(settings, title=payload["title"], actor=actor)
        body = payload.get("body") or ""
        if body:
            page = notebook.update_page(
                settings, page["id"], actor=actor, body=body, rev=page.get("rev")
            )
        return {
            "kind": "note",
            "page_id": page["id"],
            "title": page["title"],
            "href": f"#/notebook?page={page['id']}",
        }
    if kind == "reminder":
        reminder = command_service.create_reminder(
            settings,
            text=payload["text"],
            due_at=payload["due_at"],
            area=payload.get("area", "personal"),
            actor=actor,
        )
        return {"kind": "reminder", "reminder": reminder, "href": "#/timeline"}
    if kind == "task":
        task = command_service.create_task(
            settings,
            title=payload["title"],
            notes=payload.get("notes", ""),
            area=payload.get("area", "personal"),
            project_id=payload.get("project_id", ""),
            priority=payload.get("priority", "normal"),
            actor=actor,
        )
        return {"kind": "task", "task": task, "href": f"#/tasks?task={task['id']}"}
    if kind == "idea":
        idea = command_service.create_idea(
            settings,
            title=payload["title"],
            body=payload.get("body", ""),
            area=payload.get("area", "personal"),
            actor=actor,
        )
        return {"kind": "idea", "idea": idea, "href": f"#/ideas?idea={idea['id']}"}
    raise ActionError(400, "unknown_action", "That proposal cannot be carried out.")


def confirm_action(settings: Settings, action_id: str, *, actor: str = "local") -> dict:
    """Carry out a proposal the owner explicitly confirmed."""
    with db.session(settings) as conn:
        _expire_actions(conn)
        row = conn.execute("SELECT * FROM xander_actions WHERE id = ?", (action_id,)).fetchone()
        if row is None:
            raise ActionError(404, "unknown_action", "That proposal no longer exists.")
        if row["state"] != "pending":
            raise ActionError(
                409,
                "not_pending",
                {
                    "expired": "That proposal has expired. Ask Xander again.",
                    "cancelled": "That proposal was cancelled.",
                    "confirmed": "That proposal was already carried out.",
                }.get(row["state"], "That proposal is no longer waiting."),
            )
        payload = json.loads(row["payload"] or "{}")
        try:
            result = _execute(settings, row["kind"], payload, actor)
        except Exception as exc:  # noqa: BLE001 - a refusal belongs on the row
            status = getattr(exc, "status", 500)
            code = getattr(exc, "code", "action_failed")
            message = getattr(exc, "message", str(exc))
            conn.execute(
                "UPDATE xander_actions SET state = 'failed', result = ?, decided_at = ? WHERE id = ?",
                (json.dumps({"error": message}), _utcnow(), action_id),
            )
            raise ActionError(status, code, message) from None
        conn.execute(
            "UPDATE xander_actions SET state = 'confirmed', result = ?, decided_at = ? WHERE id = ?",
            (json.dumps(result), _utcnow(), action_id),
        )
        db.audit(conn, actor, "xander.action.confirm", action_id, "ok", row["summary"])
    return {"action": get_action(settings, action_id), "result": result}


def cancel_action(settings: Settings, action_id: str, *, actor: str = "local") -> dict:
    with db.session(settings) as conn:
        row = conn.execute("SELECT * FROM xander_actions WHERE id = ?", (action_id,)).fetchone()
        if row is None:
            raise ActionError(404, "unknown_action", "That proposal no longer exists.")
        if row["state"] == "pending":
            conn.execute(
                "UPDATE xander_actions SET state = 'cancelled', decided_at = ? WHERE id = ?",
                (_utcnow(), action_id),
            )
            db.audit(conn, actor, "xander.action.cancel", action_id, "ok", row["summary"])
    return {"action": get_action(settings, action_id)}


def record_turn(settings: Settings, text: str, reply: str) -> None:
    """Store both sides of a turn the local intents answered."""
    with db.session(settings) as conn:
        conn.execute(
            "INSERT INTO xander_messages(role, content, created_at) VALUES (?,?,?)",
            ("user", text[: command_service.MAX_TEXT], _utcnow()),
        )
        conn.execute(
            "INSERT INTO xander_messages(role, content, created_at) VALUES (?,?,?)",
            ("assistant", reply[: command_service.MAX_TEXT], _utcnow()),
        )
        conn.execute(
            "DELETE FROM xander_messages WHERE id NOT IN "
            "(SELECT id FROM xander_messages ORDER BY id DESC LIMIT 200)"
        )


def _parse_clock(hour_raw, minute_raw, meridiem, *, default: int) -> tuple[int, int]:
    try:
        hour = int(hour_raw) if hour_raw is not None else default
    except (TypeError, ValueError):
        hour = default
    minute = int(minute_raw) if minute_raw else 0
    if meridiem:
        mark = str(meridiem).lower()
        if mark == "pm" and hour < 12:
            hour += 12
        if mark == "am" and hour == 12:
            hour = 0
    return min(23, max(0, hour)), min(59, max(0, minute))


def _parse_reminder_due(body: str) -> tuple[str, str, str]:
    """Split "call mum in 2 hours" into text, ISO due time and a readable when."""
    text = body.strip()
    now = datetime.now().astimezone()
    due = now + timedelta(hours=1)
    label = due.strftime("%a %d %b, %H:%M")

    match = re.search(r"\s+in\s+(\d+)\s*(minutes?|mins?|hours?|hrs?|days?)\s*$", text, re.I)
    if match:
        amount = int(match.group(1))
        unit = match.group(2).lower()
        if unit.startswith("min"):
            due = now + timedelta(minutes=amount)
        elif unit.startswith(("hour", "hr")):
            due = now + timedelta(hours=amount)
        else:
            due = now + timedelta(days=amount)
        return text[: match.start()].strip(), _utc_iso(due), due.strftime("%a %d %b, %H:%M")

    match = re.search(r"\s+tomorrow(?:\s+at\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)?)?\s*$", text, re.I)
    if match:
        day = (now + timedelta(days=1)).date()
        hour, minute = _parse_clock(match.group(1), match.group(2), match.group(3), default=9)
        due = datetime(day.year, day.month, day.day, hour, minute).astimezone()
        return text[: match.start()].strip(), _utc_iso(due), due.strftime("%a %d %b, %H:%M")

    match = re.search(
        r"\s+(today|tonight)(?:\s+at\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)?)?\s*$", text, re.I
    )
    if match:
        default = 20 if match.group(1).lower() == "tonight" else 18
        hour, minute = _parse_clock(match.group(2), match.group(3), match.group(4), default=default)
        due = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if due <= now:
            due = due + timedelta(days=1)
        return text[: match.start()].strip(), _utc_iso(due), due.strftime("%a %d %b, %H:%M")

    match = re.search(r"\s+at\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\s*$", text, re.I)
    if match:
        hour, minute = _parse_clock(match.group(1), match.group(2), match.group(3), default=9)
        due = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if due <= now:
            due = due + timedelta(days=1)
        return text[: match.start()].strip(), _utc_iso(due), due.strftime("%a %d %b, %H:%M")

    return text, _utc_iso(due), label


def _navigation(text: str) -> dict | None:
    match = re.match(
        r"^(?:please\s+)?(?:open|go\s+to|goto|take\s+me\s+to|show\s+me|switch\s+to|jump\s+to)\s+"
        r"(?:the\s+)?([a-z0-9 _-]+?)(?:\s+(?:page|tab|section))?\s*[.!]?$",
        text.strip(),
        re.I,
    )
    if not match:
        return None
    target = match.group(1).strip().lower()
    for entry in NAVIGATION:
        if target in entry["words"]:
            return {"id": entry["id"], "label": entry["label"]}
    return None


def local_turn(settings: Settings, text: str) -> dict | None:
    """Answer a few everyday requests with no model at all.

    These are the sentences Xander must handle on a machine with no key and no
    local model: write it down, remind me, add a task, capture an idea, take me
    somewhere, and say what is wrong in plain language. Anything it cannot work
    out returns None and falls through to the model — or to the honest "no model
    configured" refusal, which is the existing behaviour.
    """
    message = (text or "").strip()
    if not message:
        return None
    lower = message.lower()

    def proposed(kind: str, payload: dict, reply: str) -> dict:
        action = propose_action(settings, kind=kind, payload=payload)
        return {"reply": reply, "navigation": None, "action": action}

    reminder = re.match(r"^(?:please\s+)?remind\s+me\s+(?:to|about|that)\s+(.+)$", message, re.I)
    if reminder:
        body, due_at, label = _parse_reminder_due(reminder.group(1))
        if body:
            return proposed(
                "reminder",
                {"text": body, "due_at": due_at},
                f"I can remind you to {body} — {label}. Nothing is saved until you confirm it.",
            )

    note = re.match(
        r"^(?:please\s+)?(?:add|save|make|write|create)\s+(?:a\s+|an\s+)?note"
        r"(?:\s+(?:that|saying|about|for))?\s*[:\-]?\s*(.+)$",
        message,
        re.I,
    ) or re.match(r"^note\s*[:\-]\s*(.+)$", message, re.I)
    if note:
        body = note.group(1).strip()
        title = body.splitlines()[0][:120]
        return proposed(
            "note",
            {"title": title, "body": body},
            f"I can save that as a Notebook page called “{title}”. Confirm and it is written.",
        )

    task = re.match(
        r"^(?:please\s+)?(?:add|create|make)\s+(?:a\s+|an\s+)?(?:task|to-?do)"
        r"(?:\s+(?:to|that|for|called))?\s*[:\-]?\s*(.+)$",
        message,
        re.I,
    ) or re.match(r"^(?:task|todo|to-do)\s*[:\-]\s*(.+)$", message, re.I)
    if task:
        body = task.group(1).strip()
        title = body.splitlines()[0][:120]
        return proposed(
            "task",
            {"title": title, "area": "personal"},
            f"I can add “{title}” to your Personal tasks. Confirm and it goes on the list.",
        )

    idea = re.match(
        r"^(?:please\s+)?(?:add|save|capture|record)\s+(?:an?\s+)?idea"
        r"(?:\s+(?:that|about|for))?\s*[:\-]?\s*(.+)$",
        message,
        re.I,
    ) or re.match(r"^idea\s*[:\-]\s*(.+)$", message, re.I)
    if idea:
        body = idea.group(1).strip()
        title = body.splitlines()[0][:120]
        return proposed(
            "idea",
            {"title": title, "body": body},
            f"I can put “{title}” in the Idea Vault. Confirm and it is captured.",
        )

    navigation = _navigation(message)
    if navigation:
        return {"reply": f"Opening {navigation['label']}.", "navigation": navigation, "action": None}

    if any(phrase in lower for phrase in _DIAGNOSTIC_PHRASES):
        report = command_service.diagnostics(settings)
        lines = [report["summary"]]
        for item in report["items"][:4]:
            if item["level"] == "ok":
                continue
            lines.append(f"• {item['title']} — {item['detail']}")
        return {
            "reply": "\n".join(lines),
            "navigation": None,
            "action": None,
            "diagnostics": report,
        }
    return None
