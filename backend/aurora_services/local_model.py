"""Aurora's own model: download it, unpack llama.cpp, run it, supervise it.

The board should not need an SSH session. The owner presses Install on the
Xander page, and Aurora fetches the GGUF into its own data directory, fetches a
prebuilt ``llama-server`` for 64-bit Linux ARM, unpacks both, starts the server
on a loopback port and points its own settings at it. Nothing is installed
system-wide, no root is needed, and nothing is written outside
``<data_dir>/models``.

Every phase is reported with real byte counts. A failed download keeps the
partial file so the next attempt resumes; a missing binary is named; a server
that exits reports its own last log lines. There is no path here that reports a
model as running when it is not.
"""

from __future__ import annotations

import json
import os
import platform
import shutil
import socket
import subprocess
import sys
import tarfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from aurora_api import db
from aurora_api.config import Settings

RELEASES_API = "https://api.github.com/repos/ggml-org/llama.cpp/releases/latest"
USER_AGENT = "Aurora/0.1 (local model installer)"
CTX_SIZE = 2048
START_TIMEOUT = 150.0
MIN_FREE_MARGIN = 200 * 1024 * 1024

# Only models whose quantisation and size are defensible on a 2 GB board.
# The URL is built from these constants; a request can name a key, never a URL.
MODELS: dict[str, dict] = {
    "qwen2.5-0.5b": {
        "label": "Qwen2.5 0.5B Instruct",
        "repo": "Qwen/Qwen2.5-0.5B-Instruct-GGUF",
        "file": "qwen2.5-0.5b-instruct-q4_k_m.gguf",
        "bytes": 515_000_000,
        "note": "Best coherence that comfortably fits 2 GB. 491 MB on disk.",
    },
    "llama-3.2-1b": {
        "label": "Llama 3.2 1B Instruct",
        "repo": "bartowski/Llama-3.2-1B-Instruct-GGUF",
        "file": "Llama-3.2-1B-Instruct-Q4_K_M.gguf",
        "bytes": 900_000_000,
        "note": "Smarter, slower. Uses most of the board's spare memory.",
    },
}

_LOCK = threading.Lock()
_STATE: dict = {
    "phase": "idle",
    "message": "",
    "bytes": 0,
    "total": 0,
    "error": "",
    "model": "",
}
_PROC: subprocess.Popen | None = None
_PORT: int | None = None


