"""Browser terminal for Aurora: a real PTY shell with a narrow safety policy.

The shell runs as the same unprivileged service user as Aurora (``aurora``),
never as root. Commands typed in the browser are checked here before they run:

* ``sudo`` is limited to an explicit allow-list: ``sudo aurora-update`` and the
  one-time ``sudo bash /tmp/aurora-update`` setup. Every other sudo command is
  refused and written to the audit log.
* normal shell commands run as the service user. Destructive patterns (remove
  trees, filesystem tools, reboot, service restarts, pipe to shell) need an
  explicit confirmation.
* the one-time setup on Aurora 1.0.13 uses the Pi administrator password. The
  password is passed to a detached helper over a pipe, never to a shell or the
  log. The helper runs only the fixed Aurora updater script through the Pi's
  own ``su``/``sudo`` and records the result in the audit log.

Limits (session lifetime, output size, command timeout, concurrent sessions)
are enforced by the WebSocket route in ``aurora_api.routes.terminal``.
"""

from __future__ import annotations

import json
import logging
import os
import pty
import re
import secrets
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request as UrlRequest, urlopen

from aurora_api import db
from aurora_api.config import APP_VERSION, Settings
from aurora_services import remote_access, updater

try:  # POSIX only
    import grp
    import pwd
except ImportError:  # pragma: no cover - Windows dev
    grp = None  # type: ignore[assignment]
    pwd = None  # type: ignore[assignment]

log = logging.getLogger("aurora.terminal")

# -- limits ------------------------------------------------------------------

MAX_COMMAND_CHARS = 4096
MAX_OUTPUT_PER_COMMAND = 256 * 1024
MAX_OUTPUT_PER_SESSION = 1024 * 1024
IDLE_TIMEOUT_SECONDS = 600
MAX_SESSION_SECONDS = 2 * 3600
COMMAND_TIMEOUT_SECONDS = 120
UPDATE_TIMEOUT_SECONDS = 1200
MAX_CONCURRENT_SESSIONS = 8
MAX_SESSIONS_PER_IP = 4
BOOTSTRAP_TIMEOUT_SECONDS = 1800
MAX_WS_MESSAGE_CHARS = 16 * 1024

ALLOWED_UPDATE_FLAGS = ("--check", "--dry-run", "--allow-downgrade")
BOOTSTRAP_URL = (
    f"https://raw.githubusercontent.com/ithig124-hub/AuroraOS/v{APP_VERSION}/deploy/aurora-update.sh"
)
BOOTSTRAP_URL_RE = re.compile(
    r"^https://raw\.githubusercontent\.com/ithig124-hub/AuroraOS/"
    r"(?:v\d+(?:\.\d+)+|main)/deploy/aurora-update\.sh$"
)
ADMIN_USER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]{0,31}$")

PROMPT_PATTERNS = (
    r"sudo is allowed only for",
    r"Only sudo aurora-update is allowed",
)
DENIED_SUDO_MESSAGE = (
    "From the web terminal, sudo is allowed only for: sudo aurora-update, "
    "sudo aurora-remote-setup (remote access one-time setup), "
    "sudo bash /tmp/aurora-update (one-time setup), and the update script check. "
    "Nothing was run."
)


class TerminalError(RuntimeError):
    def __init__(self, code: str, message: str, status: int = 400, fix: str = ""):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.fix = fix


def client_ip(connection) -> str:
    headers = connection.headers
    forwarded = (headers.get("x-forwarded-for") or "").split(",")[0].strip()
    if forwarded:
        return forwarded[:80]
    remote_client = (headers.get("x-aurora-client-ip") or "").strip()
    if remote_client:
        return remote_client[:80]
    client = getattr(connection, "client", None)
    return (getattr(client, "host", None) or "unknown")[:80]


def _audit(settings: Settings, actor: str, action: str, target: str, outcome: str, detail: str, ip: str) -> None:
    try:
        with db.session(settings) as conn:
            db.audit(conn, actor, action, target[:200], outcome, detail[:500], ip[:80])
    except Exception:  # noqa: BLE001 - an audit failure must not break the terminal
        log.exception("could not write terminal audit log")


# -- paths and environment ---------------------------------------------------


def shell_bin() -> str:
    return os.environ.get("AURORA_TERMINAL_SHELL") or shutil.which("bash") or "/bin/bash"


def sudo_bin() -> str:
    return os.environ.get("AURORA_TERMINAL_SUDO_BIN") or shutil.which("sudo") or "/usr/bin/sudo"


def su_bin() -> str:
    return os.environ.get("AURORA_TERMINAL_SU_BIN") or shutil.which("su") or "/bin/su"


def aurora_update_bin() -> str:
    return os.environ.get("AURORA_TERMINAL_AURORA_UPDATE_BIN") or "/usr/local/bin/aurora-update"


def deploy_script_path() -> str:
    return os.environ.get("AURORA_TERMINAL_DEPLOY_SCRIPT") or "/opt/aurora/deploy/update.sh"


def remote_setup_bin() -> str:
    return os.environ.get("AURORA_TERMINAL_REMOTE_SETUP_BIN") or "/usr/local/sbin/aurora-remote-setup"


def bootstrap_script_path() -> str:
    return os.environ.get("AURORA_TERMINAL_BOOTSTRAP_SCRIPT") or "/tmp/aurora-update"


def _service_user() -> str:
    return (os.environ.get("AURORA_SERVICE_USER") or "aurora").strip() or "aurora"


def _shell_account():
    """The unprivileged account the shell runs as. Root is refused."""
    if os.name != "posix" or pwd is None:
        raise TerminalError("unsupported", "The terminal needs a Linux shell.", 503)
    if os.geteuid() == 0:
        try:
            account = pwd.getpwnam(_service_user())
        except KeyError:
            raise TerminalError(
                "root_shell_refused",
                "The terminal will not start a root shell. Run aurora-api as the aurora user.",
                503,
            ) from None
        if account.pw_uid == 0:
            raise TerminalError(
                "root_shell_refused",
                "The terminal will not start a root shell. Run aurora-api as the aurora user.",
                503,
            )
        return account
    try:
        account = pwd.getpwuid(os.geteuid())
    except KeyError:
        return None
    if account.pw_uid == 0:
        raise TerminalError(
            "root_shell_refused",
            "The terminal will not start a root shell. Run aurora-api as the aurora user.",
            503,
        )
    return account


