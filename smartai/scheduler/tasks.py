import asyncio
from smartai.database.streaming import sink_kafka_duckdb
from smartai.scheduler.celery import scheduler
from smartai.database.stream_dhis2 import run_flow_http_opensearch

@scheduler.task
def run_bytewax_flow():
    """Celery task to run Bytewax inside an async event loop."""
    async def run_bytewax():
        await asyncio.create_task(sink_kafka_duckdb(resource='dataElements'))

    asyncio.run(run_bytewax())  # Run Bytewax in an event loop

@scheduler.task(name="Streaming HTTP to Search Sink")
def run_pipeline_http_opesearch():
    run_flow_http_opensearch()
