// Aurora remote front door for Cloudflare Workers.
//
// The Pi runs a Cloudflare tunnel (quick tunnel or named tunnel) and publishes
// the current tunnel URL to this Worker through /__aurora/register. Phones and
// browsers only ever use the stable https://<worker>.<subdomain>.workers.dev
// address. Every request must carry the Aurora remote key, either as the
// X-Aurora-Key header (Chronicle app) or as the aurora_key cookie set by the
// login page after the key is entered once in a browser.
//
// Bindings: AURORA_KV (KV namespace), REMOTE_KEY (secret text).

const COOKIE = "aurora_key";
const LOGIN_PATH = "/__aurora/login";
const REGISTER_PATH = "/__aurora/register";

function json(body, status = 200, headers = {}) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json; charset=utf-8", "cache-control": "no-store", ...headers },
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

function loginPage(message, status = 401) {
  const note = message ? `<p style="color:#ffb4a2;margin:0 0 14px">${message}</p>` : "";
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
<p>Enter the remote key from the Aurora tunnel setup on the Pi. This device will stay signed in.</p>
${note}
<form method="post" action="${LOGIN_PATH}">
<input type="password" name="key" autocomplete="current-password" placeholder="Remote key" autofocus required>
<button type="submit">Open Aurora</button>
</form></main></body></html>`;
  return new Response(html, {
    status,
    headers: { "content-type": "text/html; charset=utf-8", "cache-control": "no-store" },
  });
}

async function handleRegister(request, env) {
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
  let target = String((payload && payload.url) || "").trim();
  try {
    const parsed = new URL(target);
    if (parsed.protocol !== "https:") return json({ ok: false, error: "https_required" }, 400);
    target = parsed.origin;
  } catch (error) {
    return json({ ok: false, error: "invalid_url" }, 400);
  }
  await env.AURORA_KV.put("target", target);
  return json({ ok: true, target });
}

async function handleLogin(request, key) {
  if (request.method !== "POST") return loginPage("", 200);
  const body = await request.text();
  const form = new URLSearchParams(body);
  const supplied = (form.get("key") || "").trim();
  if (!sameKey(supplied, key)) return loginPage("That key is not correct. Check the remote key on the Pi and try again.", 401);
  return new Response(null, {
    status: 303,
    headers: {
      location: "/",
      "set-cookie": `${COOKIE}=${encodeURIComponent(key)}; Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age=31536000`,
      "cache-control": "no-store",
    },
  });
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.pathname === REGISTER_PATH) return handleRegister(request, env);
    const key = (env.REMOTE_KEY || "").trim();
    if (!key) return json({ error: { code: "remote_not_configured", message: "Remote access is not set up on this Worker." } }, 503);
    if (url.pathname === LOGIN_PATH) return handleLogin(request, key);

    const supplied = (request.headers.get("x-aurora-key") || cookieValue(request, COOKIE) || "").trim();
    if (!sameKey(supplied, key)) {
      const accept = request.headers.get("accept") || "";
      const wantsJson = url.pathname.startsWith("/api/") || url.pathname.startsWith("/aether/") ||
        (accept.includes("application/json") && !accept.includes("text/html"));
      if (wantsJson) {
        return json({ error: { code: "remote_key_required", message: "This Aurora link is protected. Set the remote key in Chronicle or open the link in a browser." } }, 401, { "www-authenticate": "AuroraKey" });
      }
      return loginPage("This Aurora link is protected. Enter the remote key to continue.", 401);
    }

    const target = await env.AURORA_KV.get("target");
    if (!target) {
      return json({ error: { code: "aurora_offline", message: "Aurora is not reachable through its tunnel right now. Check the Pi and try again." } }, 503);
    }
    const upstream = target.replace(/\/$/, "") + url.pathname + url.search;
    const clientIp = request.headers.get("cf-connecting-ip") || "";
    const headers = new Headers(request.headers);
    headers.delete("host");
    headers.delete("cf-connecting-ip");
    headers.delete("cf-ray");
    headers.set("x-aurora-remote", "1");
    headers.set("x-aurora-key", supplied);
    if (clientIp) headers.set("x-aurora-client-ip", clientIp);
    const isWebSocket = (request.headers.get("upgrade") || "").toLowerCase() === "websocket";
    if (isWebSocket) {
      // A 101 response carries the WebSocket in response.webSocket. Return it
      // directly; wrapping it in a new Response without that field throws.
      try {
        return await fetch(upstream, { method: "GET", headers });
      } catch (error) {
        return json({ error: { code: "aurora_unreachable", message: "Aurora did not answer through its tunnel. Try again in a moment." } }, 502);
      }
    }
    const init = { method: request.method, headers, redirect: "manual" };
    if (!["GET", "HEAD"].includes(request.method)) init.body = request.body;
    let response;
    try {
      response = await fetch(upstream, init);
    } catch (error) {
      return json({ error: { code: "aurora_unreachable", message: "Aurora did not answer through its tunnel. Try again in a moment." } }, 502);
    }
    // new Response(body, response) keeps status, headers and cf properties.
    return new Response(response.body, response);
  },
};
