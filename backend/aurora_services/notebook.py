"""Notebook: nested markdown pages, tags, links, search and export to the Vault.

The database is the source of truth. Pages are plain markdown text, so they are
indexed, searchable and included in Aurora's own backups, and the browser is the
only thing that renders them (with a sanitiser, see frontend/src/lib/markdown.ts).
This module never executes or interprets content.

Pages reference each other with `[[Page title]]`. Links are resolved when a page
is read, not stored: there is no index table to drift out of step with the pages
themselves, and a renamed page keeps its references pointing at whatever now
carries that title.

Notes are also never trapped in the database: export writes a page out as a
`.md` file in the library's Notes folder and records where it went in `source`,
and import brings markdown files back in as pages, skipping files that were
already imported. Both directions are audited.

Limits are deliberate and small: they keep a home server's SQLite database and
the API's request body bounded, and every refusal names the limit rather than
failing silently.
"""

from __future__ import annotations

import re
import unicodedata
import uuid
from datetime import date, datetime
from pathlib import Path

from aurora_api import db
from aurora_api.config import Settings

MAX_TITLE = 200
MAX_BODY = 512_000
MAX_TAGS = 20
MAX_TAG = 32
MAX_PAGES = 5000
MAX_SEARCH = 60
MAX_LINKS = 60
MAX_BACKLINKS = 100
MAX_REVISIONS = 25
EXPORT_FOLDER = "Notes"
IMPORT_SUFFIXES = (".md", ".markdown", ".txt")
JOURNAL_TITLE = "Journal"
JOURNAL_ICON = "📓"
DAILY_TEMPLATE = "daily"
DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
PAGE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,40}$")
SLUG_RE = re.compile(r"[^a-z0-9]+")
# [[Page title]] — no line breaks or nested brackets, and no `|` so a piped
# link stays a plain markdown link rather than a half-parsed reference.
LINK_RE = re.compile(r"\[\[([^\[\]\n|]{1,200})\]\]")
FENCE_RE = re.compile(r"^\s*(?:```|~~~)")
CODE_SPAN_RE = re.compile(r"`+[^`]*`+")


class NotebookError(RuntimeError):
    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


# --------------------------------------------------------------------------
# Validation helpers
# --------------------------------------------------------------------------

def _check_title(title: str) -> str:
    text = (title or "").strip()
    if len(text) > MAX_TITLE:
        raise NotebookError("title_too_long", f"Titles are limited to {MAX_TITLE} characters.")
    return text


def _check_body(body: str) -> str:
    if len(body) > MAX_BODY:
        raise NotebookError(
            "body_too_long",
            f"A page is limited to {MAX_BODY // 1000} kB of text. Split it into another page.",
        )
    return body


def normalise_tags(raw: object) -> list[str]:
    """Lower-case, de-duplicated, '#'-stripped tags, in the order given."""
    if raw is None:
        return []
    if not isinstance(raw, (list, tuple)):
        raise NotebookError("invalid_tags", "Tags must be a list of short words.")
    result: list[str] = []
    for item in raw:
        tag = str(item or "").strip().lstrip("#").strip().lower()
        if not tag:
            continue
        if len(tag) > MAX_TAG:
            raise NotebookError("tag_too_long", f"Tags are limited to {MAX_TAG} characters.")
        if re.search(r"[\s/,]", tag):
            raise NotebookError("invalid_tag", "A tag cannot contain spaces, commas or slashes.")
        if tag not in result:
            result.append(tag)
    if len(result) > MAX_TAGS:
        raise NotebookError("too_many_tags", f"A page can carry at most {MAX_TAGS} tags.")
    return result


def _page_id() -> str:
    return uuid.uuid4().hex[:16]


def _slug(text: str, fallback: str = "page") -> str:
    ascii_text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode("ascii")
    slug = SLUG_RE.sub("-", ascii_text.lower()).strip("-")
    return (slug[:60] or fallback)


# --------------------------------------------------------------------------
# Templates
# --------------------------------------------------------------------------