def _shell_home(account, settings: Settings) -> str:
    if account is not None:
        home = Path(account.pw_dir or "")
        if str(home) and home.is_dir():
            return str(home)
    return str(settings.data_dir)


def _shell_env(account, settings: Settings) -> dict[str, str]:
    """A small, clean environment: no Aurora secrets are passed to the shell."""
    user = account.pw_name if account is not None else "user"
    env = {
        "PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
        "HOME": _shell_home(account, settings),
        "USER": user,
        "LOGNAME": user,
        "SHELL": shell_bin(),
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "TERM": "dumb",
        "NO_COLOR": "1",
        "AURORA_DATA_DIR": str(settings.data_dir),
        "AURORA_TERMINAL": "1",
    }
    return env


def _spawn(argv: list[str], settings: Settings):
    """Start ``argv`` in a new PTY session as the service user."""
    account = _shell_account()
    master, slave = pty.openpty()
    kwargs: dict = {
        "stdin": slave,
        "stdout": slave,
        "stderr": slave,
        "cwd": _shell_home(account, settings),
        "env": _shell_env(account, settings),
        "start_new_session": True,
        "close_fds": True,
    }
    if os.geteuid() == 0 and account is not None and account.pw_uid != 0:
        kwargs.update(user=account.pw_uid, group=account.pw_gid, extra_groups=[])
    try:
        proc = subprocess.Popen(argv, **kwargs)
    except Exception as exc:  # noqa: BLE001 - report plainly
        os.close(master)
        os.close(slave)
        raise TerminalError("spawn_failed", f"The command could not be started: {exc}", 500) from None
    os.close(slave)
    return master, proc


def kill_process(proc: subprocess.Popen, *, force: bool = False) -> None:
    if proc.poll() is not None:
        return
    sig = signal.SIGKILL if force else signal.SIGTERM
    try:
        os.killpg(proc.pid, sig)
    except ProcessLookupError:
        return
    except OSError:
        try:
            proc.kill()
        except OSError:
            pass


_ANSI_RE = re.compile(
    r"\x1b(?:\[[0-9;?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\)|[@-Z\\-_])"
)


