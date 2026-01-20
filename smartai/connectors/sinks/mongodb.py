from quixstreams import Application
from quixstreams.sinks.community.mongodb import MongoDBSink
from smartai.connectors.mongodb_sink_config import MongoSinkConfig


def create_quix_mongodb_app(config: MongoSinkConfig) -> Application:
    app = Application(
        broker_address=config.broker_address,
        application_id=config.app_id,
    )

    topic = app.topic(config.topic_name)

    mongodb_sink = MongoDBSink(
        url=config.mongodb_url,
        db=config.mongodb_db,
        collection=config.mongodb_collection,
    )

    sdf = app.dataframe(topic=topic)
    sdf.sink(mongodb_sink)

    return app
