"""Wireless GitHub updates with automatic rollback, and the memory guard."""

from __future__ import annotations

import hashlib
import io
import json
import zipfile
from pathlib import Path

API = "/api/v1"


# -- memory guard ------------------------------------------------------------


def _settings():
    from aurora_api.config import load_settings

    return load_settings()


def test_memory_guard_starts_normal_and_logs_transitions(client):
    from aurora_services import memory_guard

    state = client.get(f"{API}/system/memory-guard").json()
    assert state["available"] is True
    assert state["level"] == "normal"
    assert state["log"] == []
    assert {panel["page"] for panel in state["heavy_panels"]} >= {"vault", "storage", "observatory", "notebook"}

    settings = _settings()
    tight = memory_guard.evaluate(settings, mem_pct=85, avail_bytes=300 * 1024 * 1024)
    assert tight["level"] == "tight"
    # A second sample at the same level does not write another log row.
    memory_guard.evaluate(settings, mem_pct=84, avail_bytes=320 * 1024 * 1024)
    critical = memory_guard.evaluate(settings, mem_pct=95, avail_bytes=90 * 1024 * 1024)
    assert critical["level"] == "critical"
    recovered = memory_guard.evaluate(settings, mem_pct=60, avail_bytes=900 * 1024 * 1024)
    assert recovered["level"] == "normal"

    state = client.get(f"{API}/system/memory-guard").json()
    assert state["level"] == "normal"
    actions = [row["action"] for row in reversed(state["log"])]
    assert actions == ["entered_tight", "entered_critical", "cleared"]
    assert state["log"][0]["action"] == "cleared", "the newest log row is first"

    # The guard left a notification behind for the owner.
    titles = [item["title"] for item in client.get(f"{API}/notifications").json()["items"]]
    assert "Memory guard: tight" in titles
    assert "Memory guard: critical" in titles


def test_guard_keeps_heavy_panels_from_loading_and_logs_it(client):
    from aurora_services import memory_guard

    settings = _settings()
    # While normal, a deferral is not logged and the panel is not blocked.
    normal = client.post(f"{API}/system/memory-guard/deferred", json={"page": "vault"}).json()
    assert normal["logged"] is False

    memory_guard.evaluate(settings, mem_pct=88, avail_bytes=250 * 1024 * 1024)
    deferred = client.post(f"{API}/system/memory-guard/deferred", json={"page": "vault"}).json()
    assert deferred["logged"] is True and deferred["level"] == "tight"

    bad = client.post(f"{API}/system/memory-guard/deferred", json={"page": "home"})
    assert bad.status_code == 400
    assert bad.json()["error"]["code"] == "invalid_value"

    log = client.get(f"{API}/system/memory-guard").json()["log"]
    assert log[0]["action"] == "panel_deferred"
    assert "Vault" in log[0]["detail"]

    # Hysteresis: a small dip does not immediately reload every panel.
    memory_guard.evaluate(settings, mem_pct=80, avail_bytes=350 * 1024 * 1024)
    assert memory_guard.current_level(settings) == "tight"
    memory_guard.evaluate(settings, mem_pct=70, avail_bytes=600 * 1024 * 1024)
    assert memory_guard.current_level(settings) == "normal"


def test_memory_guard_thresholds_are_validated_settings(client):
    bad = client.patch(f"{API}/settings", json={"values": {"memory.guard_soft_pct": 10}})
    assert bad.status_code == 400
    bad_hard = client.patch(f"{API}/settings", json={"values": {"memory.guard_hard_pct": 200}})
    assert bad_hard.status_code == 400
    off = client.patch(f"{API}/settings", json={"values": {"memory.guard_enabled": False}})
    assert off.status_code == 200
    assert client.get(f"{API}/system/memory-guard").json()["enabled"] is False


# -- wireless updates --------------------------------------------------------


def _make_install(root: Path, version: str = "1.0.4", marker: str = "old") -> None:
    (root / "backend" / "aurora_api").mkdir(parents=True)
    (root / "backend" / "aurora_api" / "app.py").write_text(f"# {marker}\n", encoding="utf-8")
    (root / "migrations").mkdir()
    (root / "migrations" / "001_init.sql").write_text(f"-- {marker}\n", encoding="utf-8")
    (root / "frontend" / "dist").mkdir(parents=True)
    (root / "frontend" / "dist" / "index.html").write_text(f"<!-- {marker} -->", encoding="utf-8")
    (root / "VERSION").write_text(version + "\n", encoding="utf-8")


