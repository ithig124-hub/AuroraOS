"""Browser-level smoke test against a real Aurora server and built frontend.

The test starts its own uvicorn process with a temporary data directory, so it
does not touch development data. It is skipped when the frontend has not been
built or Playwright is not installed; CI builds and installs both.
"""

from __future__ import annotations

import base64
import os
import re
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

sync_api = pytest.importorskip("playwright.sync_api")
expect = sync_api.expect
PlaywrightTimeoutError = sync_api.TimeoutError

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "frontend" / "dist" / "index.html"
AXE = ROOT / "frontend" / "node_modules" / "axe-core" / "axe.min.js"
UPLOAD_NAME = "browser-smoke.txt"
UPLOAD_BODY = b"uploaded by the Aurora browser smoke test\n"


def scan_accessibility(page, label: str) -> list[str]:
    """Run axe-core's WCAG 2 A/AA rules and return readable violations."""
    if not AXE.is_file():
        pytest.skip("axe-core is missing; run `npm install` in frontend/")
    # Page transitions fade in, so scanning mid-animation makes contrast
    # checks depend on wall-clock timing. Wait for the finite entrance
    # animations to finish, while ignoring infinite spinners.
    page.wait_for_function(
        """() => {
            const targets = [
                document.querySelector('.page'),
                ...document.querySelectorAll('.modal, .drawer, .toast, .scrim'),
            ].filter(Boolean);
            return targets.every((element) =>
                element.getAnimations().every((animation) =>
                    animation.playState !== 'running'
                )
            );
        }""",
        timeout=5000,
    )
    page.add_script_tag(path=str(AXE))
    result = page.evaluate(
        """async () => await axe.run(document, {
            runOnly: { type: 'tag', values: ['wcag2a', 'wcag2aa'] }
        })"""
    )
    findings = []
    for violation in result["violations"]:
        targets = []
        for node in violation["nodes"][:3]:
            target = node.get("target") or []
            targets.append(target[0] if target else "unknown target")
        findings.append(
            f"{label}: {violation['id']} ({violation.get('impact', 'unknown')}) "
            f"— {violation['help']} — {', '.join(targets)}"
        )
    return findings

ROUTES = [
    ("daily", "Aurora Daily"),
    ("start", "Aether"),
    ("vault", "Vault"),
    ("apps", "App Garden"),
    ("observatory", "Observatory"),
    ("storage", "Storage"),
    ("backups", "Backup Centre"),
    ("automation", "Automation"),
    ("notebook", "Notebook"),
    ("focus", "Focus Mode"),
    ("utilities", "Everyday tools"),
    ("nature", "Nature Studio"),
    ("settings", "Settings"),
]

# The palette searches notes as well as pages, so its field is named for both.
PALETTE_SEARCH = "Jump to a page or search notes"


@pytest.fixture
def live_server(tmp_path):
    if not DIST.is_file():
        pytest.skip("frontend/dist is missing; run `npm run build` first")
    data_dir = tmp_path / "browser-data"
    data_dir.mkdir()
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    log_path = data_dir / "server.log"
    env = os.environ.copy()
    env.update(
        {
            "AURORA_DATA_DIR": str(data_dir),
            "AURORA_BIND": "127.0.0.1",
            "AURORA_PORT": str(port),
            "AURORA_DEMO": "0",
            "AURORA_HELPER_ENABLED": "0",
            "PYTHONPATH": str(ROOT / "backend"),
        }
    )
    with log_path.open("wb") as log:
        process = subprocess.Popen(
            [
                sys.executable, "-m", "uvicorn", "--factory",
                "aurora_api.app:app_factory", "--host", "127.0.0.1",
                "--port", str(port),
            ],
            cwd=str(ROOT),
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        try:
            deadline = time.time() + 30
            ready = False
            while time.time() < deadline:
                if process.poll() is not None:
                    break
                try:
                    with urllib.request.urlopen(f"{base}/api/health", timeout=1) as response:
                        if response.status == 200:
                            ready = True
                            break
                except Exception:
                    time.sleep(0.15)
            if not ready:
                tail = log_path.read_text(encoding="utf-8", errors="replace")[-4000:]
                pytest.fail(f"browser test server did not become ready:\n{tail}")
            yield base
        finally:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)


