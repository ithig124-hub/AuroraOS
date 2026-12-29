#!/usr/bin/env bash
# Give Aurora a stable https address through Cloudflare, with a remote key.
#
# Two modes:
#
#   Worker mode (default, no domain needed):
#     sudo bash deploy/cloudflare-tunnel.sh --api-token <TOKEN>
#     or set CF_API_TOKEN in the environment instead of putting it in argv.
#     Deploys a small Worker "aurora-home" (or --worker NAME) in your Cloudflare
#     account, with a KV store and the remote key. The stable address is
#     https://aurora-home.<your-subdomain>.workers.dev. The Pi runs cloudflared
#     as a quick tunnel and publishes its current tunnel URL to the Worker, so
#     the phone address never changes.
#     Token scopes: Workers Scripts:Edit, Workers KV Storage:Edit, Account:Read.
#     The API token is used only for this deployment and is never written to
#     disk by this script or by Aurora.
#
#   Worker-only mode (from any Linux machine, no root or systemd needed):
#     CF_API_TOKEN=... bash deploy/cloudflare-tunnel.sh --worker-only --account-id <ID> [--kv-id <ID>] [--url https://...]
#     Creates/updates only the Worker and its KV store (one KV key: target),
#     then prints the Worker URL and a new remote key. Use that URL and key in
#     Aurora's Remote Access page or Terminal page on the Pi. It does not
#     touch cloudflared, systemd, or any update bucket or other Worker.
#     AURORA_REMOTE_KEY in the environment (or --key) sets the bridge key;
#     --kv-id reuses an existing KV namespace instead of listing or creating one.
#
#   Named tunnel mode (you have a domain on Cloudflare):
#     sudo bash deploy/cloudflare-tunnel.sh --tunnel-token <TOKEN> --url https://aurora.example.com
#     Create the tunnel in Zero Trust > Networks > Tunnels, add a Public
#     Hostname for http://localhost:8788, then run this with the tunnel token.
#
# Both modes:
#   * install cloudflared and a systemd unit (aurora-tunnel.service)
#   * create a random remote key (or use --key)
#   * write /var/lib/aurora/remote-access.json and a systemd drop-in so Aurora
#     requires the key on every request that comes through Cloudflare
#   * restart Aurora and print the address and key to type in Chronicle
#
# Local LAN use stays as it is: no key is needed on the home network.
set -euo pipefail

PORT="${AURORA_PORT:-8788}"
APP_USER="${AURORA_SERVICE_USER:-aurora}"
DATA_DIR="${AURORA_DATA_DIR:-/var/lib/aurora}"
DROPIN_DIR=/etc/systemd/system/aurora-api.service.d
WORKER_NAME="aurora-home"
WORKER_ONLY=0
KEY="${AURORA_REMOTE_KEY:-}"
API_TOKEN="${CF_API_TOKEN:-}"
ACCOUNT_ID=""
KV_ID="${AURORA_KV_ID:-}"
TUNNEL_TOKEN=""
PUBLIC_URL=""
CLOUDFLARED_BIN="/usr/local/bin/cloudflared"

say() { printf '\033[1;36m==>\033[0m %s\n' "$*"; }
ok() { printf '    \033[1;32mOK:\033[0m %s\n' "$*"; }
warn() { printf '    \033[1;33mWARNING:\033[0m %s\n' "$*"; }
fail() { printf '\033[1;31mERROR:\033[0m %s\n' "$*" >&2; exit 1; }

while [ "$#" -gt 0 ]; do
  case "$1" in
    --api-token) API_TOKEN="${2:-}"; shift 2 ;;
    --account-id) ACCOUNT_ID="${2:-}"; shift 2 ;;
    --kv-id) KV_ID="${2:-}"; shift 2 ;;
    --worker) WORKER_NAME="${2:-}"; shift 2 ;;
    --worker-only) WORKER_ONLY=1; shift ;;
    --tunnel-token) TUNNEL_TOKEN="${2:-}"; shift 2 ;;
    --url) PUBLIC_URL="${2:-}"; shift 2 ;;
    --key) KEY="${2:-}"; shift 2 ;;
    --port) PORT="${2:-}"; shift 2 ;;
    -h|--help) sed -n '2,38p' "$0"; exit 0 ;;
    *) printf 'Unknown argument: %s\n' "$1" >&2; exit 2 ;;
  esac
done