def clean_output(data: bytes) -> str:
    text = data.decode("utf-8", "replace")
    text = _ANSI_RE.sub("", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return "".join(ch for ch in text if ch in "\n\t" or ord(ch) >= 32)


# -- command policy ----------------------------------------------------------


@dataclass
class Plan:
    argv: list[str]
    kind: str
    confirm: bool = False
    confirm_reason: str = ""
    timeout: int = COMMAND_TIMEOUT_SECONDS


_DANGEROUS: tuple[tuple[re.Pattern, str], ...] = (
    (re.compile(r"\brm\s+(-[^\s]*[rf][^\s]*\s+|.*\s+-[^\s]*[rf])", re.I), "This deletes files."),
    (re.compile(r"\brm\s+-[a-z]*[rf]", re.I), "This deletes files or folders."),
    (re.compile(r"\b(mkfs(\.[a-z0-9]+)?|wipefs|fdisk|parted|sfdisk)\b", re.I), "This changes or formats a disk."),
    (re.compile(r"\bdd\b[^\n]*\bof=/dev/", re.I), "This writes directly to a device."),
    (re.compile(r"\b(shutdown|reboot|poweroff|halt)\b", re.I), "This stops or restarts the Pi."),
    (re.compile(r"\b(systemctl|service)\s+(stop|restart|reload|disable|mask)\b", re.I), "This changes a system service."),
    (re.compile(r"\b(killall|pkill)\b", re.I), "This stops running programs."),
    (re.compile(r"\b(chmod|chown)\s+-R\b", re.I), "This changes permissions for a whole folder tree."),
    (re.compile(r"\b(curl|wget)\b[^\n]*\|\s*(ba)?sh\b", re.I), "This runs a downloaded script."),
    (re.compile(r"\btruncate\b|>\s*/dev/sd", re.I), "This can destroy data."),
)


def _validate_raw(command: str) -> str:
    raw = str(command or "").strip()
    if not raw:
        raise TerminalError("empty_command", "Type a command first.")
    if len(raw) > MAX_COMMAND_CHARS:
        raise TerminalError("command_too_long", f"Commands are limited to {MAX_COMMAND_CHARS} characters.")
    if any(ch in raw for ch in ("\x00", "\n", "\r")):
        raise TerminalError("invalid_command", "A command must be one line.")
    return raw


def _update_flags(args: list[str]) -> list[str]:
    flags = list(args)
    if len(flags) != len(set(flags)) or any(flag not in ALLOWED_UPDATE_FLAGS for flag in flags):
        raise TerminalError(
            "invalid_update_args",
            "Allowed aurora-update options are: --check, --dry-run and --allow-downgrade.",
        )
    return flags


def _plan_update(args: list[str], *, use_sudo: bool) -> Plan:
    flags = _update_flags(args)
    binary = aurora_update_bin()
    install_mode = not any(flag in ("--check", "--dry-run") for flag in flags)
    if install_mode:
        if not os.path.isfile(binary) or not os.access(binary, os.X_OK):
            raise TerminalError(
                "update_not_installed",
                "aurora-update is not installed yet. Run the one-time setup from the Terminal page first.",
                409,
            )
        sudo = sudo_bin()
        if not os.path.isfile(sudo) or not os.access(sudo, os.X_OK):
            raise TerminalError("sudo_missing", "sudo is not installed on this Pi.", 503)
        return Plan(
            argv=[sudo, "-n", binary, *flags],
            kind="update",
            confirm=True,
            confirm_reason="This installs the latest Aurora release with root. It can replace app files, the helper, systemd units and update scripts. Aurora restarts when it finishes.",
            timeout=UPDATE_TIMEOUT_SECONDS,
        )
    # --check and --dry-run do not need root and change nothing.
    if not os.path.isfile(binary) or not os.access(binary, os.X_OK):
        raise TerminalError(
            "update_not_installed",
            "aurora-update is not installed yet. Run the one-time setup from the Terminal page first.",
            409,
        )
    return Plan(argv=[binary, *flags], kind="update", timeout=900)


def _privileged_plan(tokens: list[str], raw: str) -> Plan | None:
    """Handle sudo / aurora-update commands. None means 'not privileged'."""
    sudo = sudo_bin()
    if tokens and os.path.basename(tokens[0]) == "sudo":
        rest = tokens[1:]
        if rest and rest[0] == "-n":
            rest = rest[1:]
        if not rest:
            raise TerminalError("sudo_denied", DENIED_SUDO_MESSAGE, 403)
        target = rest[0]
        target_base = os.path.basename(target)
        if target_base == "aurora-update" or target == aurora_update_bin():
            return _plan_update(rest[1:], use_sudo=True)
        if target_base == "aurora-remote-setup" or target == remote_setup_bin():
            if len(rest) != 1:
                raise TerminalError(
                    "invalid_remote_setup_args",
                    "The remote access setup command takes no arguments. Save the bridge address and bridge key in the card first, then run: sudo aurora-remote-setup",
                    403,
                )
            binary = remote_setup_bin()
            if not os.path.isfile(binary) or not os.access(binary, os.X_OK):
                raise TerminalError(
                    "remote_setup_not_installed",
                    "The remote access setup command is not installed yet. Update Aurora first (sudo aurora-update), then run it again.",
                    409,
                )
            sudo_binary = sudo_bin()
            if not os.path.isfile(sudo_binary) or not os.access(sudo_binary, os.X_OK):
                raise TerminalError("sudo_missing", "sudo is not installed on this Pi.", 503)
            return Plan(
                argv=[sudo_binary, "-n", binary],
                kind="remote_setup",
                confirm=True,
                confirm_reason=(
                    "This installs cloudflared if needed, starts the Aurora remote access service at boot, "
                    "and checks the https bridge link. The home network address keeps working."
                ),
                timeout=300,
            )
        bash_names = {shell_bin(), "bash", "/bin/bash", "/usr/bin/bash"}
        if target in bash_names and len(rest) >= 2:
            script = rest[1]
            if script == bootstrap_script_path() and len(rest) == 2:
                return Plan(
                    argv=[],
                    kind="bootstrap_manual",
                    confirm=True,
                    confirm_reason=(
                        "This runs the one-time Aurora setup script as the Pi administrator. "
                        "It needs the Pi administrator username and password."
                    ),
                    timeout=BOOTSTRAP_TIMEOUT_SECONDS,
                )
            deploy = deploy_script_path()
            if script == deploy and len(rest) == 3 and rest[2] in ("--check", "--help"):
                # --check only reads the install; run it as aurora, not root.
                return Plan(argv=[shell_bin(), deploy, rest[2]], kind="script_check")
        raise TerminalError("sudo_denied", DENIED_SUDO_MESSAGE, 403)

    if tokens and (tokens[0] == "aurora-update" or tokens[0] == aurora_update_bin()):
        return _plan_update(tokens[1:], use_sudo=False)

    if tokens and os.path.basename(tokens[0]) == "aurora-update":
        return _plan_update(tokens[1:], use_sudo=False)
    return None


def _false_privilege_hint(raw: str) -> bool:
    """Catch shell tricks that hide sudo/aurora-update in quotes or variables."""
    compact = re.sub(r"[\"'\\]", "", raw)
    lowered = compact.lower()
    return (
        "sudo" in lowered
        or "aurora-update" in lowered
        or "aurora-remote-setup" in lowered
        or "aurora-privileged-rollback" in lowered
        or "pkexec" in lowered
        or "doas" in lowered
    )


def plan_command(command: str, settings: Settings | None = None) -> Plan:
    """Turn a typed line into a safe execution plan, or raise TerminalError."""
    raw = _validate_raw(command)
    try:
        tokens = shlex.split(raw, posix=True)
    except ValueError as exc:
        raise TerminalError("invalid_command", f"The command could not be read: {exc}") from None
    if not tokens:
        raise TerminalError("empty_command", "Type a command first.")

    first_base = os.path.basename(tokens[0])
    if first_base in {"su", "pkexec", "doas", "sudoedit", "visudo"}:
        raise TerminalError(
            "root_tools_blocked",
            "su, pkexec, doas and visudo are not allowed in the web terminal. "
            "Use the one-time setup card or sudo aurora-update.",
            403,
        )

    privileged = _privileged_plan(tokens, raw)
    if privileged is not None:
        return privileged

    bash_names = {shell_bin(), "bash", "/bin/bash", "/usr/bin/bash"}
    if tokens[0] in bash_names and len(tokens) >= 2:
        script = tokens[1]
        if script == bootstrap_script_path():
            raise TerminalError(
                "bootstrap_needs_sudo",
                "Use the exact setup command: sudo bash /tmp/aurora-update (or press Download and run one-time setup).",
                403,
            )
        deploy = deploy_script_path()
        if script == deploy and len(tokens) == 3 and tokens[2] in ("--check", "--help"):
            return Plan(argv=[shell_bin(), deploy, tokens[2]], kind="script_check")
        if script == deploy and len(tokens) == 2:
            raise TerminalError(
                "update_script_needs_update",
                "This installed copy of update.sh is not a release folder. Use sudo aurora-update to install the latest release, "
                "or run bash /opt/aurora/deploy/update.sh --check to inspect the install.",
                403,
            )

    if _false_privilege_hint(raw):
        raise TerminalError("sudo_denied", DENIED_SUDO_MESSAGE, 403)

    confirm_reason = ""
    for pattern, reason in _DANGEROUS:
        if pattern.search(raw):
            confirm_reason = reason
            break
    return Plan(
        argv=[shell_bin(), "--noprofile", "--norc", "-c", raw],
        kind="shell",
        confirm=bool(confirm_reason),
        confirm_reason=confirm_reason,
        timeout=COMMAND_TIMEOUT_SECONDS,
    )


def is_update_command(command: str) -> bool:
    lowered = (command or "").lower()
    return "aurora-update" in lowered or "update.sh" in lowered or "aurora-remote-setup" in lowered


# -- runtime status ----------------------------------------------------------


def sudo_update_ready(settings: Settings | None = None) -> bool:
    """Whether the narrow sudo rule lets the aurora user run aurora-update."""
    override = (os.environ.get("AURORA_TERMINAL_SUDO_READY") or "").strip().lower()
    if override in {"1", "true", "yes"}:
        return os.path.isfile(aurora_update_bin())
    if override in {"0", "false", "no"}:
        return False
    binary = aurora_update_bin()
    if not os.path.isfile(binary) or not os.access(binary, os.X_OK):
        return False
    sudo = sudo_bin()
    if not os.path.isfile(sudo):
        return False
    try:
        result = subprocess.run(
            [sudo, "-n", "-l", binary],
            capture_output=True,
            text=True,
            timeout=3,
            shell=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0


def _admin_users() -> list[str]:
    if os.name != "posix" or pwd is None:
        return []
    service = _service_user()
    names: list[tuple[int, str]] = []
    for entry in pwd.getpwall():
        if entry.pw_name in {service, "nobody"} or entry.pw_uid < 1000 or entry.pw_uid == 65534:
            continue
        if os.path.basename(entry.pw_shell or "") in {"nologin", "false", "sync", "shutdown", "halt"}:
            continue
        names.append((entry.pw_uid, entry.pw_name))
    names.sort()
    result = [name for _uid, name in names]
    if not result:
        try:
            root = pwd.getpwnam("root")
            if root.pw_shell and os.path.basename(root.pw_shell) not in {"nologin", "false"}:
                result = ["root"]
        except KeyError:
            pass
    return result


def _updates_dir(settings: Settings) -> Path:
    path = Path(settings.data_dir) / "updates"
    path.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path, 0o750)
    except OSError:
        pass
    return path


def _bootstrap_state_path(settings: Settings) -> Path:
    return _updates_dir(settings) / "bootstrap.json"


def _bootstrap_log_path(settings: Settings) -> Path:
    return _updates_dir(settings) / "bootstrap.log"


def _pid_alive(pid: int) -> bool:
    if not isinstance(pid, int) or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def read_bootstrap_state(settings: Settings) -> dict:
    path = _bootstrap_state_path(settings)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"state": "idle"}
    if not isinstance(data, dict):
        return {"state": "idle"}
    state = str(data.get("state") or "idle")
    if state in {"starting", "running"} and data.get("pid"):
        if not _pid_alive(int(data.get("pid") or 0)):
            # The helper died without writing a final state (for example power
            # loss). Do not leave the page spinning forever.
            try:
                mtime = path.stat().st_mtime
            except OSError:
                mtime = 0
            if mtime and time.time() - mtime > 5:
                data = {
                    **data,
                    "state": "failed",
                    "exit_code": -1,
                    "error": "The setup process stopped before it finished. Read the log below.",
                    "finished_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                }
    return data


def bootstrap_log(settings: Settings, limit: int = 32768) -> str:
    path = _bootstrap_log_path(settings)
    try:
        size = path.stat().st_size
        with path.open("rb") as handle:
            if size > limit:
                handle.seek(size - limit)
            data = handle.read(limit)
    except OSError:
        return ""
    text = data.decode("utf-8", "replace")
    if size > limit:
        text = "[earlier output trimmed]\n" + text
    return text


def _write_state(path: Path, payload: dict) -> None:
    tmp = path.with_name(f".{path.name}.new-{os.getpid()}")
    tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, path)


