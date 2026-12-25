#!/usr/bin/env bash
# Run Aurora locally for development.
#
#   scripts/dev.sh api    API on http://127.0.0.1:8788
#   scripts/dev.sh web    Vite on http://127.0.0.1:5173 (proxies /api)
#   scripts/dev.sh build  type-check and build the static frontend
#
# The API runs without the privileged helper: discovery stays read-only and
# mount actions report why they are unavailable.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON="${PYTHON:-$ROOT/.venv/bin/python}"
if [ ! -x "$PYTHON" ]; then
  PYTHON="$(command -v python3 || command -v python || true)"
fi
[ -n "$PYTHON" ] || { echo "Python 3 is required." >&2; exit 1; }

case "${1:-api}" in
  api)
    export PYTHONPATH="$ROOT/backend${PYTHONPATH:+:$PYTHONPATH}"
    export AURORA_DATA_DIR="${AURORA_DATA_DIR:-$ROOT/var}"
    exec "$PYTHON" -m uvicorn --factory aurora_api.app:app_factory \
      --host "${AURORA_BIND:-127.0.0.1}" --port "${AURORA_PORT:-8788}" --reload
    ;;
  web)
    cd "$ROOT/frontend"
    exec npm run dev
    ;;
  build)
    cd "$ROOT/frontend"
    npm install
    npm run build
    ;;
  *)
    echo "Usage: scripts/dev.sh [api|web|build]" >&2
    exit 2
    ;;
esac
