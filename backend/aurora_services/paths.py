"""Path safety for every file operation.

Rules:
  * the caller names a *root id*, never an absolute path;
  * relative paths must not be absolute, must not contain NUL, and after
    resolution must stay inside the root (this also defeats symlink escapes);
  * system locations are refused even if they were somehow registered.
"""

from __future__ import annotations

import os
from pathlib import Path

SYSTEM_PREFIXES = (
    "/proc", "/sys", "/dev", "/boot", "/etc", "/usr", "/bin", "/sbin", "/lib",
    "/lib64", "/run", "/var/lib/aurora", "/root",
)


class PathError(ValueError):
    """Raised when a requested path is outside the permitted roots."""


def _is_system_path(path: Path, *, exempt: Path | None = None) -> bool:
    """True for a location the Vault must never expose.

    ``exempt`` is the single carve-out: Aurora mounts approved drives under its
    own mount root (``/mnt/aurora/drives/<drive name>``), and that path can also
    sit inside a data directory, which is on the list below because it holds the
    database, backups and logs. Without the carve-out a mounted drive could not
    be a Vault root at all — which is what used to happen: every mounted USB
    drive was silently filtered out, and any path into it was refused as a
    system path.
    """
    if exempt is not None:
        try:
            root = exempt.resolve()
        except OSError:
            root = exempt
        if path == root or path.is_relative_to(root):
            return False
    resolved = str(path).replace("\\", "/")
    if os.name != "posix":
        return False
    for prefix in SYSTEM_PREFIXES:
        if resolved == prefix or resolved.startswith(prefix + "/"):
            return True
    return False


def normalise_rel(rel: str | None) -> str:
    raw = (rel or "").strip().replace("\\", "/")
    if "\x00" in raw:
        raise PathError("Path contains an invalid character.")
    if raw.startswith("/"):
        raise PathError("Absolute paths are not accepted; use a root id and a relative path.")
    if len(raw) > 4096:
        raise PathError("Path is too long.")
    parts = []
    for part in raw.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            if not parts:
                raise PathError("Path escapes its root.")
            parts.pop()
            continue
        parts.append(part)
    return "/".join(parts)


def safe_path(
    root: Path,
    rel: str | None,
    *,
    must_exist: bool = False,
    exempt: Path | None = None,
) -> Path:
    root_resolved = root.resolve()
    rel_norm = normalise_rel(rel)
    candidate = root_resolved / rel_norm if rel_norm else root_resolved
    try:
        resolved = candidate.resolve(strict=must_exist)
    except FileNotFoundError:
        raise PathError("Path does not exist.") from None
    except OSError:
        raise PathError("Path cannot be resolved.") from None

    if resolved != root_resolved and not resolved.is_relative_to(root_resolved):
        raise PathError("Path escapes its root.")
    if _is_system_path(resolved, exempt=exempt):
        raise PathError("System paths are not available in the Vault.")
    if must_exist and not resolved.exists():
        raise PathError("Path does not exist.")
    return resolved


def is_hidden(rel: str) -> bool:
    return any(part.startswith(".") for part in rel.split("/") if part)


def archive_name_safe(name: str) -> bool:
    return bool(name) and not any(ch in name for ch in ("\x00", "/", "\\")) and name not in {".", ".."}