def _validate_bootstrap_script(path: Path, *, require_markers: bool = True) -> bytes:
    try:
        info = os.lstat(path)
    except OSError:
        raise TerminalError(
            "bootstrap_missing",
            f"The setup script {path} is missing. Download it first or use the one-click setup.",
            404,
        ) from None
    if os.path.islink(path) or not os.path.isfile(path):
        raise TerminalError("invalid_bootstrap", f"{path} is not a normal file. Nothing was run.", 400)
    if info.st_size < 20 or info.st_size > 1024 * 1024:
        raise TerminalError("invalid_bootstrap", f"{path} is not a normal Aurora setup script. Nothing was run.", 400)
    data = path.read_bytes()
    if not data.startswith(b"#!"):
        raise TerminalError("invalid_bootstrap", f"{path} is not a shell script. Nothing was run.", 400)
    text = data.decode("utf-8", "replace")
    if require_markers and ("AURORA_UPDATE_REPO" not in text or "deploy/update.sh" not in text):
        raise TerminalError(
            "invalid_bootstrap",
            f"{path} does not look like the Aurora updater script. Nothing was run.",
            400,
        )
    return data


def _fetch_bootstrap_bytes(url: str) -> bytes:
    if not BOOTSTRAP_URL_RE.match(url or ""):
        raise TerminalError(
            "invalid_bootstrap_url",
            "The one-time setup only downloads the Aurora updater script from the official AuroraOS GitHub repository.",
            400,
        )
    request = UrlRequest(url, headers={"User-Agent": f"Aurora/{APP_VERSION}"})
    try:
        with urlopen(request, timeout=30) as response:  # noqa: S310 - URL is pattern-checked
            data = response.read(1024 * 1024 + 1)
    except Exception as exc:  # noqa: BLE001
        raise TerminalError("bootstrap_download_failed", f"Could not download the setup script: {exc}", 502) from None
    if len(data) > 1024 * 1024:
        raise TerminalError("invalid_bootstrap", "The downloaded setup script is too large. Nothing was run.", 502)
    return data