# A starting point is a fixed page shape, not user data: these live in code so
# there is nothing extra to migrate and nothing can be edited into a state that
# breaks page creation. Bodies are plain markdown, like every other page.
TEMPLATES: tuple[dict, ...] = (
    {
        "id": "blank",
        "name": "Blank page",
        "icon": "📄",
        "title": "",
        "tags": (),
        "description": "An empty page, ready for anything.",
        "body": "",
    },
    {
        "id": "daily",
        "name": "Journal entry",
        "icon": JOURNAL_ICON,
        "title": "",
        "tags": ("journal",),
        "description": "A dated page with notes, tasks and a line for the day.",
        "body": (
            "## Notes\n\n- \n\n"
            "## Tasks\n\n- [ ] \n- [ ] \n\n"
            "## Grateful for\n\n- \n"
        ),
    },
    {
        "id": "meeting",
        "name": "Meeting notes",
        "icon": "🗣️",
        "title": "Meeting notes",
        "tags": ("meeting",),
        "description": "Attendees, agenda, decisions and follow-ups.",
        "body": (
            "**Date:** \n**Attendees:** \n\n"
            "## Agenda\n\n- \n\n"
            "## Notes\n\n- \n\n"
            "## Decisions\n\n- \n\n"
            "## Follow-ups\n\n- [ ] \n"
        ),
    },
    {
        "id": "project",
        "name": "Project plan",
        "icon": "🎯",
        "title": "Project plan",
        "tags": ("project",),
        "description": "Goal, scope, steps and open questions.",
        "body": (
            "## Goal\n\nWhat does done look like?\n\n"
            "## Steps\n\n1. \n2. \n3. \n\n"
            "## Open questions\n\n- \n\n"
            "## Links\n\n- [[\n"
        ),
    },
    {
        "id": "checklist",
        "name": "Checklist",
        "icon": "✅",
        "title": "Checklist",
        "tags": (),
        "description": "A simple list of things to tick off.",
        "body": "- [ ] \n- [ ] \n- [ ] \n",
    },
    {
        "id": "book",
        "name": "Book notes",
        "icon": "📚",
        "title": "Book notes",
        "tags": ("reading",),
        "description": "Title, takeaways, quotes and action points.",
        "body": (
            "**Title:** \n**Author:** \n\n"
            "## Takeaways\n\n- \n\n"
            "## Quotes\n\n> \n\n"
            "## Actions\n\n- [ ] \n"
        ),
    },
    {
        "id": "howto",
        "name": "How-to / runbook",
        "icon": "🔧",
        "title": "How-to",
        "tags": ("howto",),
        "description": "Steps you can follow again later, with the gotchas.",
        "body": (
            "## Steps\n\n1. \n\n"
            "## Verify\n\n- \n\n"
            "## If it goes wrong\n\n- \n"
        ),
    },
    {
        "id": "recipe",
        "name": "Recipe",
        "icon": "🍲",
        "title": "Recipe",
        "tags": ("recipe",),
        "description": "Ingredients and method, sized for the kitchen.",
        "body": (
            "**Serves:** \n**Time:** \n\n"
            "## Ingredients\n\n- \n\n"
            "## Method\n\n1. \n"
        ),
    },
)

TEMPLATES_BY_ID = {template["id"]: template for template in TEMPLATES}


def templates() -> list[dict]:
    """The starting points offered when a page is created, without the bodies."""
    return [
        {
            "id": template["id"],
            "name": template["name"],
            "icon": template["icon"],
            "description": template["description"],
            "tags": list(template["tags"]),
        }
        for template in TEMPLATES
    ]


# --------------------------------------------------------------------------
# Links
# --------------------------------------------------------------------------
def code_spans_removed(body: str) -> str:
    """The text with fenced blocks and inline code spans blanked out.

    A `[[link]]` written inside a code sample is a code sample. The browser
    renderer skips those, so resolution has to skip them too or the sidebar
    would disagree with the page in front of the reader.
    """
    lines: list[str] = []
    fenced = False
    for line in (body or "").split("\n"):
        if FENCE_RE.match(line):
            fenced = not fenced
            lines.append("")
            continue
        lines.append("" if fenced else CODE_SPAN_RE.sub(" ", line))
    return "\n".join(lines)


def wiki_links(body: str) -> list[str]:
    """Page titles referenced as [[Title]], in order and without repeats."""
    names: list[str] = []
    seen: set[str] = set()
    for match in LINK_RE.finditer(code_spans_removed(body)):
        name = " ".join(match.group(1).split())
        if not name or name.lower() in seen:
            continue
        seen.add(name.lower())
        names.append(name)
        if len(names) >= MAX_LINKS:
            break
    return names


def link_context(settings: Settings, pages: list[dict] | None = None) -> dict[str, dict]:
    """Resolve [[Title]] references for every page in one pass.

    Returns, per page id: the pages it links to, the titles it mentions that do
    not exist yet, and the pages that link back to it. Titles are matched
    case-insensitively; the first page with a title wins when titles collide.
    """
    if pages is None:
        pages = list_pages(settings)
    by_title: dict[str, str] = {}
    for page in pages:
        by_title.setdefault((page["title"] or "").strip().lower(), page["id"])
    titles = {page["id"]: page["title"] or "Untitled" for page in pages}
    context: dict[str, dict] = {}
    for page in pages:
        links: list[dict] = []
        missing: list[str] = []
        seen: set[str] = set()
        for name in wiki_links(page["body"]):
            target = by_title.get(name.lower())
            if target is None:
                if name not in missing:
                    missing.append(name)
            elif target != page["id"] and target not in seen:
                seen.add(target)
                links.append({"id": target, "title": titles[target]})
        context[page["id"]] = {"links": links, "missing_links": missing, "backlinks": []}
    for page in pages:
        for link in context[page["id"]]["links"]:
            backlinks = context[link["id"]]["backlinks"]
            if len(backlinks) < MAX_BACKLINKS:
                backlinks.append({"id": page["id"], "title": titles[page["id"]]})
    return context


def with_links(settings: Settings, page: dict) -> dict:
    """Attach the link triple above to one page, for the page detail route."""
    context = link_context(settings).get(page["id"])
    if context:
        page.update(context)
    else:
        page.update({"links": [], "missing_links": [], "backlinks": []})
    return page





