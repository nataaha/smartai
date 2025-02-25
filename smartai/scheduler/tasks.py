import asyncio
#from smartai.database.streaming import sink_kafka_duckdb
from smartai.scheduler.celery import scheduler
from smartai.database.stream_dhis2 import run_flow_http_opensearch

@scheduler.task(name="Streaming HTTP to Search Sink")
def run_pipeline_http_opensearch(verify_certs:bool = True):
    try:
        print("Start Streaming HTTP to OpenSearch Sink")
        run_flow_http_opensearch(verify_certs=verify_certs)
        print("End Streaming HTTP to OpenSearch Sink")
    except Exception as e:
        print(f"Task Error: {e}")


#@scheduler.task(name="Streaming to DuckDB Sink")
#def run_pipeline_duckdb():
    """Celery task to run Bytewax inside an async event loop."""
#    async def run_duckdb_sink_flow():
#        await asyncio.create_task(sink_kafka_duckdb(resource='dataElements'))

#    asyncio.run(run_duckdb_sink_flow())