def _write_bootstrap_script(path: Path, data: bytes) -> None:
    if not data.startswith(b"#!"):
        raise TerminalError("invalid_bootstrap", "The downloaded file is not a shell script. Nothing was run.", 502)
    text = data.decode("utf-8", "replace")
    if "AURORA_UPDATE_REPO" not in text or "deploy/update.sh" not in text:
        raise TerminalError("invalid_bootstrap", "The downloaded file is not the Aurora updater script. Nothing was run.", 502)
    if path.exists() and (path.is_symlink() or not path.is_file()):
        raise TerminalError("invalid_bootstrap", f"{path} is not a normal file. Nothing was run.", 400)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.new-{os.getpid()}")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o700)
    try:
        os.write(fd, data)
    finally:
        os.close(fd)
    os.replace(tmp, path)


def _validate_admin_account(username: str):
    if not ADMIN_USER_RE.match(username or ""):
        raise TerminalError("invalid_admin_user", "Type a valid Pi login name.")
    if username == _service_user():
        raise TerminalError("invalid_admin_user", "Use your own Pi login account, not the Aurora service user.", 400)
    if os.name != "posix" or pwd is None:
        raise TerminalError("unsupported", "The one-time setup needs Linux.", 503)
    try:
        entry = pwd.getpwnam(username)
    except KeyError:
        raise TerminalError("invalid_admin_user", f"The Pi user '{username}' does not exist.") from None
    if entry.pw_uid != 0 and entry.pw_uid < 1000:
        raise TerminalError("invalid_admin_user", "Use your normal Pi login account, not a service account.", 400)
    if os.path.basename(entry.pw_shell or "") in {"nologin", "false", "sync", "shutdown", "halt"}:
        raise TerminalError("invalid_admin_user", f"The Pi user '{username}' cannot log in.", 400)
    return entry


def _validate_password(password: str) -> str:
    if not isinstance(password, str) or not password or len(password) > 256:
        raise TerminalError("invalid_admin_password", "Type the Pi administrator password.")
    if any(ch in password for ch in ("\n", "\r", "\x00")):
        raise TerminalError("invalid_admin_password", "The password contains an unsupported character.")
    return password


def _check_bootstrap_attempts(settings: Settings, ip: str) -> None:
    path = _updates_dir(settings) / "bootstrap-attempts.json"
    now = time.time()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        attempts = data.get("attempts") if isinstance(data, dict) else []
        if not isinstance(attempts, list):
            attempts = []
    except (OSError, ValueError):
        attempts = []
    recent = [
        item for item in attempts
        if isinstance(item, dict)
        and isinstance(item.get("t"), (int, float))
        and now - float(item["t"]) < 600
    ]
    mine = [item for item in recent if str(item.get("ip") or "") == ip]
    if len(mine) >= 5:
        raise TerminalError(
            "too_many_attempts",
            "Too many Pi administrator login attempts. Wait 10 minutes and try again.",
            429,
        )
    recent.append({"t": now, "ip": ip})
    _write_state(path, {"attempts": recent[-50:]})


def _bootstrap_config_env(settings: Settings) -> dict[str, str]:
    return {
        "PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
        "HOME": str(settings.data_dir),
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "PYTHONDONTWRITEBYTECODE": "1",
        "AURORA_DATA_DIR": str(settings.data_dir),
    }


def start_bootstrap(
    settings: Settings,
    actor: str,
    ip: str,
    *,
    admin_user: str,
    admin_password: str,
    source: str = "download",
    url: str = "",
    confirm: bool = False,
) -> dict:
    """Start the fixed one-time setup as the Pi administrator (password-gated)."""
    if not confirm:
        raise TerminalError("confirmation_required", "Starting the one-time setup must be confirmed.")
    if os.name != "posix" or pwd is None:
        raise TerminalError("unsupported", "The one-time setup needs Linux.", 503)
    username = (admin_user or "").strip()
    _validate_admin_account(username)
    password = _validate_password(admin_password)
    state_path = _bootstrap_state_path(settings)
    log_path = _bootstrap_log_path(settings)
    script = Path(bootstrap_script_path())

    existing = read_bootstrap_state(settings)
    if existing.get("state") in {"starting", "running"} and existing.get("pid") and _pid_alive(int(existing.get("pid") or 0)):
        raise TerminalError("bootstrap_running", "A one-time setup is already running. Wait for it to finish.", 409)

    if source == "download":
        chosen = (url or BOOTSTRAP_URL).strip()
        data = _fetch_bootstrap_bytes(chosen)
        _write_bootstrap_script(script, data)
    elif source == "manual":
        chosen = url or "manual"
        _validate_bootstrap_script(script)
    else:
        raise TerminalError("invalid_source", "Unknown setup source.")

    _check_bootstrap_attempts(settings, ip)

    helper = Path(__file__).with_name("terminal_bootstrap.py")
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    initial = {
        "state": "starting",
        "source": source,
        "url": chosen,
        "admin_user": username,
        "started_at": now,
        "started_by": actor,
        "pid": 0,
        "script": str(script),
    }
    _write_state(state_path, initial)
    try:
        proc = subprocess.Popen(
            [sys.executable, str(helper)],
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            cwd=str(settings.data_dir),
            env=_bootstrap_config_env(settings),
            start_new_session=True,
            close_fds=True,
        )
    except OSError as exc:
        failed = {**initial, "state": "failed", "error": f"The setup helper could not start: {exc}", "exit_code": -1}
        _write_state(state_path, failed)
        _audit(settings, actor, "terminal.bootstrap", f"admin={username}", "error", f"Helper did not start: {exc}", ip)
        raise TerminalError("bootstrap_start_failed", f"The setup helper could not start: {exc}", 500) from None

    initial.update({"state": "running", "pid": proc.pid})
    _write_state(state_path, initial)
    config = {
        "admin_user": username,
        "password": password,
        "script": str(script),
        "log_path": str(log_path),
        "state_path": str(state_path),
        "su_bin": su_bin(),
        "sudo_bin": sudo_bin(),
        "db_path": str(settings.db_path),
        "actor": actor,
        "ip": ip,
        "timeout_seconds": BOOTSTRAP_TIMEOUT_SECONDS,
    }
    try:
        assert proc.stdin is not None
        proc.stdin.write((json.dumps(config) + "\n").encode("utf-8"))
        proc.stdin.flush()
        proc.stdin.close()
    except OSError as exc:
        kill_process(proc, force=True)
        failed = {**initial, "state": "failed", "error": f"The setup helper could not be given its settings: {exc}", "exit_code": -1}
        _write_state(state_path, failed)
        _audit(settings, actor, "terminal.bootstrap", f"admin={username}", "error", f"Helper config failed: {exc}", ip)
        raise TerminalError("bootstrap_start_failed", f"The setup helper could not be started: {exc}", 500) from None

    _audit(
        settings,
        actor,
        "terminal.bootstrap",
        f"admin={username} source={source}"[:200],
        "ok",
        f"One-time setup started. Script {script}; log {log_path}",
        ip,
    )
    return {
        "ok": True,
        "state": "running",
        "admin_user": username,
        "log_url": "/api/v1/terminal/bootstrap/log",
        "message": "One-time setup started. Aurora will restart. Keep this page open; it reconnects by itself.",
    }


