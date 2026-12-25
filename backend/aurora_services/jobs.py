"""Persistent background jobs.

A job survives browser refresh and a service restart because its state lives in
SQLite. Jobs that were running when the process died are marked `interrupted`
with a recovery note rather than being silently lost. Cancellation is
cooperative: long operations check `ctx.cancelled()` and stop at a safe point.
"""

from __future__ import annotations

import json
import threading
import time
import traceback
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Callable

from aurora_api import db
from aurora_api.config import Settings

TERMINAL = {"succeeded", "failed", "cancelled", "interrupted"}
ProgressFn = Callable[[float, str], None]
REGISTRY: dict[str, Callable[["JobContext"], dict]] = {}


def register(kind: str):
    def decorator(fn: Callable[["JobContext"], dict]):
        REGISTRY[kind] = fn
        return fn

    return decorator


class Cancelled(Exception):
    pass


@dataclass
class JobContext:
    settings: Settings
    job_id: str
    kind: str
    payload: dict
    actor: str
    _manager: "JobManager"
    _last_write: float = 0.0

    def progress(self, fraction: float, message: str = "") -> None:
        self._manager._write_progress(self, fraction, message)

    def check(self) -> None:
        if self._manager.is_cancelled(self.job_id):
            raise Cancelled()

    def cancelled(self) -> bool:
        return self._manager.is_cancelled(self.job_id)


class JobManager:
    def __init__(self, settings: Settings, workers: int = 2):
        self.settings = settings
        self._pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="aurora-job")
        self._cancelled: set[str] = set()
        self._lock = threading.Lock()
        self._started = False

    # -- lifecycle ---------------------------------------------------------
    def start(self) -> None:
        if self._started:
            return
        self._started = True
        with db.session(self.settings) as conn:
            rows = conn.execute(
                "SELECT id FROM jobs WHERE state IN ('queued','running')"
            ).fetchall()
            for row in rows:
                conn.execute(
                    "UPDATE jobs SET state='interrupted', updated_at=?, finished_at=?, "
                    "message=?, error=? WHERE id=?",
                    (
                        db.utcnow(),
                        db.utcnow(),
                        "Interrupted by a service restart.",
                        "The service stopped while this job was running. Any partial files "
                        "were left in place for review; re-run the job to retry.",
                        row["id"],
                    ),
                )

    def shutdown(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)

    # -- creation ----------------------------------------------------------
    def create(self, kind: str, title: str, payload: dict, actor: str) -> str:
        if kind not in REGISTRY:
            raise ValueError(f"Unknown job kind: {kind}")
        job_id = uuid.uuid4().hex
        now = db.utcnow()
        with db.session(self.settings) as conn:
            conn.execute(
                "INSERT INTO jobs(id, kind, title, state, progress, payload, actor, "
                "created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
                (job_id, kind, title[:160], "queued", 0.0, json.dumps(payload), actor, now, now),
            )
        self._pool.submit(self._execute, job_id)
        return job_id

    def _execute(self, job_id: str) -> None:
        with db.session(self.settings) as conn:
            row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if row is None or row["state"] != "queued":
            return
        kind = row["kind"]
        runner = REGISTRY.get(kind)
        if runner is None:
            self._finish(job_id, "failed", error=f"No runner registered for {kind}")
            return
        with db.session(self.settings) as conn:
            conn.execute(
                "UPDATE jobs SET state='running', started_at=?, updated_at=? WHERE id=?",
                (db.utcnow(), db.utcnow(), job_id),
            )
        ctx = JobContext(
            settings=self.settings,
            job_id=job_id,
            kind=kind,
            payload=json.loads(row["payload"] or "{}"),
            actor=row["actor"],
            _manager=self,
        )
        try:
            result = runner(ctx) or {}
            self._finish(job_id, "succeeded", result=result)
        except Cancelled:
            self._finish(job_id, "cancelled", message="Cancelled by the administrator.")
        except Exception as exc:  # job failures must not kill the worker
            detail = f"{type(exc).__name__}: {exc}"
            print(f"[aurora] job {job_id} failed: {detail}\n{traceback.format_exc()}")
            self._finish(job_id, "failed", error=detail[:500])

    # -- state -------------------------------------------------------------
    def _write_progress(self, ctx: JobContext, fraction: float, message: str) -> None:
        now = time.time()
        if now - ctx._last_write < 0.35 and fraction < 1.0:
            return
        ctx._last_write = now
        clamped = max(0.0, min(1.0, float(fraction)))
        with db.session(self.settings) as conn:
            conn.execute(
                "UPDATE jobs SET progress=?, message=?, updated_at=? WHERE id=? AND state='running'",
                (clamped, message[:300], db.utcnow(), ctx.job_id),
            )

    def _finish(
        self,
        job_id: str,
        state: str,
        *,
        result: dict | None = None,
        error: str = "",
        message: str = "",
    ) -> None:
        with db.session(self.settings) as conn:
            conn.execute(
                "UPDATE jobs SET state=?, progress=?, result=?, error=?, message=?, "
                "updated_at=?, finished_at=? WHERE id=?",
                (
                    state,
                    1.0 if state == "succeeded" else 0.0,
                    json.dumps(result or {}),
                    error,
                    message[:300],
                    db.utcnow(),
                    db.utcnow(),
                    job_id,
                ),
            )
        with self._lock:
            self._cancelled.discard(job_id)

    def is_cancelled(self, job_id: str) -> bool:
        with self._lock:
            return job_id in self._cancelled

    def cancel(self, job_id: str) -> dict:
        with db.session(self.settings) as conn:
            row = conn.execute("SELECT state FROM jobs WHERE id = ?", (job_id,)).fetchone()
            if row is None:
                return {"ok": False, "reason": "not_found"}
            state = row["state"]
            if state in TERMINAL:
                return {"ok": False, "reason": "already_finished", "state": state}
            with self._lock:
                self._cancelled.add(job_id)
            conn.execute(
                "UPDATE jobs SET cancel_requested=1, updated_at=? WHERE id=?",
                (db.utcnow(), job_id),
            )
            if state == "queued":
                conn.execute(
                    "UPDATE jobs SET state='cancelled', finished_at=?, message=? WHERE id=?",
                    (db.utcnow(), "Cancelled before it started.", job_id),
                )
                return {"ok": True, "state": "cancelled"}
        return {"ok": True, "state": "cancelling"}

    def get(self, job_id: str) -> dict | None:
        with db.session(self.settings) as conn:
            row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        return _job_dict(row) if row else None

    def list(self, limit: int = 40, kind: str | None = None) -> list[dict]:
        query = "SELECT * FROM jobs"
        params: list = []
        if kind:
            query += " WHERE kind LIKE ?"
            params.append(f"{kind}%")
        query += " ORDER BY created_at DESC LIMIT ?"
        params.append(max(1, min(200, limit)))
        with db.session(self.settings) as conn:
            rows = conn.execute(query, params).fetchall()
        return [_job_dict(row) for row in rows]


def _job_dict(row) -> dict:
    data = dict(row)
    data["payload"] = json.loads(data.get("payload") or "{}")
    data["result"] = json.loads(data.get("result") or "{}")
    data["cancellable"] = data["state"] in {"queued", "running"}
    return data
