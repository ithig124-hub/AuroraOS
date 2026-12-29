#!/usr/bin/env bash
# Apply an update from a copy of the Aurora folder that is already on device
# (a USB stick, scp, sftp, or an unzipped release ZIP). Git is not required.
#
#   bash deploy/update.sh --check   report what differs, change nothing, no root
#   sudo bash deploy/update.sh      install, restart both services, verify
#
# Copying the folder to the Pi does not change anything by itself: the running
# services read /opt/aurora and /usr/lib/aurora, and only the installer (or
# this script) writes there. That is the usual reason an update "does
# nothing" — the new files sit in a home directory while the old code keeps
# serving. This script makes the copy-then-install step one command, and ends
# by proving which version is now answering on the status endpoint instead of
# assuming it.
#
# Every step prints what it is about to do in plain words. Running it twice is
# safe. If a single step fails, the script stops with a plain reason and the
# one command to fix it.
set -euo pipefail

APP_DIR="${AURORA_APP_DIR:-/opt/aurora}"
DATA_DIR="${AURORA_DATA_DIR:-/var/lib/aurora}"
HELPER_DIR="${AURORA_HELPER_DIR:-/usr/lib/aurora}"
UNIT_DIR="${AURORA_UNIT_DIR:-/etc/systemd/system}"
DROPIN_DIR="$UNIT_DIR/aurora-helper.service.d"
API_DROPIN_DIR="$UNIT_DIR/aurora-api.service.d"
# deploy/https.sh puts the API on loopback and nginx on 443. That drop-in is
# legitimate (it is not about mount namespaces), and an update has to keep
# working behind it: the health check below still uses 127.0.0.1, and the
# address printed at the end must not be the plain-HTTP one.
HTTPS_DROPIN="$UNIT_DIR/aurora-api.service.d/20-https.conf"
PORT="${AURORA_PORT:-8788}"
APP_USER="${AURORA_SERVICE_USER:-aurora}"
APP_GROUP="${AURORA_SERVICE_GROUP:-$APP_USER}"
DEPLOY_DIR="${AURORA_DEPLOY_DIR:-$APP_DIR/deploy}"
LOCAL_BIN_DIR="${AURORA_LOCAL_BIN_DIR:-/usr/local/bin}"
LOCAL_SBIN_DIR="${AURORA_LOCAL_SBIN_DIR:-/usr/local/sbin}"
SUDOERS_FILE="${AURORA_SUDOERS_FILE:-/etc/sudoers.d/aurora-update}"
ROLLBACK_BIN="$LOCAL_SBIN_DIR/aurora-privileged-rollback"

CHECK_ONLY=0
ALLOW_DOWNGRADE=0
for arg in "$@"; do
  case "$arg" in
    --check) CHECK_ONLY=1 ;;
    --allow-downgrade) ALLOW_DOWNGRADE=1 ;;
    -h|--help) sed -n '2,18p' "$0"; exit 0 ;;
    *) printf 'Unknown argument: %s\n' "$arg" >&2; exit 2 ;;
  esac
done

say() { printf '\033[1;36m==>\033[0m %s\n' "$*"; }
ok() { printf '    \033[1;32mOK:\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33mWARNING:\033[0m %s\n' "$*"; }
fail() {
  printf '\033[1;31mERROR:\033[0m %s\n' "$*" >&2
  printf '    If you send this to Buffy, also send the output of:\n' >&2
  printf '      sudo journalctl -u aurora-api -n 60 --no-pager\n' >&2
  exit 1
}

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
[ -f "$REPO_ROOT/backend/aurora_api/app.py" ] || fail "Run this from the Aurora folder (bash deploy/update.sh)."
[ -d "$REPO_ROOT/frontend/dist" ] || fail "frontend/dist is missing in this folder, so there is nothing to serve. Unzip the release ZIP again."
[ -f "$REPO_ROOT/VERSION" ] || fail "This folder has no VERSION file. It is not a complete Aurora release. Unzip the release ZIP again."

SOURCE_VERSION="$(tr -d '[:space:]' < "$REPO_ROOT/VERSION")"
INSTALLED_VERSION=""
[ -f "$APP_DIR/VERSION" ] && INSTALLED_VERSION="$(tr -d '[:space:]' < "$APP_DIR/VERSION" 2>/dev/null || true)"

