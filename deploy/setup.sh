#!/usr/bin/env bash
# One-command Aurora setup for the Orange Pi (and any Debian/Armbian system).
#
#   sudo bash deploy/setup.sh
#
# Installs the OS packages, sets the LAN name (homecloud.local), builds the
# frontend if it is missing, installs and starts the services, and waits until
# Aurora answers. Safe to re-run: it upgrades the code in place and leaves
# /var/lib/aurora (your files, backups and preferences) untouched.
#
#   AURORA_HOSTNAME=mybox   choose the .local name (default: homecloud;
#                           later plain runs reuse the name you picked)
#   AURORA_NO_HOSTNAME=1    keep the existing host name
#   AURORA_NO_AVAHI=1       skip installing avahi-daemon
set -euo pipefail

APP_DIR=/opt/aurora
DATA_DIR=/var/lib/aurora
PORT=8788
# Remembers the name chosen on the first run so a plain re-run keeps it.
NAME_FILE=${AURORA_NAME_FILE:-/etc/aurora/hostname}

for arg in "$@"; do
  case "$arg" in
    -h|--help)
      awk 'NR > 1 && /^#/ { sub(/^# ?/, ""); print; next } NR > 1 { exit }' "${BASH_SOURCE[0]}"
      exit 0
      ;;
    *) printf 'Unknown option: %s (try --help)\n' "$arg" >&2; exit 2 ;;
  esac
done

say() { printf '\033[1;36m==>\033[0m %s\n' "$*"; }
fail() { printf '\033[1;31mERROR:\033[0m %s\n' "$*" >&2; exit 1; }

[ "$(uname -s)" = "Linux" ] || fail "This script installs the Linux service; it cannot run on Windows or macOS."
[ "$(id -u)" -eq 0 ] || fail "Run this with sudo: sudo bash deploy/setup.sh"

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"
[ -f "$REPO_ROOT/backend/aurora_api/app.py" ] || fail "Run this from inside the Aurora folder (deploy/setup.sh)."

command -v apt-get >/dev/null || fail "This script expects apt-get (Debian, Ubuntu, Armbian or Raspberry Pi OS)."

say "Checking system packages"
missing=0
command -v curl >/dev/null || missing=1
command -v python3 >/dev/null || missing=1
# ensurepip ships in python3-venv and is what installs pip into a new venv;
# `import venv` alone passes on images that lack it.
python3 -c 'import venv, ensurepip' 2>/dev/null || missing=1
if [ "$missing" -eq 1 ]; then
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -qq
  apt-get install -y -qq python3 python3-venv python3-pip util-linux curl ca-certificates
else
  echo "    python3, venv, pip, curl and util-linux are already installed."
fi
command -v python3 >/dev/null || fail "python3 is still missing after installation."
python3 -c 'import venv, ensurepip' 2>/dev/null || fail "python3-venv is still missing after installation; run: apt-get install -y python3-venv python3-pip"

# A predictable name beats an IP address: `homecloud.local` works on Windows,
# macOS, Linux and phones without editing a hosts file on each one.
# Order: AURORA_HOSTNAME, then the name saved by an earlier run, then homecloud.
NAME="${AURORA_HOSTNAME:-}"
if [ -z "$NAME" ] && [ -f "$NAME_FILE" ]; then
  NAME="$(head -n 1 "$NAME_FILE" 2>/dev/null || true)"
fi
NAME="$(printf '%s' "${NAME:-homecloud}" | tr '[:upper:]' '[:lower:]')"
case "$NAME" in
  localhost|*[!a-z0-9-]*|-*|*-|'') fail "Host name '$NAME' is not a valid DNS label (letters, digits and dashes)." ;;
esac
[ "${#NAME}" -le 63 ] || fail "Host name '$NAME' is longer than 63 characters."

mkdir -p "$(dirname "$NAME_FILE")"
if [ "${AURORA_NO_HOSTNAME:-0}" = "1" ] || ! command -v hostnamectl >/dev/null 2>&1; then
  # Keep the printed name honest when the host name is left alone.
  NAME="$(hostname -s 2>/dev/null || echo "$NAME")"
