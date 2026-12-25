"""Integration tests for the privileged helper's unix socket.

These run the real helper process, but every operation is either rejected or
uses the helper's dry-run mode. No mount, unmount, package or service command
is executed. The suite is Linux-only because the helper intentionally refuses
to start on other platforms.
"""

from __future__ import annotations

import json
import os
import socket
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(
    os.name != "posix", reason="the Aurora helper unix socket is Linux-only"
)

ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / "privileged-helper" / "aurora-helper"


def _start(tmp_path: Path, allowed_uid: int) -> tuple[subprocess.Popen, Path, Path]:
    socket_path = tmp_path / "helper.sock"
    data_dir = tmp_path / "data"
    mount_root = data_dir / "mnt"
    data_dir.mkdir()
    mount_root.mkdir()
    log_path = tmp_path / "helper.log"
    env = os.environ.copy()
    env.update(
        {
            "AURORA_HELPER_SOCKET": str(socket_path),
            "AURORA_HELPER_UID": str(allowed_uid),
            "AURORA_HELPER_DRY_RUN": "1",
            "AURORA_DATA_DIR": str(data_dir),
            "AURORA_MOUNT_ROOT": str(mount_root),
            "AURORA_DB": str(data_dir / "aurora.db"),
        }
    )
    log = log_path.open("wb")
    process = subprocess.Popen(
        [sys.executable, str(HELPER), "serve"],
        env=env,
        stdout=log,
        stderr=subprocess.STDOUT,
    )
    log.close()
    deadline = time.time() + 15
    while time.time() < deadline:
        if process.poll() is not None:
            break
        if socket_path.exists():
            try:
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
                    probe.connect(str(socket_path))
                return process, socket_path, data_dir
            except OSError:
                pass
        time.sleep(0.05)
    tail = log_path.read_text(encoding="utf-8", errors="replace")[-3000:]
    process.terminate()
    process.wait(timeout=10)
    pytest.fail(f"helper did not start:\n{tail}")


def _stop(process: subprocess.Popen) -> None:
    process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


@pytest.fixture
def helper(tmp_path):
    process, socket_path, data_dir = _start(tmp_path, os.getuid())
    try:
        yield {"socket": socket_path, "data": data_dir}
    finally:
        _stop(process)


def _call(target: Path, data_dir: Path, payload: dict | bytes) -> dict:
    raw = payload if isinstance(payload, bytes) else (json.dumps(payload) + "\n").encode()
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(10)
        client.connect(str(target))
        client.sendall(raw)
        buffer = b""
        while b"\n" not in buffer and len(buffer) < 1024 * 1024:
            chunk = client.recv(4096)
            if not chunk:
                break
            buffer += chunk
    assert buffer, "helper returned no response"
    return json.loads(buffer.split(b"\n", 1)[0])


def _request(data_dir: Path, action: str, params: dict, protocol: int = 1) -> dict:
    return {
        "protocol": protocol,
        "action": action,
        "params": params,
        "data_dir": str(data_dir),
    }


def test_socket_exists_with_group_readable_permissions(helper):
    mode = stat.S_IMODE(helper["socket"].stat().st_mode)
    assert mode == 0o660


def test_unknown_and_destructive_actions_are_rejected(helper):
    response = _call(
        helper["socket"],
        helper["data"],
        _request(helper["data"], "rm -rf /", {}),
    )
    assert response["ok"] is False
    assert response["error"]["code"] == "not_allowlisted"

    response = _call(
        helper["socket"],
        helper["data"],
        _request(helper["data"], "storage.mount", {"device": "/dev/sda1"}),
    )
    assert response["ok"] is False
    assert response["error"]["code"] == "invalid_identity"


def test_protocol_mismatch_and_malformed_json_are_rejected(helper):
    response = _call(
        helper["socket"],
        helper["data"],
        _request(helper["data"], "service.action", {}, protocol=99),
    )
    assert response["ok"] is False
    assert response["error"]["code"] == "protocol_mismatch"

    response = _call(helper["socket"], helper["data"], b"this is not json\n")
    assert response["ok"] is False
    assert response["error"]["code"] == "invalid_json"


def test_allowlisted_operation_runs_only_in_dry_run(helper):
    response = _call(
        helper["socket"],
        helper["data"],
        _request(
            helper["data"],
            "service.action",
            {"unit": "ssh.service", "action": "restart"},
        ),
    )
    assert response["ok"] is True
    assert response["result"] == {"dry_run": True, "unit": "ssh.service", "action": "restart"}


def test_mount_target_outside_the_mount_root_is_rejected(helper):
    response = _call(
        helper["socket"],
        helper["data"],
        _request(
            helper["data"],
            "storage.mount",
            {
                "device": "/dev/sda1",
                "stable_id": "fs:test-volume",
                "fstype": "ext4",
                "target": "/etc",
                "read_only": True,
            },
        ),
    )
    assert response["ok"] is False
    assert response["error"]["code"] == "invalid_target"


def test_peer_uid_not_allowed_is_rejected(tmp_path):
    process, socket_path, data_dir = _start(tmp_path, os.getuid() + 1)
    try:
        response = _call(
            socket_path,
            data_dir,
            _request(data_dir, "service.action", {"unit": "ssh.service", "action": "restart"}),
        )
        assert response["ok"] is False
        assert response["error"]["code"] == "unauthorised"
    finally:
        _stop(process)
