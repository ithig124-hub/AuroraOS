"""Wireless updates from GitHub, with an automatic rollback.

The owner checks the public repository for a newer VERSION file, then presses
"Update now". Aurora downloads the repository archive, checks its shape,
snapshots the code that is running, swaps the new files in, and writes a
pending marker. On the next start the running version confirms itself as the
last good version.

If the new version does not answer with its own version number within the
watchdog window, the watchdog restores the snapshot and records the rollback,
so a broken update cannot leave the board offline. No destructive or base-OS
action is taken, and nothing is fetched until the owner asks for a check.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shlex
import shutil
import subprocess
import sys
import tarfile
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

try:
    import pwd
except ImportError:  # Windows dev
    pwd = None  # type: ignore[assignment]

from aurora_api import db
from aurora_api.config import APP_VERSION, AURORA_ROOT as APP_ROOT, Settings
from aurora_services import helper_client

log = logging.getLogger("aurora.updater")

REPO = "ithig124-hub/AuroraOS"
DEFAULT_API = f"https://api.github.com/repos/{REPO}"
DEFAULT_FEED = f"https://raw.githubusercontent.com/{REPO}/main"
DEFAULT_ARCHIVE = f"https://github.com/{REPO}/archive/refs/heads/main.zip"
MAX_DOWNLOAD_BYTES = 120 * 1024 * 1024
ASSET_PREFERENCE = "ODYSSEY-AuroraOS-"
MAX_ARCHIVE_FILES = 20000
DEFAULT_WATCHDOG_TIMEOUT = 45

# Paths the updater owns. SQLite data under AURORA_DATA_DIR is never touched.
MANAGED_PATHS = ("backend", "migrations", "frontend/dist", "VERSION")

STATE_FILE = "state.json"


class UpdateError(RuntimeError):
    def __init__(self, code: str, message: str, status: int = 400, fix: str = "") -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.fix = fix


# One command the owner can run on the Pi for the most common failures.
GITHUB_CHECK_FIX = "curl -sI https://api.github.com/repos/ithig124-hub/AuroraOS/releases/latest"
MANUAL_UPDATE_FIX = "sudo bash deploy/update.sh"
RESTART_FIX = "sudo systemctl restart aurora-api.service"
TERMINAL_UPDATE_FIX = "sudo aurora-update"
PRIVILEGED_UPDATE_FIX = "sudo aurora-update  # or one-time: sudo bash deploy/update.sh (inside the unzipped release folder)"


def _env(name: str, default: str) -> str:
    value = (os.environ.get(name) or "").strip()
    return value or default


def feed_url(settings: Settings | None = None) -> str:
    return _env("AURORA_UPDATE_FEED", DEFAULT_FEED).rstrip("/")


def archive_url(settings: Settings | None = None) -> str:
    return _env("AURORA_UPDATE_ARCHIVE", DEFAULT_ARCHIVE)


def api_url(settings: Settings | None = None) -> str:
    return _env("AURORA_UPDATE_API", DEFAULT_API).rstrip("/")


def token_file(settings: Settings) -> Path:
    return updates_dir(settings) / "github_token"


def saved_token(settings: Settings | None) -> str:
    """Optional GitHub token for a private fork. The public repo needs none."""
    value = (os.environ.get("AURORA_UPDATE_TOKEN") or "").strip()
    if value:
        return value
    if settings is None:
        return ""
    try:
        return token_file(settings).read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def save_token(settings: Settings, token: str) -> None:
    token = (token or "").strip()
    path = token_file(settings)
    if not token:
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(token + "\n", encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def _headers(settings: Settings | None, accept: str = "application/vnd.github+json") -> dict[str, str]:
    headers = {
        "User-Agent": f"Aurora/{APP_VERSION}",
        "Accept": accept,
        "X-GitHub-Api-Version": "2022-11-28",
    }
    token = saved_token(settings)
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def install_root(settings: Settings) -> Path:
    return Path(_env("AURORA_UPDATE_INSTALL_DIR", str(APP_ROOT))).expanduser().resolve()


def updates_dir(settings: Settings) -> Path:
    path = settings.data_dir / "updates"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _parse_version(text: str) -> tuple[int, ...]:
    cleaned = text.strip().lstrip("vV")
    parts = cleaned.split(".")
    if not parts or not all(part.isdigit() for part in parts):
        raise ValueError("version is not numeric")
    return tuple(int(part) for part in parts)


def is_newer(latest: str, current: str) -> bool:
    a, b = _parse_version(latest), _parse_version(current)
    width = max(len(a), len(b))
    a += (0,) * (width - len(a))
    b += (0,) * (width - len(b))
    return a > b


# -- injectable network helpers (tests replace these) ------------------------


def _plain_github_error(exc: Exception) -> str:
    """Turn a GitHub/network failure into a sentence the owner can act on."""
    if isinstance(exc, urllib.error.HTTPError):
        code = exc.code
        remaining = (exc.headers.get("X-RateLimit-Remaining") if exc.headers else None)
        if code == 404:
            return f"GitHub has no published release for {REPO} yet."
        if code in (403, 429) and remaining == "0":
            return "GitHub's public request limit is used up for now. Try again in a few minutes, or add a GitHub token in Update Centre."
        if code in (401, 403):
            return "GitHub refused the request. Check the GitHub token in Update Centre, or clear it for the public repository." if code == 401 else "GitHub refused the request (access denied). The release asset may not be public."
        return f"GitHub answered with HTTP {code}. Try again later."
    if isinstance(exc, urllib.error.URLError) or isinstance(exc, OSError):
        return "Aurora could not reach GitHub. Check the Pi's internet connection and try again."
    return f"GitHub could not be read: {exc}"


def fetch_text(url: str, timeout: float = 15) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": f"Aurora/{APP_VERSION}"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        data = response.read(4096)
    return data.decode("utf-8", errors="replace")


def fetch_json(url: str, headers: dict[str, str] | None = None, timeout: float = 15) -> object:
    request = urllib.request.Request(
        url,
        headers=headers or {"User-Agent": f"Aurora/{APP_VERSION}", "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = response.read(1024 * 1024)
    except Exception as exc:  # noqa: BLE001 - callers translate this into plain words
        raise UpdateError("github_error", _plain_github_error(exc), 502, fix=GITHUB_CHECK_FIX) from None
    try:
        return json.loads(data.decode("utf-8", errors="replace"))
    except (ValueError, UnicodeDecodeError):
        raise UpdateError(
            "invalid_reply",
            "GitHub sent a reply Aurora could not read. Try again later.",
            502,
            fix=GITHUB_CHECK_FIX,
        ) from None


def download_file(
    url: str,
    destination: Path,
    timeout: float = 60,
    headers: dict[str, str] | None = None,
) -> Path:
    request = urllib.request.Request(url, headers=headers or {"User-Agent": f"Aurora/{APP_VERSION}"})
    total = 0
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response, destination.open("wb") as handle:
            while True:
                chunk = response.read(256 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_DOWNLOAD_BYTES:
                    raise UpdateError("too_large", "The update archive is larger than Aurora accepts.", 413)
                handle.write(chunk)
    except UpdateError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise UpdateError(
            "download_failed",
            "Aurora could not download the update from GitHub. " + _plain_github_error(exc),
            502,
            fix=GITHUB_CHECK_FIX,
        ) from None
    return destination


# -- state -------------------------------------------------------------------


def _load_state(settings: Settings) -> dict:
    path = updates_dir(settings) / STATE_FILE
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except (OSError, json.JSONDecodeError):
            pass
    return {"last_good": APP_VERSION, "pending": None, "history": []}


def _save_state(settings: Settings, state: dict) -> None:
    path = updates_dir(settings) / STATE_FILE
    state["history"] = list(state.get("history") or [])[-50:]
    path.write_text(json.dumps(state, indent=2), encoding="utf-8")


def _history(state: dict, action: str, ok: bool, detail: str, version_from: str = "", version_to: str = "") -> None:
    state.setdefault("history", []).append(
        {
            "ts": db.utcnow(),
            "action": action,
            "ok": ok,
            "detail": detail,
            "from": version_from,
            "to": version_to,
        }
    )


# -- check -------------------------------------------------------------------


def pick_asset(assets: object) -> dict | None:
    """Choose the Aurora ZIP attached to a GitHub release."""
    if not isinstance(assets, list):
        return None
    zips = [
        asset
        for asset in assets
        if isinstance(asset, dict)
        and isinstance(asset.get("name"), str)
        and asset["name"].lower().endswith(".zip")
        and isinstance(asset.get("browser_download_url"), str)
    ]
    if not zips:
        return None

    def rank(asset: dict) -> tuple[int, str]:
        name = asset["name"]
        if name.startswith(ASSET_PREFERENCE):
            return (0, name)
        if "aurora" in name.lower():
            return (1, name)
        return (2, name)

    return sorted(zips, key=rank)[0]


def _release_result(
    settings: Settings | None,
    current: str,
    latest_text: str,
    archive: str,
    asset: dict | None,
    release: dict,
    checked_at: str,
) -> dict:
    available = is_newer(latest_text, current)
    return {
        "ok": True,
        "current": current,
        "latest": latest_text,
        "update_available": available,
        "source": f"{api_url(settings)}/releases/latest",
        "archive_url": archive,
        "asset": asset,
        "release": release,
        "repo": REPO,
        "repo_url": f"https://github.com/{REPO}",
        "checked_at": checked_at,
        "message": (
            f"Version {latest_text} is available." if available else "Aurora is up to date."
        ),
    }


def _failed(current: str, checked_at: str, source: str, error: str, fix: str = "") -> dict:
    return {
        "ok": False,
        "current": current,
        "latest": None,
        "update_available": False,
        "source": source,
        "repo": REPO,
        "repo_url": f"https://github.com/{REPO}",
        "checked_at": checked_at,
        "error": error,
        "fix": fix or GITHUB_CHECK_FIX,
    }


def check_update(settings: Settings | None = None) -> dict:
    """Read the latest published GitHub release and its Aurora ZIP asset."""
    current = APP_VERSION
    checked_at = db.utcnow()
    source = f"{api_url(settings)}/releases/latest"
    try:
        payload = fetch_json(source, headers=_headers(settings))
    except UpdateError as exc:
        if exc.code == "github_error" and should_fallback_feed(exc.message):
            return _check_legacy_feed(settings, current, checked_at)
        return _failed(current, checked_at, source, exc.message)
    if not isinstance(payload, dict):
        return _failed(current, checked_at, source, "GitHub sent an unexpected reply. Try again later.")
    if payload.get("message") == "Not Found":
        return _check_legacy_feed(settings, current, checked_at)
    tag = str(payload.get("tag_name") or "").strip()
    try:
        latest = _parse_version(tag)
    except ValueError:
        return _failed(current, checked_at, source, f"The latest GitHub release has an unreadable tag ({tag or 'none'}).")
    latest_text = ".".join(str(part) for part in latest)
    assets = payload.get("assets") or []
    asset = pick_asset(assets)
    if asset is None:
        return _failed(
            current,
            checked_at,
            source,
            f"Release {latest_text} is on GitHub but has no update ZIP attached. Add ODYSSEY-AuroraOS-{latest_text}.zip to the release and check again.",
            fix=GITHUB_CHECK_FIX,
        )
    release = {
        "tag": tag,
        "name": str(payload.get("name") or tag),
        "notes": str(payload.get("body") or "")[:4000],
        "published_at": payload.get("published_at") or payload.get("created_at"),
        "html_url": str(payload.get("html_url") or f"https://github.com/{REPO}/releases"),
        "prerelease": bool(payload.get("prerelease")),
    }
    public_asset = {key: asset.get(key) for key in ("name", "size", "browser_download_url", "url", "content_type", "digest")}
    archive = str(asset["browser_download_url"])
    return _release_result(settings, current, latest_text, archive, public_asset, release, checked_at)


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def verify_archive_digest(archive: Path, digest: str) -> None:
    """Check a downloaded release against the SHA-256 digest GitHub publishes."""
    value = (digest or "").strip().lower()
    if not value:
        return
    if not value.startswith("sha256:"):
        raise UpdateError(
            "checksum_failed",
            "GitHub gave an unsupported checksum for this release. Nothing was changed.",
            502,
            fix=GITHUB_CHECK_FIX,
        )
    expected = value.split(":", 1)[1].strip()
    if len(expected) != 64:
        raise UpdateError(
            "checksum_failed",
            "GitHub gave an incomplete SHA-256 checksum for this release. Nothing was changed.",
            502,
            fix=GITHUB_CHECK_FIX,
        )
    actual = file_sha256(archive)
    if actual != expected:
        raise UpdateError(
            "checksum_failed",
            "The update download did not match its GitHub SHA-256 checksum. Nothing was changed. Try the update again.",
            502,
            fix=GITHUB_CHECK_FIX,
        )


def should_fallback_feed(message: str) -> bool:
    """Only a missing release (404) falls back to the plain VERSION file."""
    return "no published release" in (message or "").lower()


def _check_legacy_feed(settings: Settings | None, current: str, checked_at: str) -> dict:
    """Older layout: VERSION on the main branch plus the branch archive."""
    url = f"{feed_url(settings)}/VERSION"
    try:
        text = fetch_text(url)
        latest = _parse_version(text)
        latest_text = ".".join(str(part) for part in latest)
        return _release_result(
            settings,
            current,
            latest_text,
            archive_url(settings),
            None,
            {
                "tag": latest_text,
                "name": f"Version {latest_text}",
                "notes": "Read from the main branch of the public repository.",
                "published_at": None,
                "html_url": f"https://github.com/{REPO}",
                "prerelease": False,
            },
            checked_at,
        )
    except UpdateError as exc:
        return _failed(current, checked_at, url, exc.message)
    except Exception as exc:  # network, DNS, malformed version
        return _failed(current, checked_at, url, "Could not read the latest version from GitHub: " + _plain_github_error(exc))


# -- archive -----------------------------------------------------------------


def _safe_member(name: str) -> str:
    cleaned = name.replace("\\", "/")
    if cleaned.startswith("/") or ".." in Path(cleaned).parts:
        raise UpdateError("invalid_archive", "The update archive contains an unsafe path.")
    return cleaned


def extract_archive(archive: Path, destination: Path) -> Path:
    """Extract a GitHub zip or tarball into ``destination`` and return the root."""
    if destination.exists():
        shutil.rmtree(destination)
    destination.mkdir(parents=True)
    count = 0
    if zipfile.is_zipfile(archive):
        with zipfile.ZipFile(archive) as zf:
            for info in zf.infolist():
                name = _safe_member(info.filename)
                if name.endswith("/"):
                    continue
                count += 1
                if count > MAX_ARCHIVE_FILES:
                    raise UpdateError("too_large", "The update archive has too many files.")
                target = destination / name
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info) as source, target.open("wb") as out:
                    shutil.copyfileobj(source, out)
    else:
        try:
            with tarfile.open(archive) as tf:
                for member in tf.getmembers():
                    if not member.isfile():
                        continue
                    name = _safe_member(member.name)
                    count += 1
                    if count > MAX_ARCHIVE_FILES:
                        raise UpdateError("too_large", "The update archive has too many files.")
                    target = destination / name
                    target.parent.mkdir(parents=True, exist_ok=True)
                    source = tf.extractfile(member)
                    if source is None:
                        continue
                    with source, target.open("wb") as out:
                        shutil.copyfileobj(source, out)
        except tarfile.TarError as exc:
            raise UpdateError("invalid_archive", f"The download is not a readable zip or tar archive: {exc}") from None
    entries = [entry for entry in destination.iterdir() if entry.is_dir()]
    if len(entries) == 1 and not (destination / "VERSION").exists():
        return entries[0]
    return destination


def validate_source(source: Path, expected_version: str = "") -> str:
    """Check that a staged tree is a runnable Aurora before touching the install."""
    required = ("backend/aurora_api/app.py", "migrations", "VERSION")
    missing = [item for item in required if not (source / item).exists()]
    if missing:
        raise UpdateError("invalid_archive", "The download is not an Aurora release: missing " + ", ".join(missing) + ".")
    try:
        version = (source / "VERSION").read_text(encoding="utf-8").strip()
        _parse_version(version)
    except (OSError, ValueError):
        raise UpdateError("invalid_archive", "The release VERSION file is missing or not a version number.") from None
    if expected_version and version != expected_version:
        raise UpdateError(
            "version_mismatch",
            f"The archive says version {version}, but GitHub reported {expected_version}.",
        )
    if not (source / "frontend" / "dist" / "index.html").exists() and not (source / "frontend" / "package.json").exists():
        raise UpdateError("invalid_archive", "The download has no frontend.")
    return version


# -- snapshot, swap and rollback --------------------------------------------


def snapshot(install: Path, backup: Path) -> list[str]:
    backup.mkdir(parents=True, exist_ok=True)
    copied: list[str] = []
    for relative in MANAGED_PATHS:
        source = install / relative
        if not source.exists():
            continue
        target = backup / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        if source.is_dir():
            shutil.copytree(source, target, symlinks=True)
        else:
            shutil.copy2(source, target)
        copied.append(relative)
    return copied


def restore_snapshot(install: Path, backup: Path) -> list[str]:
    restored: list[str] = []
    for relative in MANAGED_PATHS:
        source = backup / relative
        if not source.exists():
            continue
        target = install / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        if source.is_dir():
            _replace_dir_contents(source, target)
        else:
            if target.is_dir() and not target.is_symlink():
                shutil.rmtree(target)
            shutil.copy2(source, target)
        restored.append(relative)
    return restored


def _replace_dir_contents(source: Path, target: Path) -> None:
    """Make ``target`` hold exactly the files of ``source`` without removing it.

    The service runs as the unprivileged aurora user. /opt/aurora is owned by
    root, so removing /opt/aurora/backend itself fails even when every file
    inside it is writable by the service. Replacing the *contents* keeps the
    directory in place and only needs write access inside the managed folders
    (which deploy/install.sh and deploy/update.sh give the service user).
    """
    if target.exists() and not target.is_dir():
        target.unlink()
    target.mkdir(parents=True, exist_ok=True)
    for child in list(target.iterdir()):
        if child.is_dir() and not child.is_symlink():
            shutil.rmtree(child)
        else:
            child.unlink()
    for child in list(source.iterdir()):
        destination = target / child.name
        if child.is_dir() and not child.is_symlink():
            shutil.copytree(child, destination, symlinks=True)
        else:
            shutil.copy2(child, destination, follow_symlinks=False)


def _swap_in(install: Path, staged: Path, backup: Path | None = None) -> list[str]:
    replaced: list[str] = []
    for relative in MANAGED_PATHS:
        source = staged / relative
        if not source.exists():
            continue
        target = install / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        if source.is_dir():
            _replace_dir_contents(source, target)
        else:
            if target.is_dir() and not target.is_symlink():
                # A file replaced a directory; this only needs the managed
                # folder parent, which the network install owns.
                shutil.rmtree(target)
            shutil.copy2(source, target)
        replaced.append(relative)
    return replaced


def _plain_restart_error(raw: str) -> str:
    text = (raw or "").strip()
    lowered = text.lower()
    if "password is required" in lowered or "terminal is required" in lowered:
        return "The service user is not allowed to restart Aurora with sudo. The rule /etc/sudoers.d/aurora-update is missing or wrong."
    if "not allowed" in lowered or "not permitted" in lowered or "sudoers" in lowered:
        return "The service user is not allowed to restart Aurora with sudo. The rule /etc/sudoers.d/aurora-update is missing or wrong."
    if "not found" in lowered or "no such file" in lowered:
        return "sudo or systemctl is not installed on this Pi, so Aurora cannot restart its own service."
    return text or "The restart command failed."


def _run(cmd: list[str], timeout: float = 15) -> tuple[int, str]:
    """Run a command and return (exit code, short error text). Never raises."""
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError:
        return 127, f"{cmd[0]} is not installed"
    except subprocess.TimeoutExpired:
        return 124, f"{cmd[0]} did not answer within {int(timeout)} seconds"
    except OSError as exc:
        return 126, str(exc)
    output = (proc.stderr or proc.stdout or "").strip()
    if len(output) > 400:
        output = output[:400] + "..."
    return proc.returncode, output


def restart_command() -> str:
    return (os.environ.get("AURORA_UPDATE_RESTART_CMD") or "").strip()


def restart_readiness() -> dict:
    """Check whether the service can really ask systemd to restart Aurora.

    This is a read-only probe (sudo -n -l, which lists permission without
    running anything). It catches the three Pi failures that used to look like
    "the update did nothing": sudo missing, the sudoers rule missing or not
    active, and no restart command configured at all.
    """
    command = restart_command()
    info: dict = {
        "configured": bool(command),
        "command": command,
        "sudo_present": bool(shutil.which("sudo")),
        "ready": False,
        "reason": "",
        "fix": "",
        "detail": "",
    }
    if not command:
        info["reason"] = "Aurora does not know how to restart its own service on this machine (AURORA_UPDATE_RESTART_CMD is not set)."
        info["fix"] = "sudo bash deploy/update.sh  # run from the unzipped Aurora folder"
        return info
    try:
        tokens = shlex.split(command)
    except ValueError:
        tokens = []
    if not tokens:
        info["reason"] = "The restart command is empty or malformed."
        info["fix"] = MANUAL_UPDATE_FIX
        return info
    if tokens[0] == "sudo":
        if not info["sudo_present"]:
            info["reason"] = "sudo is not installed on this Pi, so Aurora cannot ask systemd to restart its own service."
            info["fix"] = "apt-get install -y sudo  # as root, then: sudo systemctl restart aurora-api.service"
            return info
        index = 1
        while index < len(tokens) and tokens[index].startswith("-"):
            index += 1
        target = tokens[index:]
        if not target:
            info["reason"] = "The restart command has no systemctl command after sudo."
            info["fix"] = MANUAL_UPDATE_FIX
            return info
        code, message = _run(["sudo", "-n", "-l", *target], timeout=8)
        if code != 0:
            info["reason"] = _plain_restart_error(message or f"sudo -n -l exited with code {code}")
            info["fix"] = "sudo bash deploy/update.sh  # run from the unzipped Aurora folder"
            info["detail"] = f"sudo -n -l exited {code}: {message}"[:300]
            return info
        info["ready"] = True
        info["detail"] = "sudo allows: " + " ".join(target)
        return info
    executable = tokens[0]
    if not (shutil.which(executable) or Path(executable).exists()):
        info["reason"] = f"The restart command cannot be found: {executable}"
        info["fix"] = RESTART_FIX
        return info
    info["ready"] = True
    info["detail"] = command
    return info


def _request_restart() -> dict:
    """Ask the service manager to restart Aurora when one is configured.

    The command is run synchronously so a refused sudo rule is reported as a
    failure instead of being mistaken for a queued restart.
    """
    command = restart_command()
    if not command:
        return {
            "requested": False,
            "detail": "No restart command configured (AURORA_UPDATE_RESTART_CMD).",
            "fix": MANUAL_UPDATE_FIX,
        }
    if command.startswith("systemctl"):
        # The service runs as the unprivileged aurora user, so it needs the
        # narrow sudo rule that deploy/install.sh writes.
        command = "sudo -n /usr/bin/systemctl --no-block restart aurora-api.service"
    try:
        tokens = shlex.split(command)
    except ValueError:
        return {"requested": False, "detail": "The restart command is malformed.", "fix": RESTART_FIX}
    code, message = _run(tokens, timeout=15)
    if code != 0:
        plain = _plain_restart_error(message or f"exit code {code}")
        return {"requested": False, "detail": plain, "raw": message[:300], "fix": RESTART_FIX}
    return {"requested": True, "detail": command}


def install_writability(settings: Settings) -> list[dict]:
    """Report which managed paths the service user can replace."""
    install = install_root(settings)
    checks: list[dict] = []
    for relative in MANAGED_PATHS:
        path = install / relative
        if not path.exists():
            checks.append({"path": str(path), "exists": False, "writable": False})
            continue
        writable = os.access(path, os.W_OK | (os.X_OK if path.is_dir() else 0))
        checks.append({"path": str(path), "exists": True, "writable": writable})
    return checks


def _systemctl_bin() -> str:
    override = (os.environ.get("AURORA_UPDATE_SYSTEMCTL_BIN") or "").strip()
    if override:
        return override
    found = shutil.which("systemctl") or "/usr/bin/systemctl"
    return os.path.realpath(found) or found


def helper_restart_command() -> str:
    override = (os.environ.get("AURORA_UPDATE_HELPER_RESTART_CMD") or "").strip()
    if override:
        return override
    return f"sudo -n {_systemctl_bin()} --no-block restart aurora-helper.service"


def privileged_readiness(settings: Settings | None = None) -> dict:
    """Can Update Centre replace the helper, units and deploy scripts too?

    The app files belong to the aurora user, but the helper and units belong to
    root. The installed helper reports whether it knows the update.apply
    operation. A helper from 1.0.13 and older does not, so Update Centre must
    stop instead of silently leaving old helper files behind.
    """
    info: dict = {
        "configured": False,
        "ready": False,
        "helper_version": "",
        "reason": "",
        "fix": PRIVILEGED_UPDATE_FIX,
        "detail": "",
    }
    if settings is None:
        info["reason"] = "Aurora has no settings for the privileged helper probe."
        return info
    if not helper_client.available():
        info["reason"] = "The Aurora privileged helper is not running, so Update Centre cannot replace the helper and systemd units."
        return info
    info["configured"] = True
    reply = helper_client.call(settings, {"action": "helper.info"}, timeout=3)
    if not isinstance(reply, dict) or not reply.get("ok"):
        error = reply.get("error") if isinstance(reply, dict) else None
        message = str(error.get("message") if isinstance(error, dict) else "The helper did not answer.")
        info["reason"] = f"The Aurora privileged helper could not be asked about updates: {message}"
        return info
    result = reply.get("result") or {}
    if not isinstance(result, dict):
        info["reason"] = "The Aurora privileged helper sent an unexpected reply."
        return info
    info["helper_version"] = str(result.get("version") or "")
    capabilities = result.get("capabilities") or []
    if result.get("privilegedUpdate") is True and "update.apply" in capabilities:
        info["ready"] = True
        info["detail"] = f"Helper {info['helper_version'] or 'unknown'} can install helper and systemd unit changes."
        info["fix"] = ""
        return info
    info["reason"] = (
        f"The installed helper (version {info['helper_version'] or 'older than 1.0.14'}) cannot install "
        "helper and systemd unit changes, so Update Centre would leave the old helper behind."
    )
    return info


def _request_helper_restart() -> dict:
    command = helper_restart_command()
    try:
        tokens = shlex.split(command)
    except ValueError:
        return {"requested": False, "detail": "The helper restart command is malformed.", "fix": PRIVILEGED_UPDATE_FIX}
    code, message = _run(tokens, timeout=15)
    if code != 0:
        plain = _plain_restart_error(message or f"exit code {code}")
        return {"requested": False, "detail": plain, "raw": message[:300], "fix": PRIVILEGED_UPDATE_FIX}
    return {"requested": True, "detail": command}


def _helper_apply_privileged(settings: Settings, source: Path, version: str) -> dict:
    reply = helper_client.call(
        settings,
        {"action": "update.apply", "params": {"staging": str(source), "version": version}},
        timeout=120,
    )
    if not isinstance(reply, dict) or not reply.get("ok"):
        error = reply.get("error") if isinstance(reply, dict) else None
        if isinstance(error, dict):
            message = str(error.get("message") or "The privileged helper refused the update.")
        else:
            message = str(error or "The privileged helper refused the update.")
        raise UpdateError("privileged_update_failed", message, 500, fix=TERMINAL_UPDATE_FIX)
    result = reply.get("result") or {}
    if not isinstance(result, dict) or not result.get("backup"):
        raise UpdateError(
            "privileged_update_failed",
            "The privileged helper returned an unexpected reply. Nothing else was changed.",
            500,
            fix=TERMINAL_UPDATE_FIX,
        )
    return result


def _wait_for_helper_version(
    settings: Settings,
    expected: str,
    *,
    timeout: float = 20.0,
    interval: float = 0.5,
    info_fn=None,
    sleep=time.sleep,
) -> dict:
    probe = info_fn or (lambda: helper_client.call(settings, {"action": "helper.info"}, timeout=2))
    deadline = time.time() + max(0.0, timeout)
    last = ""
    reply: dict = {}
    while True:
        reply = probe()
        if isinstance(reply, dict) and reply.get("ok"):
            result = reply.get("result") or {}
            last = str(result.get("version") or "") if isinstance(result, dict) else ""
            if last == expected:
                return {"ok": True, "version": last}
        if time.time() >= deadline:
            break
        sleep(interval)
    return {
        "ok": False,
        "version": last,
        "detail": f"The helper answered version '{last or 'none'}' instead of {expected} after {int(timeout)} seconds.",
    }


def _rollback_privileged(settings: Settings, backup_id: str = "", *, reason: str = "") -> dict:
    """Put the previous root-owned helper, units and deploy scripts back."""
    override = (os.environ.get("AURORA_UPDATE_PRIV_ROLLBACK_CMD") or "").strip()
    if override:
        try:
            tokens = shlex.split(override)
        except ValueError:
            tokens = []
    else:
        script = "/usr/local/sbin/aurora-privileged-rollback"
        tokens = ["sudo", "-n", script]
        if backup_id:
            tokens.append(backup_id)
    script_error = ""
    if tokens:
        code, message = _run(tokens, timeout=60)
        if code == 0:
            return {
                "rolled_back": True,
                "via": "rollback-script",
                "detail": f"Restored the previous helper and systemd units from backup {backup_id or '(pending)'}.",
            }
        script_error = message or f"rollback command exited {code}"
    reply = helper_client.call(
        settings,
        {"action": "update.rollback", "params": {"backup": backup_id} if backup_id else {}},
        timeout=120,
    )
    if isinstance(reply, dict) and reply.get("ok"):
        result = reply.get("result") or {}
        if isinstance(result, dict) and result.get("rolled_back") is False and not backup_id:
            return {"rolled_back": False, "detail": str(result.get("detail") or "There was no privileged backup to restore.")}
        restart = _request_helper_restart()
        detail = f"Restored the previous helper and systemd units from backup {backup_id or '(pending)'}."
        if not restart.get("requested"):
            detail += f" The helper restart also failed: {restart.get('detail')}"
        return {"rolled_back": True, "via": "helper", "detail": detail}
    error = reply.get("error") if isinstance(reply, dict) else None
    helper_error = str(error.get("message") if isinstance(error, dict) else error or "The helper did not restore the backup.")
    detail = helper_error
    if script_error:
        detail += f" (rollback command: {script_error})"
    return {
        "rolled_back": False,
        "detail": detail,
        "fix": f"sudo /usr/local/sbin/aurora-privileged-rollback {backup_id}".strip(),
    }


def _check_can_apply(settings: Settings) -> None:
    readiness = restart_readiness()
    if not readiness.get("ready"):
        raise UpdateError(
            "restart_unavailable",
            "Aurora cannot restart itself on this Pi, so the new version would not start. Nothing was changed. "
            f"Cause: {readiness.get('reason')}",
            409,
            fix=readiness.get("fix") or MANUAL_UPDATE_FIX,
        )
    privileged = privileged_readiness(settings)
    if not privileged.get("ready"):
        raise UpdateError(
            "privileged_update_unavailable",
            "Update Centre cannot replace the privileged helper and systemd units on this Pi, so it stopped before changing anything. "
            f"Cause: {privileged.get('reason')}",
            409,
            fix=privileged.get("fix") or PRIVILEGED_UPDATE_FIX,
        )
    blocked = [item["path"] for item in install_writability(settings) if item["exists"] and not item["writable"]]
    if blocked:
        user = current_user()
        fix = (
            f"sudo chown -R {user}:{user} "
            + " ".join(blocked)
        )
        raise UpdateError(
            "permission_denied",
            "Aurora cannot write the new files into " + ", ".join(blocked)
            + f". The service user '{user}' must own those folders. Nothing was changed.",
            500,
            fix=fix,
        )
    if not os.access(settings.data_dir, os.W_OK):
        raise UpdateError(
            "permission_denied",
            f"Aurora cannot write its update folder inside {settings.data_dir}. Nothing was changed.",
            500,
            fix=f"sudo chown -R {current_user()}:{current_user()} {settings.data_dir}",
        )


def apply_update(
    settings: Settings,
    actor: str,
    *,
    confirm: bool = False,
    expected_version: str = "",
    spawn_watchdog: bool = True,
) -> dict:
    if not confirm:
        raise UpdateError("confirmation_required", "Applying an update must be confirmed.")
    existing = _load_state(settings)
    if existing.get("pending"):
        raise UpdateError(
            "update_pending",
            "An earlier update is still waiting to start. Restart Aurora or roll it back before applying another.",
            409,
        )
    info = check_update(settings)
    if not info.get("ok"):
        raise UpdateError("check_failed", info.get("error") or "GitHub could not be reached.", 502)
    if not info["update_available"]:
        raise UpdateError("up_to_date", f"Aurora is already on version {info['current']}.")
    if expected_version and info["latest"] != expected_version:
        raise UpdateError(
            "version_changed",
            f"GitHub now reports version {info['latest']} instead of {expected_version}. Check again before updating.",
        )
    # Prove the service can restart itself and write the files before anything
    # is downloaded or replaced. A failure here leaves the install untouched.
    _check_can_apply(settings)
    root = updates_dir(settings)
    install = install_root(settings)
    stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
    work = root / "work" / stamp
    work.mkdir(parents=True, exist_ok=True)
    archive = work / "release"
    download_headers = {"User-Agent": f"Aurora/{APP_VERSION}"}
    if saved_token(settings):
        # A private repository needs the API asset URL and the token.
        asset = info.get("asset") or {}
        asset_url = asset.get("url") if isinstance(asset, dict) else ""
        download_headers.update(_headers(settings, accept="application/octet-stream"))
        download_file(asset_url or info["archive_url"], archive, headers=download_headers)
    else:
        download_file(info["archive_url"], archive, headers=download_headers)
    asset = info.get("asset") or {}
    if isinstance(asset, dict):
        verify_archive_digest(archive, str(asset.get("digest") or ""))
    source = extract_archive(archive, work / "extracted")

    # Read the staged version before validation, since validate_source compares it.
    staged_version = ""
    version_file = source / "VERSION"
    if version_file.exists():
        staged_version = version_file.read_text(encoding="utf-8", errors="replace").strip()
    if staged_version != info["latest"]:
        raise UpdateError(
            "version_mismatch",
            f"The archive says version {staged_version or 'unknown'}, but GitHub reported {info['latest']}.",
        )
    validate_source(source, info["latest"])

    backup = root / "backups" / f"{info['current']}-{stamp}"
    snapshot(install, backup)
    # The watchdog runs from the snapshot's backend, not from the new code: if
    # the new backend cannot even be imported, the old working updater still
    # restores the snapshot instead of crashing on import.
    watchdog_backend = backup / "backend" if spawn_watchdog else None
    replaced: list[str] = []
    try:
        replaced = _swap_in(install, source, backup)
    except Exception as exc:  # noqa: BLE001 - always restore what was replaced
        try:
            restore_snapshot(install, backup)
        except Exception as restore_exc:  # noqa: BLE001
            log.exception("could not restore snapshot after swap failure: %s", restore_exc)
        state = _load_state(settings)
        _history(
            state,
            "update_failed",
            False,
            f"Could not replace the installed files: {exc}. Previous files restored.",
            info["current"],
            staged_version,
        )
        _save_state(settings, state)
        raise UpdateError(
            "swap_failed",
            f"Aurora could not replace the installed files: {exc}. The previous version is still in place.",
            500,
            fix=MANUAL_UPDATE_FIX,
        ) from None

    state = _load_state(settings)
    state["pending"] = {
        "from": info["current"],
        "to": staged_version,
        "backup": str(backup),
        "started_at": db.utcnow(),
        "actor": actor,
        "privileged_backup": None,
    }
    _save_state(settings, state)

    def fail_and_restore(code: str, message: str, fix: str, history_detail: str) -> UpdateError:
        try:
            restore_snapshot(install, backup)
        except Exception as exc:  # noqa: BLE001
            log.exception("could not restore snapshot after %s: %s", code, exc)
        current_state = _load_state(settings)
        current_state["pending"] = None
        _history(current_state, "update_failed", False, history_detail, info["current"], staged_version)
        _save_state(settings, current_state)
        with db.session(settings) as conn:
            db.audit(conn, actor, "updates.apply", f"{info['current']}->{staged_version}", "error", history_detail[:300])
        return UpdateError(code, message, 500, fix=fix)

    # Replace the root-owned helper, systemd units, deploy scripts and update
    # commands too. The staged release was checked against the GitHub digest.
    try:
        privileged = _helper_apply_privileged(settings, source, staged_version)
    except Exception as exc:  # noqa: BLE001 - keep the old install untouched
        detail = exc.message if isinstance(exc, UpdateError) else str(exc)
        cleanup = _rollback_privileged(settings, "", reason="Privileged update failed")
        extra = ""
        if cleanup.get("rolled_back"):
            extra = " A partly applied helper change was also rolled back."
        raise fail_and_restore(
            "privileged_update_failed",
            f"Aurora could not apply the helper and systemd unit changes: {detail} The previous version is still in place.{extra}",
            TERMINAL_UPDATE_FIX,
            f"Privileged files failed: {detail} Previous app files restored.",
        ) from None

    priv_backup = str(privileged.get("backup") or "")
    state = _load_state(settings)
    if isinstance(state.get("pending"), dict):
        state["pending"]["privileged_backup"] = priv_backup
        _save_state(settings, state)

    # Restart the helper so the new helper code answers, then prove its version.
    helper_restart = _request_helper_restart()
    if helper_restart.get("requested"):
        helper_wait = _wait_for_helper_version(settings, staged_version)
    else:
        helper_wait = {
            "ok": False,
            "detail": helper_restart.get("detail") or "The helper restart command failed.",
        }
    if not helper_wait.get("ok"):
        priv_rollback = _rollback_privileged(settings, priv_backup, reason="New helper did not start")
        message = (
            "Aurora installed the new files, but the new helper could not be started: "
            f"{helper_wait.get('detail') or helper_restart.get('detail') or 'unknown error'}. "
        )
        fix = TERMINAL_UPDATE_FIX
        if priv_rollback.get("rolled_back"):
            message += "The previous helper, systemd units and app files were restored."
        else:
            message += (
                "The helper files could not be restored automatically: "
                f"{priv_rollback.get('detail')} Run: {priv_rollback.get('fix')}. The app files were restored."
            )
            fix = str(priv_rollback.get("fix") or fix)
        raise fail_and_restore(
            "helper_restart_failed",
            message,
            fix,
            f"Helper restart failed: {helper_wait.get('detail') or helper_restart.get('detail')}; privileged restore: {priv_rollback.get('rolled_back')}; app files restored.",
        )

    # The watchdog is started before the restart so a fast restart cannot stop
    # the old process before the watcher exists.
    watchdog_spawned = False
    if spawn_watchdog:
        watchdog_spawned = spawn_watchdog_process(
            settings, staged_version, int(settings.bind_port), backend_dir=watchdog_backend
        )
    restart = _request_restart()
    if not restart.get("requested"):
        # The restart command itself failed (usually a missing sudo rule). The
        # old process is still running the old version, so put the old files
        # back and clear the pending marker: nothing half-applied is left.
        priv_rollback = _rollback_privileged(settings, priv_backup, reason="API restart failed")
        message = (
            "Aurora put the new files in place but could not restart itself: "
            f"{restart.get('detail')} The previous version was restored and is still running."
        )
        fix = str(restart.get("fix") or RESTART_FIX)
        if priv_rollback.get("rolled_back"):
            message += " The previous helper and systemd units were also restored."
        else:
            message += (
                " The helper files could not be restored automatically: "
                f"{priv_rollback.get('detail')} Run: {priv_rollback.get('fix')}."
            )
            fix = str(priv_rollback.get("fix") or fix)
        raise fail_and_restore(
            "restart_failed",
            message,
            fix,
            f"Restart failed: {restart.get('detail')}; privileged restore: {priv_rollback.get('rolled_back')}; app files restored; running version {info['current']}.",
        )

    state = _load_state(settings)
    _history(
        state,
        "update_applied",
        True,
        f"Files replaced: {', '.join(replaced)}; helper, units and scripts installed (backup {priv_backup})",
        info["current"],
        staged_version,
    )
    _save_state(settings, state)
    with db.session(settings) as conn:
        db.audit(
            conn,
            actor,
            "updates.apply",
            f"{info['current']}->{staged_version}",
            "ok",
            f"{', '.join(replaced)}; privileged backup {priv_backup}",
        )
        db.insert_notification(
            conn,
            "info",
            f"Update {staged_version} installed",
            "Aurora swapped the app files, helper, systemd units and update scripts. The service is restarting and will roll back by itself if the new version does not start.",
            source="updater",
        )
    return {
        "ok": True,
        "from": info["current"],
        "to": staged_version,
        "replaced": replaced,
        "backup": str(backup),
        "privileged": privileged,
        "helper_restart": helper_restart,
        "restart": restart,
        "watchdog": watchdog_spawned,
        "note": (
            "The new version, helper, systemd units and update scripts are installed. "
            "A watchdog is watching for the new version to answer; if it does not start, "
            "the previous app, helper and unit files are restored automatically."
        ),
    }


def confirm_version(settings: Settings, version: str) -> dict:
    """Mark ``version`` as started and good. Used by the watchdog's health read."""
    state = _load_state(settings)
    pending = state.get("pending")
    if not pending:
        if state.get("last_good") != version:
            state["last_good"] = version
            _save_state(settings, state)
        return {"confirmed": False, "pending": None}
    if version != pending.get("to"):
        return {"confirmed": False, "pending": pending}
    if pending.get("privileged_backup"):
        try:
            helper_client.call(
                settings,
                {"action": "update.confirm", "params": {"backup": str(pending.get("privileged_backup"))}},
                timeout=5,
            )
        except Exception as exc:  # noqa: BLE001 - confirmation must still succeed
            log.warning("could not clear the privileged update marker: %s", exc)
    state["last_good"] = version
    state["pending"] = None
    _history(state, "update_confirmed", True, f"Version {version} started and answered.", pending.get("from", ""), version)
    _save_state(settings, state)
    log.info("update %s confirmed as the last good version", version)
    return {"confirmed": True, "pending": pending}


