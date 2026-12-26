"""Aurora API application factory."""

from __future__ import annotations

import base64
import hashlib
import logging
import os
import re
import time
from contextlib import asynccontextmanager
from logging.handlers import RotatingFileHandler
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from aurora_services import (
    automation,
    chronicle_link,
    chronicle_mdns,
    metrics,
    platform_info,
    push,
    remote_access,
    storage as storage_service,
    storage_manager,
    updater,
)

from . import db, errors
from .config import APP_NAME, APP_VERSION, API_PREFIX, Settings, ensure_directories, load_settings
from .routes import (
    apps,
    automation as automation_routes,
    backups,
    chronicle as chronicle_routes,
    command as command_routes,
    files,
    focus,
    gdrive as gdrive_routes,
    hub,
    ideas,
    jobs,
    knowledge,
    living,
    local_model as local_model_routes,
    memory as memory_routes,
    nature,
    network,
    notebook,
    notifications,
    projects,
    remote_access as remote_access_routes,
    reminders,
    services,
    settings as settings_routes,
    sport,
    status,
    storage,
    system,
    tasks,
    terminal as terminal_routes,
    timeline,
    updates,
    weather,
    workshop,
    xander,
)

UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}

# Aether: the bundled startpage (frontend/public/aether). It is a second
# document inside Aurora's origin, served under /aether/ and framed by the
# Aether page in the shell. It is the owner's own product, copied in verbatim,
# so it gets a policy of its own rather than Aurora's.
AETHER_ROOT = "aether"

# Aether's build resolves the base of its optional backend as
# "".concat(void 0, "/api") — the literal string "undefined/api" — so inside
# Aurora its settings sync and its finance mini-apps ask for
# /aether/undefined/api/... . Aurora has no such backend and does not pretend
# to have one: these paths answer with an empty JSON document, which leaves
# Aether on the state it keeps in the browser. (A 404 would be defensible too,
# but an absent feed is not an error, and it would log a failed request on
# every single visit.) Before the stub, those requests landed on the static
# mount and logged a 404 for the GET and a 405 for the PUT.
AETHER_API_GAP = f"/{AETHER_ROOT}/undefined/api"

INLINE_SCRIPT_RE = re.compile(
    rb"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", re.DOTALL | re.IGNORECASE
)


def aether_content_security_policy(directory: Path) -> str:
    """A policy for the startpage, hashing the inline scripts it ships.

    Aether's index.html carries one inline script (a window.onerror shim), and
    a hash lets script-src stay at 'self' instead of opening the page to inline
    code in general. The hash is computed from the file that will actually be
    served, so replacing the bundled build with a newer one cannot leave a
    stale hash behind — an unhashed inline script would simply be blocked.

    Everything the startpage legitimately reaches outside its own files is
    named here: web fonts, https images (wallpapers and bookmark icons), the
    Open-Meteo weather APIs, and the AI providers whose keys the owner may
    enter in its mini-apps. Returns an empty string when there is nothing to
    serve, so an install without the startpage sets no header at all.
    """
    index = directory / "index.html"
    if not index.is_file():
        return ""
    hashes = [
        "'sha256-" + base64.b64encode(hashlib.sha256(match.group(1)).digest()).decode("ascii") + "'"
        for match in INLINE_SCRIPT_RE.finditer(index.read_bytes())
    ]
    script_src = " ".join(["'self'", *hashes])
    return (
        "default-src 'self'; "
        "img-src 'self' data: blob: https:; media-src 'self' blob: https:; "
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com "
        "https://api.fontshare.com https://fonts.cdnfonts.com; "
        "font-src 'self' data: https://fonts.gstatic.com https://cdn.fontshare.com "
        "https://fonts.cdnfonts.com; "
        f"script-src {script_src}; "
        "connect-src 'self' https://api.open-meteo.com https://geocoding-api.open-meteo.com "
        "https://air-quality-api.open-meteo.com https://api.openai.com https://api.groq.com "
        "https://api.anthropic.com https://generativelanguage.googleapis.com; "
        "frame-src https://www.youtube.com https://www.youtube-nocookie.com https://player.twitch.tv; "
        "object-src 'none'; base-uri 'self'; frame-ancestors 'self'"
    )