version_newer() {
  # True when $1 is a strictly newer version than $2 (for example 1.0.2 > 1.0.1).
  [ "$1" != "$2" ] || return 1
  [ "$(printf '%s\n%s\n' "$1" "$2" | sort -V 2>/dev/null | tail -n 1)" = "$1" ]
}

if [ "$CHECK_ONLY" -eq 0 ]; then
  [ "$(uname -s)" = "Linux" ] || fail "Installing requires Linux. Use --check to inspect this folder without installing."
  [ "$(id -u)" -eq 0 ] || fail "Run as root: sudo bash deploy/update.sh"
  command -v systemctl >/dev/null || fail "systemd is required on the Pi; this script cannot install without it."
fi

say "Step 1/10: What this folder is"
printf '    this folder      Aurora %s\n' "$SOURCE_VERSION"
printf '    installed now    %s\n' "${INSTALLED_VERSION:-nothing installed yet}"
if [ -n "$INSTALLED_VERSION" ] && [ "$SOURCE_VERSION" != "$INSTALLED_VERSION" ] && ! version_newer "$SOURCE_VERSION" "$INSTALLED_VERSION"; then
  if [ "$ALLOW_DOWNGRADE" -eq 1 ]; then
    warn "This folder is older than the installed version; continuing because --allow-downgrade was given."
  else
    fail "This folder is Aurora $SOURCE_VERSION, which is OLDER than the installed version $INSTALLED_VERSION. You are probably running the old Aurora folder by mistake. Use the new folder you unzipped (for example: cd ~/aurora-$SOURCE_VERSION). Nothing was changed."
  fi
fi

# The service user must exist before anything is copied or chowned.
if [ "$CHECK_ONLY" -eq 0 ] && ! id "$APP_USER" >/dev/null 2>&1; then
  fail "The Aurora service user '$APP_USER' does not exist yet. Run the full installer once: sudo bash deploy/install.sh"
fi

# --- the interface is the thing people notice first -------------------------
# install.sh ships frontend/dist verbatim; it never runs npm. A build older
# than the sources therefore installs cleanly and changes nothing on screen,
# which looks exactly like a failed update. Catch it before it is installed.
# In a release ZIP (no node_modules) the sources are only documentation, so
# there this is a note, not a blocker.
stale_build() {
  local index="$REPO_ROOT/frontend/dist/index.html"
  [ -d "$REPO_ROOT/frontend/src" ] || return 0
  find "$REPO_ROOT/frontend/src" "$REPO_ROOT/frontend/public" \
    -type f -newer "$index" -print 2>/dev/null | head -n 5
}

STALE="$(stale_build | sed "s|^$REPO_ROOT/||" || true)"
if [ -n "$STALE" ]; then
  warn "frontend/dist is older than these source files:"
  printf '    %s\n' $STALE
  if [ -d "$REPO_ROOT/frontend/node_modules" ] && [ "$CHECK_ONLY" -eq 0 ]; then
    fail "Refusing to install a stale frontend build. Rebuild first: cd frontend && npm ci && npm run build"
  fi
  warn "This is normal in a release ZIP; the interface files in dist/ are what get installed."
fi

# --- a drop-in can put the sandboxing back ----------------------------------
# The shipped unit deliberately omits the namespace-creating options, but a
# drop-in in *.service.d overrides nothing and adds to it, so one line there
# silently restores "mounted but unreachable". The unit file then still looks
# correct, which is why this is checked separately.
FORBIDDEN='ProtectSystem|ProtectHome|PrivateTmp|ProtectKernelTunables|ProtectKernelModules|ProtectControlGroups|PrivateMounts|MountFlags|ReadWritePaths|ReadOnlyPaths|InaccessiblePaths|BindPaths|BindReadOnlyPaths|TemporaryFileSystem|PrivateDevices'
dropin_hits() {
  local dir
  for dir in "$DROPIN_DIR" "$API_DROPIN_DIR"; do
    [ -d "$dir" ] || continue
    grep -rHsE "^[[:space:]]*($FORBIDDEN)[[:space:]]*=" "$dir" 2>/dev/null || true
  done
}

