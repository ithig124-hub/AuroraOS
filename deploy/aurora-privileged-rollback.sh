#!/usr/bin/env bash
# Restore the privileged Aurora files (helper, systemd units, deploy scripts,
# update commands and sudo rules) from a backup made by aurora-helper before an
# update. Runs as root; the aurora service may call it through the narrow
# sudoers rule deploy/update.sh writes.
#
#   sudo aurora-privileged-rollback <backup-id>
#   sudo aurora-privileged-rollback            restore the update in progress
#
# The backup lives under /var/lib/aurora-privileged/backups, owned by root and
# not writable by the aurora service. This script never reads a command from
# the backup: it only copies the recorded files back and restarts the helper.
set -euo pipefail

PRIV_DIR="${AURORA_PRIV_DIR:-/var/lib/aurora-privileged}"
SYSTEMCTL="${AURORA_HELPER_SYSTEMCTL:-systemctl}"

fail() {
  printf 'aurora-privileged-rollback: ERROR: %s\n' "$*" >&2
  exit 1
}

if [ "$(id -u)" -ne 0 ]; then
  fail "Run as root: sudo aurora-privileged-rollback <backup-id>"
fi
command -v python3 >/dev/null 2>&1 || fail "python3 is missing, so the backup cannot be restored."

BACKUP_ID="${1:-}"
if [ -z "$BACKUP_ID" ] && [ -f "$PRIV_DIR/pending" ]; then
  BACKUP_ID="$(python3 - "$PRIV_DIR/pending" <<'PY'
import json, sys
try:
    data = json.load(open(sys.argv[1], encoding="utf-8"))
    print(str(data.get("id") or ""))
except Exception:
    print("")
PY
)"
fi
if [ -z "$BACKUP_ID" ]; then
  fail "There is no privileged update to restore."
fi
if ! printf '%s' "$BACKUP_ID" | grep -Eq '^[0-9]{8}-[0-9]{6}-[0-9A-Za-z._-]{1,64}$'; then
  fail "That backup name is not valid."
fi

BACKUP="$PRIV_DIR/backups/$BACKUP_ID"
[ -d "$BACKUP" ] || fail "Backup $BACKUP_ID was not found in $PRIV_DIR/backups."
[ -f "$BACKUP/manifest.json" ] || fail "Backup $BACKUP_ID has no manifest.json."

python3 - "$BACKUP" <<'PY'
import json
import os
import shutil
import sys
from pathlib import Path

backup = Path(sys.argv[1]).resolve()
manifest = json.loads((backup / "manifest.json").read_text(encoding="utf-8"))
targets = manifest.get("targets")
if not isinstance(targets, dict) or not targets:
    raise SystemExit("The backup manifest has no files listed.")

for key, item in targets.items():
    if not isinstance(item, dict):
        raise SystemExit(f"Backup entry {key} is not valid.")
    dest = Path(str(item.get("path") or ""))
    if not dest.is_absolute():
        raise SystemExit(f"Backup entry {key} has an unsafe path.")
    saved = backup / "files" / key
    kind = item.get("kind")
    existed = bool(item.get("existed"))
    if existed:
        if kind == "dir":
            if not saved.is_dir():
                raise SystemExit(f"The backup is missing the folder for {key}.")
            if dest.exists() or dest.is_symlink():
                if dest.is_dir() and not dest.is_symlink():
                    shutil.rmtree(dest)
                else:
                    dest.unlink()
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(saved, dest, symlinks=True)
        else:
            if not saved.is_file():
                raise SystemExit(f"The backup is missing the file for {key}.")
            if dest.exists() or dest.is_symlink():
                if dest.is_dir() and not dest.is_symlink():
                    shutil.rmtree(dest)
                else:
                    dest.unlink()
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(saved, dest, follow_symlinks=False)
    else:
        if dest.is_dir() and not dest.is_symlink():
            shutil.rmtree(dest)
        elif dest.exists() or dest.is_symlink():
            dest.unlink()
    print(f"restored {dest}")
PY

# Clear the pending marker only when it names this same backup.
if [ -f "$PRIV_DIR/pending" ]; then
  python3 - "$PRIV_DIR/pending" "$BACKUP_ID" <<'PY'
import json, sys
from pathlib import Path
path = Path(sys.argv[1])
try:
    data = json.loads(path.read_text(encoding="utf-8"))
except Exception:
    data = {}
if str(data.get("id") or "") == sys.argv[2]:
    path.unlink(missing_ok=True)
PY
fi

if ! "$SYSTEMCTL" daemon-reload; then
  fail "The old files were restored, but systemd could not reload its units. Run: sudo systemctl daemon-reload"
fi
if ! "$SYSTEMCTL" --no-block restart aurora-helper.service; then
  printf 'aurora-privileged-rollback: WARNING: the old files were restored, but the helper did not restart. Run: sudo systemctl restart aurora-helper.service\n' >&2
  exit 1
fi
printf 'Restored the Aurora helper files from backup %s.\n' "$BACKUP_ID"
