#!/usr/bin/env bash
set -euo pipefail

# Deploy / update Octaviq v7.1 on an InstaBox Linux VM under /data/workspace/aegisai-bot
# Usage:
#   INSTABOX_SSH="ibssh_<token>@ssh.instabox.sh" ./deploy/deploy_instabox.sh

INSTABOX_SSH="${INSTABOX_SSH:-}"
INSTABOX_PORT="${INSTABOX_PORT:-2222}"
REMOTE_DIR="${REMOTE_DIR:-/data/workspace/aegisai-bot}"
SERVICE_NAME="${SERVICE_NAME:-aegisai-bot}"

if [ -z "${INSTABOX_SSH}" ]; then
  echo "ERROR: Set INSTABOX_SSH env var first (e.g. export INSTABOX_SSH='ibssh_xxx@ssh.instabox.sh')" >&2
  exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

echo "==> [1/4] Syncing source code to ${REMOTE_DIR} on InstaBox (preserving .venv, data/, .env, .git)..."
tar -C "${PROJECT_ROOT}" \
  --exclude='__pycache__' \
  --exclude='*.pyc' \
  --exclude='.pytest_cache' \
  -czf - bot web deploy docs tests README.md requirements.txt pyproject.toml .env.example | ssh -p "${INSTABOX_PORT}" -o StrictHostKeyChecking=no "${INSTABOX_SSH}" \
    "mkdir -p '${REMOTE_DIR}' && tar -xzf - -C '${REMOTE_DIR}'"

echo "==> [2/4] Updating Python virtualenv via uv on InstaBox..."
ssh -p "${INSTABOX_PORT}" -o StrictHostKeyChecking=no "${INSTABOX_SSH}" bash -s <<EOF
set -euo pipefail
cd '${REMOTE_DIR}'
if [ ! -d ".venv" ]; then
  uv venv --python python3 .venv
fi
uv pip install --python .venv/bin/python -r requirements.txt
EOF

echo "==> [3/4] Restarting systemd service ${SERVICE_NAME}..."
ssh -p "${INSTABOX_PORT}" -o StrictHostKeyChecking=no "${INSTABOX_SSH}" \
  "sudo systemctl restart '${SERVICE_NAME}' && sleep 3 && sudo systemctl is-active '${SERVICE_NAME}' && curl -sS http://127.0.0.1:8000/api/health"

echo ""
echo "==> [4/4] Deploy complete!"