def _service_no_new_privs() -> bool:
    """True when this process runs with Linux's no-new-privileges flag set."""
    try:
        for line in Path("/proc/self/status").read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("NoNewPrivs:"):
                return line.split()[1] == "1"
    except (OSError, IndexError):
        pass
    return False


def _groups_for_user(username: str) -> list[str]:
    if pwd is None or grp is None:
        return []
    try:
        entry = pwd.getpwnam(username)
    except KeyError:
        return []
    groups: set[str] = set()
    try:
        for group in grp.getgrall():
            if username in group.gr_mem or group.gr_gid == entry.pw_gid:
                groups.add(group.gr_name)
    except OSError:
        pass
    return sorted(groups)


def _pam_su_restrictions() -> list[str]:
    """Active pam_wheel-style lines in /etc/pam.d/su or su-l that limit su."""
    hits: list[str] = []
    for name in ("su", "su-l"):
        path = Path("/etc/pam.d") / name
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or "pam_wheel" not in stripped:
                continue
            if "trust" in stripped or "root_only" in stripped:
                continue
            hits.append(f"{path}: {stripped}")
    return hits


ADMIN_GROUP_NAMES = ("sudo", "wheel", "admin")


def bootstrap_preflight(settings: Settings, admin_user: str = "") -> dict:
    """Read-only checks for the one-time setup that need no password.

    Shows why su or sudo would fail (for example a no-new-privileges service
    flag, a missing sudo group entry, or a PAM rule that limits su), the last
    setup output, and the two commands to run over SSH as a fallback.
    """
    checks: list[dict] = []

    def add(check_id: str, label: str, status: str, detail: str, fix: str = "") -> None:
        checks.append({"id": check_id, "label": label, "status": status, "detail": detail, "fix": fix})

    account = None
    try:
        account = _shell_account()
    except TerminalError as exc:
        add(
            "service",
            "Aurora Terminal service account",
            "fail",
            exc.message,
            "Run aurora-api as the unprivileged aurora user.",
        )
    if account is not None:
        add(
            "service",
            "Aurora Terminal service account",
            "ok",
            f"The Terminal runs commands as {account.pw_name}, never as root.",
        )
    service_groups = _groups_for_user(account.pw_name) if account is not None else []

    if _service_no_new_privs():
        add(
            "no_new_privs",
            "User switching is allowed",
            "fail",
            "The Aurora service runs with the no-new-privileges flag. Linux then blocks su and sudo from switching users, "
            "so even the correct Pi password fails with an authentication error.",
            "On the Pi over SSH, find the setting: grep -rn NoNewPrivileges /etc/systemd/system/aurora-api.service /etc/systemd/system/aurora-api.service.d/ ; "
            "remove NoNewPrivileges=yes from that file, then run: sudo systemctl daemon-reload && sudo systemctl restart aurora-api.service",
        )
    else:
        add(
            "no_new_privs",
            "User switching is allowed",
            "ok",
            "The no-new-privileges flag is off, so su and sudo can switch users.",
        )

    for check_id, label, binary, package in (
        ("su_bin", "su is installed", su_bin(), "util-linux"),
        ("sudo_bin", "sudo is installed", sudo_bin(), "sudo"),
    ):
        ready = bool(binary) and os.path.isfile(binary) and os.access(binary, os.X_OK)
        add(
            check_id,
            label,
            "ok" if ready else "fail",
            f"{binary} is ready." if ready else f"{binary} was not found or is not executable.",
            "" if ready else f"Over SSH, install it: sudo apt-get install -y {package}",
        )

    username = (admin_user or "").strip()
    if username and pwd is not None:
        try:
            entry = pwd.getpwnam(username)
        except KeyError:
            add(
                "admin_user",
                "Pi login account and sudo rights",
                "fail",
                f"The Pi user '{username}' does not exist. Check the exact name (ls /home shows the home folders).",
                "Type the exact Pi login name, or run the two commands over SSH as an administrator.",
            )
        else:
            shell_name = os.path.basename(entry.pw_shell or "")
            shell_ok = shell_name not in {"nologin", "false", "sync", "shutdown", "halt"}
            groups = _groups_for_user(username)
            admin_groups = sorted(set(ADMIN_GROUP_NAMES).intersection(groups))
            if not shell_ok:
                add(
                    "admin_user",
                    "Pi login account and sudo rights",
                    "fail",
                    f"'{username}' cannot log in because its shell is {entry.pw_shell or 'missing'}.",
                    "Use a different Pi account that can log in.",
                )
            elif admin_groups:
                add(
                    "admin_user",
                    "Pi login account and sudo rights",
                    "ok",
                    f"'{username}' has a login shell and is in the {', '.join(admin_groups)} group.",
                )
            else:
                add(
                    "admin_user",
                    "Pi login account and sudo rights",
                    "fail",
                    f"'{username}' exists, but it is not in the sudo, wheel or admin group "
                    f"(groups: {', '.join(groups) or 'none'}). sudo will refuse the setup even with the right password.",
                    f"Over SSH, add it to the sudo group and log in again: sudo usermod -aG sudo {username} ; "
                    "or run the two commands over SSH with an account that can use sudo.",
                )

    pam_hits = _pam_su_restrictions()
    if pam_hits:
        allowed = sorted(set(ADMIN_GROUP_NAMES).intersection(service_groups))
        if allowed:
            add(
                "pam_su",
                "su is allowed for the Aurora service",
                "ok",
                f"PAM limits su to certain groups, and the Aurora user is in {', '.join(allowed)}.",
            )
        else:
            add(
                "pam_su",
                "su is allowed for the Aurora service",
                "fail",
                "PAM limits su to certain groups and the Aurora service user is not in them, so su cannot switch "
                f"to the Pi account. Rule: {pam_hits[0][:200]}",
                "Run the two commands over SSH as a Pi account with sudo rights instead.",
            )
    else:
        add(
            "pam_su",
            "su is allowed for the Aurora service",
            "ok",
            "PAM does not limit which user may run su.",
        )

    try:
        privileged = updater.privileged_readiness(settings)
    except Exception as exc:  # noqa: BLE001 - status must still load
        privileged = {"ready": False, "reason": f"Could not ask the privileged helper: {exc}"}
    sudo_ready = sudo_update_ready(settings)
    helper_ready = bool(privileged.get("ready"))
    if helper_ready and sudo_ready:
        add(
            "helper",
            "Privileged helper and sudo rule",
            "ok",
            "The helper and the narrow sudo rule are installed. The one-time setup is not needed.",
        )
    else:
        reasons: list[str] = []
        if not helper_ready:
            reasons.append(str(privileged.get("reason") or "The privileged helper is not ready."))
        if not sudo_ready:
            reasons.append("The narrow sudo rule for aurora-update is not installed yet.")
        add(
            "helper",
            "Privileged helper and sudo rule",
            "info",
            "The one-time setup is still needed: " + " ".join(reasons),
        )

    script = Path(bootstrap_script_path())
    try:
        _validate_bootstrap_script(script)
        add("script", "Updater script", "ok", f"{script} is present and looks like the Aurora updater script.")
    except TerminalError as exc:
        add(
            "script",
            "Updater script",
            "info",
            exc.message,
            "The one-time setup downloads the script again before it runs.",
        )

    commands = [
        f"curl -fsSL {BOOTSTRAP_URL} -o /tmp/aurora-update",
        "sudo bash /tmp/aurora-update",
    ]
    return {
        "ok": not any(check["status"] == "fail" for check in checks),
        "checks": checks,
        "state": read_bootstrap_state(settings),
        "log": bootstrap_log(settings, limit=8192),
        "commands": commands,
        "ssh_note": (
            "Run these two commands over SSH on the Pi as an account that can use sudo: "
            "the first downloads the updater, the second runs it. No password is needed on this page."
        ),
    }


