"""Explicit, validated record storage for Aurora's personal modules.

Five V2 modules are the same shape: a table of dated records the owner types in.
Rather than five near-copies of the same validation, each module declares its
fields here and this module does the rest — cleaning, ordering, audit and the
public dict the interface reads.

It is deliberately not generic beyond that. Every column is declared with its
type and limits, table names come from code constants rather than requests, and
there is no dynamic SQL assembled from user input.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass
from typing import Any, Callable

from aurora_api import db
from aurora_api.config import Settings

MAX_LIMIT = 500
DATE_FORMAT = "%Y-%m-%d"


def today() -> str:
    return time.strftime(DATE_FORMAT, time.gmtime())


class RecordError(RuntimeError):
    def __init__(self, code: str, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


@dataclass(frozen=True)
class Field:
    """One declared column. Nothing outside this declaration is writable."""

    name: str
    label: str
    kind: str = "text"  # text | int | date | choice
    required: bool = False
    max_length: int = 200
    choices: tuple[str, ...] = ()
    minimum: int = 0
    maximum: int = 100000
    default: Any = ""


@dataclass(frozen=True)
class Spec:
    """A module's table plus the fields it will accept."""

    key: str
    table: str
    label: str
    fields: tuple[Field, ...]
    order: str = "created_at DESC"
    # Optional cross-record check (for example "this album must exist").
    # It sees the cleaned, merged record and raises RecordError to reject it.
    validate: Callable[[Settings, dict], None] | None = None


def _clean(field: Field, value: Any) -> Any:
    if value is None:
        value = field.default() if callable(field.default) else field.default

    if field.kind == "int":
        if isinstance(value, bool) or not isinstance(value, int):
            raise RecordError("invalid_value", f"{field.label} must be a whole number.")
        if not field.minimum <= value <= field.maximum:
            raise RecordError(
                "invalid_value",
                f"{field.label} must be between {field.minimum} and {field.maximum}.",
            )
        return value

    text = str(value).strip() if value is not None else ""

    if field.kind == "date":
        if not text:
            if field.required:
                raise RecordError("invalid_value", f"{field.label} needs a date (YYYY-MM-DD).")
            return ""
        try:
            time.strptime(text, DATE_FORMAT)
        except ValueError:
            raise RecordError(
                "invalid_value", f"{field.label} must be a date in the form YYYY-MM-DD."
            ) from None
        return text

    if field.kind == "choice":
        if text not in field.choices:
            raise RecordError(
                "invalid_value", f"{field.label} must be one of: {', '.join(field.choices)}."
            )
        return text

    if len(text) > field.max_length:
        raise RecordError(
            "invalid_value", f"{field.label} is longer than {field.max_length} characters."
        )
    if field.required and not text:
        raise RecordError("invalid_value", f"{field.label} is required.")
    return text


def _values(spec: Spec, payload: dict[str, Any], *, partial: bool) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise RecordError("invalid_request", "Send the record as a JSON object.")
    cleaned: dict[str, Any] = {}
    for field in spec.fields:
        if partial and field.name not in payload:
            continue
        cleaned[field.name] = _clean(field, payload.get(field.name))
    if partial and not cleaned:
        raise RecordError("invalid_request", "Nothing to change.")
    return cleaned


def _read(conn, spec: Spec, record_id: str) -> dict:
    row = conn.execute(f"SELECT * FROM {spec.table} WHERE id = ?", (record_id,)).fetchone()
    if row is None:
        raise RecordError("not_found", "That record is not here.", 404)
    return dict(row)


def list_records(
    settings: Settings, spec: Spec, *, limit: int = 200, search: str = ""
) -> dict:
    limit = max(1, min(MAX_LIMIT, int(limit)))
    with db.session(settings) as conn:
        rows = [
            dict(row)
            for row in conn.execute(
                f"SELECT * FROM {spec.table} ORDER BY {spec.order} LIMIT ?", (limit,)
            )
        ]
    if search.strip():
        needle = search.strip().lower()
        rows = [
            row for row in rows if needle in " ".join(str(value) for value in row.values()).lower()
        ]
    return {"count": len(rows), "items": rows, "limit": limit, "module": spec.key}


def create(settings: Settings, spec: Spec, payload: dict[str, Any], actor: str) -> dict:
    values = _values(spec, payload, partial=False)
    if spec.validate is not None:
        spec.validate(settings, values)
    record_id = uuid.uuid4().hex
    values["id"] = record_id
    values["created_at"] = db.utcnow()
    columns = list(values)
    sql = (
        f"INSERT INTO {spec.table} ({', '.join(columns)}) "
        f"VALUES ({', '.join('?' for _ in columns)})"
    )
    with db.session(settings) as conn:
        conn.execute(sql, [values[column] for column in columns])
        db.audit(
            conn,
            actor,
            f"{spec.key}.create",
            record_id,
            "ok",
            str(values.get("title") or values.get("name") or spec.label),
        )
        return _read(conn, spec, record_id)


def update(
    settings: Settings, spec: Spec, record_id: str, payload: dict[str, Any], actor: str
) -> dict:
    values = _values(spec, payload, partial=True)
    assignments = ", ".join(f"{column} = ?" for column in values)
    with db.session(settings) as conn:
        existing = _read(conn, spec, record_id)
        if spec.validate is not None:
            spec.validate(settings, {**existing, **values})
        conn.execute(
            f"UPDATE {spec.table} SET {assignments} WHERE id = ?",
            [*values.values(), record_id],
        )
        db.audit(
            conn,
            actor,
            f"{spec.key}.update",
            record_id,
            "ok",
            ", ".join(sorted(values)) or "no fields",
        )
    return {**existing, **values}


def delete(settings: Settings, spec: Spec, record_id: str, actor: str) -> dict:
    with db.session(settings) as conn:
        removed = conn.execute(f"DELETE FROM {spec.table} WHERE id = ?", (record_id,)).rowcount
        if not removed:
            raise RecordError("not_found", "That record is not here.", 404)
        db.audit(conn, actor, f"{spec.key}.delete", record_id, "ok", spec.label)
    return {"ok": True, "removed": int(removed)}


def count(settings: Settings, table: str, where: str = "", params: tuple = ()) -> int:
    """Row count for a table this service owns, used by derived summaries."""
    query = f"SELECT COUNT(*) AS n FROM {table}"
    if where:
        query += f" WHERE {where}"
    with db.session(settings) as conn:
        return int(conn.execute(query, params).fetchone()["n"])


def fields_payload(spec: Spec) -> list[dict]:
    """The declared shape, for a client that would rather not hardcode it."""
    return [
        {
            "name": field.name,
            "label": field.label,
            "kind": field.kind,
            "required": field.required,
            "max_length": field.max_length,
            "choices": list(field.choices),
        }
        for field in spec.fields
    ]

