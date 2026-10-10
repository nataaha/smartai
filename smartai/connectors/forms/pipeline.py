"""Form events: Kafka -> QuixStreams -> ClickHouse.

    forms.events ──▶ form_events

The FastAPI process publishes every form event (created, updated, submitted,
transitioned) to `forms.events`; this Application lands them in ClickHouse for
reporting. Run it as its own process: ``uv run python -m smartai.connectors.forms.pipeline``.
If ClickHouse is down the sink backs off and the events wait in Kafka.
"""

from __future__ import annotations

import logging
from typing import Optional

from quixstreams import Application

from smartai.connectors.forms.schema import EVENT_COLUMNS, event_row, events_table_ddl
from smartai.connectors.pipelines.clickhouse_sink import ClickHouseTableSink
from smartai.core.settings import Settings, get_base_settings

logger = logging.getLogger(__name__)

__all__ = ("create_forms_clickhouse_app",)


def create_forms_clickhouse_app(settings: Optional[Settings] = None) -> Application:
    """Consume the form events topic and land the events in ClickHouse."""
    s = settings or get_base_settings()
    forms = s.forms

    app = Application(
        broker_address=s.broker.servers,
        consumer_group=forms.consumer_group,
        auto_offset_reset=s.broker.auto_offset_reset,
        commit_interval=s.broker.flush_interval,
        commit_every=s.broker.batch_size,
    )
    events = app.topic(
        forms.events_topic,
        key_serializer="str",
        key_deserializer="str",
        value_serializer="json",
        value_deserializer="json",
    )
    sink = ClickHouseTableSink(
        table=forms.events_table,
        columns=EVENT_COLUMNS,
        ddl=events_table_ddl,
        row_builder=event_row,
        database=forms.database or s.clickhouse.database,
        app_settings=s,
    )
    app.dataframe(topic=events).sink(sink)
    return app


def main() -> None:
    """Run standalone: `uv run python -m smartai.connectors.forms.pipeline`."""
    logging.basicConfig(level=logging.INFO)
    create_forms_clickhouse_app().run()


if __name__ == "__main__":
    main()