def confirm_startup(settings: Settings) -> dict:
    """Called on startup: the running version proves it started, so keep it."""
    return confirm_version(settings, APP_VERSION)


def rollback(settings: Settings, reason: str, actor: str = "system") -> dict:
    state = _load_state(settings)
    pending = state.get("pending")
    if not pending:
        return {"ok": False, "rolled_back": False, "detail": "There is no pending update to roll back."}
    backup = Path(pending.get("backup") or "")
    if not backup.is_dir():
        _history(state, "rollback_failed", False, f"Backup folder is missing: {backup}", pending.get("to", ""), pending.get("from", ""))
        _save_state(settings, state)
        raise UpdateError("backup_missing", "The previous version's backup folder is missing.", 500)
    install = install_root(settings)
    restored = restore_snapshot(install, backup)
    privileged: dict | None = None
    if pending.get("privileged_backup"):
        privileged = _rollback_privileged(settings, str(pending.get("privileged_backup")), reason=reason)
    state["pending"] = None
    state["last_good"] = pending.get("from")
    restart = _request_restart()
    detail = f"{reason} Restored: {', '.join(restored)}"
    if privileged is not None:
        if privileged.get("rolled_back"):
            detail += f" Helper files restored from backup {pending.get('privileged_backup')}."
        else:
            detail += (
                f" Could not restore the helper files: {privileged.get('detail')} "
                f"Run: {privileged.get('fix')}."
            )
    if not restart.get("requested"):
        detail += f" Restart after rollback also failed: {restart.get('detail')} Run: {RESTART_FIX}"
    _history(state, "rollback", True, detail, pending.get("to", ""), pending.get("from", ""))
    _save_state(settings, state)
    log.warning("update rolled back to %s: %s", pending.get("from"), reason)
    with db.session(settings) as conn:
        db.audit(conn, actor, "updates.rollback", f"{pending.get('to')}->{pending.get('from')}", "ok", reason[:300])
        db.insert_notification(
            conn,
            "warning",
            "Update rolled back",
            f"{reason} Aurora is back on version {pending.get('from')}."
            + (" The previous helper and units were restored too." if privileged and privileged.get("rolled_back") else ""),
            source="updater",
        )
    return {
        "ok": True,
        "rolled_back": True,
        "from": pending.get("to"),
        "to": pending.get("from"),
        "reason": reason,
        "privileged": privileged,
    }


