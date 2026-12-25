"""Push notifications: the one opt-in path an alert takes off this device.

The sender is injected throughout, so nothing here reaches the network except
the local HTTP server the delivery test starts on 127.0.0.1.
"""

from __future__ import annotations

import http.server
import threading
import time

from aurora_api import db
from aurora_api.config import load_settings
from aurora_services import push


class Recorder:
    """A sender that records what it was asked to deliver."""

    def __init__(self, fail: bool = False):
        self.calls: list[dict] = []
        self.fail = fail

    def __call__(self, url, title, body="", level="info"):
        if self.fail:
            raise push.PushError("connection refused")
        self.calls.append({"url": url, "title": title, "body": body, "level": level})
        return {"status": 200}


def _notify(settings, title: str, level: str = "info", body: str = "") -> None:
    with db.session(settings) as conn:
        db.insert_notification(conn, level, title, body, source="test")


def _enable(admin, url: str = "https://ntfy.example/aurora-topic"):
    response = admin.patch(
        "/api/v1/settings",
        json={"values": {"notifications.push_enabled": True, "notifications.push_url": url}},
    )
    assert response.status_code == 200, response.text


def test_push_is_off_until_it_is_configured(admin):
    settings = load_settings()
    recorder = Recorder()

    cursor, sent, error = push.push_once(settings, 0, sender=recorder)

    assert (sent, error) == (0, "")
    assert recorder.calls == [], "nothing may leave the device while push is off"
    # The cursor still moved past everything that had already happened, so
    # switching push on later delivers what comes next, not the whole history.
    with db.session(settings) as conn:
        newest = conn.execute("SELECT COALESCE(MAX(id), 0) AS n FROM notifications").fetchone()["n"]
    assert cursor == newest


def test_enabled_push_delivers_only_new_alerts(admin):
    settings = load_settings()
    cursor, _, _ = push.push_once(settings, 0, sender=Recorder())
    _enable(admin)
    _notify(settings, "Backup complete · Nightly", "success", "12 files, 3.1 GB")

    recorder = Recorder()
    cursor, sent, error = push.push_once(settings, cursor, sender=recorder)

    assert (sent, error) == (1, "")
    assert recorder.calls[0]["url"] == "https://ntfy.example/aurora-topic"
    assert recorder.calls[0]["title"] == "Backup complete · Nightly"
    assert recorder.calls[0]["level"] == "success"
    assert "12 files" in recorder.calls[0]["body"]
    assert cursor > 0


def test_a_refused_endpoint_keeps_the_alert_for_the_next_attempt(admin):
    settings = load_settings()
    cursor, _, _ = push.push_once(settings, 0, sender=Recorder())
    _enable(admin)
    _notify(settings, "Storage is low", "warning")

    stuck, sent, error = push.push_once(settings, cursor, sender=Recorder(fail=True))
    assert sent == 0
    assert "refused" in error
    assert stuck == cursor, "a failed delivery must not move past the alert"

    recovery = Recorder()
    _cursor, sent, error = push.push_once(settings, stuck, sender=recovery)
    assert (sent, error) == (1, "")
    assert recovery.calls[0]["title"] == "Storage is low"


def test_push_url_must_be_http_and_the_test_endpoint_is_honest(admin):
    for rejected in ("file:///etc/passwd", "not a url", "ftp://ntfy.example/topic"):
        response = admin.patch("/api/v1/settings", json={"values": {"notifications.push_url": rejected}})
        assert response.status_code == 400, rejected
        assert response.json()["error"]["code"] == "invalid_value"

    # Nothing configured: the test button says so instead of pretending to send.
    unset = admin.post("/api/v1/settings/push/test")
    assert unset.status_code == 400
    assert unset.json()["error"]["code"] == "not_configured"

    payload = admin.get("/api/v1/settings").json()
    assert payload["push"]["enabled"] is False


class _Topic(http.server.BaseHTTPRequestHandler):
    received: list[dict] = []

    def do_POST(self):  # noqa: N802 - the name is fixed by http.server
        length = int(self.headers.get("Content-Length", 0))
        _Topic.received.append(
            {
                "path": self.path,
                "title": self.headers.get("Title"),
                "priority": self.headers.get("Priority"),
                "body": self.rfile.read(length).decode("utf-8"),
            }
        )
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, *args) -> None:  # keep the test output clean
        pass


def test_send_posts_the_alert_to_the_topic_url(admin):
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Topic)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_port}/aurora-topic"
        result = push.send(url, "Aurora test message", "Sent from this device.", "warning")

        assert result["status"] == 200
        delivered = _Topic.received[-1]
        assert delivered["path"] == "/aurora-topic"
        assert delivered["title"] == "Aurora test message"
        assert delivered["priority"] == "high"
        assert "Sent from this device." in delivered["body"]
    finally:
        server.shutdown()
        server.server_close()


def test_a_unicode_title_is_carried_in_the_body_not_the_header(admin):
    """HTTP headers are ASCII; a French or emoji alert must still arrive whole."""
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Topic)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_port}/aurora-topic"
        push.send(url, "Sauvegarde terminée ✅", "tout est là", "success")
        delivered = _Topic.received[-1]
        assert delivered["title"] is None
        assert "Sauvegarde terminée ✅" in delivered["body"]
    finally:
        server.shutdown()
        server.server_close()


def test_the_notifier_thread_follows_the_table(admin):
    """The worker delivers for real, over loopback, without waking up the code
    that raised the alert: it only watches the notification table."""
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Topic)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    settings = load_settings()
    notifier = push.PushNotifier(settings, interval=0.05)
    notifier.cursor = 0
    try:
        _enable(admin, f"http://127.0.0.1:{server.server_port}/aurora-topic")
        _notify(settings, "Delivered by the worker", "warning", "disk is filling up")

        notifier.start()
        deadline = time.time() + 10
        while notifier.sent == 0 and time.time() < deadline:
            time.sleep(0.05)
    finally:
        notifier.stop()
        server.shutdown()
        server.server_close()

    assert notifier.sent >= 1
    assert _Topic.received[-1]["body"].startswith("Delivered by the worker")
    state = push.status(settings, notifier)
    assert state["enabled"] is True
    assert state["last_error"] == ""