# --------------------------------------------------------------------------
# Reads
# --------------------------------------------------------------------------

def _tags_for(conn, page_ids: list[str]) -> dict[str, list[str]]:
    if not page_ids:
        return {}
    placeholders = ",".join("?" for _ in page_ids)
    rows = conn.execute(
        f"SELECT page_id, tag FROM notebook_tags WHERE page_id IN ({placeholders}) ORDER BY tag",
        page_ids,
    ).fetchall()
    result: dict[str, list[str]] = {}
    for row in rows:
        result.setdefault(row["page_id"], []).append(row["tag"])
    return result


def _to_dict(row, tags: list[str]) -> dict:
    return {
        "id": row["id"],
        "parent_id": row["parent_id"] or "",
        "title": row["title"],
        "body": row["body"],
        "icon": row["icon"],
        "pinned": bool(row["pinned"]),
        "position": row["position"],
        "rev": row["rev"],
        "source": row["source"],
        "tags": tags,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "updated_by": row["updated_by"],
        "deleted_at": row["deleted_at"],
        "excerpt": _excerpt(row["body"]),
    }


def _excerpt(body: str, limit: int = 140) -> str:
    text = re.sub(r"[#*_`>\[\]]+", " ", body or "")
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]


def list_pages(settings: Settings, *, include_trash: bool = False) -> list[dict]:
    with db.session(settings) as conn:
        if include_trash:
            rows = conn.execute(
                "SELECT * FROM notebook_pages ORDER BY deleted_at IS NOT NULL, position, lower(title)"
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM notebook_pages WHERE deleted_at IS NULL "
                "ORDER BY position, lower(title)"
            ).fetchall()
        tags = _tags_for(conn, [row["id"] for row in rows])
    return [_to_dict(row, tags.get(row["id"], [])) for row in rows]


def tree(pages: list[dict]) -> list[dict]:
    """Nest pages by parent. Orphans (a trashed parent) are shown at the root."""
    by_id = {page["id"]: {**page, "children": []} for page in pages}
    roots: list[dict] = []
    for page in by_id.values():
        parent = by_id.get(page["parent_id"]) if page["parent_id"] else None
        if parent is None or page["parent_id"] == page["id"]:
            roots.append(page)
        else:
            parent["children"].append(page)
    return roots


def tag_counts(settings: Settings) -> list[dict]:
    with db.session(settings) as conn:
        rows = conn.execute(
            "SELECT t.tag AS tag, COUNT(*) AS count FROM notebook_tags t "
            "JOIN notebook_pages p ON p.id = t.page_id "
            "WHERE p.deleted_at IS NULL GROUP BY t.tag ORDER BY count DESC, t.tag"
        ).fetchall()
    return [{"tag": row["tag"], "count": row["count"]} for row in rows]


def get_page(settings: Settings, page_id: str) -> dict:
    if not PAGE_ID_RE.match(page_id or ""):
        raise NotebookError("invalid_page", "That page identifier is malformed.", 400)
    with db.session(settings) as conn:
        row = conn.execute("SELECT * FROM notebook_pages WHERE id = ?", (page_id,)).fetchone()
        if row is None:
            raise NotebookError("not_found", "That page does not exist.", 404)
        tags = _tags_for(conn, [row["id"]])
    page = _to_dict(row, tags.get(row["id"], []))
    page["path"] = _breadcrumb(settings, page)
    return page


def _breadcrumb(settings: Settings, page: dict) -> list[dict]:
    chain: list[dict] = []
    seen: set[str] = set()
    current = page
    while current and current["id"] not in seen:
        seen.add(current["id"])
        chain.append({"id": current["id"], "title": current["title"] or "Untitled"})
        parent_id = current.get("parent_id") or ""
        if not parent_id or not PAGE_ID_RE.match(parent_id):
            break
        with db.session(settings) as conn:
            row = conn.execute(
                "SELECT id, title, parent_id FROM notebook_pages WHERE id = ?", (parent_id,)
            ).fetchone()
        current = {"id": row["id"], "title": row["title"], "parent_id": row["parent_id"] or ""} if row else None
    return list(reversed(chain))


def search(settings: Settings, query: str, limit: int = MAX_SEARCH) -> list[dict]:
    text = (query or "").strip()
    if len(text) < 2:
        raise NotebookError("query_too_short", "Type at least two characters to search.")
    # LIKE, not FTS5: full-text search is not compiled into every SQLite build,
    # and silently failing over would be worse than a slower honest search.
    like = f"%{text.lower()}%"
    with db.session(settings) as conn:
        # Tags are searched too: the interface puts them right beside the search
        # box, and a page filed under #guests should be findable by that word.
        rows = conn.execute(
            "SELECT DISTINCT p.* FROM notebook_pages p "
            "LEFT JOIN notebook_tags t ON t.page_id = p.id "
            "WHERE p.deleted_at IS NULL AND (lower(p.title) LIKE ? OR lower(p.body) LIKE ? "
            "OR lower(t.tag) LIKE ?) ORDER BY p.updated_at DESC LIMIT ?",
            (like, like, like, max(1, min(limit, MAX_SEARCH))),
        ).fetchall()
        tags = _tags_for(conn, [row["id"] for row in rows])
    results: list[dict] = []
    for row in rows:
        page = _to_dict(row, tags.get(row["id"], []))
        match = _match_excerpt(row["title"], row["body"], text)
        if not match:
            # Matched on a tag alone: say so rather than showing a blank line.
            hit = next((tag for tag in page["tags"] if text.lower() in tag), "")
            match = f"tag: {hit}" if hit else ""
        results.append(
            {
                "id": page["id"],
                "title": page["title"],
                "icon": page["icon"],
                "tags": page["tags"],
                "updated_at": page["updated_at"],
                "pinned": page["pinned"],
                "match": match,
            }
        )
    return results


