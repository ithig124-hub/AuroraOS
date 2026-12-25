#!/usr/bin/env bash
#
# Aurora local model kit — Orange Pi Zero 3 (2 GB), Armbian or Ubuntu Server.
#
# Builds llama.cpp, downloads a model that actually fits in 2 GB, and installs a
# service so the model is running before Aurora starts. Run as root on the Pi:
#
#   sudo ./install-local-model.sh
#
# Then, in Aurora -> Xander -> Local model, enable it and save:
#   endpoint  http://127.0.0.1:8080/v1
#   model     qwen2.5-0.5b-instruct-q4_k_m
#
# Nothing here needs a Hugging Face account. The model is Apache-2.0 licensed.
set -euo pipefail

MODEL_DIR="${MODEL_DIR:-/srv/aurora-models}"
MODEL_REPO="${MODEL_REPO:-Qwen/Qwen2.5-0.5B-Instruct-GGUF}"
MODEL_FILE="${MODEL_FILE:-qwen2.5-0.5b-instruct-q4_k_m.gguf}"
MODEL_URL="${MODEL_URL:-https://huggingface.co/${MODEL_REPO}/resolve/main/${MODEL_FILE}}"
LLAMA_DIR="${LLAMA_DIR:-/opt/llama.cpp}"
SERVICE_USER="${SERVICE_USER:-aurora}"
PORT="${PORT:-8080}"
CTX="${CTX:-2048}"
THREADS="${THREADS:-4}"

if [ "$(id -u)" -ne 0 ]; then
  echo "Run this with sudo: the service and /opt are system paths." >&2
  exit 1
fi

echo "==> Packages"
apt-get update
apt-get install -y --no-install-recommends build-essential cmake git curl ca-certificates

echo "==> Service user ${SERVICE_USER}"
if ! id -u "${SERVICE_USER}" >/dev/null 2>&1; then
  useradd --system --create-home --shell /usr/sbin/nologin "${SERVICE_USER}"
fi

echo "==> llama.cpp into ${LLAMA_DIR}"
if [ ! -d "${LLAMA_DIR}/.git" ]; then
  git clone --depth 1 https://github.com/ggml-org/llama.cpp "${LLAMA_DIR}"
fi
cmake -S "${LLAMA_DIR}" -B "${LLAMA_DIR}/build" \
  -DCMAKE_BUILD_TYPE=Release \
  -DGGML_NATIVE=ON
# `llama-server` is the target name in current llama.cpp; if an older tree is
# checked out, building everything still produces build/bin/llama-server.
cmake --build "${LLAMA_DIR}/build" -j"$(nproc)" --target llama-server \
  || cmake --build "${LLAMA_DIR}/build" -j"$(nproc)"

echo "==> Model ${MODEL_FILE} into ${MODEL_DIR}"
mkdir -p "${MODEL_DIR}"
if [ ! -s "${MODEL_DIR}/${MODEL_FILE}" ]; then
  curl -L --fail --retry 3 --retry-delay 2 \
    -o "${MODEL_DIR}/${MODEL_FILE}.part" "${MODEL_URL}"
  mv "${MODEL_DIR}/${MODEL_FILE}.part" "${MODEL_DIR}/${MODEL_FILE}"
fi
chown -R "${SERVICE_USER}:${SERVICE_USER}" "${MODEL_DIR}"

echo "==> Service"
sed -e "s|@MODEL_DIR@|${MODEL_DIR}|g" \
    -e "s|@MODEL_FILE@|${MODEL_FILE}|g" \
    -e "s|@LLAMA_DIR@|${LLAMA_DIR}|g" \
    -e "s|@SERVICE_USER@|${SERVICE_USER}|g" \
    -e "s|@PORT@|${PORT}|g" \
    -e "s|@CTX@|${CTX}|g" \
    -e "s|@THREADS@|${THREADS}|g" \
    "$(dirname "$0")/aurora-llama.service" > /etc/systemd/system/aurora-llama.service
systemctl daemon-reload
systemctl enable --now aurora-llama.service

echo "==> Waiting for the model to answer"
for _ in $(seq 1 60); do
  if curl -fsS "http://127.0.0.1:${PORT}/v1/models" >/dev/null 2>&1; then
    echo "Ready. Open Aurora -> Xander -> Local model and enable http://127.0.0.1:${PORT}/v1"
    curl -fsS "http://127.0.0.1:${PORT}/v1/models"
    exit 0
  fi
  sleep 2
done

echo "The service did not answer on port ${PORT}. Check: journalctl -u aurora-llama -n 50" >&2
exit 1
