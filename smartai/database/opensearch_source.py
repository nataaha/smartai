import asyncio
import logging
import time
from typing import Any, AsyncIterable, Iterable, Optional, Union
from pydantic import BaseModel, ConfigDict

from quixstreams.sources import Source
from smartai.database.opensearch_sink import OpenSearchSink

logger = logging.getLogger(__name__)

class OpenSearchSource(Source):
    """
    What a Source is:
    A Quix Streams Source enables Applications to read data from something other than a Kafka topic.
    Basically, this generates JSON data that the StreamingDataFrame consumes directly.
    This simplifies the example by not having to run both a producer and Application.

    What it does:
    Generates events for consumption by the `StreamingDataFrame`.
    """
    
    def __init__(
        self,
        data: Optional[Union[Iterable[Any], AsyncIterable[Any]]] = None,
        opensearch_sink: Any = None,
        name: Optional[str] = None,
        shutdown_timeout: float = 30,
    ):
        self.data = data
        self.opensearch_sink = opensearch_sink
        super().__init__(
            name=name, shutdown_timeout=shutdown_timeout
        )
    async def get_data(self):
        print("Test1")
        self.opensearch_sink = OpenSearchSink(
            index_name="dhis2_metadata_dataelement",
        )
        # self.opensearch_sink.client = await self.opensearch_sink.get_client()
        print(f"Getting data for opensearch")
        try:
            return await self.opensearch_sink.post_bulk(data=self.data)
        except Exception as e:
            logger.error(f"Error when reading data from opensearch: {e}")

    def run(self):
        print(f"Running Producing review")
        for cid, value in enumerate(asyncio.run(self.get_data())):
            if value:
                event = self.serialize(key=f"AAA-{cid}", value=value)
                logger.info(f"producing review for {event.key}: {event.value}")
                self.produce(key=event.key, value=event.value)
                time.sleep(1)  # just to make things easier to follow along
        logger.info("Processed all data")