def _release_zip(version: str, marker: str = "new", prefix: str = "AuroraOS-main/") -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        def add(name: str, text: str) -> None:
            info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
            info.external_attr = 0o644 << 16
            zf.writestr(info, text)

        add(prefix + "VERSION", version + "\n")
        add(prefix + "backend/aurora_api/app.py", f"# {marker}\n")
        add(prefix + "migrations/001_init.sql", f"-- {marker}\n")
        add(prefix + "frontend/dist/index.html", f"<!-- {marker} -->")
    return buffer.getvalue()


def _release_payload(latest: str, assets: list | None = None) -> dict:
    tag = latest if latest.startswith("v") else f"v{latest}"
    number = latest.lstrip("vV")
    return {
        "tag_name": tag,
        "name": f"ODYSSEY AuroraOS {number}",
        "body": f"Changes in {number}.",
        "published_at": "2026-12-24T08:00:00Z",
        "html_url": f"https://github.com/ithig124-hub/AuroraOS/releases/tag/{tag}",
        "prerelease": False,
        "assets": assets
        if assets is not None
        else [
            {
                "name": f"ODYSSEY-AuroraOS-{number}.zip",
                "size": 23500000,
                "browser_download_url": f"https://github.com/ithig124-hub/AuroraOS/releases/download/{tag}/ODYSSEY-AuroraOS-{number}.zip",
                "url": "https://api.github.com/repos/ithig124-hub/AuroraOS/releases/assets/1",
                "content_type": "application/zip",
            }
        ],
    }


def _patch_updater(monkeypatch, install: Path, latest: str, archive: bytes | None = None):
    from aurora_services import updater

    monkeypatch.setenv("AURORA_UPDATE_INSTALL_DIR", str(install))
    # The old tests describe the pre-update install as 1.0.4; keep the running
    # version in step with that fixture whatever VERSION says today.
    monkeypatch.setattr(updater, "APP_VERSION", "1.0.4")
    payload = archive if archive is not None else _release_zip(latest)
    digest = "sha256:" + hashlib.sha256(payload).hexdigest()

    def fake_fetch_json(url, headers=None, timeout=15):
        data = _release_payload(latest)
        if data.get("assets"):
            data["assets"][0]["digest"] = digest
        return data

    monkeypatch.setattr(updater, "fetch_json", fake_fetch_json)

    def fake_download(url: str, destination: Path, timeout: float = 60, headers=None) -> Path:
        destination.write_bytes(payload)
        return destination

    monkeypatch.setattr(updater, "download_file", fake_download)
    monkeypatch.setattr(
        updater,
        "privileged_readiness",
        lambda settings=None: {
            "configured": True,
            "ready": True,
            "helper_version": "1.0.14",
            "reason": "",
            "fix": "",
            "detail": "test helper",
        },
    )
    monkeypatch.setattr(
        updater,
        "_helper_apply_privileged",
        lambda settings, source, version: {
            "version": version,
            "from": "1.0.4",
            "backup": "20260101-000000-test",
            "changed": ["/usr/lib/aurora/aurora-helper", "/etc/systemd/system/aurora-helper.service"],
            "restart_required": True,
        },
    )
    monkeypatch.setattr(updater, "_request_helper_restart", lambda: {"requested": True, "detail": "test helper restart"})
    monkeypatch.setattr(
        updater,
        "_wait_for_helper_version",
        lambda settings, expected, **kwargs: {"ok": True, "version": expected},
    )
    monkeypatch.setattr(
        updater,
        "_rollback_privileged",
        lambda settings, backup_id="", **kwargs: {
            "rolled_back": True,
            "via": "test",
            "detail": f"restored {backup_id}",
        },
    )
    monkeypatch.setattr(
        updater,
        "restart_readiness",
        lambda: {
            "configured": True,
            "command": "sudo -n /usr/bin/systemctl --no-block restart aurora-api.service",
            "sudo_present": True,
            "ready": True,
            "reason": "",
            "fix": "",
            "detail": "test",
        },
    )
    monkeypatch.setattr(updater, "_request_restart", lambda: {"requested": True, "detail": "test"})
    monkeypatch.setattr(updater, "spawn_watchdog_process", lambda *args, **kwargs: True)
    return updater


