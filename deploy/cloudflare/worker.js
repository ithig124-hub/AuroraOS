// Aurora remote bridge Worker (aurora-home).
//
// The Orange Pi runs cloudflared as a quick tunnel and publishes its current
// tunnel origin to this Worker through POST /__aurora/register. Phones and
// browsers only ever use the stable https://aurora-home.<subdomain>.workers.dev
// address. The Worker is a closed front door, not an open proxy:
//
//   * every request needs the bridge key, as X-Aurora-Key (Chronicle), as the
//     aurora_key cookie (browser session set by the login page), or as the
//     aurora_key query value once (it is removed before forwarding and turned
//     into the session cookie);
//   * only Aurora paths and methods are forwarded (/, /remote-login, /assets/,
//     /aether/, /wallpapers/, /api/), WebSocket upgrades only on the terminal
//     socket, and bodies are capped at 16 MiB (Chronicle chunks are 4 MiB);
//   * the upstream is only the https origin saved in KV by an authenticated
//     /__aurora/register call; the Worker itself is never a valid target;
//   * the key is forwarded to Aurora as x-aurora-key, which still applies its
//     own remote key check (and remote on/off switch) before the UI or API.
//
// Bindings: AURORA_KV (KV namespace), REMOTE_KEY (secret text).

const COOKIE = "aurora_key";
const QUERY = "aurora_key";
const LOGIN_PATH = "/__aurora/login";
const REGISTER_PATH = "/__aurora/register";
const HEALTH_PATH = "/__aurora/health";
const WS_PATH = "/api/v1/terminal/ws";
const MAX_BODY_BYTES = 16 * 1024 * 1024;
const ALLOWED_EXACT = new Set(["/", "/index.html", "/remote-login", "/logo.svg", "/favicon.ico", "/favicon.svg"]);
const ALLOWED_PREFIXES = ["/assets/", "/aether/", "/wallpapers/", "/api/"];
const ALLOWED_METHODS = new Set(["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"]);
const SECURITY_HEADERS = {
  "x-content-type-options": "nosniff",
  "x-frame-options": "DENY",
  "referrer-policy": "no-referrer",
};

function json(body, status = 200, headers = {}) {
  return new Response(JSON.stringify(body), {
    status,
    headers: {
      "content-type": "application/json; charset=utf-8",
      "cache-control": "no-store",
      ...SECURITY_HEADERS,
      ...headers,
    },
  });
}

function cookieValue(request, name) {
  const raw = request.headers.get("cookie") || "";
  for (const part of raw.split(";")) {
    const index = part.indexOf("=");
    if (index < 0) continue;
    if (part.slice(0, index).trim() === name) return decodeURIComponent(part.slice(index + 1).trim());
  }
  return "";
}

function sameKey(a, b) {
  const left = new TextEncoder().encode(a || "");
  const right = new TextEncoder().encode(b || "");
  let diff = left.length ^ right.length;
  const size = Math.max(left.length, right.length);
  for (let i = 0; i < size; i += 1) {
    diff |= (left[i] || 0) ^ (right[i] || 0);
  }
  return diff === 0 && left.length > 0;
}

function sessionCookie(key) {
  return `${COOKIE}=${encodeURIComponent(key)}; Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age=31536000`;
}