class LocalModelError(RuntimeError):
    def __init__(self, code: str, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def reset_state() -> None:
    """Test hook: forget an in-flight install and any running process."""
    global _PROC, _PORT
    with _LOCK:
        _STATE.update(phase="idle", message="", bytes=0, total=0, error="", model="")
    _PROC = None
    _PORT = None


def root(settings: Settings) -> Path:
    return settings.data_dir / "models"


def bin_dir(settings: Settings) -> Path:
    return root(settings) / "llama"


def supports_prebuilt() -> bool:
    return sys.platform.startswith("linux") and platform.machine().lower() in {"aarch64", "arm64"}


def model_url(key: str) -> str:
    entry = MODELS[key]
    return f"https://huggingface.co/{entry['repo']}/resolve/main/{entry['file']}"


def _download(url: str, dest: Path, *, expected: int = 0) -> int:
    """Fetch with resume. Returns the size on disk; raises with the reason."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    offset = dest.stat().st_size if dest.exists() else 0
    headers = {"User-Agent": USER_AGENT}
    if offset:
        headers["Range"] = f"bytes={offset}-"
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            if offset and getattr(response, "status", 200) != 206:
                offset = 0  # the server ignored the range request; start clean
            length = int(response.headers.get("Content-Length") or 0)
            total = (length + offset) if length else (expected or 0)
            with dest.open("ab" if offset else "wb") as handle:
                written = offset
                while True:
                    with _LOCK:
                        _STATE["bytes"] = written
                        _STATE["total"] = total
                    chunk = response.read(1 << 20)
                    if not chunk:
                        break
                    handle.write(chunk)
                    written += len(chunk)
            with _LOCK:
                _STATE["bytes"] = written
                _STATE["total"] = total or written
            return written
    except urllib.error.HTTPError as exc:
        raise LocalModelError("download_failed", f"HTTP {exc.code} fetching {url}.") from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise LocalModelError("download_failed", f"{url} could not be fetched: {exc}") from None


def _verify_gguf(path: Path) -> None:
    with path.open("rb") as handle:
        magic = handle.read(4)
    if magic != b"GGUF":
        path.unlink(missing_ok=True)
        raise LocalModelError(
            "bad_model",
            f"{path.name} is not a GGUF model (its first bytes are not 'GGUF'). It was removed.",
        )


def _fetch_binary(settings: Settings) -> dict:
    """Download the llama.cpp release for aarch64 Linux and unpack it."""
    if not supports_prebuilt():
        raise LocalModelError(
            "unsupported_platform",
            "Prebuilt llama.cpp binaries are fetched only on 64-bit Linux ARM. On this "
            "platform, install llama.cpp yourself and Aurora will use the settings endpoint.",
        )

    request = urllib.request.Request(RELEASES_API, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            release = json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        raise LocalModelError("release_failed", f"llama.cpp releases could not be read: {exc}") from None

    tag = str(release.get("tag_name") or "")
    asset = next(
        (
            entry
            for entry in release.get("assets") or []
            if entry.get("name") == f"llama-{tag}-bin-ubuntu-arm64.tar.gz"
        ),
        None,
    )
    if asset is None:
        raise LocalModelError(
            "release_failed",
            f"Release {tag or 'unknown'} has no llama-<tag>-bin-ubuntu-arm64.tar.gz asset.",
        )

    archive = root(settings) / "llama.tar.gz"
    with _LOCK:
        _STATE.update(phase="downloading_binary", message=f"Fetching llama.cpp {tag}", bytes=0, total=0)
    _download(str(asset["browser_download_url"]), archive, expected=int(asset.get("size") or 0))

    with _LOCK:
        _STATE.update(phase="unpacking", message="Unpacking llama.cpp")
    target = bin_dir(settings)
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True)
    try:
        with tarfile.open(archive, "r:gz") as tar:
            try:
                tar.extractall(target, filter="data")
            except TypeError:  # Python without the extraction filter
                tar.extractall(target)
    except (tarfile.TarError, OSError) as exc:
        raise LocalModelError("unpack_failed", f"llama.cpp archive could not be unpacked: {exc}") from None
    finally:
        archive.unlink(missing_ok=True)

    binary = next((path for path in target.rglob("llama-server") if path.is_file()), None)
    if binary is None:
        raise LocalModelError("unpack_failed", "The archive did not contain llama-server.")
    binary.chmod(0o755)
    libs = sorted({str(path.parent) for path in target.rglob("*.so*") if path.is_file()})
    meta = {"binary": str(binary), "libs": libs, "tag": tag}
    (target / "binary.json").write_text(json.dumps(meta), encoding="utf-8")
    return meta


def _binary(settings: Settings) -> tuple[Path | None, list[str]]:
    meta_path = bin_dir(settings) / "binary.json"
    if not meta_path.exists():
        return None, []
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None, []
    binary = Path(str(meta.get("binary") or ""))
    if not binary.exists():
        return None, []
    return binary, [str(entry) for entry in meta.get("libs") or []]


def installed(settings: Settings) -> tuple[str, Path] | None:
    for key, entry in MODELS.items():
        path = root(settings) / entry["file"]
        if path.exists() and path.stat().st_size > 0:
            return key, path
    return None


def _free_port() -> int:
    for candidate in range(8080, 8091):
        with socket.socket() as probe:
            try:
                probe.bind(("127.0.0.1", candidate))
                return candidate
            except OSError:
                continue
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def _free_space(settings: Settings) -> int:
    try:
        return int(shutil.disk_usage(root(settings).parent).free)
    except OSError:
        return 0


def stop(settings: Settings) -> dict:
    global _PROC, _PORT
    process = _PROC
    if process is None or process.poll() is not None:
        _PROC = None
        return {"ok": True, "stopped": False}
    process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)
    _PROC = None
    _PORT = None
    with _LOCK:
        _STATE.update(phase="idle", message="Model server stopped.", bytes=0, total=0)
    return {"ok": True, "stopped": True}


def _wait_for_server(port: int, process: subprocess.Popen, log_path: Path) -> None:
    deadline = time.monotonic() + START_TIMEOUT
    url = f"http://127.0.0.1:{port}/v1/models"
    while time.monotonic() < deadline:
        if process.poll() is not None:
            try:
                tail = log_path.read_text(encoding="utf-8", errors="replace")[-600:].strip()
            except OSError:
                tail = ""
            raise LocalModelError(
                "server_exited",
                f"llama-server exited with code {process.returncode}. {tail}".strip(),
            )
        try:
            with urllib.request.urlopen(url, timeout=2) as response:
                response.read(64)
                return
        except (urllib.error.URLError, TimeoutError, OSError):
            time.sleep(0.5)
    process.terminate()
    raise LocalModelError(
        "start_timeout",
        f"llama-server did not answer on port {port} within {START_TIMEOUT:.0f} s.",
    )


def _served_model(port: int, fallback: str) -> str:
    """The id llama-server actually advertises, so settings match reality."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/v1/models", timeout=5) as response:
            data = json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return fallback
    for entry in data.get("data") or []:
        identifier = str(entry.get("id") or "").strip()
        if identifier:
            return identifier
    return fallback


