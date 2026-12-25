#!/usr/bin/env bash
# Aurora Storage Manager repair helper (ODYSSEY 1.0.10).
#
#   sudo bash deploy/storage-repair.sh check    read-only inspection (default)
#   sudo bash deploy/storage-repair.sh repair   back up config, fix ownership,
#                                               restart helper, write-test as aurora
#
# Safety rules: no formatting, no repartitioning, no erasing, no filesystem
# repair, no forced unmount and no chmod 777. repair asks for confirmation first
# and backs up /etc/fstab and the Aurora database before it changes anything.
set -euo pipefail

MODE="${1:-check}"
DATA_DIR="${AURORA_DATA_DIR:-/var/lib/aurora}"
APP_DIR="/opt/aurora"
MOUNT_ROOT="${AURORA_MOUNT_ROOT:-/mnt/aurora/drives}"
HELPER="/usr/lib/aurora/aurora-helper"
SERVICE_USER="${AURORA_SERVICE_USER:-aurora}"
STAMP="$(date -u +%Y%m%d-%H%M%S)"
BACKUP_DIR="$DATA_DIR/backups/storage-config/manual-$STAMP"

say() { printf '\n== %s ==\n' "$*"; }
warn() { printf 'WARNING: %s\n' "$*" >&2; }

if [ "$(id -u)" -ne 0 ]; then
  echo "Run this script with sudo: sudo bash deploy/storage-repair.sh ${MODE}" >&2
  exit 1
fi

if [ "$MODE" != "check" ] && [ "$MODE" != "repair" ]; then
  echo "Usage: sudo bash deploy/storage-repair.sh [check|repair]" >&2
  exit 2
fi

say "Block devices (lsblk -f)"
lsblk -f || true

say "Mounts of block devices (findmnt)"
findmnt -t ext2,ext3,ext4,vfat,exfat,ntfs,ntfs3,xfs,btrfs,f2fs \
  -o TARGET,SOURCE,FSTYPE,OPTIONS 2>/dev/null || findmnt -o TARGET,SOURCE,FSTYPE,OPTIONS || true

say "Capacity (df -hT)"
df -hT || true

