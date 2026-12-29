"""Remote Access page API, on/off gate and Cloudflare bridge Worker behavior."""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path

API = "/api/v1"
KEY = "remote-key-1234567890"
URL = "https://aurora-home.example.workers.dev"


def _write_exec(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    os.chmod(path, 0o755)
    return path


def _apply_tools(tmp_path: Path, monkeypatch):
    log = tmp_path / "apply.log"
    apply_bin = _write_exec(
        tmp_path / "bin" / "aurora-remote",
        "#!/usr/bin/env bash\n"
        f"echo applied >> {log}\n"
        "exit 0\n",
    )
    sudo = _write_exec(
        tmp_path / "bin" / "sudo",
        "#!/usr/bin/env bash\n"
        "if [ \"${1:-}\" = \"-n\" ]; then shift; fi\n"
        "exec \"$@\"\n",
    )
    monkeypatch.setenv("AURORA_REMOTE_APPLY_BIN", str(apply_bin))
    monkeypatch.setenv("AURORA_REMOTE_SUDO_BIN", str(sudo))
    monkeypatch.setenv("AURORA_REMOTE_FILE", str(tmp_path / "remote-access.json"))
    monkeypatch.setenv("AURORA_REMOTE_OFF_FILE", str(tmp_path / "remote-access.off"))
    monkeypatch.delenv("AURORA_REMOTE_KEY", raising=False)
    monkeypatch.delenv("AURORA_REMOTE_URL", raising=False)
    return log


def test_remote_access_status_starts_not_configured(client, tmp_path, monkeypatch):
    _apply_tools(tmp_path, monkeypatch)
    body = client.get(f"{API}/remote-access").json()
    assert body["has_credentials"] is False
    assert body["enabled"] is False
    assert body["configured"] is False
    assert body["disabled"] is False
    assert body["url"] == ""
    assert body["apply_available"] is True
    assert body["remote_login_path"] == "/remote-login"
    assert body["no_token_needed"] is True
    # No Cloudflare API token is ever asked for or stored by this endpoint.
    assert "token" not in {k.lower() for k in body if k != "no_token_needed"}


def test_remote_configure_rejects_bad_input_and_keeps_the_key_out_of_audit(client, tmp_path, monkeypatch):
    log = _apply_tools(tmp_path, monkeypatch)
    no_confirm = client.post(f"{API}/remote-access/configure", json={"url": URL, "key": KEY, "confirm": False})
    assert no_confirm.status_code == 400 and no_confirm.json()["error"]["code"] == "confirmation_required"
    for url, key in (
        ("http://aurora-home.example.workers.dev", KEY),
        ("https://user:pass@aurora-home.example.workers.dev", KEY),
        ("https://aurora-home.example.workers.dev/path", KEY),
        ("https://localhost", KEY),
        (URL, "short"),
        (URL, "bad key with spaces 123"),
    ):
        bad = client.post(f"{API}/remote-access/configure", json={"url": url, "key": key, "confirm": True})
        assert bad.status_code == 400, (url, key, bad.text)
        assert bad.json()["error"]["code"] == "invalid_remote_config"
        assert KEY not in bad.text
    assert not (tmp_path / "remote-access.json").exists()
    assert not log.exists()
    items = client.get(f"{API}/system/audit", params={"per_page": 50}).json()["items"]
    assert any(item["action"] == "remote.configure" and item["outcome"] == "denied" for item in items)


def test_remote_configure_saves_state_applies_tunnel_and_audits_without_key(client, tmp_path, monkeypatch):
    log = _apply_tools(tmp_path, monkeypatch)
    result = client.post(f"{API}/remote-access/configure", json={"url": URL + "/", "key": KEY, "confirm": True})
    assert result.status_code == 200, result.text
    body = result.json()
    assert body["enabled"] is True and body["configured"] is True and body["disabled"] is False
    assert body["url"] == URL
    assert body["key"] == KEY
    assert body["provider"] == "cloudflare-worker"
    assert body["apply"]["ok"] is True
    assert log.read_text(encoding="utf-8").strip().splitlines() == ["applied"]
    state_file = tmp_path / "remote-access.json"
    assert stat.S_IMODE(state_file.stat().st_mode) == 0o600
    saved = json.loads(state_file.read_text(encoding="utf-8"))
    assert saved["url"] == URL and saved["key"] == KEY
    # Remote traffic now works with the key and is refused without it.
    allowed = client.get("/api/chronicle/v1/health", headers={"cf-ray": "x", "X-Aurora-Key": KEY})
    assert allowed.status_code == 200
    blocked = client.get("/api/chronicle/v1/health", headers={"cf-ray": "x"})
    assert blocked.status_code == 401
    items = client.get(f"{API}/system/audit", params={"per_page": 50}).json()["items"]
    row = next(item for item in items if item["action"] == "remote.configure" and item["outcome"] == "ok")
    assert row["target"] == URL
    assert KEY not in json.dumps(items)


def test_remote_disable_refuses_remote_requests_at_once_and_enable_restores(client, tmp_path, monkeypatch):
    log = _apply_tools(tmp_path, monkeypatch)
    assert client.post(f"{API}/remote-access/configure", json={"url": URL, "key": KEY, "confirm": True}).status_code == 200
    off = client.post(f"{API}/remote-access/disable", json={})
    assert off.status_code == 200, off.text
    body = off.json()
    assert body["disabled"] is True and body["enabled"] is False and body["configured"] is False
    assert body["has_credentials"] is True and body["url"] == URL and body["key"] == KEY
    assert body["apply"]["ok"] is True
    assert (tmp_path / "remote-access.off").exists()
    assert log.read_text(encoding="utf-8").strip().splitlines() == ["applied", "applied"]
    # The home network is untouched, but remote requests are refused at once.
    assert client.get("/api/chronicle/v1/health").status_code == 200
    blocked = client.get("/api/chronicle/v1/health", headers={"cf-ray": "x", "X-Aurora-Key": KEY})
    assert blocked.status_code == 503
    assert blocked.json()["error"]["code"] == "remote_disabled"
    page = client.get("/", headers={"cf-ray": "x"})
    assert page.status_code == 503 and "turned off" in page.text.lower()
    login = client.post("/remote-login", data={"key": KEY}, headers={"cf-ray": "x"})
    assert login.status_code == 503
    # Pairing does not hand the remote key to a phone while remote access is off.
    pair = client.post("/api/chronicle/v1/devices/pair", json={"inviteCode": "aurora", "deviceLabel": "Phone"})
    assert pair.status_code == 200 and pair.json()["remoteKey"] == ""
    # Turning it on again needs confirmation and starts the tunnel helper again.
    refused = client.post(f"{API}/remote-access/enable", json={"confirm": False})
    assert refused.status_code == 400 and refused.json()["error"]["code"] == "confirmation_required"
    on = client.post(f"{API}/remote-access/enable", json={"confirm": True})
    assert on.status_code == 200, on.text
    assert on.json()["enabled"] is True and on.json()["disabled"] is False
    assert not (tmp_path / "remote-access.off").exists()
    assert log.read_text(encoding="utf-8").strip().splitlines() == ["applied", "applied", "applied"]
    assert client.get("/api/chronicle/v1/health", headers={"cf-ray": "x", "X-Aurora-Key": KEY}).status_code == 200
    items = client.get(f"{API}/system/audit", params={"per_page": 50}).json()["items"]
    actions = {item["action"] for item in items}
    assert {"remote.disable", "remote.enable"} <= actions
    assert KEY not in json.dumps(items)


def test_remote_enable_without_credentials_explains_what_to_do(client, tmp_path, monkeypatch):
    _apply_tools(tmp_path, monkeypatch)
    response = client.post(f"{API}/remote-access/enable", json={"confirm": True})
    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "remote_not_configured"
    assert "remote address and remote key" in error["fix"].lower()


def test_remote_endpoint_is_protected_by_the_remote_key_when_remote(client, tmp_path, monkeypatch):
    _apply_tools(tmp_path, monkeypatch)
    assert client.post(f"{API}/remote-access/configure", json={"url": URL, "key": KEY, "confirm": True}).status_code == 200
    blocked = client.get(f"{API}/remote-access", headers={"cf-ray": "x"})
    assert blocked.status_code == 401
    allowed = client.get(f"{API}/remote-access", headers={"cf-ray": "x", "X-Aurora-Key": KEY})
    assert allowed.status_code == 200
    assert allowed.json()["url"] == URL


def test_remote_verify_endpoint_checks_the_public_link_and_never_returns_the_key(client, tmp_path, monkeypatch):
    from aurora_services import remote_access

    _apply_tools(tmp_path, monkeypatch)
    assert client.post(f"{API}/remote-access/configure", json={"url": URL, "key": KEY, "confirm": True}).status_code == 200
    seen = {}

    def fake_verify(settings, timeout=60):
        seen["timeout"] = timeout
        state = remote_access.status(settings)
        seen["url"] = state["url"]
        return {
            "ok": True,
            "url": state["url"],
            "status_code": 200,
            "server_id": "aurora-test",
            "attempts": 2,
            "elapsed_seconds": 2.0,
            "message": "The https link answered through Cloudflare and reached Aurora.",
        }

    monkeypatch.setattr(remote_access, "verify_public", fake_verify)
    result = client.post(f"{API}/remote-access/verify", json={"wait": 5})
    assert result.status_code == 200, result.text
    body = result.json()
    assert body["ok"] is True and body["url"] == URL and body["server_id"] == "aurora-test"
    assert seen == {"timeout": 5, "url": URL}
    assert KEY not in result.text
    items = client.get(f"{API}/system/audit", params={"per_page": 50}).json()["items"]
    row = next(item for item in items if item["action"] == "remote.verify")
    assert row["outcome"] == "ok" and row["target"] == URL
    assert KEY not in json.dumps(items)


def test_verify_public_reports_not_configured_without_making_a_request(client, tmp_path, monkeypatch):
    from aurora_services import remote_access

    _apply_tools(tmp_path, monkeypatch)
    settings = client.app.state.settings
    outcome = remote_access.verify_public(settings, timeout=1)
    assert outcome["ok"] is False and outcome["attempts"] == 0
    assert "not saved" in outcome["message"].lower()


def test_remote_helper_scripts_are_installed_and_wired_in_both_installers():
    root = Path(__file__).resolve().parents[1]
    script = root / "deploy" / "aurora-remote.sh"
    assert script.exists() and os.access(script, os.X_OK)
    text = script.read_text(encoding="utf-8")
    assert "remote-access.json" in text and "remote-access.off" in text
    assert "cloudflared" in text and "aurora-tunnel.service" in text
    assert "--api-token" not in text and "CF_API_TOKEN" not in text
    assert "REGISTER_PID" in text, "the runner keeps the Worker target registered"
    setup = root / "deploy" / "aurora-remote-setup.sh"
    assert setup.exists() and os.access(setup, os.X_OK)
    setup_text = setup.read_text(encoding="utf-8")
    assert "remote-access.json" in setup_text
    assert "/api/chronicle/v1/health" in setup_text
    assert "aurora-tunnel.service" in setup_text
    assert "CF_API_TOKEN" not in setup_text
    assert "X-Aurora-Key" in setup_text
    cloudflare = (root / "deploy" / "cloudflare-tunnel.sh").read_text(encoding="utf-8")
    assert "--worker-only" in cloudflare and "WORKER_ONLY" in cloudflare
    assert "--kv-id" in cloudflare and "AURORA_REMOTE_KEY" in cloudflare
    for name in ("install.sh", "update.sh"):
        installer = (root / "deploy" / name).read_text(encoding="utf-8")
        assert '"$REPO_ROOT/deploy/aurora-remote.sh" "$LOCAL_SBIN_DIR/aurora-remote"' in installer
        assert '"$REPO_ROOT/deploy/aurora-remote-setup.sh" "$LOCAL_SBIN_DIR/aurora-remote-setup"' in installer
        assert "%s/aurora-remote\\n" in installer
        assert "%s/aurora-remote-setup\\n" in installer
    policy = (root / "privileged-helper" / "aurora_helper" / "policy.py").read_text(encoding="utf-8")
    assert "deploy/aurora-remote.sh" in policy
    assert "deploy/aurora-remote-setup.sh" in policy
    assert 'local_sbin_dir"] / "aurora-remote"' in policy
    assert 'local_sbin_dir"] / "aurora-remote-setup"' in policy


def test_worker_bridge_is_locked_down_and_proxies_aurora_only(tmp_path):
    worker = Path(__file__).resolve().parents[1] / "deploy" / "cloudflare" / "worker.js"
    harness = tmp_path / "worker_test.mjs"
    harness.write_text(
        f"""
import worker from {json.dumps(worker.resolve().as_uri())};
const KEY = "worker-key-1234567890";
const kv = new Map();
const env = {{
  REMOTE_KEY: KEY,
  AURORA_KV: {{
    get: async (name) => kv.get(name) ?? null,
    put: async (name, value) => {{ kv.set(name, value); }},
  }},
}};
const calls = [];
const wsResponse = {{ status: 101, webSocket: {{ accepted: true }}, headers: new Headers() }};
let nextResponse = new Response(JSON.stringify({{ ok: true }}), {{ status: 200, headers: {{ "content-type": "application/json" }} }});
globalThis.fetch = async (url, init) => {{
  calls.push({{ url, init }});
  if ((init.headers.get("upgrade") || "").toLowerCase() === "websocket") return wsResponse;
  return nextResponse;
}};
function assert(condition, message) {{ if (!condition) {{ console.error("ASSERT: " + message); process.exit(1); }} }}
function req(url, options = {{}}) {{
  return {{
    url,
    method: options.method || "GET",
    headers: new Headers(options.headers || {{}}),
    body: options.body ?? null,
    text: async () => String(options.body ?? ""),
    json: async () => JSON.parse(String(options.body ?? "{{}}")),
  }};
}}
const base = "https://aurora-home.dualcore-connect.workers.dev";
const H = (extra = {{}}) => ({{ "content-type": "application/json", ...extra }});

// Registration needs the key, only accepts a public https origin, and never
// accepts a workers.dev address or the bridge itself.
let res = await worker.fetch(req(base + "/__aurora/register", {{ method: "POST", headers: H(), body: JSON.stringify({{ url: "https://pi.trycloudflare.com" }}) }}), env);
assert(res.status === 401, "register without key must be 401");
for (const bad of ["http://pi.trycloudflare.com", "https://aurora-home.dualcore-connect.workers.dev", "https://127.0.0.1", "https://localhost"]) {{
  res = await worker.fetch(req(base + "/__aurora/register", {{ method: "POST", headers: H({{ authorization: "Bearer " + KEY }}), body: JSON.stringify({{ url: bad }}) }}), env);
  assert(res.status === 400, "register must refuse " + bad);
}}
res = await worker.fetch(req(base + "/__aurora/register", {{ method: "POST", headers: H({{ authorization: "Bearer " + KEY }}), body: JSON.stringify({{ url: "https://pi.trycloudflare.com" }}) }}), env);
assert(res.status === 200, "register with key must be 200");
assert(kv.get("target") === "https://pi.trycloudflare.com", "tunnel target saved");

// Bridge health requires the key and never shows the tunnel address.
res = await worker.fetch(req(base + "/__aurora/health"), env);
assert(res.status === 401, "health without key is 401");
res = await worker.fetch(req(base + "/__aurora/health", {{ headers: H({{ "x-aurora-key": KEY }}) }}), env);
const health = await res.json();
assert(res.status === 200 && health.ok === true && health.registered === true, "health with key reports registered");
assert(!JSON.stringify(health).includes("trycloudflare"), "health must not leak the tunnel origin");

// API without the key is 401 JSON; HTML gets the key login page.
res = await worker.fetch(req(base + "/api/v1/terminal"), env);
assert(res.status === 401 && (await res.json()).error.code === "remote_key_required", "API must require the key");
res = await worker.fetch(req(base + "/", {{ headers: {{ accept: "text/html" }} }}), env);
const loginHtml = await res.text();
assert(res.status === 401 && loginHtml.toLowerCase().includes("bridge key"), "HTML must show the key page");
assert((res.headers.get("content-security-policy") || "").includes("frame-ancestors 'none'"), "login page is framed nowhere");

// Browser login sets the HttpOnly Secure cookie, and the cookie opens the proxy.
const login = new Request(base + "/__aurora/login", {{ method: "POST", body: "key=" + encodeURIComponent(KEY), headers: {{ "content-type": "application/x-www-form-urlencoded" }} }});
res = await worker.fetch(login, env);
assert(res.status === 303, "good login is 303");
const setCookie = res.headers.get("set-cookie") || "";
assert(setCookie.startsWith("aurora_key="), "login sets aurora_key cookie");
for (const attr of ["HttpOnly", "Secure", "SameSite=Lax", "Path=/"]) assert(setCookie.includes(attr), "cookie must include " + attr);
const cookie = setCookie.split(";")[0];
calls.length = 0;
res = await worker.fetch(req(base + "/api/v1/status", {{ headers: H({{ cookie, "cf-connecting-ip": "203.0.113.9", "cf-ray": "abc", host: "aurora-home.dualcore-connect.workers.dev" }}) }}), env);
assert(res.status === 200, "cookie opens API");
assert(calls.length === 1, "upstream called once");
assert(calls[0].url === "https://pi.trycloudflare.com/api/v1/status", "proxy target is the tunnel URL");
assert(calls[0].init.headers.get("x-aurora-remote") === "1", "x-aurora-remote forwarded");
assert(calls[0].init.headers.get("x-aurora-key") === KEY, "x-aurora-key forwarded");
assert(calls[0].init.headers.get("cf-ray") === null && calls[0].init.headers.get("host") === null, "cf/host headers stripped");
assert(calls[0].init.headers.get("x-forwarded-host") === "aurora-home.dualcore-connect.workers.dev", "worker host passed as x-forwarded-host");
assert(calls[0].init.headers.get("x-aurora-client-ip") === "203.0.113.9", "client IP forwarded");
assert(calls[0].init.headers.get("x-forwarded-for") === "203.0.113.9", "x-forwarded-for is the client IP");

// Login page accepts a wrong key with a plain refusal.
const badLogin = new Request(base + "/__aurora/login", {{ method: "POST", body: "key=wrong", headers: {{ "content-type": "application/x-www-form-urlencoded" }} }});
res = await worker.fetch(badLogin, env);
assert(res.status === 401, "wrong login key is 401");

// A query key is accepted, stripped before the upstream call, and turned into
// the session cookie. HTML gets redirected to a clean address.
calls.length = 0;
res = await worker.fetch(req(base + "/api/chronicle/v1/health?aurora_key=" + KEY + "&x=1", {{ headers: H() }}), env);
assert(res.status === 200, "query key opens API");
assert(calls.length === 1 && calls[0].url === "https://pi.trycloudflare.com/api/chronicle/v1/health?x=1", "query key stripped upstream");
assert((res.headers.get("set-cookie") || "").startsWith("aurora_key="), "query key sets session cookie");
calls.length = 0;
res = await worker.fetch(req(base + "/?aurora_key=" + KEY, {{ headers: {{ accept: "text/html" }} }}), env);
assert(res.status === 303 && res.headers.get("location") === "/", "query key HTML redirects to clean URL");
assert((res.headers.get("set-cookie") || "").startsWith("aurora_key="), "query key redirect sets cookie");
assert(calls.length === 0, "redirect does not call upstream");

// Wrong key is still refused.
res = await worker.fetch(req(base + "/api/v1/status", {{ headers: H({{ "x-aurora-key": "wrong-key" }}) }}), env);
assert(res.status === 401, "wrong key must be 401");

// Only Aurora paths and methods pass. Everything else is refused before fetch.
calls.length = 0;
for (const path of ["/not-aurora", "/admin", "/api/../etc/passwd", "/.env", "/__aurora/other"]) {{
  res = await worker.fetch(req(base + path, {{ headers: H({{ "x-aurora-key": KEY }}) }}), env);
  assert(res.status === 404, "blocked path " + path);
}}
res = await worker.fetch(req(base + "/api/v1/status", {{ method: "TRACE", headers: H({{ "x-aurora-key": KEY }}) }}), env);
assert(res.status === 405, "TRACE must be refused");
res = await worker.fetch(req(base + "/remote-login", {{ method: "POST", headers: H({{ "x-aurora-key": KEY }}), body: "key=x" }}), env);
assert(res.status === 405, "writes to non-API paths must be refused");
assert(calls.length === 0, "blocked requests never reach the Pi");
res = await worker.fetch(req(base + "/assets/app.js", {{ headers: H({{ "x-aurora-key": KEY }}) }}), env);
assert(res.status === 200 && calls.length === 1 && calls[0].url === "https://pi.trycloudflare.com/assets/app.js", "static assets proxy");

// Oversized bodies are refused before fetch.
calls.length = 0;
res = await worker.fetch(req(base + "/api/chronicle/v1/uploads/u1/chunk?offset=0", {{
  method: "PUT", headers: H({{ "x-aurora-key": KEY, "content-length": String(17 * 1024 * 1024) }}), body: "x",
}}), env);
assert(res.status === 413, "oversized body is 413");
assert(calls.length === 0, "oversized body never reaches the Pi");

// WebSocket upgrade: allowed only on the terminal socket, returned as-is,
// with the key, client IP and worker host passed upstream.
calls.length = 0;
res = await worker.fetch(req(base + "/api/v1/status", {{ headers: H({{ "x-aurora-key": KEY, upgrade: "websocket" }}) }}), env);
assert(res.status === 403, "WebSocket upgrade off the terminal path is refused");
assert(calls.length === 0, "refused WebSocket never reaches the Pi");
const wsResult = await worker.fetch(req(base + "/api/v1/terminal/ws", {{
  headers: H({{
    "x-aurora-key": KEY,
    "cf-connecting-ip": "203.0.113.9",
    "upgrade": "websocket",
    "connection": "Upgrade",
    "sec-websocket-key": "dGhlIHNhbXBsZSBub25jZQ==",
    "sec-websocket-version": "13",
    origin: base,
  }}),
}}), env);
assert(wsResult === wsResponse, "Worker must return the upstream 101 response directly");
assert(calls.length === 1 && calls[0].init.method === "GET", "WebSocket uses GET");
assert(calls[0].url === "https://pi.trycloudflare.com/api/v1/terminal/ws", "WebSocket goes to the tunnel");
assert((calls[0].init.headers.get("upgrade") || "").toLowerCase() === "websocket", "upgrade header forwarded");
assert(calls[0].init.headers.get("x-aurora-key") === KEY, "WebSocket key forwarded");
assert(calls[0].init.headers.get("x-aurora-remote") === "1", "WebSocket marked remote");
assert(calls[0].init.headers.get("x-aurora-client-ip") === "203.0.113.9", "client IP forwarded");
assert(calls[0].init.headers.get("origin") === base, "origin kept for the same-origin check");

// Without a registered tunnel target, the bridge says offline instead of guessing.
kv.delete("target");
res = await worker.fetch(req(base + "/api/v1/status", {{ headers: H({{ "x-aurora-key": KEY }}) }}), env);
assert(res.status === 503 && (await res.json()).error.code === "aurora_offline", "offline without target");
console.log("worker-ok");
""",
        encoding="utf-8",
    )
    import subprocess

    proc = subprocess.run(["node", str(harness)], capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0, proc.stderr or proc.stdout
    assert "worker-ok" in proc.stdout
