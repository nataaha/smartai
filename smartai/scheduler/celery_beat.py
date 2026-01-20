from celery.schedules import crontab
from smartai import scheduler

scheduler.conf.beat_schedule = {
    "run-pipeline-mongodb-sink": {
        "task": "smartai.tasks.run_pipeline_mongodb_sink",
        "schedule": crontab(minute=0, hour="*/6"),  # every 6 hours
    }
}
