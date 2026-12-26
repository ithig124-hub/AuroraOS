"""Vault: browsable, streamed, root-scoped file operations.

Only roots registered here are reachable. Every path passes through
`paths.safe_path`, which rejects traversal and symlink escapes. Large files are
streamed in bounded chunks; uploads go to a temporary file and are moved into
place only when complete.
"""

from __future__ import annotations

import hashlib
import json
import mimetypes
import os
import re
import shutil
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from aurora_api import db
from aurora_api.config import Settings

from . import jobs, paths, platform_info, storage

CHUNK = 1024 * 1024
TRASH_DIR = ".aurora-trash"
PREVIEW_TEXT_EXT = {
    ".txt", ".md", ".markdown", ".json", ".yaml", ".yml", ".toml", ".ini", ".cfg",
    ".log", ".csv", ".tsv", ".py", ".js", ".ts", ".tsx", ".jsx", ".css", ".html",
    ".sh", ".service", ".conf", ".sql", ".xml", ".env.example", ".gitignore",
}
PREVIEW_IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".avif", ".bmp", ".svg"}
PREVIEW_AUDIO_EXT = {".mp3", ".ogg", ".wav", ".flac", ".m4a", ".opus"}
PREVIEW_VIDEO_EXT = {".mp4", ".webm", ".ogv", ".m4v"}
PREVIEW_OTHER_EXT = {".pdf"}
MAX_TEXT_PREVIEW = 256 * 1024
# Extensions whose contents are worth searching. Everything here is human text
# that decodes as UTF-8; the reader additionally refuses files holding NUL
# bytes, so a mislabelled binary is skipped rather than shown as noise.
SEARCH_TEXT_EXT = PREVIEW_TEXT_EXT | {".rst", ".tex", ".diff", ".patch", ".srt", ".vtt", ".rtf"}
FILE_NAME_RE = re.compile(r"^[^/\\\x00]{1,255}$")


class FileError(RuntimeError):
    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


@dataclass
class Root:
    id: str
    name: str
    path: Path
    kind: str
    read_only: bool
    capacity_note: str = ""
    # Read/write probe run as the service user. A mounted volume can be mounted
    # fine and still be unwritable; the interface needs that stated, not guessed.
    access: dict | None = None
    # True when the Vault should open here by default: the first connected
    # plug-in drive, so the drive itself is the Vault instead of a system path.
    preferred: bool = False

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "path": str(self.path),
            "kind": self.kind,
            "read_only": self.read_only,
            "note": self.capacity_note,
            "access": self.access,
            "preferred": self.preferred,
        }


def refuse_write(settings: Settings, root: Root) -> None:
    """Stop a write with the reason instead of a raw permission error.

    The service user is not root: whether a write works depends on the drive's
    ownership, not on the interface's buttons. 1.0.10 also verifies the kernel
    mount table before any write, and blocks writes to the system library while
    an external drive is the expected Vault, so a disconnected drive can never
    make a file land on the Orange Pi's system disk without the owner knowing.
    """
    if root.read_only:
        raise FileError("read_only", "This location is mounted read-only.", 403)
    if root.kind == "volume":
        access = root.access or {}
        if access.get("host_only"):
            raise FileError(
                "mount_hidden",
                access.get("reason")
                or "The drive is mounted, but Aurora's service cannot see the mount. "
                "Run sudo bash deploy/update.sh on the Pi, then try again.",
                409,
            )
        ok, _source = storage.verify_mounted(settings, str(root.path))
        if not ok:
            raise FileError(
                "drive_not_mounted",
                f"{root.name} is not mounted right now. Reconnect the drive and try again. "
                "Aurora did not write anything.",
                409,
            )
    if root.kind == "library":
        expected = storage.expected_external_drive(settings)
        prefs = storage.storage_settings(settings)
        if expected.get("expected") and not prefs.get("allow_local_writes"):
            raise FileError(
                "system_storage_blocked",
                f"Aurora uses the external drive {expected['label']} for the Vault. Writes to the "
                "system disk are blocked so files cannot land there by mistake. Reconnect the "
                "drive, or turn on 'Allow writes to system storage' in Storage settings.",
                409,
            )
    access = root.access or {}
    if access.get("write") is False:
        raise FileError(
            "permission_denied",
            access.get("reason") or f"Aurora cannot write to {root.name}.",
            403,
        )


def _refuse_if_unwritable(settings: Settings, root: Root) -> None:
    """Backward-compatible name used inside this module."""
    refuse_write(settings, root)


def preferred_drive_names(settings: Settings) -> list[str]:
    """Drive names from Settings, in the order Aurora should try them.

    The default is CHILLDRIVE, so a USB stick with that label is used as soon
    as it is plugged in. An owner can name other drives or drop the list to
    empty, in which case the first connected drive is used.
    """
    with db.session(settings) as conn:
        raw = db.get_setting(conn, "storage.preferred_drives", ["CHILLDRIVE"])
    if not isinstance(raw, list):
        raw = ["CHILLDRIVE"]
    names: list[str] = []
    for entry in raw:
        text = str(entry).strip()
        if text and text.casefold() not in {name.casefold() for name in names}:
            names.append(text)
    return names


def _order_preferred(drives: list[Root], names: list[str], chosen: str = "") -> list[Root]:
    """Put the owner's chosen drive first, then drives whose name is in Settings.

    ``chosen`` is the stable identity saved by “Use for Aurora Library” in
    Storage. It wins over the name list, so a single tap moves the Vault, the
    Aurora Library and Chronicle uploads to that drive at once. Other connected
    drives follow in discovery order, so every drive stays selectable. The
    first drive is always marked preferred: it is what the Vault opens on and
    what Chronicle uses when no drive id is sent.
    """
    folded = [name.casefold() for name in names]

    def rank(root: Root) -> int:
        if chosen and root.id == f"vol:{chosen}":
            return -1
        label = (root.name or "").strip().casefold()
        try:
            return folded.index(label)
        except ValueError:
            return len(folded)

    ordered = sorted(drives, key=rank)
    if ordered:
        ordered[0].preferred = True
    return ordered


