#!/usr/bin/env bash
# One-command AuroraOS update for the Pi.
#
#   sudo aurora-update                 download the latest GitHub release, verify it, install everything
#   aurora-update --check              show installed and latest versions, change nothing
#   aurora-update --dry-run            download and verify only, then stop before installing
#   sudo aurora-update --allow-downgrade
#
# No manual copy or unzip is needed. The script reads the latest published
# GitHub release of AuroraOS, downloads the ODYSSEY-AuroraOS-*.zip asset,
# checks its SHA-256 digest from GitHub, unpacks it into a temporary folder,
# checks its version and runs the full deploy/update.sh from that release.
# deploy/update.sh installs the app files, privileged helper, systemd units,
# deploy scripts and the /usr/local/bin/aurora-update command itself.
set -euo pipefail

REPO="${AURORA_UPDATE_REPO:-ithig124-hub/AuroraOS}"
API="${AURORA_UPDATE_API:-https://api.github.com/repos/$REPO}"
APP_DIR="${AURORA_APP_DIR:-/opt/aurora}"
DATA_DIR="${AURORA_DATA_DIR:-/var/lib/aurora}"

CHECK_ONLY=0
DRY_RUN=0
ALLOW_DOWNGRADE=0
for arg in "$@"; do
  case "$arg" in
    --check) CHECK_ONLY=1 ;;
    --dry-run) DRY_RUN=1 ;;
    --allow-downgrade) ALLOW_DOWNGRADE=1 ;;
    -h|--help) sed -n '2,13p' "$0"; exit 0 ;;
    *) printf 'Unknown argument: %s\n' "$arg" >&2; exit 2 ;;
  esac
done

say() { printf '\033[1;36m==>\033[0m %s\n' "$*"; }
ok() { printf '    \033[1;32mOK:\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33mWARNING:\033[0m %s\n' "$*"; }
fail() {
  printf '\033[1;31mERROR:\033[0m %s\n' "$*" >&2
  printf '    Nothing was changed. Send this output to Buffy if it keeps failing.\n' >&2
  exit 1
}

command -v curl >/dev/null 2>&1 || fail "curl is missing. Install it with: sudo apt-get install -y curl"
command -v python3 >/dev/null 2>&1 || fail "python3 is missing. Install it with: sudo apt-get install -y python3"
command -v sha256sum >/dev/null 2>&1 || fail "sha256sum is missing. This Pi is not a normal Debian/Armbian system."

if [ "$CHECK_ONLY" -eq 0 ] && [ "$DRY_RUN" -eq 0 ]; then
  [ "$(uname -s)" = "Linux" ] || fail "Installing runs on the Pi (Linux) only."
  if [ "$(id -u)" -ne 0 ]; then
    if command -v sudo >/dev/null 2>&1; then
      exec sudo -- "$0" "$@"
    fi
    fail "Run as root: sudo aurora-update"
  fi
fi

TOKEN="${AURORA_UPDATE_TOKEN:-}"
if [ -z "$TOKEN" ] && [ -r "$DATA_DIR/updates/github_token" ]; then
  TOKEN="$(tr -d '[:space:]' < "$DATA_DIR/updates/github_token" 2>/dev/null || true)"
fi

TMP="$(mktemp -d "${TMPDIR:-/tmp}/aurora-update.XXXXXX")"
cleanup() { rm -rf "$TMP"; }
trap cleanup EXIT

CURL=(curl -fsSL --retry 3 --retry-delay 2 --connect-timeout 15 -A "Aurora-update")
if [ -n "$TOKEN" ]; then
  CURL+=(-H "Authorization: Bearer $TOKEN")
fi

say "Step 1/5: Reading the latest Aurora release from GitHub"
if ! "${CURL[@]}" --max-time 30 "$API/releases/latest" -o "$TMP/release.json"; then
  fail "Aurora could not read the latest release from GitHub. Check the Pi's internet connection and run again."
fi

if ! META="$(python3 - "$TMP/release.json" <<'PY'
import json
import sys

try:
    release = json.load(open(sys.argv[1], encoding="utf-8"))
except Exception as exc:
    raise SystemExit(f"GitHub sent a release reply that could not be read: {exc}")
if not isinstance(release, dict):
    raise SystemExit("GitHub sent an unexpected release reply.")