HITS="$(dropin_hits || true)"
if [ -n "$HITS" ]; then
  warn "A systemd drop-in is re-enabling mount-namespace sandboxing for the helper or the API:"
  printf '    %s\n' "$HITS"
  warn "Those options give the service a private mount namespace, so a drive the helper mounts"
  warn "is invisible to the API and the Vault while the kernel keeps it mounted. Delete the"
  warn "offending line or drop-in (for the helper: sudo rm -rf $DROPIN_DIR), then:"
  warn "  sudo systemctl daemon-reload"
  [ "$CHECK_ONLY" -eq 0 ] && fail "Refusing to install over a sandboxed helper or API: the mount would never be visible. Remove the drop-in option and run this again."
fi

# --- what the install is actually made of -----------------------------------
changed_files() {
  local src="$1" dst="$2"
  [ -d "$src" ] || return 0
  diff -rq "$src" "$dst" 2>/dev/null \
    | sed -n -e 's/^Files \(.*\) and .* differ$/\1/p' -e 's/^Only in \(.*\): \(.*\)$/\1\/\2/p' \
    | grep -vE '(__pycache__|\.pyc$)' \
    | sed "s|^$REPO_ROOT/||"
  return 0
}

report_tree() {
  local label="$1" src="$2" dst="$3"
  local list count
  if [ ! -d "$dst" ]; then
    count="$(find "$src" -type f ! -name '*.pyc' 2>/dev/null | grep -c . || true)"
    printf '  %-14s not installed at %s (%s files)\n' "$label" "$dst" "$count"
    return 0
  fi
  list="$(changed_files "$src" "$dst" || true)"
  count="$(printf '%s\n' "$list" | grep -c . || true)"
  if [ "$count" -eq 0 ]; then
    printf '  %-14s up to date\n' "$label"
    return 0
  fi
  printf '  %-14s %s file(s) differ\n' "$label" "$count"
  printf '%s\n' "$list" | head -n 8 | sed 's/^/      /'
  if [ "$count" -gt 8 ]; then
    printf '      ... and %s more\n' "$((count - 8))"
  fi
  return 0
}

say "Step 2/10: Comparing this folder with $APP_DIR"
report_tree "backend" "$REPO_ROOT/backend" "$APP_DIR/backend"
report_tree "migrations" "$REPO_ROOT/migrations" "$APP_DIR/migrations"
report_tree "frontend" "$REPO_ROOT/frontend/dist" "$APP_DIR/frontend/dist"
report_tree "helper" "$REPO_ROOT/privileged-helper" "$HELPER_DIR"
report_tree "deploy scripts" "$REPO_ROOT/deploy" "$DEPLOY_DIR"
report_tree "docs" "$REPO_ROOT/docs" "$APP_DIR/docs"

# --- is the running process older than the code on disk? --------------------
service_started_epoch() {
  local unit="$1" stamp
  command -v systemctl >/dev/null 2>&1 || return 1
  stamp="$(systemctl show -p ActiveEnterTimestamp --value "$unit" 2>/dev/null || true)"
  [ -n "$stamp" ] || return 1
  date -d "$stamp" +%s 2>/dev/null || return 1
}

newest_mtime() {
  find "$1" -type f ! -name '*.pyc' -printf '%T@\n' 2>/dev/null | sort -n | tail -n 1 | cut -d. -f1
}

say "Step 3/10: Checking whether the running services are older than the installed code"
if ! command -v systemctl >/dev/null 2>&1; then
  printf '    systemctl is unavailable here, so service state was not checked.\n'
else
  for pair in "aurora-helper.service:$HELPER_DIR" "aurora-api.service:$APP_DIR/backend"; do
    unit="${pair%%:*}"
    tree="${pair#*:}"
    state="$(systemctl is-active "$unit" 2>/dev/null || true)"
    started="$(service_started_epoch "$unit" || echo 0)"
    newest="$(newest_mtime "$tree" || echo 0)"
    if [ ! -d "$tree" ]; then
      printf '  %-22s %s, and %s is not installed yet\n' "$unit" "${state:-unknown}" "$tree"
    elif [ "${started:-0}" -eq 0 ]; then
      printf '  %-22s %s, start time unknown\n' "$unit" "${state:-unknown}"
    elif [ "$newest" -gt "$started" ]; then
      printf '  %-22s %s, but started BEFORE the newest file in %s -- needs a restart\n' \
        "$unit" "${state}" "$tree"
    else
      printf '  %-22s %s, started after the newest file in %s\n' "$unit" "${state}" "$tree"
    fi
  done