# The bundled Aether startpage loads its fonts, wallpapers and bookmark icons
# from the internet. The browser suite answers those requests locally so a run
# stays hermetic and does not depend on someone else's uptime. This does not
# hide a policy mistake: a Content-Security-Policy violation still shows up as
# a console error, because the browser refuses the request before it is made.
ONE_PIXEL_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8DwHwAFAAH/q842iQAAAABJRU5ErkJggg=="
)
OUTSIDE_THE_APP = re.compile(r"^(?!http://127\.0\.0\.1:)")
STUB_CONTENT_TYPES = {
    "stylesheet": "text/css",
    "script": "text/javascript",
    "font": "font/woff2",
    "document": "text/html",
}


@pytest.fixture
def page(live_server):
    with sync_api.sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        context = browser.new_context(
            base_url=live_server,
            viewport={"width": 1440, "height": 900},
            # axe-core is injected as a test script; production still sends the
            # strict script-src 'self' CSP header.
            bypass_csp=True,
        )

        def answer_offline(route, request):
            if request.resource_type == "image":
                route.fulfill(status=200, content_type="image/png", body=ONE_PIXEL_PNG)
                return
            route.fulfill(
                status=200,
                content_type=STUB_CONTENT_TYPES.get(request.resource_type, "text/plain"),
                body="",
            )

        context.route(OUTSIDE_THE_APP, answer_offline)
        page = context.new_page()
        page.set_default_timeout(12_000)
        try:
            yield page
        finally:
            context.close()
            browser.close()


def focus_info(page):
    """Return the focused element's role-relevant attributes, or None on body."""
    return page.evaluate(
        """() => {
            const element = document.activeElement;
            if (!element || element === document.body) return null;
            return {
                tag: element.tagName.toLowerCase(),
                text: (element.innerText || '').trim().replace(/\\s+/g, ' '),
                label: element.getAttribute('aria-label'),
                href: element.getAttribute('href'),
                outline: getComputedStyle(element).outlineStyle,
            };
        }"""
    )


def open_app(page):
    page.goto("/")
    expect(page.locator('aside[aria-label="Primary"]')).to_be_visible()
    expect(page).to_have_title("Home · Aurora")


def test_browser_smoke_routes_upload_and_mobile(page):
    console_errors: list[str] = []
    accessibility_findings: list[str] = []
    page.on(
        "console",
        lambda message: console_errors.append(message.text)
        if message.type == "error"
        else None,
    )
    page.on("pageerror", lambda error: console_errors.append(str(error)))

    open_app(page)
    expect(page.locator("main h1")).to_contain_text(
        re.compile(r"(Good (morning|afternoon|evening)|Still up)")
    )
    accessibility_findings.extend(scan_accessibility(page, "Home (desktop)"))

    # A full reload must land back on the dashboard without a login step.
    page.reload()
    expect(page.locator('aside[aria-label="Primary"]')).to_be_visible()

    # Keyboard command palette.
    page.keyboard.press("Control+k")
    palette = page.get_by_role("dialog", name="Command palette")
    expect(palette).to_be_visible()
    palette.get_by_role("textbox", name=PALETTE_SEARCH).fill("storage")
    expect(palette.get_by_text("Storage", exact=True)).to_be_visible()
    page.keyboard.press("Enter")
    expect(page.locator("main h1")).to_have_text("Storage")

    # Every desktop destination resolves to its page.
    for page_id, heading in ROUTES:
        page.locator(f'aside[aria-label="Primary"] a[href="#/{page_id}"]').click()
        expect(page.locator("main h1")).to_have_text(heading)
        accessibility_findings.extend(
            scan_accessibility(page, f"{heading} (desktop)")
        )

    # Vault upload through the real file input and rendered listing.
    page.locator('aside[aria-label="Primary"] a[href="#/vault"]').click()
    expect(page.locator("main h1")).to_have_text("Vault")
    with page.expect_response(
        lambda response: "/api/v1/files/upload" in response.url
        and response.request.method == "POST",
        timeout=30_000,
    ) as upload_response:
        page.locator('input[type="file"]').set_input_files(
            {"name": UPLOAD_NAME, "mimeType": "text/plain", "buffer": UPLOAD_BODY}
        )
    assert upload_response.value.ok
    # Reload so the assertion covers persistence and the listing API, not just
    # the optimistic toast from the upload request.
    page.reload()
    expect(page.locator("main h1")).to_have_text("Vault")
    expect(page.locator(".file-tile").filter(has_text=UPLOAD_NAME)).to_be_visible()

    # There is no sign-in screen and no sign-out control in this build.
    assert page.get_by_role("heading", name="Sign in to Aurora").count() == 0
    assert page.locator('button[aria-label="Sign out"]').count() == 0

    # Mobile layout: the page must not scroll horizontally on any destination.
    page.set_viewport_size({"width": 390, "height": 844})
    for page_id, _heading in [("home", "Home"), *ROUTES]:
        page.goto(f"/#/{page_id}")
        expect(page.locator("main h1")).to_be_visible()
        try:
            page.wait_for_function(
                "() => document.documentElement.scrollWidth <= window.innerWidth + 1",
                timeout=5000,
            )
        except PlaywrightTimeoutError:
            offenders = page.evaluate(
                """() => [...document.querySelectorAll('main *')]
                    .map((el) => { const r = el.getBoundingClientRect();
                        return { tag: el.tagName, cls: String(el.className).slice(0, 50),
                                 text: (el.textContent || '').trim().slice(0, 60),
                                 right: Math.round(r.right), width: Math.round(r.width) }; })
                    .filter((item) => item.right > window.innerWidth + 1)
                    .slice(0, 5)"""
            )
            pytest.fail(f"{page_id} overflows horizontally at 390 px: {offenders}")
        accessibility_findings.extend(
            scan_accessibility(page, f"{page_id} (mobile)")
        )
    expect(page.locator('nav[aria-label="Mobile navigation"]')).to_be_visible()

    assert console_errors == [], "\n".join(console_errors[:10])
    assert accessibility_findings == [], "\n".join(accessibility_findings[:30])


