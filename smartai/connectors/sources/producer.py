"""QuixStreams producer used by the FastAPI process.

QuixStreams' Application owns Kafka connection config; we reuse the same broker
settings the sink pipeline uses so topics line up. Producing is a sync call run
in a threadpool to avoid blocking the event loop.
"""
from __future__ import annotations

import asyncio

from quixstreams import Application

from smartai.core.settings import Settings
from smartai.server.lakehouse.schema import ImageCaptureRecord


class RecordProducer:
    def __init__(self, settings: Settings):
        self._settings = settings
        self._app = Application(broker_address=settings.kafka_broker)
        self._topic = self._app.topic(
            name=settings.kafka_topic_raw,
            key_serializer="bytes",
            value_serializer="json",
        )
        self._producer = self._app.get_producer()

    def _produce_sync(self, record: ImageCaptureRecord) -> None:
        msg = self._topic.serialize(
            key=record.kafka_key(),
            value=record.model_dump(mode="json"),
        )
        self._producer.produce(topic=self._topic.name, key=msg.key, value=msg.value)
        # flush ensures durability before we return 202 to the mobile client.
        self._producer.flush(timeout=10)

    async def produce(self, record: ImageCaptureRecord) -> None:
        await asyncio.to_thread(self._produce_sync, record)

    def close(self) -> None:
        if self._producer is None:
            return
        try:
            self._producer.flush(timeout=10)
        finally:
            self._producer = None