# -- watchdog ----------------------------------------------------------------


def http_health_version(url: str) -> str | None:
    try:
        request = urllib.request.Request(url, headers={"Accept": "application/json"})
        with urllib.request.urlopen(request, timeout=3) as response:
            data = json.loads(response.read(4096).decode("utf-8", errors="replace"))
        return str(data.get("version")) if data.get("version") else None
    except Exception:  # noqa: BLE001 - an unreachable service is the signal to roll back
        return None


def wait_for_version(
    settings: Settings,
    expected: str,
    health_url: str,
    *,
    timeout: float = DEFAULT_WATCHDOG_TIMEOUT,
    interval: float = 2.0,
    health_check=None,
    sleep=time.sleep,
) -> dict:
    """Wait for the new version to answer, and roll back when it does not."""
    check = health_check or http_health_version
    deadline = time.time() + max(0.0, timeout)
    last = None
    while True:
        last = check(health_url)
        if last == expected:
            state = _load_state(settings)
            if state.get("pending"):
                return {"ok": True, "action": "confirmed", **confirm_version(settings, expected)}
            return {"ok": True, "action": "already_confirmed", "version": last}
        if time.time() >= deadline:
            break
        sleep(interval)
    reason = f"Version {expected} did not start within {int(timeout)} seconds (last answer: {last or 'none'})."
    current = _load_state(settings).get("pending", {}) or {}
    old = current.get("from")
    if last and old and last == old:
        reason += " The old version is still answering, so the restart did not happen."
    result = rollback(settings, reason, actor="watchdog")
    return {"ok": True, "action": "rolled_back", **result}


