"""Push notifications: Aurora's own alerts, delivered to a phone.

Aurora has no account system and no vendor integration, and nothing here leaves
the device unless the owner switches it on. When they do, they name an ntfy
endpoint — their own server or ntfy.sh — and every new in-app notification is
posted there. The topic URL is configuration rather than a credential in this
build (anyone who can reach Aurora is already the administrator), but it is
never written to the log, and a delivery failure is recorded for the Settings
page instead of being retried in a tight loop or swallowed.

The worker follows the notification table by row id rather than pushing from the
code that raises an alert: every existing alert path — low space, backup
finished, automation failure — reaches the phone without each of them having to
know that a phone exists.
"""

from __future__ import annotations

import threading
import urllib.parse
import urllib.request

from aurora_api import db
from aurora_api.config import Settings

POLL_SECONDS = 5.0
BATCH = 20
DEFAULT_TIMEOUT = 8.0
MAX_BACKOFF = 300.0
CURSOR_KEY = "notifications.push_cursor"
URL_KEY = "notifications.push_url"
ENABLED_KEY = "notifications.push_enabled"

# ntfy reads its priority from a header; the scale is 1-5 with names.
PRIORITY = {"info": "low", "success": "default", "warning": "high", "error": "urgent"}


class PushError(RuntimeError):
    """A configuration or delivery problem, phrased for the Settings page."""


def validate_url(text: str) -> str:
    """Accept an http(s) topic URL, or nothing. Never a file or shell scheme."""
    value = (text or "").strip()
    if not value:
        return ""
    parsed = urllib.parse.urlparse(value)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise PushError("The push URL must be an http(s) address, including the topic.")
    if len(value) > 300:
        raise PushError("That push URL is too long.")
    return value


def current(settings: Settings) -> dict:
    with db.session(settings) as conn:
        return {
            "enabled": bool(db.get_setting(conn, ENABLED_KEY, False)),
            "url": str(db.get_setting(conn, URL_KEY, "") or ""),
        }


def _ascii(text: str) -> str | None:
    """HTTP header values must be ASCII; a title that is not goes in the body."""
    try:
        text.encode("ascii")
        return text
    except UnicodeEncodeError:
        return None


def send(
    url: str,
    title: str,
    body: str = "",
    level: str = "info",
    timeout: float = DEFAULT_TIMEOUT,
) -> dict:
    """Post one message. Raises PushError with a readable reason."""
    message = title if not body else f"{title}\n\n{body}"
    headers = {
        "Content-Type": "text/plain; charset=utf-8",
        "Priority": PRIORITY.get(level, "default"),
        "Tags": "aurora",
        "User-Agent": "Aurora/0.1",
    }
    safe_title = _ascii(title[:120])
    if safe_title:
        headers["Title"] = safe_title
    request = urllib.request.Request(
        url, data=message[:3500].encode("utf-8"), method="POST", headers=headers
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - validated http(s)
            return {"status": int(getattr(response, "status", 0) or 0)}
    except Exception as exc:  # noqa: BLE001 - every transport failure is one message
        raise PushError(f"{type(exc).__name__}: {exc}") from None


def push_once(settings: Settings, cursor: int, sender=send) -> tuple[int, int, str]:
    """Deliver everything newer than `cursor`. Returns (cursor, sent, error).

    While push is off the cursor still advances, so switching it on delivers
    what happens next rather than the whole notification history.
    """
    with db.session(settings) as conn:
        rows = conn.execute(
            "SELECT id, level, title, body FROM notifications WHERE id > ? ORDER BY id LIMIT ?",
            (int(cursor), BATCH),
        ).fetchall()
    if not rows:
        return int(cursor), 0, ""
    config = current(settings)
    if not config["enabled"] or not config["url"]:
        return int(rows[-1]["id"]), 0, ""
    sent = 0
    error = ""
    for row in rows:
        try:
            sender(config["url"], row["title"], row["body"] or "", row["level"])
        except PushError as exc:
            error = str(exc)[:200]
            break
        except Exception as exc:  # noqa: BLE001 - a sender may raise anything
            error = f"{type(exc).__name__}: {exc}"[:200]
            break
        sent += 1
        cursor = int(row["id"])
    with db.session(settings) as conn:
        db.set_setting(conn, CURSOR_KEY, int(cursor), "system")
    return int(cursor), sent, error


class PushNotifier(threading.Thread):
    """Follow the notification table and post each new row once."""

    def __init__(self, settings: Settings, interval: float = POLL_SECONDS):
        super().__init__(name="aurora-push", daemon=True)
        self.settings = settings
        self.interval = interval
        self._stop_flag = threading.Event()
        self.cursor = self._stored_cursor()
        self.sent = 0
        self.last_error = ""
        self.last_attempt = ""

    def _stored_cursor(self) -> int:
        with db.session(self.settings) as conn:
            stored = db.get_setting(conn, CURSOR_KEY, None)
            if stored is None:
                # First run: start at the newest alert rather than replaying the
                # whole history to a phone the moment it is configured.
                row = conn.execute("SELECT COALESCE(MAX(id), 0) AS n FROM notifications").fetchone()
                db.set_setting(conn, CURSOR_KEY, int(row["n"]), "system")
                return int(row["n"])
            try:
                return int(stored)
            except (TypeError, ValueError):
                return 0

    def stop(self) -> None:
        self._stop_flag.set()

    def drain(self) -> tuple[int, int, str]:
        """One pass, callable without the thread (also used by the tests)."""
        self.cursor, sent, error = push_once(self.settings, self.cursor)
        self.sent += sent
        self.last_error = error
        self.last_attempt = db.utcnow()
        return self.cursor, sent, error

    def run(self) -> None:
        wait = self.interval
        while not self._stop_flag.wait(wait):
            try:
                _cursor, sent, error = self.drain()
            except Exception as exc:  # noqa: BLE001 - the worker must survive
                self.last_error = f"{type(exc).__name__}: {exc}"[:200]
                sent, error = 0, self.last_error
            # A refused endpoint is retried, but slowly: a phone that is simply
            # asleep must not turn into a request every five seconds.
            wait = min(MAX_BACKOFF, self.interval * 6) if error else self.interval


def status(settings: Settings, notifier: "PushNotifier | None" = None) -> dict:
    config = current(settings)
    return {
        "enabled": config["enabled"],
        "url": config["url"],
        "running": bool(notifier and notifier.is_alive()),
        "sent": int(getattr(notifier, "sent", 0) or 0),
        "last_error": str(getattr(notifier, "last_error", "") or "")[:200],
        "last_attempt": str(getattr(notifier, "last_attempt", "") or ""),
    }
