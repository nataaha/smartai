"""Standalone source-only pipeline: pushed records -> Kafka raw topic.

Use this when the Iceberg sink runs as a separate deployment. If you want the
source and the sink in one process, use
`smartai.connectors.sinks.lakehouse.create_ingest_app` instead.
"""

from __future__ import annotations

import logging
from typing import Optional

from quixstreams import Application
from quixstreams.sources.base.multiprocessing import multiprocessing

from smartai.connectors.pipelines.fastapi_source import FastAPISource, new_push_queue
from smartai.connectors.sink_config import BrokerSinkConfig
from smartai.core.settings import Settings, get_base_settings

logger = logging.getLogger(__name__)


def create_fastapi_source_app(
    push_queue: Optional["multiprocessing.Queue"] = None,
    config: Optional[BrokerSinkConfig] = None,
    *,
    settings: Optional[Settings] = None,
    source_name: str = "fastapi-route-source",
) -> tuple[Application, FastAPISource]:
    """Build the source-only Application and return it with its source.

    The caller keeps a reference to the source (or the queue it was built with) to
    push records in, and must call `app.run()` from the main thread of a process.
    """
    s = settings or get_base_settings()
    config = config or BrokerSinkConfig.from_settings(s)

    app = Application(
        broker_address=config.broker_address,
        consumer_group=config.app_id or "fastapi-source",
        auto_offset_reset=config.auto_offset_reset,
    )

    topic = app.topic(
        config.topic_name,
        key_serializer="bytes",
        value_serializer="json",
    )
    source = FastAPISource(
        name=source_name,
        push_queue=push_queue if push_queue is not None else new_push_queue(),
        key_field="device_id",
    )

    # A source-only Application produces straight to the topic; no dataframe needed.
    app.add_source(source, topic=topic)
    return app, source


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    app, _source = create_fastapi_source_app()
    app.run()


if __name__ == "__main__":
    main()
