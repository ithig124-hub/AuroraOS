"""Shared fixtures for the Aurora test suite.

Every test gets an isolated data directory. No test touches a real block
device, a real mount, systemd or the user's files.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "privileged-helper"))

@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("AURORA_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("AURORA_BIND", "127.0.0.1")
    monkeypatch.setenv("AURORA_DEMO", "0")
    # Keep unit tests off the LAN: the mDNS responder is tested directly in
    # tests/test_chronicle_mdns.py.
    monkeypatch.setenv("AURORA_CHRONICLE_MDNS", "0")
    monkeypatch.delenv("AURORA_HELPER_ENABLED", raising=False)
    from aurora_api.app import create_app

    app = create_app()
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def admin(client):
    """The local administrator. There is no login, so this is the same client."""
    return client


def wait_job(client, job_id: str, timeout: float = 20.0) -> dict:
    deadline = time.time() + timeout
    state = {}
    while time.time() < deadline:
        response = client.get(f"/api/v1/jobs/{job_id}")
        if response.status_code == 200:
            state = response.json()
            if state.get("state") in {"succeeded", "failed", "cancelled"}:
                return state
        time.sleep(0.1)
    raise AssertionError(f"Job {job_id} did not finish in time: {state}")


def upload(client, name: str, content: bytes, path: str = "", root_id: str = "library"):
    return client.post(
        "/api/v1/files/upload",
        data={"root_id": root_id, "path": path},
        files={"file": (name, content, "application/octet-stream")},
    )
