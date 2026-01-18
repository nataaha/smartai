import asyncio
#from smartai.database.streaming import sink_kafka_duckdb
from smartai.connection.mongodb_manager import MongoDBManager
from smartai.database.streaming import sink_kafka_duckdb
from smartai.scheduler.celery import scheduler
from smartai.database.stream_dhis2 import run_flow_http_opensearch

mongo: MongoDBManager | None = None

async def get_celery_mongo() -> MongoDBManager:
    global mongo
    if mongo is None:
        mongo = MongoDBManager()
        await mongo.connect()
    return mongo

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
"""
@scheduler.task(name="save_task")
def process_data(payload):
    async def _run():
        mongo = await get_celery_mongo()
        from smartai.server.alkuistore.schemas import AlkuistoreModel
        await AlkuistoreModel(**order_data).insert()
    asyncio.run(_run())
"""