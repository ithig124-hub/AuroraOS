"""Terminal one-shot updater (deploy/aurora-update.sh).

A local HTTP server stands in for GitHub. The release ZIP is synthetic, so the
tests cover the real script logic: release reading, version compare, checksum
verification, safe unpacking, version check and the call to deploy/update.sh,
without touching the machine or the network.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import stat
import subprocess
import threading
import zipfile
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "deploy" / "aurora-update.sh"


def _release_zip(
    version: str,
    *,
    inner_version: str | None = None,
    omit_update: bool = False,
    symlink: bool = False,
    traversal: bool = False,
) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        def add(name: str, text: str, mode: int = 0o644) -> None:
            info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = mode << 16
            zf.writestr(info, text)

        prefix = f"aurora-{version}/"
        add(prefix + "VERSION", (inner_version or version) + "\n")
        add(prefix + "backend/aurora_api/app.py", "# test backend\n")
        add(prefix + "frontend/dist/index.html", "<!-- test -->")
        add(prefix + "privileged-helper/aurora-helper", "#!/usr/bin/env python3\n")
        if not omit_update:
            fake_update = (
                "#!/usr/bin/env bash\n"
                "set -euo pipefail\n"
                'ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"\n'
                'printf "%s\\n" "$*" > "${AURORA_TEST_UPDATE_LOG}"\n'
                'printf "%s\\n" "$AURORA_APP_DIR" >> "${AURORA_TEST_UPDATE_LOG}"\n'
                'mkdir -p "$AURORA_APP_DIR"\n'
                'cp "$ROOT/VERSION" "$AURORA_APP_DIR/VERSION"\n'
            )
            add(prefix + "deploy/update.sh", fake_update)
            add(prefix + "deploy/aurora-update.sh", "#!/usr/bin/env bash\necho terminal\n")
        if symlink:
            info = zipfile.ZipInfo(prefix + "deploy/link", date_time=(2026, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            zf.writestr(info, "/etc/passwd")
        if traversal:
            add("../escape.txt", "bad\n")
    return buffer.getvalue()


class _QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, format, *args):  # noqa: A002 - signature from the base class
        pass


@pytest.fixture()
def release_server(tmp_path):
    serve_dir = tmp_path / "serve"
    (serve_dir / "releases").mkdir(parents=True)
    handler = lambda *args, **kwargs: _QuietHandler(*args, directory=str(serve_dir), **kwargs)  # noqa: E731
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"

    def publish(version: str, *, zip_bytes: bytes | None = None, digest: str | None = "auto", omit_digest: bool = False):
        data = zip_bytes if zip_bytes is not None else _release_zip(version)
        name = f"ODYSSEY-AuroraOS-{version}.zip"
        (serve_dir / name).write_bytes(data)
        asset = {
            "name": name,
            "size": len(data),
            "browser_download_url": f"{base}/{name}",
            "url": f"https://api.github.com/repos/ithig124-hub/AuroraOS/releases/assets/1",
            "content_type": "application/zip",
        }
        if digest == "auto":
            asset["digest"] = "sha256:" + hashlib.sha256(data).hexdigest()
        elif digest is not None:
            asset["digest"] = digest
        payload = {
            "tag_name": f"v{version}",
            "name": f"ODYSSEY AuroraOS {version}",
            "body": "Test release.",
            "published_at": "2026-12-26T08:00:00Z",
            "html_url": f"https://github.com/ithig124-hub/AuroraOS/releases/tag/v{version}",
            "prerelease": False,
            "assets": [] if omit_digest else [asset],
        }
        (serve_dir / "releases" / "latest").write_text(json.dumps(payload), encoding="utf-8")
        return SimpleNamespace(version=version, name=name, data=data)

    try:
        yield SimpleNamespace(base=base, dir=serve_dir, publish=publish)
    finally:
        server.shutdown()
        server.server_close()


def _run_script(tmp_path: Path, server, *args: str, installed: str | None = "9.9.8", fake_root: bool = False):
    app_dir = tmp_path / "opt" / "aurora"
    if installed is not None:
        app_dir.mkdir(parents=True, exist_ok=True)
        (app_dir / "VERSION").write_text(installed + "\n", encoding="utf-8")
    env = os.environ.copy()
    env.update(
        {
            "AURORA_UPDATE_API": server.base,
            "AURORA_APP_DIR": str(app_dir),
            "AURORA_DATA_DIR": str(tmp_path / "var" / "lib" / "aurora"),
            "AURORA_TEST_UPDATE_LOG": str(tmp_path / "update.log"),
            "TMPDIR": str(tmp_path),
        }
    )
    if fake_root:
        fake_bin = tmp_path / "fake-bin"
        fake_bin.mkdir(exist_ok=True)
        fake_id = fake_bin / "id"
        fake_id.write_text("#!/bin/sh\necho 0\n", encoding="utf-8")
        fake_id.chmod(0o755)
        env["PATH"] = f"{fake_bin}:{env['PATH']}"
    proc = subprocess.run(
        ["bash", str(SCRIPT), *args],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    return SimpleNamespace(proc=proc, output=proc.stdout + proc.stderr, app_dir=app_dir, tmp=tmp_path)


def test_terminal_update_dry_run_downloads_verifies_and_changes_nothing(tmp_path, release_server):
    release = release_server.publish("9.9.9")
    result = _run_script(tmp_path, release_server, "--dry-run")
    assert result.proc.returncode == 0, result.output
    assert "Dry run complete: Aurora 9.9.9 is ready to install" in result.proc.stdout
    assert release.name in result.proc.stdout
    assert "verified" in result.proc.stdout
    assert (result.app_dir / "VERSION").read_text().strip() == "9.9.8"
    assert not (tmp_path / "update.log").exists()
    assert not list(tmp_path.glob("aurora-update.*")), "the temporary folder is cleaned up"


def test_terminal_update_rejects_a_checksum_mismatch(tmp_path, release_server):
    release_server.publish("9.9.9", digest="sha256:" + "0" * 64)
    result = _run_script(tmp_path, release_server, "--dry-run")
    assert result.proc.returncode != 0
    assert "SHA-256 checksum" in result.output
    assert "Nothing was changed" in result.output
    assert (result.app_dir / "VERSION").read_text().strip() == "9.9.8"


def test_terminal_update_rejects_a_release_without_a_digest(tmp_path, release_server):
    release_server.publish("9.9.9", digest=None)
    result = _run_script(tmp_path, release_server, "--dry-run")
    assert result.proc.returncode != 0
    assert "no SHA-256 digest" in result.output
    assert (result.app_dir / "VERSION").read_text().strip() == "9.9.8"


def test_terminal_update_reports_already_installed_and_check_mode(tmp_path, release_server):
    release_server.publish("9.9.9")
    same = _run_script(tmp_path, release_server, installed="9.9.9", fake_root=True)
    assert same.proc.returncode == 0
    assert "already installed" in same.proc.stdout
    assert not (tmp_path / "update.log").exists()

    check_tmp = tmp_path / "check"
    check_tmp.mkdir()
    check = _run_script(check_tmp, release_server, "--check", installed="9.9.8")
    assert check.proc.returncode == 0, check.output
    assert "installed   9.9.8" in check.proc.stdout
    assert "latest      9.9.9" in check.proc.stdout
    assert "update now  sudo aurora-update" in check.proc.stdout
    assert (check.app_dir / "VERSION").read_text().strip() == "9.9.8"


def test_terminal_update_refuses_older_release_without_allow_downgrade(tmp_path, release_server):
    release_server.publish("9.9.9")
    older = _run_script(tmp_path, release_server, "--check", installed="9.9.10")
    assert older.proc.returncode != 0
    assert "older than installed 9.9.10" in older.output
    assert "--allow-downgrade" in older.output


def test_terminal_update_rejects_archive_with_wrong_version_missing_files_and_unsafe_paths(tmp_path, release_server):
    release_server.publish("9.9.9", zip_bytes=_release_zip("9.9.9", inner_version="9.9.7"))
    wrong = _run_script(tmp_path, release_server, "--dry-run")
    assert wrong.proc.returncode != 0
    assert "archive says version 9.9.7" in wrong.output

    release_server.publish("9.9.9", zip_bytes=_release_zip("9.9.9", omit_update=True))
    missing = _run_script(tmp_path, release_server, "--dry-run")
    assert missing.proc.returncode != 0
    assert "missing deploy/update.sh" in missing.output

    release_server.publish("9.9.9", zip_bytes=_release_zip("9.9.9", traversal=True))
    traversal = _run_script(tmp_path, release_server, "--dry-run")
    assert traversal.proc.returncode != 0
    assert "unsafe path" in traversal.output
    assert not (tmp_path / "escape.txt").exists()

    release_server.publish("9.9.9", zip_bytes=_release_zip("9.9.9", symlink=True))
    link = _run_script(tmp_path, release_server, "--dry-run")
    assert link.proc.returncode != 0
    assert "symbolic link" in link.output


def test_terminal_update_runs_the_full_update_on_the_pi(tmp_path, release_server):
    release_server.publish("9.9.9")
    result = _run_script(tmp_path, release_server, fake_root=True)
    assert result.proc.returncode == 0, result.output
    assert "Running the full updater" in result.proc.stdout
    assert "Aurora 9.9.9 is installed and answering" in result.proc.stdout
    assert "Update Centre can now apply full updates" in result.proc.stdout
    assert (result.app_dir / "VERSION").read_text().strip() == "9.9.9"
    log = (tmp_path / "update.log").read_text(encoding="utf-8")
    assert str(result.app_dir) in log
    assert not list(tmp_path.glob("aurora-update.*"))


def test_terminal_update_fails_clearly_when_the_updater_fails(tmp_path, release_server):
    broken = _release_zip("9.9.9")
    # Replace the fake update.sh with one that exits with an error.
    source = zipfile.ZipFile(io.BytesIO(broken))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as zf:
        for info in source.infolist():
            data = source.read(info.filename)
            if info.filename.endswith("deploy/update.sh"):
                data = b"#!/usr/bin/env bash\necho 'updater exploded' >&2\nexit 3\n"
            new_info = zipfile.ZipInfo(info.filename, date_time=(2026, 1, 1, 0, 0, 0))
            new_info.create_system = 3
            new_info.external_attr = 0o644 << 16
            zf.writestr(new_info, data)
    release_server.publish("9.9.9", zip_bytes=out.getvalue())
    result = _run_script(tmp_path, release_server, fake_root=True)
    assert result.proc.returncode != 0
    assert "updater exploded" in result.output
    assert "not confirmed" in result.output
    assert (result.app_dir / "VERSION").read_text().strip() == "9.9.8"


def test_terminal_update_help_lists_the_commands():
    proc = subprocess.run(["bash", str(SCRIPT), "--help"], capture_output=True, text=True, timeout=15)
    assert proc.returncode == 0
    assert "sudo aurora-update" in proc.stdout
    assert "--dry-run" in proc.stdout
    assert "--check" in proc.stdout