def spawn_watchdog_process(
    settings: Settings,
    expected: str,
    port: int,
    backend_dir: Path | None = None,
) -> bool:
    """Start the watchdog in its own process so it survives a restart."""
    watchdog_dir = updates_dir(settings)
    log_path = watchdog_dir / "watchdog.log"
    env = os.environ.copy()
    env["AURORA_DATA_DIR"] = str(settings.data_dir)
    env["AURORA_UPDATE_INSTALL_DIR"] = str(install_root(settings))
    backend = str(backend_dir or (APP_ROOT / "backend"))
    env["PYTHONPATH"] = backend + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    timeout = int(_env("AURORA_UPDATE_WATCHDOG_TIMEOUT", str(DEFAULT_WATCHDOG_TIMEOUT)))
    command = [
        sys.executable,
        "-m",
        "aurora_services.updater",
        "watchdog",
        "--expected",
        expected,
        "--health-url",
        f"http://127.0.0.1:{port}/api/health",
        "--timeout",
        str(timeout),
    ]
    try:
        with log_path.open("ab") as handle:
            subprocess.Popen(command, env=env, stdout=handle, stderr=handle, start_new_session=True)
        return True
    except OSError as exc:
        log.warning("could not start update watchdog: %s", exc)
        return False


def current_user() -> str:
    if pwd is not None:
        try:
            return pwd.getpwuid(os.getuid()).pw_name
        except KeyError:
            pass
    return os.environ.get("USER") or os.environ.get("USERNAME") or str(os.getuid())