elif [ "$(hostname -s 2>/dev/null || true)" != "$NAME" ]; then
  say "Setting the network name to $NAME.local"
  if hostnamectl set-hostname "$NAME"; then
    # Keep sudo and other tools from complaining about an unresolvable name.
    if grep -qE '^127\.0\.1\.1[[:space:]]' /etc/hosts 2>/dev/null; then
      sed -i "s/^127\.0\.1\.1[[:space:]].*/127.0.1.1\t$NAME/" /etc/hosts
    else
      printf '127.0.1.1\t%s\n' "$NAME" >> /etc/hosts
    fi
  else
    echo "    Could not rename this machine; it keeps its current name."
    NAME="$(hostname -s 2>/dev/null || echo "$NAME")"
  fi
else
  echo "    Network name is already $NAME.local."
fi
printf '%s\n' "$NAME" > "$NAME_FILE"

MDNS_LABEL="   (mDNS; works on most home devices)"
if [ "${AURORA_NO_AVAHI:-0}" != "1" ]; then
  say "Installing mDNS so $NAME.local resolves on the LAN"
  DEBIAN_FRONTEND=noninteractive apt-get install -y -qq avahi-daemon \
    || { echo "    avahi-daemon was not installed; use the IP address instead."; MDNS_LABEL="   (mDNS unavailable; use the IP address)"; }
  systemctl enable --now avahi-daemon >/dev/null 2>&1 || true
else
  MDNS_LABEL="   (mDNS skipped; use the IP address)"
fi

if [ ! -f "$REPO_ROOT/frontend/dist/index.html" ]; then
  say "Frontend build is missing; building it now"
  command -v npm >/dev/null || {
    export DEBIAN_FRONTEND=noninteractive
    apt-get install -y -qq nodejs npm
  }
  ( cd "$REPO_ROOT/frontend" && { npm ci --no-audit --no-fund || npm install --no-audit --no-fund; } && npm run build )
else
  echo "    Using the prebuilt frontend in frontend/dist."
fi

say "Installing Aurora into $APP_DIR"
bash "$REPO_ROOT/deploy/install.sh"

# Older builds used a systemd drop-in to switch a login screen off. The flag no
# longer exists, so remove it to avoid leaving a stale override behind.
if [ -f /etc/systemd/system/aurora-api.service.d/10-no-login.conf ]; then
  say "Removing the old no-login override"
  rm -f /etc/systemd/system/aurora-api.service.d/10-no-login.conf
  rmdir /etc/systemd/system/aurora-api.service.d 2>/dev/null || true
  systemctl daemon-reload
fi

say "Waiting for Aurora to answer on port $PORT"
for _ in $(seq 1 40); do
  if curl -fsS --max-time 2 "http://127.0.0.1:$PORT/api/health" >/dev/null 2>&1; then
    break
  fi
  sleep 1
done

if ! curl -fsS --max-time 3 "http://127.0.0.1:$PORT/api/health" >/dev/null 2>&1; then
  systemctl --no-pager --lines=30 status aurora-api.service || true
  # Show why it stopped rather than only that it did.
  journalctl -u aurora-api.service --no-pager --lines=40 || true
  fail "Aurora did not start. Inspect: journalctl -u aurora-api.service -n 80"
fi

LAN_IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
[ -n "$LAN_IP" ] || LAN_IP="<device-ip>"

# deploy/https.sh moves nginx to 443 and the API to loopback; report that URL.
SCHEME=http
PORT_LABEL=":$PORT"
HTTPS_HINT="  Prefer HTTPS? Run: sudo bash deploy/https.sh"
if [ -f /etc/systemd/system/aurora-api.service.d/20-https.conf ]; then
  SCHEME=https
  PORT_LABEL=""
  HTTPS_HINT=""
fi

cat <<EOF

Aurora is running.

  Open:   $SCHEME://$LAN_IP$PORT_LABEL/
          $SCHEME://$NAME.local$PORT_LABEL/$MDNS_LABEL

There is no login and no setup code: every device that can reach
$SCHEME://$LAN_IP$PORT_LABEL/ has full administrator access. Keep Aurora on a
trusted home network and do not forward the port to the internet.

  Data:   $DATA_DIR
  Logs:   sudo journalctl -u aurora-api.service -f

Service
  sudo systemctl status aurora-api aurora-helper
  sudo systemctl restart aurora-api

Next
  Open Storage, review the detected drives, and approve only the one you trust.
  Nothing is mounted, formatted or repartitioned automatically.
$HTTPS_HINT
EOF
