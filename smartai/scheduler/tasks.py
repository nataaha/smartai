import asyncio
#from smartai.database.streaming import sink_kafka_duckdb
#from smartai.connection.mongodb_manager import MongoDBManager
from smartai.connectors.mongodb_sink_config import MongoSinkConfig
from smartai.connectors.sinks.clickhouse import BrokerSinkConfig, create_quix_clickhouse_app
from smartai.connectors.sinks.mongodb import create_quix_mongodb_app
from smartai.database.streaming import sink_kafka_duckdb
from smartai.scheduler.celery import scheduler
from smartai.database.stream_dhis2 import run_flow_http_opensearch
import logging

logger = logging.getLogger(__name__)



@scheduler.task(name="smartai.database.stream_dhis2.run_flow_http_opensearch")
def run_pipeline_http_opensearch(verify_certs:bool = True):
    try:
        run_flow_http_opensearch(verify_certs=verify_certs)
    except Exception as e:
        print(f"Task error: {e}")


@scheduler.task(name="smartai.database.streaming.sink_kafka_duckdb")
def run_pipeline_duckdb():
    """Celery task to run Bytewax inside an async event loop."""
    try:
        sink_kafka_duckdb(resource='dataElements')
    except Exception as e:
        print(f"DuckDB Sink Task error: {e}")

@scheduler.task(bind=True, autoretry_for=(Exception,), retry_backoff=30, retry_kwargs={"max_retries": 5})
def run_pipeline_mongodb_sink():
    """
    Celery-managed Quix Streams job
    """
    config = MongoSinkConfig()  # can be loaded from env / vault
    app = create_quix_mongodb_app(config)

    logger.info("Starting Quix Streams MongoDB sink")
    app.run()

@scheduler.task(bind=True, autoretry_for=(Exception,), retry_backoff=30, retry_kwargs={"max_retries": 5})
def run_pipeline_clickhouse_sink():
    """
    Celery-managed Quix Streams job
    """
    config = BrokerSinkConfig()  # can be loaded from env / vault
    app = create_quix_clickhouse_app(config)

    logger.info("Starting Quix Streams Clickhouse sink")
    app.run()

"""
mongo: MongoDBManager | None = None

async def get_celery_mongo() -> MongoDBManager:
    global mongo
    if mongo is None:
        mongo = MongoDBManager()
        await mongo.connect()
    return mongo

@scheduler.task(name="save_task")
def process_data(payload):
    async def _run():
        mongo = await get_celery_mongo()
        from smartai.server.alkuistore.schemas import AlkuistoreModel
        await AlkuistoreModel(**order_data).insert()
    asyncio.run(_run())
"""