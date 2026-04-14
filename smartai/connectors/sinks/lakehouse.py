from quixstreams import Application
from iceberg_sink import IcebergBatchingSink
from pyiceberg.catalog.rest import RestCatalog
import os

from smartai.connectors.pipelines.lakehouse_sink import ExactlyOnceIcebergSink
from smartai.connectors.sink_config import BrokerSinkConfig
from smartai.core.settings import Settings
settings = Settings()

catalog_props: dict[str, str] = {
    "uri": settings.iceberg_catalog_uri,
    "warehouse": settings.iceberg_warehouse,
    "s3.access-key-id": settings.aws_access_key_id,
    "s3.secret-access-key": settings.aws_secret_access_key,
    "s3.region": settings.aws_region,
}
if settings.gravitino_metalake:
    catalog_props["gravitino.metalake"] = settings.gravitino_metalake

catalog = RestCatalog("rest", **catalog_props)


def create_lakehouse_app(config: BrokerSinkConfig) -> Application:
    app = Application(
        broker_address=config.broker_address,
        application_id=config.app_id,
        consumer_group="iceberg-sink",
    )

    topic = app.topic(config.topic_name or "observations.raw", value_deserializer="json")

    sink = IcebergBatchingSink(
        catalog=catalog,
        namespace="bronze",
        table_name="observations",
        batch_size=500,
        flush_interval=10,
    )

    sdf = app.dataframe(topic)
    sdf.sink(sink)

    #    app.run()
    return app

def create_lakehouse_exactly_once_app(config: BrokerSinkConfig) -> Application:
    app = Application(
        broker_address=config.broker_address,
        application_id=config.app_id,
        consumer_group="iceberg-exactly-once",
        auto_offset_reset="earliest",
    )

    topic = app.topic("observations.raw", value_deserializer="json")

    sink = ExactlyOnceIcebergSink(
        catalog=catalog,
        namespace="bronze",
        table_name="observations",
    )

    sdf = app.dataframe(topic)
    sdf.sink(sink)

    app.run()
    return app