if [ "$WORKER_ONLY" -eq 0 ]; then
  [ "$(uname -s)" = "Linux" ] || fail "This script runs on the Orange Pi (Linux)."
  [ "$(id -u)" -eq 0 ] || fail "Run as root: sudo bash deploy/cloudflare-tunnel.sh ..."
  command -v systemctl >/dev/null || fail "systemd is required."
  [ -f "$DATA_DIR/aurora.db" ] || warn "$DATA_DIR/aurora.db was not found; is Aurora installed here? Continuing."
fi
command -v curl >/dev/null || fail "curl is required."
command -v python3 >/dev/null || fail "python3 is required."

if [ -z "$TUNNEL_TOKEN" ] && [ -z "$API_TOKEN" ]; then
  fail "Give either --tunnel-token <TOKEN> --url https://your-name (named tunnel) or --api-token <TOKEN> (Worker mode)."
fi
if [ -n "$TUNNEL_TOKEN" ] && [ -z "$PUBLIC_URL" ]; then
  fail "Named tunnel mode also needs --url https://your-name.example.com (the Public Hostname from Cloudflare)."
fi
if [ -n "$PUBLIC_URL" ]; then
  case "$PUBLIC_URL" in https://*) ;; *) fail "--url must start with https://" ;; esac
fi
if [ -z "$KEY" ]; then
  KEY="$(python3 -c 'import secrets; print(secrets.token_hex(24))')"
fi
case "$KEY" in
  *[!A-Za-z0-9_-]*) fail "The remote key may use only letters, digits, dash and underscore." ;;
esac
[ "${#KEY}" -ge 16 ] || fail "The remote key must be at least 16 characters."
if [ "$WORKER_ONLY" -eq 0 ] && ! id "$APP_USER" >/dev/null 2>&1; then
  fail "The Aurora service user '$APP_USER' does not exist. Install Aurora first."
fi

install_cloudflared() {
  if command -v cloudflared >/dev/null; then
    ok "cloudflared is already installed: $(cloudflared --version 2>/dev/null | head -n1)"
    return
  fi
  say "Installing cloudflared"
  local arch="amd64"
  case "$(uname -m)" in
    aarch64|arm64) arch="arm64" ;;
    armv7l|armv6l|arm) arch="armhf" ;;
    x86_64|amd64) arch="amd64" ;;
    *) fail "Unsupported CPU architecture: $(uname -m)" ;;
  esac
  local deb="/tmp/cloudflared-${arch}.deb"
  curl -fsSL "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-${arch}.deb" -o "$deb" \
    || fail "Could not download cloudflared. Check the Pi's internet connection."
  dpkg -i "$deb" >/dev/null || fail "Could not install cloudflared."
  rm -f "$deb"
  ok "cloudflared installed: $(cloudflared --version 2>/dev/null | head -n1)"
}

