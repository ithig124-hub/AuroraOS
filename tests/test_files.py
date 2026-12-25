from __future__ import annotations

import sys
from pathlib import Path

import pytest

from conftest import upload, wait_job

from aurora_api.config import load_settings
from aurora_services import files, paths, storage


@pytest.fixture(autouse=True)
def fake_kernel_mount_table(monkeypatch):
    """Tests simulate mounted drives with temporary folders, not real mounts.

    The write guard checks /proc/self/mountinfo on a real Linux host; tests
    stand in for that check so the fake mount points behave like real mounts.
    """
    monkeypatch.setattr(storage, "verify_mounted", lambda settings, path: (True, ""))


def test_upload_list_preview_and_download(admin):
    response = upload(admin, "hello.txt", b"hello aurora\nsecond line\n")
    assert response.status_code == 200
    payload = response.json()
    assert payload["name"] == "hello.txt"
    assert payload["size"] == 25

    listing = admin.get("/api/v1/files/list?root_id=library").json()
    names = {entry["name"] for entry in listing["entries"]}
    assert "hello.txt" in names
    entry = next(item for item in listing["entries"] if item["name"] == "hello.txt")
    assert entry["kind"] == "text"
    assert entry["size"] == 25

    preview = admin.get("/api/v1/files/preview?root_id=library&path=hello.txt").json()
    assert preview["text"].startswith("hello aurora")
    assert preview["truncated"] is False

    download = admin.get("/api/v1/files/download?root_id=library&path=hello.txt")
    assert download.status_code == 200
    assert download.content == b"hello aurora\nsecond line\n"


def test_folders_rename_and_transfer_job(admin):
    assert admin.post(
        "/api/v1/files/mkdir",
        json={"root_id": "library", "path": "", "name": "Docs"},
    ).status_code == 200
    upload(admin, "notes.txt", b"notes")
    assert admin.post(
        "/api/v1/files/rename",
        json={"root_id": "library", "path": "notes.txt", "new_name": "notes.md"},
    ).status_code == 200

    copy = admin.post(
        "/api/v1/files/transfer",
        json={"op": "copy", "root_id": "library", "source": "notes.md", "dest_root_id": "library", "destination": "Docs"},
    )
    assert copy.status_code == 200
    job = wait_job(admin, copy.json()["job_id"])
    assert job["state"] == "succeeded"

    docs = admin.get("/api/v1/files/list?root_id=library&path=Docs").json()
    assert [entry["name"] for entry in docs["entries"]] == ["notes.md"]
    # Copy leaves the source in place.
    root = admin.get("/api/v1/files/list?root_id=library").json()
    assert "notes.md" in {entry["name"] for entry in root["entries"]}

    assert admin.post(
        "/api/v1/files/mkdir",
        json={"root_id": "library", "path": "", "name": "Archive"},
    ).status_code == 200
    move = admin.post(
        "/api/v1/files/transfer",
        json={"op": "move", "root_id": "library", "source": "notes.md", "dest_root_id": "library", "destination": "Archive"},
    )
    assert move.status_code == 200
    assert wait_job(admin, move.json()["job_id"])["state"] == "succeeded"
    root_after = admin.get("/api/v1/files/list?root_id=library").json()
    assert "notes.md" not in {entry["name"] for entry in root_after["entries"]}
    archive = admin.get("/api/v1/files/list?root_id=library&path=Archive").json()
    assert "notes.md" in {entry["name"] for entry in archive["entries"]}


def test_trash_restore_and_permanent_delete(admin):
    upload(admin, "trash-me.txt", b"bye")
    deleted = admin.post(
        "/api/v1/files/delete",
        json={"root_id": "library", "paths": ["trash-me.txt"]},
    )
    assert deleted.status_code == 200

    trash = admin.get("/api/v1/files/trash?root_id=library").json()["items"]
    item = next(entry for entry in trash if entry["name"] == "trash-me.txt")
    assert item["original"] == "trash-me.txt"

    restored = admin.post(
        "/api/v1/files/trash/restore",
        json={"root_id": "library", "ids": [item["id"]]},
    )
    assert restored.status_code == 200

    listing = admin.get("/api/v1/files/list?root_id=library").json()
    assert "trash-me.txt" in {entry["name"] for entry in listing["entries"]}

    permanent = admin.post(
        "/api/v1/files/delete",
        json={"root_id": "library", "paths": ["trash-me.txt"], "permanent": True},
    )
    assert permanent.status_code == 200
    assert "trash-me.txt" not in {
        entry["name"] for entry in admin.get("/api/v1/files/list?root_id=library").json()["entries"]
    }