def _match_excerpt(title: str, body: str, query: str, span: int = 70) -> str:
    needle = query.lower()
    haystack = (body or "").lower()
    index = haystack.find(needle)
    if index < 0:
        return _excerpt(title) if needle in (title or "").lower() else _excerpt(body)
    start = max(0, index - span)
    end = min(len(body), index + len(query) + span)
    fragment = re.sub(r"\s+", " ", body[start:end]).strip()
    return f"{'…' if start else ''}{fragment}{'…' if end < len(body) else ''}"


# --------------------------------------------------------------------------
# Writes
# --------------------------------------------------------------------------

def _count_pages(conn) -> int:
    return int(conn.execute("SELECT COUNT(*) AS n FROM notebook_pages").fetchone()["n"])


def _assert_parent(conn, parent_id: str, *, child_id: str = "") -> str:
    if not parent_id:
        return ""
    if not PAGE_ID_RE.match(parent_id):
        raise NotebookError("invalid_parent", "That parent identifier is malformed.")
    row = conn.execute(
        "SELECT id, deleted_at FROM notebook_pages WHERE id = ?", (parent_id,)
    ).fetchone()
    if row is None or row["deleted_at"]:
        raise NotebookError("invalid_parent", "The destination page does not exist.", 404)
    if child_id:
        # Walking up from the destination must never reach the page being
        # moved: that would detach the whole subtree into a cycle.
        seen: set[str] = set()
        current = parent_id
        while current and current not in seen:
            if current == child_id:
                raise NotebookError("invalid_parent", "A page cannot be moved inside itself.")
            seen.add(current)
            row = conn.execute("SELECT parent_id FROM notebook_pages WHERE id = ?", (current,)).fetchone()
            current = (row["parent_id"] or "") if row else ""
    return parent_id


def _next_position(conn, parent_id: str) -> int:
    row = conn.execute(
        "SELECT COALESCE(MAX(position), 0) AS pos FROM notebook_pages WHERE "
        "COALESCE(parent_id, '') = ?",
        (parent_id,),
    ).fetchone()
    return int(row["pos"]) + 1


def _write_tags(conn, page_id: str, tags: list[str]) -> None:
    conn.execute("DELETE FROM notebook_tags WHERE page_id = ?", (page_id,))
    for tag in tags:
        conn.execute("INSERT INTO notebook_tags(page_id, tag) VALUES (?, ?)", (page_id, tag))


def create_page(
    settings: Settings,
    *,
    title: str = "",
    parent_id: str = "",
    template: str = "",
    actor: str = "local",
) -> dict:
    """Create a page, optionally seeded from one of the built-in templates."""
    starting = TEMPLATES_BY_ID.get(str(template).strip().lower()) if template else None
    if template and starting is None:
        raise NotebookError("unknown_template", "That is not one of Aurora's starting points.")
    text = _check_title(title) or (starting["title"] if starting and starting["title"] else "Untitled")
    body = _check_body(starting["body"]) if starting else ""
    icon = str(starting["icon"])[:8] if starting else ""
    tags = list(starting["tags"]) if starting else []
    with db.session(settings) as conn:
        if _count_pages(conn) >= MAX_PAGES:
            raise NotebookError("notebook_full", f"The Notebook holds at most {MAX_PAGES} pages.")
        parent = _assert_parent(conn, parent_id)
        now = db.utcnow()
        page_id = _page_id()
        conn.execute(
            "INSERT INTO notebook_pages(id, parent_id, title, body, icon, position, rev, created_at, "
            "updated_at, updated_by) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (page_id, parent or None, text, body, icon, _next_position(conn, parent), 1, now, now, actor),
        )
        if tags:
            _write_tags(conn, page_id, tags)
        db.audit(
            conn, actor, "notebook.create", page_id, "ok",
            f"title={text!r} parent={parent or 'root'}" + (f" template={starting['id']}" if starting else ""),
        )
    return get_page(settings, page_id)


