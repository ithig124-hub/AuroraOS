#!/usr/bin/env python3
"""Detached helper for Aurora's password-gated one-time setup.

Started by ``aurora_services.terminal.start_bootstrap`` in its own session so it
survives the API restart that the Aurora updater triggers. The password arrives
once over stdin as JSON, is never put in argv or a file, and is used only to
answer the real ``su`` and ``sudo`` prompts on a private PTY. Echo is disabled
on the PTY, and any echoed copy of the password is masked before it reaches the
log, the state file or the error text.

The helper runs only the fixed setup command::

    su - <admin_user> -c "sudo bash <script>"

and writes plain output to ``bootstrap.log`` plus the final state and an audit
row. Each step ("Waiting for the Pi login password prompt", "Answering the sudo
password prompt", "Running the Aurora updater script") is written to the log
and to the state, so a failure shows exactly where it stopped. The final state
also carries the last lines of terminal output, so the page can show the real
error even when the log cannot be read. Nothing else is accepted from the
client; the parent already validated the script, the account and the
confirmation.
"""

from __future__ import annotations

import errno
import json
import os
import pty
import re
import select
import shlex
import signal
import sqlite3
import sys
import termios
import time
from pathlib import Path

ANSI_RE = re.compile(r"\x1b(?:\[[0-9;?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\)|[@-Z\\-_])")
# Password prompts differ between tools and languages. Match "Password:",
# "Password:", "[sudo] password for ithiel:" and translated prompts, and allow
# the prompt to arrive in the middle of a larger chunk of output (the regex is
# anchored to the end of what has been read so far, not to the start of a line).
PASSWORD_WORD = (
    r"(?:password|passwd|passwort|kennwort|contrase[nñ]a|contrasenya|"
    r"mot de passe|wachtwoord|senha|parola|hasło|heslo)"
)
PROMPT_RE = re.compile(
    rf"(?:\[sudo\][^\n]{{0,160}}:|{PASSWORD_WORD}[^\n:]{{0,160}}:)\s*$",
    re.IGNORECASE,
)
SUDO_PROMPT_RE = re.compile(r"\[sudo\]|sudo", re.IGNORECASE)
AUTH_FAIL_RE = re.compile(
    r"(authentication failure|incorrect password|sorry, try again|"
    r"\d+ incorrect password attempts|auth could not identify password)",
    re.IGNORECASE,
)
SUDOERS_RE = re.compile(
    r"(not in the sudoers|is not allowed to execute|may not run sudo|no sudoers entry)",
    re.IGNORECASE,
)
NO_TTY_RE = re.compile(
    r"(a terminal is required|no tty present|must be run from a terminal|"
    r"unable to read password|no askpass program specified)",
    re.IGNORECASE,
)
NO_PASSWORD_RE = re.compile(r"(no password was provided|auth could not identify password)", re.IGNORECASE)
MAX_PROMPTS = 4
# Wait a moment after a prompt appears before typing the password. Some PAM
# conversation helpers print the prompt and then flush pending terminal input
# while they disable echo. Typing at once can be discarded by that flush; a
# short pause (like a person typing) survives it.
PROMPT_SETTLE_SECONDS = 0.15


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _clean(data: bytes) -> str:
    text = data.decode("utf-8", "replace")
    text = ANSI_RE.sub("", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return "".join(ch for ch in text if ch in "\n\t" or ord(ch) >= 32)


def _redact(text: str, password: str) -> str:
    """Mask the password if a terminal or tool ever echoed it."""
    if password:
        text = text.replace(password, "********")
    return text


def _write_json(path: Path, payload: dict) -> None:
    tmp = path.with_name(f".{path.name}.new-{os.getpid()}")
    tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, path)


def _audit(db_path: str, actor: str, target: str, outcome: str, detail: str, ip: str) -> None:
    if not db_path or not Path(db_path).exists():
        return
    try:
        conn = sqlite3.connect(db_path, timeout=5)
        try:
            conn.execute(
                "INSERT INTO audit_log(ts, actor, action, target, outcome, detail, ip) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (_now(), actor[:80] or "terminal", "terminal.bootstrap.result", target[:200], outcome, detail[:500], ip[:80]),
            )
            conn.commit()
        finally:
            conn.close()
    except sqlite3.Error:
        pass


def _disable_echo(master: int) -> None:
    try:
        attrs = termios.tcgetattr(master)
        attrs[3] &= ~termios.ECHO
        termios.tcsetattr(master, termios.TCSANOW, attrs)
    except (termios.error, OSError):
        pass


def _no_new_privs() -> bool:
    """True when the service runs with the kernel's no-new-privileges flag.

    In that mode setuid tools such as su and sudo cannot switch users, so even
    a correct password fails. The check is read-only and needs no password.
    """
    try:
        for line in Path("/proc/self/status").read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("NoNewPrivs:"):
                return line.split()[1] == "1"
    except (OSError, IndexError):
        pass
    return False


