from pydantic import BaseModel, Field
from typing import Optional


class MongoSinkConfig(BaseModel):
    broker_address: str = Field(default="localhost:9092")
    topic_name: str = Field(default="topic-name")

    mongodb_url: str = Field(default="mongodb://localhost:27017")
    mongodb_db: str = Field(default="my_mongodb")
    mongodb_collection: str = Field(default="people")

    app_id: Optional[str] = Field(default="quix-mongodb-sink")

class BrokerSinkConfig(BaseModel):
    broker_address: str = Field(default="localhost:9092")
    topic_name: str = Field(default="topic-name")
    out_topic_name: Optional[str] = Field(default="out-topic-name")
    app_id: Optional[str] = Field(default="quix-kafka-stream-sink")