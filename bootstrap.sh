#!/usr/bin/env bash
echo "Installing python packages"
pip install --cache-dir /pip-cache -r requirements.txt --use-feature=fast-deps
echo "Cleaning up python cache"
if [[ -n "$PURGE_CACHE" ]]; then
  echo "PURGE_CACHE is set. Purging pip cache..."
  pip cache purge
else
  echo "PURGE_CACHE is not set. Skipping cache purge."
fi
echo "Starting the scheduler"
echo "====================================="

pkill -9 -f "smartai.scheduler worker" && pkill -9 -f "celery"
celery -A smartai.scheduler worker --queues=smartai --loglevel=INFO --pool=eventlet &

echo "##################"
echo "Starting the application"
echo "====================================="
#nohup gunicorn --proxy-protocol --forwarded-allow-ips=* --workers=1 --timeout=3600 --bind=0.0.0.0:5000 --worker-class=uvicorn.workers.UvicornWorker "smartai.app:app" > ~/gunicorn-smartai.log 2>&1 &

# Testing Command
gunicorn --proxy-protocol --forwarded-allow-ips=* --workers=1 --timeout=3600 --bind=0.0.0.0:5000 --worker-class=uvicorn.workers.UvicornWorker "smartai.app:app"