def update_page(
    settings: Settings,
    page_id: str,
    *,
    actor: str = "local",
    rev: int | None = None,
    title: str | None = None,
    body: str | None = None,
    icon: str | None = None,
    pinned: bool | None = None,
    tags: list[str] | None = None,
) -> dict:
    """Apply a partial update. ``rev`` is optimistic concurrency, not a lock."""
    with db.session(settings) as conn:
        row = conn.execute("SELECT * FROM notebook_pages WHERE id = ?", (page_id,)).fetchone()
        if row is None or row["deleted_at"]:
            raise NotebookError("not_found", "That page does not exist.", 404)
        if rev is not None and int(rev) != int(row["rev"]):
            raise NotebookError(
                "stale_revision",
                "This page changed in another tab or device. Reload it before saving.",
                409,
            )
        next_title = (_check_title(title) or "Untitled") if title is not None else row["title"]
        next_body = _check_body(body) if body is not None else row["body"]
        if (next_title, next_body) != (row["title"], row["body"]):
            # The text is about to change, so what it replaced is kept first.
            _snapshot(conn, row, _tags_for(conn, [page_id]).get(page_id, []), actor)
        fields: list[str] = []
        values: list[object] = []
        if title is not None:
            fields.append("title = ?")
            values.append(next_title)
        if body is not None:
            fields.append("body = ?")
            values.append(next_body)
        if icon is not None:
            fields.append("icon = ?")
            values.append(str(icon)[:8])
        if pinned is not None:
            fields.append("pinned = ?")
            values.append(1 if pinned else 0)
        clear_source = False
        if body is not None and row["source"]:
            # The export on disk no longer matches this page.
            clear_source = True
        now = db.utcnow()
        fields.extend(["rev = rev + 1", "updated_at = ?", "updated_by = ?"])
        values.extend([now, actor])
        if clear_source:
            fields.append("source = ''")
        conn.execute(f"UPDATE notebook_pages SET {', '.join(fields)} WHERE id = ?", (*values, page_id))
        if tags is not None:
            _write_tags(conn, page_id, normalise_tags(tags))
        changed = [name for name, value in (("title", title), ("body", body), ("icon", icon), ("pinned", pinned), ("tags", tags)) if value is not None]
        db.audit(conn, actor, "notebook.update", page_id, "ok", "fields=" + ",".join(changed or ["none"]))
    return get_page(settings, page_id)


def move_page(
    settings: Settings, page_id: str, *, parent_id: str = "", position: int | None = None,
    actor: str = "local",
) -> dict:
    with db.session(settings) as conn:
        row = conn.execute("SELECT * FROM notebook_pages WHERE id = ?", (page_id,)).fetchone()
        if row is None or row["deleted_at"]:
            raise NotebookError("not_found", "That page does not exist.", 404)
        parent = _assert_parent(conn, parent_id, child_id=page_id)
        slot = int(position) if position is not None else _next_position(conn, parent)
        conn.execute(
            "UPDATE notebook_pages SET parent_id = ?, position = ?, rev = rev + 1, updated_at = ?, "
            "updated_by = ? WHERE id = ?",
            (parent or None, slot, db.utcnow(), actor, page_id),
        )
        db.audit(conn, actor, "notebook.move", page_id, "ok", f"parent={parent or 'root'} position={slot}")
    return get_page(settings, page_id)


def duplicate_page(settings: Settings, page_id: str, *, actor: str = "local") -> dict:
    with db.session(settings) as conn:
        row = conn.execute("SELECT * FROM notebook_pages WHERE id = ?", (page_id,)).fetchone()
        if row is None or row["deleted_at"]:
            raise NotebookError("not_found", "That page does not exist.", 404)
        if _count_pages(conn) >= MAX_PAGES:
            raise NotebookError("notebook_full", f"The Notebook holds at most {MAX_PAGES} pages.")
        now = db.utcnow()
        new_id = _page_id()
        title = f"{row['title']} (copy)"[:MAX_TITLE]
        conn.execute(
            "INSERT INTO notebook_pages(id, parent_id, title, body, icon, position, rev, created_at, "
            "updated_at, updated_by) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (
                new_id,
                row["parent_id"],
                title,
                row["body"],
                row["icon"],
                _next_position(conn, row["parent_id"] or ""),
                1,
                now,
                now,
                actor,
            ),
        )
        tags = _tags_for(conn, [row["id"]]).get(row["id"], [])
        _write_tags(conn, new_id, tags)
        db.audit(conn, actor, "notebook.duplicate", new_id, "ok", f"from={page_id}")
    return get_page(settings, new_id)


def _subtree_ids(conn, page_id: str) -> list[str]:
    rows = conn.execute(
        "WITH RECURSIVE sub(id) AS ("
        "SELECT id FROM notebook_pages WHERE id = ? "
        "UNION ALL SELECT p.id FROM notebook_pages p JOIN sub ON p.parent_id = sub.id"
        ") SELECT id FROM sub",
        (page_id,),
    ).fetchall()
    return [row["id"] for row in rows]


def trash_page(settings: Settings, page_id: str, *, actor: str = "local") -> dict:
    with db.session(settings) as conn:
        row = conn.execute("SELECT * FROM notebook_pages WHERE id = ?", (page_id,)).fetchone()
        if row is None:
            raise NotebookError("not_found", "That page does not exist.", 404)
        if row["deleted_at"]:
            raise NotebookError("already_deleted", "That page is already in the trash.", 409)
        ids = _subtree_ids(conn, page_id)
        now = db.utcnow()
        placeholders = ",".join("?" for _ in ids)
        conn.execute(
            f"UPDATE notebook_pages SET deleted_at = ?, rev = rev + 1, updated_at = ? "
            f"WHERE id IN ({placeholders})",
            (now, now, *ids),
        )
        db.audit(conn, actor, "notebook.trash", page_id, "ok", f"pages={len(ids)}")
    return {"ok": True, "trashed": len(ids), "id": page_id}


