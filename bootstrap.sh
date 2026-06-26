#!/usr/bin/env bash
set -euo pipefail

echo "Syncing python packages"
uv sync --frozen

echo "Starting the scheduler"
echo "====================================="
pkill -9 -f "smartai.scheduler worker" || true
pkill -9 -f "celery" || true
uv run celery -A smartai.scheduler worker --queues=smartai --loglevel=INFO --pool=eventlet &

echo "##################"
echo "Starting the application"
echo "====================================="
uv run granian \
  --interface asgi \
  --host 0.0.0.0 \
  --port 5000 \
  --workers 1 \
  smartai.app:app