say "Aurora mount root and permissions"
stat -c '%U %G %a %n' "$MOUNT_ROOT" 2>/dev/null || echo "missing: $MOUNT_ROOT"
ls -ld "$MOUNT_ROOT"/* 2>/dev/null || true

say "Aurora service account"
id "$SERVICE_USER" 2>/dev/null || echo "service user $SERVICE_USER is missing"
systemctl show -p User,Group,FragmentPath,ActiveState,SubState aurora-api.service 2>/dev/null || true
systemctl show -p User,Group,FragmentPath,ActiveState,SubState aurora-helper.service 2>/dev/null || true

say "Helper self-test (read-only)"
if [ -x "$HELPER" ]; then
  AURORA_DATA_DIR="$DATA_DIR" AURORA_MOUNT_ROOT="$MOUNT_ROOT" "$HELPER" self-test 2>&1 || true
else
  echo "helper not found at $HELPER"
fi

say "Kernel log lines: USB, block and filesystem (last boot)"
if command -v journalctl >/dev/null 2>&1; then
  journalctl -k -b --no-pager 2>/dev/null | grep -Ei 'usb|mmc|ext4|vfat|exfat|ntfs|i/o error|read-only|over-current|under-voltage|disconnect' | tail -n 40 || true
else
  dmesg 2>/dev/null | grep -Ei 'usb|mmc|ext4|vfat|exfat|ntfs|i/o error|read-only|over-current|under-voltage|disconnect' | tail -n 40 || true
fi

say "Aurora errors (last 30 lines)"
journalctl -u aurora-api.service -n 30 --no-pager 2>/dev/null | grep -Ei 'storage|mount|permission|error|denied' || true

if [ "$MODE" = "check" ]; then
  cat <<'EOF'

Check complete. Nothing was changed.
Next: read the output, then use "repair" only when the problem is clear.
EOF
  exit 0
fi

cat <<EOF

Repair will do these steps and nothing else:
  1. Back up /etc/fstab and the Aurora database to $BACKUP_DIR
  2. Create $MOUNT_ROOT if missing, owned by $SERVICE_USER:$SERVICE_USER, mode 0750
  3. Fix ownership of folders directly inside $MOUNT_ROOT to $SERVICE_USER:$SERVICE_USER, mode 0750
  4. Restart aurora-helper.service (safe; no drive is unmounted or formatted)
  5. If a drive is mounted at $MOUNT_ROOT, write and remove one hidden test file as $SERVICE_USER
It does NOT format, erase, repair filesystems, force-unmount or use chmod 777.
EOF
printf 'Type YES to continue: '
read -r answer
if [ "$answer" != "YES" ]; then
  echo "Cancelled. Nothing was changed."
  exit 0
fi

say "Backing up configuration"
mkdir -p "$BACKUP_DIR"
[ -f /etc/fstab ] && cp -a /etc/fstab "$BACKUP_DIR/fstab"
if [ -f "$DATA_DIR/aurora.db" ]; then
  if command -v sqlite3 >/dev/null 2>&1; then
    sqlite3 "$DATA_DIR/aurora.db" ".backup '$BACKUP_DIR/aurora.db'" || cp -a "$DATA_DIR/aurora.db" "$BACKUP_DIR/aurora.db"
  else
    cp -a "$DATA_DIR/aurora.db" "$BACKUP_DIR/aurora.db"
  fi
fi
systemctl cat aurora-helper.service aurora-api.service >"$BACKUP_DIR/units.txt" 2>/dev/null || true
echo "Backup saved in $BACKUP_DIR"

say "Fixing mount root ownership"
install -d -o "$SERVICE_USER" -g "$SERVICE_USER" -m 0750 /mnt/aurora "$MOUNT_ROOT"
for dir in "$MOUNT_ROOT"/*; do
  [ -d "$dir" ] || continue
  # Only fix the empty mount-point folders; mounted content is repaired by
  # Aurora's allowlisted access repair, not by this script.
  if ! mountpoint -q "$dir" 2>/dev/null; then
    chown "$SERVICE_USER:$SERVICE_USER" "$dir"
    chmod 0750 "$dir"
  fi
done

say "Restarting the helper"
SELF_TEST="$(AURORA_DATA_DIR="$DATA_DIR" AURORA_MOUNT_ROOT="$MOUNT_ROOT" "$HELPER" self-test 2>&1 || true)"
if printf '%s\n' "$SELF_TEST" | grep -q 'mount namespace: PRIVATE'; then
  warn "The helper is in a private mount namespace. Reinstall its unit with deploy/update.sh, then run this repair again."
  warn "No mount was attempted."
  exit 1
fi
systemctl restart aurora-helper.service
sleep 1
systemctl is-active aurora-helper.service || true

say "Write test as the Aurora service user"
FOUND=0
while IFS= read -r target; do
  [ -n "$target" ] || continue
  FOUND=1
  if findmnt -no OPTIONS "$target" 2>/dev/null | grep -qE '(^|,)ro(,|$)'; then
    echo "SKIP $target: mounted read-only; change it to read/write in Storage first."
    continue
  fi
  probe="$target/.aurora-repair-write-test"
  if runuser -u "$SERVICE_USER" -- sh -c "printf ok > '$probe' && rm -f '$probe'"; then
    echo "OK   $target: $SERVICE_USER can write and remove a temporary file."
  else
    echo "FAIL $target: $SERVICE_USER cannot write. Use Repair access in Storage or check the drive filesystem."
  fi
done < <(findmnt -rno TARGET "$MOUNT_ROOT" 2>/dev/null | grep -v "^$MOUNT_ROOT$" || true)
if [ "$FOUND" -eq 0 ]; then
  echo "No drive is mounted under $MOUNT_ROOT right now. Mount the drive in Storage, then check again."
fi