def restore_page(settings: Settings, page_id: str, *, actor: str = "local") -> dict:
    """Bring a page back, and the pages it took to the trash with it."""
    with db.session(settings) as conn:
        row = conn.execute("SELECT * FROM notebook_pages WHERE id = ?", (page_id,)).fetchone()
        if row is None:
            raise NotebookError("not_found", "That page does not exist.", 404)
        if not row["deleted_at"]:
            raise NotebookError("not_deleted", "That page is not in the trash.", 409)
        parent = row["parent_id"] or ""
        note = ""
        if parent:
            parent_row = conn.execute(
                "SELECT deleted_at FROM notebook_pages WHERE id = ?", (parent,)
            ).fetchone()
            if parent_row is None or parent_row["deleted_at"]:
                # Restoring into a trashed parent would hide the page again, so
                # it comes back at the top level instead.
                parent = ""
                note = "parent still in trash; restored at the top level"
        # The subtree comes back with the page: trashing took it away as a unit.
        ids = _subtree_ids(conn, page_id)
        placeholders = ",".join("?" for _ in ids)
        now = db.utcnow()
        conn.execute(
            f"UPDATE notebook_pages SET deleted_at = NULL, rev = rev + 1, updated_at = ? "
            f"WHERE id IN ({placeholders}) AND deleted_at IS NOT NULL",
            (now, *ids),
        )
        conn.execute(
            "UPDATE notebook_pages SET parent_id = ?, rev = rev + 1, updated_at = ? WHERE id = ?",
            (parent or None, now, page_id),
        )
        db.audit(
            conn, actor, "notebook.restore", page_id, "ok",
            note or f"pages={len(ids)}",
        )
    return get_page(settings, page_id)


def purge_page(settings: Settings, page_id: str, *, actor: str = "local") -> dict:
    with db.session(settings) as conn:
        row = conn.execute("SELECT * FROM notebook_pages WHERE id = ?", (page_id,)).fetchone()
        if row is None:
            raise NotebookError("not_found", "That page does not exist.", 404)
        ids = _subtree_ids(conn, page_id)
        conn.execute("DELETE FROM notebook_pages WHERE id = ?", (page_id,))
        remaining = conn.execute(
            "SELECT COUNT(*) AS n FROM notebook_pages WHERE id IN (" + ",".join("?" for _ in ids) + ")",
            ids,
        ).fetchone()
        db.audit(conn, actor, "notebook.purge", page_id, "ok", f"subtree={len(ids)}")
    return {"ok": True, "purged": len(ids), "remaining": int(remaining["n"])}


# --------------------------------------------------------------------------
# Journal
# --------------------------------------------------------------------------

def _journal_page(settings: Settings, *, actor: str = "local") -> dict:
    """The folder page daily notes live under, created the first time it is used."""
    with db.session(settings) as conn:
        row = conn.execute(
            "SELECT id FROM notebook_pages WHERE deleted_at IS NULL AND lower(title) = ? "
            "AND COALESCE(parent_id, '') = '' ORDER BY position LIMIT 1",
            (JOURNAL_TITLE.lower(),),
        ).fetchone()
    if row is not None:
        return get_page(settings, row["id"])
    page = create_page(settings, title=JOURNAL_TITLE, actor=actor)
    return update_page(settings, page["id"], icon=JOURNAL_ICON, tags=["journal"], actor=actor)


def daily_page(settings: Settings, *, day: str = "", actor: str = "local") -> dict:
    """Open the journal page for a day, creating it under Journal if it is new.

    The default date is the server's local date: a journal on a home server
    should follow the clock on the wall, not UTC. `day` may be any calendar
    date, so a missed day can still be filled in.
    """
    stamp = (day or "").strip()
    if stamp:
        if not DAY_RE.match(stamp):
            raise NotebookError("invalid_day", "Use a date like 2026-10-26.")
        try:
            date.fromisoformat(stamp)
        except ValueError:
            raise NotebookError("invalid_day", "That date does not exist.") from None
    else:
        stamp = datetime.now().date().isoformat()

    journal = _journal_page(settings, actor=actor)
    with db.session(settings) as conn:
        row = conn.execute(
            "SELECT id FROM notebook_pages WHERE deleted_at IS NULL AND parent_id = ? "
            "AND title = ? ORDER BY position LIMIT 1",
            (journal["id"], stamp),
        ).fetchone()
    if row is not None:
        return {
            "page": get_page(settings, row["id"]),
            "created": False,
            "journal_id": journal["id"],
            "day": stamp,
        }
    page = create_page(settings, title=stamp, parent_id=journal["id"], template=DAILY_TEMPLATE, actor=actor)
    return {"page": page, "created": True, "journal_id": journal["id"], "day": stamp}


