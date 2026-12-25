"""Hardened subprocess helper.

Aurora never builds shell strings. Callers pass an argv list that comes from
code (or from a strict allowlist), never from a request body.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass


@dataclass
class CommandResult:
    argv: list[str]
    code: int
    stdout: str
    stderr: str
    timed_out: bool = False

    @property
    def ok(self) -> bool:
        return self.code == 0 and not self.timed_out


def run(argv: list[str], timeout: float = 10.0) -> CommandResult:
    try:
        completed = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            timeout=timeout,
            shell=False,
            check=False,
            errors="replace",
        )
        return CommandResult(
            argv=argv,
            code=completed.returncode,
            stdout=completed.stdout or "",
            stderr=completed.stderr or "",
        )
    except FileNotFoundError:
        return CommandResult(argv=argv, code=127, stdout="", stderr="command not found")
    except subprocess.TimeoutExpired:
        return CommandResult(argv=argv, code=124, stdout="", stderr="timed out", timed_out=True)
    except OSError as exc:  # permission denied and friends
        return CommandResult(argv=argv, code=126, stdout="", stderr=str(exc))
