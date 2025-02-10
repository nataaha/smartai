import json
from typing import Any, Dict, List
import bytewax.dataflow as df
import bytewax.operators as op
from bytewax.testing import run_main
from smartai.auth.utils import get_dhis2_auth_session
from smartai.utils.query import AppIntegrationQueryRequest
from bytewax.connectors.kafka import KafkaSinkMessage

flow = df.Dataflow()

def send_to_kafka(topic: str, key: str, value: dict) -> KafkaSinkMessage:
    """Send a message to Kafka with a key and value.

    Args:
        topic (str): The Kafka topic to send the message to.
        key (str): The key for the message.
        value (dict): The value for the message.

    Returns:
        KafkaSinkMessage: The message sent to Kafka.
    """
    return KafkaSinkMessage(key=str(key), value=json.dumps(value), topic=topic)

async def fetch_dhis2_stream(
    params: AppIntegrationQueryRequest,
) -> List[Dict[str, Any]]:
    """Fetch tracked entity instances from a DHIS2 server.

    Args:
        params (AppIntegrationQueryRequest): The parameters for the request.
            The source and resource are required, and the query parameters
            will be passed to the DHIS2 API.

    Returns:
        List[Dict[str, Any]]: A list of dictionaries, each representing a
            tracked entity instance. The structure of the dictionaries is
            determined by the DHIS2 API.
    """
    query_params = {key: value for key, value in params.items() if key not in ["source", "resource"]}
    async with await get_dhis2_auth_session(params=params) as (session, url):
        response = await session.get(
            f"{url}/api/{params.resource}", params=query_params
        )
        if response.status_code == 200:
            return response.json().get("trackedEntityInstances", [])
        else:
            return []

op.input("dhis2_source", flow, df.EmitOnce(fetch_dhis2_stream()))

def deduplicate(state, item):
    tracked_id = item["trackedEntityInstance"]
    if tracked_id not in state:
        state.add(tracked_id)
        return state, item
    return state, None  # Ignore duplicates

stateful_set = op.stateful_map("deduplicate", flow, set, deduplicate)
unique_data = op.filter("filter_none", stateful_set, lambda x: x is not None)

op.sink("to_kafka", unique_data, lambda x: send_to_kafka("dhis2_stream", x["trackedEntityInstance"], x))

run_main(flow)
