#!/usr/bin/env bash
# Aurora remote access one-time setup (Cloudflare bridge).
#
# Installed as /usr/local/sbin/aurora-remote-setup and allowed for the aurora
# service user through one narrow sudo rule, so it can be run from
# AuroraOS System > Terminal:
#
#   sudo aurora-remote-setup
#
# It reads the bridge address and bridge key that the Terminal page (or the
# Remote Access page) saved in /var/lib/aurora/remote-access.json, runs the
# root-owned aurora-remote helper (which installs cloudflared, writes the
# quick-tunnel runner and enables aurora-tunnel.service at boot), then waits
# for the public https address to answer through the Cloudflare Worker and
# prints the link. It needs no Cloudflare API token and never prints the key.
#
# It can also be given the address and key directly, for an SSH one-time setup:
#   sudo aurora-remote-setup --url https://aurora-home.example.workers.dev --key <bridge-key>
#
# The home LAN address is not changed by this script.
set -euo pipefail

DATA_DIR="${AURORA_DATA_DIR:-/var/lib/aurora}"
CONFIG="$DATA_DIR/remote-access.json"
OFF="$DATA_DIR/remote-access.off"
REMOTE_HELPER="${AURORA_REMOTE_HELPER:-/usr/local/sbin/aurora-remote}"
PORT="${AURORA_PORT:-8788}"
WAIT_SECONDS="${AURORA_REMOTE_WAIT:-90}"

say() { printf '\033[1;36m==>\033[0m %s\n' "$*"; }
ok() { printf '    \033[1;32mOK:\033[0m %s\n' "$*"; }
warn() { printf '    \033[1;33mWARNING:\033[0m %s\n' "$*"; }
fail() { printf '\033[1;31mERROR:\033[0m %s\n' "$*" >&2; exit 1; }

URL_ARG=""
KEY_ARG=""
while [ "$#" -gt 0 ]; do
  case "$1" in
    --url) URL_ARG="${2:-}"; shift 2 ;;
    --key) KEY_ARG="${2:-}"; shift 2 ;;
    --wait) WAIT_SECONDS="${2:-90}"; shift 2 ;;
    -h|--help) sed -n '2,24p' "$0"; exit 0 ;;
    *) printf 'Unknown argument: %s\n' "$1" >&2; exit 2 ;;
  esac
done

[ "$(id -u)" -eq 0 ] || fail "Run this as root: sudo aurora-remote-setup"
command -v curl >/dev/null 2>&1 || fail "curl is required."
command -v python3 >/dev/null 2>&1 || fail "python3 is required."
command -v systemctl >/dev/null 2>&1 || fail "systemd is required."

validate_url() {
  python3 - "$1" <<'PY'
import re, sys
url = (sys.argv[1] if len(sys.argv) > 1 else "").strip().rstrip("/")
if not re.match(r"^https://[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?(?::[0-9]{1,5})?$", url):
    raise SystemExit(1)
host = url.split("://", 1)[1].split(":", 1)[0].lower()
if "." not in host or host == "localhost":
    raise SystemExit(1)
print(url)
PY
}

write_config() {
  local url="$1" key="$2"
  mkdir -p "$DATA_DIR"
  python3 - "$CONFIG" "$url" "$key" <<'PY'
import json, os, sys, time
path, url, key = sys.argv[1:4]
tmp = path + f".new-{os.getpid()}"
with open(tmp, "w", encoding="utf-8") as handle:
    json.dump({"url": url.rstrip("/"), "key": key, "provider": "cloudflare-worker",
               "updatedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}, handle)
os.chmod(tmp, 0o640)
os.replace(tmp, path)
PY
  if getent group aurora >/dev/null 2>&1; then
    chown root:aurora "$CONFIG"
  else
    chown root:root "$CONFIG"
  fi
  chmod 0640 "$CONFIG"
  rm -f "$OFF"
}

URL=""
KEY=""
if [ -n "$URL_ARG" ] || [ -n "$KEY_ARG" ]; then
  [ -n "$URL_ARG" ] && [ -n "$KEY_ARG" ] || fail "Give both --url https://... and --key <bridge-key>, or neither (it reads the saved address and key)."
  URL="$(validate_url "$URL_ARG")" || fail "The bridge address must be an https address, for example https://aurora-home.dualcore-connect.workers.dev"
  case "$KEY_ARG" in
    *[!A-Za-z0-9_-]*|"") fail "The bridge key may use only letters, digits, dash and underscore." ;;
  esac
  [ "${#KEY_ARG}" -ge 16 ] || fail "The bridge key must be at least 16 characters."
  KEY="$KEY_ARG"
  write_config "$URL" "$KEY"
  ok "Bridge address and key saved in $CONFIG"
else
  if [ ! -f "$CONFIG" ]; then
    fail "No remote access address and key are saved yet. In Aurora System > Terminal, type the bridge address and bridge key in the Remote access card and press Save key and set up, then run sudo aurora-remote-setup again."
  fi
  SAVED="$(python3 - "$CONFIG" <<'PY'
import json, re, sys
try:
    data = json.load(open(sys.argv[1], encoding="utf-8"))
except Exception:
    raise SystemExit(0)
url = str(data.get("url") or "").strip().rstrip("/")
key = str(data.get("key") or "").strip()
if re.match(r"^https://[A-Za-z0-9.-]+(?::[0-9]{1,5})?$", url) and re.match(r"^[A-Za-z0-9_-]{16,128}$", key):
    print(url + "\t" + key)
PY
)"
  [ -n "$SAVED" ] || fail "The saved remote access address or key is missing or invalid. Save them again in the Remote access card on the Terminal page."
  URL="${SAVED%%$'\t'*}"
  KEY="${SAVED#*$'\t'}"
