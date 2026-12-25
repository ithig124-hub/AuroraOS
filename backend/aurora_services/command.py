"""The command centre: projects, tasks, ideas, timeline and reminders.

Aurora's other pages look after the machine. This one looks after the work the
machine exists for: what is being built, what is due, what was only an idea at
2am, and what happened along the way. Every value here comes from this device's
SQLite file. There is no seed row, no sample project and no invented progress:
an empty database is reported as an empty list and the interface says so.

Two rules run through the module:

* **Derived beats declared.** A project's progress is computed from its
  milestones whenever it has any; the stored number is only used for a project
  with no milestones. The answer includes ``progress_source`` so the page can
  say which one it is showing.
* **Consequential writes ask first.** Deleting anything and promoting an idea
  into a project require ``confirm=True`` at the service and the route, and the
  actor is written to the audit log. Xander never calls these directly: it
  proposes an action and the owner confirms it.
"""

from __future__ import annotations

import json
import re
import uuid
from datetime import date, datetime, timedelta, timezone

from aurora_api import db
from aurora_api.config import Settings

AREAS = [
    {"id": "school", "label": "School", "note": "Coursework, revision and deadlines"},
    {"id": "engineering", "label": "Engineering", "note": "Builds, repairs and systems"},
    {"id": "personal", "label": "Personal", "note": "Everything outside the other four"},
    {"id": "basketball", "label": "Basketball", "note": "Training, games and recovery"},
    {"id": "music", "label": "Music", "note": "Practice, writing and recording"},
]
AREA_IDS = {area["id"] for area in AREAS}
AREA_LABELS = {area["id"]: area["label"] for area in AREAS}

PROJECT_STATUSES = ("planning", "active", "paused", "done", "archived")
PROJECT_STATUS_LABELS = {
    "planning": "Planning",
    "active": "Active",
    "paused": "Paused",
    "done": "Done",
    "archived": "Archived",
}
TASK_PRIORITIES = ("low", "normal", "high")
IDEA_STATUSES = ("seed", "growing", "parked", "shipped")
IDEA_STATUS_LABELS = {
    "seed": "Seed",
    "growing": "Growing",
    "parked": "Parked",
    "shipped": "Shipped",
}
TIMELINE_KINDS = ("note", "project", "milestone", "task", "idea", "reminder", "session", "system")
CAPTURE_KINDS = ("note", "task", "idea", "reminder", "timeline")

MAX_NAME = 120
MAX_TEXT = 4000
MAX_NOTES = 2000
MAX_TAGS = 6
MAX_TAG = 24
MAX_PROJECTS = 500
MAX_TASKS = 2000
MAX_IDEAS = 1000