function escapeHtml(value) {
  return String(value || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function safeNext(value) {
  const next = String(value || "").trim();
  if (!next.startsWith("/") || next.startsWith("//") || next.includes("\\")) return "/";
  return next;
}

function loginPage(message, status = 401, next = "/") {
  const note = message ? `<p style="color:#ffb4a2;margin:0 0 14px">${escapeHtml(message)}</p>` : "";
  const html = `<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Aurora remote access</title>
<style>
body{margin:0;min-height:100vh;display:grid;place-items:center;background:#07110f;color:#dcefe8;
font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif}
main{width:min(420px,90vw);background:#0d1b18;border:1px solid #1d3a33;border-radius:18px;padding:28px}
h1{font-size:1.35rem;margin:0 0 8px} p{line-height:1.5;color:#9fc3b8}
input{width:100%;box-sizing:border-box;padding:12px 14px;border-radius:12px;border:1px solid #24463e;
background:#07110f;color:#dcefe8;font-size:1rem;margin:10px 0 14px}
button{width:100%;padding:12px 14px;border-radius:12px;border:0;background:#3ddc97;color:#06231a;
font-weight:600;font-size:1rem;cursor:pointer}
</style></head>
<body><main><h1>Aurora remote access</h1>
<p>Enter the bridge key for this Aurora Pi. This device will stay signed in.</p>
${note}
<form method="post" action="${LOGIN_PATH}">
<input type="hidden" name="next" value="${escapeHtml(safeNext(next))}">
<input type="password" name="key" autocomplete="current-password" placeholder="Bridge key" autofocus required>
<button type="submit">Open Aurora</button>
</form></main></body></html>`;
  return new Response(html, {
    status,
    headers: {
      "content-type": "text/html; charset=utf-8",
      "cache-control": "no-store",
      "content-security-policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'",
      ...SECURITY_HEADERS,
    },
  });
}

function isAllowedPath(pathname) {
  if (!pathname || !pathname.startsWith("/") || pathname.includes("\\") || pathname.includes("//")) return false;
  if (pathname.includes("/../") || pathname.endsWith("/..") || pathname.includes("/./")) return false;
  if (ALLOWED_EXACT.has(pathname)) return true;
  return ALLOWED_PREFIXES.some((prefix) => pathname.startsWith(prefix));
}

function isAllowedTarget(value, workerOrigin) {
  let target = String(value || "").trim();
  if (!target) return "";
  try {
    const parsed = new URL(target);
    if (parsed.protocol !== "https:" || parsed.username || parsed.password) return "";
    if (parsed.search || parsed.hash) return "";
    const host = parsed.hostname.toLowerCase();
    if (!host || host === "localhost" || !host.includes(".")) return "";
    if (parsed.hostname.includes(":")) return ""; // IPv6 literal
    if (/^\d{1,3}(\.\d{1,3}){3}$/.test(host)) return ""; // IPv4 literal
    if (host.endsWith(".workers.dev") || parsed.origin === workerOrigin) return "";
    return parsed.origin;
  } catch (error) {
    return "";
  }
}

function suppliedKey(request, url) {
  const header = (request.headers.get("x-aurora-key") || "").trim();
  if (header) return { key: header, fromQuery: false };
  const cookie = cookieValue(request, COOKIE).trim();
  if (cookie) return { key: cookie, fromQuery: false };
  const query = (url.searchParams.get(QUERY) || "").trim();
  if (query) return { key: query, fromQuery: true };
  return { key: "", fromQuery: false };
}

async function handleRegister(request, env, workerOrigin) {
  if (request.method !== "POST") return json({ ok: false, error: "method_not_allowed" }, 405);
  const key = (env.REMOTE_KEY || "").trim();
  const auth = (request.headers.get("authorization") || "").replace(/^Bearer\s+/i, "").trim();
  if (!key || !sameKey(auth, key)) return json({ ok: false, error: "unauthorised" }, 401);
  let payload;
  try {
    payload = await request.json();
  } catch (error) {
    return json({ ok: false, error: "invalid_json" }, 400);
  }
  const raw = String((payload && payload.url) || "").trim();
  const target = isAllowedTarget(raw, workerOrigin);
  if (!target) return json({ ok: false, error: "invalid_url", message: "The tunnel address must be a public https origin." }, 400);
  await env.AURORA_KV.put("target", target);
  return json({ ok: true, target });
}

async function handleLogin(request, key) {
  if (request.method === "GET" || request.method === "HEAD") {
    return loginPage("", 200, new URL(request.url).searchParams.get("next") || "/");
  }
  if (request.method !== "POST") return json({ ok: false, error: "method_not_allowed" }, 405);
  const body = await request.text();
  const form = new URLSearchParams(body);
  const supplied = (form.get("key") || "").trim();
  const next = safeNext(form.get("next"));
  if (!sameKey(supplied, key)) return loginPage("That key is not correct. Check the bridge key and try again.", 401, next);
  return new Response(null, {
    status: 303,
    headers: {
      location: next,
      "set-cookie": sessionCookie(key),
      "cache-control": "no-store",
      ...SECURITY_HEADERS,
    },
  });
}

function proxyHeaders(request, supplied, clientIp, workerHost) {
  const headers = new Headers(request.headers);
  for (const name of ["host", "cf-connecting-ip", "cf-ray", "cf-ipcountry", "cf-visitor", "cdn-loop", "x-forwarded-for", "x-real-ip"]) {
    headers.delete(name);
  }
  headers.set("x-aurora-remote", "1");
  headers.set("x-aurora-key", supplied);
  headers.set("x-forwarded-host", workerHost);
  if (clientIp) {
    headers.set("x-aurora-client-ip", clientIp);
    headers.set("x-forwarded-for", clientIp);
    headers.set("x-real-ip", clientIp);
  }
  return headers;
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const workerOrigin = url.origin;
    const pathname = url.pathname;

    if (pathname === REGISTER_PATH) return handleRegister(request, env, workerOrigin);
    const key = (env.REMOTE_KEY || "").trim();
    if (!key) return json({ error: { code: "remote_not_configured", message: "Remote access is not set up on this Worker." } }, 503);
    if (pathname === LOGIN_PATH) return handleLogin(request, key);

    const suppliedInfo = suppliedKey(request, url);
    const supplied = suppliedInfo.key;
    const keyOk = sameKey(supplied, key);

    if (pathname === HEALTH_PATH) {
      if (!keyOk) return json({ error: { code: "remote_key_required", message: "The bridge key is required." } }, 401);
      const target = await env.AURORA_KV.get("target");
      return json({ ok: true, bridge: "aurora-home", registered: Boolean(target) });
    }
    if (pathname.startsWith("/__aurora/")) {
      return json({ error: { code: "not_found", message: "Unknown bridge endpoint." } }, 404);
    }

    const isWebSocket = (request.headers.get("upgrade") || "").toLowerCase() === "websocket";
    const wantsJson = pathname.startsWith("/api/") || pathname.startsWith("/aether/") ||
      ((request.headers.get("accept") || "").includes("application/json") && !(request.headers.get("accept") || "").includes("text/html")) ||
      isWebSocket;

    if (!keyOk) {
      if (wantsJson) {
        return json(
          { error: { code: "remote_key_required", message: "This Aurora link is protected. Set the bridge key in Chronicle or open the link in a browser." } },
          401,
          { "www-authenticate": "AuroraKey" },
        );
      }
      return loginPage("This Aurora link is protected. Enter the bridge key to continue.", 401, pathname + url.search);
    }

    if (!ALLOWED_METHODS.has(request.method)) {
      return json({ error: { code: "method_not_allowed", message: "That request method is not allowed through the Aurora bridge." } }, 405, { allow: "GET, HEAD, POST, PUT, PATCH, DELETE" });
    }
    if (!isAllowedPath(pathname)) {
      return json({ error: { code: "not_found", message: "This path is not part of Aurora." } }, 404);
    }
    if (isWebSocket && pathname !== WS_PATH) {
      return json({ error: { code: "upgrade_not_allowed", message: "WebSocket upgrades are only allowed for the Aurora terminal." } }, 403);
    }
    if (request.method !== "GET" && request.method !== "HEAD" && !pathname.startsWith("/api/")) {
      return json({ error: { code: "method_not_allowed", message: "Only Aurora API paths accept writes." } }, 405, { allow: "GET, HEAD" });
    }
    if (isWebSocket && request.method !== "GET") {
      return json({ error: { code: "method_not_allowed", message: "WebSocket upgrades must use GET." } }, 405);
    }

    // A browser link with ?aurora_key=... signs in and swaps the key for the
    // session cookie, so the key leaves the address bar and the upstream URL.
    if (suppliedInfo.fromQuery && !wantsJson && !isWebSocket) {
      const clean = new URL(url.toString());
      clean.searchParams.delete(QUERY);
      return new Response(null, {
        status: 303,
        headers: {
          location: clean.pathname + clean.search,
          "set-cookie": sessionCookie(key),
          "cache-control": "no-store",
          ...SECURITY_HEADERS,
        },
      });
    }

    const target = await env.AURORA_KV.get("target");
    if (!target) {
      return json({ error: { code: "aurora_offline", message: "Aurora is not reachable through its bridge right now. Check the Pi and try again." } }, 503);
    }

    const length = Number(request.headers.get("content-length") || 0);
    if (Number.isFinite(length) && length > MAX_BODY_BYTES) {
      return json({ error: { code: "payload_too_large", message: "That upload is larger than the bridge allows in one request. Chronicle sends 4 MiB chunks." } }, 413);
    }

    const cleanUrl = new URL(url.toString());
    cleanUrl.searchParams.delete(QUERY);
    const upstream = target.replace(/\/$/, "") + pathname + cleanUrl.search;
    const clientIp = request.headers.get("cf-connecting-ip") || "";
    const headers = proxyHeaders(request, supplied, clientIp, url.host);

    if (isWebSocket) {
      // A 101 response carries the WebSocket in response.webSocket. Return it
      // directly; wrapping it in a new Response without that field throws.
      try {
        return await fetch(upstream, { method: "GET", headers });
      } catch (error) {
        return json({ error: { code: "aurora_unreachable", message: "Aurora did not answer through its bridge. Try again in a moment." } }, 502);
      }
    }

    const init = { method: request.method, headers, redirect: "manual" };
    if (!["GET", "HEAD"].includes(request.method)) init.body = request.body;
    let response;
    try {
      response = await fetch(upstream, init);
    } catch (error) {
      return json({ error: { code: "aurora_unreachable", message: "Aurora did not answer through its bridge. Try again in a moment." } }, 502);
    }
    if (suppliedInfo.fromQuery) {
      const responseHeaders = new Headers(response.headers);
      responseHeaders.append("set-cookie", sessionCookie(key));
      return new Response(response.body, { status: response.status, statusText: response.statusText, headers: responseHeaders });
    }
    // new Response(body, response) keeps status, headers and cf properties.
    return new Response(response.body, response);
  },
};