def test_upload_filename_is_sanitised(admin):
    response = admin.post(
        "/api/v1/files/upload",
        data={"root_id": "library", "path": ""},
        files={"file": ("../../escape.txt", b"safe", "text/plain")},
    )
    assert response.status_code == 200
    assert response.json()["name"] == "escape.txt"
    settings = load_settings()
    assert not (settings.data_dir / "escape.txt").exists()
    assert (settings.library_root / "escape.txt").exists()


@pytest.mark.parametrize("bad", ["../", "..\\", "/etc", "%2e%2e/", "a/../../b"])
def test_traversal_is_rejected(admin, bad):
    response = admin.get("/api/v1/files/list", params={"root_id": "library", "path": bad})
    assert response.status_code in {400, 404}
    assert response.json()["error"]["code"] in {"invalid_path", "not_found"}

    preview = admin.get(
        "/api/v1/files/preview",
        params={"root_id": "library", "path": "../../aurora.db"},
    )
    assert preview.status_code == 400


def test_unknown_root_is_rejected(admin):
    response = admin.get("/api/v1/files/list", params={"root_id": "vol:/etc", "path": ""})
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "unknown_root"


def fake_mount(settings, monkeypatch, *, read_only: bool = False):
    """A volume mounted where Aurora mounts drives: under its own mount root.

    The data directory is added to the system-path list on purpose. On the Pi
    it already is there (/var/lib/aurora), and adding it here makes the test
    prove the carve-out on any POSIX machine instead of only on the device —
    without it, this test would pass on CI even with the bug present.
    """
    monkeypatch.setattr(paths, "SYSTEM_PREFIXES", (*paths.SYSTEM_PREFIXES, str(settings.data_dir)))
    mount = settings.mount_root / "usb1"
    mount.mkdir(parents=True, exist_ok=True)
    (mount / "notes.txt").write_text("hello from the drive", encoding="utf-8")
    volume = storage.Volume(
        stable_id="disk:TEST-0001",
        name="sdb1",
        device="/dev/sdb1",
        label="USB",
        fstype="ext4",
        mountpoint=str(mount),
        state="read-only" if read_only else "mounted",
        read_only=read_only,
        removable=True,
        approved=True,
    )
    monkeypatch.setattr(storage, "discover", lambda *args, **kwargs: [volume])
    return mount


def test_mounted_drive_is_available_in_the_vault(admin, monkeypatch):
    """A drive Aurora mounted must be browsable and writable from the Vault.

    The mount root sits inside the data directory, which is on the list of
    system paths the Vault refuses, so without an explicit carve-out every
    mounted drive disappeared from the roots list and every path into it was
    rejected — the drive was mounted, visible in Storage, and unusable here.
    """
    fake_mount(load_settings(), monkeypatch)

    roots = admin.get("/api/v1/files/roots").json()["items"]
    assert "vol:disk:TEST-0001" in {root["id"] for root in roots}

    listing = admin.get(
        "/api/v1/files/list", params={"root_id": "vol:disk:TEST-0001", "path": ""}
    )
    assert listing.status_code == 200
    assert "notes.txt" in {entry["name"] for entry in listing.json()["entries"]}

    written = upload(admin, "from-aurora.txt", b"written over the Vault\n", root_id="vol:disk:TEST-0001")
    assert written.status_code == 200, written.text
    assert (load_settings().mount_root / "usb1" / "from-aurora.txt").read_text(encoding="utf-8") == (
        "written over the Vault\n"
    )

    made = admin.post(
        "/api/v1/files/mkdir", json={"root_id": "vol:disk:TEST-0001", "path": "", "name": "cameras"}
    )
    assert made.status_code == 200, made.text


