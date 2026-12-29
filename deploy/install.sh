#!/usr/bin/env bash
# Install Aurora alongside the existing Armbian/Debian installation.
#
# This script:
#   * creates a dedicated unprivileged service user;
#   * installs the Python application, static frontend and allowlisted helper;
#   * installs and enables systemd units;
#   * does NOT format, repartition, erase or modify any block device;
#   * does NOT change boot configuration, the kernel or the base OS.
#
# Usage: sudo deploy/install.sh
set -euo pipefail

APP_DIR=/opt/aurora
DATA_DIR=/var/lib/aurora
HELPER_DIR=/usr/lib/aurora
SERVICE_USER=aurora
SERVICE_GROUP=aurora
# Where approved drives appear. It is deliberately outside the data directory:
# /var/lib/aurora holds Aurora's own state, while this holds the owner's files.
# The path is the one docs/install.md documents, and both systemd units name
# it, so the API and the helper agree on what a legal mount point is.
MOUNT_ROOT=/mnt/aurora/drives
DEPLOY_DIR="${AURORA_DEPLOY_DIR:-$APP_DIR/deploy}"
LOCAL_BIN_DIR="${AURORA_LOCAL_BIN_DIR:-/usr/local/bin}"
LOCAL_SBIN_DIR="${AURORA_LOCAL_SBIN_DIR:-/usr/local/sbin}"
SUDOERS_FILE="${AURORA_SUDOERS_FILE:-/etc/sudoers.d/aurora-update}"
ROLLBACK_BIN="$LOCAL_SBIN_DIR/aurora-privileged-rollback"

