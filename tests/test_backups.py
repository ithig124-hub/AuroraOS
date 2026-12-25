from __future__ import annotations

from pathlib import Path

from conftest import upload, wait_job

from aurora_api.config import load_settings


def test_backup_verify_preview_restore(admin):
    settings = load_settings()
    upload(admin, "photo.txt", b"a memorable file\n")
    admin.post("/api/v1/files/mkdir", json={"root_id": "library", "path": "", "name": "Album"})
    upload(admin, "song.txt", b"la la\n", path="Album")

    created = admin.post(
        "/api/v1/backups",
        json={"label": "Integration backup", "roots": ["library"], "destination_id": "local"},
    )
    assert created.status_code == 200, created.text
    job = wait_job(admin, created.json()["job_id"], timeout=30)
    assert job["state"] == "succeeded", job

    backups = admin.get("/api/v1/backups").json()["items"]
    assert backups, "backup row missing"
    backup = backups[0]
    assert backup["state"] in {"ready", "complete", "verified"}
    assert backup["file_count"] >= 2
    archive = Path(backup["archive_path"])
    assert archive.exists()
    assert archive.suffixes[-2:] == [".tar", ".gz"]

    verified = admin.post(f"/api/v1/backups/{backup['id']}/verify")
    assert verified.status_code == 200
    result = verified.json()
    assert result["checksum_ok"] is True
    assert result["readable"] is True
    assert result["manifest_present"] is True
    assert result["members"] >= 3

    preview = admin.post(f"/api/v1/backups/{backup['id']}/restore-preview", json={"filter": "photo"})
    assert preview.status_code == 200
    data = preview.json()
    assert data["matched"] == 1
    assert data["files"][0]["path"].endswith("photo.txt")
    assert data["confirm_token"]
    assert data["destination"]

    restored = admin.post(
        f"/api/v1/backups/{backup['id']}/restore",
        json={"confirm_token": data["confirm_token"], "root_id": "library"},
    )
    assert restored.status_code == 200
    restore_job = wait_job(admin, restored.json()["job_id"], timeout=30)
    assert restore_job["state"] == "succeeded", restore_job

    restored_files = [
        path for path in settings.library_root.rglob("photo.txt")
        if "Restores" in path.parts or any("Restores" in part for part in path.parts)
    ]
    assert restored_files, "restored file is missing"
    assert restored_files[0].read_text(encoding="utf-8") == "a memorable file\n"


def test_restore_requires_valid_confirmation(admin):
    upload(admin, "one.txt", b"one")
    created = admin.post(
        "/api/v1/backups",
        json={"label": "Token test", "roots": ["library"], "destination_id": "local"},
    )
    wait_job(admin, created.json()["job_id"], timeout=30)
    backup = admin.get("/api/v1/backups").json()["items"][0]

    bad = admin.post(
        f"/api/v1/backups/{backup['id']}/restore",
        json={"confirm_token": "x" * 20, "root_id": "library"},
    )
    assert bad.status_code in {400, 409}
    assert bad.json()["error"]["code"] in {"invalid_confirmation", "confirmation_expired"}


def test_unknown_backup_destination_is_rejected(admin):
    response = admin.post(
        "/api/v1/backups",
        json={"label": "Bad", "roots": ["library"], "destination_id": "nowhere"},
    )
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "unknown_destination"


def test_backup_verify_rule_notices_a_damaged_archive(admin):
    upload(admin, "rule-target.txt", b"important\n")
    created = admin.post(
        "/api/v1/backups",
        json={"label": "Verify me", "roots": ["library"], "destination_id": "local"},
    )
    wait_job(admin, created.json()["job_id"], timeout=30)
    backup = admin.get("/api/v1/backups").json()["items"][0]
    archive = Path(backup["archive_path"])

    saved = admin.post(
        "/api/v1/automation",
        json={
            "kind": "backup-verify",
            "name": "Nightly verify",
            "interval_min": 1440,
            "enabled": True,
            "config": {},
        },
    )
    assert saved.status_code == 200, saved.text
    rule_id = saved.json()["rule"]["id"]

    healthy = admin.post(f"/api/v1/automation/{rule_id}/run").json()
    assert healthy["outcome"] == "ok", healthy
    assert "checksum ok" in healthy["detail"]

    # Damage the archive: the rule must read it rather than trust its name.
    archive.write_bytes(archive.read_bytes() + b"tampered")
    damaged = admin.post(f"/api/v1/automation/{rule_id}/run").json()
    assert damaged["outcome"] == "error"
    assert "MISMATCH" in damaged["detail"] or "UNREADABLE" in damaged["detail"]

    notifications = admin.get("/api/v1/notifications?limit=10").json()["items"]
    assert any("Nightly verify" in item["title"] for item in notifications)


def test_backup_verify_rule_says_so_when_there_is_nothing_to_check(admin):
    saved = admin.post(
        "/api/v1/automation",
        json={"kind": "backup-verify", "name": "Empty check", "interval_min": 60, "config": {}},
    )
    rule_id = saved.json()["rule"]["id"]
    result = admin.post(f"/api/v1/automation/{rule_id}/run").json()
    assert result["outcome"] == "error"
    assert "no backup" in result["detail"].lower()


def _make_backup(admin, label: str) -> dict:
    created = admin.post(
        "/api/v1/backups",
        json={"label": label, "roots": ["library"], "destination_id": "local"},
    )
    assert created.status_code == 200, created.text
    job = wait_job(admin, created.json()["job_id"], timeout=30)
    assert job["state"] == "succeeded", job
    # Two backups made in the same second share a timestamp, so the label is
    # the only unambiguous handle on the row this test is about.
    items = admin.get("/api/v1/backups").json()["items"]
    return next(item for item in items if item["label"] == label)


