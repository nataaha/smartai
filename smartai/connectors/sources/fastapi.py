from quixstreams import Application
from smartai.connectors.pipelines.fastapi_source import FastAPISource
from smartai.connectors.sink_config import BrokerSinkConfig



def create_fastapi_source_app(config: BrokerSinkConfig) -> Application:
    app = Application(
        broker_address=config.broker_address,
        application_id=config.app_id,
        consumer_group="iceberg-exactly-once",
        auto_offset_reset="earliest",
    )

    topic = app.topic("observations.raw", value_serializer="json")

    source = FastAPISource(name="FastApiRouteSource")

    sdf = app.dataframe(source=source)
    sdf.to_topic(topic)

    app.run()
    return app