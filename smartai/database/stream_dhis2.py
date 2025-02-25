import json
from typing import Any, Dict, List
from smartai.auth.utils import ApiClient
from smartai.database.streaming import SinkKafka, sink_opensearch
import asyncio

def deduplicate(state, item):
    tracked_id = item["trackedEntityInstance"]
    if tracked_id not in state:
        state.add(tracked_id)
        return state, item
    return state, None  # Ignore duplicates


async def run_flow_main():
    api_client = ApiClient()
    data = api_client.fetch_dhis2_stream(params={
            'source': 'dhis2',
            'resource': 'dataElements'
    })
    await SinkKafka(data=data, resource="dataElements")
    print("Processed successfully.")
    return None
        
def run_flow_http_opensearch(verify_certs: bool=True):
    """
    Streams data from DHIS2's HTTP API to Kafka and OpenSearch.

    This function is a scheduled task which runs periodically and streams data
    from the DHIS2 HTTP API to Kafka and OpenSearch. The data is fetched from
    the API using the `ApiClient` and then written to Kafka and OpenSearch using
    the `SinkKafka` and `sink_opensearch` functions respectively.

    :return: None
    """
    print("Streaming HTTP to Kafka Sink")
    sink_opensearch(resource="dataElements",verify_certs=verify_certs)
    print("Streaming HTTP to OpenSearch Sink")
    return None
        

def run_flow():
    print("Scheduled task.")
    return None

#if __name__ == "__main__":
#    asyncio.run(run_flow_main())