fi

if [ "$CHECK_ONLY" -eq 1 ]; then
  if [ -f "$SUDOERS_FILE" ]; then
    printf '  %-22s installed (%s)\n' "restart rule" "$SUDOERS_FILE"
  else
    printf '  %-22s missing -- wireless updates cannot restart Aurora until you run: sudo bash deploy/update.sh\n' "restart rule"
  fi
  command -v sudo >/dev/null 2>&1 && printf '  %-22s present\n' "sudo" || printf '  %-22s MISSING\n' "sudo"
  say "Check only: nothing was written. Apply with: sudo bash deploy/update.sh"
  exit 0
fi

# --- install ---------------------------------------------------------------
# Dependencies and the import are checked against the folder being installed,
# before it replaces anything. A broken update must not overwrite the code
# that is currently working, so the order is inverted: install packages,
# import the new tree, and only then copy.
VENV="$APP_DIR/venv"
if [ -x "$VENV/bin/python" ]; then
  if ! "$VENV/bin/python" -m pip --version >/dev/null 2>&1; then
    fail "$VENV has no working pip. Run the full installer once: sudo bash deploy/install.sh"
  fi
  if [ -f "$APP_DIR/requirements.txt" ] && cmp -s "$REPO_ROOT/backend/requirements.txt" "$APP_DIR/requirements.txt"; then
    say "Step 4/10: Python packages are unchanged, so pip is skipped (no internet needed for this step)"
  else
    say "Step 4/10: Updating Python packages (needs internet; this can take a minute)"
    "$VENV/bin/python" -m pip install --quiet --disable-pip-version-check -r "$REPO_ROOT/backend/requirements.txt" \
      || fail "pip could not install the new dependencies (check the Pi's internet connection). Nothing was replaced or restarted."
  fi
  say "Step 5/10: Checking that the new code imports before touching the running install"
  if ! PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$REPO_ROOT/backend" \
      "$VENV/bin/python" -c 'import aurora_api.app'; then
    fail "The new backend cannot be imported with the installed dependencies. Nothing was replaced or restarted. Send the Python error above to Buffy."
  fi
  ok "the new backend imports"
else
  warn "Step 4/10: $VENV/bin/python is missing, so dependencies and imports were not checked. Run the full installer once: sudo bash deploy/install.sh"
fi

say "Step 6/10: Installing the new application files into $APP_DIR"
install -d -m 0755 "$APP_DIR" "$APP_DIR/backend" "$APP_DIR/migrations" "$APP_DIR/frontend" "$APP_DIR/docs" "$HELPER_DIR" "$DEPLOY_DIR" "$LOCAL_BIN_DIR" "$LOCAL_SBIN_DIR"
# Copy the contents into the existing folders. The folders themselves stay in
# place, which is also how the wireless updater works: /opt/aurora is root-owned
# and the service user only needs write access inside the managed folders.
cp -a "$REPO_ROOT/backend/." "$APP_DIR/backend/"
cp -a "$REPO_ROOT/migrations/." "$APP_DIR/migrations/"
rm -rf "$APP_DIR/frontend/dist"
cp -a "$REPO_ROOT/frontend/dist" "$APP_DIR/frontend/dist"
cp -a "$REPO_ROOT/docs/." "$APP_DIR/docs/"
cp -a "$REPO_ROOT/privileged-helper/." "$HELPER_DIR/"
chmod 0755 "$HELPER_DIR/aurora-helper"
# Keep the deploy scripts root-owned: the updater only runs them as root, and
# the aurora service user must never be able to change them. They still live
# under $APP_DIR so a terminal update can be run without a copy of the repo.
if [ "$(cd "$REPO_ROOT/deploy" && pwd -P)" != "$(cd "$DEPLOY_DIR" 2>/dev/null && pwd -P || true)" ]; then
  find "$DEPLOY_DIR" -mindepth 1 -maxdepth 1 -exec rm -rf {} + 2>/dev/null || true
  cp -a "$REPO_ROOT/deploy/." "$DEPLOY_DIR/"