def test_startpage_runs_inside_its_frame(page):
    """The bundled Aether build boots in the frame, minus its dead widget."""
    open_app(page)
    page.locator('aside[aria-label="Primary"] a[href="#/start"]').click()
    expect(page.locator("main h1")).to_have_text("Aether")
    page.wait_for_function(
        """() => {
            const frame = document.querySelector('iframe.aether-frame');
            const root = frame && frame.contentDocument && frame.contentDocument.getElementById('root');
            return !!root && root.childElementCount > 0;
        }""",
        timeout=15_000,
    )
    rendered = page.evaluate(
        """() => {
            const doc = document.querySelector('iframe.aether-frame').contentDocument;
            return { title: doc.title, widgets: doc.querySelectorAll('button').length };
        }"""
    )
    assert rendered["title"], "the framed startpage has no title of its own"
    assert rendered["widgets"] >= 5, rendered

    # Its music widget is fed by a content script in the startpage's browser
    # extension, reading whatever plays in *another tab*; embedded in Aurora
    # there is no other tab, so the host hides the widget and the rail button
    # that toggles it. Nothing else is touched: the frame's other rail buttons
    # and the rest of the build stay as they are.
    hidden = page.evaluate(
        """() => {
            const doc = document.querySelector('iframe.aether-frame').contentDocument;
            const display = (selector) => {
                const element = doc.querySelector(selector);
                return element ? doc.defaultView.getComputedStyle(element).display : 'absent';
            };
            const rail = [...doc.querySelectorAll('[data-testid^="rail-"]')];
            return {
                styled: !!doc.getElementById('aurora-aether-embed'),
                music: display('[data-widget-id="music"]'),
                musicRail: display('[data-testid="rail-music"]'),
                clockRail: display('[data-testid="rail-clock"]'),
                visibleRail: rail.filter(
                    (button) => doc.defaultView.getComputedStyle(button).display !== 'none'
                ).length,
            };
        }"""
    )
    assert hidden["styled"], "the host's frame adjustments never reached the startpage"
    assert hidden["music"] == "none", hidden
    assert hidden["musicRail"] == "none", hidden
    assert hidden["clockRail"] != "none" and hidden["visibleRail"] >= 8, hidden

    # The frame is granted the full screen permission so the startpage's own
    # control works: without it the browser refuses the frame's request and it
    # stays windowed with the browser's bars across the top, which is exactly
    # what made "full screen" look broken.
    assert "fullscreen" in (page.locator("iframe.aether-frame").get_attribute("allow") or "")
    expect(page.locator('.page-actions a[href="/aether/"]')).to_have_count(1)

    # Full screen, end to end. A headless browser has no display to take, so the
    # request itself is stubbed: what is checked is that the control asks for the
    # frame's own stage, and that the browser's answer drives the way back out.
    page.evaluate(
        """() => {
            window.__fullscreenRequests = [];
            Element.prototype.requestFullscreen = function () {
                window.__fullscreenRequests.push(this.className);
                return Promise.resolve();
            };
        }"""
    )
    # aria-pressed is the full screen toggle; the reload button beside it is a
    # plain button, so a bare `.page-actions button` would click Reload instead.
    page.locator(".page-actions button[aria-pressed]").click()
    assert page.evaluate("window.__fullscreenRequests") == ["aether-stage"]

    page.evaluate(
        """() => {
            window.__fullscreen = document.querySelector('.aether-stage');
            Object.defineProperty(document, 'fullscreenElement', {
                configurable: true,
                get: () => window.__fullscreen,
            });
            window.__exits = 0;
            document.exitFullscreen = () => {
                window.__exits += 1;
                window.__fullscreen = null;
                document.dispatchEvent(new Event('fullscreenchange'));
                return Promise.resolve();
            };
            document.dispatchEvent(new Event('fullscreenchange'));
        }"""
    )
    expect(page.locator(".aether-exit")).to_be_visible()
    page.locator(".aether-exit").click()
    assert page.evaluate("window.__exits") == 1
    expect(page.locator(".aether-exit")).to_have_count(0)
    expect(page.locator(".page-actions button[aria-pressed]")).to_have_text("Full screen")