def test_chilldrive_is_used_automatically(admin, monkeypatch):
    """A USB drive named CHILLDRIVE is the Vault and the Library on plug-in."""
    settings = load_settings()
    other_mount = settings.mount_root / "STUDIO"
    chill_mount = settings.mount_root / "CHILLDRIVE"
    other_mount.mkdir(parents=True, exist_ok=True)
    chill_mount.mkdir(parents=True, exist_ok=True)
    (chill_mount / "from-chill.txt").write_text("on chilldrive", encoding="utf-8")
    other = storage.Volume(
        stable_id="disk:TEST-0003", name="sdc1", device="/dev/sdc1", label="STUDIO",
        fstype="ext4", mountpoint=str(other_mount), state="mounted", removable=True, approved=True,
    )
    chill = storage.Volume(
        stable_id="disk:TEST-0004", name="sdd1", device="/dev/sdd1", label="CHILLDRIVE",
        fstype="vfat", mountpoint=str(chill_mount), state="mounted", removable=True, approved=True,
    )
    monkeypatch.setattr(storage, "discover", lambda *args, **kwargs: [other, chill])

    roots = admin.get("/api/v1/files/roots").json()
    assert roots["preferred"] == "vol:disk:TEST-0004"
    assert [item["id"] for item in roots["items"]] == ["vol:disk:TEST-0004", "vol:disk:TEST-0003"]
    assert roots["items"][0]["name"] == "CHILLDRIVE"

    # The old library location switches into CHILLDRIVE before it reads or writes.
    listing = admin.get("/api/v1/files/list", params={"root_id": "library", "path": ""}).json()
    assert listing["root"]["id"] == "vol:disk:TEST-0004"
    assert "from-chill.txt" in {entry["name"] for entry in listing["entries"]}

    written = upload(admin, "auto.txt", b"auto\n", root_id="library")
    assert written.status_code == 200, written.text
    assert (chill_mount / "auto.txt").read_bytes() == b"auto\n"
    assert not (other_mount / "auto.txt").exists()
    assert not (settings.library_root / "auto.txt").exists()


def test_drive_names_setting_chooses_the_preferred_drive(admin, monkeypatch):
    settings = load_settings()
    studio_mount = settings.mount_root / "STUDIO"
    chill_mount = settings.mount_root / "CHILLDRIVE"
    studio_mount.mkdir(parents=True, exist_ok=True)
    chill_mount.mkdir(parents=True, exist_ok=True)
    studio = storage.Volume(
        stable_id="disk:TEST-0005", name="sdc1", device="/dev/sdc1", label="STUDIO",
        fstype="ext4", mountpoint=str(studio_mount), state="mounted", removable=True, approved=True,
    )
    chill = storage.Volume(
        stable_id="disk:TEST-0006", name="sdd1", device="/dev/sdd1", label="CHILLDRIVE",
        fstype="vfat", mountpoint=str(chill_mount), state="mounted", removable=True, approved=True,
    )
    monkeypatch.setattr(storage, "discover", lambda *args, **kwargs: [chill, studio])

    saved = admin.patch("/api/v1/settings", json={"values": {"storage.preferred_drives": ["STUDIO", "CHILLDRIVE"]}})
    assert saved.status_code == 200, saved.text
    roots = admin.get("/api/v1/files/roots").json()
    assert roots["preferred"] == "vol:disk:TEST-0005"
    assert [item["name"] for item in roots["items"]] == ["STUDIO", "CHILLDRIVE"]

    upload(admin, "to-studio.txt", b"studio", root_id="library")
    assert (studio_mount / "to-studio.txt").read_bytes() == b"studio"
    assert not (chill_mount / "to-studio.txt").exists()

    # An empty list falls back to the first drive discovery reports.
    cleared = admin.patch("/api/v1/settings", json={"values": {"storage.preferred_drives": []}})
    assert cleared.status_code == 200
    roots = admin.get("/api/v1/files/roots").json()
    assert roots["preferred"] == "vol:disk:TEST-0006"


def test_read_only_drive_is_listed_but_refuses_writes(admin, monkeypatch):
    fake_mount(load_settings(), monkeypatch, read_only=True)

    roots = admin.get("/api/v1/files/roots").json()["items"]
    root = next(item for item in roots if item["id"] == "vol:disk:TEST-0001")
    assert root["read_only"] is True

    refused = upload(admin, "nope.txt", b"x", root_id="vol:disk:TEST-0001")
    assert refused.status_code == 403
    assert refused.json()["error"]["code"] == "read_only"