fi
find "$DEPLOY_DIR" -type f -name '*.sh' -exec chmod 0755 {} +
chown -R root:root "$DEPLOY_DIR"
chmod -R go-w "$DEPLOY_DIR"
# The terminal one-shot updater and the root-only rollback command. The
# rollback command only reads the root-owned backups made by aurora-helper.
install -m 0755 "$REPO_ROOT/deploy/aurora-update.sh" "$LOCAL_BIN_DIR/aurora-update"
install -m 0755 "$REPO_ROOT/deploy/aurora-privileged-rollback.sh" "$ROLLBACK_BIN"
install -m 0755 "$REPO_ROOT/deploy/aurora-remote.sh" "$LOCAL_SBIN_DIR/aurora-remote"
install -m 0755 "$REPO_ROOT/deploy/aurora-remote-setup.sh" "$LOCAL_SBIN_DIR/aurora-remote-setup"
install -m 0644 "$REPO_ROOT/README.md" "$APP_DIR/README.md"
install -m 0644 "$REPO_ROOT/backend/requirements.txt" "$APP_DIR/requirements.txt"
install -m 0644 "$REPO_ROOT/VERSION" "$APP_DIR/VERSION"
# Old bytecode belongs to the old version; Python would ignore it, but removing
# it avoids confusion when reading tracebacks.
find "$APP_DIR/backend" -type d -name __pycache__ -prune -exec rm -rf {} + 2>/dev/null || true
ok "files copied"

say "Step 7/10: Installing the systemd units and the narrow restart rule"
install -m 0644 "$REPO_ROOT/deploy/aurora-api.service" "$UNIT_DIR/aurora-api.service"
install -m 0644 "$REPO_ROOT/deploy/aurora-helper.service" "$UNIT_DIR/aurora-helper.service"
if [ -d /etc/avahi/services ] && [ -f "$REPO_ROOT/deploy/avahi/aurora-chronicle.service" ]; then
  install -m 0644 "$REPO_ROOT/deploy/avahi/aurora-chronicle.service" /etc/avahi/services/aurora-chronicle.service
  systemctl reload-or-restart avahi-daemon >/dev/null 2>&1 || true
fi

# Update Centre needs to restart aurora-api and aurora-helper, and to restore a
# root-owned backup if a new helper does not start. These narrow rules allow
# exactly those commands; nothing else is allowed. The rule file is checked
# with visudo and installed root-owned 0440, because sudo silently ignores a
# file with any other owner or mode.
SYSTEMCTL_BIN="$(readlink -f "$(command -v systemctl 2>/dev/null || true)" 2>/dev/null || command -v systemctl 2>/dev/null || true)"
if [ -n "$SYSTEMCTL_BIN" ] && [ -d "$(dirname "$SUDOERS_FILE")" ]; then
  TMP_RULE="$(mktemp)"
  {
    printf '# Aurora update rules. Written by deploy/update.sh; do not edit by hand.\n'
    printf '%s ALL=(root) NOPASSWD: %s --no-block restart aurora-api.service\n' "$APP_USER" "$SYSTEMCTL_BIN"
    printf '%s ALL=(root) NOPASSWD: %s --no-block restart aurora-helper.service\n' "$APP_USER" "$SYSTEMCTL_BIN"
    printf '%s ALL=(root) NOPASSWD: %s\n' "$APP_USER" "$ROLLBACK_BIN"
    printf '%s ALL=(root) NOPASSWD: %s *\n' "$APP_USER" "$ROLLBACK_BIN"
    # Remote Access page: the fixed root-owned script turns the tunnel on/off.
    # It takes no arguments and needs no Cloudflare API token.
    printf '%s ALL=(root) NOPASSWD: %s/aurora-remote\n' "$APP_USER" "$LOCAL_SBIN_DIR"
    # Terminal page: the fixed root-owned remote access setup command. It takes
    # no arguments and reads the saved bridge address and key.
    printf '%s ALL=(root) NOPASSWD: %s/aurora-remote-setup\n' "$APP_USER" "$LOCAL_SBIN_DIR"
    # The web terminal runs as aurora. Allow only the root-owned aurora-update
    # script (and its read-only modes) so sudo aurora-update works from there.
    printf '%s ALL=(root) NOPASSWD: %s/aurora-update\n' "$APP_USER" "$LOCAL_BIN_DIR"
    printf '%s ALL=(root) NOPASSWD: %s/aurora-update --allow-downgrade\n' "$APP_USER" "$LOCAL_BIN_DIR"
    printf '%s ALL=(root) NOPASSWD: %s/aurora-update --check\n' "$APP_USER" "$LOCAL_BIN_DIR"
    printf '%s ALL=(root) NOPASSWD: %s/aurora-update --dry-run\n' "$APP_USER" "$LOCAL_BIN_DIR"
  } > "$TMP_RULE"
  if command -v visudo >/dev/null 2>&1 && ! visudo -cf "$TMP_RULE" >/dev/null 2>&1; then
    rm -f "$TMP_RULE"
    warn "visudo rejected the update rules. Update Centre will not be able to restart Aurora or the helper."
    warn "Fix manually as root: edit $SUDOERS_FILE and add the restart rules for aurora-api.service and aurora-helper.service."
  else
    install -o root -g root -m 0440 "$TMP_RULE" "$SUDOERS_FILE"
    rm -f "$TMP_RULE"
    if grep -Eq '^[#@]includedir[[:space:]]+/etc/sudoers\.d' /etc/sudoers 2>/dev/null; then
      ok "update rules written to $SUDOERS_FILE"
    else
      warn "/etc/sudoers does not include /etc/sudoers.d, so the update rules are ignored."
      warn "As root add this line with: visudo   ->   @includedir /etc/sudoers.d"
    fi
  fi