fi

[ -x "$REMOTE_HELPER" ] || fail "$REMOTE_HELPER is not installed yet. Update Aurora first (sudo aurora-update), then run sudo aurora-remote-setup again."

say "Installing cloudflared and starting the Aurora tunnel service"
if ! "$REMOTE_HELPER"; then
  fail "The tunnel helper did not finish. Check: sudo journalctl -u aurora-tunnel -n 50 --no-pager ; and make sure the Pi has internet access."
fi
systemctl enable aurora-tunnel.service >/dev/null 2>&1 || warn "Could not enable aurora-tunnel.service at boot; run: sudo systemctl enable aurora-tunnel.service"

case "$WAIT_SECONDS" in
  ''|*[!0-9]*) WAIT_SECONDS=90 ;;
esac
[ "$WAIT_SECONDS" -ge 5 ] || WAIT_SECONDS=5

# Keep the key out of argv/process listings: curl reads it from a private file.
CURL_CFG="$(mktemp)"
cleanup() { rm -f "$CURL_CFG"; }
trap cleanup EXIT
chmod 0600 "$CURL_CFG"
python3 - "$CURL_CFG" "$KEY" <<'PY'
import sys
path, key = sys.argv[1:3]
with open(path, "w", encoding="utf-8") as handle:
    handle.write('header = "X-Aurora-Key: ' + key + '"\n')
PY

say "Waiting for the https link to reach the Pi through Cloudflare (up to ${WAIT_SECONDS}s)"
HEALTH_URL="$URL/api/chronicle/v1/health"
ATTEMPT=0
LAST_CODE="000"
LAST_NOTE=""
DEADLINE=$(( $(date +%s) + WAIT_SECONDS ))
while :; do
  ATTEMPT=$(( ATTEMPT + 1 ))
  BODY_FILE="$(mktemp)"
  LAST_CODE="$(curl -sS -m 15 -K "$CURL_CFG" -o "$BODY_FILE" -w '%{http_code}' "$HEALTH_URL" 2>/dev/null || echo 000)"
  if [ "$LAST_CODE" = "200" ] && grep -Eq '"status"[[:space:]]*:[[:space:]]*"ok"' "$BODY_FILE" && grep -Eq '"service"[[:space:]]*:[[:space:]]*"chronicle"' "$BODY_FILE"; then
    rm -f "$BODY_FILE"
    ok "The https link answered through Cloudflare (attempt $ATTEMPT)"
    cat <<EOF

====================================================================
 Aurora remote access is set up.

 Open this address away from home (mobile data):
   $URL

 Type the bridge key once on the sign-in page. That browser stays signed in.
 Chronicle needs the same address and bridge key (Settings -> Remote access).

 The home Wi-Fi address still works as before.
 The tunnel service starts by itself at boot (aurora-tunnel.service).
 The bridge key is saved on the Pi in $CONFIG (owner-only).
====================================================================
EOF
    exit 0
  fi
  case "$LAST_CODE" in
    401) LAST_NOTE="The Worker or Aurora refused the bridge key (HTTP 401). Check that the saved key matches the deployed Worker." ;;
    503) LAST_NOTE="The Worker answered, but the Pi tunnel is not registered yet (HTTP 503)." ;;
    404) LAST_NOTE="The https address answered HTTP 404. Check the bridge address." ;;
    000) LAST_NOTE="The https address could not be reached yet." ;;
    *) LAST_NOTE="The https address answered HTTP $LAST_CODE." ;;
  esac
  rm -f "$BODY_FILE"
  if [ "$(date +%s)" -ge "$DEADLINE" ]; then
    printf '\033[1;31mERROR:\033[0m %s\n' "The https link did not answer in ${WAIT_SECONDS}s ($LAST_NOTE)" >&2
    printf '    The service may still be starting. Check:\n' >&2
    printf '      sudo systemctl status aurora-tunnel --no-pager\n' >&2
    printf '      sudo journalctl -u aurora-tunnel -n 50 --no-pager\n' >&2
    printf '    Then run: sudo aurora-remote-setup\n' >&2
    exit 1
  fi
  sleep 2
done