@pytest.mark.skipif(sys.platform == "win32", reason="the system-path rule only applies on POSIX")
def test_data_directory_stays_out_of_the_vault(admin, monkeypatch):
    """The carve-out is the mount root only, not the data directory around it."""
    settings = load_settings()
    monkeypatch.setattr(paths, "SYSTEM_PREFIXES", (*paths.SYSTEM_PREFIXES, str(settings.data_dir)))
    inside_data = storage.Volume(
        stable_id="disk:TEST-0002",
        name="sdc1",
        device="/dev/sdc1",
        fstype="ext4",
        mountpoint=str(settings.data_dir),
        state="mounted",
        removable=True,
        approved=True,
    )
    monkeypatch.setattr(storage, "discover", lambda *args, **kwargs: [inside_data])

    roots = admin.get("/api/v1/files/roots").json()["items"]
    assert "vol:disk:TEST-0002" not in {root["id"] for root in roots}
    with pytest.raises(paths.PathError):
        paths.safe_path(settings.data_dir, "aurora.db", exempt=settings.mount_root)


@pytest.mark.skipif(sys.platform == "win32", reason="creating symlinks on Windows needs elevation")
def test_symlink_escape_is_blocked(admin, tmp_path):
    settings = load_settings()
    outside = tmp_path / "outside-secret.txt"
    outside.write_text("secret", encoding="utf-8")
    link = settings.library_root / "escape-link"
    link.symlink_to(outside)
    try:
        listing = admin.get("/api/v1/files/list?root_id=library").json()
        entry = next(item for item in listing["entries"] if item["name"] == "escape-link")
        assert entry["blocked"] is True

        download = admin.get("/api/v1/files/download", params={"root_id": "library", "path": "escape-link"})
        assert download.status_code in {400, 403}
    finally:
        link.unlink(missing_ok=True)


def test_resolve_rejects_absolute_and_nul(admin):
    settings = load_settings()
    for value in ("/etc/passwd", "..\\..\\windows", "a\x00b"):
        with pytest.raises(files.FileError):
            files.resolve(settings, "library", value, must_exist=True)


def test_search_finds_a_name_below_the_folder_on_screen(admin):
    admin.post("/api/v1/files/mkdir", json={"root_id": "library", "path": "", "name": "Reports"})
    admin.post("/api/v1/files/mkdir", json={"root_id": "library", "path": "Reports", "name": "2026"})
    upload(admin, "quarterly-budget.txt", b"numbers\n", path="Reports/2026")
    upload(admin, "holiday.txt", b"sun\n")

    # The listing endpoint filters only the folder it is given…
    listing = admin.get("/api/v1/files/list", params={"root_id": "library", "q": "quarterly"}).json()
    assert listing["entries"] == []

    # …while the search walks everything below it.
    found = admin.get("/api/v1/files/search", params={"root_id": "library", "q": "quarter"}).json()
    assert found["count"] == 1
    entry = found["entries"][0]
    assert entry["name"] == "quarterly-budget.txt"
    assert entry["path"] == "Reports/2026/quarterly-budget.txt"
    assert entry["folder"] == "Reports/2026"
    assert found["truncated"] is False

    # A partial result has to admit that it is partial.
    capped = admin.get(
        "/api/v1/files/search", params={"root_id": "library", "q": "txt", "limit": 1}
    ).json()
    assert capped["count"] == 1 and capped["truncated"] is True


def test_search_refuses_a_short_query_and_never_enters_the_trash(admin):
    upload(admin, "keep-me.txt", b"x")

    short = admin.get("/api/v1/files/search", params={"root_id": "library", "q": "x"})
    assert short.status_code == 400
    assert short.json()["error"]["code"] == "query_too_short"

    deleted = admin.post("/api/v1/files/delete", json={"root_id": "library", "paths": ["keep-me.txt"]})
    assert deleted.status_code == 200, deleted.text
    trashed = admin.get("/api/v1/files/search", params={"root_id": "library", "q": "keep-me"}).json()
    assert trashed["count"] == 0, "deleted files must not be findable in the library"