else
  warn "sudoers.d is missing, so Update Centre cannot restart Aurora. Terminal updates with sudo aurora-update still work."
fi
if ! command -v sudo >/dev/null 2>&1; then
  warn "sudo is not installed, so wireless updates cannot restart Aurora. As root run: apt-get install -y sudo"
fi
systemctl daemon-reload || fail "systemd could not reload its units. Fix: sudo systemctl daemon-reload"

# A drop-in can still force NoNewPrivileges=yes, which makes sudo fail inside
# the service even when the unit file is correct.
NNP="$(systemctl show -p NoNewPrivileges --value aurora-api.service 2>/dev/null || true)"
if [ "$NNP" = "yes" ]; then
  API_DROPINS="$(systemctl show -p DropInPaths --value aurora-api.service 2>/dev/null || true)"
  warn "aurora-api.service still runs with NoNewPrivileges=yes, so it cannot restart itself after a wireless update."
  [ -n "$API_DROPINS" ] && warn "A drop-in sets it: $API_DROPINS"
  warn "Remove NoNewPrivileges=yes from that drop-in file, then run: sudo systemctl daemon-reload && sudo systemctl restart aurora-api.service"
fi

# The mount root moved out of the data directory (docs/install.md): drives now
# appear under /mnt/aurora/drives/<drive name>. A drive still mounted at the
# old private path stays mounted by the kernel but falls outside the root the
# API manages, so it would show as unmanageable. Say exactly how to fix it.
LEGACY_ROOT="$DATA_DIR/mnt"
if [ -d "$LEGACY_ROOT" ] && findmnt -rno TARGET 2>/dev/null | grep -q "^$LEGACY_ROOT/"; then
  warn "Drives are still mounted under the old root $LEGACY_ROOT:"
  findmnt -rno TARGET 2>/dev/null | grep "^$LEGACY_ROOT/" | sed 's/^/    /' >&2
  warn "They are outside Aurora's mount root now. Unmount them once and mount them again from Storage:"
  warn "  sudo umount $LEGACY_ROOT/*"
fi

say "Step 8/10: Helper self-test, then fixing file ownership"
SELF_TEST="$(AURORA_DATA_DIR="$DATA_DIR" "$HELPER_DIR/aurora-helper" self-test || true)"
printf '%s\n' "$SELF_TEST" | sed 's/^/    /'
if [ "$(uname -s)" = "Linux" ] && ! printf '%s\n' "$SELF_TEST" | grep -q '^mount namespace:'; then
  warn "This helper does not report its mount namespace, so the installed helper is still the old code."
fi

# The service user must own the managed folders so a later wireless update can
# replace their contents. The parent /opt/aurora stays root-owned.
chown -R "$APP_USER:$APP_GROUP" "$APP_DIR/backend" "$APP_DIR/migrations" "$APP_DIR/frontend"
chown "$APP_USER:$APP_GROUP" "$APP_DIR/VERSION" 2>/dev/null || true
chmod 0644 "$APP_DIR/VERSION" 2>/dev/null || true
chown -R root:root "$HELPER_DIR" "$DEPLOY_DIR"
chmod -R go-w "$APP_DIR/backend" "$APP_DIR/migrations" "$APP_DIR/frontend" "$HELPER_DIR" "$DEPLOY_DIR"
ok "application files owned by $APP_USER; helper and deploy scripts owned by root"