def _start_server(settings: Settings) -> dict:
    """Start llama-server for the installed model and adopt its port."""
    global _PROC, _PORT
    found = installed(settings)
    if found is None:
        raise LocalModelError("not_installed", "No model file has been downloaded yet.")
    key, path = found
    binary, libs = _binary(settings)
    if binary is None:
        raise LocalModelError("no_binary", "llama-server is not installed yet.")

    stop(settings)
    port = _free_port()
    with _LOCK:
        _STATE.update(phase="starting", message=f"Starting llama-server on port {port}", bytes=0, total=0)

    log_path = root(settings) / "llama-server.log"
    env = dict(os.environ)
    search = os.pathsep.join(libs + ([env["LD_LIBRARY_PATH"]] if env.get("LD_LIBRARY_PATH") else []))
    if search:
        env["LD_LIBRARY_PATH"] = search
    threads = max(1, min(4, os.cpu_count() or 1))
    handle = log_path.open("ab")
    try:
        process = subprocess.Popen(
            [
                str(binary),
                "--model", str(path),
                "--host", "127.0.0.1",
                "--port", str(port),
                "--ctx-size", str(CTX_SIZE),
                "--threads", str(threads),
                "--parallel", "1",
            ],
            cwd=str(binary.parent),
            env=env,
            stdout=handle,
            stderr=subprocess.STDOUT,
        )
    except OSError as exc:
        handle.close()
        raise LocalModelError("start_failed", f"llama-server could not be started: {exc}") from None
    handle.close()

    _PROC, _PORT = process, port
    _wait_for_server(port, process, log_path)

    with db.session(settings) as conn:
        db.set_setting(conn, "xander.local_enabled", True, "local-model")
        db.set_setting(conn, "xander.local_url", f"http://127.0.0.1:{port}/v1", "local-model")
        db.set_setting(
            conn,
            "xander.local_model",
            _served_model(port, Path(str(MODELS[key]["file"])).stem),
            "local-model",
        )
    with _LOCK:
        _STATE.update(phase="ready", message=f"Answering on port {port}", bytes=0, total=0, error="", model=key)
    return {"ok": True, "port": port}


def _install_worker(settings: Settings, key: str) -> None:
    entry = MODELS[key]
    path = root(settings) / entry["file"]
    try:
        needed = int(entry["bytes"]) + int(entry["bytes"] // 2) + MIN_FREE_MARGIN
        free = _free_space(settings)
        if free and free < needed:
            raise LocalModelError(
                "no_space",
                f"Not enough room: {free // (1024 * 1024)} MB free, about "
                f"{needed // (1024 * 1024)} MB needed for the model and a resume window.",
            )

        with _LOCK:
            _STATE.update(
                phase="downloading",
                message=f"Fetching {entry['label']}",
                bytes=0,
                total=int(entry["bytes"]),
                error="",
                model=key,
            )
        _download(model_url(key), path, expected=int(entry["bytes"]))
        with _LOCK:
            _STATE.update(phase="checking", message="Checking the model file")
        _verify_gguf(path)
        _fetch_binary(settings)
        _start_server(settings)
    except LocalModelError as exc:
        with _LOCK:
            _STATE.update(phase="failed", message="", error=exc.message, model=key)
    except Exception as exc:  # noqa: BLE001 - the page needs a reason, not a traceback
        with _LOCK:
            _STATE.update(phase="failed", message="", error=f"Unexpected install failure: {exc}", model=key)


def install(settings: Settings, key: str) -> dict:
    if key not in MODELS:
        raise LocalModelError("invalid_value", "That model is not one Aurora can install.")
    with _LOCK:
        if _STATE["phase"] in {"downloading", "downloading_binary", "unpacking", "checking", "starting"}:
            raise LocalModelError("busy", "An install is already running.", 409)
        _STATE.update(phase="downloading", message="Starting", bytes=0, total=0, error="", model=key)
    threading.Thread(target=_install_worker, args=(settings, key), daemon=True).start()
    return status(settings)


def start(settings: Settings) -> dict:
    return _start_server(settings)


def remove_model(settings: Settings) -> dict:
    stop(settings)
    found = installed(settings)
    if found is None:
        raise LocalModelError("not_found", "There is no downloaded model to remove.", 404)
    key, path = found
    path.unlink(missing_ok=True)
    with db.session(settings) as conn:
        db.set_setting(conn, "xander.local_model", "", "local-model")
    with _LOCK:
        _STATE.update(phase="idle", message="Model removed.", bytes=0, total=0, error="", model="")
    return {"ok": True, "removed": key}


def status(settings: Settings) -> dict:
    with _LOCK:
        state = dict(_STATE)
    found = installed(settings)
    binary, _ = _binary(settings)
    running = _PROC is not None and _PROC.poll() is None
    reason = ""
    if not running:
        reason = (
            "The model server is not running."
            if found is not None
            else "No model is downloaded on this board yet."
        )
    return {
        "catalog": [
            {"key": key, "label": entry["label"], "bytes": entry["bytes"], "note": entry["note"]}
            for key, entry in MODELS.items()
        ],
        "state": state,
        "model": {
            "key": found[0] if found else "",
            "installed": found is not None,
            "file": found[1].name if found else "",
            "size": found[1].stat().st_size if found else 0,
        },
        "binary": {"installed": binary is not None, "path": str(binary) if binary else ""},
        "server": {
            "running": running,
            "pid": _PROC.pid if running else None,
            "port": _PORT,
            "url": f"http://127.0.0.1:{_PORT}/v1" if _PORT else "",
            "reason": reason,
        },
        "platform": {
            "system": sys.platform,
            "machine": platform.machine(),
            "prebuilt": supports_prebuilt(),
        },
        "disk": {"free": _free_space(settings)},
    }
