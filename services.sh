#!/usr/bin/env bash
gunicorn --workers=1 --timeout=3600 --bind=0.0.0.0:5000 --worker-class=uvicorn.workers.UvicornWorker "smartai.app:app"