# The data folder holds Aurora's database, settings, uploaded files and update
# state. If an earlier manual command ran as root, the service can no longer
# write there. Repair it once, and make sure the folders it writes exist.
if [ -d "$DATA_DIR" ]; then
  DATA_OWNER="$(stat -c %U "$DATA_DIR" 2>/dev/null || echo unknown)"
  DB_OWNER="$(stat -c %U "$DATA_DIR/aurora.db" 2>/dev/null || echo missing)"
  if [ "$DATA_OWNER" != "$APP_USER" ] || { [ "$DB_OWNER" != "missing" ] && [ "$DB_OWNER" != "$APP_USER" ]; }; then
    say "Repairing ownership of $DATA_DIR (was owned by $DATA_OWNER, expected $APP_USER)"
    chown -R "$APP_USER:$APP_GROUP" "$DATA_DIR"
  fi
  for sub in updates logs backups library wallpapers; do
    if [ ! -d "$DATA_DIR/$sub" ]; then
      install -d -m 0750 -o "$APP_USER" -g "$APP_GROUP" "$DATA_DIR/$sub" 2>/dev/null || true
    else
      chown "$APP_USER:$APP_GROUP" "$DATA_DIR/$sub" 2>/dev/null || true
    fi
  done
  ok "data folder $DATA_DIR is owned by $APP_USER"
else
  warn "$DATA_DIR does not exist yet. Run the full installer once: sudo bash deploy/install.sh"
fi

say "Step 9/10: Restarting the services"
if systemctl restart aurora-helper.service; then
  ok "storage helper restarted"
else
  warn "The storage helper did not restart. Aurora can still run without it; check: systemctl status aurora-helper.service"
fi
systemctl enable aurora-api.service >/dev/null 2>&1 || true
if ! systemctl restart aurora-api.service; then
  systemctl --no-pager --lines=20 status aurora-api.service || true
  fail "Aurora did not restart. Fix: sudo systemctl restart aurora-api.service (then read: sudo journalctl -u aurora-api -n 60 --no-pager)"
fi
# A restart of the API alone leaves nginx serving a stale upstream; it holds
# no sockets open, so a reload is enough and does not drop other sites.
if [ -f "$HTTPS_DROPIN" ] && systemctl is-active --quiet nginx 2>/dev/null; then
  systemctl reload nginx || warn "nginx did not reload; run: sudo nginx -t && sudo systemctl reload nginx"
fi

say "Step 10/10: Verifying that version $SOURCE_VERSION is really answering"
ready=0
HEALTH=""
for _ in $(seq 1 40); do
  HEALTH="$(curl -fsS --max-time 2 "http://127.0.0.1:$PORT/api/health" 2>/dev/null || true)"
  if [ -n "$HEALTH" ]; then
    ready=1
    break
  fi
  sleep 1
done

if [ "$ready" -ne 1 ]; then
  systemctl --no-pager --lines=30 status aurora-api.service || true
  journalctl -u aurora-api.service --no-pager --lines=40 || true
  fail "Aurora did not answer on port $PORT after the update. Fix: sudo systemctl restart aurora-api.service (then read: sudo journalctl -u aurora-api -n 80 --no-pager)"
fi

RUNNING_VERSION="$(printf '%s' "$HEALTH" | sed -n 's/.*"version"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' | head -n 1)"
if [ "$RUNNING_VERSION" != "$SOURCE_VERSION" ]; then
  warn "The API answers version '${RUNNING_VERSION:-unknown}', but this folder is version $SOURCE_VERSION."
  warn "That means the old process is still answering, or another program holds port $PORT."
  if command -v ss >/dev/null 2>&1; then
    ss -ltnp 2>/dev/null | grep ":$PORT " | sed 's/^/    /' || true
  fi
  journalctl -u aurora-api.service --no-pager --lines=15 || true
  fail "The new files are on disk but version $SOURCE_VERSION is not running yet. Fix: sudo systemctl restart aurora-api.service (if that fails, read: sudo journalctl -u aurora-api -n 80 --no-pager)"
