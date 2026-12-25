"""Aurora installing its own model: download, verify, start, remove."""

from __future__ import annotations

import time

import pytest

from aurora_services import local_model

API = "/api/v1"


@pytest.fixture(autouse=True)
def _clean_state():
    local_model.reset_state()
    yield
    local_model.reset_state()


def _wait_for_phase(client, phase: str, timeout: float = 5.0) -> dict:
    deadline = time.monotonic() + timeout
    status = client.get(f"{API}/xander/local").json()
    while time.monotonic() < deadline:
        status = client.get(f"{API}/xander/local").json()
        if status["state"]["phase"] == phase:
            return status
        time.sleep(0.02)
    return status


def test_install_downloads_verifies_and_starts(client, monkeypatch):
    def fake_download(url, dest, *, expected=0):
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"GGUF" + b"\0" * 4096)
        with local_model._LOCK:
            local_model._STATE.update(bytes=dest.stat().st_size, total=dest.stat().st_size)
        return dest.stat().st_size

    started: dict = {}

    def fake_start(settings):
        started["called"] = True
        with local_model._LOCK:
            local_model._STATE.update(
                phase="ready", message="Answering on port 8080", error="", model="qwen2.5-0.5b"
            )
        return {"ok": True, "port": 8080}

    monkeypatch.setattr(local_model, "_download", fake_download)
    monkeypatch.setattr(
        local_model, "_fetch_binary", lambda settings: {"binary": "/tmp/llama-server"}
    )
    monkeypatch.setattr(local_model, "_start_server", fake_start)

    response = client.post(f"{API}/xander/local/install", json={"model": "qwen2.5-0.5b"})
    assert response.status_code == 200, response.text

    status = _wait_for_phase(client, "ready")
    assert status["state"]["phase"] == "ready", status
    assert status["model"]["installed"] is True
    assert status["model"]["size"] > 4
    assert started["called"] is True
    assert status["state"]["model"] == "qwen2.5-0.5b"


def test_install_refuses_an_unknown_model_and_a_second_run(client):
    bad = client.post(f"{API}/xander/local/install", json={"model": "../../etc"})
    assert bad.status_code == 400
    assert bad.json()["error"]["code"] == "invalid_value"

    with local_model._LOCK:
        local_model._STATE.update(phase="downloading")
    busy = client.post(f"{API}/xander/local/install", json={"model": "qwen2.5-0.5b"})
    assert busy.status_code == 409
    assert busy.json()["error"]["code"] == "busy"


def test_a_non_gguf_file_is_rejected(client, monkeypatch):
    def fake_download(url, dest, *, expected=0):
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"<html>not a model</html>")
        return dest.stat().st_size

    monkeypatch.setattr(local_model, "_download", fake_download)
    monkeypatch.setattr(local_model, "_fetch_binary", lambda settings: {"binary": "/tmp/x"})
    monkeypatch.setattr(local_model, "_start_server", lambda settings: {"ok": True})

    client.post(f"{API}/xander/local/install", json={"model": "qwen2.5-0.5b"})
    status = _wait_for_phase(client, "failed")
    assert status["state"]["phase"] == "failed"
    assert "GGUF" in status["state"]["error"]
    assert status["model"]["installed"] is False


def test_removing_without_a_model_is_an_honest_404(client):
    response = client.delete(f"{API}/xander/local/model")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"
