#!/usr/bin/env bash
# Runs on the EC2 instance after the code has been updated.
set -euo pipefail

cd "$(dirname "$0")/.."

.venv/bin/pip install -q -r requirements.txt

sudo systemctl restart rentafy-backend

sleep 2
if sudo systemctl is-active --quiet rentafy-backend; then
  echo "rentafy-backend: active"
else
  echo "rentafy-backend: FAILED to start" >&2
  sudo journalctl -u rentafy-backend -n 50 --no-pager
  exit 1
fi
