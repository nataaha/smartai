import asyncio
import contextlib
from datetime import timedelta
import json
import uuid
import time
import os
from typing import Any, AsyncGenerator, Dict, Iterable, List, Optional, Union, AsyncIterable

import logging

from itertools import chain

from quixstreams.kafka import ConnectionConfig
from quixstreams import Application

from smartai.api.analytics import postEmbedding
from smartai.database.duckdb_sink import DuckDBSink
from smartai.database.opensearch_sink import OpenSearchSink
from smartai.database.opensearch_source import OpenSearchSource
from smartai.utils.query import AppIntegrationQueryRequest


logging.basicConfig(level=logging.WARN)
logger = logging.getLogger(__name__)

brokers = "localhost:9092"

# Define the consumer application and settings
class StreamingTaskApp(Application):    
    def __init__(self, *args, kafka_brokers: Optional[Union[str, ConnectionConfig]]= "localhost:9092",**kwargs):
        super().__init__(*args, **kwargs)
        self.kafka_brokers = kafka_brokers 
        if kafka_brokers:
            self.broker_address = kafka_brokers

    def set_topic(self,topic="demo",**kwargs):
        try:
            return self.topic(topic, **kwargs)
        except Exception as e:
            print(f"Failed to set topic: {e}")
    
    def df_run(self):
        """
        Start processing data from Kafka using provided `StreamingDataFrame`

        Once started, it can be safely terminated with a `SIGTERM` signal
        (like Kubernetes does) or a typical `KeyboardInterrupt` (`Ctrl+C`).


        Example Snippet:

        ```python
        from quixstreams import Application

        # Set up an `app = Application` and  `sdf = StreamingDataFrame`;
        # add some operations to `sdf` and then run everything.

        app = Application(broker_address='localhost:9092', consumer_group='group')
        topic = app.topic('test-topic')
        df = app.dataframe(topic)
        df.apply(lambda value, context: print('New message', value)

        app.df_run()
        ```
        """
        self._df_run()
    def _df_run(self):

        self._setup_signal_handlers()

        logger.info(
            f"Starting the Application with the config: "
            f'broker_address="{self._config.broker_address}" '
            f'consumer_group="{self._config.consumer_group}" '
            f'auto_offset_reset="{self._config.auto_offset_reset}" '
            f"commit_interval={self._config.commit_interval}s "
            f"commit_every={self._config.commit_every} "
            f'processing_guarantee="{self._config.processing_guarantee}"'
        )
        if self.is_quix_app:
            self._quix_runtime_init()
        # Fix HERE because validation fails
        #self.setup_topics()

        exit_stack = contextlib.ExitStack()
        exit_stack.enter_context(self._processing_context)
        exit_stack.enter_context(self._state_manager)
        exit_stack.enter_context(self._consumer)
        exit_stack.enter_context(self._source_manager)
        exit_stack.push(self._exception_handler)
        with exit_stack:
            # Subscribe to topics in Kafka and start polling
            if self._dataframe_registry.consumer_topics:
                self._run_dataframe()
            else:
                self._run_sources()

async def SinkKafka(data: AsyncGenerator[List[Any],None]=[], resource: str = 'dataValues', bulk: bool =False):  
    app = StreamingTaskApp(kafka_brokers=brokers, broker_address=brokers, consumer_group="stream_demo")
    topic = app.topic(f"dhis2-stream-{resource}")
    with app.get_producer() as producer:
        if(bulk):
            async for bulk_data in data:
                doc_uuid = str(uuid.uuid4())
                value = {
                    "timestamp": time.time_ns(),
                    "doc_uuid": doc_uuid,
                    "doc_resource": resource,
                    "doc_event": bulk_data
                }
                producer.produce(
                    topic= topic.name, 
                    headers=[("uuid", doc_uuid)],
                    key=doc_uuid,
                    value=json.dumps(value)
                )
        else:
            async for d in data:
                for index, event in d: 
                    doc_id = index
                    doc_key = f"A{'0'*(10-len(str(doc_id)))}-{doc_id}"
                    doc_uuid = str(uuid.uuid4())
                    value = {
                        "timestamp": time.time_ns(),
                        "doc_id": doc_id,
                        "doc_uuid": doc_uuid,
                        "doc_event": event,
                        **event
                    }
                    producer.produce(
                        topic= topic.name, 
                        headers=[("uuid", doc_uuid)],
                        key=doc_key,
                        value=json.dumps(value),
                    )

def sink_kafka_duckdb(resource: str = 'dataValues'):
    from pathlib import Path
    db_path = Path("~/dhis2_data_v1.db").expanduser()
    duckdb_sink = DuckDBSink(
        db_path=db_path,
        table_name="dhis2_metadata_dataelement",
        batch_size=50,
        schema={
            "timestamp": "TIMESTAMP",
            "doc_id": "TEXT",
            "doc_event": "TEXT",
            "doc_uuid": "TEXT"
        }
    )
    app = StreamingTaskApp(
        kafka_brokers=brokers,
        broker_address=brokers, 
        consumer_group="stream_demo",
        auto_offset_reset="earliest"
    )
    input_topic = app.set_topic(f"dhis2-stream-{resource}")
    sdf = app.dataframe(topic=input_topic)
    try:
        sdf.sink(duckdb_sink)
    except Exception as e:
        print(f"Sink failed: {e}")
    try:
        app.df_run()
    except Exception as e:
        print(f"Sink Run failed: {e}")

def sink_opensearch(resource: str = 'dataValues',verify_certs: bool =True):
    print(f"1")
    opensearch_sink = OpenSearchSink(
        index_name="dhis2_metadata_dataelement",
        batch_size=50,
        verify_certs=verify_certs
    )
    print(f"2")
    app = StreamingTaskApp(
        kafka_brokers=brokers, 
        broker_address=brokers, 
        consumer_group="stream_opensearch_demo",
        auto_offset_reset="earliest"
    )
    print(f"3")
    input_topic = app.set_topic(f"dhis2-stream-{resource}")
    print(f"4")
    sdf = app.dataframe(topic=input_topic)
    print(f"5")
    sdf = sdf.update(lambda row: ingest_vectors(row))
    """
    try:
        sdf = sdf.update(lambda row: opensearch_sink.post_bulk(data=[row], key="doc_id"))
    except Exception as e:
        logger.error(f"Exception occurred while writing to opensearch: {e}")"
    """
    #finally:
    #    opensearch_sink.close()
    try:
        sdf.sink(opensearch_sink)
    except Exception as e:
        logger.error(f"Exception occurred while running the app: {e}")
    try:
        app.df_run()
    except Exception as e:
        logger.error(f"Exception occurred while running the app: {e}")

def ingest_vectors(row:Any):   
    print(f"row::::",row) 
    return row


def message(msg):
    return f'{msg.get("key")}_{msg.get("date")}',msg.get("value")

def input_source(msg,client=None,stream=True):
    if(stream):
        postEmbedding(client=client,embedding=msg)
    yield msg      




    