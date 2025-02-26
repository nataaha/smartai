import asyncio
from datetime import timedelta
import json
import uuid
import time
import os
from typing import Any, AsyncGenerator, Dict, Iterable, List, Optional, Union, AsyncIterable
import redis
from bytewax.inputs import FixedPartitionedSource, StatefulSourcePartition, batch_async
from bytewax.connectors.kafka import operators as kop, KafkaSinkMessage


import logging

from bytewax.outputs import DynamicSink, StatelessSinkPartition
from pydantic import BaseModel, Field
from itertools import chain

from pymilvus import (
    connections,
    utility,
    FieldSchema, CollectionSchema, DataType,
    Collection,
)
import quixstreams as qst
#from quixstreams.kafka import Producer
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
class StreamingTaskApp(BaseModel, Application):
    kafka_brokers: str = brokers
    consumer_group: str = "stream_demo"
    app: Any = None
    def get_app(self):
        try:
            if not self.app:
                self.app = Application(
                    broker_address=self.kafka_brokers,
                    consumer_group=self.consumer_group,
                    auto_offset_reset="earliest",
                    #on_message_processed=on_message_processed,
                    consumer_extra_config={"allow.auto.create.topics": "true"},
                )
            return self.app
        except Exception as e:
            print(f"Error when creating application: {e}")
            return None
    def get_topic(self):
        return self.app.topic.name
    def set_topic(self,topic="demo",**kwargs):
        return self.app.topic(topic, **kwargs)
    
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
        print(f"Stuck here")
        self._setup_signal_handlers()
        print(f"Stuck out here")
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

        self.setup_topics()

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

async def SinkKafka(data: AsyncGenerator[List[Any],None]=[], resource: str = 'dataValues'):  
    app = StreamingTaskApp(kafka_brokers=brokers, consumer_group="stream_demo")
    stream_app = app.get_app()
    topic = app.set_topic(f"dhis2-stream-{resource}")
    print(f"Sending events to topic: {topic.name}")
    with stream_app.get_producer() as producer:
    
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
    app = StreamingTaskApp(kafka_brokers=brokers, consumer_group="sink_stream_demo")
    from pathlib import Path
    db_path = Path("~/dhis2_data_v1.db").expanduser()
    duckdb_sink = DuckDBSink(
        database_path=db_path,
        table_name="dhis2_metadata",
        batch_size=50,

        schema={
            "timestamp": "TIMESTAMP",
            "doc_id": "TEXT",
            "doc_event": "TEXT",
            "doc_uuid": "TEXT"
        }
    )
    s_app = app.get_app()
    input_topic = app.set_topic(f"dhis2-stream-{resource}",value_deserializer="json")
    sdf = s_app.dataframe(topic=input_topic)
    sdf = sdf.update(lambda row: ingest_vectors(row))
    sdf.sink(duckdb_sink)
    s_app.run()

def sink_opensearch(resource: str = 'dataValues',verify_certs: bool =True):
    opensearch_sink = OpenSearchSink(
        index_name="dhis2_metadata_dataelement",
        batch_size=50,
        verify_certs=verify_certs
    )
    app = StreamingTaskApp(kafka_brokers=brokers, consumer_group="sink_opensearch_stream_demo")
    s_app = app.get_app()
    input_topic = app.set_topic(f"dhis2-stream-{resource}", value_deserializer="json")
    sdf = s_app.dataframe(topic=input_topic)

    try:
        sdf = sdf.update(lambda row: ingest_vectors(row))
        #sdf = sdf.update(lambda row: opensearch_sink.post_bulk(data=[row], key="doc_id"))
    except Exception as e:
        logger.error(f"Exception occurred while writing to opensearch: {e}")
    finally:
        opensearch_sink.close()
    
    #sdf.sink(opensearch_sink)
    try:
        print("Start")

        s_app.df_run()
        print("End")
    except Exception as e:
        logger.error(f"Exception occurred while running the app: {e}")
    print("Tasker running")

def ingest_vectors(row:Any):    
    print(f"row: {row}")
    return row


def message(msg):
    return KafkaSinkMessage(f'{msg.get("key")}_{msg.get("date")}',msg.get("value"))

def input_source(msg,client=None,stream=True):
    if(stream):
        postEmbedding(client=client,embedding=msg)
    yield msg      

class RedisPubSubPartition(StatefulSourcePartition):
    def __init__(self, redis_host, redis_port, redis_pass, channel):
        if not redis_pass:
            r = redis.Redis(host=redis_host, port=redis_port)
        else: 
            r = redis.Redis(host=redis_host, port=redis_port, password=redis_pass)
        self.pubsub = r.pubsub(ignore_subscribe_messages=True)
        self.pubsub.subscribe(channel)

    def next_batch(self, _sched):
        message = self.pubsub.get_message()
        if message is None:
            return []
        data = message['data']
        if isinstance(data, bytes):
            data = data.decode('utf-8')
        return [data]

    def snapshot(self):
        return None

    def close(self):
        self.pubsub.close()

class RedisPubSubSource(FixedPartitionedSource):
    def __init__(self):
        self.redis_host = os.getenv('REDIS_HOST', 'localhost')
        self.redis_port = int(os.getenv('REDIS_PORT', '6379'))
        self.redis_pass = os.getenv('REDIS_PASSWORD', None)
        self.channel_name = os.getenv('REDIS_CHANNEL_NAME', 'device_events')

    def list_parts(self):
        return ['single-part']

    def build_part(self, now, for_key, resume_state):
        return RedisPubSubPartition(
            self.redis_host,
            self.redis_port,
            self.redis_pass,
            self.channel_name,
        )


class _MilvusSink(StatelessSinkPartition):
    def __init__(self, collection, collection_name):
        self.collection = collection
        self._collection_name = collection_name

    def write_batch(self, documents):
        logger.info(f"Start inserting")
        self.collection.insert(list(chain.from_iterable(documents)))
        self.collection.flush()
        logger.info(f"Number of entities in Milvus: {self.collection.num_entities}")
        index = {
           "index_type": "IVF_FLAT",
           "metric_type": "L2",
           "params": {"nlist": 128},
        }
        logger.info("Start Creating index IVF_FLAT")
        self.collection.create_index("doc_embedding", index)

    def close(self) -> None:
        self.collection.release()
        #self.collection.drop_index()
        #self.collection.drop()
        return super().close()


            
class MilvusOutput(DynamicSink):
    def __init__(self, collection_name, schema, host="localhost", port="19530"):
        self.collection_name = collection_name
        connections.connect("default", host=host, port=port)
        logger.info(f"List connections: {connections.list_connections()}")

        if utility.has_collection(collection_name):
            collection = Collection(collection_name)
            collection.drop()
            logger.info(f"Drop collection: {collection_name}")

        self.collection = Collection(collection_name, schema)

    def build(self, worker_index, worker_count):
        return _MilvusSink(self.collection, self.collection_name)
    
    