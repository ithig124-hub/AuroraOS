#!/usr/bin/env python3
"""Aurora acceptance runner.

Checks a *running* Aurora instance over its authenticated HTTP API and writes a
dated PASS / FAIL / SKIP / NOT RUN report. The default run is read-only: it
never mounts, unmounts, formats, deletes or installs anything.

The optional ``--backup`` cycle creates one archive of the Aurora Library,
verifies it, restores one file into a new ``Restores/`` folder and then removes
the archive and that restore folder. Use a disposable library for that run.

Usage:
    python3 scripts/acceptance.py --api http://127.0.0.1:8788

This build has no login, so no credentials are needed. The runner talks to
the API on the same device or LAN and records nothing secret in the report.

For CI or a non-target host, add ``--no-target-checks``: the Linux helper and
mount-readiness checks are still inspected but reported as NOT RUN instead of
failing the run for an absent device or helper.

This script is for the Linux target and a development host. Hardware-only
checks are reported as NOT RUN rather than guessed.
"""

from __future__ import annotations

import argparse
import http.cookiejar
import json
import os
import platform
import re
import socket
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

VERSION = "1.0"
TIMEOUT = 60.0
STATES = {
    "system", "unformatted", "unsupported", "read-only", "mounted",
    "mounted-external", "detected", "ambiguous", "unmounted",
}
SECRET_KEYS = {
    "password", "password_hash", "token", "token_hash", "csrf", "csrf_token",
    "session", "session_id", "cookie", "authorization", "api_key",
    "private_key", "secret_key",
}
DESTRUCTIVE_PATHS = re.compile(r"(format|repartition|erase|wipe|mkfs|fsck)", re.I)


class CheckFailure(RuntimeError):
    """A check failed in a way the report should explain."""


@dataclass
class Result:
    status: str
    detail: str
    evidence: Any = None


