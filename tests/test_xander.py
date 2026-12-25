"""Xander: the briefing is real data, and the model is optional.

Nothing here reaches the internet. The model call is replaced with a recorded
OpenAI-shaped answer, so what is checked is Aurora's behaviour: a briefing that
works with no key, an honest refusal instead of a spinner, both sides of a turn
stored and replayed as context, and an upstream failure that reads like a
sentence rather than a stack trace.
"""

from __future__ import annotations

import pytest

from aurora_services import xander as xander_service


@pytest.fixture(autouse=True)
def _no_key(client):
    settings = client.app.state.settings
    object.__setattr__(settings, "xander_key", "")
    yield
    object.__setattr__(settings, "xander_key", "")


def _configure(client, monkeypatch, reply="Memory is the thing to watch."):
    settings = client.app.state.settings
    object.__setattr__(settings, "xander_key", "test-key")
    calls: list[dict] = []

    def fake_post(url, payload, key):
        calls.append({"url": url, "key": key, "payload": payload})
        return {"choices": [{"message": {"content": reply}}]}

    monkeypatch.setattr(xander_service, "_post", fake_post)
    return calls


def test_briefing_works_without_a_model(client):
    body = client.get("/api/v1/xander").json()
    assert body["ready"] is False
    assert body["messages"] == []
    assert body["briefing"]["text"]
    assert "generated_at" in body["briefing"]
    assert body["limits"]["message"] == 2000


def test_sending_without_a_key_is_refused_clearly(client):
    response = client.post("/api/v1/xander/messages", json={"message": "How is the server?"})
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "not_configured"
    assert "AURORA_XANDER_KEY" in response.json()["error"]["message"]


def test_a_turn_is_stored_and_replayed_as_context(client, monkeypatch):
    calls = _configure(client, monkeypatch)

    first = client.post("/api/v1/xander/messages", json={"message": "How is memory?"})
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["reply"] == "Memory is the thing to watch."
    assert [message["role"] for message in body["messages"]] == ["user", "assistant"]

    # The key and the endpoint come from the server environment, and the model
    # is given the snapshot rather than being allowed to go looking for one.
    assert calls[0]["key"] == "test-key"
    assert calls[0]["url"].endswith("/chat/completions")
    system = calls[0]["payload"]["messages"][0]
    assert system["role"] == "system"
    assert "Aurora snapshot" in system["content"]

    second = client.post("/api/v1/xander/messages", json={"message": "And storage?"})
    assert second.status_code == 200
    assert len(second.json()["messages"]) == 4
    replayed = calls[1]["payload"]["messages"]
    assert any(item["role"] == "user" and item["content"] == "How is memory?" for item in replayed)


def test_an_overlong_message_is_rejected(client, monkeypatch):
    _configure(client, monkeypatch)
    response = client.post("/api/v1/xander/messages", json={"message": "x" * 2001})
    assert response.status_code in {400, 422}


def test_upstream_failure_is_a_502_with_the_reason(client, monkeypatch):
    settings = client.app.state.settings
    object.__setattr__(settings, "xander_key", "test-key")

    def boom(url, payload, key):
        raise xander_service.XanderError("unreachable", "The model endpoint could not be reached: no route to host")

    monkeypatch.setattr(xander_service, "_post", boom)
    response = client.post("/api/v1/xander/messages", json={"message": "Hello"})
    assert response.status_code == 502
    assert response.json()["error"]["code"] == "unreachable"
    assert "no route to host" in response.json()["error"]["message"]


def test_clearing_removes_the_conversation(client, monkeypatch):
    _configure(client, monkeypatch)
    client.post("/api/v1/xander/messages", json={"message": "Remember this?"})
    cleared = client.delete("/api/v1/xander/messages")
    assert cleared.status_code == 200
    assert cleared.json()["cleared"] == 2
    assert client.get("/api/v1/xander").json()["messages"] == []


def test_the_prompt_forbids_pretending_to_act():
    lowered = xander_service.PERSONA.lower()
    assert "cannot run commands" in lowered
    assert "never say you did" in lowered


class _FakeResponse:
    def __init__(self, payload):
        self._payload = payload

    def read(self):
        import json

        return json.dumps(self._payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_a_loopback_endpoint_needs_no_key(client):
    settings = client.app.state.settings
    object.__setattr__(settings, "xander_base_url", "http://127.0.0.1:11434/v1")
    body = client.get("/api/v1/xander").json()
    assert body["ready"] is True
    assert body["local"] is True


def test_loopback_calls_omit_the_authorization_header(monkeypatch):
    seen = {}

    def fake_urlopen(request, timeout=0):
        seen["url"] = request.full_url
        seen["headers"] = dict(request.headers)
        return _FakeResponse({"choices": [{"message": {"content": "Local here."}}]})

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    reply = xander_service._post("http://127.0.0.1:11434/v1/chat/completions", {"model": "llama3.2:1b"}, "")
    assert reply["choices"][0]["message"]["content"] == "Local here."
    assert seen["url"] == "http://127.0.0.1:11434/v1/chat/completions"
    assert "Authorization" not in seen["headers"]