def _drive_root_visible(root: Root) -> bool:
    """Whether a mounted drive belongs in the Vault and Library list.

    A drive the computer desktop mounted sits under /media/<user>, a folder
    that normally belongs to the desktop user and is closed to Aurora's
    service user. “Aurora cannot look inside the folder” is not “the drive is
    not connected”: the kernel mount table proved it is mounted. Keep it
    listed so the owner sees it and can connect it with one tap in Storage.
    """
    try:
        if root.path.exists():
            return True
    except OSError:
        pass
    return storage.mounted_outside(str(root.path))


def _drive_root_from_volume(settings: Settings, volume: storage.Volume) -> Root:
    point = Path(volume.mountpoint or "")
    return Root(
        id=f"vol:{volume.stable_id}",
        name=volume.display_name,
        path=point,
        kind="volume",
        read_only=volume.read_only,
        capacity_note=f"{volume.fstype} · {volume.device}",
        access=volume.access or storage.probe_access(volume),
    )


def roots(settings: Settings) -> list[Root]:
    """Vault locations: connected USB drives first, then the local library.

    1.0.3 treats a detected plug-in drive as the Vault. A drive mounted
either under Aurora's own mount root or by the system under /media, /run/media
or /mnt is listed, so the drive can be read and written without first being
taken over. The local library stays as a fallback when no drive is connected.
    """
    library = Root(
        id="library",
        name="Aurora Library",
        path=settings.library_root,
        kind="library",
        read_only=False,
        capacity_note="Local folder managed by Aurora.",
    )
    drive_roots: list[Root] = []
    seen_points: set[str] = set()
    try:
        volumes = storage.discover(settings)
    except storage.StorageError:
        volumes = []
    for volume in volumes:
        if volume.system or not volume.mountpoint:
            continue
        if volume.state not in {"mounted", "read-only", "mounted-external"}:
            continue
        point = Path(volume.mountpoint)
        # The mount root and the desktop media roots are where drives live.
        # The data directory and other system paths still never become a root.
        allowed = (
            storage.in_managed_root(point, settings)
            or storage.mounted_outside(str(point))
            or not paths._is_system_path(point, exempt=settings.mount_root)  # noqa: SLF001
        )
        if not allowed:
            continue
        drive_roots.append(_drive_root_from_volume(settings, volume))
        try:
            seen_points.add(str(point.resolve()))
        except OSError:
            seen_points.add(str(point))
    # 1.0.13: a real mount under /mnt/aurora/drives is a connected drive even
    # when discovery missed it (stale service unit, older helper, FUSE mount
    # with no lsblk mountpoint). Backup must never say "no drive connected"
    # while the kernel has the drive mounted.
    try:
        mounted = storage.managed_mounts(settings)
    except Exception:  # noqa: BLE001 - keep the discovered drives on a mount-table problem
        mounted = []
    for item in mounted:
        point = Path(item["mountpoint"])
        try:
            key = str(point.resolve())
        except OSError:
            key = str(point)
        if key in seen_points:
            continue
        if item["host_only"]:
            access = {
                "checked": True,
                "read": False,
                "write": False,
                "host_only": True,
                "reason": (
                    f"{item['name']} is mounted at {point}, but Aurora's service cannot see the mount. "
                    "Run sudo bash deploy/update.sh on the Pi to install the current service unit, "
                    "then try again."
                ),
            }
        else:
            probe = storage.Volume(
                stable_id=item["stable_id"], name=item["name"], device=item["device"],
                label=item["name"], fstype=item["fstype"], mountpoint=str(point),
                read_only=item["read_only"],
                state="read-only" if item["read_only"] else "mounted",
            )
            access = storage.probe_access(probe, cache=False)
        drive_roots.append(Root(
            id=item["id"],
            name=item["name"],
            path=point,
            kind="volume",
            read_only=item["read_only"],
            capacity_note=f"{item['fstype']} · {item['device']}".strip(" ·"),
            access=access,
        ))
        seen_points.add(key)
    drive_roots = [root for root in drive_roots if _drive_root_visible(root)]
    drive_roots = _order_preferred(
        drive_roots, preferred_drive_names(settings), storage.library_drive_id(settings)
    )
    result = [*drive_roots, library]
    return [root for root in result if _drive_root_visible(root)]


def drive_roots(settings: Settings) -> list[Root]:
    """Connected drives only, preferred drive first, then the other drives."""
    return [root for root in roots(settings) if root.kind == "volume"]


def vault_roots(settings: Settings) -> list[Root]:
    """What the Vault may use.

    When a USB drive is connected the Vault is that drive only, never the
    local library on the system disk. The library appears only while no drive
    is detected. Other Aurora features keep using :func:`roots` so backups,
    notebook exports and automation still find their library.
    """
    everything = roots(settings)
    drives = [root for root in everything if root.kind == "volume"]
    return drives if drives else everything


def get_root(settings: Settings, root_id: str) -> Root:
    for root in roots(settings):
        if root.id == root_id:
            return root
    raise FileError("unknown_root", "That location is not available.", 404)


