"""Terminal API: status, one-time setup and the PTY WebSocket."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import threading
import time
import uuid

from fastapi import APIRouter, Depends, Request, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field

from ..deps import require_user, require_write
from ..errors import ApiError
from aurora_services import remote_access, terminal

router = APIRouter(prefix="/terminal", tags=["terminal"])
log = logging.getLogger("aurora.terminal")


class BootstrapRequest(BaseModel):
    confirm: bool = False
    admin_user: str = Field(default="", max_length=64)
    admin_password: str = Field(default="", max_length=300)
    url: str = Field(default="", max_length=300)


@router.get("")
def terminal_status(request: Request, current: dict = Depends(require_user)) -> dict:
    settings = request.app.state.settings
    return terminal.status(settings, remote=remote_access.request_is_remote(request))


@router.post("/bootstrap")
def terminal_start_bootstrap(
    payload: BootstrapRequest, request: Request, current: dict = Depends(require_write)
) -> dict:
    """Start the password-gated one-time setup (1.0.13 and older installs)."""
    settings = request.app.state.settings
    ip = terminal.client_ip(request)
    try:
        return terminal.start_bootstrap(
            settings,
            current["username"],
            ip,
            admin_user=payload.admin_user,
            admin_password=payload.admin_password,
            source="download",
            url=payload.url or "",
            confirm=payload.confirm,
        )
    except terminal.TerminalError as exc:
        outcome = "denied" if exc.status in (400, 401, 403, 429) else "error"
        terminal._audit(  # noqa: SLF001 - same package
            settings,
            current["username"],
            "terminal.bootstrap",
            f"admin={payload.admin_user.strip()[:64]}",
            outcome,
            f"{exc.code}: {exc.message}",
            ip,
        )
        raise ApiError(exc.status, exc.code, exc.message, fix=exc.fix) from None


@router.get("/bootstrap/log")
def terminal_bootstrap_log(request: Request, current: dict = Depends(require_user)) -> dict:
    settings = request.app.state.settings
    return {"log": terminal.bootstrap_log(settings), "state": terminal.read_bootstrap_state(settings)}


@router.get("/bootstrap/preflight")
def terminal_bootstrap_preflight(
    request: Request, user: str = "", current: dict = Depends(require_user)
) -> dict:
    """Read-only one-time setup checks that need no password."""
    settings = request.app.state.settings
    return terminal.bootstrap_preflight(settings, admin_user=user[:64])


def _error_payload(code: str, message: str) -> dict:
    return {"type": "error", "code": code, "message": message}


@router.websocket("/ws")
async def terminal_socket(websocket: WebSocket) -> None:
    settings = websocket.app.state.settings
    ip = terminal.client_ip(websocket)
    actor = "local"
    allowed, code, message = terminal.ws_authorize(websocket, settings)
    if not allowed:
        terminal._audit(  # noqa: SLF001 - same package
            settings, actor, "terminal.denied", "websocket", "denied", f"{code}: {message}", ip
        )
        try:
            await websocket.close(code=1008, reason=message[:120])
        except Exception:  # noqa: BLE001
            pass
        return
    try:
        session = terminal.open_session(ip)
        account = terminal._shell_account()  # noqa: SLF001 - same package
    except terminal.TerminalError as exc:
        terminal._audit(  # noqa: SLF001
            settings, actor, "terminal.denied", "websocket", "denied", f"{exc.code}: {exc.message}", ip
        )
        try:
            await websocket.close(code=1013, reason=exc.message[:120])
        except Exception:  # noqa: BLE001
            pass
        if "session" in locals():
            terminal.close_session(session.id)
        return

    await websocket.accept()
    send_lock = asyncio.Lock()

    async def send(payload: dict) -> None:
        async with send_lock:
            try:
                await websocket.send_text(json.dumps(payload))
            except Exception:  # noqa: BLE001 - client closed
                pass

    lifecycle = terminal.status(settings, remote=remote_access.request_is_remote(websocket))
    lifetime = float(terminal.MAX_SESSION_SECONDS)
    idle_limit = float(terminal.IDLE_TIMEOUT_SECONDS)
    await send(
        {
            "type": "hello",
            "session": session.id,
            "user": lifecycle.get("user"),
            "hostname": lifecycle.get("hostname"),
            "home": lifecycle.get("home"),
            "remote": lifecycle.get("remote"),
            "limits": lifecycle.get("limits"),
            "lifetime_seconds": lifetime,
            "idle_seconds": idle_limit,
        }
    )
    terminal._audit(  # noqa: SLF001
        settings,
        actor,
        "terminal.session.open",
        session.id,
        "ok",
        f"Terminal session opened as {lifecycle.get('user')} ({'remote' if lifecycle.get('remote') else 'LAN'})",
        ip,
    )

    commands: asyncio.Queue = asyncio.Queue()
    disconnected = asyncio.Event()
    current_proc: dict = {"proc": None}
    loop = asyncio.get_running_loop()
    session_output = {"bytes": 0}

    async def recv_loop() -> None:
        try:
            while True:
                message = await websocket.receive()
                if message.get("type") == "websocket.disconnect":
                    break
                if message.get("bytes") is not None:
                    await send(_error_payload("text_required", "Send terminal messages as JSON text."))
                    continue
                text = message.get("text")
                if text is None:
                    continue
                if len(text) > terminal.MAX_WS_MESSAGE_CHARS:
                    await send(_error_payload("message_too_large", "The terminal message is too large."))
                    continue
                try:
                    payload = json.loads(text)
                except ValueError:
                    await send(_error_payload("invalid_json", "The terminal message was not valid JSON."))
                    continue
                if not isinstance(payload, dict):
                    await send(_error_payload("invalid_message", "The terminal message must be an object."))
                    continue
                mtype = payload.get("type")
                if mtype == "ping":
                    await send({"type": "pong"})
                elif mtype == "stop":
                    proc = current_proc.get("proc")
                    if proc is not None and proc.poll() is None:
                        terminal.kill_process(proc, force=True)
                        await send({"type": "info", "message": "Command stopped."})
                    else:
                        await send({"type": "info", "message": "Nothing is running."})
                elif mtype in {"run", "bootstrap"}:
                    await commands.put(payload)
                else:
                    await send(_error_payload("unknown_message", "Unknown terminal message type."))
        except WebSocketDisconnect:
            pass
        except Exception:  # noqa: BLE001
            log.exception("terminal receive loop ended")
        finally:
            disconnected.set()
            proc = current_proc.get("proc")
            if proc is not None and proc.poll() is None:
                terminal.kill_process(proc, force=True)
            try:
                commands.put_nowait(None)
            except Exception:  # noqa: BLE001
                pass

    async def run_plan(plan: terminal.Plan, command: str, request_id: str) -> None:
        started = time.monotonic()
        try:
            master, proc = await asyncio.to_thread(terminal._spawn, plan.argv, settings)  # noqa: SLF001
        except terminal.TerminalError as exc:
            terminal._audit(  # noqa: SLF001
                settings, actor, "terminal.run", command[:200], "error", f"{exc.code}: {exc.message}", ip
            )
            await send(_error_payload(exc.code, exc.message))
            return
        current_proc["proc"] = proc
        await send(
            {
                "type": "started",
                "id": request_id,
                "command": command,
                "kind": plan.kind,
                "timeout_seconds": plan.timeout,
            }
        )
        chunks: asyncio.Queue = asyncio.Queue()

        def reader() -> None:
            try:
                while True:
                    try:
                        data = os.read(master, 8192)
                    except OSError:
                        break
                    if not data:
                        break
                    loop.call_soon_threadsafe(chunks.put_nowait, data)
            finally:
                loop.call_soon_threadsafe(chunks.put_nowait, None)

        threading.Thread(target=reader, daemon=True).start()
        deadline = time.monotonic() + plan.timeout
        command_bytes = 0
        truncated = False
        timed_out = False
        remaining = terminal.MAX_OUTPUT_PER_COMMAND
        session_remaining = max(0, terminal.MAX_OUTPUT_PER_SESSION - session_output["bytes"])
        try:
            while True:
                wait_for = deadline - time.monotonic()
                if wait_for <= 0:
                    timed_out = True
                    terminal.kill_process(proc, force=True)
                    await send(
                        {
                            "type": "output",
                            "id": request_id,
                            "data": f"\n[Stopped after the {plan.timeout} second limit.]\n",
                        }
                    )
                    break
                try:
                    data = await asyncio.wait_for(chunks.get(), timeout=min(wait_for, 1.0))
                except asyncio.TimeoutError:
                    if proc.poll() is not None and chunks.empty():
                        break
                    continue
                if data is None:
                    break
                cleaned = terminal.clean_output(data)
                if not cleaned:
                    continue
                raw = cleaned.encode("utf-8", "replace")
                budget = min(remaining, session_remaining)
                if budget <= 0:
                    truncated = True
                    terminal.kill_process(proc, force=True)
                    await send(
                        {
                            "type": "output",
                            "id": request_id,
                            "data": "\n[Output limit reached. The command was stopped.]\n",
                        }
                    )
                    break
                if len(raw) > budget:
                    raw = raw[:budget]
                    truncated = True
                if raw:
                    text = raw.decode("utf-8", "ignore")
                    remaining -= len(raw)
                    session_remaining -= len(raw)
                    session_output["bytes"] += len(raw)
                    command_bytes += len(raw)
                    await send({"type": "output", "id": request_id, "data": text})
                if truncated:
                    terminal.kill_process(proc, force=True)
                    await send(
                        {
                            "type": "output",
                            "id": request_id,
                            "data": "\n[Output limit reached. The command was stopped.]\n",
                        }
                    )
                    break
        finally:
            try:
                os.close(master)
            except OSError:
                pass
        if proc.poll() is None:
            try:
                await asyncio.to_thread(proc.wait, 3)
            except Exception:  # noqa: BLE001 - still running
                terminal.kill_process(proc, force=True)
        if proc.poll() is None:
            try:
                await asyncio.to_thread(proc.wait, 1)
            except Exception:  # noqa: BLE001
                pass
        exit_code = proc.poll()
        if exit_code is None:
            exit_code = -9
        current_proc["proc"] = None
        duration_ms = int((time.monotonic() - started) * 1000)
        await send(
            {
                "type": "exit",
                "id": request_id,
                "code": int(exit_code),
                "duration_ms": duration_ms,
                "output_bytes": command_bytes,
                "truncated": truncated,
                "timed_out": timed_out,
            }
        )
        outcome = "ok" if exit_code == 0 and not timed_out and not truncated else "error"
        terminal._audit(  # noqa: SLF001
            settings,
            actor,
            "terminal.run",
            command[:200],
            outcome,
            f"kind={plan.kind} exit={exit_code} duration_ms={duration_ms} bytes={command_bytes} truncated={truncated} timed_out={timed_out}",
            ip,
        )

    recv_task = asyncio.create_task(recv_loop())
    absolute_deadline = time.monotonic() + terminal.MAX_SESSION_SECONDS
    idle_deadline = time.monotonic() + terminal.IDLE_TIMEOUT_SECONDS
    close_reason = ""
    try:
        while not disconnected.is_set():
            wait_for = min(absolute_deadline, idle_deadline) - time.monotonic()
            if wait_for <= 0:
                close_reason = "The terminal session expired. Reconnect to start a new one."
                await send({"type": "closed", "code": "session_expired", "message": close_reason})
                break
            try:
                payload = await asyncio.wait_for(commands.get(), timeout=wait_for)
            except asyncio.TimeoutError:
                continue
            if payload is None:
                break
            idle_deadline = time.monotonic() + terminal.IDLE_TIMEOUT_SECONDS

            mtype = payload.get("type")
            if mtype == "bootstrap":
                if payload.get("confirm") is not True:
                    await send(
                        {
                            "type": "confirm_required",
                            "command": "one-time setup",
                            "reason": "This runs the Aurora setup script as the Pi administrator. It needs the Pi administrator username and password.",
                        }
                    )
                    continue
                try:
                    result = await asyncio.to_thread(
                        terminal.start_bootstrap,
                        settings,
                        actor,
                        ip,
                        admin_user=str(payload.get("admin_user") or "").strip(),
                        admin_password=str(payload.get("admin_password") or ""),
                        source="download",
                        url=str(payload.get("url") or ""),
                        confirm=True,
                    )
                except terminal.TerminalError as exc:
                    terminal._audit(  # noqa: SLF001
                        settings,
                        actor,
                        "terminal.bootstrap",
                        f"admin={str(payload.get('admin_user') or '').strip()[:64]}",
                        "denied" if exc.status in (400, 401, 403, 429) else "error",
                        f"{exc.code}: {exc.message}",
                        ip,
                    )
                    await send(_error_payload(exc.code, exc.message))
                    continue
                await send({"type": "bootstrap_started", **result})
                continue

            command = str(payload.get("command") or "")
            try:
                plan = terminal.plan_command(command, settings)
            except terminal.TerminalError as exc:
                terminal._audit(  # noqa: SLF001
                    settings, actor, "terminal.denied", (command or "(empty)")[:200], "denied", f"{exc.code}: {exc.message}", ip
                )
                await send(_error_payload(exc.code, exc.message))
                continue

            if plan.kind == "bootstrap_manual":
                if payload.get("confirm") is not True:
                    await send(
                        {
                            "type": "confirm_required",
                            "id": str(payload.get("id") or ""),
                            "command": command,
                            "reason": plan.confirm_reason,
                        }
                    )
                    continue
                admin_user = str(payload.get("admin_user") or "").strip()
                admin_password = str(payload.get("admin_password") or "")
                if not admin_user or not admin_password:
                    await send(
                        {
                            "type": "need_admin",
                            "id": str(payload.get("id") or ""),
                            "command": command,
                            "message": (
                                "The one-time setup runs as your Pi login account. Enter the Pi username and password. "
                                "Aurora does not save them."
                            ),
                        }
                    )
                    continue
                try:
                    result = await asyncio.to_thread(
                        terminal.start_bootstrap,
                        settings,
                        actor,
                        ip,
                        admin_user=admin_user,
                        admin_password=admin_password,
                        source="manual",
                        confirm=True,
                    )
                except terminal.TerminalError as exc:
                    terminal._audit(  # noqa: SLF001
                        settings,
                        actor,
                        "terminal.bootstrap",
                        f"admin={admin_user[:64]}",
                        "denied" if exc.status in (400, 401, 403, 429) else "error",
                        f"{exc.code}: {exc.message}",
                        ip,
                    )
                    await send(_error_payload(exc.code, exc.message))
                    continue
                await send({"type": "bootstrap_started", **result})
                continue

            if plan.confirm and payload.get("confirm") is not True:
                await send(
                    {
                        "type": "confirm_required",
                        "id": str(payload.get("id") or ""),
                        "command": command,
                        "reason": plan.confirm_reason,
                    }
                )
                continue

            request_id = str(payload.get("id") or uuid.uuid4().hex[:12])[:64]
            await run_plan(plan, command, request_id)
            idle_deadline = time.monotonic() + terminal.IDLE_TIMEOUT_SECONDS
            if disconnected.is_set():
                break
    except Exception:  # noqa: BLE001
        log.exception("terminal session failed")
        close_reason = "The terminal session closed because of an error."
        await send({"type": "closed", "code": "internal_error", "message": close_reason})
    finally:
        terminal.close_session(session.id)
        proc = current_proc.get("proc")
        if proc is not None and proc.poll() is None:
            terminal.kill_process(proc, force=True)
        recv_task.cancel()
        try:
            await websocket.close()
        except Exception:  # noqa: BLE001
            pass
        terminal._audit(  # noqa: SLF001
            settings,
            actor,
            "terminal.session.close",
            session.id,
            "ok",
            close_reason or "Terminal session closed.",
            ip,
        )
