"""The read-only system self-check: it must be useful and it must not lie."""

from __future__ import annotations

import os

from aurora_api.config import load_settings
from aurora_services import selfcheck


def test_self_check_reports_the_running_pieces_and_the_unavailable_ones(admin):
    payload = admin.get("/api/v1/system/self-check").json()
    checks = {check["id"]: check for check in payload["checks"]}

    assert checks["data"]["state"] == "ok"
    assert checks["library"]["state"] == "ok"
    assert checks["backups-dir"]["state"] == "ok"
    assert checks["database"]["state"] == "ok"
    assert checks["metrics"]["state"] == "ok", "the app starts the collector"
    assert checks["automation"]["state"] == "ok", "the app starts the runner"
    assert checks["push"]["state"] == "off", "nothing is configured in a fresh install"

    # The privileged helper is only claimed on a host that can actually have it.
    if os.name == "posix" and load_settings().is_linux:
        assert checks["helper"]["state"] in {"ok", "error", "off"}
    else:
        assert checks["helper"]["state"] == "unavailable"
        assert "Linux" in checks["helper"]["detail"]

    assert payload["counts"]["error"] == 0
    assert payload["healthy"] is True
    assert payload["checked_at"]


def test_self_check_warns_when_a_migration_has_not_run(admin, monkeypatch, tmp_path):
    settings = load_settings()
    extra = tmp_path / "009_pending.sql"
    extra.write_text("CREATE TABLE pending_probe (id INTEGER PRIMARY KEY);\n", encoding="utf-8")
    monkeypatch.setattr(
        type(settings), "migrations_dir", property(lambda _self: tmp_path), raising=False
    )

    payload = selfcheck.run(settings, metrics=None, automation=None, notifier=None)
    checks = {check["id"]: check for check in payload["checks"]}

    assert checks["database"]["state"] == "warn"
    assert "009_pending.sql" in checks["database"]["detail"]
    assert payload["healthy"] is True, "a pending migration is a warning, not a failure"


def test_self_check_never_writes_into_the_library(admin):
    settings = load_settings()
    before = sorted(path.name for path in settings.library_root.rglob("*"))

    selfcheck.run(settings, metrics=None, automation=None, notifier=None)

    after = sorted(path.name for path in settings.library_root.rglob("*"))
    assert after == before