def resolve(settings: Settings, root_id: str, rel: str | None, *, must_exist: bool = False) -> tuple[Root, Path]:
    root = get_root(settings, root_id)
    try:
        # The folder itself may be closed to Aurora's service user (a desktop
        # mount under /media/<user>). Say what to do instead of “does not exist”.
        os.stat(root.path)
    except PermissionError:
        raise FileError(
            "permission_denied",
            "The computer desktop mounted this drive in a folder Aurora is not allowed to open. "
            "In Storage, tap Use for Aurora Library to let Aurora manage the drive.",
            403,
        ) from None
    except OSError:
        pass
    try:
        # The root itself was already checked when it was registered, so every
        # path inside it is allowed. This is what lets a library or a USB drive
        # mounted under /var/lib/aurora or /run/media be used at all.
        target = paths.safe_path(root.path, rel, must_exist=must_exist, exempt=root.path)
    except paths.PathError as exc:
        raise FileError("invalid_path", str(exc), 400) from None
    return root, target


def _entry(root: Root, base: Path, path: Path) -> dict:
    try:
        stat = path.lstat()
    except OSError:
        return {}
    is_dir = path.is_dir() and not path.is_symlink()
    is_link = path.is_symlink()
    rel = path.relative_to(base).as_posix() if path != base else ""
    ext = path.suffix.lower()
    kind = "folder" if is_dir else ("symlink" if is_link else _kind_for(ext))
    blocked = False
    note = ""
    if is_link:
        try:
            target = path.resolve(strict=True)
            blocked = not str(target).startswith(str(base.resolve()))
            if blocked:
                note = "Link points outside this location."
        except OSError:
            blocked = True
            note = "Broken link."
    return {
        "name": path.name,
        "path": rel,
        "is_dir": is_dir,
        "is_symlink": is_link,
        "blocked": blocked,
        "note": note,
        "size": None if is_dir else int(stat.st_size),
        "modified": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(stat.st_mtime)),
        "kind": kind,
        "read_only": root.read_only,
    }


def _kind_for(ext: str) -> str:
    if ext in PREVIEW_IMAGE_EXT:
        return "image"
    if ext in PREVIEW_AUDIO_EXT:
        return "audio"
    if ext in PREVIEW_VIDEO_EXT:
        return "video"
    if ext in PREVIEW_TEXT_EXT:
        return "text"
    if ext in PREVIEW_OTHER_EXT:
        return "document"
    return "file"