def test_search_everywhere_and_the_system_check_run_against_the_api(page):
    """The recursive search result panel and the self-check section are wired up."""
    open_app(page)
    made = page.request.post(
        "/api/v1/files/mkdir", data={"root_id": "library", "path": "", "name": "Deep"}
    )
    assert made.ok, made.text()
    uploaded = page.request.post(
        "/api/v1/files/upload",
        multipart={
            "root_id": "library",
            "path": "Deep",
            "file": {
                "name": "buried-treasure.txt",
                "mimeType": "text/plain",
                "buffer": b"under the floorboards\n",
            },
        },
    )
    assert uploaded.ok, uploaded.text()

    page.locator('aside[aria-label="Primary"] a[href="#/vault"]').click()
    page.get_by_role("group", name="Search scope").get_by_role("button", name="Everywhere").click()
    page.get_by_label("Search the vault").fill("treasure")

    # The hit is two folders deep, so finding it is the whole point.
    hit = page.get_by_label("Go to Deep/buried-treasure.txt")
    expect(hit).to_be_visible()
    expect(page.get_by_text("1 match", exact=False)).to_be_visible()
    hit.click()
    expect(page.locator(".breadcrumbs")).to_contain_text("Deep")

    page.locator('aside[aria-label="Primary"] a[href="#/settings"]').click()
    page.get_by_role("navigation", name="Settings sections").get_by_role("button", name="System check").click()
    expect(page.get_by_text("Is this server healthy?")).to_be_visible()
    expect(page.locator(".list-item", has_text="Database")).to_be_visible()
    expect(page.locator(".list-item", has_text="Metrics collector")).to_be_visible()


def test_content_search_and_the_space_tools_are_wired_up(page):
    """Searching inside files, the duplicate finder and the growth panel work.

    Three new panels that each talk to a different endpoint, checked against the
    real server: a phrase that is only inside a file, a pair of identical files,
    and the daily fullness reading the growth panel renders.
    """
    open_app(page)
    # Over the duplicate finder's 1 kB floor, so the pair is worth comparing.
    body = b"browser content probe\nthe cellar is damp\n" * 40
    for name in ("probe-one.txt", "probe-two.txt"):
        uploaded = page.request.post(
            "/api/v1/files/upload",
            multipart={
                "root_id": "library",
                "path": "",
                "file": {"name": name, "mimeType": "text/plain", "buffer": body},
            },
        )
        assert uploaded.ok, uploaded.text()

    page.locator('aside[aria-label="Primary"] a[href="#/vault"]').click()
    page.get_by_role("group", name="Search scope").get_by_role("button", name="Inside files").click()
    page.get_by_label("Search the vault").fill("cellar")

    # The phrase is in neither file name, so only a content search finds it.
    expect(page.get_by_text("2 files contain", exact=False)).to_be_visible()
    expect(page.get_by_text("the cellar is damp", exact=False).first).to_be_visible()

    page.locator('aside[aria-label="Primary"] a[href="#/storage"]').click()
    growth = page.locator(".glass.panel", has_text="How fast the space is going")
    expect(growth).to_be_visible()
    expect(growth.get_by_text("% used", exact=False)).to_be_visible()

    duplicates = page.locator(".glass.panel", has_text="Duplicate files")
    duplicates.get_by_role("button", name="Find duplicates").click()
    expect(duplicates.get_by_text("reclaimable", exact=False)).to_be_visible()
    expect(duplicates.get_by_text("probe-one.txt", exact=False)).to_be_visible()