def test_content_search_reads_inside_text_files(admin):
    upload(admin, "notes.txt", b"# Plan\n\nThe server lives in the attic.\n")
    upload(admin, "other.md", b"nothing interesting here\n")
    admin.post("/api/v1/files/mkdir", json={"root_id": "library", "path": "", "name": "Deep"})
    upload(admin, "nested.txt", b"the ATTIC is cold\n", path="Deep")
    # Same extension, but binary: it must be skipped rather than shown as text.
    upload(admin, "blob.txt", b"\x00\x01attic\x02")

    result = admin.get(
        "/api/v1/files/content-search", params={"root_id": "library", "q": "attic"}
    ).json()
    assert result["count"] == 2
    assert {entry["path"] for entry in result["entries"]} == {"notes.txt", "Deep/nested.txt"}
    assert result["skipped_binary"] >= 1
    assert result["truncated"] is False

    notes = next(entry for entry in result["entries"] if entry["path"] == "notes.txt")
    assert notes["matches"][0]["line"] == 3
    assert "attic" in notes["matches"][0]["text"].lower()
    assert notes["folder"] == ""
    nested = next(entry for entry in result["entries"] if entry["path"] == "Deep/nested.txt")
    assert nested["folder"] == "Deep"

    # A stray keystroke must not start a walk over the volume.
    short = admin.get("/api/v1/files/content-search", params={"root_id": "library", "q": "a"})
    assert short.status_code == 400
    assert short.json()["error"]["code"] == "query_too_short"

    # Names alone do not match: the phrase has to be in the file.
    assert admin.get(
        "/api/v1/files/content-search", params={"root_id": "library", "q": "basement"}
    ).json()["count"] == 0


def test_duplicates_are_proven_by_full_hash_and_trash_safe(admin):
    payload = b"x" * 4096
    upload(admin, "one.txt", payload)
    upload(admin, "two.txt", payload)
    # Same size, same first 64 kB, one different byte at the end: a look-alike,
    # not a duplicate. Only the full hash can tell them apart.
    upload(admin, "three.txt", b"x" * 4095 + b"y")
    upload(admin, "tiny.txt", b"x")

    report = admin.get(
        "/api/v1/files/duplicates", params={"root_id": "library", "min_bytes": 1024}
    ).json()
    assert report["count"] == 1
    group = report["groups"][0]
    assert {item["path"] for item in group["files"]} == {"one.txt", "two.txt"}
    assert group["size"] == 4096
    assert group["wasted"] == 4096
    assert report["potential_waste"] == 4096
    assert report["truncated"] is False

    # Removing one copy is a normal delete, so it stays recoverable.
    removed = admin.post(
        "/api/v1/files/delete", json={"root_id": "library", "paths": ["two.txt"]}
    ).json()
    assert removed["deleted"] == ["two.txt"]
    after = admin.get(
        "/api/v1/files/duplicates", params={"root_id": "library", "min_bytes": 1024}
    ).json()
    assert after["count"] == 0
    trash = admin.get("/api/v1/files/trash?root_id=library").json()["items"]
    assert any(item["name"] == "two.txt" for item in trash)


def test_inventory_names_the_biggest_files_and_the_heaviest_folder(admin):
    upload(admin, "small.txt", b"a")
    upload(admin, "large.bin", b"x" * 4096)
    admin.post("/api/v1/files/mkdir", json={"root_id": "library", "path": "", "name": "Media"})
    upload(admin, "clip.bin", b"y" * 2048, path="Media")

    audit = admin.get("/api/v1/files/inventory", params={"root_id": "library"}).json()
    assert audit["bytes"] >= 4096 + 2048 + 1
    assert audit["truncated"] is False
    assert audit["largest"][0]["path"] == "large.bin"
    folders = {row["name"]: row for row in audit["folders"]}
    assert folders["Media"]["files"] == 1
    assert folders["Media"]["bytes"] == 2048
    # Files that sit directly in the audited folder are reported as '.'.
    assert folders["."]["bytes"] >= 4096 + 1


