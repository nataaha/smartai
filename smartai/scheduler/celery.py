from celery import Celery
from smartai.database.config import get_init_cache

cache_url, cache_conf = get_init_cache()

scheduler = Celery(
    'smartai_scheduler',
    broker=cache_url,
    backend= 'rpc://' if cache_conf.get('type') == 'ampq' else cache_url,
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
    task_send_sent_event = True,
    task_acks_late = True,
    worker_prefetch_multiplier = 1
)
scheduler.conf.task_routes = {
    'smartai.scheduler.tasks.run_pipeline_http_opensearch': {'queue': 'smartai'},
 #   'smartai.scheduler.tasks.run_pipeline_duckdb': {'queue': 'queue2'},
}

if __name__ == '__main__':
    scheduler.start()