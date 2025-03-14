from typing import Any, Dict, List, Optional, Tuple
from smartai.auth.utils import ApiClient
from smartai.database.streaming import SinkKafka, sink_opensearch


def deduplicate(state: Any, item: Dict[str, Any]) -> Tuple[Any, Optional[Dict[str, Any]]]:
    tracked_id = item["trackedEntityInstance"]
    if tracked_id not in state:
        state.add(tracked_id)
        return state, item
    return state, None  # Ignore duplicate

async def run_flow_main() -> None:
    """
    Streams data from DHIS2's HTTP API to Kafka.

    This function is a scheduled task which runs periodically and streams data
    from the DHIS2 HTTP API to Kafka. The data is fetched from the API using
    the `ApiClient` and then written to Kafka using the `SinkKafka` function.

    :return: None
    """
    api_client = ApiClient()

    data = api_client.fetch_dhis2_stream(params={
        'source': 'dhis2',
        'resource': 'dataElements',
        'paging': 'false'
    })
    await SinkKafka(data=data, resource="dataElements", bulk=True)

    api_params = [
        {
            'source': 'dhis2',
            'resource': 'organisationUnits',
            'paging': 'false'
        },
        {
            'source': 'dhis2',
            'resource': 'categoryOptionCombos',
            'paging': 'false'
        }
    ]
    async for resource, response in api_client.fetch_multiple(api_params):
        if response is not None:
            await SinkKafka(data=response, resource=resource, bulk=True)
        else:
            print("No data to process.")

        
def run_flow_http_opensearch(verify_certs: bool=True):
    """
    Streams data from DHIS2's HTTP API to Kafka and OpenSearch.

    This function is a scheduled task which runs periodically and streams data
    from the DHIS2 HTTP API to Kafka and OpenSearch. The data is fetched from
    the API using the `ApiClient` and then written to Kafka and OpenSearch using
    the `SinkKafka` and `sink_opensearch` functions respectively.

    :return: None
    """
    sink_opensearch(resource="dataElements",verify_certs=verify_certs)
        

def run_flow():
    print("Scheduled task.")
    return None

#if __name__ == "__main__":
#    asyncio.run(run_flow_main())