# --------------------------------------------------------------------------
# History
# --------------------------------------------------------------------------

def _plain(body: str) -> str:
    """Markdown reduced to one line of text, for previews and diffs."""
    text = re.sub(r"```[\s\S]*?```", " ", body or "")
    text = re.sub(r"[#*_>`~\[\]()!-]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _tags_from_column(value: str) -> list[str]:
    return [tag for tag in (value or "").split(", ") if tag]


def _snapshot(conn, row, tags: list[str], actor: str) -> None:
    """Keep the version a save is about to replace, then trim the oldest.

    Bounded on purpose: a page edited every day for a year should not grow the
    database without limit, and the newest versions are the ones anyone wants
    back. The trim is by rev, not by insertion time, so a restore cannot push
    an older version out of the list.
    """
    conn.execute(
        "INSERT INTO notebook_revisions(page_id, rev, title, body, tags, saved_at, saved_by) "
        "VALUES (?,?,?,?,?,?,?)",
        (row["id"], int(row["rev"]), row["title"], row["body"], ", ".join(tags), db.utcnow(), actor),
    )
    conn.execute(
        "DELETE FROM notebook_revisions WHERE page_id = ? AND id NOT IN ("
        "SELECT id FROM notebook_revisions WHERE page_id = ? ORDER BY rev DESC LIMIT ?)",
        (row["id"], row["id"], MAX_REVISIONS),
    )


def list_revisions(settings: Settings, page_id: str, limit: int = MAX_REVISIONS) -> dict:
    """The kept versions of a page, newest first, without their full bodies."""
    with db.session(settings) as conn:
        page = conn.execute("SELECT id, rev FROM notebook_pages WHERE id = ?", (page_id,)).fetchone()
        if page is None:
            raise NotebookError("not_found", "That page does not exist.", 404)
        rows = conn.execute(
            "SELECT rev, title, body, tags, saved_at, saved_by FROM notebook_revisions "
            "WHERE page_id = ? ORDER BY rev DESC LIMIT ?",
            (page_id, max(1, min(int(limit), MAX_REVISIONS))),
        ).fetchall()
    items = [
        {
            "rev": int(entry["rev"]),
            "title": entry["title"],
            "tags": _tags_from_column(entry["tags"]),
            "saved_at": entry["saved_at"],
            "saved_by": entry["saved_by"],
            "words": len(_plain(entry["body"]).split(" ")) if _plain(entry["body"]) else 0,
            "preview": _plain(entry["body"])[:180],
        }
        for entry in rows
    ]
    return {"page_id": page_id, "current_rev": int(page["rev"]), "count": len(items), "items": items, "limit": MAX_REVISIONS}


def read_revision(settings: Settings, page_id: str, rev: int) -> dict:
    """One kept version, in full, so it can be read before it is restored."""
    with db.session(settings) as conn:
        row = conn.execute(
            "SELECT * FROM notebook_revisions WHERE page_id = ? AND rev = ?", (page_id, int(rev))
        ).fetchone()
    if row is None:
        raise NotebookError("not_found", "That version is not kept any more.", 404)
    return {
        "rev": int(row["rev"]),
        "title": row["title"],
        "body": row["body"],
        "tags": _tags_from_column(row["tags"]),
        "saved_at": row["saved_at"],
        "saved_by": row["saved_by"],
    }


def restore_revision(settings: Settings, page_id: str, rev: int, *, actor: str = "local") -> dict:
    """Put an old version back as an ordinary save.

    The text being replaced is snapshotted by the update itself, so restoring
    the wrong version is undone the same way any other edit is.
    """
    revision = read_revision(settings, page_id, rev)
    with db.session(settings) as conn:
        db.audit(conn, actor, "notebook.restore_revision", page_id, "ok", f"rev={int(rev)}")
    return update_page(
        settings,
        page_id,
        actor=actor,
        title=revision["title"],
        body=revision["body"],
        tags=revision["tags"],
    )


# --------------------------------------------------------------------------
# Export / import
# --------------------------------------------------------------------------

def _front_matter(page: dict) -> str:
    tags = ", ".join(page["tags"])
    return (
        "---\n"
        f"title: {page['title']}\n"
        f"tags: {tags}\n"
        f"updated: {page['updated_at']}\n"
        "aurora: 1\n"
        "---\n\n"
    )


def _parse_front_matter(text: str) -> tuple[dict, str]:
    if not text.startswith("---\n"):
        return {}, text
    end = text.find("\n---", 4)
    if end < 0:
        return {}, text
    head = text[4:end]
    body = text[end + 4 :].lstrip("\n")
    meta: dict[str, str] = {}
    for line in head.splitlines():
        key, _, value = line.partition(":")
        if key.strip():
            meta[key.strip().lower()] = value.strip()
    return meta, body


def export_page(settings: Settings, page_id: str, *, actor: str = "local") -> dict:
    page = get_page(settings, page_id)
    folder = settings.library_root / EXPORT_FOLDER
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise NotebookError("export_failed", f"The Notes folder could not be created: {exc}", 500) from exc
    document = _front_matter(page) + (page["body"] or "") + "\n"

    # Re-exporting a page keeps its file; a name clash with a different page
    # gets a suffix rather than overwriting someone else's note.
    with db.session(settings) as conn:
        others = {
            row["source"]
            for row in conn.execute(
                "SELECT source FROM notebook_pages WHERE source != '' AND id != ?", (page_id,)
            ).fetchall()
        }
    name = Path(page["source"]).name if page["source"] else f"{_slug(page['title'])}.md"
    if not name.endswith(tuple(IMPORT_SUFFIXES)):
        name = f"{Path(name).stem}.md"
    candidate = name
    counter = 2
    while f"{EXPORT_FOLDER}/{candidate}" in others or (
        (folder / candidate).exists() and page["source"] != f"{EXPORT_FOLDER}/{candidate}"
    ):
        candidate = f"{Path(name).stem}-{counter}.md"
        counter += 1
        if counter > 50:
            raise NotebookError("export_failed", "Too many files with that name in the Notes folder.", 409)
    target = folder / candidate
    try:
        # newline="\n" so an exported note is byte-identical on Windows and on
        # the Pi, and stays a clean diff in git or an editor.
        target.write_text(document, encoding="utf-8", newline="\n")
    except OSError as exc:
        raise NotebookError("export_failed", f"The note could not be written: {exc}", 500) from exc

    relative = f"{EXPORT_FOLDER}/{candidate}"
    with db.session(settings) as conn:
        conn.execute("UPDATE notebook_pages SET source = ? WHERE id = ?", (relative, page_id))
        db.audit(conn, actor, "notebook.export", page_id, "ok", relative)
    return {
        "ok": True,
        "path": relative,
        "absolute": str(target),
        "bytes": len(document.encode("utf-8")),
        "root_id": "library",
    }


def import_pages(settings: Settings, *, folder: str = EXPORT_FOLDER, actor: str = "local") -> dict:
    """Bring markdown files from a library folder in as pages.

    Only the library folder named is read, no path may be supplied beyond it,
    and files already imported (by recorded source) are skipped so a repeated
    import cannot duplicate a notebook.
    """
    name = (folder or EXPORT_FOLDER).strip().strip("/")
    if not name or name.startswith(".") or "/" in name or "\\" in name:
        raise NotebookError("invalid_folder", "Imports come from one folder in the library, by name.")
    target = settings.library_root / name
    if not target.is_dir():
        raise NotebookError("not_found", f"The library folder '{name}' does not exist.", 404)

    with db.session(settings) as conn:
        known = {
            row["source"]
            for row in conn.execute("SELECT source FROM notebook_pages WHERE source != ''").fetchall()
        }
        existing = _count_pages(conn)

    imported: list[str] = []
    skipped: list[str] = []
    for path in sorted(target.iterdir()):
        if not path.is_file() or path.suffix.lower() not in IMPORT_SUFFIXES:
            continue
        relative = f"{name}/{path.name}"
        if relative in known:
            skipped.append(relative)
            continue
        if existing + len(imported) >= MAX_PAGES:
            raise NotebookError("notebook_full", f"The Notebook holds at most {MAX_PAGES} pages.")
        try:
            text = path.read_text(encoding="utf-8", errors="replace")[:MAX_BODY]
        except OSError as exc:
            raise NotebookError("import_failed", f"{path.name} could not be read: {exc}", 500) from exc
        meta, body = _parse_front_matter(text)
        title = _check_title(meta.get("title", "")) or _check_title(path.stem)
        tags = normalise_tags([part for part in (meta.get("tags", "") or "").split(",") if part.strip()])
        with db.session(settings) as conn:
            now = db.utcnow()
            page_id = _page_id()
            conn.execute(
                "INSERT INTO notebook_pages(id, parent_id, title, body, position, rev, source, "
                "created_at, updated_at, updated_by) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    page_id,
                    None,
                    title,
                    body,
                    _next_position(conn, ""),
                    1,
                    relative,
                    now,
                    now,
                    actor,
                ),
            )
            _write_tags(conn, page_id, tags)
            db.audit(conn, actor, "notebook.import", page_id, "ok", relative)
        imported.append(relative)

    return {
        "ok": True,
        "folder": name,
        "imported": imported,
        "skipped": skipped,
        "count": len(imported),
    }


def summary(settings: Settings) -> dict:
    pages = list_pages(settings)
    with db.session(settings) as conn:
        trashed = conn.execute(
            "SELECT COUNT(*) AS n FROM notebook_pages WHERE deleted_at IS NOT NULL"
        ).fetchone()["n"]
    words = sum(len((page["body"] or "").split()) for page in pages)
    return {
        "pages": len(pages),
        "pinned": sum(1 for page in pages if page["pinned"]),
        "trashed": int(trashed),
        "words": words,
        "tags": tag_counts(settings),
        "limits": {
            "title": MAX_TITLE,
            "body": MAX_BODY,
            "tags": MAX_TAGS,
            "tag": MAX_TAG,
            "pages": MAX_PAGES,
            "links": MAX_LINKS,
        },
        "export_folder": EXPORT_FOLDER,
        "journal_title": JOURNAL_TITLE,
        "today": datetime.now().date().isoformat(),
    }
