"""Privileged file updates applied by the Aurora helper.

These tests run the real helper policy against temporary target folders, so
they cover the helper self-test, backups, file modes, sudoers rules, systemd
reload, automatic restore on failure and the shell rollback command.
"""

from __future__ import annotations

import json
import os
import stat
import subprocess
from pathlib import Path

import pytest

from aurora_helper import policy

ROOT = Path(__file__).resolve().parents[1]
VERSION = "1.0.18"


def _write(path: Path, text: str, mode: int = 0o644) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    os.chmod(path, mode)


def _stage_release(data_dir: Path, version: str = VERSION) -> Path:
    staging = data_dir / "updates" / "work" / "20260101-000000" / "extracted" / f"aurora-{version}"
    (staging / "deploy").mkdir(parents=True, exist_ok=True)
    (staging / "VERSION").write_text(version + "\n", encoding="utf-8")
    # Copy the real helper tree so the staged self-test is real too.
    import shutil

    shutil.copytree(
        ROOT / "privileged-helper",
        staging / "privileged-helper",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        dirs_exist_ok=True,
    )
    init = staging / "privileged-helper" / "aurora_helper" / "__init__.py"
    text = init.read_text(encoding="utf-8")
    lines = [
        f'__version__ = "{version}"' if line.startswith("__version__") else line
        for line in text.splitlines()
    ]
    init.write_text("\n".join(lines) + "\n", encoding="utf-8")
    _write(staging / "deploy" / "update.sh", "#!/usr/bin/env bash\nset -euo pipefail\necho fake update\n", 0o644)
    _write(staging / "deploy" / "aurora-update.sh", "#!/usr/bin/env bash\nset -euo pipefail\necho fake terminal update\n", 0o644)
    real_rollback = (ROOT / "deploy" / "aurora-privileged-rollback.sh").read_text(encoding="utf-8")
    _write(staging / "deploy" / "aurora-privileged-rollback.sh", real_rollback, 0o644)
    real_remote = (ROOT / "deploy" / "aurora-remote.sh").read_text(encoding="utf-8")
    _write(staging / "deploy" / "aurora-remote.sh", real_remote, 0o644)
    real_remote_setup = (ROOT / "deploy" / "aurora-remote-setup.sh").read_text(encoding="utf-8")
    _write(staging / "deploy" / "aurora-remote-setup.sh", real_remote_setup, 0o644)
    _write(staging / "deploy" / "aurora-api.service", "[Unit]\nDescription=new api unit\n")
    _write(staging / "deploy" / "aurora-helper.service", "[Unit]\nDescription=new helper unit\n")
    _write(staging / "deploy" / "avahi" / "aurora-chronicle.service", "new avahi unit\n")
    _write(staging / "deploy" / "notes.txt", "new deploy note\n")
    return staging