def _read_config() -> dict:
    line = sys.stdin.buffer.readline(64 * 1024)
    try:
        config = json.loads(line.decode("utf-8"))
    except Exception:  # noqa: BLE001
        return {}
    return config if isinstance(config, dict) else {}


def run(config: dict) -> int:
    password = str(config.get("password") or "")
    admin_user = str(config.get("admin_user") or "")
    script = str(config.get("script") or "")
    log_path = Path(str(config.get("log_path") or ""))
    state_path = Path(str(config.get("state_path") or ""))
    su_bin = str(config.get("su_bin") or "/bin/su")
    sudo_bin = str(config.get("sudo_bin") or "/usr/bin/sudo")
    timeout_seconds = int(config.get("timeout_seconds") or 1800)
    actor = str(config.get("actor") or "local")
    ip = str(config.get("ip") or "")
    db_path = str(config.get("db_path") or "")

    # Keep the initial state fields written by the API, add helper details.
    base_state: dict = {}
    try:
        loaded = json.loads(state_path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            base_state = loaded
    except (OSError, ValueError):
        base_state = {}

    log_path.parent.mkdir(parents=True, exist_ok=True)
    log = log_path.open("w", encoding="utf-8", errors="replace")
    try:
        os.chmod(log_path, 0o600)
    except OSError:
        pass

    step = "Starting the one-time setup"
    output_tail = ""
    prompts_sent = 0

    def note(message: str) -> None:
        nonlocal step
        step = message
        try:
            log.write(f"\n[aurora] {message}\n")
            log.flush()
        except Exception:  # noqa: BLE001 - the log may already be closed
            pass

    def finish(state: str, code: int, error: str = "") -> int:
        finished = {
            **base_state,
            "state": state,
            "exit_code": code,
            "finished_at": _now(),
            "log_path": str(log_path),
            "admin_user": admin_user,
            "step": step,
            "prompts_answered": prompts_sent,
            "output": _redact(output_tail[-1500:], password),
        }
        if error:
            finished["error"] = error
        try:
            log.write(f"\n[{state}] {error or f'exit code {code}'}\n")
            log.flush()
        except Exception:  # noqa: BLE001 - the log may already be closed
            pass
        try:
            _write_json(state_path, finished)
        except OSError:
            pass
        if state == "finished" and code == 0:
            _audit(db_path, actor, f"admin={admin_user}", "ok", f"One-time setup finished with exit code 0. Log {log_path}", ip)
        elif state == "failed" and (
            error.startswith("The Pi administrator") or "not allowed to use sudo" in error
        ):
            _audit(db_path, actor, f"admin={admin_user}", "denied", error, ip)
        else:
            _audit(db_path, actor, f"admin={admin_user}", "error", f"{error or 'Setup failed'} (exit code {code})", ip)
        return code

    if not password or not admin_user or not script:
        return finish("failed", 2, "The setup request was incomplete. Nothing was changed.")
    command = f"{shlex.quote(sudo_bin)} {shlex.quote('bash')} {shlex.quote(script)}"
    argv = [su_bin, "-", admin_user, "-c", command]
    env = {
        "PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
        "HOME": "/root",
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "TERM": "dumb",
    }
    log.write(f"Aurora one-time setup as {admin_user}\n")
    log.write(f"Command: {command}\n")
    log.flush()
    note(f"Starting the login as {admin_user} through {su_bin}. Waiting for the Pi login password prompt (su).")

    try:
        pid, master = pty.fork()
    except OSError as exc:
        return finish("failed", 1, f"Could not start the administrator login: {exc}")
    if pid == 0:  # child: new controlling terminal from pty.fork
        try:
            os.execvpe(su_bin, argv, env)
        except OSError as exc:
            try:
                os.write(2, f"could not run {su_bin}: {exc}\n".encode())
            finally:
                os._exit(127)

    _disable_echo(master)
    deadline = time.monotonic() + max(30, timeout_seconds)
    pending_text = ""
    exit_code = -1
    timed_out = False
    eof = False
    try:
        while not eof:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                timed_out = True
                break
            try:
                ready, _w, _x = select.select([master], [], [], min(0.25, remaining))
            except (OSError, ValueError):
                break
            if not ready:
                # Reap a child that exited after closing the terminal.
                try:
                    done_pid, status = os.waitpid(pid, os.WNOHANG)
                except ChildProcessError:
                    break
                if done_pid == pid:
                    exit_code = os.waitstatus_to_exitcode(status)
                    eof = True
                continue
            try:
                data = os.read(master, 4096)
            except OSError as exc:
                if exc.errno in (errno.EIO, errno.EBADF):
                    eof = True
                    break
                raise
            if not data:
                eof = True
                break
            text = _clean(data)
            if text:
                safe_text = _redact(text, password)
                try:
                    log.write(safe_text)
                    log.flush()
                except OSError:
                    pass
                output_tail = (output_tail + safe_text)[-8000:]
                pending_text = (pending_text + safe_text)[-1000:]
                if PROMPT_RE.search(pending_text) and prompts_sent < MAX_PROMPTS:
                    prompt = PROMPT_RE.search(pending_text).group(0)  # type: ignore[union-attr]
                    is_sudo = prompts_sent >= 1 or bool(SUDO_PROMPT_RE.search(prompt))
                    if is_sudo:
                        note("Answering the sudo password prompt (password hidden).")
                    else:
                        note("Answering the Pi login password prompt from su (password hidden).")
                    # Give the prompt owner time to finish changing the terminal
                    # mode (some flush pending input there) before typing.
                    time.sleep(PROMPT_SETTLE_SECONDS)
                    try:
                        os.write(master, (password + "\n").encode("utf-8"))
                    except OSError:
                        pass
                    prompts_sent += 1
                    pending_text = ""
                    if is_sudo:
                        note("Password sent to sudo. Waiting for the Aurora updater script to run and finish.")
                    else:
                        note("Password sent to su. Waiting for the sudo password prompt or the updater output.")
                    continue
                if prompts_sent >= MAX_PROMPTS and PROMPT_RE.search(pending_text):
                    note("The password prompt was shown again after the password was sent.")
                    pending_text = ""
    finally:
        if timed_out:
            try:
                os.killpg(pid, signal.SIGTERM)
            except OSError:
                pass
            time.sleep(0.5)
            try:
                os.killpg(pid, signal.SIGKILL)
            except OSError:
                pass
        try:
            os.close(master)
        except OSError:
            pass
        try:
            got_pid, status = os.waitpid(pid, 0)
            if got_pid == pid and exit_code < 0:
                exit_code = os.waitstatus_to_exitcode(status)
        except ChildProcessError:
            pass
        log.close()
        password = ""  # drop the local reference as soon as the child is done

    if timed_out:
        return finish(
            "failed",
            -1,
            f"The one-time setup did not finish in {max(30, timeout_seconds)} seconds. Last step: {step}. "
            "Nothing was changed. Read the output below, or run the two commands shown on the Terminal page over SSH.",
        )
    if exit_code == 0:
        return finish("finished", 0)
    if SUDOERS_RE.search(output_tail):
        return finish(
            "failed",
            exit_code,
            f"The Pi account '{admin_user}' is not allowed to use sudo. Nothing was changed. "
            "Add it to the sudo group on the Pi, or run the two commands shown in the Terminal page over SSH "
            "with a Pi administrator account.",
        )
    if AUTH_FAIL_RE.search(output_tail):
        where = "sudo" if prompts_sent >= 2 else "su (Pi login)"
        extra = ""
        if _no_new_privs():
            extra = (
                " Note: this Aurora service runs with the no-new-privileges flag, which blocks su and sudo "
                "even with the right password. Press 'Check setup (no password)' on the Terminal page for the fix."
            )
        return finish(
            "failed",
            exit_code,
            "The Pi administrator username or password was not correct at the "
            f"{where} step. Nothing was changed. Use your normal Pi login account and try again."
            f"{extra} If the same password works over SSH, run the two commands shown in the Terminal page over SSH.",
        )
    if NO_TTY_RE.search(output_tail) or NO_PASSWORD_RE.search(output_tail) or prompts_sent == 0:
        return finish(
            "failed",
            exit_code,
            f"The one-time setup stopped at the step '{step}' before it could finish (exit code {exit_code}). "
            "Nothing was changed. Read the output below, or run the two commands shown in the Terminal page over SSH.",
        )
    last_line = next((line.strip() for line in reversed(output_tail.splitlines()) if line.strip()), "")
    tail_note = f" Last output: {last_line[:300]}" if last_line else ""
    return finish(
        "failed",
        exit_code,
        f"The one-time setup stopped with exit code {exit_code} at the step '{step}'.{tail_note} "
        "Read the output below. Nothing else was changed by Aurora.",
    )


def main() -> int:
    config = _read_config()
    if not config:
        return 2
    try:
        return run(config)
    except Exception as exc:  # noqa: BLE001 - write a plain failure state
        state_path = Path(str(config.get("state_path") or ""))
        try:
            loaded = json.loads(state_path.read_text(encoding="utf-8"))
            base = loaded if isinstance(loaded, dict) else {}
        except Exception:  # noqa: BLE001
            base = {}
        try:
            _write_json(
                state_path,
                {
                    **base,
                    "state": "failed",
                    "exit_code": -1,
                    "finished_at": _now(),
                    "error": f"The setup helper failed: {exc}",
                },
            )
        except Exception:  # noqa: BLE001
            pass
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