def configure_logging(settings: Settings) -> None:
    settings.log_path.parent.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(settings.log_path, maxBytes=2 * 1024 * 1024, backupCount=3, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    if not any(isinstance(h, RotatingFileHandler) for h in root.handlers):
        root.addHandler(handler)
    root.setLevel(logging.INFO)
    console = logging.StreamHandler()
    console.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root.addHandler(console)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or load_settings()
    ensure_directories(settings)
    configure_logging(settings)
    log = logging.getLogger("aurora.startup")

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        applied = db.apply_migrations(settings)
        if applied:
            log.info("applied migrations: %s", ", ".join(applied))
        # A pending wireless update proves it started when this line runs.
        try:
            confirmed = updater.confirm_startup(settings)
            if confirmed.get("confirmed"):
                log.info("wireless update confirmed: %s", APP_VERSION)
        except Exception as exc:  # noqa: BLE001 - an update marker must not block startup
            log.warning("could not confirm update state: %s", exc)
        for path in (settings.library_root / "Welcome",):
            try:
                path.mkdir(parents=True, exist_ok=True)
                readme = path / "About this folder.txt"
                if not readme.exists():
                    readme.write_text(
                        "This is Aurora's first library folder.\n\n"
                        "Files you upload here live on this device. Aurora never uploads them anywhere.\n"
                        "Mount an external volume from Storage to extend the Vault.\n",
                        encoding="utf-8",
                    )
            except OSError:
                pass
        manager = app.state.jobs
        manager.start()
        collector = metrics.MetricsCollector(settings)
        collector.start()
        app.state.metrics = collector
        runner = automation.AutomationRunner(settings, manager)
        runner.start()
        app.state.automation_runner = runner
        # Forwards alerts to a phone when the owner has configured an ntfy
        # topic. It follows the notification table, so every existing alert path
        # reaches it without knowing it exists; off means nothing is sent.
        notifier = push.PushNotifier(settings)
        notifier.start()
        app.state.push = notifier
        # Watches for a plugged-in USB drive and uses it as the Vault: approves
        # it read/write, mounts it (or takes over a desktop mount), and repairs
        # ownership so the service user can read and write files on it. System
        # devices and internal disks are never touched.
        auto_mounter = storage_service.AutoMounter(settings)
        auto_mounter.start()
        app.state.auto_mounter = auto_mounter
        # Lightweight Storage Manager watcher: drive connect/disconnect events,
        # fullness warnings and a periodic read-only check every five minutes.
        monitor = storage_manager.StorageMonitor(settings)
        monitor.start()
        app.state.storage_monitor = monitor
        # Finds a Chronicle phone or service on the LAN by itself and keeps
        # trying while it is absent; the top bar and the Chronicle page read it.
        link = chronicle_link.ChronicleLink(settings)
        link.start()
        app.state.chronicle_link = link
        # Announces _aurora._tcp and _chronicle._tcp on the LAN as the service
        # user, so the phone finds Aurora even after a wireless update that
        # cannot write /etc/avahi/services. Skipped when Avahi already serves it.
        mdns = chronicle_mdns.ChronicleMdns(settings)
        mdns.start()
        app.state.chronicle_mdns = mdns
        automation.seed_defaults(settings)
        with db.session(settings) as conn:
            if not db.get_setting(conn, "system.welcome_sent", False):
                db.insert_notification(
                    conn,
                    "info",
                    "Aurora is ready",
                    "No login on this build: anyone who can reach this address has "
                    "administrator access, so keep it on a trusted network.",
                    source="system",
                )
                db.set_setting(conn, "system.welcome_sent", True)
        log.info("Aurora %s ready on %s:%s (data: %s)", APP_VERSION, settings.bind_host, settings.bind_port, settings.data_dir)
        try:
            yield
        finally:
            mdns.stop()
            link.stop()
            app.state.push.stop()
            monitor.stop()
            auto_mounter.stop()
            collector.stop()
            runner.stop()
            manager.shutdown()

    from aurora_services.jobs import JobManager

    app = FastAPI(
        title="Aurora API",
        version=APP_VERSION,
        description="Local-first home server for single-board computers.",
        docs_url=f"{API_PREFIX}/docs",
        openapi_url=f"{API_PREFIX}/openapi.json",
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.jobs = JobManager(settings)
    app.state.metrics = None
    app.state.automation_runner = None
    app.state.auto_mounter = None
    app.state.storage_monitor = None
    app.state.push = None
    app.state.chronicle_link = None
    app.state.chronicle_mdns = None

    errors.install(app)

    # Built once from the startpage that will be served, not from a constant:
    # the inline-script hashes belong to that exact build.
    aether_policy = aether_content_security_policy(settings.frontend_dist / AETHER_ROOT)

    @app.api_route(remote_access.LOGIN_PATH, methods=["GET", "POST"], include_in_schema=False)
    async def remote_login(request: Request):
        return await remote_access.login(request, request.app.state.settings)

    @app.middleware("http")
    async def security_middleware(request: Request, call_next):
        refusal = remote_access.guard(request, request.app.state.settings)
        if refusal is not None:
            return refusal
        if request.method in UNSAFE_METHODS:
            origin = request.headers.get("origin")
            host = request.headers.get("host", "")
            if origin and host:
                allowed = {f"http://{host}", f"https://{host}"}
                if origin.rstrip("/") not in allowed:
                    return JSONResponse(
                        {"error": {"code": "cross_origin", "message": "Cross-origin requests are not allowed."}},
                        status_code=403,
                    )
            if request.headers.get("sec-fetch-site") == "cross-site":
                return JSONResponse(
                    {"error": {"code": "cross_origin", "message": "Cross-site requests are not allowed."}},
                    status_code=403,
                )
        response = await call_next(request)
        path = request.url.path
        # Pair attempts that fail before the route runs (for example a broken
        # JSON body) must still leave a line in the log so the reason is clear.
        if path == "/api/chronicle/v1/devices/pair" and request.method == "POST" and response.status_code in (422, 500):
            client = request.headers.get("x-forwarded-for", "").split(",")[0].strip() or (
                request.client.host if request.client else ""
            )
            logging.getLogger("aurora.chronicle").warning(
                "chronicle.pair malformed request status=%s ip=%s", response.status_code, client
            )
        # The startpage is framed by Aurora itself, so it may be framed by this
        # origin only; everything else stays unframeable.
        frameable = path == f"/{AETHER_ROOT}" or path.startswith(f"/{AETHER_ROOT}/")
        # Its documents are never cached, like Aurora's own index.html: a cached
        # copy revalidates with 304 and keeps the headers it was stored with, so
        # a changed policy (or a new build's inline-script hash) would not reach
        # the browser. Its hashed script and stylesheet assets are safe to cache.
        document = frameable and (path == f"/{AETHER_ROOT}" or path.endswith("/") or path.endswith(".html"))
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN" if frameable else "DENY")
        if frameable and aether_policy:
            response.headers.setdefault("Content-Security-Policy", aether_policy)
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("Permissions-Policy", "geolocation=(), microphone=(), camera=()")
        if path.startswith(API_PREFIX) or path.startswith("/api/chronicle/") or document:
            response.headers.setdefault("Cache-Control", "no-store")
        return response

    for router in (
        status.router, system.router, storage.router, files.router, jobs.router,
        backups.router, apps.router, notifications.router, settings_routes.router,
        automation_routes.router, nature.router, notebook.router, focus.router,
        weather.router,
        xander.router,
        command_routes.router, projects.router, tasks.router, ideas.router,
        timeline.router, reminders.router,
        knowledge.router, memory_routes.router, workshop.router, hub.router, sport.router,
        network.router, living.router, services.router, local_model_routes.router,
        updates.router, gdrive_routes.router, terminal_routes.router, remote_access_routes.router,
    ):
        app.include_router(router, prefix=API_PREFIX)
    # Chronicle v1 already carries its full /api/chronicle/v1 prefix.
    app.include_router(chronicle_routes.router)

    @app.get("/api/health", include_in_schema=False)
    def bare_health():
        """Liveness, plus which interface build this install is serving.

        The installer and updater copy frontend/dist into place, so an update
        that "changed nothing" is almost always a stale or nested bundle rather
        than a broken API. Naming the live bundle here makes that checkable
        from any device on the LAN — open /api/health and compare it with the
        bundle in the folder you copied — without opening a shell.
        """
        index = settings.frontend_dist / "index.html"
        try:
            html = index.read_text(encoding="utf-8", errors="replace")
        except OSError:
            html = ""
        match = re.search(r"assets/(index-[A-Za-z0-9_-]+\.js)", html)
        try:
            installed = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(index.stat().st_mtime))
        except OSError:
            installed = None
        return JSONResponse(
            {
                "status": "ok",
                "version": APP_VERSION,
                "build": {"bundle": match.group(1) if match else None, "installed": installed},
            },
            headers={"Cache-Control": "no-store"},
        )

    mount_static(app, settings)
    return app


def install_aether_api_gap(app: FastAPI) -> None:
    """Answer the JSON paths Aether's optional backend would live at, with no data."""

    def empty(rest: str = "") -> JSONResponse:
        return JSONResponse({}, headers={"Cache-Control": "no-store"})

    app.add_api_route(
        f"{AETHER_API_GAP}/{{rest:path}}",
        empty,
        methods=["GET", "PUT", "POST", "DELETE"],
        include_in_schema=False,
    )


def mount_static(app: FastAPI, settings: Settings) -> None:
    dist = settings.frontend_dist
    assets = dist / "assets"
    if assets.is_dir():
        app.mount("/assets", StaticFiles(directory=assets), name="assets")
    aether = dist / AETHER_ROOT
    if aether.is_dir():
        # The gap route is registered first on purpose: /aether/ is a mount, and
        # routes match in registration order.
        install_aether_api_gap(app)
        app.mount(f"/{AETHER_ROOT}", StaticFiles(directory=aether, html=True), name=AETHER_ROOT)

    @app.get("/{full_path:path}", include_in_schema=False)
    def spa(full_path: str):
        if full_path.startswith(("api/", "docs", "openapi")):
            return JSONResponse({"error": {"code": "not_found", "message": "Unknown endpoint."}}, status_code=404)
        candidate = (dist / full_path).resolve()
        if full_path and dist in candidate.parents and candidate.is_file():
            return FileResponse(candidate, headers={"Cache-Control": "public, max-age=86400"})
        index = dist / "index.html"
        if index.exists():
            return FileResponse(
                index,
                media_type="text/html",
                headers={
                    "Cache-Control": "no-store",
                    "Content-Security-Policy": (
                        "default-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:; "
                        "style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self'; "
                        "font-src 'self' data:; object-src 'none'; base-uri 'self'; frame-ancestors 'none'"
                    ),
                },
            )
        return HTMLResponse(
            "<!doctype html><html><body style='font-family:system-ui;background:#07110f;color:#dcefe8;"
            "padding:48px;line-height:1.6'><h1>Aurora</h1><p>The interface has not been built yet.</p>"
            "<pre style='background:#0d1b18;padding:16px;border-radius:12px'>cd frontend\nnpm install\n"
            "npm run build</pre><p>The API is running at <code>/api/v1</code>.</p></body></html>",
            status_code=200,
        )


def app_factory() -> FastAPI:
    """Entry point for `uvicorn --factory aurora_api.app:app_factory`."""
    return create_app()