def test_a_system_mounted_usb_drive_is_the_default_vault(admin, monkeypatch, tmp_path):
    """A USB drive mounted under /media or /run/media is the Vault, read/write."""
    point = tmp_path / "USB"
    point.mkdir()
    (point / "photo.txt").write_text("from the drive", encoding="utf-8")
    volume = storage.Volume(
        stable_id="fs:USB-DEFAULT", name="sdb1", device="/dev/sdb1", label="USB", fstype="exfat",
        size=1, mountpoint=str(point), state="mounted-external", removable=True, approved=True,
    )
    monkeypatch.setattr(storage, "discover", lambda *args, **kwargs: [volume])
    monkeypatch.setattr(storage, "mounted_outside", lambda path: str(path).startswith(str(point)))
    monkeypatch.setattr(
        storage, "probe_access",
        lambda vol, cache=True: {"checked": True, "read": True, "write": True, "reason": ""},
    )

    data = admin.get("/api/v1/files/roots").json()
    assert data["preferred"] == "vol:fs:USB-DEFAULT"
    assert data["items"][0]["id"] == "vol:fs:USB-DEFAULT"

    listing = admin.get("/api/v1/files/list", params={"root_id": "vol:fs:USB-DEFAULT", "path": ""})
    assert listing.status_code == 200
    assert "photo.txt" in {entry["name"] for entry in listing.json()["entries"]}

    written = upload(admin, "new.txt", b"written to the usb drive\n", root_id="vol:fs:USB-DEFAULT")
    assert written.status_code == 200, written.text
    assert (point / "new.txt").read_text(encoding="utf-8") == "written to the usb drive\n"


@pytest.mark.skipif(sys.platform == "win32", reason="the system-path rule only applies on POSIX")
def test_library_nested_under_a_system_prefix_is_still_usable(admin, monkeypatch):
    """On the Pi the library lives under /var/lib/aurora, which is on the system list."""
    settings = load_settings()
    monkeypatch.setattr(paths, "SYSTEM_PREFIXES", (*paths.SYSTEM_PREFIXES, str(settings.data_dir)))
    assert upload(admin, "inside-library.txt", b"ok\n").status_code == 200
    listing = admin.get("/api/v1/files/list", params={"root_id": "library", "path": ""})
    assert listing.status_code == 200
    assert "inside-library.txt" in {entry["name"] for entry in listing.json()["entries"]}


def test_vault_never_uses_the_system_library_while_a_drive_is_connected(admin, monkeypatch, tmp_path):
    """When a USB drive is detected, the Vault is that drive and nothing else."""
    point = tmp_path / "USB-ONLY"
    point.mkdir()
    (point / "on-drive.txt").write_text("drive content", encoding="utf-8")
    volume = storage.Volume(
        stable_id="fs:USB-ONLY", name="sdb1", device="/dev/sdb1", label="USB", fstype="exfat",
        size=1, mountpoint=str(point), state="mounted-external", removable=True, approved=True,
    )
    monkeypatch.setattr(storage, "discover", lambda *args, **kwargs: [volume])
    monkeypatch.setattr(storage, "mounted_outside", lambda path: str(path).startswith(str(point)))
    monkeypatch.setattr(
        storage, "probe_access",
        lambda vol, cache=True: {"checked": True, "read": True, "write": True, "reason": ""},
    )
    library = load_settings().library_root
    library.mkdir(parents=True, exist_ok=True)
    (library / "library-only.txt").write_text("library content", encoding="utf-8")

    data = admin.get("/api/v1/files/roots").json()
    ids = [item["id"] for item in data["items"]]
    assert ids == ["vol:fs:USB-ONLY"]
    assert data["preferred"] == "vol:fs:USB-ONLY"

    # The old library id now resolves to the drive, so no Vault call can fall
    # back to the system disk while the drive is connected.
    listing = admin.get("/api/v1/files/list", params={"root_id": "library", "path": ""})
    assert listing.status_code == 200
    names = {entry["name"] for entry in listing.json()["entries"]}
    assert "on-drive.txt" in names and "library-only.txt" not in names
    written = upload(admin, "via-library-id.txt", b"goes to drive\n", root_id="library")
    assert written.status_code == 200, written.text
    assert (point / "via-library-id.txt").read_text(encoding="utf-8") == "goes to drive\n"
    assert not (library / "via-library-id.txt").exists()

    # With no drive connected, the library is the Vault again.
    monkeypatch.setattr(storage, "discover", lambda *args, **kwargs: [])
    data = admin.get("/api/v1/files/roots").json()
    assert [item["id"] for item in data["items"]] == ["library"]
    assert upload(admin, "back-in-library.txt", b"ok\n").status_code == 200
    assert (library / "back-in-library.txt").exists()


