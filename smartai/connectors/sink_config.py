from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, Field

from smartai.core.settings import Settings, get_base_settings


class MongoSinkConfig(BaseModel):
    broker_address: str = Field(default="localhost:9092")
    topic_name: str = Field(default="topic-mongodb-sink")

    mongodb_url: str = Field(default="mongodb://localhost:27017")
    mongodb_db: str = Field(default="my_mongodb")
    mongodb_collection: str = Field(default="people")

    app_id: Optional[str] = Field(default="quix-mongodb-sink")


class BrokerSinkConfig(BaseModel):
    """Kafka/QuixStreams wiring for a sink or source pipeline.

    `app_id` is used as the Kafka consumer group (QuixStreams has no
    `application_id` argument).
    """

    broker_address: str = Field(default="localhost:9092")
    topic_name: str = Field(default="observations.raw")
    out_topic_name: Optional[str] = Field(default=None)
    app_id: Optional[str] = Field(default="quix-kafka-stream-sink")
    auto_offset_reset: str = Field(default="earliest")

    # Iceberg destination.
    namespace: str = Field(default="bronze")
    table_name: str = Field(default="image_captures")

    # How often the Application commits (and therefore how often the sink flushes).
    commit_interval: float = Field(default=10.0)
    commit_every: int = Field(default=500)

    @classmethod
    def from_settings(
        cls,
        settings: Optional[Settings] = None,
        *,
        app_id: Optional[str] = None,
        table_name: Optional[str] = None,
    ) -> "BrokerSinkConfig":
        s = settings or get_base_settings()
        return cls(
            broker_address=s.broker.servers,
            topic_name=s.broker.topic_raw,
            app_id=app_id or s.broker.consumer_group,
            auto_offset_reset=s.broker.auto_offset_reset,
            namespace=s.iceberg.namespace,
            table_name=table_name or s.iceberg.capture_table,
            commit_interval=s.broker.flush_interval,
            commit_every=s.broker.batch_size,
        )