def test_keyboard_reaches_navigation_and_actions(page):
    """Keyboard-only traversal must reach the nav, palette, and notifications."""
    open_app(page)
    page.evaluate("document.activeElement?.blur()")

    # The skip link is the first tab stop and is off-screen until focused.
    page.keyboard.press("Tab")
    focused = focus_info(page)
    assert focused is not None and focused["text"] == "Skip to content", focused
    # The slide-in transition runs for 220 ms, so wait for it to settle.
    try:
        page.wait_for_function(
            """() => {
                const box = document.querySelector('.skip-link').getBoundingClientRect();
                return box.top >= 0 && box.bottom <= window.innerHeight;
            }""",
            timeout=2000,
        )
    except PlaywrightTimeoutError:
        pytest.fail("the focused skip link never became visible on screen")

    # Enter moves focus to the page content instead of changing the hash route.
    page.keyboard.press("Enter")
    assert page.evaluate("() => document.activeElement?.id") == "main-content"
    assert page.evaluate("() => document.activeElement?.closest('aside') === null")
    assert page.evaluate("() => location.hash") in ("", "#/home")
    assert page.evaluate(
        """() => {
            const heading = document.querySelector('main h1').getBoundingClientRect();
            return heading.top >= 0 && heading.bottom <= window.innerHeight;
        }"""
    ), "the page heading was not scrolled into view"

    # Reload so the sequential focus start point is reset to the top before
    # walking the sidebar from its first link.
    page.reload()
    expect(page.locator('aside[aria-label="Primary"]')).to_be_visible()
    page.evaluate("document.activeElement?.blur()")
    page.keyboard.press("Tab")  # the skip link again

    order = [
        "home", "daily", "start", "vault", "apps", "observatory", "storage",
        "backups", "automation", "notebook", "focus", "utilities", "nature", "settings",
    ]
    for position, page_id in enumerate(order, start=1):
        page.keyboard.press("Tab")
        focused = focus_info(page)
        assert focused is not None, f"Tab {position} left focus on the document body"
        assert focused["href"] == f"#/{page_id}", (
            f"Tab {position} focused {focused} instead of the {page_id} link"
        )
        assert focused["outline"] != "none", (
            f"the focused {page_id} link has no visible focus outline"
        )
        if page_id == "storage":
            # Enter must activate the focused link, not just move focus.
            page.keyboard.press("Enter")
            expect(page.locator("main h1")).to_have_text("Storage")
            assert focus_info(page)["href"] == "#/storage"
            expect(
                page.locator('aside[aria-label="Primary"] a[href="#/storage"]')
            ).to_have_attribute("aria-current", "page")

    # The next tab stop is the sidebar search button; Enter opens the palette.
    page.keyboard.press("Tab")
    focused = focus_info(page)
    assert focused is not None and focused["tag"] == "button", focused
    assert focused["text"] == "Search", focused
    page.keyboard.press("Enter")
    palette = page.get_by_role("dialog", name="Command palette")
    expect(palette).to_be_visible()
    expect(page.get_by_role("textbox", name=PALETTE_SEARCH)).to_be_focused()
    page.keyboard.press("Escape")
    expect(palette).to_be_hidden()

    # Escape returns focus to the document, so tab from the top again and
    # confirm the notification drawer is reachable without a pointer.
    for _ in range(len(order) + 5):
        page.keyboard.press("Tab")
        focused = focus_info(page)
        if focused is not None and (focused["label"] or "").startswith("Notifications"):
            break
    else:
        pytest.fail("the notification button was not reachable with the Tab key")
    page.keyboard.press("Enter")
    expect(page.get_by_role("dialog", name="Notifications")).to_be_visible()