def _owner_name(path: Path) -> str:
    try:
        info = path.stat()
    except OSError:
        return "missing"
    if pwd is not None:
        try:
            return pwd.getpwuid(info.st_uid).pw_name
        except KeyError:
            pass
    return str(info.st_uid)


def disk_version(settings: Settings) -> str:
    """The VERSION file currently installed under the install root."""
    try:
        return (install_root(settings) / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _last_error(history: list[dict]) -> dict | None:
    """The newest history entry that names a failure or a rollback."""
    for entry in history:
        if not entry.get("ok") or entry.get("action") in ("rollback", "rollback_failed", "update_failed"):
            return entry
    return None


def status(settings: Settings) -> dict:
    state = _load_state(settings)
    history = list(reversed(state.get("history") or []))
    readiness = restart_readiness()
    privileged = privileged_readiness(settings)
    last_error = _last_error(history)
    return {
        "current": APP_VERSION,
        "disk_version": disk_version(settings),
        "last_good": state.get("last_good") or APP_VERSION,
        "pending": state.get("pending"),
        "history": history[:20],
        "repo": REPO,
        "repo_url": f"https://github.com/{REPO}",
        "releases_url": f"https://github.com/{REPO}/releases",
        "feed": feed_url(settings),
        "api": api_url(settings),
        "install_dir": str(install_root(settings)),
        "restart_configured": readiness["configured"],
        "restart": readiness,
        "restart_ready": readiness["ready"],
        "privileged": privileged,
        "privileged_ready": privileged["ready"],
        "last_error": (
            {
                "ts": last_error.get("ts"),
                "action": last_error.get("action"),
                "detail": last_error.get("detail"),
                "from": last_error.get("from"),
                "to": last_error.get("to"),
            }
            if last_error
            else None
        ),
        "token_configured": bool(saved_token(settings)),
    }


def _health_payload(url: str) -> dict:
    try:
        request = urllib.request.Request(url, headers={"Accept": "application/json"})
        with urllib.request.urlopen(request, timeout=3) as response:
            data = json.loads(response.read(8192).decode("utf-8", errors="replace"))
        return data if isinstance(data, dict) else {"error": "unexpected reply"}
    except Exception as exc:  # noqa: BLE001 - diagnostics report what happened
        return {"error": str(exc)}


def diagnostics(settings: Settings) -> dict:
    """Everything needed to explain an update failure, as data and as text."""
    install = install_root(settings)
    state = _load_state(settings)
    history = list(reversed(state.get("history") or []))[:10]
    last_error_entry = _last_error(history)
    readiness = restart_readiness()
    privileged = privileged_readiness(settings)
    disk = disk_version(settings)
    health_url = f"http://127.0.0.1:{settings.bind_port}/api/health"
    health = _health_payload(health_url)
    user = current_user()

    permissions = []
    for item in install_writability(settings):
        permissions.append(
            {
                "path": item["path"],
                "exists": item["exists"],
                "writable": item["writable"],
                "owner": _owner_name(Path(item["path"])),
            }
        )
    permissions_ok = all(p["writable"] for p in permissions)

    service: dict = {"state": "unknown", "started": "", "pid": "", "restarts": "", "exec_status": "", "no_new_privileges": "", "dropins": ""}
    if shutil.which("systemctl"):
        code, active = _run(["systemctl", "is-active", "aurora-api.service"], timeout=5)
        service["state"] = active or ("active" if code == 0 else "unknown")
        for key, prop in (
            ("started", "ActiveEnterTimestamp"),
            ("pid", "MainPID"),
            ("restarts", "NRestarts"),
            ("exec_status", "ExecMainStatus"),
            ("no_new_privileges", "NoNewPrivileges"),
            ("dropins", "DropInPaths"),
        ):
            _, value = _run(["systemctl", "show", "-p", prop, "--value", "aurora-api.service"], timeout=5)
            service[key] = value
    else:
        service["state"] = "systemctl not available (not a systemd install)"

    listeners = ""
    if shutil.which("ss"):
        _, listeners = _run(["ss", "-ltnH", f"sport = :{settings.bind_port}"], timeout=5)
    elif shutil.which("netstat"):
        _, table = _run(["netstat", "-ltn"], timeout=5)
        listeners = "\n".join(line for line in table.splitlines() if f":{settings.bind_port} " in line)

    watchdog_path = updates_dir(settings) / "watchdog.log"
    watchdog_log = ""
    try:
        lines = watchdog_path.read_text(encoding="utf-8", errors="replace").splitlines()[-12:]
        watchdog_log = "\n".join(line[:300] for line in lines)
    except OSError:
        pass

    data_dir_ok = os.access(settings.data_dir, os.W_OK)
    last_error_text = ""
    if last_error_entry:
        last_error_text = f"{last_error_entry.get('action')} ({last_error_entry.get('ts')}): {last_error_entry.get('detail')}"

    running_version = str(health.get("version") or "") if "version" in health else APP_VERSION
    lines = [
        "Aurora update diagnostics",
        f"Generated (UTC): {db.utcnow()}",
        f"Aurora running version: {APP_VERSION}",
        f"Version file on disk: {disk or 'missing'} (match: {'yes' if disk == APP_VERSION else 'NO'})",
        f"Health endpoint: {health_url} -> "
        + (f"version {health.get('version')}, bundle {(health.get('build') or {}).get('bundle')}" if "version" in health else f"no answer ({health.get('error')})"),
        f"Last good version: {state.get('last_good') or APP_VERSION}",
        f"Pending update: {state.get('pending') or 'none'}",
        f"Install folder: {install}",
        f"Running as: {user} (uid {os.getuid()})",
        f"Data folder: {settings.data_dir} (owner {_owner_name(settings.data_dir)}, writable: {'yes' if data_dir_ok else 'NO'})",
        f"Service state: {service.get('state')} (pid {service.get('pid') or '?'}, started {service.get('started') or '?'}, restarts {service.get('restarts') or '?'}, last exit {service.get('exec_status') or '?'})",
        f"NoNewPrivileges: {service.get('no_new_privileges') or 'unknown (must be no for wireless restart)'}",
        f"Service drop-ins: {service.get('dropins') or 'none'}",
        f"Listeners on port {settings.bind_port}: {listeners or 'none reported'}",
        f"Restart configured: {'yes' if readiness.get('configured') else 'no'}",
        f"Restart command: {readiness.get('command') or '(none)'}",
        f"Restart ready: {'yes' if readiness.get('ready') else 'NO'}",
        f"Privileged update ready: {'yes' if privileged.get('ready') else 'NO'}",
        f"Helper version: {privileged.get('helper_version') or 'unknown'}",
    ]
    if not readiness.get("ready"):
        lines.append(f"Restart cause: {readiness.get('reason')}")
        lines.append(f"Fix command: {readiness.get('fix')}")
    if not privileged.get("ready"):
        lines.append(f"Privileged update cause: {privileged.get('reason')}")
        lines.append(f"Privileged update fix: {privileged.get('fix')}")
    lines.append("Permissions (service user must be able to write these):")
    for item in permissions:
        lines.append(
            f"  {item['path']}: {'writable' if item['writable'] else ('MISSING' if not item['exists'] else 'NOT WRITABLE')} (owner {item['owner']})"
        )
    if not data_dir_ok:
        lines.append(f"  {settings.data_dir}: NOT WRITABLE (owner {_owner_name(settings.data_dir)})")
    lines.append(f"Last error: {last_error_text or 'none'}")
    lines.append("Recent update history (newest first):")
    if history:
        for entry in history:
            lines.append(
                f"  {entry.get('ts')} {entry.get('action')} ok={entry.get('ok')} {entry.get('from') or '-'} -> {entry.get('to') or '-'}: {entry.get('detail')}"
            )
    else:
        lines.append("  none")
    if watchdog_log:
        lines.append("Watchdog log (last lines):")
        lines.append(watchdog_log)
    text = "\n".join(lines)
    return {
        "generated_at": db.utcnow(),
        "running_version": APP_VERSION,
        "health_version": running_version,
        "disk_version": disk,
        "version_match": disk == APP_VERSION,
        "last_good": state.get("last_good") or APP_VERSION,
        "pending": state.get("pending"),
        "install_dir": str(install),
        "user": user,
        "uid": os.getuid(),
        "data_dir": str(settings.data_dir),
        "data_dir_owner": _owner_name(settings.data_dir),
        "data_dir_writable": data_dir_ok,
        "permissions": permissions,
        "permissions_ok": permissions_ok and data_dir_ok,
        "service": service,
        "health": health,
        "listeners": listeners,
        "restart": readiness,
        "privileged": privileged,
        "last_error": (
            {
                "ts": last_error_entry.get("ts"),
                "action": last_error_entry.get("action"),
                "detail": last_error_entry.get("detail"),
            }
            if last_error_entry
            else None
        ),
        "history": history,
        "watchdog_log": watchdog_log,
        "text": text,
    }


# -- command line (used by the watchdog process and for manual rollback) -----


def _main(argv: list[str]) -> int:
    from aurora_api.config import load_settings

    settings = load_settings()
    if not argv:
        print("usage: python -m aurora_services.updater watchdog|rollback|confirm ...")
        return 2
    command = argv[0]
    if command == "watchdog":
        expected = argv[argv.index("--expected") + 1] if "--expected" in argv else APP_VERSION
        health_url = f"http://127.0.0.1:{settings.bind_port}/api/health"
        if "--health-url" in argv:
            health_url = argv[argv.index("--health-url") + 1]
        timeout = float(argv[argv.index("--timeout") + 1]) if "--timeout" in argv else float(DEFAULT_WATCHDOG_TIMEOUT)
        result = wait_for_version(settings, expected, health_url, timeout=timeout)
        print(json.dumps(result))
        return 0
    if command == "rollback":
        reason = argv[argv.index("--reason") + 1] if "--reason" in argv else "Manual rollback requested."
        print(json.dumps(rollback(settings, reason, actor="cli")))
        return 0
    if command == "confirm":
        print(json.dumps(confirm_startup(settings)))
        return 0
    print(f"unknown command: {command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv[1:]))