write_remote_state() {
  local url="$1" provider="$2"
  mkdir -p "$DATA_DIR"
  python3 - "$DATA_DIR/remote-access.json" "$url" "$KEY" "$provider" <<'PY'
import json, sys, time
path, url, key, provider = sys.argv[1:5]
with open(path, "w", encoding="utf-8") as handle:
    json.dump({"url": url.rstrip("/"), "key": key, "provider": provider,
               "updatedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}, handle)
PY
  chown root:"$APP_USER" "$DATA_DIR/remote-access.json"
  chmod 0640 "$DATA_DIR/remote-access.json"

  mkdir -p "$DROPIN_DIR"
  cat > "$DROPIN_DIR/30-remote.conf" <<EOF
[Service]
Environment="AURORA_REMOTE_KEY=$KEY"
EOF
  chmod 0644 "$DROPIN_DIR/30-remote.conf"
  ok "Remote key saved for Aurora and written to $DATA_DIR/remote-access.json"
}

write_named_service() {
  mkdir -p /etc/cloudflared
  printf '%s' "$TUNNEL_TOKEN" > /etc/cloudflared/aurora-token
  chmod 0600 /etc/cloudflared/aurora-token
  cat > /etc/systemd/system/aurora-tunnel.service <<EOF
[Unit]
Description=Aurora Cloudflare tunnel (named)
After=network-online.target aurora-api.service
Wants=network-online.target

[Service]
Type=simple
ExecStart=/bin/sh -c 'exec $CLOUDFLARED_BIN tunnel --no-autoupdate run --token "\$(cat /etc/cloudflared/aurora-token)"'
Restart=always
RestartSec=5
NoNewPrivileges=yes

[Install]
WantedBy=multi-user.target
EOF
}

write_quick_service() {
  local worker_url="$1"
  cat > /usr/local/sbin/aurora-tunnel-run <<EOF
#!/usr/bin/env bash
# Starts the Aurora quick tunnel and publishes its current URL to the Worker,
# so the stable $worker_url address always reaches this Pi.
set -uo pipefail
WORKER_URL="$worker_url"
REMOTE_KEY="$KEY"
PORT="$PORT"
LOG="/run/aurora-tunnel.log"
rm -f "\$LOG"
$CLOUDFLARED_BIN tunnel --no-autoupdate --url "http://127.0.0.1:\$PORT" >"\$LOG" 2>&1 &
CHILD=\$!
trap 'kill \$CHILD 2>/dev/null || true; wait \$CHILD 2>/dev/null || true; exit 0' TERM INT
URL=""
for _ in \$(seq 1 60); do
  URL=\$(grep -Eo 'https://[a-z0-9-]+\.trycloudflare\.com' "\$LOG" | head -n1 || true)
  [ -n "\$URL" ] && break
  kill -0 \$CHILD 2>/dev/null || break
  sleep 1
done
if [ -z "\$URL" ]; then
  echo "aurora-tunnel: cloudflared did not report a tunnel URL" >&2
  wait \$CHILD
  exit 1
fi
echo "aurora-tunnel: quick tunnel is \$URL"
for _ in \$(seq 1 10); do
  if curl -fsS -m 20 -X POST "\$WORKER_URL/__aurora/register" \\
      -H "Authorization: Bearer \$REMOTE_KEY" -H "Content-Type: application/json" \\
      -d "{\"url\":\"\$URL\"}" >/dev/null; then
    echo "aurora-tunnel: published to \$WORKER_URL"
    break
  fi
  sleep 3
done
wait \$CHILD
EOF
  chmod 0700 /usr/local/sbin/aurora-tunnel-run
  cat > /etc/systemd/system/aurora-tunnel.service <<EOF
[Unit]
Description=Aurora Cloudflare quick tunnel and Worker registration
After=network-online.target aurora-api.service
Wants=network-online.target aurora-api.service

[Service]
Type=simple
ExecStart=/usr/local/sbin/aurora-tunnel-run
Restart=always
RestartSec=5
NoNewPrivileges=yes

[Install]
WantedBy=multi-user.target
EOF
}

cf_api() {
  local method="$1" path="$2"; shift 2
  curl -fsS -X "$method" "https://api.cloudflare.com/client/v4$path" \
    -H "Authorization: Bearer $API_TOKEN" -H "Content-Type: application/json" "$@"
}

deploy_worker() {
  if [ -z "$ACCOUNT_ID" ]; then
    say "Checking the Cloudflare account"
    local accounts
    accounts="$(cf_api GET "/accounts?per_page=50")" || fail "Cloudflare rejected the API token. Check the token and its scopes (Workers Scripts:Edit, Workers KV Storage:Edit, Account:Read)."
    ACCOUNT_ID="$(python3 - "$accounts" <<'PY'
import json, sys
data = json.loads(sys.argv[1])
rows = data.get("result") or []
if not rows:
    sys.exit("This token cannot list any Cloudflare account. Give a token with Account:Read, or pass --account-id.")
print(rows[0]["id"])
PY
)" || fail "Could not choose a Cloudflare account. Pass --account-id."
  fi
  ok "Using account $ACCOUNT_ID"

  if [ -n "$PUBLIC_URL" ]; then
    ok "Worker address: $PUBLIC_URL"
  else
    say "Checking the workers.dev subdomain"
    local subdomain_json subdomain
    subdomain_json="$(cf_api GET "/accounts/$ACCOUNT_ID/workers/subdomain" 2>/dev/null || true)"
    subdomain="$(python3 - "$subdomain_json" <<'PY'
import json, sys
try:
    data = json.loads(sys.argv[1])
    print(((data.get("result") or {}).get("subdomain") or "").strip())
except Exception:
    print("")
PY
)"
    if [ -z "$subdomain" ]; then
      subdomain="$(cf_api GET "/accounts/$ACCOUNT_ID/subdomain" 2>/dev/null | python3 -c 'import json,sys; print(((json.load(sys.stdin).get("result") or {}).get("subdomain") or "").strip())' 2>/dev/null || true)"
    fi
    [ -n "$subdomain" ] || fail "This account has no workers.dev subdomain yet, or the token cannot read it. Pass --url https://$WORKER_NAME.<your-subdomain>.workers.dev and run again."
    PUBLIC_URL="https://${WORKER_NAME}.${subdomain}.workers.dev"
    ok "Workers subdomain: $subdomain"
  fi

  say "Preparing the Worker KV store"
  local kv_json kv_id="$KV_ID"
  if [ -z "$kv_id" ]; then
    kv_json="$(cf_api GET "/accounts/$ACCOUNT_ID/storage/kv/namespaces?per_page=100")" || fail "Could not list KV namespaces."
    kv_id="$(python3 - "$kv_json" "$WORKER_NAME-kv" <<'PY'
import json, sys
data = json.loads(sys.argv[1]); wanted = sys.argv[2]
for row in data.get("result") or []:
    if row.get("title") == wanted:
        print(row.get("id")); break
PY
)"
    if [ -z "$kv_id" ]; then
      kv_json="$(cf_api POST "/accounts/$ACCOUNT_ID/storage/kv/namespaces" --data "{\"title\":\"$WORKER_NAME-kv\"}")" || fail "Could not create the KV namespace."
      kv_id="$(python3 -c 'import json,sys; print((json.load(sys.stdin).get("result") or {}).get("id") or "")' <<<"$kv_json")"
    fi
    [ -n "$kv_id" ] || fail "Could not create or find the KV namespace."
    ok "KV namespace $WORKER_NAME-kv is $kv_id"
  else
    ok "KV namespace id: $kv_id"
  fi

  say "Deploying Worker $WORKER_NAME"
  local worker_js
  worker_js="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/deploy/cloudflare/worker.js"
  [ -f "$worker_js" ] || fail "deploy/cloudflare/worker.js is missing from this release."
  local metadata
  metadata="{\"main_module\":\"worker.js\",\"compatibility_date\":\"2026-12-01\",\"bindings\":[{\"type\":\"kv_namespace\",\"name\":\"AURORA_KV\",\"namespace_id\":\"$kv_id\"},{\"type\":\"secret_text\",\"name\":\"REMOTE_KEY\",\"text\":\"$KEY\"}]}"
  local response
  response="$(curl -fsS -X PUT "https://api.cloudflare.com/client/v4/accounts/$ACCOUNT_ID/workers/scripts/$WORKER_NAME" \
      -H "Authorization: Bearer $API_TOKEN" \
      -F "metadata=$metadata;type=application/json" \
      -F "worker.js=@$worker_js;type=application/javascript+module")" \
    || fail "Cloudflare refused the Worker upload. Check that the token has Workers Scripts:Edit."
  python3 - "$response" <<'PY'