def test_archive_contents_can_be_browsed_without_restoring(admin):
    upload(admin, "inside.txt", b"hello inside\n")
    backup = _make_backup(admin, "Browsable")

    contents = admin.get(f"/api/v1/backups/{backup['id']}/contents").json()
    assert contents["manifest"] is True
    assert contents["total"] >= 1
    assert contents["truncated"] is False
    paths = [entry["path"] for entry in contents["entries"]]
    assert any(path.endswith("inside.txt") for path in paths)
    assert contents["folders"]

    filtered = admin.get(
        f"/api/v1/backups/{backup['id']}/contents", params={"q": "inside"}
    ).json()
    assert filtered["matched"] == 1
    assert filtered["entries"][0]["size"] == len(b"hello inside\n")

    # Browsing is read-only: nothing was extracted into the library.
    settings = load_settings()
    assert not (settings.library_root / "Restores").exists()


def test_rehearsal_extracts_a_sample_and_discards_it(admin):
    upload(admin, "rehearsed.txt", b"a real restore would produce this\n")
    admin.post("/api/v1/files/mkdir", json={"root_id": "library", "path": "", "name": "Sub"})
    upload(admin, "second.txt", b"second file\n", path="Sub")
    backup = _make_backup(admin, "Rehearsal")

    report = admin.post(f"/api/v1/backups/{backup['id']}/rehearse").json()
    assert report["ok"] is True, report
    assert report["conforms"] is True
    assert report["checksum_ok"] is True
    assert report["checked"] >= 2
    assert report["total"] >= 2
    assert all(item["ok"] for item in report["files"])
    assert all(item["sha256"] for item in report["files"])

    # The scratch copy is always removed, whatever the outcome.
    settings = load_settings()
    scratch = settings.data_dir / "rehearsal"
    assert not scratch.exists() or not any(path.is_file() for path in scratch.rglob("*"))

    # The result is stored on the row, so the interface can show when it last ran.
    stored = admin.get(f"/api/v1/backups/{backup['id']}").json()
    assert stored["rehearsal_state"] == "ok"
    assert stored["rehearsed_at"]


def test_rehearsal_refuses_a_damaged_archive(admin):
    upload(admin, "fragile.txt", b"still readable?\n")
    backup = _make_backup(admin, "Fragile")
    archive = Path(backup["archive_path"])
    archive.write_bytes(archive.read_bytes() + b"tampered")

    report = admin.post(f"/api/v1/backups/{backup['id']}/rehearse").json()
    assert report["ok"] is False
    assert report["conforms"] is False
    assert report["checksum_ok"] is False
    assert report["checked"] == 0, "a checksum mismatch must not extract anything"

    stored = admin.get(f"/api/v1/backups/{backup['id']}").json()
    assert stored["rehearsal_state"] == "failed"
    notifications = admin.get("/api/v1/notifications?limit=10").json()["items"]
    assert any("rehearsal failed" in item["title"].lower() for item in notifications)


def test_retention_preview_and_cleanup_agree_and_remove_the_row(admin):
    upload(admin, "retained.txt", b"keep me\n")
    old = _make_backup(admin, "Older")
    new = _make_backup(admin, "Newer")
    assert admin.patch("/api/v1/settings", json={"values": {"backups.retention": 1}}).status_code == 200

    preview = admin.get("/api/v1/backups/retention").json()
    local = next(item for item in preview["destinations"] if item["id"] == "local")
    assert local["keep"] == 1
    assert local["count"] == 2
    assert len(local["removable"]) == 1
    assert local["removable"][0]["name"] == Path(old["archive_path"]).name
    assert preview["removable"] == 1

    applied = admin.post("/api/v1/backups/retention").json()
    assert applied["removed"] == 1
    assert not Path(old["archive_path"]).exists()
    assert Path(new["archive_path"]).exists()

    # The row goes with the file: a listing must not offer an archive that is gone.
    remaining = admin.get("/api/v1/backups").json()["items"]
    assert [item["id"] for item in remaining] == [new["id"]]
    assert admin.get(f"/api/v1/backups/{old['id']}").status_code == 404


def test_retention_runs_automatically_after_a_backup(admin):
    upload(admin, "pruned.txt", b"prune me later\n")
    first = _make_backup(admin, "First")
    admin.patch("/api/v1/settings", json={"values": {"backups.retention": 1}})
    second = _make_backup(admin, "Second")

    assert not Path(first["archive_path"]).exists()
    assert Path(second["archive_path"]).exists()
    items = admin.get("/api/v1/backups").json()["items"]
    assert len(items) == 1
    assert items[0]["id"] == second["id"]


def test_deleting_a_backup_removes_the_archive(admin):
    upload(admin, "delete-me.txt", b"x")
    created = admin.post(
        "/api/v1/backups",
        json={"label": "Disposable", "roots": ["library"], "destination_id": "local"},
    )
    wait_job(admin, created.json()["job_id"], timeout=30)
    backup = admin.get("/api/v1/backups").json()["items"][0]
    archive = Path(backup["archive_path"])
    assert archive.exists()

    deleted = admin.delete(f"/api/v1/backups/{backup['id']}")
    assert deleted.status_code == 200
    assert not archive.exists()
    assert admin.get(f"/api/v1/backups/{backup['id']}").status_code == 404
