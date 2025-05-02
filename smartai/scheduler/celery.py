from celery import Celery
from smartai.database.config import get_init_cache

cache_conf = get_init_cache()
if cache_conf is None:
    raise Exception("Cache configuration not found")

scheduler = Celery('smartai_scheduler',
    broker=f"redis://{cache_conf['host']}:{cache_conf['port']}/0",
    backend=f"redis://{cache_conf['host']}:{cache_conf['port']}/0",
    include=['smartai.scheduler.tasks'],
    broker_connection_retry_on_startup = True,
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
)

# Optional configuration, see the application user guide.
scheduler.conf.update(
    result_expires=3600,
    worker_send_task_events = True,
    task_send_sent_event = True
)
scheduler.conf.task_routes = {
    'smartai.scheduler.tasks.run_pipeline_http_opensearch': {'queue': 'smartai'},
 #   'smartai.scheduler.tasks.run_pipeline_duckdb': {'queue': 'queue2'},
}

if __name__ == '__main__':
    scheduler.start()