fi
ok "the status endpoint http://127.0.0.1:$PORT/api/health answers version $RUNNING_VERSION"

# --- prove it --------------------------------------------------------------
printf '  %-22s %s\n' "running version" "$RUNNING_VERSION"
if cmp -s "$REPO_ROOT/privileged-helper/aurora-helper" "$HELPER_DIR/aurora-helper"; then
  printf '  %-22s installed copy matches this folder\n' "helper launcher"
else
  warn "The installed helper launcher does not match this folder."
fi
if [ -x "$LOCAL_BIN_DIR/aurora-update" ]; then
  printf '  %-22s %s\n' "terminal update" "$LOCAL_BIN_DIR/aurora-update (sudo aurora-update)"
else
  warn "$LOCAL_BIN_DIR/aurora-update is missing. Run this updater again as root."
fi
if printf '%s\n' "$SELF_TEST" | grep -q 'mount namespace: host'; then
  printf '  %-22s host -- mounts will be visible to Aurora\n' "mount namespace"
elif printf '%s\n' "$SELF_TEST" | grep -q 'mount namespace: PRIVATE'; then
  warn "The helper is in a private mount namespace; a mount would report success and stay invisible."
  warn "Look for a drop-in in $DROPIN_DIR and remove it."
else
  printf '  %-22s not reported by this helper build\n' "mount namespace"
fi
[ -S /run/aurora/helper.sock ] && printf '  %-22s %s\n' "helper socket" "/run/aurora/helper.sock" \
  || warn "The helper socket is missing; check: systemctl status aurora-helper"

for unit in aurora-helper.service aurora-api.service; do
  printf '  %-22s %s since %s (pid %s)\n' "$unit" \
    "$(systemctl is-active "$unit" 2>/dev/null || echo unknown)" \
    "$(systemctl show -p ActiveEnterTimestamp --value "$unit" 2>/dev/null || echo unknown)" \
    "$(systemctl show -p MainPID --value "$unit" 2>/dev/null || echo unknown)"
done

BUNDLE="$(grep -o 'assets/index-[A-Za-z0-9_-]*\.js' "$APP_DIR/frontend/dist/index.html" 2>/dev/null | head -n 1 || true)"
printf '  %-22s %s\n' "interface" "${BUNDLE:-not found in $APP_DIR/frontend/dist/index.html}"

if command -v runuser >/dev/null 2>&1 && [ -f "$SUDOERS_FILE" ] && command -v sudo >/dev/null 2>&1 && [ -n "$SYSTEMCTL_BIN" ]; then
  if runuser -u "$APP_USER" -- sudo -n -l "$SYSTEMCTL_BIN" --no-block restart aurora-api.service >/dev/null 2>&1; then
    printf '  %-22s allowed for %s (verified)\n' "wireless restart" "$APP_USER"
  else
    warn "The service user '$APP_USER' is still not allowed to restart aurora-api.service with sudo."
    warn "Check that /etc/sudoers includes /etc/sudoers.d and run: sudo visudo -cf $SUDOERS_FILE"
  fi
fi

HOST_IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
SCHEME=http
PORT_LABEL=":$PORT"
if [ -f "$HTTPS_DROPIN" ]; then
  # https.sh's drop-in: the API listens on loopback and nginx answers on 443.
  SCHEME=https
  PORT_LABEL=""
  if systemctl is-active --quiet nginx 2>/dev/null \
      && curl -fsS -k --max-time 8 -o /dev/null "https://127.0.0.1/" 2>/dev/null; then
    printf '  %-22s nginx answers on 443\n' "https proxy"
  else
    warn "HTTPS is configured but nginx did not answer; the interface may be unreachable until it does."
    warn "Inspect: sudo nginx -t && systemctl status nginx"
  fi
fi
say "Updated to Aurora $RUNNING_VERSION. Open $SCHEME://${HOST_IP:-<device-ip>}$PORT_LABEL/ -- if the page still looks old, reload it once (Ctrl+Shift+R)."
echo "    Version check (run on the Pi): curl -s http://127.0.0.1:$PORT/api/health"
echo "    It must say \"version\":\"$RUNNING_VERSION\". If it does not, the update did not land."