tag = str(release.get("tag_name") or "").strip()
version = tag.lstrip("vV")
parts = version.split(".")
if not parts or not all(part.isdigit() for part in parts):
    raise SystemExit(f"The latest GitHub release has an unreadable tag: {tag or 'none'}.")
assets = release.get("assets") or []
zips = [
    asset for asset in assets
    if isinstance(asset, dict)
    and str(asset.get("name") or "").lower().endswith(".zip")
    and asset.get("browser_download_url")
]
preferred = [asset for asset in zips if str(asset.get("name") or "").startswith("ODYSSEY-AuroraOS-")]
candidates = preferred or zips
if not candidates:
    raise SystemExit(f"Release {version} has no Aurora ZIP attached. Nothing was changed.")
asset = sorted(candidates, key=lambda item: str(item.get("name") or ""))[0]
name = str(asset.get("name") or "")
url = str(asset.get("browser_download_url") or "")
digest = str(asset.get("digest") or "").strip().lower()
if not url.startswith(("https://", "http://127.0.0.1:", "http://localhost:")):
    raise SystemExit(f"The download address for {name} is not a safe HTTPS address.")
if not digest.startswith("sha256:") or len(digest) != 71:
    raise SystemExit(f"Release {version} has no SHA-256 digest for {name}. Aurora cannot verify the download, so nothing was changed.")
size = asset.get("size")
html_url = str(release.get("html_url") or "")
print("\t".join([version, name, url, digest, str(size if isinstance(size, int) else 0), html_url]))
PY
)"; then
  fail "Could not read the latest release from GitHub. Read the message above and run again."
fi

IFS=$'\t' read -r VERSION ASSET_NAME ASSET_URL DIGEST ASSET_SIZE RELEASE_URL <<< "$META"
if ! printf '%s' "$VERSION" | grep -Eq '^[0-9]+(\.[0-9]+)+$'; then
  fail "GitHub reported an unreadable version: $VERSION"
fi

INSTALLED=""
if [ -f "$APP_DIR/VERSION" ]; then
  INSTALLED="$(tr -d '[:space:]' < "$APP_DIR/VERSION" 2>/dev/null || true)"
fi

version_newer() {
  [ "$1" != "$2" ] || return 1
  [ "$(printf '%s\n%s\n' "$1" "$2" | sort -V 2>/dev/null | tail -n 1)" = "$1" ]
}

if [ -n "$INSTALLED" ] && [ "$VERSION" = "$INSTALLED" ]; then
  say "Aurora $INSTALLED is already installed. Nothing to do."
  exit 0
fi
if [ -n "$INSTALLED" ] && ! version_newer "$VERSION" "$INSTALLED"; then
  if [ "$ALLOW_DOWNGRADE" -eq 1 ]; then
    warn "The latest release ($VERSION) is older than installed $INSTALLED; continuing because --allow-downgrade was given."
  else
    fail "The latest release is $VERSION, which is older than installed $INSTALLED. To force it, run: sudo aurora-update --allow-downgrade"
  fi
fi

if [ "$CHECK_ONLY" -eq 1 ]; then
  printf '  installed   %s\n' "${INSTALLED:-nothing}"
  printf '  latest      %s (%s)\n' "$VERSION" "$ASSET_NAME"
  [ -n "$RELEASE_URL" ] && printf '  release     %s\n' "$RELEASE_URL"
  printf '  update now  sudo aurora-update\n'
  exit 0
fi

say "Step 2/5: Downloading $ASSET_NAME (Aurora $VERSION)"
ZIP="$TMP/$ASSET_NAME"
if ! "${CURL[@]}" --max-time 600 "$ASSET_URL" -o "$ZIP"; then
  fail "The download from GitHub failed. Check the Pi's internet connection and run again."
fi
[ -s "$ZIP" ] || fail "The downloaded archive is empty. Nothing was changed."
if [ "${ASSET_SIZE:-0}" -gt 0 ]; then
  ACTUAL_SIZE="$(wc -c < "$ZIP" | tr -d '[:space:]')"
  if [ "$ACTUAL_SIZE" != "$ASSET_SIZE" ]; then
    fail "The download is $ACTUAL_SIZE bytes, but GitHub listed $ASSET_SIZE bytes. Nothing was changed."
  fi
