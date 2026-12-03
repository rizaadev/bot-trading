#!/usr/bin/env bash
set -euo pipefail

# Deploy Octaviq v7.1 to VPS via SSH + PM2 on port 8100
# Note: Port 8000 may be occupied on shared VPS hosts, so PM2 defaults to 127.0.0.1:8100.

VPS_HOST="${VPS_HOST:-vps}"
REMOTE_DIR="${REMOTE_DIR:-~/aegisai-bot}"
BOT_PORT="${BOT_PORT:-8100}"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

echo "==> [1/4] Checking VPS port ${BOT_PORT} & preparing ${REMOTE_DIR}..."
ssh "${VPS_HOST}" "mkdir -p ${REMOTE_DIR} && if ss -tln | grep -q ':${BOT_PORT} '; then echo 'WARN: Port ${BOT_PORT} is already in use'; fi"

echo "==> [2/4] Syncing source code to ${VPS_HOST}:${REMOTE_DIR} (excluding .venv, data, .env, .git)..."
tar -C "${PROJECT_ROOT}" \
  --exclude='.venv' \
  --exclude='data' \
  --exclude='.env' \
  --exclude='.git' \
  --exclude='__pycache__' \
  --exclude='.pytest_cache' \
  -czf - . | ssh "${VPS_HOST}" "tar -xzf - -C ${REMOTE_DIR}"

echo "==> [3/4] Installing Python 3.12 virtualenv & dependencies on VPS..."
ssh "${VPS_HOST}" bash -s <<EOF
set -euo pipefail
cd ${REMOTE_DIR}
if [ ! -d ".venv" ]; then
  python3 -m venv .venv
fi
.venv/bin/pip install --upgrade pip wheel
.venv/bin/pip install -r requirements.txt
EOF

echo "==> [4/4] Starting/reloading PM2 process 'octaviq-bot' on 127.0.0.1:${BOT_PORT}..."
ssh "${VPS_HOST}" bash -s <<EOF
set -euo pipefail
cd ${REMOTE_DIR}
pm2 startOrReload deploy/ecosystem.config.cjs --update-env
pm2 save
pm2 status octaviq-bot
EOF

echo ""
echo "Deployment complete!"
echo "Access dashboard securely via SSH tunnel from your laptop:"
echo "  ssh -N -L ${BOT_PORT}:127.0.0.1:${BOT_PORT} ${VPS_HOST}"
echo "Then open: http://127.0.0.1:${BOT_PORT}/"
