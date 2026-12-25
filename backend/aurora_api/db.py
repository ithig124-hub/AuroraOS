"""SQLite access and forward-only migrations."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from .config import Settings

_local = threading.local()
_migration_lock = threading.Lock()


def utcnow() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def connect(settings: Settings) -> sqlite3.Connection:
    conn = sqlite3.connect(settings.db_path, timeout=15, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=8000")
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


@contextmanager
def session(settings: Settings) -> Iterator[sqlite3.Connection]:
    """One short-lived connection per unit of work (thread safe)."""
    conn = connect(settings)
    try:
        yield conn
    finally:
        conn.close()


def apply_migrations(settings: Settings) -> list[str]:
    """Apply every migration that has not run yet. Returns applied versions."""
    applied: list[str] = []
    migrations_dir = settings.migrations_dir
    with _migration_lock:
        settings.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = connect(settings)
        try:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS schema_migrations ("
                "version TEXT PRIMARY KEY, applied_at TEXT NOT NULL)"
            )
            rows = conn.execute("SELECT version FROM schema_migrations").fetchall()
            done = {row["version"] for row in rows}
            for path in sorted(migrations_dir.glob("*.sql")):
                version = path.name
                if version in done:
                    continue
                sql = path.read_text(encoding="utf-8")
                conn.execute("BEGIN IMMEDIATE")
                try:
                    for statement in _split_statements(sql):
                        conn.execute(statement)
                    conn.execute(
                        "INSERT INTO schema_migrations(version, applied_at) VALUES (?, ?)",
                        (version, utcnow()),
                    )
                    conn.execute("COMMIT")
                except Exception:
                    conn.execute("ROLLBACK")
                    raise
                applied.append(version)
        finally:
            conn.close()
    return applied


def _split_statements(sql: str) -> list[str]:
    """Split on semicolons at statement level (migrations contain no triggers)."""
    statements: list[str] = []
    buffer: list[str] = []
    for line in sql.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("--"):
            continue
        buffer.append(line)
        if stripped.endswith(";"):
            statement = "\n".join(buffer).strip().rstrip(";").strip()
            if statement:
                statements.append(statement)
            buffer = []
    leftover = "\n".join(buffer).strip()
    if leftover:
        statements.append(leftover)
    return statements


def get_setting(conn: sqlite3.Connection, key: str, default: Any = None) -> Any:
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    if row is None:
        return default
    try:
        return json.loads(row["value"])
    except json.JSONDecodeError:
        return default


def set_setting(conn: sqlite3.Connection, key: str, value: Any, actor: str = "system") -> None:
    conn.execute(
        "INSERT INTO settings(key, value, updated_at, updated_by) VALUES (?, ?, ?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value, "
        "updated_at=excluded.updated_at, updated_by=excluded.updated_by",
        (key, json.dumps(value), utcnow(), actor),
    )


def all_settings(conn: sqlite3.Connection) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for row in conn.execute("SELECT key, value FROM settings ORDER BY key"):
        try:
            result[row["key"]] = json.loads(row["value"])
        except json.JSONDecodeError:
            result[row["key"]] = None
    return result


def insert_notification(
    conn: sqlite3.Connection,
    level: str,
    title: str,
    body: str = "",
    source: str = "system",
    dedupe_key: str = "",
) -> int | None:
    """Insert a notification, collapsing repeats of the same dedupe key."""
    if dedupe_key:
        recent = conn.execute(
            "SELECT id FROM notifications WHERE dedupe_key = ? AND ts > ? "
            "ORDER BY id DESC LIMIT 1",
            (dedupe_key, time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 6 * 3600))),
        ).fetchone()
        if recent is not None:
            return None
    cur = conn.execute(
        "INSERT INTO notifications(ts, level, title, body, source, dedupe_key) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (utcnow(), level, title, body, source, dedupe_key),
    )
    return int(cur.lastrowid)


def audit(
    conn: sqlite3.Connection,
    actor: str,
    action: str,
    target: str = "",
    outcome: str = "ok",
    detail: str = "",
    ip: str = "",
) -> None:
    conn.execute(
        "INSERT INTO audit_log(ts, actor, action, target, outcome, detail, ip) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (utcnow(), actor, action, target, outcome, detail, ip),
    )