# -- origin / remote authentication for the WebSocket ------------------------


def _norm_port(port: int | None, scheme: str) -> int:
    if port is not None:
        return port
    return 443 if scheme == "https" else 80


def _add_allowed_host(allowed: set[tuple[str, int]], value: str) -> None:
    value = (value or "").split(",")[0].strip()
    if not value:
        return
    try:
        parsed = urlsplit(value if "://" in value else f"//{value}")
    except ValueError:
        return
    if parsed.hostname:
        allowed.add((parsed.hostname.lower(), _norm_port(parsed.port, parsed.scheme or "http")))


def origin_allowed(origin: str, websocket, settings: Settings) -> bool:
    try:
        parsed = urlsplit((origin or "").strip())
    except ValueError:
        return False
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return False
    allowed: set[tuple[str, int]] = set()
    _add_allowed_host(allowed, websocket.headers.get("host", ""))
    _add_allowed_host(allowed, websocket.headers.get("x-forwarded-host", ""))
    state = remote_access.status(settings)
    if state.get("url"):
        _add_allowed_host(allowed, state["url"])
    return (parsed.hostname.lower(), _norm_port(parsed.port, parsed.scheme)) in allowed


def ws_authorize(websocket, settings: Settings) -> tuple[bool, str, str]:
    """Apply the same remote key gate as HTTP, plus a same-origin check.

    The HTTP middleware does not run for WebSocket upgrades, so this is where
    remote requests (Cloudflare Worker or tunnel) and browser origins are
    checked. Local LAN requests keep the same trust as the rest of Aurora, but
    a cross-site page cannot open a terminal socket because the Origin must
    match this server or the configured remote address.
    """
    if remote_access.request_is_remote(websocket):
        state = remote_access.status(settings)
        if state.get("disabled"):
            return False, "remote_disabled", "Remote access is turned off in Aurora."
        if not state["enabled"]:
            return False, "remote_not_configured", "Remote access is not set up on Aurora yet."
        if not remote_access.valid_key(remote_access.candidate_key(websocket), settings):
            return False, "remote_key_required", "This Aurora link is protected. Enter the remote key to continue."
    origin = (websocket.headers.get("origin") or "").strip()
    if not origin:
        return False, "origin_required", "The terminal accepts requests from Aurora's own page only."
    if not origin_allowed(origin, websocket, settings):
        return False, "cross_origin", "Cross-origin terminal requests are not allowed."
    return True, "", ""


# -- session registry --------------------------------------------------------


@dataclass
class SessionInfo:
    id: str
    ip: str
    started_at: float


_SESSIONS: dict[str, SessionInfo] = {}
_SESSIONS_LOCK = threading.Lock()


