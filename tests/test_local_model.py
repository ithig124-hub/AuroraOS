"""Xander's local model: configuration, discovery and one real conversation."""

from __future__ import annotations

import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

API = "/api/v1"
MODEL = "qwen2.5-0.5b-instruct-q4_k_m"


class _OpenAIShape(BaseHTTPRequestHandler):
    """The smallest server that behaves like llama.cpp's OpenAI surface."""

    def log_message(self, *args):  # keep the test output readable
        return

    def _send(self, payload: dict) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802 - http.server's spelling
        if self.path.rstrip("/").endswith("/models"):
            self._send({"object": "list", "data": [{"id": MODEL}]})
        else:
            self.send_error(404)

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        request = json.loads(self.rfile.read(length) or b"{}")
        last = (request.get("messages") or [{}])[-1].get("content", "")
        self._send({"choices": [{"message": {"role": "assistant", "content": f"Local reply to {last}"}}]})


def _serve():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _OpenAIShape)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def _enable(client, url: str, model: str = MODEL) -> None:
    response = client.patch(
        f"{API}/settings",
        json={
            "values": {
                "xander.local_enabled": True,
                "xander.local_url": url,
                "xander.local_model": model,
            }
        },
    )
    assert response.status_code == 200, response.text


def test_local_model_is_discovered_and_answers(client):
    server = _serve()
    try:
        port = server.server_address[1]
        _enable(client, f"http://127.0.0.1:{port}/v1")

        status = client.get(f"{API}/xander/model").json()
        assert status["reachable"] is True, status
        assert status["models"] == [MODEL]
        assert status["source"] == "settings"
        assert status["local_enabled"] is True
        assert client.get(f"{API}/xander").json()["ready"] is True

        turn = client.post(f"{API}/xander/messages", json={"message": "Hello there"})
        assert turn.status_code == 200, turn.text
        body = turn.json()
        assert body["reply"] == "Local reply to Hello there"
        assert [row["role"] for row in body["messages"]][-2:] == ["user", "assistant"]
    finally:
        server.shutdown()
        server.server_close()


def test_unreachable_local_model_is_reported_not_faked(client):
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    _enable(client, f"http://127.0.0.1:{port}/v1")

    status = client.get(f"{API}/xander/model").json()
    assert status["reachable"] is False
    assert status["reason"] and status["advice"]

    turn = client.post(
        f"{API}/xander/messages",
        json={"message": "Summarise the audit log in two sentences."},
    )
    assert turn.status_code == 502
    assert turn.json()["error"]["code"] == "unreachable"
    # A failed turn leaves no assistant message behind.
    assert client.get(f"{API}/xander").json()["messages"] == []


def test_local_model_is_off_until_enabled(client):
    status = client.get(f"{API}/xander/model").json()
    assert status["local_enabled"] is False
    # A hosted endpoint is never probed, so there is nothing to claim.
    assert status["reachable"] is None
    assert status["models"] == []


def test_local_url_must_be_http(client):
    response = client.patch(
        f"{API}/settings", json={"values": {"xander.local_url": "file:///etc/passwd"}}
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_value"
