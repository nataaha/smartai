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
    sink_opensearch(data=data, resource="dataElements")
    print("Processed successfully.")
        
def run_flow():
    print("Scheduled task.")

if __name__ == "__main__":
    asyncio.run(run_flow_main())