fi
EXPECTED_SHA="${DIGEST#sha256:}"
if ! printf '%s  %s\n' "$EXPECTED_SHA" "$ZIP" | sha256sum -c - >/dev/null 2>&1; then
  fail "The download did not match the SHA-256 checksum published on GitHub. Nothing was changed. Run again."
fi
ok "SHA-256 matches the GitHub release digest"

say "Step 3/5: Unpacking and checking the release"
if ! ROOT="$(python3 - "$ZIP" "$TMP/src" "$VERSION" <<'PY'
import stat
import sys
import zipfile
from pathlib import Path

zip_path = Path(sys.argv[1])
destination = Path(sys.argv[2])
expected = sys.argv[3]

try:
    zf = zipfile.ZipFile(zip_path)
except zipfile.BadZipFile as exc:
    raise SystemExit(f"The download is not a readable ZIP archive: {exc}")

count = 0
total = 0
with zf:
    for info in zf.infolist():
        name = info.filename.replace("\\", "/")
        if name.endswith("/"):
            continue
        parts = Path(name).parts
        if name.startswith("/") or ".." in parts or not parts:
            raise SystemExit("The archive contains an unsafe path.")
        mode = (info.external_attr >> 16) & 0xFFFF
        if stat.S_ISLNK(mode):
            raise SystemExit("The archive contains a symbolic link, which Aurora does not accept.")
        count += 1
        total += info.file_size
        if count > 20000 or total > 250 * 1024 * 1024:
            raise SystemExit("The archive is larger than Aurora accepts.")
        target = destination / name
        target.parent.mkdir(parents=True, exist_ok=True)
        with zf.open(info) as source, target.open("wb") as out:
            while True:
                chunk = source.read(256 * 1024)
                if not chunk:
                    break
                out.write(chunk)

entries = [entry for entry in destination.iterdir() if entry.is_dir()]
root = destination
if not (destination / "VERSION").exists():
    if len(entries) == 1:
        root = entries[0]
    else:
        raise SystemExit("The archive has no VERSION file.")

required = [
    "VERSION",
    "backend/aurora_api/app.py",
    "frontend/dist/index.html",
    "deploy/update.sh",
    "privileged-helper/aurora-helper",
]
for item in required:
    if not (root / item).exists():
        raise SystemExit(f"The release is missing {item}.")
version = (root / "VERSION").read_text(encoding="utf-8").strip()
if version != expected:
    raise SystemExit(f"The archive says version {version}, but GitHub reported {expected}.")
print(str(root))
PY
)"; then
  fail "The release ZIP failed its check. Nothing was changed."
fi
[ -d "$ROOT" ] || fail "The release could not be unpacked. Nothing was changed."

if [ "$DRY_RUN" -eq 1 ]; then
  say "Dry run complete: Aurora $VERSION is ready to install"
  printf '  archive   %s\n' "$ASSET_NAME"
  printf '  checksum  %s (verified)\n' "$EXPECTED_SHA"
  printf '  install   sudo aurora-update\n'
  exit 0
fi

say "Step 4/5: Running the full updater (helper, systemd units, scripts and app files)"
RUN_ARGS=()
if [ "$ALLOW_DOWNGRADE" -eq 1 ]; then
  RUN_ARGS+=(--allow-downgrade)
fi
if ! AURORA_APP_DIR="$APP_DIR" AURORA_DATA_DIR="$DATA_DIR" bash "$ROOT/deploy/update.sh" "${RUN_ARGS[@]}"; then
  printf '\033[1;31mERROR:\033[0m The Aurora updater stopped with the message above. The installed version was not confirmed.\n' >&2
  printf '    Read the message above and run again: sudo aurora-update\n' >&2
  printf '    If the helper or units were changed, run: sudo bash /opt/aurora/deploy/update.sh --check\n' >&2
  exit 1
fi

say "Step 5/5: Done"
INSTALLED_NOW="$(tr -d '[:space:]' < "$APP_DIR/VERSION" 2>/dev/null || true)"
if [ "$INSTALLED_NOW" != "$VERSION" ]; then
  fail "The updater finished, but $APP_DIR/VERSION says '${INSTALLED_NOW:-missing}' instead of $VERSION. Run: sudo aurora-update"
fi
ok "Aurora $VERSION is installed and answering"
printf '  terminal   sudo aurora-update (already installed as /usr/local/bin/aurora-update)\n'
printf '  Update Centre can now apply full updates, including the helper and systemd units.\n'