def test_update_check_reads_github_release_and_reports_failures(client, monkeypatch):
    from aurora_services import updater

    monkeypatch.setattr(updater, "fetch_json", lambda url, headers=None, timeout=15: _release_payload("1.1.0"))
    checked = client.get(f"{API}/updates/check").json()
    assert checked["ok"] is True
    assert checked["latest"] == "1.1.0"
    assert checked["update_available"] is True
    assert "1.1.0 is available" in checked["message"]
    assert checked["release"]["name"] == "ODYSSEY AuroraOS 1.1.0"
    assert checked["asset"]["name"] == "ODYSSEY-AuroraOS-1.1.0.zip"
    assert checked["archive_url"].endswith("/ODYSSEY-AuroraOS-1.1.0.zip")
    assert checked["release"]["notes"] == "Changes in 1.1.0."

    monkeypatch.setattr(updater, "fetch_json", lambda url, headers=None, timeout=15: _release_payload("v1.0.1"))
    same = client.get(f"{API}/updates/check").json()
    assert same["ok"] is True
    assert same["latest"] == "1.0.1"
    assert same["update_available"] is False

    # A release with no ZIP asset explains exactly what is missing.
    monkeypatch.setattr(updater, "fetch_json", lambda url, headers=None, timeout=15: _release_payload("1.1.0", assets=[]))
    no_asset = client.get(f"{API}/updates/check").json()
    assert no_asset["ok"] is False
    assert "no update ZIP" in no_asset["error"]

    def boom(url, headers=None, timeout=15):
        raise updater.UpdateError("github_error", "Aurora could not reach GitHub. Check the Pi's internet connection and try again.", 502)

    monkeypatch.setattr(updater, "fetch_json", boom)
    failed = client.get(f"{API}/updates/check").json()
    assert failed["ok"] is False
    assert "could not reach GitHub" in failed["error"]
    assert failed["update_available"] is False


def test_update_check_falls_back_to_main_branch_when_no_release_exists(client, monkeypatch):
    from aurora_services import updater

    def no_release(url, headers=None, timeout=15):
        raise updater.UpdateError("github_error", "GitHub has no published release for ithig124-hub/AuroraOS yet.", 502)

    monkeypatch.setattr(updater, "fetch_json", no_release)
    monkeypatch.setattr(updater, "fetch_text", lambda url, timeout=15: "1.2.0\n")
    checked = client.get(f"{API}/updates/check").json()
    assert checked["ok"] is True
    assert checked["latest"] == "1.2.0"
    assert checked["update_available"] is True
    assert checked["archive_url"].endswith("main.zip")


def test_optional_github_token_is_stored_owner_only_and_never_returned(client, monkeypatch):
    from aurora_services import updater

    response = client.post(f"{API}/updates/token", json={"token": "ghp_example_secret"})
    assert response.status_code == 200
    assert response.json()["token_configured"] is True
    status = client.get(f"{API}/updates").json()
    assert status["token_configured"] is True
    assert "ghp_example_secret" not in json.dumps(status)
    path = updater.token_file(client.app.state.settings)
    assert path.read_text().strip() == "ghp_example_secret"
    assert (path.stat().st_mode & 0o777) == 0o600

    cleared = client.post(f"{API}/updates/token", json={"token": ""})
    assert cleared.json()["token_configured"] is False
    assert not path.exists()


def test_update_apply_requires_confirmation_and_swaps_files(client, tmp_path, monkeypatch):
    install = tmp_path / "install"
    _make_install(install)
    _patch_updater(monkeypatch, install, "1.1.0")

    refused = client.post(f"{API}/updates/apply", json={"confirm": False})
    assert refused.status_code == 400
    assert refused.json()["error"]["code"] == "confirmation_required"
    assert (install / "VERSION").read_text().strip() == "1.0.4"

    applied = client.post(f"{API}/updates/apply", json={"confirm": True, "version": "1.1.0"})
    assert applied.status_code == 200, applied.text
    body = applied.json()
    assert body["from"] == "1.0.4" and body["to"] == "1.1.0"
    assert (install / "VERSION").read_text().strip() == "1.1.0"
    assert (install / "backend" / "aurora_api" / "app.py").read_text() == "# new\n"
    assert Path(body["backup"], "VERSION").read_text().strip() == "1.0.4"

    status = client.get(f"{API}/updates").json()
    assert status["pending"]["to"] == "1.1.0"
    assert status["pending"]["from"] == "1.0.4"
    assert status["history"][0]["action"] == "update_applied"
    assert status["repo"] == "ithig124-hub/AuroraOS"

    # Nothing else is offered while that update waits to be confirmed.
    again = client.post(f"{API}/updates/apply", json={"confirm": True})
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "update_pending"


