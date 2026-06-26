#!/usr/bin/env bash
set -euo pipefail

export UV_CACHE_DIR=/pip-cache
mkdir -p "$UV_CACHE_DIR"

echo "Syncing python packages"
uv sync --frozen

if [[ -n "${PURGE_CACHE:-}" ]]; then
  echo "PURGE_CACHE is set. Purging uv cache..."
  uv cache clean
else
  echo "PURGE_CACHE is not set. Skipping cache purge."
fi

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