class CommandError(RuntimeError):
    """A refusal phrased for the page, with an HTTP status of its own."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


# ---------------------------------------------------------------- validation


def _now() -> str:
    return db.utcnow()


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def _text(value: object, field: str, *, limit: int = MAX_TEXT, required: bool = True) -> str:
    text = str(value or "").strip()
    if required and not text:
        raise CommandError(400, f"missing_{field}", f"Add a {field.replace('_', ' ')} first.")
    if len(text) > limit:
        raise CommandError(400, "too_long", f"Keep the {field.replace('_', ' ')} under {limit} characters.")
    return text


def _area(value: object) -> str:
    area = str(value or "personal").strip().lower()
    if area not in AREA_IDS:
        raise CommandError(
            400,
            "unknown_area",
            "Choose an area: " + ", ".join(area["label"] for area in AREAS) + ".",
        )
    return area


def _day(value: object, field: str) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    try:
        date.fromisoformat(text)
    except ValueError:
        raise CommandError(400, "invalid_date", f"{field.replace('_', ' ').title()} must look like 2026-11-08.") from None
    return text


def _timestamp(value: object, field: str = "due") -> str:
    """Accept a full ISO timestamp, or a date meaning that day at 09:00 UTC."""
    text = str(value or "").strip()
    if not text:
        raise CommandError(400, f"missing_{field}", "A reminder needs a time.")
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        raise CommandError(400, "invalid_time", "That is not a time Aurora can read.") from None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _tags(value: object) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        items = re.split(r"[,\n]", value)
    elif isinstance(value, (list, tuple)):
        items = list(value)
    else:
        raise CommandError(400, "invalid_tags", "Tags must be a list or a comma-separated line.")
    cleaned: list[str] = []
    for item in items:
        tag = str(item or "").strip()[:MAX_TAG]
        if tag and tag.lower() not in {existing.lower() for existing in cleaned}:
            cleaned.append(tag)
    if len(cleaned) > MAX_TAGS:
        raise CommandError(400, "too_many_tags", f"Keep an idea to {MAX_TAGS} tags.")
    return cleaned


def _bool(value: object) -> bool:
    return value is True or str(value).strip().lower() in {"1", "true", "yes", "on"}


def _progress_value(value: object) -> int:
    try:
        number = int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        raise CommandError(400, "invalid_progress", "Progress is a whole number from 0 to 100.") from None
    if number < 0 or number > 100:
        raise CommandError(400, "invalid_progress", "Progress is a whole number from 0 to 100.")
    return number


# ---------------------------------------------------------------- timeline


def _log(
    conn,
    kind: str,
    title: str,
    *,
    body: str = "",
    area: str = "",
    project_id: str = "",
    source: str = "command",
    ts: str | None = None,
) -> None:
    """Record one thing that happened, so the Personal Timeline is real.

    The timeline is not a second copy of the other tables: it records events as
    they occur. Deleting a project therefore does not erase the fact that it
    existed, which is the point of a timeline.
    """
    conn.execute(
        "INSERT INTO timeline_events(id, ts, kind, title, body, area, project_id, source, created_at) "
        "VALUES (?,?,?,?,?,?,?,?,?)",
        (
            _new_id("tl"),
            ts or _now(),
            kind if kind in TIMELINE_KINDS else "note",
            str(title)[:MAX_NAME],
            str(body)[:MAX_TEXT],
            area if area in AREA_IDS else "",
            project_id or "",
            source,
            _now(),
        ),
    )


def list_events(
    settings: Settings,
    *,
    limit: int = 60,
    before: str = "",
    area: str = "",
    project_id: str = "",
) -> list[dict]:
    limit = max(1, min(int(limit), 200))
    where = []
    params: list[object] = []
    if before:
        where.append("ts < ?")
        params.append(before)
    if area:
        where.append("area = ?")
        params.append(_area(area))
    if project_id:
        where.append("project_id = ?")
        params.append(project_id)
    clause = f"WHERE {' AND '.join(where)} " if where else ""
    with db.session(settings) as conn:
        rows = conn.execute(
            "SELECT id, ts, kind, title, body, area, project_id, source FROM timeline_events "
            f"{clause}ORDER BY ts DESC, rowid DESC LIMIT ?",
            (*params, limit),
        ).fetchall()
    return [dict(row) for row in rows]


def add_event(
    settings: Settings,
    *,
    title: str,
    body: str = "",
    kind: str = "note",
    area: str = "",
    project_id: str = "",
    ts: str = "",
    actor: str = "local",
) -> dict:
    headline = _text(title, "title", limit=MAX_NAME)
    detail = _text(body, "body", limit=MAX_TEXT, required=False)
    kind = str(kind or "note").strip().lower()
    if kind not in TIMELINE_KINDS:
        raise CommandError(400, "unknown_kind", "That is not a timeline kind.")
    area_id = _area(area) if area else ""
    with db.session(settings) as conn:
        if project_id and conn.execute("SELECT 1 FROM projects WHERE id = ?", (project_id,)).fetchone() is None:
            raise CommandError(404, "unknown_project", "That project no longer exists.")
        event_id = _new_id("tl")
        when = _timestamp(ts) if ts else _now()
        conn.execute(
            "INSERT INTO timeline_events(id, ts, kind, title, body, area, project_id, source, created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (event_id, when, kind, headline, detail, area_id, project_id, "manual", _now()),
        )
        db.audit(conn, actor, "command.timeline.add", event_id, "ok", f"kind={kind}")
        row = conn.execute("SELECT * FROM timeline_events WHERE id = ?", (event_id,)).fetchone()
    return dict(row)


def delete_event(settings: Settings, event_id: str, *, confirm: bool, actor: str = "local") -> dict:
    if not confirm:
        raise CommandError(400, "confirmation_required", "Deleting a timeline entry must be confirmed.")
    with db.session(settings) as conn:
        row = conn.execute("SELECT * FROM timeline_events WHERE id = ?", (event_id,)).fetchone()
        if row is None:
            raise CommandError(404, "unknown_event", "That timeline entry no longer exists.")
        if row["source"] != "manual":
            raise CommandError(
                409,
                "generated_event",
                "That entry was written by Aurora when something happened, so it stays. Only entries you typed can be deleted.",
            )
        conn.execute("DELETE FROM timeline_events WHERE id = ?", (event_id,))
        db.audit(conn, actor, "command.timeline.delete", event_id, "ok", row["title"])
    return {"deleted": event_id}


# ---------------------------------------------------------------- projects


def _progress(status: str, manual: int, milestones: list[dict]) -> tuple[int, str]:
    if status == "done":
        return 100, "status"
    if milestones:
        done = sum(1 for milestone in milestones if milestone["done_at"])
        return round(done * 100 / len(milestones)), "milestones"
    return max(0, min(100, int(manual))), "manual"


def _project(conn, row) -> dict:
    project_id = row["id"]
    milestones = [
        dict(milestone)
        for milestone in conn.execute(
            "SELECT id, title, due_date, done_at, position FROM project_milestones "
            "WHERE project_id = ? ORDER BY position, created_at",
            (project_id,),
        ).fetchall()
    ]
    updates = [
        dict(update)
        for update in conn.execute(
            "SELECT id, ts, body, actor FROM project_updates WHERE project_id = ? "
            "ORDER BY id DESC LIMIT 20",
            (project_id,),
        ).fetchall()
    ]
    counts = conn.execute(
        "SELECT COUNT(*) AS total, SUM(CASE WHEN done_at IS NULL THEN 1 ELSE 0 END) AS open "
        "FROM tasks WHERE project_id = ?",
        (project_id,),
    ).fetchone()
    progress, source = _progress(row["status"], row["progress"], milestones)
    today = date.today().isoformat()
    next_milestone = next((item for item in milestones if not item["done_at"]), None)
    return {
        "id": project_id,
        "name": row["name"],
        "area": row["area"],
        "area_label": AREA_LABELS.get(row["area"], row["area"]),
        "summary": row["summary"],
        "status": row["status"],
        "status_label": PROJECT_STATUS_LABELS.get(row["status"], row["status"]),
        "progress": progress,
        "progress_source": source,
        "manual_progress": row["progress"],
        "start_date": row["start_date"],
        "target_date": row["target_date"],
        "pinned": bool(row["pinned"]),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "milestones": milestones,
        "milestone_count": len(milestones),
        "milestones_done": sum(1 for item in milestones if item["done_at"]),
        "updates": updates,
        "tasks": {"total": int(counts["total"] or 0), "open": int(counts["open"] or 0)},
        "next_milestone": next_milestone,
        "overdue": bool(
            row["target_date"]
            and row["target_date"] < today
            and row["status"] not in {"done", "archived"}
        ),
        "overdue_milestones": [
            item
            for item in milestones
            if not item["done_at"] and item["due_date"] and item["due_date"] < today
        ],
    }


def _project_row(conn, project_id: str):
    if not project_id:
        raise CommandError(404, "unknown_project", "That project no longer exists.")
    row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
    if row is None:
        raise CommandError(404, "unknown_project", "That project no longer exists.")
    return row


def get_project(settings: Settings, project_id: str) -> dict:
    with db.session(settings) as conn:
        return _project(conn, _project_row(conn, project_id))


def list_projects(
    settings: Settings,
    *,
    area: str = "",
    status: str = "",
    include_archived: bool = False,
) -> list[dict]:
    where: list[str] = []
    params: list[object] = []
    if area:
        where.append("area = ?")
        params.append(_area(area))
    if status:
        status_value = str(status).strip().lower()
        if status_value not in PROJECT_STATUSES:
            raise CommandError(400, "unknown_status", "That is not a project status.")
        where.append("status = ?")
        params.append(status_value)
    elif not include_archived:
        where.append("status != 'archived'")
    clause = f"WHERE {' AND '.join(where)} " if where else ""
    with db.session(settings) as conn:
        rows = conn.execute(
            "SELECT * FROM projects "
            f"{clause}ORDER BY pinned DESC, CASE status "
            "WHEN 'active' THEN 0 WHEN 'planning' THEN 1 WHEN 'paused' THEN 2 "
            "WHEN 'done' THEN 3 ELSE 4 END, updated_at DESC",
            params,
        ).fetchall()
        return [_project(conn, row) for row in rows]


def create_project(
    settings: Settings,
    *,
    name: str,
    area: str = "personal",
    summary: str = "",
    status: str = "active",
    start_date: str = "",
    target_date: str = "",
    progress: int = 0,
    actor: str = "local",
) -> dict:
    title = _text(name, "name", limit=MAX_NAME)
    area_id = _area(area)
    body = _text(summary, "summary", limit=MAX_TEXT, required=False)
    status_value = str(status or "active").strip().lower()
    if status_value not in PROJECT_STATUSES:
        raise CommandError(400, "unknown_status", "That is not a project status.")
    start = _day(start_date, "start_date")
    target = _day(target_date, "target_date")
    if start and target and target < start:
        raise CommandError(400, "invalid_dates", "The target date is before the start date.")
    progress_value = _progress_value(progress)
    now = _now()
    project_id = _new_id("prj")
    with db.session(settings) as conn:
        count = conn.execute("SELECT COUNT(*) AS n FROM projects").fetchone()["n"]
        if count >= MAX_PROJECTS:
            raise CommandError(409, "too_many_projects", f"Aurora holds at most {MAX_PROJECTS} projects.")
        conn.execute(
            "INSERT INTO projects(id, name, area, summary, status, progress, start_date, target_date, "
            "pinned, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (
                project_id,
                title,
                area_id,
                body,
                status_value,
                progress_value,
                start or None,
                target or None,
                0,
                now,
                now,
            ),
        )
        _log(
            conn,
            "project",
            f"Started “{title}”",
            body=body,
            area=area_id,
            project_id=project_id,
        )
        db.audit(conn, actor, "command.project.create", project_id, "ok", f"name={title!r} area={area_id}")
        return _project(conn, _project_row(conn, project_id))


def update_project(
    settings: Settings,
    project_id: str,
    *,
    name: str | None = None,
    area: str | None = None,
    summary: str | None = None,
    status: str | None = None,
    start_date: str | None = None,
    target_date: str | None = None,
    progress: int | None = None,
    pinned: bool | None = None,
    actor: str = "local",
) -> dict:
    with db.session(settings) as conn:
        row = _project_row(conn, project_id)
        fields: dict[str, object] = {}
        if name is not None:
            fields["name"] = _text(name, "name", limit=MAX_NAME)
        if area is not None:
            fields["area"] = _area(area)
        if summary is not None:
            fields["summary"] = _text(summary, "summary", limit=MAX_TEXT, required=False)
        if status is not None:
            status_value = str(status).strip().lower()
            if status_value not in PROJECT_STATUSES:
                raise CommandError(400, "unknown_status", "That is not a project status.")
            fields["status"] = status_value
        if start_date is not None:
            fields["start_date"] = _day(start_date, "start_date") or None
        if target_date is not None:
            fields["target_date"] = _day(target_date, "target_date") or None
        if progress is not None:
            fields["progress"] = _progress_value(progress)
        if pinned is not None:
            fields["pinned"] = 1 if pinned else 0
        if not fields:
            raise CommandError(400, "empty_update", "No project fields were supplied.")
        fields["updated_at"] = _now()
        assignments = ", ".join(f"{key} = ?" for key in fields)
        conn.execute(f"UPDATE projects SET {assignments} WHERE id = ?", (*fields.values(), project_id))
        if "status" in fields and fields["status"] != row["status"]:
            _log(
                conn,
                "project",
                f"“{fields.get('name', row['name'])}” is now {PROJECT_STATUS_LABELS[str(fields['status'])]}",
                area=str(fields.get("area", row["area"])),
                project_id=project_id,
            )
        db.audit(conn, actor, "command.project.update", project_id, "ok", ",".join(sorted(fields)))
        return _project(conn, _project_row(conn, project_id))


def delete_project(settings: Settings, project_id: str, *, confirm: bool, actor: str = "local") -> dict:
    if not confirm:
        raise CommandError(
            400,
            "confirmation_required",
            "Deleting a project removes its milestones and updates. Confirm to do it.",
        )
    with db.session(settings) as conn:
        row = _project_row(conn, project_id)
        conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))
        _log(conn, "project", f"Deleted “{row['name']}”", area=row["area"], project_id="")
        db.audit(conn, actor, "command.project.delete", project_id, "ok", f"name={row['name']!r}")
    return {"deleted": project_id}


# ---------------------------------------------------------------- milestones


def _milestone(conn, milestone_id: str) -> dict:
    row = conn.execute("SELECT * FROM project_milestones WHERE id = ?", (milestone_id,)).fetchone()
    if row is None:
        raise CommandError(404, "unknown_milestone", "That milestone no longer exists.")
    return dict(row)


def add_milestone(
    settings: Settings,
    project_id: str,
    *,
    title: str,
    due_date: str = "",
    actor: str = "local",
) -> dict:
    headline = _text(title, "title", limit=MAX_NAME)
    due = _day(due_date, "due_date")
    with db.session(settings) as conn:
        _project_row(conn, project_id)
        position = conn.execute(
            "SELECT COALESCE(MAX(position), 0) + 1 AS next FROM project_milestones WHERE project_id = ?",
            (project_id,),
        ).fetchone()["next"]
        milestone_id = _new_id("ms")
        conn.execute(
            "INSERT INTO project_milestones(id, project_id, title, due_date, done_at, position, created_at) "
            "VALUES (?,?,?,?,NULL,?,?)",
            (milestone_id, project_id, headline, due or None, int(position), _now()),
        )
        conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (_now(), project_id))
        db.audit(conn, actor, "command.milestone.add", milestone_id, "ok", f"project={project_id}")
    return {"milestone": _milestone_with_project(settings, milestone_id), "project": get_project(settings, project_id)}


def _milestone_with_project(settings: Settings, milestone_id: str) -> dict:
    with db.session(settings) as conn:
        return _milestone(conn, milestone_id)


def update_milestone(
    settings: Settings,
    project_id: str,
    milestone_id: str,
    *,
    title: str | None = None,
    due_date: str | None = None,
    done: bool | None = None,
    actor: str = "local",
) -> dict:
    with db.session(settings) as conn:
        project = _project_row(conn, project_id)
        row = _milestone(conn, milestone_id)
        if row["project_id"] != project_id:
            raise CommandError(404, "unknown_milestone", "That milestone is not part of this project.")
        fields: dict[str, object] = {}
        if title is not None:
            fields["title"] = _text(title, "title", limit=MAX_NAME)
        if due_date is not None:
            fields["due_date"] = _day(due_date, "due_date") or None
        if done is not None:
            fields["done_at"] = _now() if done else None
        if not fields:
            raise CommandError(400, "empty_update", "No milestone fields were supplied.")
        assignments = ", ".join(f"{key} = ?" for key in fields)
        conn.execute(
            f"UPDATE project_milestones SET {assignments} WHERE id = ?", (*fields.values(), milestone_id)
        )
        conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (_now(), project_id))
        if done is not None and _bool(done) != bool(row["done_at"]):
            _log(
                conn,
                "milestone",
                ("Reached " if done else "Reopened ") + f"“{fields.get('title', row['title'])}”",
                area=project["area"],
                project_id=project_id,
            )
        db.audit(conn, actor, "command.milestone.update", milestone_id, "ok", ",".join(sorted(fields)))
    return {"milestone": _milestone_with_project(settings, milestone_id), "project": get_project(settings, project_id)}


def delete_milestone(
    settings: Settings, project_id: str, milestone_id: str, *, confirm: bool, actor: str = "local"
) -> dict:
    if not confirm:
        raise CommandError(400, "confirmation_required", "Deleting a milestone must be confirmed.")
    with db.session(settings) as conn:
        _project_row(conn, project_id)
        row = _milestone(conn, milestone_id)
        if row["project_id"] != project_id:
            raise CommandError(404, "unknown_milestone", "That milestone is not part of this project.")
        conn.execute("DELETE FROM project_milestones WHERE id = ?", (milestone_id,))
        conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (_now(), project_id))
        db.audit(conn, actor, "command.milestone.delete", milestone_id, "ok", f"project={project_id}")
    return {"deleted": milestone_id, "project": get_project(settings, project_id)}


def add_update(settings: Settings, project_id: str, *, body: str, actor: str = "local") -> dict:
    text = _text(body, "body", limit=MAX_TEXT)
    with db.session(settings) as conn:
        project = _project_row(conn, project_id)
        conn.execute(
            "INSERT INTO project_updates(project_id, ts, body, actor) VALUES (?,?,?,?)",
            (project_id, _now(), text, actor),
        )
        conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (_now(), project_id))
        _log(
            conn,
            "project",
            f"Update on “{project['name']}”",
            body=text,
            area=project["area"],
            project_id=project_id,
        )
        db.audit(conn, actor, "command.project.update_note", project_id, "ok", f"{len(text)} chars")
    return get_project(settings, project_id)


# ---------------------------------------------------------------- tasks


def _task(conn, row) -> dict:
    today = date.today().isoformat()
    return {
        "id": row["id"],
        "title": row["title"],
        "notes": row["notes"],
        "area": row["area"],
        "area_label": AREA_LABELS.get(row["area"], row["area"]),
        "project_id": row["project_id"] or "",
        "project_name": row["project_name"] if "project_name" in row.keys() else "",
        "priority": row["priority"],
        "due_date": row["due_date"],
        "done_at": row["done_at"],
        "open": row["done_at"] is None,
        "overdue": bool(row["done_at"] is None and row["due_date"] and row["due_date"] < today),
        "due_today": bool(row["done_at"] is None and row["due_date"] == today),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def list_tasks(
    settings: Settings,
    *,
    area: str = "",
    status: str = "open",
    project_id: str = "",
    limit: int = 300,
) -> list[dict]:
    where: list[str] = []
    params: list[object] = []
    if area:
        where.append("t.area = ?")
        params.append(_area(area))
    status_value = str(status or "open").strip().lower()
    if status_value == "open":
        where.append("t.done_at IS NULL")
    elif status_value == "done":
        where.append("t.done_at IS NOT NULL")
    elif status_value != "all":
        raise CommandError(400, "unknown_status", "Status is open, done or all.")
    if project_id:
        where.append("t.project_id = ?")
        params.append(project_id)
    clause = f"WHERE {' AND '.join(where)} " if where else ""
    limit = max(1, min(int(limit), MAX_TASKS))
    with db.session(settings) as conn:
        rows = conn.execute(
            "SELECT t.*, p.name AS project_name FROM tasks t LEFT JOIN projects p ON p.id = t.project_id "
            f"{clause}ORDER BY t.done_at IS NOT NULL, "
            "CASE t.priority WHEN 'high' THEN 0 WHEN 'normal' THEN 1 ELSE 2 END, "
            "t.due_date IS NULL, t.due_date, t.created_at DESC LIMIT ?",
            (*params, limit),
        ).fetchall()
        return [_task(conn, row) for row in rows]


def get_task(settings: Settings, task_id: str) -> dict:
    with db.session(settings) as conn:
        row = conn.execute(
            "SELECT t.*, p.name AS project_name FROM tasks t LEFT JOIN projects p ON p.id = t.project_id "
            "WHERE t.id = ?",
            (task_id,),
        ).fetchone()
        if row is None:
            raise CommandError(404, "unknown_task", "That task no longer exists.")
        return _task(conn, row)


def create_task(
    settings: Settings,
    *,
    title: str,
    area: str = "personal",
    project_id: str = "",
    priority: str = "normal",
    due_date: str = "",
    notes: str = "",
    actor: str = "local",
) -> dict:
    headline = _text(title, "title", limit=MAX_NAME)
    area_id = _area(area)
    priority_value = str(priority or "normal").strip().lower()
    if priority_value not in TASK_PRIORITIES:
        raise CommandError(400, "unknown_priority", "Priority is low, normal or high.")
    due = _day(due_date, "due_date")
    detail = _text(notes, "notes", limit=MAX_NOTES, required=False)
    now = _now()
    task_id = _new_id("task")
    with db.session(settings) as conn:
        if project_id:
            _project_row(conn, project_id)
        count = conn.execute("SELECT COUNT(*) AS n FROM tasks").fetchone()["n"]
        if count >= MAX_TASKS:
            raise CommandError(409, "too_many_tasks", f"Aurora holds at most {MAX_TASKS} tasks.")
        conn.execute(
            "INSERT INTO tasks(id, title, notes, area, project_id, priority, due_date, done_at, "
            "created_at, updated_at) VALUES (?,?,?,?,?,?,?,NULL,?,?)",
            (
                task_id,
                headline,
                detail,
                area_id,
                project_id or None,
                priority_value,
                due or None,
                now,
                now,
            ),
        )
        db.audit(conn, actor, "command.task.create", task_id, "ok", f"area={area_id} project={project_id or '-'}")
    return get_task(settings, task_id)


def update_task(
    settings: Settings,
    task_id: str,
    *,
    title: str | None = None,
    notes: str | None = None,
    area: str | None = None,
    project_id: str | None = None,
    priority: str | None = None,
    due_date: str | None = None,
    done: bool | None = None,
    actor: str = "local",
) -> dict:
    with db.session(settings) as conn:
        row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if row is None:
            raise CommandError(404, "unknown_task", "That task no longer exists.")
        fields: dict[str, object] = {}
        if title is not None:
            fields["title"] = _text(title, "title", limit=MAX_NAME)
        if notes is not None:
            fields["notes"] = _text(notes, "notes", limit=MAX_NOTES, required=False)
        if area is not None:
            fields["area"] = _area(area)
        if project_id is not None:
            if project_id:
                _project_row(conn, project_id)
            fields["project_id"] = project_id or None
        if priority is not None:
            priority_value = str(priority).strip().lower()
            if priority_value not in TASK_PRIORITIES:
                raise CommandError(400, "unknown_priority", "Priority is low, normal or high.")
            fields["priority"] = priority_value
        if due_date is not None:
            fields["due_date"] = _day(due_date, "due_date") or None
        if done is not None:
            fields["done_at"] = _now() if done else None
        if not fields:
            raise CommandError(400, "empty_update", "No task fields were supplied.")
        fields["updated_at"] = _now()
        assignments = ", ".join(f"{key} = ?" for key in fields)
        conn.execute(f"UPDATE tasks SET {assignments} WHERE id = ?", (*fields.values(), task_id))
        if done is not None and _bool(done) != bool(row["done_at"]):
            state = "Done" if done else "Reopened"
            _log(
                conn,
                "task",
                f"{state}: “{fields.get('title', row['title'])}”",
                area=str(fields.get("area", row["area"])),
                project_id=str(fields.get("project_id") or row["project_id"] or ""),
            )
        db.audit(conn, actor, "command.task.update", task_id, "ok", ",".join(sorted(fields)))
    return get_task(settings, task_id)


def delete_task(settings: Settings, task_id: str, *, confirm: bool, actor: str = "local") -> dict:
    if not confirm:
        raise CommandError(400, "confirmation_required", "Deleting a task must be confirmed.")
    with db.session(settings) as conn:
        row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if row is None:
            raise CommandError(404, "unknown_task", "That task no longer exists.")
        conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
        db.audit(conn, actor, "command.task.delete", task_id, "ok", row["title"])
    return {"deleted": task_id}


# ---------------------------------------------------------------- ideas


def _idea(conn, row) -> dict:
    try:
        tags = json.loads(row["tags"] or "[]")
    except json.JSONDecodeError:
        tags = []
    project_name = ""
    if row["project_id"]:
        found = conn.execute("SELECT name FROM projects WHERE id = ?", (row["project_id"],)).fetchone()
        project_name = found["name"] if found else ""
    return {
        "id": row["id"],
        "title": row["title"],
        "body": row["body"],
        "area": row["area"],
        "area_label": AREA_LABELS.get(row["area"], row["area"]),
        "tags": tags if isinstance(tags, list) else [],
        "status": row["status"],
        "status_label": IDEA_STATUS_LABELS.get(row["status"], row["status"]),
        "project_id": row["project_id"] or "",
        "project_name": project_name,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def list_ideas(settings: Settings, *, area: str = "", status: str = "", limit: int = 200) -> list[dict]:
    where: list[str] = []
    params: list[object] = []
    if area:
        where.append("area = ?")
        params.append(_area(area))
    if status:
        status_value = str(status).strip().lower()
        if status_value not in IDEA_STATUSES:
            raise CommandError(400, "unknown_status", "That is not an idea status.")
        where.append("status = ?")
        params.append(status_value)
    clause = f"WHERE {' AND '.join(where)} " if where else ""
    limit = max(1, min(int(limit), MAX_IDEAS))
    with db.session(settings) as conn:
        rows = conn.execute(
            f"SELECT * FROM ideas {clause}ORDER BY updated_at DESC LIMIT ?", (*params, limit)
        ).fetchall()
        return [_idea(conn, row) for row in rows]


def get_idea(settings: Settings, idea_id: str) -> dict:
    with db.session(settings) as conn:
        row = conn.execute("SELECT * FROM ideas WHERE id = ?", (idea_id,)).fetchone()
        if row is None:
            raise CommandError(404, "unknown_idea", "That idea no longer exists.")
        return _idea(conn, row)


def create_idea(
    settings: Settings,
    *,
    title: str,
    body: str = "",
    area: str = "personal",
    tags: object = None,
    actor: str = "local",
) -> dict:
    headline = _text(title, "title", limit=MAX_NAME)
    detail = _text(body, "body", limit=MAX_TEXT, required=False)
    area_id = _area(area)
    tag_list = _tags(tags)
    now = _now()
    idea_id = _new_id("idea")
    with db.session(settings) as conn:
        count = conn.execute("SELECT COUNT(*) AS n FROM ideas").fetchone()["n"]
        if count >= MAX_IDEAS:
            raise CommandError(409, "too_many_ideas", f"The Idea Vault holds at most {MAX_IDEAS} ideas.")
        conn.execute(
            "INSERT INTO ideas(id, title, body, area, tags, status, project_id, created_at, updated_at) "
            "VALUES (?,?,?,?,?,'seed',NULL,?,?)",
            (idea_id, headline, detail, area_id, json.dumps(tag_list), now, now),
        )
        _log(conn, "idea", f"Captured “{headline}”", body=detail, area=area_id)
        db.audit(conn, actor, "command.idea.create", idea_id, "ok", f"area={area_id}")
    return get_idea(settings, idea_id)


def update_idea(
    settings: Settings,
    idea_id: str,
    *,
    title: str | None = None,
    body: str | None = None,
    area: str | None = None,
    tags: object = None,
    status: str | None = None,
    actor: str = "local",
) -> dict:
    with db.session(settings) as conn:
        row = conn.execute("SELECT * FROM ideas WHERE id = ?", (idea_id,)).fetchone()
        if row is None:
            raise CommandError(404, "unknown_idea", "That idea no longer exists.")
        fields: dict[str, object] = {}
        if title is not None:
            fields["title"] = _text(title, "title", limit=MAX_NAME)
        if body is not None:
            fields["body"] = _text(body, "body", limit=MAX_TEXT, required=False)
        if area is not None:
            fields["area"] = _area(area)
        if tags is not None:
            fields["tags"] = json.dumps(_tags(tags))
        if status is not None:
            status_value = str(status).strip().lower()
            if status_value not in IDEA_STATUSES:
                raise CommandError(400, "unknown_status", "That is not an idea status.")
            fields["status"] = status_value
        if not fields:
            raise CommandError(400, "empty_update", "No idea fields were supplied.")
        fields["updated_at"] = _now()
        assignments = ", ".join(f"{key} = ?" for key in fields)
        conn.execute(f"UPDATE ideas SET {assignments} WHERE id = ?", (*fields.values(), idea_id))
        db.audit(conn, actor, "command.idea.update", idea_id, "ok", ",".join(sorted(fields)))
    return get_idea(settings, idea_id)


def delete_idea(settings: Settings, idea_id: str, *, confirm: bool, actor: str = "local") -> dict:
    if not confirm:
        raise CommandError(400, "confirmation_required", "Deleting an idea must be confirmed.")
    with db.session(settings) as conn:
        row = conn.execute("SELECT * FROM ideas WHERE id = ?", (idea_id,)).fetchone()
        if row is None:
            raise CommandError(404, "unknown_idea", "That idea no longer exists.")
        conn.execute("DELETE FROM ideas WHERE id = ?", (idea_id,))
        db.audit(conn, actor, "command.idea.delete", idea_id, "ok", row["title"])
    return {"deleted": idea_id}


def promote_idea(settings: Settings, idea_id: str, *, confirm: bool, actor: str = "local") -> dict:
    """Turn a captured idea into a real project.

    This is the one write in the module that creates something larger than what
    was asked for, so it needs the same explicit confirmation as a delete, and
    it leaves the idea in place (linked) rather than deleting it.
    """
    if not confirm:
        raise CommandError(
            400,
            "confirmation_required",
            "Promoting an idea creates a project. Confirm to do it.",
        )
    with db.session(settings) as conn:
        row = conn.execute("SELECT * FROM ideas WHERE id = ?", (idea_id,)).fetchone()
        if row is None:
            raise CommandError(404, "unknown_idea", "That idea no longer exists.")
        if row["project_id"]:
            raise CommandError(409, "already_promoted", "That idea is already a project.")
        project = create_project(
            settings,
            name=row["title"],
            area=row["area"],
            summary=row["body"],
            status="planning",
            actor=actor,
        )
        conn.execute(
            "UPDATE ideas SET project_id = ?, status = 'growing', updated_at = ? WHERE id = ?",
            (project["id"], _now(), idea_id),
        )
        _log(
            conn,
            "idea",
            f"Promoted “{row['title']}” into a project",
            area=row["area"],
            project_id=project["id"],
        )
        db.audit(conn, actor, "command.idea.promote", idea_id, "ok", f"project={project['id']}")
    return {"idea": get_idea(settings, idea_id), "project": get_project(settings, project["id"])}


# ---------------------------------------------------------------- reminders


def _reminder(row) -> dict:
    due = row["due_at"]
    return {
        "id": row["id"],
        "text": row["text"],
        "due_at": due,
        "area": row["area"],
        "area_label": AREA_LABELS.get(row["area"], row["area"]),
        "done_at": row["done_at"],
        "notified_at": row["notified_at"],
        "done": row["done_at"] is not None,
        "overdue": row["done_at"] is None and due <= _now(),
        "created_at": row["created_at"],
    }


def list_reminders(settings: Settings, *, include_done: bool = True, limit: int = 100) -> list[dict]:
    clause = "" if include_done else "WHERE done_at IS NULL "
    limit = max(1, min(int(limit), 500))
    with db.session(settings) as conn:
        rows = conn.execute(
            f"SELECT * FROM reminders {clause}ORDER BY done_at IS NOT NULL, due_at LIMIT ?", (limit,)
        ).fetchall()
        return [_reminder(row) for row in rows]


def get_reminder(settings: Settings, reminder_id: str) -> dict:
    with db.session(settings) as conn:
        row = conn.execute("SELECT * FROM reminders WHERE id = ?", (reminder_id,)).fetchone()
        if row is None:
            raise CommandError(404, "unknown_reminder", "That reminder no longer exists.")
        return _reminder(row)


def create_reminder(
    settings: Settings,
    *,
    text: str,
    due_at: str,
    area: str = "personal",
    actor: str = "local",
) -> dict:
    body = _text(text, "text", limit=MAX_NAME)
    due = _timestamp(due_at)
    area_id = _area(area)
    reminder_id = _new_id("rem")
    with db.session(settings) as conn:
        conn.execute(
            "INSERT INTO reminders(id, text, due_at, area, done_at, notified_at, created_at) "
            "VALUES (?,?,?,?,NULL,NULL,?)",
            (reminder_id, body, due, area_id, _now()),
        )
        _log(conn, "reminder", f"Reminder set: “{body}”", area=area_id, ts=_now())
        db.audit(conn, actor, "command.reminder.create", reminder_id, "ok", f"due={due}")
    return get_reminder(settings, reminder_id)


def complete_reminder(settings: Settings, reminder_id: str, *, done: bool = True, actor: str = "local") -> dict:
    with db.session(settings) as conn:
        row = conn.execute("SELECT * FROM reminders WHERE id = ?", (reminder_id,)).fetchone()
        if row is None:
            raise CommandError(404, "unknown_reminder", "That reminder no longer exists.")
        conn.execute(
            "UPDATE reminders SET done_at = ? WHERE id = ?",
            (_now() if done else None, reminder_id),
        )
        db.audit(conn, actor, "command.reminder.done" if done else "command.reminder.reopen", reminder_id, "ok")
    return get_reminder(settings, reminder_id)


def delete_reminder(settings: Settings, reminder_id: str, *, confirm: bool, actor: str = "local") -> dict:
    if not confirm:
        raise CommandError(400, "confirmation_required", "Deleting a reminder must be confirmed.")
    with db.session(settings) as conn:
        row = conn.execute("SELECT * FROM reminders WHERE id = ?", (reminder_id,)).fetchone()
        if row is None:
            raise CommandError(404, "unknown_reminder", "That reminder no longer exists.")
        conn.execute("DELETE FROM reminders WHERE id = ?", (reminder_id,))
        db.audit(conn, actor, "command.reminder.delete", reminder_id, "ok", row["text"])
    return {"deleted": reminder_id}


def raise_due_reminders(settings: Settings) -> int:
    """Raise one notification per reminder that has come due.

    The bell, the toast and the optional ntfy push all follow the notification
    table, so a reminder only has to reach it to arrive everywhere. The
    ``notified_at`` stamp (plus the dedupe key) means a page refresh cannot
    raise the same reminder twice.
    """
    now = _now()
    raised = 0
    with db.session(settings) as conn:
        rows = conn.execute(
            "SELECT id, text, due_at FROM reminders "
            "WHERE done_at IS NULL AND notified_at IS NULL AND due_at <= ?",
            (now,),
        ).fetchall()
        for row in rows:
            db.insert_notification(
                conn,
                "info",
                "Reminder",
                row["text"],
                source="reminders",
                dedupe_key=f"reminder-{row['id']}",
            )
            conn.execute("UPDATE reminders SET notified_at = ? WHERE id = ?", (now, row["id"]))
            raised += 1
    return raised


# ---------------------------------------------------------------- capture


def capture(
    settings: Settings,
    *,
    kind: str,
    text: str,
    area: str = "personal",
    project_id: str = "",
    due_at: str = "",
    priority: str = "normal",
    actor: str = "local",
) -> dict:
    """One box, five destinations. Quick Capture's whole job."""
    kind_value = str(kind or "").strip().lower()
    if kind_value not in CAPTURE_KINDS:
        raise CommandError(400, "unknown_capture", "Capture a note, task, idea, reminder or timeline entry.")
    body = _text(text, "text", limit=MAX_TEXT)
    area_id = _area(area)
    lines = body.splitlines()
    headline = lines[0][:MAX_NAME]
    rest = "\n".join(lines[1:]).strip()
    if kind_value == "note":
        from aurora_services import notebook  # imported here so the module graph stays acyclic

        page = notebook.create_page(
            settings,
            title=headline,
            actor=actor,
        )
        if rest or len(lines[0]) > MAX_NAME:
            page = notebook.update_page(
                settings,
                page["id"],
                actor=actor,
                body=(body if not rest else f"{lines[0]}\n\n{rest}")[: notebook.MAX_BODY],
                rev=page.get("rev"),
            )
        created = {"id": page["id"], "title": page["title"]}
        href = f"#/notebook?page={page['id']}"
    elif kind_value == "task":
        task = create_task(
            settings,
            title=headline[:MAX_NAME],
            notes=rest or (lines[0][MAX_NAME:] if len(lines[0]) > MAX_NAME else ""),
            area=area_id,
            project_id=project_id,
            priority=priority,
            actor=actor,
        )
        created = task
        href = f"#/tasks?task={task['id']}"
    elif kind_value == "idea":
        idea = create_idea(settings, title=headline, body=rest, area=area_id, actor=actor)
        created = idea
        href = f"#/ideas?idea={idea['id']}"
    elif kind_value == "reminder":
        when = due_at or (datetime.now(timezone.utc) + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        reminder = create_reminder(settings, text=body[:MAX_NAME], due_at=when, area=area_id, actor=actor)
        created = reminder
        href = "#/timeline"
    else:
        event = add_event(
            settings,
            title=headline,
            body=rest,
            kind="note",
            area=area_id,
            project_id=project_id,
            actor=actor,
        )
        created = event
        href = "#/timeline"
    return {"kind": kind_value, "area": area_id, "created": created, "href": href}


# ---------------------------------------------------------------- overview


def _area_counts(conn) -> list[dict]:
    projects = {
        row["area"]: row
        for row in conn.execute(
            "SELECT area, COUNT(*) AS total, SUM(CASE WHEN status = 'active' THEN 1 ELSE 0 END) AS active "
            "FROM projects WHERE status != 'archived' GROUP BY area"
        ).fetchall()
    }
    tasks = {
        row["area"]: row["n"]
        for row in conn.execute(
            "SELECT area, COUNT(*) AS n FROM tasks WHERE done_at IS NULL GROUP BY area"
        ).fetchall()
    }
    ideas = {
        row["area"]: row["n"]
        for row in conn.execute(
            "SELECT area, COUNT(*) AS n FROM ideas WHERE status != 'parked' GROUP BY area"
        ).fetchall()
    }
    return [
        {
            **area,
            "projects": int((projects.get(area["id"]) or {"total": 0})["total"] or 0),
            "active_projects": int((projects.get(area["id"]) or {"active": 0})["active"] or 0),
            "open_tasks": int(tasks.get(area["id"], 0) or 0),
            "ideas": int(ideas.get(area["id"], 0) or 0),
        }
        for area in AREAS
    ]


def overview(settings: Settings) -> dict:
    raised = raise_due_reminders(settings)
    today = date.today().isoformat()
    with db.session(settings) as conn:
        tasks = list_tasks(settings, status="open", limit=300)
        projects = list_projects(settings)
        ideas = list_ideas(settings, limit=200)
        timeline = list_events(settings, limit=10)
        reminders = list_reminders(settings, include_done=False, limit=50)
        counts = {
            "projects": len(projects),
            "active_projects": sum(1 for project in projects if project["status"] == "active"),
            "open_tasks": len(tasks),
            "due_today": sum(1 for task in tasks if task["due_today"]),
            "overdue_tasks": sum(1 for task in tasks if task["overdue"]),
            "ideas": len(ideas),
            "timeline": conn.execute("SELECT COUNT(*) AS n FROM timeline_events").fetchone()["n"],
            "reminders_due": sum(1 for reminder in reminders if reminder["overdue"]),
        }
        attention: list[str] = []
        for task in tasks:
            if task["overdue"]:
                attention.append(f"“{task['title']}” was due {task['due_date']}.")
        for project in projects:
            if project["overdue"]:
                attention.append(f"“{project['name']}” passed its target date of {project['target_date']}.")
            for milestone in project["overdue_milestones"]:
                attention.append(f"“{milestone['title']}” on “{project['name']}” was due {milestone['due_date']}.")
        for reminder in reminders:
            if reminder["overdue"]:
                attention.append(f"Reminder: {reminder['text']} ({reminder['due_at'][:16].replace('T', ' ')} UTC).")
        status_counts = {
            status: sum(1 for project in projects if project["status"] == status)
            for status in PROJECT_STATUSES
        }
    focus = [
        {
            "id": task["id"],
            "title": task["title"],
            "area": task["area"],
            "area_label": task["area_label"],
            "priority": task["priority"],
            "due_date": task["due_date"],
            "overdue": task["overdue"],
            "due_today": task["due_today"],
            "project_id": task["project_id"],
            "project_name": task["project_name"],
        }
        for task in tasks[:8]
    ]
    upcoming = [
        {
            "project_id": project["id"],
            "project": project["name"],
            "area": project["area"],
            "area_label": project["area_label"],
            "title": project["next_milestone"]["title"],
            "due_date": project["next_milestone"]["due_date"],
        }
        for project in projects
        if project["next_milestone"]
    ]
    upcoming.sort(key=lambda item: (item["due_date"] is None, item["due_date"] or ""))
    return {
        "counts": {**counts, "timeline": int(counts["timeline"] or 0)},
        "projects_by_status": status_counts,
        "areas": _area_counts_snapshot(settings),
        "focus": focus,
        "projects": [
            {
                "id": project["id"],
                "name": project["name"],
                "area": project["area"],
                "area_label": project["area_label"],
                "status": project["status"],
                "status_label": project["status_label"],
                "progress": project["progress"],
                "progress_source": project["progress_source"],
                "target_date": project["target_date"],
                "overdue": project["overdue"],
                "open_tasks": project["tasks"]["open"],
                "milestones": project["milestone_count"],
                "milestones_done": project["milestones_done"],
            }
            for project in projects[:6]
        ],
        "upcoming": upcoming[:6],
        "ideas": ideas[:6],
        "timeline": timeline,
        "reminders": reminders[:6],
        "attention": attention[:8],
        "raised_reminders": raised,
        "today": today,
        "generated_at": _now(),
    }


def _area_counts_snapshot(settings: Settings) -> list[dict]:
    with db.session(settings) as conn:
        return _area_counts(conn)


def room(settings: Settings, area: str) -> dict:
    area_id = _area(area)
    projects = list_projects(settings, area=area_id)
    tasks = list_tasks(settings, area=area_id, status="open")
    ideas = list_ideas(settings, area=area_id)
    events = list_events(settings, area=area_id, limit=15)
    done = list_tasks(settings, area=area_id, status="done", limit=1)
    meta = next(item for item in AREAS if item["id"] == area_id)
    today = date.today().isoformat()
    return {
        "area": meta,
        "counts": {
            "projects": len(projects),
            "active_projects": sum(1 for project in projects if project["status"] == "active"),
            "open_tasks": len(tasks),
            "due_today": sum(1 for task in tasks if task["due_today"]),
            "overdue": sum(1 for task in tasks if task["overdue"]),
            "ideas": len(ideas),
            "events": len(events),
            "completed_recently": len(done),
        },
        "projects": projects,
        "tasks": tasks,
        "ideas": ideas,
        "timeline": events,
        "today": today,
        "generated_at": _now(),
    }


# ---------------------------------------------------------------- search


def search(settings: Settings, query: str, *, limit: int = 6) -> list[dict]:
    """Universal search over everything the command centre holds, plus notes.

    Files and app management belong to their own pages, which already search
    them; this searches the work the owner wrote, so a Ctrl+K hit always has
    something to show rather than a page of guesses.
    """
    text = str(query or "").strip()
    if len(text) < 2:
        return []
    like = f"%{text}%"
    hits: list[dict] = []
    with db.session(settings) as conn:
        for row in conn.execute(
            "SELECT id, name, summary, area, status, updated_at FROM projects "
            "WHERE name LIKE ? OR summary LIKE ? ORDER BY updated_at DESC LIMIT ?",
            (like, like, limit),
        ).fetchall():
            hits.append(
                {
                    "kind": "project",
                    "id": row["id"],
                    "title": row["name"],
                    "detail": f"{AREA_LABELS.get(row['area'], row['area'])} · {PROJECT_STATUS_LABELS.get(row['status'], row['status'])}",
                    "snippet": row["summary"][:120],
                    "href": f"#/projects?project={row['id']}",
                    "ts": row["updated_at"],
                }
            )
        for row in conn.execute(
            "SELECT id, title, area, due_date, done_at FROM tasks "
            "WHERE title LIKE ? OR notes LIKE ? ORDER BY done_at IS NOT NULL, due_date IS NULL, due_date LIMIT ?",
            (like, like, limit),
        ).fetchall():
            hits.append(
                {
                    "kind": "task",
                    "id": row["id"],
                    "title": row["title"],
                    "detail": f"{AREA_LABELS.get(row['area'], row['area'])} · "
                    + ("done" if row["done_at"] else f"due {row['due_date']}" if row["due_date"] else "open task"),
                    "snippet": "",
                    "href": f"#/tasks?task={row['id']}",
                    "ts": "",
                }
            )
        for row in conn.execute(
            "SELECT id, title, body, area, status FROM ideas "
            "WHERE title LIKE ? OR body LIKE ? OR tags LIKE ? ORDER BY updated_at DESC LIMIT ?",
            (like, like, like, limit),
        ).fetchall():
            hits.append(
                {
                    "kind": "idea",
                    "id": row["id"],
                    "title": row["title"],
                    "detail": f"Idea Vault · {IDEA_STATUS_LABELS.get(row['status'], row['status'])}",
                    "snippet": row["body"][:120],
                    "href": f"#/ideas?idea={row['id']}",
                    "ts": "",
                }
            )
        for row in conn.execute(
            "SELECT id, title, body, ts, area FROM timeline_events "
            "WHERE title LIKE ? OR body LIKE ? ORDER BY ts DESC LIMIT ?",
            (like, like, limit),
        ).fetchall():
            hits.append(
                {
                    "kind": "timeline",
                    "id": row["id"],
                    "title": row["title"],
                    "detail": "Timeline" + (f" · {AREA_LABELS.get(row['area'], row['area'])}" if row["area"] else ""),
                    "snippet": row["body"][:120],
                    "href": "#/timeline",
                    "ts": row["ts"],
                }
            )
        for row in conn.execute(
            "SELECT id, text, due_at, done_at FROM reminders WHERE text LIKE ? ORDER BY due_at LIMIT ?",
            (like, limit),
        ).fetchall():
            hits.append(
                {
                    "kind": "reminder",
                    "id": row["id"],
                    "title": row["text"],
                    "detail": "Reminder · " + row["due_at"][:16].replace("T", " ") + " UTC",
                    "snippet": "",
                    "href": "#/timeline",
                    "ts": row["due_at"],
                }
            )
    try:
        from aurora_services import notebook

        for page in notebook.search(settings, text):
            hits.append(
                {
                    "kind": "note",
                    "id": page["id"],
                    "title": page["title"] or "Untitled",
                    "detail": "Notebook",
                    "snippet": page.get("match", "")[:120],
                    "href": f"#/notebook?page={page['id']}",
                    "ts": page.get("updated_at", ""),
                }
            )
    except Exception:  # noqa: BLE001 - notes are one source among several
        pass
    return hits[: max(1, min(int(limit), 20)) * 4]


# ---------------------------------------------------------------- diagnostics


def diagnostics(settings: Settings, runner=None) -> dict:
    """Plain-language answers about what the machine is doing, from real data.

    Every item names what Aurora actually read. A missing sensor says it is
    missing instead of guessing, and the page it points at is the page where
    the owner can act. Nothing here changes anything.
    """
    from aurora_services import metrics as metrics_service
    from aurora_services import storage as storage_service

    items: list[dict] = []

    def add(level: str, title: str, detail: str, page: str = "") -> None:
        items.append({"level": level, "title": title, "detail": detail, "page": page})

    try:
        metric_data = metrics_service.summary(settings, runner)
        sample = metric_data.get("sample") or {}
        if not metric_data.get("available") or not sample:
            add(
                "warn",
                "Live metrics are not being read",
                metric_data.get("reason") or "The sampler has not produced a reading yet.",
                "observatory",
            )
        else:
            cpu = sample.get("cpu_pct")
            memory = sample.get("mem_pct")
            temperature = sample.get("temp_c")
            if cpu is not None and cpu >= 90:
                add("warn", f"The processor is busy ({cpu:.0f}%)",
                    "Something is using nearly all of the CPU. Check what is running on the Observatory page before starting anything heavy.",
                    "observatory")
            if memory is not None and memory >= 85:
                used = sample.get("mem_used") or 0
                total = sample.get("mem_total") or 0
                add(
                    "warn",
                    f"Memory is at {memory:.0f}%",
                    f"{used / 1024**3:.1f} GB of {total / 1024**3:.1f} GB is in use. A backup on a nearly full board can be slow or fail.",
                    "observatory",
                )
            if temperature is not None and temperature >= 80:
                add(
                    "danger",
                    f"The board is hot ({temperature:.0f} °C)",
                    "Above 80 °C the board may slow itself down. Improve airflow before a long job.",
                    "observatory",
                )
            if temperature is None:
                add("info", "No temperature sensor", "This board does not expose one, so Aurora reports it as unavailable rather than guessing.", "")
    except Exception as exc:  # noqa: BLE001 - diagnostics must not crash the page
        add("warn", "Metrics could not be read", str(exc), "observatory")

    try:
        storage_data = storage_service.summary(settings)
        if storage_data.get("available") is False:
            add(
                "warn",
                "Storage discovery is unavailable",
                storage_data.get("reason") or "Aurora could not list the drives on this machine.",
                "storage",
            )
        elif not storage_data.get("count"):
            add("info", "No external drives connected", "Nothing is mounted, so there is nowhere for a backup to go yet.", "storage")
        else:
            for volume in storage_data.get("volumes") or []:
                percent = volume.get("percent")
                name = volume.get("display_name") or volume.get("name") or "A drive"
                if percent is not None and percent >= 90:
                    add(
                        "warn",
                        f"{name} is {percent:.0f}% full",
                        f"{volume.get('free') or 0} bytes are free. The Vault can delete files, and retention can remove old archives.",
                        "storage",
                    )
                elif volume.get("read_only"):
                    add(
                        "info",
                        f"{name} is mounted read-only",
                        "Files can be read but not written until it is unmounted and approved as writable.",
                        "storage",
                    )
            if storage_data.get("mounted", 0) and not any(
                volume.get("approved") for volume in storage_data.get("volumes") or []
            ):
                add("info", "A drive is mounted that is not approved", "Aurora will not auto-mount it after a reboot.", "storage")
    except Exception as exc:  # noqa: BLE001
        add("warn", "Storage could not be checked", str(exc), "storage")

    with db.session(settings) as conn:
        unread = conn.execute(
            "SELECT COUNT(*) AS n FROM notifications WHERE read_at IS NULL AND level IN ('warning','critical')"
        ).fetchone()["n"]
        if unread:
            add("warn", f"{int(unread)} unread alert{'s' if int(unread) != 1 else ''}",
                "Open the bell to read what Aurora raised; it may already explain a symptom.", "")
        since = (datetime.now(timezone.utc) - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        failed = conn.execute(
            "SELECT COUNT(*) AS n FROM jobs WHERE state = 'failed' AND created_at >= ?",
            (since,),
        ).fetchone()
        failed_count = int(failed["n"] or 0)
        if failed_count:
            add("warn", f"{failed_count} job{'s' if failed_count != 1 else ''} failed in the last day",
                "The backup and file job list shows the error each one returned.", "backups")
        newest = conn.execute(
            "SELECT created_at, state FROM backups ORDER BY created_at DESC LIMIT 1"
        ).fetchone()
        overdue_tasks = conn.execute(
            "SELECT COUNT(*) AS n FROM tasks WHERE done_at IS NULL AND due_date IS NOT NULL AND due_date < ?",
            (date.today().isoformat(),),
        ).fetchone()["n"]
        overdue_projects = conn.execute(
            "SELECT COUNT(*) AS n FROM projects WHERE status NOT IN ('done','archived') "
            "AND target_date IS NOT NULL AND target_date < ?",
            (date.today().isoformat(),),
        ).fetchone()["n"]
        due_reminders = conn.execute(
            "SELECT COUNT(*) AS n FROM reminders WHERE done_at IS NULL AND due_at <= ?", (_now(),)
        ).fetchone()["n"]
    if newest is None:
        add("info", "No backup has been taken yet", "The Backup Centre will create the first archive and verify it.", "backups")
    elif newest["state"] == "failed":
        add("danger", "The newest backup failed", "Open the Backup Centre to read the archive's error and try again.", "backups")
    elif newest["created_at"] < (date.today() - timedelta(days=7)).isoformat():
        add("info", "The newest backup is over a week old", f"The last archive was {newest['created_at'][:10]}. A fresh one is cheap insurance.", "backups")
    if overdue_tasks:
        add("info", f"{int(overdue_tasks)} task{'s' if int(overdue_tasks) != 1 else ''} past due",
            "The task list sorts overdue work first, so nothing is buried.", "tasks")
    if overdue_projects:
        add("info", f"{int(overdue_projects)} project{'s' if int(overdue_projects) != 1 else ''} past its target date",
            "Either move the target date or narrow the next milestone; the Projects page holds both.", "projects")
    if due_reminders:
        add("info", f"{int(due_reminders)} reminder{'s' if int(due_reminders) != 1 else ''} waiting",
            "They are listed on the Timeline page and have raised a notification.", "timeline")

    if not items:
        add("ok", "Nothing looks broken", "Metrics, storage, jobs, backups and your own lists all read back cleanly. Aurora only reports what it can see.", "")

    warnings = [item for item in items if item["level"] in {"warn", "danger"}]
    if warnings:
        summary = (
            f"{len(warnings)} thing{'s' if len(warnings) != 1 else ''} worth a look: "
            + "; ".join(item["title"][:80] for item in warnings[:3])
            + "."
        )
    else:
        summary = "Nothing is asking for attention. " + (
            "Here is what Aurora can see: " + "; ".join(item["title"] for item in items[:3]) + "."
            if items
            else ""
        )
    return {
        "items": items,
        "summary": summary,
        "checked_at": _now(),
        "sources": ["live metrics", "storage discovery", "notifications", "jobs", "backups", "projects and tasks"],
    }
