#!/usr/bin/env bash
echo "Installing python packages"
pip install --cache-dir /pip-cache -r requirements.txt
echo "Cleaning up python cache"
if [[ -n "$PURGE_CACHE" ]]; then
  echo "PURGE_CACHE is set. Purging pip cache..."
  pip cache purge
else
  echo "PURGE_CACHE is not set. Skipping cache purge."
fi
echo "Starting the scheduler"
echo "====================================="
celery -A smartai.scheduler worker --loglevel=info &

echo "##################"
echo "Starting the application"
echo "====================================="
gunicorn --proxy-protocol --forwarded-allow-ips=* --workers=1 --timeout=3600 --bind=0.0.0.0:5000 --worker-class=uvicorn.workers.UvicornWorker "smartai.app:app"