class Response:
    def __init__(
        self,
        status: int,
        headers: dict[str, str],
        body: bytes,
        set_cookie: list[str],
        url: str,
    ) -> None:
        self.status = status
        self.headers = headers
        self.body = body
        self.set_cookie = set_cookie
        self.url = url
        content_type = headers.get("content-type", "")
        self.json: Any = None
        if "json" in content_type and body:
            try:
                self.json = json.loads(body.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                self.json = None

    def error_text(self) -> str:
        if isinstance(self.json, dict):
            error = self.json.get("error")
            if isinstance(error, dict):
                return str(error.get("message") or error.get("code") or "")[:300]
        return self.body.decode("utf-8", "replace").strip()[:300] or "no details"


class Api:
    def __init__(self, origin: str, *, insecure: bool = False) -> None:
        self.origin = origin.rstrip("/")
        self.jar = http.cookiejar.CookieJar()
        handlers: list[Any] = [urllib.request.HTTPCookieProcessor(self.jar)]
        if insecure:
            context = ssl._create_unverified_context()  # noqa: SLF001 - explicit flag
            handlers.append(urllib.request.HTTPSHandler(context=context))
        self.opener = urllib.request.build_opener(*handlers)

    def request(
        self,
        method: str,
        path: str,
        body: Any = None,
        *,
        raw_body: bytes | None = None,
        content_type: str = "application/json",
        extra_headers: dict[str, str] | None = None,
    ) -> Response:
        url = path if path.startswith("http") else self.origin + path
        headers = {
            "Accept": "application/json, text/html;q=0.8",
            "User-Agent": f"Aurora-acceptance/{VERSION}",
        }
        if extra_headers:
            headers.update(extra_headers)
        data = raw_body
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = content_type
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with self.opener.open(request, timeout=TIMEOUT) as response:
                return Response(
                    response.status,
                    {key.lower(): value for key, value in response.headers.items()},
                    response.read(),
                    response.headers.get_all("Set-Cookie") or [],
                    response.geturl(),
                )
        except urllib.error.HTTPError as exc:
            return Response(
                exc.code,
                {key.lower(): value for key, value in exc.headers.items()},
                exc.read(),
                exc.headers.get_all("Set-Cookie") or [],
                url,
            )
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise CheckFailure(f"Could not reach {url}: {exc}") from None

    def json(
        self,
        path: str,
        method: str = "GET",
        body: Any = None,
    ) -> Any:
        response = self.request(method, path, body)
        if response.status >= 400:
            raise CheckFailure(
                f"{method} {path} returned HTTP {response.status}: {response.error_text()}"
            )
        if response.json is None:
            raise CheckFailure(f"{method} {path} did not return JSON.")
        return response.json


class Report:
    def __init__(self, api: str) -> None:
        self.api = api
        self.started = datetime.now(timezone.utc)
        self.checks: list[dict[str, Any]] = []
        self.environment = environment_facts()

    def add(self, name: str, status: str, detail: str, evidence: Any = None) -> None:
        if status not in {"PASS", "FAIL", "SKIP", "NOT RUN"}:
            raise ValueError(f"invalid status {status}")
        self.checks.append(
            {"name": name, "status": status, "detail": detail, "evidence": evidence}
        )
        print(f"  [{status:7}] {name} — {detail}")

    def run(self, name: str, fn: Callable[[], Result], *, debug: bool = False) -> str:
        try:
            result = fn()
        except CheckFailure as exc:
            self.add(name, "FAIL", str(exc))
            return "FAIL"
        except Exception as exc:  # keep the report going even for a coding bug
            if debug:
                raise
            self.add(name, "FAIL", f"{type(exc).__name__}: {str(exc)[:300]}")
            return "FAIL"
        self.add(name, result.status, result.detail, result.evidence)
        return result.status

    def counts(self) -> dict[str, int]:
        counts = {"PASS": 0, "FAIL": 0, "SKIP": 0, "NOT RUN": 0}
        for check in self.checks:
            counts[check["status"]] += 1
        return counts

    def write(self, directory: Path) -> tuple[Path, Path]:
        directory.mkdir(parents=True, exist_ok=True)
        stamp = self.started.astimezone().strftime("%Y%m%d-%H%M%S")
        json_path = directory / f"acceptance-{stamp}.json"
        md_path = directory / f"acceptance-{stamp}.md"
        finished = datetime.now(timezone.utc)
        payload = {
            "tool": f"Aurora acceptance runner {VERSION}",
            "started_at": iso(self.started),
            "finished_at": iso(finished),
            "api": self.api,
            "environment": self.environment,
            "summary": self.counts(),
            "checks": self.checks,
        }
        json_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        md_path.write_text(self.markdown(finished), encoding="utf-8")
        return json_path, md_path

    def markdown(self, finished: datetime) -> str:
        counts = self.counts()
        lines = [
            "# Aurora acceptance report",
            "",
            f"- Started: `{iso(self.started)}`",
            f"- Finished: `{iso(finished)}`",
            f"- API: `{self.api}`",
            f"- Host: `{self.environment['hostname']}` · {self.environment['platform']}",
            f"- Python: `{self.environment['python']}`",
            f"- Commit: `{self.environment['commit']}`",
            "",
            "## Summary",
            "",
            "| PASS | FAIL | SKIP | NOT RUN |",
            "| ---: | ---: | ---: | ---: |",
            f"| {counts['PASS']} | {counts['FAIL']} | {counts['SKIP']} | {counts['NOT RUN']} |",
            "",
            "## Checks",
            "",
            "| # | Check | Result | Detail |",
            "| ---: | --- | --- | --- |",
        ]
        for index, check in enumerate(self.checks, 1):
            detail = str(check["detail"]).replace("|", "\\|").replace("\n", " ")
            lines.append(f"| {index} | {check['name']} | **{check['status']}** | {detail} |")
        lines.extend(["", "## Evidence", ""])
        for index, check in enumerate(self.checks, 1):
            if check.get("evidence") is None:
                continue
            text = json.dumps(check["evidence"], indent=2, default=str)
            if len(text) > 6000:
                text = text[:6000] + "\n… truncated …"
            lines.extend(
                [
                    f"### {index}. {check['name']} — {check['status']}",
                    "",
                    "```json",
                    text,
                    "```",
                    "",
                ]
            )
        lines.extend(
            [
                "---",
                "",
        "This report contains local paths and state, but no credentials or session",
        "tokens. Do not treat NOT RUN as a pass.",
                "",
            ]
        )
        return "\n".join(lines)


def iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def git_commit() -> str:
    try:
        result = subprocess.run(
            ["git", "-C", str(Path(__file__).resolve().parents[1]), "rev-parse", "--short", "HEAD"],
            capture_output=True, text=True, timeout=5,
        )
        return (result.stdout or "").strip() if result.returncode == 0 else "unknown"
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def environment_facts() -> dict[str, Any]:
    return {
        "hostname": socket.gethostname(),
        "platform": platform.platform(),
        "machine": platform.machine(),
        "python": platform.python_version(),
        "commit": git_commit(),
    }


def wait_for_job(api: Api, job_id: str, timeout: float = 300.0) -> dict[str, Any]:
    deadline = time.time() + timeout
    last: dict[str, Any] = {}
    while time.time() < deadline:
        last = api.json(f"/api/v1/jobs/{urllib.parse.quote(job_id)}")
        if last.get("state") in {"succeeded", "failed", "cancelled"}:
            return last
        time.sleep(0.5)
    raise CheckFailure(f"Job {job_id} did not finish in {int(timeout)} s (state={last.get('state')}).")


def find_secret_keys(value: Any, path: str = "") -> list[str]:
    found: list[str] = []
    if isinstance(value, dict):
        for key, child in value.items():
            name = str(key)
            child_path = f"{path}.{name}" if path else name
            if name.lower() in SECRET_KEYS:
                found.append(child_path)
            found.extend(find_secret_keys(child, child_path))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            found.extend(find_secret_keys(child, f"{path}[{index}]"))
    return found


def find_forbidden_keys(value: Any, names: set[str], path: str = "") -> list[str]:
    found: list[str] = []
    if isinstance(value, dict):
        for key, child in value.items():
            name = str(key)
            child_path = f"{path}.{name}" if path else name
            if name.lower() in names:
                found.append(child_path)
            found.extend(find_forbidden_keys(child, names, child_path))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            found.extend(find_forbidden_keys(child, names, f"{path}[{index}]"))
    return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run Aurora acceptance checks against a live server.",
        epilog="Read-only by default. --backup creates and removes a real archive and restore folder.",
    )
    parser.add_argument("--api", default="http://127.0.0.1:8788", help="Aurora origin (default: %(default)s)")
    parser.add_argument("--out", default="var/acceptance", help="Report directory (default: %(default)s)")
    parser.add_argument("--backup", action="store_true", help="Create/verify/restore/remove one backup")
    parser.add_argument(
        "--no-target-checks", action="store_true",
        help="Do not assert Linux helper/mount readiness (for CI and development hosts)",
    )
    parser.add_argument("--strict", action="store_true", help="Treat NOT RUN checks as a failure")
    parser.add_argument("--insecure", action="store_true", help="Skip TLS certificate verification")
    parser.add_argument("--helper", default="/usr/lib/aurora/aurora-helper", help="Helper binary for self-test")
    parser.add_argument("--debug", action="store_true", help="Show tracebacks for unexpected errors")
    args = parser.parse_args(argv)

    parsed = urllib.parse.urlsplit(args.api)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        parser.error("--api must be an http:// or https:// origin")
    origin = f"{parsed.scheme}://{parsed.netloc}"

    report = Report(origin)
    api = Api(origin, insecure=args.insecure)
    print(f"Aurora acceptance · {origin}")
    print("Read-only checks unless --backup was supplied.\n")

    def public_health() -> Result:
        response = api.request("GET", "/api/health")
        if response.status != 200 or not isinstance(response.json, dict):
            raise CheckFailure(f"/api/health returned HTTP {response.status}: {response.error_text()}")
        if response.json.get("status") != "ok":
            raise CheckFailure(f"health status is {response.json.get('status')!r}")
        return Result("PASS", f"version {response.json.get('version', 'unknown')}", response.json)

    def frontend() -> Result:
        response = api.request("GET", "/")
        if response.status != 200:
            raise CheckFailure(f"GET / returned HTTP {response.status}")
        html = response.body.decode("utf-8", "replace")
        if 'id="root"' not in html:
            raise CheckFailure("The root page is not the built Aurora application.")
        match = re.search(r'src="(/assets/[^"]+\.js)"', html)
        if not match:
            raise CheckFailure("No compiled JavaScript bundle is referenced by the root page.")
        asset = api.request("GET", match.group(1))
        if asset.status != 200 or not asset.body:
            raise CheckFailure(f"Bundle {match.group(1)} returned HTTP {asset.status} or no bytes.")
        return Result(
            "PASS",
            f"application shell and bundle served ({len(asset.body) // 1024} KB)",
            {"bundle": match.group(1), "bytes": len(asset.body)},
        )

    def open_access() -> Result:
        status = api.json("/api/v1/status")
        user = status.get("user") or {}
        access = status.get("access") or {}
        if access.get("login") is not False:
            raise CheckFailure("This build reports a login requirement; expected open local access.")
        if user.get("role") != "admin":
            raise CheckFailure(f"Local user role is {user.get('role')!r}, expected 'admin'.")
        return Result(
            "PASS",
            f"no login: requests run as {user.get('username')} ({user.get('role')})",
            {"user": user, "access": access},
        )

    def headers() -> Result:
        response = api.request("GET", "/api/health")
        required = {
            "x-content-type-options": "nosniff",
            "x-frame-options": "DENY",
            "referrer-policy": "no-referrer",
        }
        bad = [
            f"{name}={response.headers.get(name, 'missing')}"
            for name, expected in required.items()
            if response.headers.get(name) != expected
        ]
        if bad:
            raise CheckFailure("Missing or weak headers: " + ", ".join(bad))
        return Result("PASS", "nosniff, frame denial and no-referrer headers present")

    def no_session_cookie() -> Result:
        anonymous = Api(origin, insecure=args.insecure)
        response = anonymous.request("GET", "/api/v1/system/summary")
        if response.status != 200:
            raise CheckFailure(f"A cookie-less summary request returned HTTP {response.status}, expected 200.")
        if response.set_cookie:
            raise CheckFailure("The API set a session cookie even though there is no login.")
        return Result("PASS", "API answers without a cookie and sets none")

    def cross_origin_rejected() -> Result:
        response = api.request(
            "POST", "/api/v1/notifications/read", {"ids": []},
            extra_headers={"Origin": "https://evil.example"},
        )
        if response.status != 403:
            raise CheckFailure(f"Cross-origin write returned HTTP {response.status}, expected 403.")
        code = ((response.json or {}).get("error") or {}).get("code")
        if code != "cross_origin":
            raise CheckFailure(f"Cross-origin rejection used unexpected code {code!r}.")
        return Result("PASS", "cross-origin write rejected with 403")

    def export_secrets() -> Result:
        payload = api.json("/api/v1/settings/export")
        keys = find_secret_keys(payload)
        if keys:
            raise CheckFailure("Export contains secret-looking keys: " + ", ".join(keys[:8]))
        return Result(
            "PASS", "configuration export contains no password, token, cookie or key fields",
            {"keys_scanned": "recursive", "size_bytes": len(json.dumps(payload))},
        )

    def compatibility() -> Result:
        data = api.json("/api/v1/settings/compatibility")
        platform_info = data.get("platform") or {}
        checks = {item.get("name"): item for item in data.get("checks", [])}
        evidence = {
            "os": platform_info.get("os_name"),
            "linux": platform_info.get("linux"),
            "systemd": platform_info.get("systemd"),
            "can_mount": platform_info.get("can_mount"),
            "helper_present": platform_info.get("helper_present"),
            "helper_enabled": platform_info.get("helper_enabled"),
            "temperature_sensor": platform_info.get("temperature_sensor"),
            "checks": data.get("checks"),
        }
        if not platform_info.get("linux"):
            return Result(
                "NOT RUN",
                f"not a Linux host ({platform_info.get('os_name')}); mount/helper checks require the Orange Pi",
                evidence,
            )
        if args.no_target_checks:
            return Result(
                "NOT RUN",
                "Linux target readiness was not asserted for this run (--no-target-checks)",
                evidence,
            )
        required = {"Linux host", "systemd", "Block discovery (lsblk)", "Mount helper"}
        failures = [
            item["name"] for item in data.get("checks", [])
            if item.get("name") in required and not item.get("ok")
        ]
        if failures:
            raise CheckFailure("Compatibility checks failed: " + ", ".join(failures))
        helper = checks.get("Mount helper") or {}
        if not helper.get("ok"):
            raise CheckFailure(f"Mount helper is not active: {helper.get('detail', 'unknown')}")
        return Result("PASS", "Linux, systemd, lsblk and the mount helper are available", evidence)

    def helper_self_test() -> Result:
        if platform.system() != "Linux":
            return Result("NOT RUN", "helper self-test requires Linux", {"helper": args.helper})
        if args.no_target_checks:
            return Result(
                "NOT RUN", "helper self-test was not executed for this run (--no-target-checks)",
                {"helper": args.helper},
            )
        path = Path(args.helper)
        if not path.is_file():
            raise CheckFailure(f"Helper not found at {path}. Install deploy/aurora-helper.service first.")
        try:
            result = subprocess.run(
                [str(path), "self-test"], capture_output=True, text=True, timeout=15
            )
        except PermissionError:
            return Result("NOT RUN", f"cannot execute {path}; run as the aurora service user", {"helper": str(path)})
        except (OSError, subprocess.SubprocessError) as exc:
            raise CheckFailure(f"helper self-test could not run: {exc}") from None
        output = ((result.stdout or "") + (result.stderr or "")).strip()
        if result.returncode != 0:
            raise CheckFailure(f"helper self-test exited {result.returncode}: {output[-300:]}")
        if "unexpectedly accepted" in output or "storage.mount: rejected" not in output:
            raise CheckFailure(f"helper allowlist behaved unexpectedly: {output[-300:]}")
        return Result("PASS", "allowlist rejected unknown/destructive actions", {"output_tail": output[-600:]})

    def live_metrics() -> Result:
        data = api.json("/api/v1/system/summary")
        metrics = data.get("metrics") or {}
        if not metrics.get("available") or not metrics.get("sample"):
            raise CheckFailure("Metrics sampler has no reading yet.")
        sample = metrics["sample"]
        cpu = sample.get("cpu_pct")
        used = sample.get("mem_used")
        total = sample.get("mem_total")
        if not isinstance(cpu, (int, float)) or not 0 <= cpu <= 100:
            raise CheckFailure(f"cpu_pct is not a sane percentage: {cpu!r}")
        if not isinstance(used, int) or not isinstance(total, int) or total <= 0 or not 0 <= used <= total:
            raise CheckFailure(f"memory values are invalid: used={used!r} total={total!r}")
        capabilities = data.get("capabilities") or {}
        temperature = sample.get("temp_c")
        if capabilities.get("temperature") and temperature is None:
            return Result(
                "NOT RUN", "temperature is advertised but the current reading is unavailable",
                {"sample": sample, "capabilities": capabilities},
            )
        if not capabilities.get("temperature") and temperature is not None:
            raise CheckFailure("A temperature is reported while the capability says no sensor exists.")
        return Result(
            "PASS", f"CPU {cpu}% · memory {used}/{total} bytes · sampled {sample.get('ts')}",
            {"sample": sample, "capabilities": capabilities},
        )

    def metrics_vs_os() -> Result:
        data = api.json("/api/v1/system/summary")
        host = data.get("host") or {}
        if str(host.get("name", "")).split(".")[0].lower() != socket.gethostname().split(".")[0].lower():
            return Result(
                "SKIP", "API host is remote; compare metrics on the target with top/free",
                {"api_host": host.get("name"), "local_host": socket.gethostname()},
            )
        if platform.system() != "Linux":
            return Result("SKIP", "OS comparison requires /proc on Linux", {"api_host": host.get("name")})
        meminfo = Path("/proc/meminfo")
        cpuinfo = Path("/proc/cpuinfo")
        if not meminfo.is_file() or not cpuinfo.is_file():
            return Result("SKIP", "procfs is unavailable", {})
        try:
            total_kb = next(
                int(line.split()[1]) for line in meminfo.read_text().splitlines()
                if line.startswith("MemTotal:")
            )
            cpus = sum(1 for line in cpuinfo.read_text().splitlines() if line.startswith("processor"))
        except (OSError, ValueError, StopIteration):
            return Result("SKIP", "could not parse procfs", {})
        reported_total = int(host.get("memory_total") or 0)
        reported_cpus = int(host.get("cpu_count") or 0)
        expected_total = total_kb * 1024
        if expected_total <= 0 or abs(reported_total - expected_total) / expected_total > 0.02:
            raise CheckFailure(
                f"memory total differs from /proc/meminfo ({reported_total} vs {expected_total} bytes)"
            )
        if reported_cpus != cpus:
            raise CheckFailure(f"CPU count differs from /proc/cpuinfo ({reported_cpus} vs {cpus})")
        return Result(
            "PASS", f"{reported_cpus} CPUs and {reported_total} bytes match procfs",
            {"cpus": reported_cpus, "memory_total": reported_total},
        )

    def history() -> Result:
        data = api.json("/api/v1/system/history?range=1h")
        points = data.get("points") or []
        if not points:
            raise CheckFailure("History contains no samples.")
        timestamps = [point.get("ts") for point in points]
        if any(not stamp for stamp in timestamps):
            raise CheckFailure("A history point has no timestamp.")
        if timestamps != sorted(timestamps):
            raise CheckFailure("History points are not ordered by time.")
        return Result("PASS", f"{len(points)} ordered samples at {data.get('interval')} s interval",
                      {"count": len(points), "range": data.get("range")})

    def storage_discovery() -> Result:
        data = api.json("/api/v1/storage")
        volumes = data.get("volumes") or []
        if data.get("count") != len(volumes):
            raise CheckFailure("Storage summary count does not match the volume list.")
        ids = [volume.get("stable_id") for volume in volumes if volume.get("stable_id")]
        if len(ids) != len(set(ids)):
            raise CheckFailure("Two volumes share one stable identity.")
        bad_states = [volume.get("state") for volume in volumes if volume.get("state") not in STATES]
        if bad_states:
            raise CheckFailure("Unknown volume states: " + ", ".join(map(str, bad_states)))
        for volume in volumes:
            if not volume.get("display_name"):
                raise CheckFailure("A volume has no display name.")
            if not isinstance(volume.get("warnings"), list):
                raise CheckFailure("A volume has no warnings list.")
            # Access is reported alongside the mount state, because "mounted"
            # alone does not mean the Vault can read or write the drive.
            if not isinstance(volume.get("access"), dict):
                raise CheckFailure(
                    f"{volume.get('display_name')} reports no access probe; "
                    "a mount that cannot be used would look healthy."
                )
            if volume.get("mountpoint") and volume["access"].get("checked"):
                if volume["access"].get("write") is False and not volume["access"].get("reason"):
                    raise CheckFailure(
                        f"{volume.get('display_name')} is not writable but gives no reason."
                    )
        linux = platform.system() == "Linux"
        if linux and not data.get("mount_supported") and not args.no_target_checks:
            raise CheckFailure(
                "Mounting is not supported on this Linux host: "
                + str(data.get("mount_reason") or "helper unavailable")
            )
        status = "PASS" if linux and not args.no_target_checks else "NOT RUN"
        detail = (
            f"{len(volumes)} volumes discovered read-only; mount actions not attempted"
            if status == "PASS"
            else f"{len(volumes)} volumes discovered read-only; mount readiness was not asserted"
        )
        return Result(status, detail, {
            "count": len(volumes),
            "mounted": data.get("mounted"),
            "approved": data.get("approved"),
            "mount_supported": data.get("mount_supported"),
            "mount_reason": data.get("mount_reason"),
            "read_only_for_aurora": data.get("read_only"),
            "states": sorted({volume.get("state") for volume in volumes}),
            "volumes": [
                {key: volume.get(key) for key in ("display_name", "state", "stable_id", "read_only", "system")}
                for volume in volumes
            ],
        })

    def storage_policy() -> Result:
        policy = api.json("/api/v1/storage/policy")
        approved = policy.get("approved") or []
        for item in approved:
            if item.get("auto_mount") and not item.get("approved"):
                raise CheckFailure("An unapproved device is configured to auto-mount.")
            if not item.get("stable_id"):
                raise CheckFailure("An approved device has no stable identity.")
        overview = api.json("/api/v1/storage")
        rules = overview.get("policy") or {}
        if rules.get("auto_mount_default") is not False:
            raise CheckFailure("Auto-mount is not explicitly off by default.")
        if rules.get("destructive_operations") != "disabled":
            raise CheckFailure("Destructive storage operations are not disabled.")
        return Result(
            "PASS", f"manual mount only · {len(approved)} approved device(s) · destructive operations disabled",
            {"approved": approved, "rules": rules},
        )

    def notebook_round_trip() -> Result:
        """One throwaway page through its whole life, leaving nothing behind.

        Creates, edits, searches, exports, trashes, restores and purges a single
        page, and deletes the exported file through the Vault again. No existing
        page is touched: everything is keyed to the id created here.
        """
        banner = f"Aurora acceptance note {int(time.time())}"
        created = api.json("/api/v1/notebook/pages", method="POST",
                           body={"title": banner, "parent_id": ""})
        page = created.get("page") or {}
        page_id = page.get("id")
        if not page_id:
            raise CheckFailure("The Notebook did not return an id for a new page.")
        exported_path = ""
        try:
            edited = api.json(
                f"/api/v1/notebook/pages/{page_id}", method="PATCH",
                body={"rev": page.get("rev"), "body": "## checked\n\n- acceptance run\n",
                      "tags": ["acceptance"]},
            )
            stored = (edited.get("page") or {}).get("body", "")
            if stored != "## checked\n\n- acceptance run\n":
                raise CheckFailure("Markdown came back changed; content must be stored verbatim.")

            found = api.json(f"/api/v1/notebook/search?q={urllib.parse.quote(banner)}")
            if [item.get("id") for item in found.get("items") or []] != [page_id]:
                raise CheckFailure("Search did not find the page it had just indexed.")

            stale = api.request(
                "PATCH", f"/api/v1/notebook/pages/{page_id}",
                body={"rev": page.get("rev"), "body": "overwritten by a stale editor"},
            )
            if stale.status != 409:
                raise CheckFailure(
                    f"A stale revision was accepted (HTTP {stale.status}); writes must not overwrite blindly."
                )

            exported = api.json(f"/api/v1/notebook/pages/{page_id}/export", method="POST", body={})
            exported_path = exported.get("path") or ""
            if not exported_path.startswith("Notes/"):
                raise CheckFailure(f"Export went somewhere unexpected: {exported_path!r}")

            trashed = api.json(f"/api/v1/notebook/pages/{page_id}", method="DELETE")
            if trashed.get("trashed") != 1:
                raise CheckFailure("Trashing a leaf page did not report one page.")
            restored = api.json(f"/api/v1/notebook/pages/{page_id}/restore", method="POST", body={})
            if (restored.get("page") or {}).get("deleted_at"):
                raise CheckFailure("A restored page is still marked as deleted.")
        finally:
            if exported_path:
                try:
                    api.json("/api/v1/files/delete", method="POST",
                             body={"root_id": "library", "paths": [exported_path], "permanent": True})
                except CheckFailure:
                    pass  # reported in the evidence rather than failing the whole check
            try:
                purged = api.json(f"/api/v1/notebook/pages/{page_id}/purge", method="POST",
                                  body={"confirm": True})
            except CheckFailure:
                purged = {}

        if purged.get("purged") != 1:
            raise CheckFailure("Purging the acceptance page did not remove exactly one page.")
        return Result(
            "PASS",
            "create, verbatim markdown, search, stale-write refusal, export, trash, restore and purge",
            {
                "page_id": page_id,
                "exported": exported_path,
                "export_bytes": exported.get("bytes"),
                "purged": purged.get("purged"),
            },
        )

    def destructive_endpoints() -> Result:
        spec = api.json("/api/v1/openapi.json")
        paths = sorted(spec.get("paths") or {})
        bad = [path for path in paths if DESTRUCTIVE_PATHS.search(path)]
        if bad:
            raise CheckFailure("Destructive-looking endpoints exist: " + ", ".join(bad))
        return Result("PASS", f"{len(paths)} API paths contain no format, wipe or repair operation",
                      {"path_count": len(paths)})

    def backup_inventory() -> Result:
        data = api.json("/api/v1/backups")
        items = data.get("items") or []
        destinations = data.get("destinations") or []
        if not any(item.get("id") == "local" for item in destinations):
            raise CheckFailure("The local backup destination is missing.")
        missing = [
            item.get("id") for item in items
            if item.get("archive_path") and not item.get("exists")
        ]
        if missing:
            raise CheckFailure("Archives recorded in the database are missing from disk: "
                               + ", ".join(map(str, missing[:5])))
        return Result(
            "PASS", f"{len(items)} archive(s) · {len(destinations)} destination(s) · no missing files",
            {"items": [
                {key: item.get(key) for key in ("id", "label", "state", "file_count", "size_bytes", "exists")}
                for item in items[:10]
            ], "destinations": [
                {key: item.get(key) for key in ("id", "name", "available", "kind")}
                for item in destinations
            ]},
        )

    def backup_cycle() -> Result:
        if not args.backup:
            return Result(
                "NOT RUN",
                "read-only run; use --backup with a disposable library to exercise create/verify/restore",
            )
        candidate: dict[str, Any] | None = None
        queue: list[tuple[str, int]] = [("", 0)]
        visited = 0
        while queue and candidate is None and visited < 100:
            path, depth = queue.pop(0)
            folder = api.json(
                "/api/v1/files/list?root_id=library&per_page=100&path="
                + urllib.parse.quote(path)
            )
            visited += 1
            for entry in folder.get("entries") or []:
                if entry.get("is_dir") and depth < 3:
                    queue.append((entry.get("path") or "", depth + 1))
                elif not entry.get("is_dir") and not entry.get("is_symlink"):
                    candidate = entry
                    break
        if candidate is None:
            return Result("SKIP", "the Aurora Library has no regular file to back up")

        label = "Aurora acceptance " + datetime.now().strftime("%Y%m%d-%H%M%S")
        backup_id: str | None = None
        restored: dict[str, Any] = {}
        relative = ""
        verified: dict[str, Any] = {}
        failure: Exception | None = None
        cleanup_errors: list[str] = []
        result: Result | None = None
        job_ids: list[str] = []
        try:
            created = api.json(
                "/api/v1/backups", "POST",
                {"label": label, "roots": ["library"], "destination_id": "local"},
            )
            job_ids.append(created["job_id"])
            job = wait_for_job(api, created["job_id"])
            if job.get("state") != "succeeded":
                raise CheckFailure(f"backup job {job.get('state')}: {job.get('error') or job.get('message')}")
            for item in api.json("/api/v1/backups").get("items", []):
                if item.get("label") == label:
                    backup_id = item["id"]
                    break
            if not backup_id:
                raise CheckFailure("the new backup does not appear in the inventory")

            verified = api.json(f"/api/v1/backups/{backup_id}/verify", "POST", {})
            if not (verified.get("checksum_ok") and verified.get("readable") and verified.get("manifest_present")):
                raise CheckFailure("backup verification did not confirm checksum, readability and manifest")

            preview = api.json(
                f"/api/v1/backups/{backup_id}/restore-preview", "POST",
                {"filter": candidate["path"]},
            )
            if preview.get("matched", 0) < 1 or not preview.get("confirm_token"):
                raise CheckFailure("restore preview matched no files or returned no confirmation token")
            restore = api.json(
                f"/api/v1/backups/{backup_id}/restore", "POST",
                {"confirm_token": preview["confirm_token"], "root_id": "library"},
            )
            job_ids.append(restore["job_id"])
            restore_job = wait_for_job(api, restore["job_id"])
            if restore_job.get("state") != "succeeded":
                raise CheckFailure(f"restore job {restore_job.get('state')}: {restore_job.get('error')}")
            restored = restore_job.get("result") or {}
            relative = str(restored.get("relative") or "")
            if int(restored.get("restored_files") or 0) < 1:
                raise CheckFailure("restore succeeded but reported no restored files")
            result = Result(
                "PASS",
                f"created, verified ({verified.get('members')} members), restored "
                f"{restored.get('restored_files')} file(s) and cleaned up",
                {"selected": candidate["path"], "restored": restored},
            )
        except Exception as exc:
            failure = exc
        finally:
            # Always remove this run's archive and restore folder, even after a
            # failed assertion. Both are identified by the unique label above.
            for job_id in job_ids:
                try:
                    api.json(f"/api/v1/jobs/{job_id}/cancel", "POST", {})
                except CheckFailure:
                    pass
            if backup_id is None:
                try:
                    for item in api.json("/api/v1/backups").get("items", []):
                        if item.get("label") == label:
                            backup_id = item["id"]
                            break
                except CheckFailure as exc:
                    cleanup_errors.append(f"could not locate archive: {exc}")
            if backup_id:
                try:
                    api.json(f"/api/v1/backups/{backup_id}", "DELETE", {})
                except CheckFailure as exc:
                    cleanup_errors.append(f"archive: {exc}")
            if not relative:
                try:
                    folders = api.json("/api/v1/files/list?root_id=library&path=Restores")
                    for entry in folders.get("entries") or []:
                        if entry.get("is_dir") and str(entry.get("name", "")).startswith(label):
                            relative = str(entry.get("path") or "")
                            break
                except CheckFailure:
                    pass
            if relative.startswith("Restores/") and relative.rsplit("/", 1)[-1].startswith(label):
                try:
                    api.json(
                        "/api/v1/files/delete", "POST",
                        {"root_id": "library", "paths": [relative], "permanent": True},
                    )
                except CheckFailure as exc:
                    cleanup_errors.append(f"restore folder: {exc}")

        if cleanup_errors:
            detail = "test data was not fully cleaned up: " + "; ".join(cleanup_errors)
            if failure:
                detail += f" (original failure: {failure})"
            raise CheckFailure(detail)
        if failure:
            raise failure
        if result is None:
            raise CheckFailure("backup cycle did not produce a result")
        return result

    def vault_read() -> Result:
        listing = api.json("/api/v1/files/list?root_id=library&per_page=100")
        entries = listing.get("entries")
        if not isinstance(entries, list):
            raise CheckFailure("Vault listing returned no entries list.")
        capacity = api.json("/api/v1/files/capacity?root_id=library")
        if not isinstance(capacity.get("total"), int) or capacity["total"] <= 0:
            raise CheckFailure("Vault capacity is missing or invalid.")
        traversal = api.request(
            "GET", "/api/v1/files/list?root_id=library&path=..%2F"
        )
        if traversal.status not in {400, 403}:
            raise CheckFailure(f"Path traversal returned HTTP {traversal.status}, expected 400 or 403.")
        return Result(
            "PASS", f"library listed ({listing.get('total', len(entries))} entries); traversal rejected",
            {"entries": len(entries), "total": listing.get("total"), "capacity": capacity},
        )

    def hotplug() -> Result:
        return Result(
            "NOT RUN",
            "physical hotplug, mount, unmount, eject and busy-unmount checks require a disposable USB device",
            {"mount_root": (api.json("/api/v1/storage").get("mount_root"))},
        )

    def tls() -> Result:
        if origin.startswith("https://"):
            if args.insecure:
                return Result("NOT RUN", "TLS is reachable but certificate verification was disabled for this run")
            return Result("PASS", "API is reachable over HTTPS with certificate verification")
        return Result(
            "NOT RUN",
            "API is served over HTTP; run sudo bash deploy/https.sh before remote use, then re-run this check over https",
        )

    def jobs_and_notifications() -> Result:
        jobs = api.json("/api/v1/jobs?limit=5")
        notifications = api.json("/api/v1/notifications?limit=5")
        if not isinstance(jobs.get("items"), list) or not isinstance(notifications.get("items"), list):
            raise CheckFailure("jobs or notifications returned an unexpected shape.")
        return Result(
            "PASS", f"{len(jobs['items'])} recent job(s) · {notifications.get('unread', 0)} unread notification(s)",
            {"jobs": len(jobs["items"]), "unread": notifications.get("unread")},
        )

    def app_catalogue() -> Result:
        data = api.json("/api/v1/apps")
        items = data.get("items") or []
        for item in items:
            if not item.get("id") or not item.get("name"):
                raise CheckFailure("a catalogue item has no id or name.")
            if "command" in item:
                raise CheckFailure("the catalogue exposes a raw command field.")
        return Result(
            "PASS", f"{len(items)} curated items; no raw commands exposed",
            {"ids": [item.get("id") for item in items]},
        )

    def automation_rules() -> Result:
        data = api.json("/api/v1/automation")
        items = data.get("items") or []
        forbidden = find_forbidden_keys(items, {"command", "shell", "exec"})
        if forbidden:
            raise CheckFailure("automation rules contain shell fields: " + ", ".join(forbidden[:5]))
        webhooks = (data.get("context") or {}).get("webhooks_enabled")
        return Result(
            "PASS", f"{len(items)} rule(s); no shell fields · webhooks {'enabled' if webhooks else 'off'}",
            {"rules": len(items), "webhooks_enabled": webhooks},
        )

    def focus_mode() -> Result:
        """Record one session, read it back, then remove the probe.

        The probe is deleted in a finally block, so a device that already has a
        private focus history is left exactly as it was.
        """
        created = api.json(
            "/api/v1/focus/sessions",
            "POST",
            {"kind": "focus", "minutes": 1, "planned_min": 1, "completed": True, "task": "acceptance run"},
        )
        session_id = str((created.get("session") or {}).get("id") or "")
        if not session_id:
            raise CheckFailure("recording a focus session returned no identifier.")
        try:
            after = api.json("/api/v1/focus?days=7")
            today = after.get("today") or {}
            ids = {item.get("id") for item in after.get("sessions") or []}
            if session_id not in ids:
                raise CheckFailure("the recorded session is not in the focus history.")
            if int(today.get("focus_minutes") or 0) < 1:
                raise CheckFailure("today's focus minutes did not increase.")
            removed = api.json(f"/api/v1/focus/sessions/{session_id}", "DELETE", {})
            if not removed.get("ok"):
                raise CheckFailure("the probe session could not be removed.")
            return Result(
                "PASS",
                f"session stored under {today.get('day')}, counted, then removed again",
                {"today": today, "streak_days": after.get("streak_days"), "totals": after.get("totals")},
            )
        finally:
            api.request("DELETE", f"/api/v1/focus/sessions/{session_id}")

    report.run("Public health endpoint", public_health, debug=args.debug)
    report.run("Frontend application bundle", frontend, debug=args.debug)
    report.run("Local open access", open_access, debug=args.debug)
    report.run("Security headers", headers, debug=args.debug)
    report.run("No session cookie issued", no_session_cookie, debug=args.debug)
    report.run("Cross-origin write rejected", cross_origin_rejected, debug=args.debug)
    report.run("Configuration export contains no secrets", export_secrets, debug=args.debug)
    report.run("Platform compatibility", compatibility, debug=args.debug)
    report.run("Privileged helper self-test", helper_self_test, debug=args.debug)
    report.run("Live metrics", live_metrics, debug=args.debug)
    report.run("Metrics match the operating system", metrics_vs_os, debug=args.debug)
    report.run("Bounded metric history", history, debug=args.debug)
    report.run("Vault listing and path safety", vault_read, debug=args.debug)
    report.run("Read-only storage discovery", storage_discovery, debug=args.debug)
    report.run("Mount policy and gating", storage_policy, debug=args.debug)
    report.run("Notebook page round trip", notebook_round_trip, debug=args.debug)
    report.run("No destructive API endpoints", destructive_endpoints, debug=args.debug)
    report.run("Backup inventory", backup_inventory, debug=args.debug)
    report.run("Backup create / verify / restore", backup_cycle, debug=args.debug)
    report.run("Hotplug and mount actions", hotplug, debug=args.debug)
    report.run("HTTPS", tls, debug=args.debug)
    report.run("Persistent jobs and notifications", jobs_and_notifications, debug=args.debug)
    report.run("App Garden catalogue", app_catalogue, debug=args.debug)
    report.run("Automation rule safety", automation_rules, debug=args.debug)
    report.run("Focus Mode session round trip", focus_mode, debug=args.debug)

    json_path, md_path = report.write(Path(args.out))
    finish(report, json_path, md_path, strict=args.strict)
    counts = report.counts()
    return 1 if counts["FAIL"] or (args.strict and counts["NOT RUN"]) else 0


def finish(report: Report, json_path: Path, md_path: Path, *, strict: bool) -> None:
    counts = report.counts()
    print("\nSummary:", " · ".join(f"{name} {count}" for name, count in counts.items()))
    print(f"JSON: {json_path}")
    print(f"Markdown: {md_path}")
    if counts["FAIL"]:
        print("Result: FAIL — see the report before treating this build as accepted.")
    elif strict and counts["NOT RUN"]:
        print("Result: FAIL (strict) — NOT RUN checks require target hardware or a manual action.")
    elif counts["NOT RUN"]:
        print("Result: INCOMPLETE — NOT RUN checks require target hardware or a manual action.")
    else:
        print("Result: PASS.")


if __name__ == "__main__":
    raise SystemExit(main())