import json, sys
data = json.loads(sys.argv[1])
if not data.get("success", True):
    sys.exit("Worker upload failed: " + str(data.get("errors")))
PY
  ok "Worker deployed"

  if [ "$WORKER_ONLY" -eq 0 ]; then
    write_remote_state "$PUBLIC_URL" "cloudflare-worker"
    write_quick_service "$PUBLIC_URL"
  fi
}

if [ -n "$TUNNEL_TOKEN" ]; then
  say "Named tunnel mode"
  install_cloudflared
  write_remote_state "$PUBLIC_URL" "cloudflare-tunnel"
  write_named_service
else
  say "Worker mode (stable workers.dev address, no domain needed)"
  if [ "$WORKER_ONLY" -eq 0 ]; then
    install_cloudflared
  fi
  deploy_worker
fi

if [ "$WORKER_ONLY" -eq 1 ]; then
  say "Worker-only mode: Worker and KV store are ready"
  printf 'Worker URL: %s\n' "$PUBLIC_URL"
  printf 'Remote key: %s\n' "$KEY"
  printf 'On the Pi open Remote Access, enter this URL and key, then press Save and turn on.\n'
  printf 'No Cloudflare API token is needed on the Pi after this step.\n'
  exit 0
fi

say "Starting services"
systemctl daemon-reload
systemctl restart aurora-api.service
systemctl enable aurora-tunnel.service >/dev/null 2>&1 || true
systemctl restart aurora-tunnel.service
sleep 2
if systemctl is-active --quiet aurora-api.service; then
  ok "aurora-api is running"
else
  warn "aurora-api is not active. Check: sudo journalctl -u aurora-api -n 50 --no-pager"
fi
if systemctl is-active --quiet aurora-tunnel.service; then
  ok "aurora-tunnel is running"
else
  warn "aurora-tunnel is not active yet. Check: sudo journalctl -u aurora-tunnel -n 50 --no-pager"
fi

cat <<EOF

====================================================================
 Aurora remote access is set up.

 Address to type in Chronicle (Remote address):
   $PUBLIC_URL

 Remote key (type it in Chronicle Remote key, once):
   $KEY

 Test in a browser on mobile data:
   open $PUBLIC_URL and enter the remote key.

 The key is also shown in Aurora: Home > status, or GET /api/v1/status/remote.
 Keep it private: anyone with the link and the key can reach Aurora.
====================================================================
EOF