def test_a_desktop_mounted_drive_under_media_stays_in_the_vault_list(admin, monkeypatch):
    """1.0.8: a drive the desktop mounted under /media is listed even when
    Aurora's service user cannot open the desktop user's folder.

    /media/<user> normally belongs to the desktop user and is closed to other
    accounts, so Path.exists() returned False and the drive was silently
    dropped from the Vault and the Library: the Vault showed only the local
    library while the USB stick was plugged in and open in the file browser.
    """
    if sys.platform == "win32":
        pytest.skip("the media root rule only applies on POSIX")
    volume = storage.Volume(
        stable_id="fs:CHILL-MEDIA", name="sdb1", device="/dev/sdb1", label="CHILLDRIVE",
        fstype="exfat", size=1, mountpoint="/media/pi/CHILLDRIVE", state="mounted",
        removable=True, approved=True,
    )
    monkeypatch.setattr(storage, "discover", lambda *a, **k: [volume])
    monkeypatch.setattr(
        storage, "probe_access",
        lambda v, cache=True: {
            "checked": True, "read": False, "write": False,
            "reason": "The computer desktop mounted this drive in a folder Aurora is not allowed to open.",
        },
    )

    data = admin.get("/api/v1/files/roots").json()
    assert data["preferred"] == "vol:fs:CHILL-MEDIA"
    assert [item["id"] for item in data["items"]] == ["vol:fs:CHILL-MEDIA"]
    assert data["items"][0]["path"] == "/media/pi/CHILLDRIVE"
    assert data["items"][0]["access"]["write"] is False


def test_the_drive_connected_to_the_library_is_used_by_the_vault_and_library(admin, monkeypatch):
    """One tap on the new action moves the Vault, the Library and uploads."""
    settings = load_settings()
    studio_mount = settings.mount_root / "STUDIO"
    chill_mount = settings.mount_root / "CHILLDRIVE"
    studio_mount.mkdir(parents=True, exist_ok=True)
    chill_mount.mkdir(parents=True, exist_ok=True)
    (studio_mount / "studio.txt").write_text("studio", encoding="utf-8")
    studio = storage.Volume(
        stable_id="disk:TEST-0101", name="sdc1", device="/dev/sdc1", label="STUDIO",
        fstype="ext4", mountpoint=str(studio_mount), state="mounted", removable=True, approved=True,
    )
    chill = storage.Volume(
        stable_id="disk:TEST-0102", name="sdd1", device="/dev/sdd1", label="CHILLDRIVE",
        fstype="vfat", mountpoint=str(chill_mount), state="mounted", removable=True, approved=True,
    )
    monkeypatch.setattr(storage, "discover", lambda *a, **k: [chill, studio])
    monkeypatch.setattr(storage.platform_info, "probe_mount_support", lambda: (True, ""))
    monkeypatch.setattr(
        storage, "probe_access",
        lambda v, cache=True: {"checked": True, "read": True, "write": True, "reason": ""},
    )

    # CHILLDRIVE is the name in Settings, but the owner picks STUDIO with one tap.
    picked = admin.post("/api/v1/storage/volumes/disk:TEST-0101/library")
    assert picked.status_code == 200, picked.text

    roots = admin.get("/api/v1/files/roots").json()
    assert roots["preferred"] == "vol:disk:TEST-0101"
    assert [item["name"] for item in roots["items"]] == ["STUDIO", "CHILLDRIVE"]

    listing = admin.get("/api/v1/files/list", params={"root_id": "library", "path": ""}).json()
    assert listing["root"]["id"] == "vol:disk:TEST-0101"
    assert "studio.txt" in {entry["name"] for entry in listing["entries"]}

    written = upload(admin, "chosen.txt", b"chosen\n", root_id="library")
    assert written.status_code == 200, written.text
    assert (studio_mount / "chosen.txt").read_bytes() == b"chosen\n"
    assert not (chill_mount / "chosen.txt").exists()