def test_failed_start_rolls_back_to_last_good_version(client, tmp_path, monkeypatch):
    install = tmp_path / "install"
    _make_install(install)
    updater = _patch_updater(monkeypatch, install, "1.1.0")
    applied = client.post(f"{API}/updates/apply", json={"confirm": True, "version": "1.1.0"})
    assert applied.status_code == 200
    assert (install / "VERSION").read_text().strip() == "1.1.0"

    result = updater.wait_for_version(
        _settings(),
        "1.1.0",
        "http://127.0.0.1:1/api/health",
        timeout=0.01,
        interval=0,
        health_check=lambda url: "1.0.4",
        sleep=lambda seconds: None,
    )
    assert result["rolled_back"] is True
    assert result["to"] == "1.0.4"
    assert (install / "VERSION").read_text().strip() == "1.0.4"
    assert (install / "backend" / "aurora_api" / "app.py").read_text() == "# old\n"
    assert (install / "frontend" / "dist" / "index.html").read_text() == "<!-- old -->"

    status = client.get(f"{API}/updates").json()
    assert status["pending"] is None
    assert status["last_good"] == "1.0.4"
    assert status["history"][0]["action"] == "rollback"
    assert status["history"][0]["from"] == "1.1.0"
    titles = [item["title"] for item in client.get(f"{API}/notifications").json()["items"]]
    assert "Update rolled back" in titles


def test_new_version_that_starts_is_confirmed_as_last_good(client, tmp_path, monkeypatch):
    install = tmp_path / "install"
    _make_install(install)
    updater = _patch_updater(monkeypatch, install, "1.1.0")
    assert client.post(f"{API}/updates/apply", json={"confirm": True, "version": "1.1.0"}).status_code == 200

    result = updater.wait_for_version(
        _settings(),
        "1.1.0",
        "http://127.0.0.1:1/api/health",
        timeout=0.5,
        interval=0,
        health_check=lambda url: "1.1.0",
        sleep=lambda seconds: None,
    )
    assert result["action"] == "confirmed"
    assert result["confirmed"] is True
    status = client.get(f"{API}/updates").json()
    assert status["pending"] is None
    assert status["last_good"] == "1.1.0"
    assert status["history"][0]["action"] == "update_confirmed"
    assert (install / "VERSION").read_text().strip() == "1.1.0", "the good version stays in place"


def test_update_refuses_mismatched_or_unsafe_archives(client, tmp_path, monkeypatch):
    install = tmp_path / "install"
    _make_install(install)

    # GitHub says 1.1.0 but the archive carries 1.2.0.
    updater = _patch_updater(monkeypatch, install, "1.1.0", _release_zip("1.2.0", "evil"))
    mismatch = client.post(f"{API}/updates/apply", json={"confirm": True, "version": "1.1.0"})
    assert mismatch.status_code == 400
    assert mismatch.json()["error"]["code"] == "version_mismatch"
    assert (install / "VERSION").read_text().strip() == "1.0.4"

    # An archive with a path that escapes the extraction folder is refused.
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        zf.writestr("../escape.txt", "bad")
        zf.writestr("AuroraOS-main/VERSION", "1.1.0\n")
    updater = _patch_updater(monkeypatch, install, "1.1.0", buffer.getvalue())
    unsafe = client.post(f"{API}/updates/apply", json={"confirm": True, "version": "1.1.0"})
    assert unsafe.status_code == 400
    assert unsafe.json()["error"]["code"] == "invalid_archive"
    assert (install / "VERSION").read_text().strip() == "1.0.4"

    # An archive that is not Aurora (no backend) is refused before any swap.
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        zf.writestr("AuroraOS-main/VERSION", "1.1.0\n")
        zf.writestr("AuroraOS-main/readme.txt", "hello")
    updater = _patch_updater(monkeypatch, install, "1.1.0", buffer.getvalue())
    wrong = client.post(f"{API}/updates/apply", json={"confirm": True, "version": "1.1.0"})
    assert wrong.status_code == 400
    assert wrong.json()["error"]["code"] == "invalid_archive"

    # A GitHub version change between check and apply is caught.
    updater = _patch_updater(monkeypatch, install, "1.1.1", _release_zip("1.1.1"))
    changed = client.post(f"{API}/updates/apply", json={"confirm": True, "version": "1.1.0"})
    assert changed.status_code == 400
    assert changed.json()["error"]["code"] == "version_changed"
    assert (install / "VERSION").read_text().strip() == "1.0.4"


