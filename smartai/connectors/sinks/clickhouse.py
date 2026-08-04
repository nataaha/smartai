from quixstreams import Application
from smartai.connectors.pipelines.clickhouse_sink import ClickHouseSink
from smartai.connectors.sink_config import BrokerSinkConfig


def create_quix_clickhouse_app(config: BrokerSinkConfig) -> Application:
    app = Application(
        broker_address=config.broker_address,
        # QuixStreams has no `application_id`; the app id is the consumer group.
        consumer_group=config.app_id,
    )

    topic = app.topic(config.topic_name)

    clickhouse_sink =ClickHouseSink()

    sdf = app.dataframe(topic=topic)
    sdf.sink(clickhouse_sink)

    return app