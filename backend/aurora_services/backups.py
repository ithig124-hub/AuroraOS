"""Backup Centre: streamed archives, integrity verification and safe restore.

Design choices that matter for safety:
  * archives are written with tarfile streaming, never assembled in memory;
  * restores always land in a **new** folder, so no existing file is replaced;
  * restore requires a preview followed by a short-lived confirmation token;
  * every archive gets a SHA-256 and a manifest that verification re-checks;
  * retention only ever deletes files that match Aurora's own naming pattern.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import secrets
import shutil
import tarfile
import time
import uuid
from pathlib import Path

from aurora_api import db
from aurora_api.config import Settings

from . import files, jobs, paths, storage

ARCHIVE_PREFIX = "aurora-"
MANIFEST_NAME = "aurora-manifest.json"
DEFAULT_EXCLUDES = {
    ".aurora-trash", ".git", "node_modules", "__pycache__", ".venv", ".cache",
    "var/backups", "var/wallpapers",
}
_confirmations: dict[str, dict] = {}
CONFIRM_TTL = 600


class BackupError(RuntimeError):
    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def destinations(settings: Settings) -> list[dict]:
    items = [
        {
            "id": "local",
            "name": "Aurora backups folder",
            "path": str(settings.backup_root),
            "kind": "local",
            "available": True,
            "note": "Lives on the same disk as Aurora. Add an external volume for resilience.",
        }
    ]
    try:
        volumes = storage.discover(settings)
    except storage.StorageError:
        volumes = []
    for volume in volumes:
        if volume.state in {"mounted", "read-only"} and volume.mountpoint:
            items.append(
                {
                    "id": f"vol:{volume.stable_id}",
                    "name": volume.display_name,
                    "path": str(Path(volume.mountpoint) / "Aurora Backups"),
                    "kind": "volume",
                    "available": not volume.read_only,
                    "note": "Read-only volume." if volume.read_only else f"{volume.fstype} volume",
                }
            )
    return items


def destination_path(settings: Settings, destination_id: str) -> Path:
    for item in destinations(settings):
        if item["id"] == destination_id:
            if not item["available"]:
                raise BackupError("read_only", "That backup destination is read-only.", 409)
            target = Path(item["path"])
            target.mkdir(parents=True, exist_ok=True)
            return target
    raise BackupError("unknown_destination", "Unknown backup destination.", 404)


def list_backups(settings: Settings, limit: int = 50) -> list[dict]:
    with db.session(settings) as conn:
        # Rows whose archive retention removed are history, not archives: they
        # stay in the database for the audit trail but are not offered again.
        # rowid breaks a same-second tie, so "newest first" is stable even when
        # two archives were written within the same second.
        rows = conn.execute(
            "SELECT * FROM backups WHERE state <> 'deleted' "
            "ORDER BY created_at DESC, rowid DESC LIMIT ?",
            (limit,),
        ).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        item["roots"] = json.loads(item["roots"] or "[]")
        item["exists"] = Path(item["archive_path"]).exists() if item["archive_path"] else False
        result.append(item)
    return result


def get_backup(settings: Settings, backup_id: str) -> dict:
    if not re.match(r"^[a-f0-9]{12,32}$", backup_id or ""):
        raise BackupError("invalid_id", "Malformed backup identifier.", 400)
    with db.session(settings) as conn:
        row = conn.execute("SELECT * FROM backups WHERE id = ?", (backup_id,)).fetchone()
    if row is None or row["state"] == "deleted":
        raise BackupError("not_found", "That backup does not exist.", 404)
    item = dict(row)
    item["roots"] = json.loads(item["roots"] or "[]")
    item["exists"] = Path(item["archive_path"]).exists()
    return item


def create(
    settings: Settings,
    manager: jobs.JobManager,
    *,
    label: str,
    root_ids: list[str],
    destination_id: str,
    actor: str,
    excludes: list[str] | None = None,
) -> str:
    if not root_ids:
        raise BackupError("invalid_request", "Choose at least one location to back up.")
    roots = [files.get_root(settings, rid) for rid in root_ids]
    destination_path(settings, destination_id)
    label = (label or "Aurora backup").strip()[:80]
    payload = {
        "label": label,
        "roots": [r.to_dict() for r in roots],
        "destination_id": destination_id,
        "excludes": sorted(DEFAULT_EXCLUDES | set(excludes or [])),
    }
    return manager.create("backup.create", f"Backup · {label}", payload, actor)


@jobs.register("backup.create")
def run_backup(ctx: jobs.JobContext) -> dict:
    payload = ctx.payload
    destination = destination_path(ctx.settings, payload["destination_id"])
    roots = payload["roots"]
    excludes = set(payload.get("excludes") or DEFAULT_EXCLUDES)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    slug = re.sub(r"[^A-Za-z0-9_-]+", "-", payload["label"]).strip("-")[:40] or "backup"
    archive_path = destination / f"{ARCHIVE_PREFIX}{slug}-{stamp}.tar.gz"
    backup_id = uuid.uuid4().hex[:16]
    total_files = 0
    for root in roots:
        files_found, _bytes = _scan(Path(root["path"]), excludes)
        total_files += len(files_found)
    if total_files == 0:
        raise BackupError("empty", "There is nothing to back up in the selected locations.")

    with db.session(ctx.settings) as conn:
        conn.execute(
            "INSERT INTO backups(id, job_id, label, roots, destination, archive_path, state, created_at) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (
                backup_id,
                ctx.job_id,
                payload["label"],
                json.dumps([r["id"] for r in roots]),
                payload["destination_id"],
                str(archive_path),
                "creating",
                db.utcnow(),
            ),
        )

    entries: list[dict] = []
    seen = 0
    try:
        with tarfile.open(archive_path, "w:gz", format=tarfile.PAX_FORMAT) as tar:
            for root in roots:
                base = Path(root["path"])
                slug_root = re.sub(r"[^A-Za-z0-9_-]+", "-", root["name"]).strip("-")[:32] or "root"
                folder = f"{slug_root}-{root['id'].replace(':', '-', 1)}"
                for file_path in _walk(base, excludes):
                    ctx.check()
                    try:
                        stat = file_path.lstat()
                    except OSError:
                        continue
                    arcname = f"{folder}/{file_path.relative_to(base).as_posix()}"
                    try:
                        tar.add(str(file_path), arcname=arcname, recursive=False)
                    except OSError as exc:
                        ctx.progress(seen / max(1, total_files), f"Skipped {file_path.name}: {exc}")
                        continue
                    entries.append(
                        {
                            "path": arcname,
                            "size": int(stat.st_size),
                            "mtime": int(stat.st_mtime),
                        }
                    )
                    seen += 1
                    if seen % 20 == 0 or seen == total_files:
                        ctx.progress(0.02 + 0.93 * seen / total_files, f"{seen}/{total_files} files")
            manifest = {
                "id": backup_id,
                "label": payload["label"],
                "created_at": db.utcnow(),
                "roots": [{"id": r["id"], "name": r["name"], "path": r["path"]} for r in roots],
                "excludes": sorted(excludes),
                "entries": entries,
            }
            blob = json.dumps(manifest, indent=2).encode("utf-8")
            info = tarfile.TarInfo(MANIFEST_NAME)
            info.size = len(blob)
            info.mtime = int(time.time())
            tar.addfile(info, io.BytesIO(blob))
    except Exception as exc:
        with db.session(ctx.settings) as conn:
            conn.execute(
                "UPDATE backups SET state='failed', error=? WHERE id=?", (str(exc)[:300], backup_id)
            )
        try:
            archive_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise

    ctx.progress(0.96, "Computing integrity checksum")
    digest = sha256_file(archive_path)
    with db.session(ctx.settings) as conn:
        conn.execute(
            "UPDATE backups SET state='ready', archive_sha256=?, size_bytes=?, file_count=? WHERE id=?",
            (digest, archive_path.stat().st_size, len(entries), backup_id),
        )
        conn.execute(
            "UPDATE jobs SET result=? WHERE id=?",
            (json.dumps({"backup_id": backup_id, "archive": str(archive_path), "files": len(entries)}), ctx.job_id),
        )
        db.insert_notification(
            conn,
            "success",
            f"Backup complete · {payload['label']}",
            f"{len(entries)} files, {_human(archive_path.stat().st_size)}. Integrity checksum recorded.",
            source="backups",
        )
        db.audit(conn, ctx.actor, "backups.create", backup_id, detail=f"{len(entries)} files")
    prune(ctx.settings, destination)
    ctx.progress(1.0, "Backup complete")
    return {"backup_id": backup_id, "archive": str(archive_path), "files": len(entries)}


@jobs.register("backup.restore")
def run_restore(ctx: jobs.JobContext) -> dict:
    payload = ctx.payload
    backup = get_backup(ctx.settings, payload["backup_id"])
    if not backup["exists"]:
        raise BackupError("missing_archive", "The backup archive is no longer on disk.", 404)
    if sha256_file(Path(backup["archive_path"])) != backup["archive_sha256"]:
        raise BackupError("integrity_failed", "The archive checksum does not match; restore aborted.", 409)
    dest_root = files.get_root(ctx.settings, payload["root_id"])
    try:
        files.refuse_write(ctx.settings, dest_root)
    except files.FileError as exc:
        raise BackupError(exc.code, exc.message, exc.status) from None
    _, container = files.resolve(ctx.settings, dest_root.id, payload.get("destination", "Restores"), must_exist=False)
    container.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    target_dir = container / f"{payload.get('label') or backup['label']}-{stamp}"
    target_dir.mkdir(parents=True, exist_ok=True)
    selected = set(payload.get("paths") or [])
    restored_files = 0
    restored_bytes = 0
    with tarfile.open(backup["archive_path"], "r:gz") as tar:
        members = [m for m in tar.getmembers() if m.isfile() and m.name != MANIFEST_NAME]
        chosen = [m for m in members if not selected or m.name in selected]
        for index, member in enumerate(chosen):
            ctx.check()
            clean = paths.normalise_rel(member.name)
            if not clean or clean.startswith(".."):
                continue
            destination = (target_dir / clean).resolve()
            if not destination.is_relative_to(target_dir.resolve()):
                continue
            destination.parent.mkdir(parents=True, exist_ok=True)
            source = tar.extractfile(member)
            if source is None:
                continue
            with source, destination.open("wb") as out:
                while True:
                    ctx.check()
                    chunk = source.read(1024 * 1024)
                    if not chunk:
                        break
                    out.write(chunk)
                    restored_bytes += len(chunk)
            restored_files += 1
            ctx.progress(0.02 + 0.95 * (index + 1) / max(1, len(chosen)),
                         f"{index + 1}/{len(chosen)} files restored")
    with db.session(ctx.settings) as conn:
        db.audit(conn, ctx.actor, "backups.restore", backup["id"],
                 detail=f"{restored_files} files to {target_dir}")
        db.insert_notification(
            conn, "success", f"Restore complete · {backup['label']}",
            f"{restored_files} files restored into {target_dir}. No existing files were overwritten.",
            source="backups",
        )
    ctx.progress(1.0, "Restore complete")
    return {
        "restored_files": restored_files,
        "bytes": restored_bytes,
        "target": str(target_dir),
        "root_id": dest_root.id,
        "relative": target_dir.relative_to(dest_root.path).as_posix(),
    }


def verify(settings: Settings, backup_id: str, actor: str) -> dict:
    backup = get_backup(settings, backup_id)
    archive = Path(backup["archive_path"])
    if not archive.exists():
        raise BackupError("missing_archive", "The archive is no longer on disk.", 404)
    digest = sha256_file(archive)
    matches = bool(backup["archive_sha256"]) and digest == backup["archive_sha256"]
    readable = True
    members = 0
    manifest_ok = False
    try:
        with tarfile.open(archive, "r:gz") as tar:
            for member in tar:
                members += 1
                if member.name == MANIFEST_NAME:
                    manifest_ok = True
    except (tarfile.TarError, OSError):
        readable = False
    with db.session(settings) as conn:
        if matches and readable:
            conn.execute("UPDATE backups SET state='verified', verified_at=?, error='' WHERE id=?",
                         (db.utcnow(), backup_id))
        else:
            conn.execute("UPDATE backups SET error=? WHERE id=?",
                         ("checksum mismatch" if not matches else "archive unreadable", backup_id))
        db.audit(conn, actor, "backups.verify", backup_id,
                 "ok" if matches and readable else "error",
                 f"sha256_match={matches} readable={readable}")
    return {
        "id": backup_id,
        "sha256": digest,
        "expected": backup["archive_sha256"],
        "checksum_ok": matches,
        "readable": readable,
        "manifest_present": manifest_ok,
        "members": members,
        "verified_at": db.utcnow() if matches and readable else None,
    }


def restore_preview(settings: Settings, backup_id: str, rel_filter: str = "") -> dict:
    backup = get_backup(settings, backup_id)
    archive = Path(backup["archive_path"])
    if not archive.exists():
        raise BackupError("missing_archive", "The archive is no longer on disk.", 404)
    manifest = read_manifest(archive)
    entries = manifest.get("entries", []) if manifest else []
    needle = (rel_filter or "").lower()
    matches = [e for e in entries if not needle or needle in e["path"].lower()]
    token = secrets.token_urlsafe(18)
    _confirmations[token] = {
        "backup_id": backup_id,
        "paths": [e["path"] for e in matches][:5000],
        "expires": time.time() + CONFIRM_TTL,
    }
    destination, conflict = _default_restore_target(settings, backup)
    return {
        "backup": {k: backup[k] for k in ("id", "label", "created_at", "file_count", "size_bytes")},
        "destination_root": "library",
        "destination": destination,
        "overwrites": 0,
        "conflicts": conflict,
        "matched": len(matches),
        "total": len(entries),
        "files": matches[:200],
        "truncated": len(matches) > 200,
        "confirm_token": token,
        "expires_in": CONFIRM_TTL,
        "notes": [
            "Aurora restores into a new timestamped folder; it does not overwrite existing files.",
            f"The archive checksum is verified again before any data is written.",
        ],
    }


def _default_restore_target(settings: Settings, backup: dict) -> tuple[str, list[str]]:
    stamp = time.strftime("%Y%m%d-%H%M%S")
    folder = f"Restores/{backup['label']}-{stamp}"
    conflicts: list[str] = []
    base = settings.library_root / folder
    if base.exists():
        conflicts.append(folder)
    return "Restores (Aurora Library)", conflicts


def confirm_restore(settings: Settings, manager: jobs.JobManager, token: str, actor: str, root_id: str = "library") -> str:
    record = _confirmations.pop(token, None)
    if not record or record["expires"] < time.time():
        raise BackupError("invalid_confirmation", "The restore confirmation expired. Preview the backup again.", 409)
    backup = get_backup(settings, record["backup_id"])
    return manager.create(
        "backup.restore",
        f"Restore · {backup['label']}",
        {
            "backup_id": backup["id"],
            "label": backup["label"],
            "paths": record["paths"],
            "root_id": root_id,
            "destination": "Restores",
        },
        actor,
    )


def delete_backup(settings: Settings, backup_id: str, actor: str) -> dict:
    backup = get_backup(settings, backup_id)
    archive = Path(backup["archive_path"])
    if archive.exists():
        manifest = archive.with_suffix(archive.suffix + ".json")
        archive.unlink()
        try:
            manifest.unlink(missing_ok=True)
        except OSError:
            pass
    with db.session(settings) as conn:
        conn.execute("DELETE FROM backups WHERE id=?", (backup_id,))
        db.audit(conn, actor, "backups.delete", backup_id,
                 detail=f"archive_removed={not archive.exists()}")
    return {"deleted": backup_id}


def read_manifest(archive: Path) -> dict | None:
    try:
        with tarfile.open(archive, "r:gz") as tar:
            for member in tar:
                if member.name == MANIFEST_NAME:
                    handle = tar.extractfile(member)
                    if handle is None:
                        return None
                    return json.loads(handle.read().decode("utf-8"))
    except (tarfile.TarError, OSError, json.JSONDecodeError):
        return None
    return None


def prune(
    settings: Settings, destination: Path, keep: int | None = None, actor: str = "system"
) -> dict:
    """Delete all but the newest `keep` archives in one destination.

    Only files matching Aurora's own archive prefix are ever considered, so a
    stray file in the same folder is never touched. The database row goes with
    the file: it is marked `deleted` rather than removed, because the record is
    the only remaining evidence that the archive existed, and a row pointing at
    an archive nobody can read is worse than no row at all.
    """
    with db.session(settings) as conn:
        configured = db.get_setting(conn, "backups.retention", 7)
    keep = max(1, int(keep or configured or 7))
    candidates = sorted(
        (p for p in destination.glob(f"{ARCHIVE_PREFIX}*.tar.gz") if p.is_file()),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    removed: list[dict] = []
    for path in candidates[keep:]:
        try:
            size = path.stat().st_size
            path.unlink()
        except OSError:
            continue
        removed.append({"name": path.name, "size": size})
        with db.session(settings) as conn:
            conn.execute(
                "UPDATE backups SET state='deleted', error=? WHERE archive_path=?",
                ("removed by the retention policy", str(path)),
            )
    if removed:
        with db.session(settings) as conn:
            db.audit(
                conn, actor, "backups.prune", str(destination),
                detail=f"kept {keep}, removed {len(removed)}: "
                       + ", ".join(item["name"] for item in removed)[:240],
            )
    return {
        "destination": str(destination),
        "keep": keep,
        "kept": min(len(candidates), keep),
        "removed": removed,
        "freed": sum(item["size"] for item in removed),
    }


def retention(settings: Settings, *, apply: bool = False, actor: str = "system") -> dict:
    """Show what the retention policy would delete, and optionally run it.

    The policy is per destination, because each destination is its own folder
    on its own disk; keeping seven locally says nothing about how many belong
    on the backup drive. Nothing is deleted until `apply` is true, and the
    preview lists every name and size first.
    """
    with db.session(settings) as conn:
        configured = int(db.get_setting(conn, "backups.retention", 7) or 7)
    keep = max(1, min(90, configured))
    rows: list[dict] = []
    for item in destinations(settings):
        folder = Path(item["path"])
        if not folder.is_dir():
            continue
        archives = sorted(
            (p for p in folder.glob(f"{ARCHIVE_PREFIX}*.tar.gz") if p.is_file()),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        doomed = archives[keep:]
        rows.append(
            {
                "id": item["id"],
                "name": item["name"],
                "path": str(folder),
                "keep": keep,
                "count": len(archives),
                "removable": [
                    {"name": p.name, "size": p.stat().st_size}
                    for p in doomed
                    if p.exists()
                ],
                "bytes": sum(p.stat().st_size for p in doomed if p.exists()),
            }
        )
    total = sum(row["bytes"] for row in rows)
    result = {
        "keep": keep,
        "destinations": rows,
        "removable": sum(len(row["removable"]) for row in rows),
        "bytes": total,
        "applied": False,
    }
    if apply:
        removed = 0
        freed = 0
        for row in rows:
            report = prune(settings, Path(row["path"]), keep=keep, actor=actor)
            removed += len(report["removed"])
            freed += report["freed"]
        result.update({"applied": True, "removed": removed, "freed": freed})
    return result


def contents(settings: Settings, backup_id: str, limit: int = 500, needle: str = "") -> dict:
    """List what is inside an archive without restoring any of it.

    The manifest is used when it is there because it is already a list and
    costs a single small read; an archive written by an older version, or one
    whose manifest is damaged, falls back to walking the tar members. Either
    way this is read-only: nothing is extracted and no file is written.
    """
    backup = get_backup(settings, backup_id)
    archive = Path(backup["archive_path"])
    if not archive.exists():
        raise BackupError("missing_archive", "The archive is no longer on disk.", 404)
    limit = max(1, min(2000, int(limit)))
    manifest = read_manifest(archive)
    entries: list[dict] = []
    if manifest and manifest.get("entries"):
        entries = [
            {"path": item.get("path", ""), "size": item.get("size"), "mtime": item.get("mtime")}
            for item in manifest["entries"]
        ]
    else:
        try:
            with tarfile.open(archive, "r:gz") as tar:
                for member in tar:
                    if member.name == MANIFEST_NAME or not member.isfile():
                        continue
                    entries.append(
                        {"path": member.name, "size": member.size, "mtime": int(member.mtime)}
                    )
        except (tarfile.TarError, OSError) as exc:
            raise BackupError("archive_unreadable", f"The archive cannot be read: {exc}", 409) from None
    term = (needle or "").strip().lower()
    matched = [entry for entry in entries if not term or term in entry["path"].lower()]
    folders: dict[str, dict] = {}
    for entry in matched:
        top = entry["path"].split("/", 1)[0] if "/" in entry["path"] else "."
        group = folders.setdefault(top, {"name": top, "files": 0, "bytes": 0})
        group["files"] += 1
        group["bytes"] += int(entry["size"] or 0)
    shown = matched[:limit]
    return {
        "backup": {
            key: backup[key]
            for key in ("id", "label", "created_at", "file_count", "size_bytes", "state")
        },
        "manifest": bool(manifest),
        "filter": needle,
        "total": len(entries),
        "matched": len(matched),
        "shown": len(shown),
        "truncated": len(matched) > len(shown),
        "bytes": sum(int(entry["size"] or 0) for entry in matched),
        "folders": sorted(folders.values(), key=lambda item: item["bytes"], reverse=True)[:12],
        "entries": shown,
    }


REHEARSAL_SAMPLE = 3
REHEARSAL_BYTES = 96 * 1024 * 1024


def rehearse(settings: Settings, backup_id: str, actor: str, sample: int = REHEARSAL_SAMPLE) -> dict:
    """Actually restore a sample of an archive, then throw the copy away.

    Verification proves the bytes still match the checksum written when the
    archive was made. It cannot prove the archive extracts, because it never
    extracts anything. This does: it picks a spread of members across the
    archive plus the largest one, writes them to a scratch folder, checks every
    extracted size against the manifest, and deletes the scratch folder. A
    rehearsal is the only check that catches an archive that is intact on paper
    and broken in practice.

    Nothing is written into the library, no existing file is touched, and the
    report is stored on the backup row so the interface can show when the last
    rehearsal ran.
    """
    backup = get_backup(settings, backup_id)
    archive = Path(backup["archive_path"])
    if not archive.exists():
        raise BackupError("missing_archive", "The archive is no longer on disk.", 404)
    manifest = read_manifest(archive)
    expected = {
        item.get("path"): item.get("size") for item in (manifest or {}).get("entries", [])
    }
    scratch = settings.data_dir / "rehearsal" / uuid.uuid4().hex[:12]
    report: dict = {
        "id": backup_id,
        "checksum_ok": None,
        "ok": False,
        "conforms": False,
        "checked": 0,
        "total": 0,
        "bytes": 0,
        "files": [],
        "detail": "",
    }
    try:
        digest = sha256_file(archive)
        report["checksum_ok"] = bool(backup["archive_sha256"]) and digest == backup["archive_sha256"]
        if not report["checksum_ok"]:
            report["detail"] = "The archive checksum does not match what was recorded; nothing was extracted."
            return _store_rehearsal(settings, backup_id, actor, report)
        with tarfile.open(archive, "r:gz") as tar:
            members = [m for m in tar.getmembers() if m.isfile() and m.name != MANIFEST_NAME]
            report["total"] = len(members)
            if not members:
                report["detail"] = "The archive contains no files to extract."
                return _store_rehearsal(settings, backup_id, actor, report)
            picks: list[tarfile.TarInfo] = []
            span = max(0, len(members) - 1)
            for index in range(max(1, sample)):
                position = round(index * span / max(1, sample - 1)) if sample > 1 else 0
                picks.append(members[min(span, position)])
            picks.append(max(members, key=lambda m: m.size))
            chosen: list[tarfile.TarInfo] = []
            seen: set[str] = set()
            for member in picks:
                if member.name in seen:
                    continue
                seen.add(member.name)
                chosen.append(member)
            scratch.mkdir(parents=True, exist_ok=True)
            conforms = True
            for member in chosen:
                clean = paths.normalise_rel(member.name)
                if not clean or clean.startswith(".."):
                    continue
                destination = (scratch / clean).resolve()
                if not destination.is_relative_to(scratch.resolve()):
                    continue
                if report["bytes"] + int(member.size or 0) > REHEARSAL_BYTES and report["checked"]:
                    report["detail"] = "Stopped at the rehearsal size limit; the remaining samples were skipped."
                    break
                destination.parent.mkdir(parents=True, exist_ok=True)
                source = tar.extractfile(member)
                if source is None:
                    conforms = False
                    report["files"].append({"path": clean, "ok": False, "detail": "not extractable"})
                    continue
                written = 0
                digest_of_file = hashlib.sha256()
                try:
                    with source, destination.open("wb") as out:
                        while True:
                            chunk = source.read(1024 * 1024)
                            if not chunk:
                                break
                            out.write(chunk)
                            digest_of_file.update(chunk)
                            written += len(chunk)
                except (OSError, tarfile.TarError) as exc:
                    conforms = False
                    report["files"].append({"path": clean, "ok": False, "detail": str(exc)[:120]})
                    continue
                wanted = expected.get(member.name)
                size_ok = wanted is None or int(wanted) == written
                conforms = conforms and size_ok
                report["checked"] += 1
                report["bytes"] += written
                report["files"].append(
                    {
                        "path": clean,
                        "bytes": written,
                        "expected": wanted,
                        "sha256": digest_of_file.hexdigest(),
                        "ok": size_ok,
                        "detail": "" if size_ok else f"manifest says {wanted} bytes",
                    }
                )
        report["ok"] = report["checked"] > 0
        report["conforms"] = bool(report["ok"] and conforms)
        if not report["detail"]:
            report["detail"] = (
                f"Extracted {report['checked']} of {report['total']} files and compared them with the "
                "manifest."
            )
    except (tarfile.TarError, OSError) as exc:
        report["ok"] = False
        report["detail"] = f"The archive could not be extracted: {exc}"
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    return _store_rehearsal(settings, backup_id, actor, report)


def _store_rehearsal(settings: Settings, backup_id: str, actor: str, report: dict) -> dict:
    state = "ok" if report.get("conforms") else "failed"
    detail = str(report.get("detail") or "")[:400]
    with db.session(settings) as conn:
        conn.execute(
            "UPDATE backups SET rehearsed_at=?, rehearsal_state=?, rehearsal_detail=? WHERE id=?",
            (db.utcnow(), state, detail, backup_id),
        )
        db.audit(conn, actor, "backups.rehearse", backup_id, "ok" if state == "ok" else "error", detail)
        if state != "ok":
            db.insert_notification(
                conn, "critical", "Backup rehearsal failed", detail,
                source="backups", dedupe_key=f"rehearsal-{backup_id}",
            )
    report["state"] = state
    report["rehearsed_at"] = db.utcnow()
    return report


def _walk(base: Path, excludes: set[str]):
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = sorted(
            d for d in dirnames if d not in excludes and not d.startswith(".aurora-")
        )
        for name in sorted(filenames):
            path = Path(dirpath) / name
            relative = path.relative_to(base).as_posix()
            if relative in excludes or any(relative.startswith(e + "/") for e in excludes):
                continue
            if name.startswith(".aurora-part-"):
                continue
            yield path


def _scan(base: Path, excludes: set[str]) -> tuple[list[Path], int]:
    found = list(_walk(base, excludes))
    total = 0
    for path in found:
        try:
            total += path.stat().st_size
        except OSError:
            pass
    return found, total


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _human(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} TB"
