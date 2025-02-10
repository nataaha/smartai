
import os
import redis
from bytewax.inputs import FixedPartitionedSource, StatefulSourcePartition
from bytewax.connectors.kafka import operators as kop, KafkaSinkMessage
from bytewax import operators as op
from bytewax.dataflow import Dataflow
from bytewax.testing import TestingSource, run_main
import logging

from bytewax.outputs import DynamicSink, StatelessSinkPartition

from itertools import chain

from pymilvus import (
    connections,
    utility,
    FieldSchema, CollectionSchema, DataType,
    Collection,
)

from smartai.api.analytics import postEmbedding


logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

brokers = ["localhost:29092,localhost:39092,localhost:49092"]

def message(msg):
    return KafkaSinkMessage(f'{msg.get("key")}_{msg.get("date")}',msg.get("value"))

def input_source(msg,client=None,stream=True):
    if(stream):
        postEmbedding(client=client,embedding=msg)
    yield msg
    

def kafka_stream_bytewax(msg,client=None,stream=True):
    src = input_source(msg=msg,client=client,stream=stream)
    kafka_flow = Dataflow('VideoStream')
    kinp = op.input("kafka-in", kafka_flow, TestingSource(src))
    processed = op.map("map", kinp, message )
    kop.output("kafka-out", processed, brokers=brokers, topic="out-topic")
    #bytewax.run(kafka_flow)
    run_main(kafka_flow)
    
      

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
        self.collection.drop_index()
        self.collection.drop()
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
    
    