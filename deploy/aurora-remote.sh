#!/usr/bin/env bash
# Apply Aurora's remote access state as root.
#
# Installed as /usr/local/sbin/aurora-remote and called by the API through a
# narrow sudo rule: sudo -n /usr/local/sbin/aurora-remote
#
# It reads the saved Worker address and remote key from
# /var/lib/aurora/remote-access.json and the off flag from
# /var/lib/aurora/remote-access.off. It installs cloudflared if needed, writes
# the cloudflared quick-tunnel runner and systemd unit, then starts or stops
# aurora-tunnel.service. It needs no Cloudflare API token: the Worker and KV
# store are created once by deploy/cloudflare-tunnel.sh, and after that the Pi
# only keeps the remote URL and remote key.
set -euo pipefail

DATA_DIR="${AURORA_DATA_DIR:-/var/lib/aurora}"
PORT="${AURORA_PORT:-8788}"
CLOUDFLARED_BIN="${AURORA_CLOUDFLARED_BIN:-/usr/local/bin/cloudflared}"
RUNNER="/usr/local/sbin/aurora-tunnel-run"
UNIT="/etc/systemd/system/aurora-tunnel.service"
CONFIG="$DATA_DIR/remote-access.json"
OFF="$DATA_DIR/remote-access.off"

fail() { printf 'aurora-remote: ERROR: %s\n' "$*" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || fail "Run as root."
command -v systemctl >/dev/null 2>&1 || fail "systemd is required."
command -v python3 >/dev/null 2>&1 || fail "python3 is required."
command -v curl >/dev/null 2>&1 || fail "curl is required."

stop_tunnel() {
  systemctl disable --now aurora-tunnel.service >/dev/null 2>&1 || true
}

# Read and validate the saved URL and key without echoing the key.
URL=""
KEY=""
if [ -f "$CONFIG" ] && [ ! -f "$OFF" ]; then
  while IFS=$'\t' read -r saved_url saved_key; do
    URL="$saved_url"
    KEY="$saved_key"
  done < <(python3 - "$CONFIG" <<'PY'
import json, re, sys
try:
    data = json.load(open(sys.argv[1], encoding="utf-8"))
except Exception:
    raise SystemExit(0)
url = str(data.get("url") or "").strip().rstrip("/")
key = str(data.get("key") or "").strip()
if not re.match(r"^https://[A-Za-z0-9.-]+(?::[0-9]{1,5})?$", url):
    url = ""
if not re.match(r"^[A-Za-z0-9_-]{16,128}$", key):
    key = ""
if url and key:
    print(url + "\t" + key)
PY
)
fi

if [ -z "$URL" ] || [ -z "$KEY" ]; then
  stop_tunnel
  echo "Remote access is off."
  exit 0
fi

ensure_cloudflared() {
  if [ -x "$CLOUDFLARED_BIN" ]; then
    return 0
  fi
  if command -v cloudflared >/dev/null 2>&1; then
    CLOUDFLARED_BIN="$(command -v cloudflared)"
    return 0
  fi
  local arch="amd64"
  case "$(uname -m)" in
    aarch64|arm64) arch="arm64" ;;
    armv7l|armv6l|arm) arch="armhf" ;;
    x86_64|amd64) arch="amd64" ;;
    *) fail "Unsupported CPU architecture: $(uname -m)" ;;
  esac
  local tmp
  tmp="$(mktemp -d)"
  local deb="$tmp/cloudflared-${arch}.deb"
  curl -fsSL "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-${arch}.deb" -o "$deb" \
    || { rm -rf "$tmp"; fail "Could not download cloudflared. Check the Pi's internet connection."; }
  dpkg -i "$deb" >/dev/null || { rm -rf "$tmp"; fail "Could not install cloudflared."; }
  rm -rf "$tmp"
  CLOUDFLARED_BIN="$(command -v cloudflared || echo /usr/local/bin/cloudflared)"
  [ -x "$CLOUDFLARED_BIN" ] || fail "cloudflared was installed but its path was not found."
}

ensure_cloudflared

cat > "$RUNNER" <<EOF
#!/usr/bin/env bash
# Starts the Aurora quick tunnel and keeps publishing its current URL to the
# Worker, so the stable $URL address always reaches this Pi. Runs as
# aurora-tunnel.service and starts again at boot.
set -uo pipefail
WORKER_URL="$URL"
REMOTE_KEY="$KEY"
PORT="$PORT"
CLOUDFLARED="$CLOUDFLARED_BIN"
LOG="/run/aurora-tunnel.log"
URL_FILE="/run/aurora-tunnel-url"
rm -f "\$LOG" "\$URL_FILE"
"\$CLOUDFLARED" tunnel --no-autoupdate --url "http://127.0.0.1:\$PORT" >"\$LOG" 2>&1 &
CHILD=\$!
REGISTER_PID=""
cleanup() {
  [ -n "\$REGISTER_PID" ] && kill "\$REGISTER_PID" 2>/dev/null || true
  kill "\$CHILD" 2>/dev/null || true
  wait "\$CHILD" 2>/dev/null || true
  exit 0
}
trap cleanup TERM INT
URL_FOUND=""
for _ in \$(seq 1 60); do
  URL_FOUND=\$(grep -Eo 'https://[a-z0-9-]+\.trycloudflare\.com' "\$LOG" | head -n1 || true)
  [ -n "\$URL_FOUND" ] && break
  kill -0 \$CHILD 2>/dev/null || break
  sleep 1
done
if [ -z "\$URL_FOUND" ]; then
  echo "aurora-tunnel: cloudflared did not report a tunnel URL" >&2
  wait \$CHILD
  exit 1
fi
echo "\$URL_FOUND" > "\$URL_FILE"
echo "aurora-tunnel: quick tunnel is \$URL_FOUND"
# Keep the Worker's saved target fresh: register now, then again every minute
# while the tunnel process is alive. A quick tunnel URL changes when
# cloudflared restarts, and the Worker loses nothing if a registration is late.
(
  while kill -0 "\$CHILD" 2>/dev/null; do
    for _ in \$(seq 1 5); do
      if curl -fsS -m 20 -X POST "\$WORKER_URL/__aurora/register" \\
          -H "Authorization: Bearer \$REMOTE_KEY" -H "Content-Type: application/json" \\
          -d "{\"url\":\"\$URL_FOUND\"}" >/dev/null 2>&1; then
        break
      fi
      sleep 3
    done
    sleep 60
  done
) &
REGISTER_PID=\$!
wait \$CHILD
EOF
chmod 0700 "$RUNNER"
chown root:root "$RUNNER"

cat > "$UNIT" <<EOF
[Unit]
Description=Aurora Cloudflare quick tunnel and Worker registration
After=network-online.target aurora-api.service
Wants=network-online.target aurora-api.service

[Service]
Type=simple
ExecStart=$RUNNER
Restart=always
RestartSec=5
NoNewPrivileges=yes

[Install]
WantedBy=multi-user.target
EOF
chmod 0644 "$UNIT"
chown root:root "$UNIT"

systemctl daemon-reload
systemctl enable aurora-tunnel.service >/dev/null 2>&1 || true
systemctl restart aurora-tunnel.service
echo "Remote access tunnel is on."
