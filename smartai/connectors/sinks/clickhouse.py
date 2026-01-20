from quixstreams import Application
from smartai.connectors.pipelines.clickhouse_sink import ClickHouseSink

from pydantic import BaseModel, Field
from typing import Optional


class BrokerSinkConfig(BaseModel):
    broker_address: str = Field(default="localhost:9092")
    topic_name: str = Field(default="topic-name")
    out_topic_name: Optional[str] = Field(default="out-topic-name")
    app_id: Optional[str] = Field(default="quix-kafka-stream-sink")

def create_quix_clickhouse_app(config: BrokerSinkConfig) -> Application:
    app = Application(
        broker_address=config.broker_address,
        application_id=config.app_id,
    )

    topic = app.topic(config.topic_name)

    clickhouse_sink =ClickHouseSink()

    sdf = app.dataframe(topic=topic)
    sdf.sink(clickhouse_sink)

    return app