class UpdateEnv:
    def __init__(self, tmp_path: Path):
        self.tmp = tmp_path
        self.app_dir = tmp_path / "opt" / "aurora"
        self.helper_dir = tmp_path / "usr" / "lib" / "aurora"
        self.unit_dir = tmp_path / "etc" / "systemd" / "system"
        self.deploy_dir = self.app_dir / "deploy"
        self.local_bin = tmp_path / "usr" / "local" / "bin"
        self.local_sbin = tmp_path / "usr" / "local" / "sbin"
        self.sudoers = tmp_path / "etc" / "sudoers.d" / "aurora-update"
        self.avahi_dir = tmp_path / "etc" / "avahi" / "services"
        self.data_dir = tmp_path / "var" / "lib" / "aurora"
        self.priv_dir = tmp_path / "var" / "lib" / "aurora-privileged"
        self.systemctl = tmp_path / "fake-systemctl"
        self.systemctl_log = tmp_path / "systemctl.log"
        self.mount_root = tmp_path / "mnt" / "aurora" / "drives"

        _write(self.app_dir / "VERSION", "1.0.13\n")
        _write(self.helper_dir / "aurora-helper", "old launcher\n")
        _write(self.helper_dir / "aurora_helper" / "__init__.py", '__version__ = "1.0.13"\n')
        _write(self.helper_dir / "old_marker.txt", "old helper\n")
        _write(self.deploy_dir / "update.sh", "#!/usr/bin/env bash\necho old update\n")
        _write(self.deploy_dir / "old.sh", "#!/usr/bin/env bash\necho old script\n")
        _write(self.unit_dir / "aurora-api.service", "[Unit]\nDescription=old api unit\n")
        _write(self.unit_dir / "aurora-helper.service", "[Unit]\nDescription=old helper unit\n")
        _write(self.sudoers, "aurora ALL=(root) NOPASSWD: /usr/bin/systemctl --no-block restart aurora-api.service\n", 0o440)
        _write(self.avahi_dir / "aurora-chronicle.service", "old avahi unit\n")
        self.local_bin.mkdir(parents=True, exist_ok=True)
        self.local_sbin.mkdir(parents=True, exist_ok=True)
        _write(
            self.systemctl,
            "#!/usr/bin/env bash\n"
            "printf '%s\\n' \"$*\" >> \"$FAKE_SYSTEMCTL_LOG\"\n"
            "exit 0\n",
            0o755,
        )
        self.ctx = policy.Context(
            data_dir=self.data_dir,
            mount_root=self.mount_root,
            db_path=self.data_dir / "aurora.db",
            dry_run=False,
        )

    def install_env(self, monkeypatch) -> None:
        values = {
            "AURORA_APP_DIR": str(self.app_dir),
            "AURORA_HELPER_INSTALL_DIR": str(self.helper_dir),
            "AURORA_UNIT_DIR": str(self.unit_dir),
            "AURORA_DEPLOY_DIR": str(self.deploy_dir),
            "AURORA_LOCAL_BIN_DIR": str(self.local_bin),
            "AURORA_LOCAL_SBIN_DIR": str(self.local_sbin),
            "AURORA_SUDOERS_FILE": str(self.sudoers),
            "AURORA_AVAHI_DIR": str(self.avahi_dir),
            "AURORA_PRIV_DIR": str(self.priv_dir),
            "AURORA_HELPER_SYSTEMCTL": str(self.systemctl),
            "AURORA_HELPER_VISUDO": "off",
            "AURORA_SYSTEMCTL_BIN": "/usr/bin/systemctl",
            "AURORA_SERVICE_USER": "aurora",
            "FAKE_SYSTEMCTL_LOG": str(self.systemctl_log),
        }
        for key, value in values.items():
            monkeypatch.setenv(key, value)

    def systemctl_calls(self) -> list[str]:
        if not self.systemctl_log.exists():
            return []
        return self.systemctl_log.read_text(encoding="utf-8").splitlines()


@pytest.fixture()
def update_env(tmp_path, monkeypatch):
    env = UpdateEnv(tmp_path)
    env.install_env(monkeypatch)
    return env


def _apply(env: UpdateEnv, staging: Path, version: str = VERSION) -> dict:
    return policy.handle(
        env.ctx,
        {
            "protocol": 1,
            "action": "update.apply",
            "params": {"staging": str(staging), "version": version},
        },
        peer="test",
    )


def _apply_request(env: UpdateEnv) -> dict:
    staging = _stage_release(env.data_dir)
    result = _apply(env, staging)
    return {"staging": staging, **result}