def list_dir(
    settings: Settings,
    root_id: str,
    rel: str,
    *,
    page: int = 1,
    per_page: int = 100,
    sort: str = "name",
    order: str = "asc",
    query: str = "",
    folders_first: bool = True,
) -> dict:
    root, target = resolve(settings, root_id, rel, must_exist=True)
    if not target.is_dir():
        raise FileError("not_a_directory", "That path is a file, not a folder.")
    try:
        children = list(os.scandir(target))
    except PermissionError:
        raise FileError("permission_denied", "Permission denied while reading that folder.", 403) from None
    except OSError as exc:
        raise FileError("read_failed", f"Could not read that folder: {exc}", 500) from None

    entries = []
    for child in children:
        if child.name == TRASH_DIR:
            continue
        if child.name.startswith(".aurora-"):
            continue
        entry = _entry(root, root.path, Path(child.path))
        if entry:
            entries.append(entry)

    needle = (query or "").strip().lower()
    if needle:
        entries = [e for e in entries if needle in e["name"].lower()]

    key = {
        "name": lambda e: e["name"].lower(),
        "size": lambda e: e["size"] or 0,
        "modified": lambda e: e["modified"],
        "kind": lambda e: e["kind"],
    }.get(sort, lambda e: e["name"].lower())
    if folders_first:
        entries.sort(key=lambda e: (not e["is_dir"], key(e)), reverse=(order == "desc"))
    else:
        entries.sort(key=key, reverse=(order == "desc"))

    per_page = max(5, min(500, int(per_page)))
    page = max(1, int(page))
    total = len(entries)
    start = (page - 1) * per_page
    page_entries = entries[start:start + per_page]

    parent = None
    if relative_parent(rel):
        parent = relative_parent(rel)

    return {
        "root": root.to_dict(),
        "path": paths.normalise_rel(rel),
        "parent": parent,
        "entries": page_entries,
        "total": total,
        "page": page,
        "per_page": per_page,
        "pages": max(1, (total + per_page - 1) // per_page),
        "quota": root.to_dict(),
    }


SEARCH_LIMIT_MAX = 500
SEARCH_WALK_MAX = 40000
# Directories a name search steps over. They are either Aurora's own
# bookkeeping or build/vendor trees whose thousands of matches would bury the
# file someone is actually looking for.
SEARCH_SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", ".cache", ".npm", ".gradle"}


def search(
    settings: Settings,
    root_id: str,
    query: str,
    *,
    rel: str = "",
    limit: int = 200,
    walk_max: int = SEARCH_WALK_MAX,
) -> dict:
    """Find a name anywhere under a location, not only in the folder on screen.

    The listing endpoint filters the directory it is given; this walks the tree
    beneath it. Two caps keep that bounded on a large or slow volume: the walk
    stops after `walk_max` entries, and the result stops at `limit` names. When
    either cap is reached the answer says `truncated`, so the interface can tell
    the truth about a partial search instead of implying the name is absent.

    Trash and Aurora's own bookkeeping are never entered, a symlinked directory
    is never followed (it could leave the location this search is scoped to),
    and matching is a case-insensitive substring of the name.
    """
    needle = (query or "").strip().lower()
    if len(needle) < 2:
        raise FileError("query_too_short", "Type at least two characters to search.", 400)
    root, base = resolve(settings, root_id, rel, must_exist=True)
    if not base.is_dir():
        raise FileError("not_a_directory", "A search starts from a folder.", 400)
    limit = max(1, min(SEARCH_LIMIT_MAX, int(limit)))
    entries: list[dict] = []
    visited = 0
    truncated = False
    for dirpath, dirnames, filenames in os.walk(base):
        here = Path(dirpath)
        dirnames[:] = sorted(
            name
            for name in dirnames
            if name != TRASH_DIR
            and not name.startswith(".aurora-")
            and name not in SEARCH_SKIP_DIRS
            and not (here / name).is_symlink()
        )
        for name in sorted(filenames):
            visited += 1
            if visited > walk_max:
                truncated = True
                break
            if needle not in name.lower():
                continue
            entry = _entry(root, root.path, here / name)
            if entry:
                entry["folder"] = entry["path"].rsplit("/", 1)[0] if "/" in entry["path"] else ""
                entries.append(entry)
                if len(entries) >= limit:
                    truncated = True
                    break
        if truncated:
            break
    return {
        "root": root.to_dict(),
        "path": paths.normalise_rel(rel),
        "query": query,
        "entries": entries,
        "count": len(entries),
        "visited": min(visited, walk_max),
        "truncated": truncated,
    }


def inventory(
    settings: Settings,
    root_id: str,
    *,
    rel: str = "",
    largest: int = 20,
    folders: int = 12,
    walk_max: int = 40000,
) -> dict:
    """Say where the space went: the biggest files and the heaviest folders.

    This is an explicit, bounded audit rather than a background index: it walks
    at most `walk_max` files and reports what it managed to count, so a scan of
    a large volume stays answerable instead of running until the interface gives
    up. Folder totals are the sizes of the children of the folder being audited,
    which is what the question "what is using my space?" means at that level.
    """
    root, base = resolve(settings, root_id, rel, must_exist=True)
    if not base.is_dir():
        raise FileError("not_a_directory", "An audit starts from a folder.", 400)
    largest = max(1, min(100, int(largest)))
    folders = max(1, min(60, int(folders)))
    biggest: list[dict] = []
    per_folder: dict[str, dict] = {}
    total_bytes = 0
    counted = 0
    skipped = 0
    truncated = False
    for dirpath, dirnames, filenames in os.walk(base):
        here = Path(dirpath)
        dirnames[:] = sorted(
            name
            for name in dirnames
            if name != TRASH_DIR
            and not name.startswith(".aurora-")
            and not (here / name).is_symlink()
        )
        for name in sorted(filenames):
            path = here / name
            if path.is_symlink():
                continue
            counted += 1
            if counted > walk_max:
                truncated = True
                break
            try:
                size = int(path.lstat().st_size)
            except OSError:
                skipped += 1
                continue
            total_bytes += size
            relative = path.relative_to(base).as_posix()
            bucket = relative.split("/", 1)[0] if "/" in relative else ""
            group = per_folder.setdefault(bucket, {"name": bucket or ".", "bytes": 0, "files": 0})
            group["bytes"] += size
            group["files"] += 1
            biggest.append({"path": relative, "size": size})
        if truncated:
            break
    biggest.sort(key=lambda item: item["size"], reverse=True)
    folder_rows = sorted(per_folder.values(), key=lambda item: item["bytes"], reverse=True)[:folders]
    return {
        "root": root.to_dict(),
        "path": paths.normalise_rel(rel),
        "bytes": total_bytes,
        "files": counted if not truncated else min(counted, walk_max),
        "largest": biggest[:largest],
        "folders": folder_rows,
        "truncated": truncated,
        "unreadable": skipped,
    }


CONTENT_FILE_BYTES = 512 * 1024
CONTENT_READ_MAX = 400
CONTENT_BYTES_MAX = 32 * 1024 * 1024
CONTENT_HITS_PER_FILE = 3
CONTENT_EXCERPT = 200


def content_search(
    settings: Settings,
    root_id: str,
    query: str,
    *,
    rel: str = "",
    limit: int = 100,
    walk_max: int = SEARCH_WALK_MAX,
    read_max: int = CONTENT_READ_MAX,
    bytes_max: int = CONTENT_BYTES_MAX,
) -> dict:
    """Find a phrase inside text files under a location, with the line it is on.

    The name search answers "where is the file?"; this answers "which document
    says that?". It is bounded in three independent ways because a home server
    must stay answerable while it runs: it reads at most `read_max` files, at
    most `bytes_max` bytes in total, and at most 512 kB of any one file. A file
    larger than that is counted as skipped rather than half-read, and a file
    holding NUL bytes is treated as binary. Every cap that is reached sets
    `truncated`, so a partial result never claims to be complete.
    """
    needle = (query or "").strip().lower()
    if len(needle) < 2:
        raise FileError("query_too_short", "Type at least two characters to search.", 400)
    root, base = resolve(settings, root_id, rel, must_exist=True)
    if not base.is_dir():
        raise FileError("not_a_directory", "A search starts from a folder.", 400)
    limit = max(1, min(SEARCH_LIMIT_MAX, int(limit)))
    entries: list[dict] = []
    visited = 0
    read = 0
    bytes_read = 0
    skipped_large = 0
    skipped_binary = 0
    unreadable = 0
    truncated = False
    stop = False
    for dirpath, dirnames, filenames in os.walk(base):
        here = Path(dirpath)
        dirnames[:] = sorted(
            name
            for name in dirnames
            if name != TRASH_DIR
            and not name.startswith(".aurora-")
            and name not in SEARCH_SKIP_DIRS
            and not (here / name).is_symlink()
        )
        for name in sorted(filenames):
            visited += 1
            if visited > walk_max:
                truncated = stop = True
                break
            path = here / name
            if path.is_symlink() or path.suffix.lower() not in SEARCH_TEXT_EXT:
                continue
            try:
                size = int(path.lstat().st_size)
            except OSError:
                unreadable += 1
                continue
            if size > CONTENT_FILE_BYTES:
                skipped_large += 1
                continue
            if read >= read_max or bytes_read >= bytes_max:
                truncated = stop = True
                break
            try:
                with path.open("rb") as handle:
                    raw = handle.read(CONTENT_FILE_BYTES)
            except OSError:
                unreadable += 1
                continue
            read += 1
            bytes_read += len(raw)
            if b"\x00" in raw[:8192]:
                skipped_binary += 1
                continue
            hits = _content_hits(raw.decode("utf-8", errors="replace"), needle)
            if not hits:
                continue
            entry = _entry(root, root.path, path)
            if not entry:
                continue
            entry["folder"] = entry["path"].rsplit("/", 1)[0] if "/" in entry["path"] else ""
            entry["matches"] = hits
            entries.append(entry)
            if len(entries) >= limit:
                truncated = stop = True
                break
        if stop:
            break
    return {
        "root": root.to_dict(),
        "path": paths.normalise_rel(rel),
        "query": query,
        "entries": entries,
        "count": len(entries),
        "visited": min(visited, walk_max),
        "read": read,
        "bytes_read": bytes_read,
        "skipped_large": skipped_large,
        "skipped_binary": skipped_binary,
        "unreadable": unreadable,
        "truncated": truncated,
        "caps": {
            "file_bytes": CONTENT_FILE_BYTES,
            "files": read_max,
            "bytes": bytes_max,
        },
    }


def _content_hits(text: str, needle: str) -> list[dict]:
    """The first few lines containing a phrase, trimmed for display."""
    hits: list[dict] = []
    for number, line in enumerate(text.splitlines(), start=1):
        if needle not in line.lower():
            continue
        stripped = " ".join(line.split())
        if len(stripped) > CONTENT_EXCERPT:
            at = max(0, stripped.lower().find(needle) - 60)
            stripped = ("…" if at else "") + stripped[at:at + CONTENT_EXCERPT] + "…"
        hits.append({"line": number, "text": stripped})
        if len(hits) >= CONTENT_HITS_PER_FILE:
            break
    return hits


DUP_MIN_BYTES = 1024
DUP_WALK_MAX = 40000
DUP_CANDIDATE_MAX = 4000
DUP_HASH_MAX = 400
DUP_HEAD_BYTES = 64 * 1024
DUP_GROUP_MAX = 50


def duplicates(
    settings: Settings,
    root_id: str,
    *,
    rel: str = "",
    min_bytes: int = DUP_MIN_BYTES,
    limit: int = DUP_GROUP_MAX,
    walk_max: int = DUP_WALK_MAX,
    hash_max: int = DUP_HASH_MAX,
) -> dict:
    """Find files that are byte-for-byte identical, and what they waste.

    Three stages, each cheaper than the next and each narrowing the set: group
    by size (free), compare the first 64 kB (cheap), then hash whole files.
    Only the last stage can prove two files are identical, so a group is
    reported only after full hashes match.

    Every stage is capped, because the point is to answer on a small board: at
    most `walk_max` files are looked at, at most DUP_CANDIDATE_MAX candidates
    are head-hashed, and at most `hash_max` files are fully read. Reaching a cap
    sets `truncated`, and the report says how far it got.
    """
    root, base = resolve(settings, root_id, rel, must_exist=True)
    if not base.is_dir():
        raise FileError("not_a_directory", "A duplicate scan starts from a folder.", 400)
    min_bytes = max(1, int(min_bytes))
    limit = max(1, min(200, int(limit)))
    by_size: dict[int, list[Path]] = {}
    scanned = 0
    total_bytes = 0
    truncated = False
    for dirpath, dirnames, filenames in os.walk(base):
        here = Path(dirpath)
        dirnames[:] = sorted(
            name
            for name in dirnames
            if name != TRASH_DIR
            and not name.startswith(".aurora-")
            and not (here / name).is_symlink()
        )
        for name in filenames:
            path = here / name
            scanned += 1
            if scanned > walk_max:
                truncated = True
                break
            if path.is_symlink():
                continue
            try:
                size = int(path.lstat().st_size)
            except OSError:
                continue
            if size < min_bytes:
                continue
            total_bytes += size
            by_size.setdefault(size, []).append(path)
        if truncated:
            break

    candidates = [paths_ for paths_ in by_size.values() if len(paths_) > 1]
    candidate_count = sum(len(group) for group in candidates)
    if candidate_count > DUP_CANDIDATE_MAX:
        truncated = True
        candidates = [group[: max(1, DUP_CANDIDATE_MAX // max(1, len(candidates)))] for group in candidates]

    # Stage two: identical size and identical first 64 kB. A file that cannot be
    # read here drops out of the running rather than being assumed equal.
    by_signature: dict[tuple[int, str], list[Path]] = {}
    head_hashed = 0
    for group in candidates:
        for path in group:
            head_hashed += 1
            head = _hash_head(path, DUP_HEAD_BYTES)
            if head is None:
                continue
            by_signature.setdefault((path.stat().st_size, head), []).append(path)

    # Stage three: the whole file. This is the only proof of equality.
    hashed = 0
    unreadable = 0
    groups: list[dict] = []
    for (size, _head), paths_ in by_signature.items():
        if len(paths_) < 2:
            continue
        buckets: dict[str, list[Path]] = {}
        for path in paths_:
            if hashed >= hash_max:
                truncated = True
                break
            digest = _hash_file(path)
            if digest is None:
                unreadable += 1
                continue
            hashed += 1
            buckets.setdefault(digest, []).append(path)
        for digest, bucket in buckets.items():
            if len(bucket) < 2:
                continue
            files = []
            for path in sorted(bucket):
                relative = path.relative_to(root.path).as_posix()
                try:
                    modified = time.strftime(
                        "%Y-%m-%dT%H:%M:%SZ", time.gmtime(path.lstat().st_mtime)
                    )
                except OSError:
                    modified = None
                files.append({
                    "path": relative,
                    "name": path.name,
                    "folder": relative.rsplit("/", 1)[0] if "/" in relative else "",
                    "modified": modified,
                })
            groups.append({
                "hash": digest,
                "size": size,
                "wasted": size * (len(files) - 1),
                "files": files,
            })

    groups.sort(key=lambda item: item["wasted"], reverse=True)
    shown = groups[:limit]
    return {
        "root": root.to_dict(),
        "path": paths.normalise_rel(rel),
        "min_bytes": min_bytes,
        "groups": shown,
        "count": len(groups),
        "files": sum(len(group["files"]) for group in shown),
        "potential_waste": sum(group["wasted"] for group in groups),
        "scanned": min(scanned, walk_max),
        "scanned_bytes": total_bytes,
        "candidates": candidate_count,
        "head_hashed": head_hashed,
        "hashed": hashed,
        "unreadable": unreadable,
        "truncated": truncated,
        "caps": {"files": walk_max, "candidates": DUP_CANDIDATE_MAX, "hashes": hash_max},
    }


def _hash_head(path: Path, length: int) -> str | None:
    try:
        with path.open("rb") as handle:
            return hashlib.sha1(handle.read(length)).hexdigest()
    except OSError:
        return None


def _hash_file(path: Path) -> str | None:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            while True:
                chunk = handle.read(CHUNK)
                if not chunk:
                    break
                digest.update(chunk)
    except OSError:
        return None
    return digest.hexdigest()


def relative_parent(rel: str) -> str | None:
    normalised = paths.normalise_rel(rel)
    if not normalised:
        return None
    parts = normalised.split("/")
    return "/".join(parts[:-1])


def stat(settings: Settings, root_id: str, rel: str) -> dict:
    root, target = resolve(settings, root_id, rel, must_exist=True)
    entry = _entry(root, root.path, target)
    entry["root_id"] = root.id
    entry["absolute"] = str(target)
    entry["preview"] = preview_kind(target)
    return entry


def preview_kind(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in PREVIEW_IMAGE_EXT:
        return "image"
    if ext in PREVIEW_TEXT_EXT:
        return "text"
    if ext in PREVIEW_AUDIO_EXT:
        return "audio"
    if ext in PREVIEW_VIDEO_EXT:
        return "video"
    if ext in PREVIEW_OTHER_EXT:
        return "document"
    return "none"


def read_text_preview(settings: Settings, root_id: str, rel: str) -> dict:
    _root, target = resolve(settings, root_id, rel, must_exist=True)
    if target.is_dir():
        raise FileError("not_a_file", "Folders cannot be previewed.")
    if preview_kind(target) != "text":
        raise FileError("unsupported_preview", "This file type is not previewed in the browser.", 415)
    size = target.stat().st_size
    with target.open("rb") as handle:
        raw = handle.read(MAX_TEXT_PREVIEW)
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("utf-8", errors="replace")
    return {
        "text": text,
        "truncated": size > MAX_TEXT_PREVIEW,
        "size": size,
        "path": rel,
    }


def media_type(path: Path) -> str:
    guessed, _ = mimetypes.guess_type(path.name)
    if path.suffix.lower() == ".md":
        return "text/plain; charset=utf-8"
    return guessed or "application/octet-stream"


def new_folder(settings: Settings, root_id: str, rel: str, name: str, actor: str) -> dict:
    root, parent = resolve(settings, root_id, rel, must_exist=True)
    _refuse_if_unwritable(settings, root)
    if not FILE_NAME_RE.match(name or ""):
        raise FileError("invalid_name", "Folder names cannot contain slashes.")
    target = paths.safe_path(parent, name, exempt=root.path)
    if target.exists():
        raise FileError("exists", "A file or folder with that name already exists.", 409)
    target.mkdir(parents=True)
    _audit(settings, actor, "files.mkdir", f"{root.id}:{rel}/{name}")
    return stat(settings, root_id, (paths.normalise_rel(rel) + "/" + name).strip("/"))


def rename(settings: Settings, root_id: str, rel: str, new_name: str, actor: str) -> dict:
    root, target = resolve(settings, root_id, rel, must_exist=True)
    _refuse_if_unwritable(settings, root)
    if target == root.path:
        raise FileError("invalid_operation", "The root itself cannot be renamed.")
    if not FILE_NAME_RE.match(new_name or "") or new_name in {".", ".."}:
        raise FileError("invalid_name", "That name is not allowed.")
    destination = paths.safe_path(target.parent, new_name, exempt=root.path)
    if destination.exists():
        raise FileError("exists", "A file or folder with that name already exists.", 409)
    target.rename(destination)
    _audit(settings, actor, "files.rename", f"{root.id}:{rel}", detail=f"-> {new_name}")
    return stat(settings, root_id, destination.relative_to(root.path).as_posix())


def delete(
    settings: Settings, root_id: str, rels: list[str], actor: str, *, permanent: bool = False
) -> dict:
    root = get_root(settings, root_id)
    _refuse_if_unwritable(settings, root)
    if not rels:
        raise FileError("invalid_request", "Nothing selected.")
    moved, failed = [], []
    trash = root.path / TRASH_DIR / "items"
    for rel in rels[:200]:
        try:
            target = paths.safe_path(root.path, rel, must_exist=True, exempt=root.path)
            if target == root.path:
                raise FileError("invalid_operation", "The root itself cannot be deleted.")
            if permanent:
                _remove(target)
                moved.append(rel)
                continue
            trash.mkdir(parents=True, exist_ok=True)
            token = uuid.uuid4().hex[:10]
            item_dir = trash / token
            item_dir.mkdir()
            destination = item_dir / target.name
            try:
                os.replace(target, destination)
            except OSError:
                shutil.move(str(target), str(destination))
            (item_dir / "meta.json").write_text(
                json.dumps(
                    {
                        "root_id": root.id,
                        "original": paths.normalise_rel(rel),
                        "deleted_at": db.utcnow(),
                        "actor": actor,
                    }
                ),
                encoding="utf-8",
            )
            moved.append(rel)
        except (FileError, OSError) as exc:
            failed.append({"path": rel, "error": str(exc)})
    with db.session(settings) as conn:
        db.audit(conn, actor, "files.delete", f"{root.id}:{','.join(moved)[:200]}",
                 "ok" if moved else "error", f"permanent={permanent} failed={len(failed)}")
        if moved:
            db.insert_notification(
                conn, "info",
                f"{len(moved)} item{'s' if len(moved) != 1 else ''} moved to the recycle bin"
                if not permanent else f"{len(moved)} item(s) permanently deleted",
                "Recycle bin entries stay inside the same volume."
                if not permanent else "This action cannot be undone.",
                source="vault",
            )
    return {"deleted": moved, "failed": failed, "permanent": permanent}


def _remove(target: Path) -> None:
    if target.is_dir() and not target.is_symlink():
        shutil.rmtree(target)
    else:
        target.unlink()


def list_trash(settings: Settings, root_id: str) -> dict:
    root = get_root(settings, root_id)
    items_dir = root.path / TRASH_DIR / "items"
    items = []
    if items_dir.is_dir():
        for child in sorted(items_dir.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
            meta_file = child / "meta.json"
            try:
                meta = json.loads(meta_file.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                meta = {}
            payloads = [p for p in child.iterdir() if p.name != "meta.json"]
            if not payloads:
                continue
            payload = payloads[0]
            items.append(
                {
                    "id": child.name,
                    "name": payload.name,
                    "original": meta.get("original", ""),
                    "deleted_at": meta.get("deleted_at", ""),
                    "size": payload.stat().st_size if payload.is_file() else None,
                    "is_dir": payload.is_dir(),
                }
            )
    return {"root": root.to_dict(), "items": items}


def restore_trash(settings: Settings, root_id: str, item_ids: list[str], actor: str) -> dict:
    root = get_root(settings, root_id)
    _refuse_if_unwritable(settings, root)
    restored, failed = [], []
    for item_id in item_ids[:100]:
        if not re.match(r"^[a-f0-9]{10}$", item_id or ""):
            continue
        item_dir = root.path / TRASH_DIR / "items" / item_id
        if not item_dir.is_dir():
            failed.append({"id": item_id, "error": "not found"})
            continue
        try:
            meta = json.loads((item_dir / "meta.json").read_text(encoding="utf-8"))
            original = paths.normalise_rel(meta.get("original", ""))
            payloads = [p for p in item_dir.iterdir() if p.name != "meta.json"]
            if not payloads or not original:
                raise FileError("invalid_item", "Recycle entry is incomplete.")
            parent_rel = "/".join(original.split("/")[:-1])
            _, parent = resolve(settings, root_id, parent_rel, must_exist=True)
            destination = paths.safe_path(parent, payloads[0].name, exempt=root.path)
            if destination.exists():
                raise FileError("exists", "An item with that name already exists.")
            shutil.move(str(payloads[0]), str(destination))
            shutil.rmtree(item_dir, ignore_errors=True)
            restored.append(original)
        except (FileError, OSError, json.JSONDecodeError) as exc:
            failed.append({"id": item_id, "error": str(exc)})
    _audit(settings, actor, "files.restore", f"{root.id}:{len(restored)} item(s)")
    return {"restored": restored, "failed": failed}


def empty_trash(settings: Settings, root_id: str, actor: str) -> dict:
    root = get_root(settings, root_id)
    refuse_write(settings, root)
    items_dir = root.path / TRASH_DIR / "items"
    freed = 0
    removed = 0
    if items_dir.is_dir():
        for child in list(items_dir.iterdir()):
            try:
                size = sum(p.stat().st_size for p in child.rglob("*") if p.is_file())
                shutil.rmtree(child)
                freed += size
                removed += 1
            except OSError:
                continue
    _audit(settings, actor, "files.trash.empty", root.id, detail=f"{removed} items, {freed} bytes")
    return {"removed": removed, "freed": freed}


def upload(settings: Settings, root_id: str, rel: str, filename: str, stream, actor: str) -> dict:
    root, parent = resolve(settings, root_id, rel, must_exist=True)
    _refuse_if_unwritable(settings, root)
    if not FILE_NAME_RE.match(filename or ""):
        raise FileError("invalid_name", "Invalid file name.")
    target = paths.safe_path(parent, filename, exempt=root.path)
    if target.exists():
        raise FileError("exists", f"'{filename}' already exists in this folder.", 409)
    temp = target.with_name(f".{target.name}.aurora-part-{uuid.uuid4().hex[:6]}")
    written = 0
    try:
        with temp.open("wb") as handle:
            while True:
                chunk = stream.read(CHUNK)
                if not chunk:
                    break
                written += len(chunk)
                if written > settings.max_upload_bytes:
                    raise FileError("too_large", "Upload exceeds the configured size limit.", 413)
                handle.write(chunk)
        os.replace(temp, target)
    except PermissionError:
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass
        raise FileError(
            "permission_denied",
            f"Aurora is not allowed to write inside {root.name}. "
            "This drive is read-only for Aurora. In Storage, tap Use for Aurora Library to let "
            "Aurora manage the drive, then try again.",
            403,
        ) from None
    except OSError as exc:
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass
        raise FileError("write_failed", f"The file could not be written: {exc.strerror or exc}.", 500) from None
    except Exception:
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    _audit(settings, actor, "files.upload", f"{root.id}:{rel}/{filename}", detail=f"{written} bytes")
    return {"name": filename, "size": written, "path": (paths.normalise_rel(rel) + "/" + filename).strip("/")}


@jobs.register("files.transfer")
def run_transfer(ctx: jobs.JobContext) -> dict:
    payload = ctx.payload
    op = payload.get("op")
    source_root = get_root(ctx.settings, payload.get("root_id", ""))
    dest_root = get_root(ctx.settings, payload.get("dest_root_id", ""))
    _refuse_if_unwritable(ctx.settings, dest_root)
    _, source = resolve(ctx.settings, source_root.id, payload.get("source", ""), must_exist=True)
    _, dest_parent = resolve(ctx.settings, dest_root.id, payload.get("destination", ""), must_exist=True)
    if not dest_parent.is_dir():
        raise FileError("not_a_directory", "The destination must be a folder.")
    dest = paths.safe_path(dest_parent, source.name, exempt=dest_root.path)
    if dest.exists():
        raise FileError("exists", "An item with that name already exists at the destination.", 409)
    if source.is_dir() and (dest == source or source in dest.parents):
        raise FileError("invalid_operation", "A folder cannot be copied into itself.")

    files, total_bytes = _measure(source)
    ctx.progress(0.02, f"Preparing {len(files)} file(s)")
    copied = 0
    for index, item in enumerate(files):
        ctx.check()
        relative = item.relative_to(source)
        target_path = dest / relative
        if item.is_dir():
            target_path.mkdir(parents=True, exist_ok=True)
            continue
        target_path.parent.mkdir(parents=True, exist_ok=True)
        copied += _copy_file(item, target_path, ctx, copied, total_bytes)
        ctx.progress(0.05 + 0.9 * (index + 1) / max(1, len(files)),
                     f"{index + 1}/{len(files)} · {_human(copied)}")
    if op == "move":
        ctx.progress(0.97, "Verifying the copy before removing the source")
        if not dest.exists():
            raise FileError("verify_failed", "The destination was not created; source kept.", 500)
        _remove(source)
    ctx.progress(1.0, "Complete")
    _audit(ctx.settings, ctx.actor, f"files.{op}", f"{source_root.id}:{payload.get('source')}",
           detail=f"-> {dest_root.id}:{dest_parent}")
    return {
        "op": op,
        "source": str(source),
        "destination": str(dest),
        "bytes": copied,
        "files": len(files),
    }


def _measure(source: Path) -> tuple[list[Path], int]:
    if source.is_file():
        return [source], source.stat().st_size
    files: list[Path] = []
    total = 0
    for base, dirs, names in os.walk(source):
        dirs[:] = [d for d in dirs if d != TRASH_DIR]
        for d in dirs:
            files.append(Path(base) / d)
        for name in names:
            path = Path(base) / name
            files.append(path)
            try:
                total += path.stat().st_size
            except OSError:
                pass
    return files, total


def _copy_file(source: Path, dest: Path, ctx: jobs.JobContext, done: int, total: int) -> int:
    written = 0
    with source.open("rb") as src, dest.open("wb") as out:
        while True:
            ctx.check()
            chunk = src.read(CHUNK)
            if not chunk:
                break
            out.write(chunk)
            written += len(chunk)
            if total:
                ctx.progress(0.05 + 0.9 * min(1.0, (done + written) / total),
                             f"Copying {_human(done + written)} of {_human(total)}")
    try:
        shutil.copystat(source, dest, follow_symlinks=False)
    except OSError:
        pass
    return written


def start_transfer(
    settings: Settings,
    manager: jobs.JobManager,
    *,
    op: str,
    root_id: str,
    source: str,
    dest_root_id: str,
    destination: str,
    actor: str,
) -> str:
    if op not in {"copy", "move"}:
        raise FileError("invalid_operation", "Only copy and move are supported.")
    root, _source = resolve(settings, root_id, source, must_exist=True)
    if root.read_only and op == "move":
        raise FileError("read_only", "The source location is read-only.", 403)
    dest_root, dest_parent = resolve(settings, dest_root_id, destination, must_exist=True)
    if dest_root.read_only:
        raise FileError("read_only", "The destination is read-only.", 403)
    title = f"{'Move' if op == 'move' else 'Copy'} {_source.name} → {dest_root.name}"
    return manager.create(
        "files.transfer",
        title,
        {
            "op": op,
            "root_id": root_id,
            "source": paths.normalise_rel(source),
            "dest_root_id": dest_root_id,
            "destination": paths.normalise_rel(destination) or "/",
        },
        actor,
    )


def computer_browse(settings: Settings, root_id: str) -> dict:
    root = get_root(settings, root_id)
    return {"path": str(root.path), "platform": platform_info.report()["os_name"]}


def _audit(settings: Settings, actor: str, action: str, target: str, outcome: str = "ok", detail: str = "") -> None:
    with db.session(settings) as conn:
        db.audit(conn, actor, action, target[:300], outcome, detail[:300])


def _human(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} TB"


def disk_free(settings: Settings, root_id: str) -> dict:
    root = get_root(settings, root_id)
    try:
        usage = shutil.disk_usage(root.path)
    except OSError as exc:
        raise FileError("unavailable", f"Capacity unavailable: {exc}", 503) from None
    return {"total": usage.total, "used": usage.used, "free": usage.free, "path": str(root.path)}
