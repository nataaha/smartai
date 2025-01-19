#!/usr/bin/env bash
echo "Installing python packages"
pip install -r requirements.txt
echo "Cleaning up python cache"
pip cache purge
echo "Starting the application"
echo "====================================="
gunicorn --proxy-protocol --forwarded-allow-ips=* --workers=1 --timeout=3600 --bind=0.0.0.0:5000 --worker-class=uvicorn.workers.UvicornWorker "smartai.app:app"