say() { printf '\033[1;36m==>\033[0m %s\n' "$*"; }
fail() { printf '\033[1;31mERROR:\033[0m %s\n' "$*" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || fail "Run this installer as root (sudo deploy/install.sh)."
[ "$(uname -s)" = "Linux" ] || fail "Aurora's privileged helper requires Linux. The application itself also runs on Windows/macOS for development, but this installer is Linux-only."
command -v systemctl >/dev/null || fail "systemd is required."
command -v python3 >/dev/null || fail "python3 is missing. Install python3 and python3-venv from your distribution, then rerun."
# `import venv` succeeds on a stock Debian python3 that still lacks ensurepip,
# which is the piece that actually puts pip inside a new environment.
python3 -c 'import venv, ensurepip' 2>/dev/null || fail "python3-venv (and python3-pip) are missing, so a virtual environment cannot be created. On Debian/Ubuntu/Armbian: sudo apt-get install -y python3-venv python3-pip, then rerun."

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
[ -f "$REPO_ROOT/backend/aurora_api/app.py" ] || fail "Run this from the Aurora repository (deploy/install.sh)."
[ -f "$REPO_ROOT/frontend/dist/index.html" ] || fail "Frontend build missing. Run: cd frontend && npm install && npm run build"

if ! id "$SERVICE_USER" >/dev/null 2>&1; then
  say "Creating service user $SERVICE_USER"
  useradd --system --home "$DATA_DIR" --shell /usr/sbin/nologin "$SERVICE_USER"
fi

say "Creating directories"
install -d -m 0755 "$APP_DIR" "$APP_DIR/backend" "$APP_DIR/migrations" "$APP_DIR/frontend" "$APP_DIR/docs" "$HELPER_DIR" "$DEPLOY_DIR" "$LOCAL_BIN_DIR" "$LOCAL_SBIN_DIR"
install -d -m 0750 -o "$SERVICE_USER" -g "$SERVICE_GROUP" "$DATA_DIR" "$DATA_DIR/backups" "$DATA_DIR/library" "$DATA_DIR/wallpapers" "$DATA_DIR/logs"
# The API creates a mount point per drive as it mounts it, so the root has to
# exist and be writable by the service user before anything is plugged in.
install -d -m 0750 -o "$SERVICE_USER" -g "$SERVICE_GROUP" "$MOUNT_ROOT"

say "Installing application code"
cp -a "$REPO_ROOT/backend/." "$APP_DIR/backend/"
cp -a "$REPO_ROOT/migrations/." "$APP_DIR/migrations/"
# Replace the build rather than copy into it. `cp -a dist /opt/aurora/frontend/dist`
# with that directory already present (every re-install) creates dist/dist and
# leaves the previous index.html and its hashed assets untouched, so the
# installer reports success while the browser keeps the old interface.
rm -rf "$APP_DIR/frontend/dist"
cp -a "$REPO_ROOT/frontend/dist" "$APP_DIR/frontend/dist"
cp -a "$REPO_ROOT/docs/." "$APP_DIR/docs/"
cp -a "$REPO_ROOT/privileged-helper/." "$HELPER_DIR/"
chmod 0755 "$HELPER_DIR/aurora-helper"
if [ "$(cd "$REPO_ROOT/deploy" && pwd -P)" != "$(cd "$DEPLOY_DIR" 2>/dev/null && pwd -P || true)" ]; then
  find "$DEPLOY_DIR" -mindepth 1 -maxdepth 1 -exec rm -rf {} + 2>/dev/null || true
  cp -a "$REPO_ROOT/deploy/." "$DEPLOY_DIR/"
fi
find "$DEPLOY_DIR" -type f -name '*.sh' -exec chmod 0755 {} +
chown -R root:root "$DEPLOY_DIR"
chmod -R go-w "$DEPLOY_DIR"
install -m 0755 "$REPO_ROOT/deploy/aurora-update.sh" "$LOCAL_BIN_DIR/aurora-update"
install -m 0755 "$REPO_ROOT/deploy/aurora-privileged-rollback.sh" "$ROLLBACK_BIN"
install -m 0755 "$REPO_ROOT/deploy/aurora-remote.sh" "$LOCAL_SBIN_DIR/aurora-remote"
install -m 0755 "$REPO_ROOT/deploy/aurora-remote-setup.sh" "$LOCAL_SBIN_DIR/aurora-remote-setup"
install -m 0644 "$REPO_ROOT/README.md" "$APP_DIR/README.md"
install -m 0644 "$REPO_ROOT/backend/requirements.txt" "$APP_DIR/requirements.txt"
install -m 0644 "$REPO_ROOT/VERSION" "$APP_DIR/VERSION"

say "Preparing Python virtual environment"
VENV="$APP_DIR/venv"
# A directory holding bin/python is not proof of a working environment: an
# interrupted run can leave one behind without pip. Ask pip itself, via the
# environment's own interpreter, so a moved or half-built venv is rebuilt
# instead of being trusted.
venv_ready() { "$VENV/bin/python" -m pip --version >/dev/null 2>&1; }
if [ ! -x "$VENV/bin/python" ] || ! venv_ready; then
  if [ -e "$VENV" ]; then
    say "Rebuilding $VENV (no usable pip inside)"
    rm -rf "$VENV"
  fi
  python3 -m venv "$VENV" || fail "Could not create $VENV. Install python3-venv and python3-pip (Debian/Ubuntu/Armbian: sudo apt-get install -y python3-venv python3-pip) and rerun."
fi
venv_ready || fail "$VENV/bin/python cannot run pip; remove $VENV and rerun."
# Invoke pip through the interpreter: the pip script's shebang only works while
# the environment stays at the path it was created in.
"$VENV/bin/python" -m pip install --quiet --upgrade pip
"$VENV/bin/python" -m pip install --quiet -r "$APP_DIR/requirements.txt"

say "Checking the application imports"
# Same interpreter and path the unit uses, so a broken install is reported here
# with the real traceback instead of as "Aurora did not answer" later on.
if ! PYTHONPATH="$APP_DIR/backend" "$VENV/bin/python" -c 'import aurora_api.app'; then
  fail "The application under $APP_DIR/backend cannot be imported; the service would fail the same way."
fi

# A drop-in survives reinstallation and silently restores the sandboxing the
# helper unit avoids, so an update can look like it changed nothing. Report it
# here; deploy/update.sh refuses to install over one.
DROPIN_DIR=/etc/systemd/system/aurora-helper.service.d
if [ -d "$DROPIN_DIR" ]; then
  DROPIN_HITS="$(grep -rHsE '^[[:space:]]*(ProtectSystem|ProtectHome|PrivateTmp|ProtectKernelTunables|ProtectControlGroups)[[:space:]]*=' "$DROPIN_DIR" 2>/dev/null || true)"
  if [ -n "$DROPIN_HITS" ]; then
    printf '\033[1;33mWARNING:\033[0m a drop-in is sandboxing the helper, so its mounts would be invisible:\n' >&2
    printf '\033[1;33mWARNING:\033[0m %s\n' "$DROPIN_HITS" >&2
    printf '\033[1;33mWARNING:\033[0m remove %s, then rerun.\n' "$DROPIN_DIR" >&2
  fi
fi

say "Installing systemd units"
install -m 0644 "$REPO_ROOT/deploy/aurora-api.service" /etc/systemd/system/aurora-api.service
install -m 0644 "$REPO_ROOT/deploy/aurora-helper.service" /etc/systemd/system/aurora-helper.service

# Advertise the Chronicle endpoint over mDNS so the phone can find Aurora by
# name on the home network (needs no address typed in). Skipped when Avahi is
# not installed; everything else still works.
say "Advertising Aurora and Chronicle on the local network"
if [ -d /etc/avahi/services ] && [ -f "$REPO_ROOT/deploy/avahi/aurora-chronicle.service" ]; then
  install -m 0644 "$REPO_ROOT/deploy/avahi/aurora-chronicle.service" /etc/avahi/services/aurora-chronicle.service
  systemctl reload-or-restart avahi-daemon >/dev/null 2>&1 || true
fi
# Update Centre needs to restart aurora-api and aurora-helper, and to restore a
# root-owned backup when a new helper does not start. These narrow rules allow
# exactly those commands; nothing else is allowed.
SYSTEMCTL_BIN="$(readlink -f "$(command -v systemctl 2>/dev/null || true)" 2>/dev/null || command -v systemctl 2>/dev/null || true)"
if [ -n "$SYSTEMCTL_BIN" ] && [ -d "$(dirname "$SUDOERS_FILE")" ]; then
  TMP_RULE="$(mktemp)"
  {
    printf '# Aurora update rules. Written by deploy/install.sh; do not edit by hand.\n'
    printf '%s ALL=(root) NOPASSWD: %s --no-block restart aurora-api.service\n' "$SERVICE_USER" "$SYSTEMCTL_BIN"
    printf '%s ALL=(root) NOPASSWD: %s --no-block restart aurora-helper.service\n' "$SERVICE_USER" "$SYSTEMCTL_BIN"
    printf '%s ALL=(root) NOPASSWD: %s\n' "$SERVICE_USER" "$ROLLBACK_BIN"
    printf '%s ALL=(root) NOPASSWD: %s *\n' "$SERVICE_USER" "$ROLLBACK_BIN"
    # Remote Access page: the fixed root-owned script turns the tunnel on/off.
    # It takes no arguments and needs no Cloudflare API token.
    printf '%s ALL=(root) NOPASSWD: %s/aurora-remote\n' "$SERVICE_USER" "$LOCAL_SBIN_DIR"
    # Terminal page: the fixed root-owned remote access setup command. It takes
    # no arguments and reads the saved bridge address and key.
    printf '%s ALL=(root) NOPASSWD: %s/aurora-remote-setup\n' "$SERVICE_USER" "$LOCAL_SBIN_DIR"
    # The web terminal runs as aurora. Allow only the root-owned aurora-update
    # script (and its read-only modes) so sudo aurora-update works from there.
    printf '%s ALL=(root) NOPASSWD: %s/aurora-update\n' "$SERVICE_USER" "$LOCAL_BIN_DIR"
    printf '%s ALL=(root) NOPASSWD: %s/aurora-update --allow-downgrade\n' "$SERVICE_USER" "$LOCAL_BIN_DIR"
    printf '%s ALL=(root) NOPASSWD: %s/aurora-update --check\n' "$SERVICE_USER" "$LOCAL_BIN_DIR"
    printf '%s ALL=(root) NOPASSWD: %s/aurora-update --dry-run\n' "$SERVICE_USER" "$LOCAL_BIN_DIR"
  } > "$TMP_RULE"
  if command -v visudo >/dev/null 2>&1 && ! visudo -cf "$TMP_RULE" >/dev/null 2>&1; then
    rm -f "$TMP_RULE"
    printf '\033[1;33mWARNING:\033[0m visudo rejected the update rules; Update Centre cannot restart Aurora.\n' >&2
  else
    install -o root -g root -m 0440 "$TMP_RULE" "$SUDOERS_FILE"
    rm -f "$TMP_RULE"
  fi
fi
systemctl daemon-reload

say "Checking helper policy (dry run, no system changes)"
AURORA_DATA_DIR="$DATA_DIR" AURORA_MOUNT_ROOT="$MOUNT_ROOT" "$HELPER_DIR/aurora-helper" self-test || fail "Helper self-test failed. Nothing was started."

# An earlier build mounted under $DATA_DIR/mnt. A drive still mounted there is
# invisible to this install (its root moved), so name it instead of leaving a
# drive that "is mounted and cannot be unmounted".
LEGACY_ROOT="$DATA_DIR/mnt"
if [ -d "$LEGACY_ROOT" ] && findmnt -rno TARGET | grep -q "^$LEGACY_ROOT/"; then
  printf '\033[1;33mWARNING:\033[0m drives are still mounted at the old root:\n' >&2
  findmnt -rno TARGET | grep "^$LEGACY_ROOT/" | sed 's/^/    /' >&2
  printf '\033[1;33mWARNING:\033[0m they are now outside Aurora\047s mount root. Unmount them once,\n' >&2
  printf '\033[1;33mWARNING:\033[0m then mount them again from Storage:\n' >&2
  printf '\033[1;33mWARNING:\033[0m   sudo umount %s/*\n' "$LEGACY_ROOT" >&2
fi

say "Setting ownership"
chown -R "$SERVICE_USER:$SERVICE_GROUP" "$DATA_DIR"
# backend, migrations and the frontend build belong to the service user so a
# confirmed wireless update can swap them. The privileged helper stays root-owned.
chown -R "$SERVICE_USER:$SERVICE_GROUP" "$APP_DIR/backend" "$APP_DIR/migrations" "$APP_DIR/frontend"
chown "$SERVICE_USER:$SERVICE_GROUP" "$APP_DIR/VERSION" 2>/dev/null || true
chmod 0644 "$APP_DIR/VERSION" 2>/dev/null || true
chown -R root:root "$HELPER_DIR" "$DEPLOY_DIR"
chmod -R go-w "$APP_DIR/backend" "$APP_DIR/migrations" "$APP_DIR/frontend" "$HELPER_DIR" "$DEPLOY_DIR"

say "Enabling services"
# Restart rather than only enable: an update replaces the helper code and the
# unit files, and a service that is already running keeps the old binary (and,
# for the helper, its old mount namespace) until it is restarted.
systemctl enable aurora-helper.service
systemctl restart aurora-helper.service
systemctl enable aurora-api.service
systemctl restart aurora-api.service

say "Waiting for the API to answer"
for _ in $(seq 1 30); do
  if curl -fsS --max-time 2 http://127.0.0.1:8788/api/health >/dev/null 2>&1; then
    break
  fi
  sleep 1
done

if curl -fsS --max-time 2 http://127.0.0.1:8788/api/health >/dev/null 2>&1; then
  say "Aurora is running: http://127.0.0.1:8788/ (LAN: http://<device-ip>:8788/)"
  printf '    interface        %s\n' \
    "$(grep -o 'assets/index-[A-Za-z0-9_-]*\.js' "$APP_DIR/frontend/dist/index.html" 2>/dev/null | head -n 1 || true)"
else
  systemctl --no-pager --lines=30 status aurora-api.service || true
  # Show why it stopped rather than only that it did.
  journalctl -u aurora-api.service --no-pager --lines=40 || true
  fail "Aurora did not answer. Inspect: journalctl -u aurora-api.service -n 80"
fi

cat <<'EOF'

Next steps
----------
1. Open http://<device-ip>:8788/ from a browser on the same network.
   There is no login and no setup code.

2. Open Storage, review detected devices, and approve only what you trust.
   New devices are never mounted automatically, and Aurora never formats them.

Notes
-----
* Every device that can reach port 8788 has administrator access. Keep Aurora
  on a trusted network; see docs/security.md.
* HTTP on the LAN is unencrypted. Use HTTPS before exposing Aurora beyond a
  trusted network; see docs/install.md.
* The helper runs with narrowly scoped capabilities and an operation allowlist.
  It is not a remote shell.
* Uninstall: systemctl disable --now aurora-api aurora-helper
  then remove /opt/aurora and /usr/lib/aurora. Keep /var/lib/aurora if you want
  to recover data. See docs/recovery.md.
EOF