def test_privileged_update_installs_helper_units_scripts_sudoers_and_backup(update_env):
    staging = _stage_release(update_env.data_dir)
    result = _apply(update_env, staging)

    backup_id = result["backup"]
    assert backup_id.startswith("20")
    assert result["version"] == VERSION
    assert result["from"] == "1.0.13"
    assert result["restart_required"] is True

    # Helper tree installed with the right modes.
    launcher = update_env.helper_dir / "aurora-helper"
    assert (update_env.helper_dir / "aurora_helper" / "policy.py").exists()
    assert "update.apply" in (update_env.helper_dir / "aurora_helper" / "policy.py").read_text(encoding="utf-8")
    assert not (update_env.helper_dir / "old_marker.txt").exists()
    assert stat.S_IMODE(launcher.stat().st_mode) == 0o755
    assert stat.S_IMODE((update_env.helper_dir / "aurora_helper" / "policy.py").stat().st_mode) == 0o644
    assert '__version__ = "1.0.18"' in (update_env.helper_dir / "aurora_helper" / "__init__.py").read_text(encoding="utf-8")

    # Deploy scripts and update commands are installed root-owned by the helper.
    assert "fake update" in (update_env.deploy_dir / "update.sh").read_text(encoding="utf-8")
    assert stat.S_IMODE((update_env.deploy_dir / "update.sh").stat().st_mode) == 0o755
    assert (update_env.deploy_dir / "notes.txt").read_text(encoding="utf-8") == "new deploy note\n"
    assert not (update_env.deploy_dir / "old.sh").exists()
    assert "fake terminal update" in (update_env.local_bin / "aurora-update").read_text(encoding="utf-8")
    assert stat.S_IMODE((update_env.local_bin / "aurora-update").stat().st_mode) == 0o755
    rollback_bin = update_env.local_sbin / "aurora-privileged-rollback"
    assert rollback_bin.exists() and stat.S_IMODE(rollback_bin.stat().st_mode) == 0o755
    remote_bin = update_env.local_sbin / "aurora-remote"
    assert remote_bin.exists() and stat.S_IMODE(remote_bin.stat().st_mode) == 0o755
    remote_setup_bin = update_env.local_sbin / "aurora-remote-setup"
    assert remote_setup_bin.exists() and stat.S_IMODE(remote_setup_bin.stat().st_mode) == 0o755

    # Units, avahi unit and sudoers are updated.
    assert "new api unit" in (update_env.unit_dir / "aurora-api.service").read_text(encoding="utf-8")
    assert "new helper unit" in (update_env.unit_dir / "aurora-helper.service").read_text(encoding="utf-8")
    assert "new avahi unit" in (update_env.avahi_dir / "aurora-chronicle.service").read_text(encoding="utf-8")
    sudoers = update_env.sudoers.read_text(encoding="utf-8")
    assert "restart aurora-api.service" in sudoers
    assert "restart aurora-helper.service" in sudoers
    assert str(rollback_bin) in sudoers
    assert str(rollback_bin) + " *" in sudoers
    assert str(remote_bin) in sudoers
    assert str(remote_setup_bin) in sudoers
    assert str(update_env.local_bin / "aurora-update") in sudoers
    assert "aurora-update --allow-downgrade" in sudoers
    assert "aurora-update --check" in sudoers
    assert "aurora-update --dry-run" in sudoers
    assert stat.S_IMODE(update_env.sudoers.stat().st_mode) == 0o440
    assert update_env.systemctl_calls() == ["daemon-reload"]

    # The root-only backup keeps the old helper, units, deploy scripts and sudoers.
    backup = update_env.priv_dir / "backups" / backup_id
    manifest = json.loads((backup / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["targets"]["helper"]["existed"] is True
    assert manifest["targets"]["aurora_update"]["existed"] is False
    assert (backup / "files" / "helper" / "old_marker.txt").read_text(encoding="utf-8") == "old helper\n"
    assert (backup / "files" / "helper" / "aurora-helper").read_text(encoding="utf-8") == "old launcher\n"
    assert "old api unit" in (backup / "files" / "unit_api").read_text(encoding="utf-8")
    assert "old update" in (backup / "files" / "deploy" / "update.sh").read_text(encoding="utf-8")
    assert "restart aurora-api.service" in (backup / "files" / "sudoers").read_text(encoding="utf-8")
    pending = json.loads((update_env.priv_dir / "pending").read_text(encoding="utf-8"))
    assert pending["id"] == backup_id
    assert pending["version"] == VERSION
    assert stat.S_IMODE((update_env.priv_dir / "pending").stat().st_mode) == 0o600


def test_shell_rollback_script_restores_helper_units_and_scripts(update_env):
    staging = _stage_release(update_env.data_dir)
    result = _apply(update_env, staging)
    backup_id = result["backup"]

    fake_bin = update_env.tmp / "fake-bin"
    _write(fake_bin / "id", "#!/bin/sh\necho 0\n", 0o755)
    env = os.environ.copy()
    env["PATH"] = f"{fake_bin}:{env['PATH']}"
    env["AURORA_PRIV_DIR"] = str(update_env.priv_dir)
    env["AURORA_HELPER_SYSTEMCTL"] = str(update_env.systemctl)
    env["FAKE_SYSTEMCTL_LOG"] = str(update_env.systemctl_log)
    proc = subprocess.run(
        ["bash", str(ROOT / "deploy" / "aurora-privileged-rollback.sh"), backup_id],
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    assert f"Restored the Aurora helper files from backup {backup_id}" in proc.stdout

    assert (update_env.helper_dir / "old_marker.txt").read_text(encoding="utf-8") == "old helper\n"
    assert not (update_env.helper_dir / "aurora_helper" / "policy.py").exists()
    assert (update_env.helper_dir / "aurora-helper").read_text(encoding="utf-8") == "old launcher\n"
    assert "old update" in (update_env.deploy_dir / "update.sh").read_text(encoding="utf-8")
    assert not (update_env.deploy_dir / "notes.txt").exists()
    assert "old api unit" in (update_env.unit_dir / "aurora-api.service").read_text(encoding="utf-8")
    assert "old helper unit" in (update_env.unit_dir / "aurora-helper.service").read_text(encoding="utf-8")
    assert not (update_env.local_bin / "aurora-update").exists()
    assert not (update_env.local_sbin / "aurora-privileged-rollback").exists()
    assert not (update_env.local_sbin / "aurora-remote").exists()
    assert "old avahi unit" in (update_env.avahi_dir / "aurora-chronicle.service").read_text(encoding="utf-8")
    assert "restart aurora-helper.service" not in update_env.sudoers.read_text(encoding="utf-8")
    assert "restart aurora-api.service" in update_env.sudoers.read_text(encoding="utf-8")
    assert not (update_env.priv_dir / "pending").exists()
    calls = update_env.systemctl_calls()
    assert calls[-2:] == ["daemon-reload", "--no-block restart aurora-helper.service"]

    # The helper operation gives the same result when the script is unavailable.
    rollback = policy.handle(
        update_env.ctx,
        {"protocol": 1, "action": "update.rollback", "params": {"backup": backup_id}},
        peer="test",
    )
    assert rollback["rolled_back"] is True
    assert rollback["backup"] == backup_id
    assert (update_env.helper_dir / "old_marker.txt").exists()


def test_privileged_update_rejects_staging_outside_update_work_folder(update_env):
    staging = _stage_release(update_env.data_dir)
    outside = update_env.tmp / "elsewhere" / "aurora-1.0.18"
    import shutil

    shutil.copytree(staging, outside)
    with pytest.raises(policy.HelperError) as exc:
        _apply(update_env, outside)
    assert exc.value.code == "invalid_target"
    assert "inside Aurora's own update work folder" in exc.value.message
    assert (update_env.helper_dir / "old_marker.txt").exists()
    assert not (update_env.unit_dir / "aurora-api.service").read_text(encoding="utf-8").startswith("[Unit]\nDescription=new")


def test_privileged_update_rejects_symlink_in_release(update_env):
    staging = _stage_release(update_env.data_dir)
    link = staging / "deploy" / "evil.sh"
    link.symlink_to("/etc/passwd")
    with pytest.raises(policy.HelperError) as exc:
        _apply(update_env, staging)
    assert exc.value.code == "invalid_release"
    assert "link" in exc.value.message
    assert (update_env.helper_dir / "old_marker.txt").exists()


def test_privileged_update_rejects_helper_version_mismatch(update_env):
    staging = _stage_release(update_env.data_dir)
    init = staging / "privileged-helper" / "aurora_helper" / "__init__.py"
    init.write_text('__version__ = "1.0.13"\n', encoding="utf-8")
    with pytest.raises(policy.HelperError) as exc:
        _apply(update_env, staging)
    assert exc.value.code == "version_mismatch"
    assert "1.0.13" in exc.value.message
    assert (update_env.helper_dir / "old_marker.txt").exists()


def test_privileged_update_rejects_broken_helper_selftest_before_any_change(update_env):
    staging = _stage_release(update_env.data_dir)
    (staging / "privileged-helper" / "aurora_helper" / "policy.py").write_text("this is not python\n", encoding="utf-8")
    with pytest.raises(policy.HelperError) as exc:
        _apply(update_env, staging)
    assert exc.value.code == "helper_selftest_failed"
    assert (update_env.helper_dir / "old_marker.txt").exists()
    assert "Description=old api unit" in (update_env.unit_dir / "aurora-api.service").read_text(encoding="utf-8")
    assert not (update_env.priv_dir / "backups").exists()


def test_privileged_update_restores_old_files_when_systemd_reload_fails(update_env, monkeypatch):
    staging = _stage_release(update_env.data_dir)

    def broken_reload():
        raise policy.HelperError("systemd_reload_failed", "daemon-reload said no")

    monkeypatch.setattr(policy, "_reload_systemd", broken_reload)
    with pytest.raises(policy.HelperError) as exc:
        _apply(update_env, staging)
    assert exc.value.code == "update_failed"
    assert "previous files were restored" in exc.value.message

    assert (update_env.helper_dir / "old_marker.txt").read_text(encoding="utf-8") == "old helper\n"
    assert not (update_env.helper_dir / "aurora_helper" / "policy.py").exists()
    assert "old update" in (update_env.deploy_dir / "update.sh").read_text(encoding="utf-8")
    assert not (update_env.deploy_dir / "notes.txt").exists()
    assert "old api unit" in (update_env.unit_dir / "aurora-api.service").read_text(encoding="utf-8")
    assert not (update_env.local_bin / "aurora-update").exists()
    assert "restart aurora-helper.service" not in update_env.sudoers.read_text(encoding="utf-8")
    assert not (update_env.priv_dir / "pending").exists()
    backups = list((update_env.priv_dir / "backups").iterdir())
    assert len(backups) == 1, "the backup is kept for a manual restore"


def test_privileged_update_dry_run_changes_nothing(update_env):
    staging = _stage_release(update_env.data_dir)
    dry_ctx = policy.Context(
        data_dir=update_env.data_dir,
        mount_root=update_env.mount_root,
        db_path=update_env.data_dir / "aurora.db",
        dry_run=True,
    )
    result = policy.handle(
        dry_ctx,
        {"protocol": 1, "action": "update.apply", "params": {"staging": str(staging), "version": VERSION}},
    )
    assert result["dry_run"] is True
    assert result["version"] == VERSION
    assert (update_env.helper_dir / "old_marker.txt").exists()
    assert "old api unit" in (update_env.unit_dir / "aurora-api.service").read_text(encoding="utf-8")
    assert not update_env.priv_dir.exists()


def test_update_confirm_clears_pending_marker_and_rollback_without_pending_is_safe(update_env):
    staging = _stage_release(update_env.data_dir)
    result = _apply(update_env, staging)
    backup_id = result["backup"]

    confirmed = policy.handle(
        update_env.ctx,
        {"protocol": 1, "action": "update.confirm", "params": {"backup": backup_id}},
    )
    assert confirmed["cleared"] is True
    assert not (update_env.priv_dir / "pending").exists()
    # A wrong backup id must not clear a pending marker.
    _apply(update_env, staging)
    newer = json.loads((update_env.priv_dir / "pending").read_text(encoding="utf-8"))["id"]
    wrong = policy.handle(
        update_env.ctx,
        {"protocol": 1, "action": "update.confirm", "params": {"backup": "19990101-000000-other"}},
    )
    assert wrong["cleared"] is False
    assert (update_env.priv_dir / "pending").exists()
    policy.handle(update_env.ctx, {"protocol": 1, "action": "update.confirm", "params": {"backup": newer}})
    none = policy.handle(update_env.ctx, {"protocol": 1, "action": "update.rollback", "params": {}})
    assert none["rolled_back"] is False
    assert "no privileged update" in none["detail"]


def test_helper_info_advertises_privileged_update_capability(tmp_path):
    ctx = policy.Context(data_dir=tmp_path / "data", mount_root=tmp_path / "mnt", db_path=tmp_path / "data" / "aurora.db", dry_run=True)
    info = policy.handle(ctx, {"protocol": 1, "action": "helper.info", "params": {}})
    assert info["version"] == VERSION
    assert info["privilegedUpdate"] is True
    assert "update.apply" in info["capabilities"]
    assert "update.rollback" in info["capabilities"]


def test_deploy_wiring_installs_full_update_paths_and_scripts_parse():
    update = (ROOT / "deploy" / "update.sh").read_text(encoding="utf-8")
    install = (ROOT / "deploy" / "install.sh").read_text(encoding="utf-8")
    terminal = (ROOT / "deploy" / "aurora-update.sh").read_text(encoding="utf-8")
    for text in (update, install):
        assert "deploy/aurora-update.sh" in text and "aurora-update" in text
        assert "deploy/aurora-privileged-rollback.sh" in text
        assert "deploy/aurora-remote.sh" in text and "aurora-remote" in text
        assert "deploy/aurora-remote-setup.sh" in text and "aurora-remote-setup" in text
        assert "restart aurora-helper.service" in text
        assert "/aurora-update" in text
    assert "sudo aurora-update" in terminal
    assert "deploy/update.sh" in terminal
    assert "sha256sum -c" in terminal
    for relative in ("deploy/update.sh", "deploy/install.sh", "deploy/aurora-update.sh", "deploy/aurora-privileged-rollback.sh", "deploy/aurora-remote.sh", "deploy/aurora-remote-setup.sh"):
        proc = subprocess.run(["bash", "-n", str(ROOT / relative)], capture_output=True, text=True)
        assert proc.returncode == 0, f"{relative}: {proc.stderr}"
    for relative in ("deploy/update.sh", "deploy/aurora-update.sh", "deploy/aurora-privileged-rollback.sh", "deploy/aurora-remote.sh", "deploy/aurora-remote-setup.sh"):
        assert stat.S_IMODE((ROOT / relative).stat().st_mode) & 0o111, f"{relative} must be executable"
    assert "1.0.18" in (ROOT / "privileged-helper" / "aurora_helper" / "__init__.py").read_text(encoding="utf-8")