def test_update_write_is_cross_origin_protected(client, tmp_path, monkeypatch):
    install = tmp_path / "install"
    _make_install(install)
    _patch_updater(monkeypatch, install, "1.1.0")
    response = client.post(
        f"{API}/updates/apply",
        json={"confirm": True},
        headers={"Origin": "https://evil.example"},
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "cross_origin"


# -- Pi update reliability: restart readiness, safe swap, diagnostics ---------

def test_update_is_blocked_with_cause_and_fix_when_restart_is_not_ready(client, tmp_path, monkeypatch):
    install = tmp_path / "install"
    _make_install(install)
    updater = _patch_updater(monkeypatch, install, "1.1.0")
    monkeypatch.setattr(
        updater,
        "restart_readiness",
        lambda: {
            "configured": True,
            "command": "sudo -n /usr/bin/systemctl --no-block restart aurora-api.service",
            "sudo_present": True,
            "ready": False,
            "reason": "The service user is not allowed to restart Aurora with sudo. The rule /etc/sudoers.d/aurora-update is missing or wrong.",
            "fix": "sudo bash deploy/update.sh",
            "detail": "",
        },
    )
    response = client.post(f"{API}/updates/apply", json={"confirm": True, "version": "1.1.0"})
    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "restart_unavailable"
    assert "/etc/sudoers.d/aurora-update" in error["message"]
    assert error["fix"] == "sudo bash deploy/update.sh"
    assert (install / "VERSION").read_text().strip() == "1.0.4"
    status = client.get(f"{API}/updates").json()
    assert status["pending"] is None
    assert status["restart"]["ready"] is False


def test_failed_restart_restores_previous_files_and_reports_fix(client, tmp_path, monkeypatch):
    install = tmp_path / "install"
    _make_install(install)
    updater = _patch_updater(monkeypatch, install, "1.1.0")
    monkeypatch.setattr(
        updater,
        "_request_restart",
        lambda: {
            "requested": False,
            "detail": "The service user is not allowed to restart Aurora with sudo.",
            "fix": "sudo systemctl restart aurora-api.service",
        },
    )
    response = client.post(f"{API}/updates/apply", json={"confirm": True, "version": "1.1.0"})
    assert response.status_code == 500
    error = response.json()["error"]
    assert error["code"] == "restart_failed"
    assert error["fix"] == "sudo systemctl restart aurora-api.service"
    assert (install / "VERSION").read_text().strip() == "1.0.4"
    assert (install / "backend" / "aurora_api" / "app.py").read_text() == "# old\n"
    status = client.get(f"{API}/updates").json()
    assert status["pending"] is None
    assert status["last_error"]["action"] == "update_failed"


def test_swap_and_rollback_work_when_install_parent_is_read_only(client, tmp_path, monkeypatch):
    import os

    install = tmp_path / "opt" / "aurora"
    _make_install(install)
    updater = _patch_updater(monkeypatch, install, "1.1.0")
    opt = install.parent
    # On the Pi /opt/aurora is root-owned and the service user aurora cannot
    # remove the managed folders themselves. Only their contents are writable.
    os.chmod(opt, 0o555)
    try:
        applied = client.post(f"{API}/updates/apply", json={"confirm": True, "version": "1.1.0"})
        assert applied.status_code == 200, applied.text
        assert (install / "VERSION").read_text().strip() == "1.1.0"
        assert (install / "backend" / "aurora_api" / "app.py").read_text() == "# new\n"
        assert (install / "migrations" / "001_init.sql").read_text() == "-- new\n"
        assert (install / "frontend" / "dist" / "index.html").read_text() == "<!-- new -->"

        result = updater.wait_for_version(
            _settings(),
            "1.1.0",
            "http://127.0.0.1:1/api/health",
            timeout=0.01,
            interval=0,
            health_check=lambda url: "1.0.4",
            sleep=lambda seconds: None,
        )
        assert result["rolled_back"] is True
        assert (install / "VERSION").read_text().strip() == "1.0.4"
        assert (install / "backend" / "aurora_api" / "app.py").read_text() == "# old\n"
        assert (install / "frontend" / "dist" / "index.html").read_text() == "<!-- old -->"
    finally:
        os.chmod(opt, 0o755)


def test_diagnostics_endpoint_shows_versions_permissions_and_last_error(client, tmp_path, monkeypatch):
    install = tmp_path / "install"
    _make_install(install)
    updater = _patch_updater(monkeypatch, install, "1.1.0")
    monkeypatch.setattr(
        updater,
        "_request_restart",
        lambda: {"requested": False, "detail": "sudo refused", "fix": "sudo systemctl restart aurora-api.service"},
    )
    assert client.post(f"{API}/updates/apply", json={"confirm": True, "version": "1.1.0"}).status_code == 500

    response = client.get(f"{API}/updates/diagnostics")
    assert response.status_code == 200
    diag = response.json()
    assert diag["running_version"] == "1.0.4"
    assert diag["disk_version"] == "1.0.4"
    assert diag["permissions_ok"] is True
    assert diag["last_error"]["action"] == "update_failed"
    assert "sudo refused" in diag["text"]
    assert "Version file on disk:" in diag["text"]
    assert "Restart ready:" in diag["text"]
    assert "Writable" not in diag["text"] or "writable" in diag["text"]


def test_restart_readiness_reports_missing_sudo_rule_and_missing_sudo(monkeypatch):
    from aurora_services import updater

    monkeypatch.setenv("AURORA_UPDATE_RESTART_CMD", "sudo -n /usr/bin/systemctl --no-block restart aurora-api.service")
    monkeypatch.setattr(updater.shutil, "which", lambda name: "/usr/bin/sudo" if name == "sudo" else None)
    monkeypatch.setattr(updater, "_run", lambda cmd, timeout=15: (1, "sudo: a password is required"))
    ready = updater.restart_readiness()
    assert ready["ready"] is False
    assert "/etc/sudoers.d/aurora-update" in ready["reason"]
    assert ready["fix"].startswith("sudo bash deploy/update.sh")

    monkeypatch.setattr(updater, "_run", lambda cmd, timeout=15: (1, "sudo: a terminal is required to read the password"))
    request = updater._request_restart()
    assert request["requested"] is False
    assert "not allowed to restart" in request["detail"]
    assert request["fix"] == "sudo systemctl restart aurora-api.service"

    monkeypatch.setattr(updater.shutil, "which", lambda name: None)
    no_sudo = updater.restart_readiness()
    assert no_sudo["ready"] is False
    assert "sudo is not installed" in no_sudo["reason"]

    monkeypatch.delenv("AURORA_UPDATE_RESTART_CMD", raising=False)
    missing = updater.restart_readiness()
    assert missing["configured"] is False
    assert missing["ready"] is False
    assert "AURORA_UPDATE_RESTART_CMD" in missing["reason"]


# -- full Update Centre updates: helper, units and deploy scripts -------------


def test_update_centre_applies_privileged_files_and_reports_them(client, tmp_path, monkeypatch):
    install = tmp_path / "install"
    _make_install(install)
    updater = _patch_updater(monkeypatch, install, "1.1.0")
    applied_calls = []

    def apply_privileged(settings, source, version):
        applied_calls.append((Path(source), version))
        return {
            "version": version,
            "from": "1.0.4",
            "backup": "20260101-000000-priv",
            "changed": ["/usr/lib/aurora/aurora-helper", "/etc/systemd/system/aurora-helper.service"],
            "restart_required": True,
        }

    monkeypatch.setattr(updater, "_helper_apply_privileged", apply_privileged)
    confirmed = []
    monkeypatch.setattr(
        updater.helper_client,
        "call",
        lambda settings, payload, timeout=20.0: confirmed.append(payload) or {"ok": True, "result": {"cleared": True}},
    )

    response = client.post(f"{API}/updates/apply", json={"confirm": True, "version": "1.1.0"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["to"] == "1.1.0"
    assert body["privileged"]["backup"] == "20260101-000000-priv"
    assert body["helper_restart"]["requested"] is True
    assert "helper" in body["note"]
    assert applied_calls and applied_calls[0][1] == "1.1.0"
    assert (install / "VERSION").read_text().strip() == "1.1.0"

    status = client.get(f"{API}/updates").json()
    assert status["pending"]["privileged_backup"] == "20260101-000000-priv"
    assert "helper, units and scripts installed" in status["history"][0]["detail"]

    result = updater.wait_for_version(
        _settings(),
        "1.1.0",
        "http://127.0.0.1:1/api/health",
        timeout=0.2,
        interval=0,
        health_check=lambda url: "1.1.0",
        sleep=lambda seconds: None,
    )
    assert result["action"] == "confirmed"
    confirm_calls = [payload for payload in confirmed if payload.get("action") == "update.confirm"]
    assert confirm_calls and confirm_calls[0]["params"]["backup"] == "20260101-000000-priv"
    assert client.get(f"{API}/updates").json()["pending"] is None


def test_update_is_blocked_when_helper_cannot_apply_privileged_files(client, tmp_path, monkeypatch):
    install = tmp_path / "install"
    _make_install(install)
    updater = _patch_updater(monkeypatch, install, "1.1.0")
    monkeypatch.setattr(
        updater,
        "privileged_readiness",
        lambda settings=None: {
            "configured": True,
            "ready": False,
            "helper_version": "1.0.13",
            "reason": "The installed helper (version 1.0.13) cannot install helper and systemd unit changes.",
            "fix": "sudo aurora-update  # or one-time: sudo bash deploy/update.sh",
            "detail": "",
        },
    )
    response = client.post(f"{API}/updates/apply", json={"confirm": True, "version": "1.1.0"})
    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "privileged_update_unavailable"
    assert "helper and systemd unit" in error["message"]
    assert "aurora-update" in error["fix"]
    assert (install / "VERSION").read_text().strip() == "1.0.4"
    assert client.get(f"{API}/updates").json()["pending"] is None


def test_privileged_apply_failure_restores_app_files_and_clears_pending(client, tmp_path, monkeypatch):
    install = tmp_path / "install"
    _make_install(install)
    updater = _patch_updater(monkeypatch, install, "1.1.0")

    def fail(settings, source, version):
        raise updater.UpdateError("privileged_update_failed", "The new helper failed its self-test.", 500)

    monkeypatch.setattr(updater, "_helper_apply_privileged", fail)
    response = client.post(f"{API}/updates/apply", json={"confirm": True, "version": "1.1.0"})
    assert response.status_code == 500
    error = response.json()["error"]
    assert error["code"] == "privileged_update_failed"
    assert "helper failed its self-test" in error["message"]
    assert "previous version is still in place" in error["message"]
    assert (install / "VERSION").read_text().strip() == "1.0.4"
    assert (install / "backend" / "aurora_api" / "app.py").read_text() == "# old\n"
    status = client.get(f"{API}/updates").json()
    assert status["pending"] is None
    assert status["history"][0]["action"] == "update_failed"
    assert "Privileged files failed" in status["history"][0]["detail"]


def test_helper_restart_failure_restores_privileged_and_app_files(client, tmp_path, monkeypatch):
    install = tmp_path / "install"
    _make_install(install)
    updater = _patch_updater(monkeypatch, install, "1.1.0")
    monkeypatch.setattr(
        updater,
        "_wait_for_helper_version",
        lambda settings, expected, **kwargs: {"ok": False, "detail": "The helper answered version '1.0.13' instead of 1.1.0."},
    )
    rollback_calls = []

    def rollback(settings, backup_id="", **kwargs):
        rollback_calls.append(backup_id)
        return {"rolled_back": True, "via": "test", "detail": "restored"}

    monkeypatch.setattr(updater, "_rollback_privileged", rollback)
    response = client.post(f"{API}/updates/apply", json={"confirm": True, "version": "1.1.0"})
    assert response.status_code == 500
    error = response.json()["error"]
    assert error["code"] == "helper_restart_failed"
    assert "new helper could not be started" in error["message"]
    assert "previous helper, systemd units and app files were restored" in error["message"]
    assert error["fix"] == "sudo aurora-update"
    assert rollback_calls == ["20260101-000000-test"]
    assert (install / "VERSION").read_text().strip() == "1.0.4"
    status = client.get(f"{API}/updates").json()
    assert status["pending"] is None
    assert status["history"][0]["action"] == "update_failed"


def test_watchdog_rollback_restores_privileged_files_too(client, tmp_path, monkeypatch):
    install = tmp_path / "install"
    _make_install(install)
    updater = _patch_updater(monkeypatch, install, "1.1.0")
    assert client.post(f"{API}/updates/apply", json={"confirm": True, "version": "1.1.0"}).status_code == 200

    rollback_calls = []

    def rollback(settings, backup_id="", **kwargs):
        rollback_calls.append(backup_id)
        return {"rolled_back": True, "via": "test", "detail": "restored"}

    monkeypatch.setattr(updater, "_rollback_privileged", rollback)
    result = updater.wait_for_version(
        _settings(),
        "1.1.0",
        "http://127.0.0.1:1/api/health",
        timeout=0.01,
        interval=0,
        health_check=lambda url: "1.0.4",
        sleep=lambda seconds: None,
    )
    assert result["rolled_back"] is True
    assert rollback_calls == ["20260101-000000-test"]
    assert result["privileged"]["rolled_back"] is True
    assert (install / "VERSION").read_text().strip() == "1.0.4"
    status = client.get(f"{API}/updates").json()
    assert status["pending"] is None
    assert "Helper files restored from backup" in status["history"][0]["detail"]
    titles = [item["title"] for item in client.get(f"{API}/notifications").json()["items"]]
    assert "Update rolled back" in titles


def test_checksum_mismatch_stops_update_before_any_change(client, tmp_path, monkeypatch):
    install = tmp_path / "install"
    _make_install(install)
    updater = _patch_updater(monkeypatch, install, "1.1.0")

    def bad_digest_fetch(url, headers=None, timeout=15):
        data = _release_payload("1.1.0")
        data["assets"][0]["digest"] = "sha256:" + "0" * 64
        return data

    monkeypatch.setattr(updater, "fetch_json", bad_digest_fetch)
    response = client.post(f"{API}/updates/apply", json={"confirm": True, "version": "1.1.0"})
    assert response.status_code == 502
    error = response.json()["error"]
    assert error["code"] == "checksum_failed"
    assert "SHA-256" in error["message"]
    assert "Nothing was changed" in error["message"]
    assert (install / "VERSION").read_text().strip() == "1.0.4"
    assert client.get(f"{API}/updates").json()["pending"] is None
    backups = _settings().data_dir / "updates" / "backups"
    assert not backups.exists() or not any(backups.iterdir())


def test_privileged_readiness_needs_the_new_helper_capability(monkeypatch):
    from aurora_services import updater

    settings = _settings()
    monkeypatch.setattr(updater.helper_client, "available", lambda: True)
    monkeypatch.setattr(
        updater.helper_client,
        "call",
        lambda *args, **kwargs: {
            "ok": True,
            "result": {"version": "1.0.14", "privilegedUpdate": True, "capabilities": ["update.apply"]},
        },
    )
    ready = updater.privileged_readiness(settings)
    assert ready["ready"] is True
    assert ready["helper_version"] == "1.0.14"

    monkeypatch.setattr(
        updater.helper_client,
        "call",
        lambda *args, **kwargs: {"ok": True, "result": {"version": "1.0.13"}},
    )
    old = updater.privileged_readiness(settings)
    assert old["ready"] is False
    assert "cannot install" in old["reason"]
    assert "aurora-update" in old["fix"]

    monkeypatch.setattr(updater.helper_client, "available", lambda: False)
    down = updater.privileged_readiness(settings)
    assert down["ready"] is False
    assert "not running" in down["reason"]


def test_wait_for_helper_version_polls_until_the_new_helper_answers():
    from aurora_services import updater

    replies = iter(
        [
            {"ok": True, "result": {"version": "1.0.13"}},
            {"ok": False, "error": {"code": "helper_unreachable"}},
            {"ok": True, "result": {"version": "1.1.0"}},
        ]
    )
    result = updater._wait_for_helper_version(
        _settings(),
        "1.1.0",
        timeout=1,
        interval=0,
        info_fn=lambda: next(replies),
        sleep=lambda seconds: None,
    )
    assert result["ok"] is True
    assert result["version"] == "1.1.0"

    failed = updater._wait_for_helper_version(
        _settings(),
        "1.1.0",
        timeout=0,
        interval=0,
        info_fn=lambda: {"ok": True, "result": {"version": "1.0.13"}},
        sleep=lambda seconds: None,
    )
    assert failed["ok"] is False
    assert "'1.0.13' instead of 1.1.0" in failed["detail"]