def open_session(ip: str) -> SessionInfo:
    now = time.time()
    with _SESSIONS_LOCK:
        # Drop stale entries whose route did not get to clean up.
        for sid, info in list(_SESSIONS.items()):
            if now - info.started_at > MAX_SESSION_SECONDS + 60:
                _SESSIONS.pop(sid, None)
        if len(_SESSIONS) >= MAX_CONCURRENT_SESSIONS:
            raise TerminalError("too_many_sessions", "Too many terminal sessions are open. Close one and try again.", 429)
        if sum(1 for item in _SESSIONS.values() if item.ip == ip) >= MAX_SESSIONS_PER_IP:
            raise TerminalError("too_many_sessions", "Too many terminal sessions from this address.", 429)
        info = SessionInfo(id=secrets.token_urlsafe(12), ip=ip, started_at=now)
        _SESSIONS[info.id] = info
        return info


def close_session(session_id: str) -> None:
    with _SESSIONS_LOCK:
        _SESSIONS.pop(session_id, None)


def active_session_count() -> int:
    with _SESSIONS_LOCK:
        return len(_SESSIONS)


# -- status payload ----------------------------------------------------------


def _remote_setup_status(settings: Settings) -> dict:
    """What the Terminal page needs for the Cloudflare bridge one-time setup."""
    try:
        state = remote_access.status(settings)
    except Exception:  # noqa: BLE001 - status must still load
        state = {"url": "", "enabled": False, "configured": False, "disabled": False}
    binary = remote_setup_bin()
    available = os.path.isfile(binary) and os.access(binary, os.X_OK)
    return {
        "command": "sudo aurora-remote-setup",
        "available": available,
        "url": state.get("url") or "",
        "enabled": bool(state.get("enabled")),
        "configured": bool(state.get("configured")),
        "disabled": bool(state.get("disabled")),
        "note": (
            "Type the bridge address and bridge key, then press Save key and set up. "
            "It installs cloudflared, saves the key for Aurora, starts aurora-tunnel.service at boot and shows the https link. "
            "The home Wi-Fi address keeps working as it does now."
        ),
    }


def status(settings: Settings, *, remote: bool = False) -> dict:
    base = {
        "available": True,
        "version": APP_VERSION,
        "installed_version": APP_VERSION,
        "hostname": "",
        "user": "",
        "home": "",
        "shell": shell_bin(),
        "remote": remote,
        "auth": "Remote key required" if remote else "Home network (Aurora trusts this LAN)",
        "limits": {
            "idle_seconds": IDLE_TIMEOUT_SECONDS,
            "max_session_seconds": MAX_SESSION_SECONDS,
            "command_timeout_seconds": COMMAND_TIMEOUT_SECONDS,
            "update_timeout_seconds": UPDATE_TIMEOUT_SECONDS,
            "max_output_bytes": MAX_OUTPUT_PER_COMMAND,
            "max_session_output_bytes": MAX_OUTPUT_PER_SESSION,
            "max_command_chars": MAX_COMMAND_CHARS,
            "max_concurrent_sessions": MAX_CONCURRENT_SESSIONS,
        },
        "active_sessions": active_session_count(),
        "bootstrap": {
            "url": BOOTSTRAP_URL,
            "commands": [
                f"curl -fsSL {BOOTSTRAP_URL} -o /tmp/aurora-update",
                "sudo bash /tmp/aurora-update",
            ],
            "note": (
                "One-time setup is needed on a Pi still on 1.0.13 because the old helper and sudo rules "
                "cannot install themselves. It asks for your Pi login password and runs only the Aurora updater script."
            ),
        },
        "bootstrap_state": read_bootstrap_state(settings),
        "remote_setup": _remote_setup_status(settings),
        "logs": [],
    }
    try:
        account = _shell_account()
    except TerminalError as exc:
        return {**base, "available": False, "reason": exc.message, "user": _service_user()}
    if account is not None:
        base["user"] = account.pw_name
        base["home"] = _shell_home(account, settings)
        try:
            base["hostname"] = os.uname().nodename
        except OSError:
            base["hostname"] = ""
    else:
        base["user"] = "unknown"
    try:
        privileged = updater.privileged_readiness(settings)
    except Exception as exc:  # noqa: BLE001 - status must still load
        privileged = {
            "configured": False,
            "ready": False,
            "helper_version": "",
            "reason": f"Could not ask the privileged helper: {exc}",
            "fix": "Open Terminal and run the one-time setup, or use sudo aurora-update.",
            "detail": "",
        }
    sudo_ready = sudo_update_ready(settings)
    helper_ready = bool(privileged.get("ready"))
    base["privileged"] = privileged
    base["sudo_update_ready"] = sudo_ready
    base["one_time_setup_needed"] = not (helper_ready and sudo_ready)
    base["aurora_update_present"] = os.path.isfile(aurora_update_bin()) and os.access(aurora_update_bin(), os.X_OK)
    base["deploy_script_present"] = os.path.isfile(deploy_script_path())
    base["admin_users"] = _admin_users()
    base["quick"] = [
        {
            "id": "check",
            "label": "Check for updates",
            "command": "aurora-update --check",
            "confirm": False,
            "enabled": base["aurora_update_present"],
            "note": "Shows the installed and latest version. Changes nothing.",
        },
        {
            "id": "dry-run",
            "label": "Download and verify only",
            "command": "aurora-update --dry-run",
            "confirm": False,
            "enabled": base["aurora_update_present"],
            "note": "Downloads the release and checks its SHA-256, then stops.",
        },
        {
            "id": "full",
            "label": "Install latest update",
            "command": "sudo aurora-update",
            "confirm": True,
            "enabled": bool(sudo_ready and base["aurora_update_present"]),
            "note": "Runs the full updater as root through the narrow sudo rule. Aurora restarts.",
        },
        {
            "id": "script-check",
            "label": "Check update script",
            "command": f"bash {deploy_script_path()} --check",
            "confirm": False,
            "enabled": base["deploy_script_present"],
            "note": "Runs the installed update.sh in read-only --check mode.",
        },
    ]
    return base
