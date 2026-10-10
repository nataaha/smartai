"""HTTP pull connections: Kafka -> QuixStreams -> ClickHouse.

    http.raw.records ──normalise──┬─▶ http.rejected.records       (malformed envelopes)
                                  └─dedup─┬─▶ connection_data      (target: data)
                                          └─▶ connection_metadata  (target: metadata)
                                                 └─ search_index ─▶ Typesense

The Temporal workflow (`smartai.orchestration`) publishes what each connection
pulls to `http.raw.records`; this always-on Application lands it in the tables
every connection shares (`smartai.connectors.tables`). Run it as its own
process: ``uv run python -m smartai.connectors.http.pipeline``. If ClickHouse is
down the sinks back off and the records wait in Kafka.
"""

from __future__ import annotations

import logging
from typing import Any, Optional

from quixstreams import Application
from quixstreams.state import State

from smartai.connectors.http.schema import data_values, is_metadata, metadata_values, normalise
from smartai.connectors.pipelines.connection_sinks import data_sink, index_sink, metadata_sink
from smartai.core.settings import Settings, get_base_settings

logger = logging.getLogger(__name__)

__all__ = ("create_http_clickhouse_app", "is_new_version")


def is_new_version(message: dict[str, Any], state: State) -> bool:
    """Stateful filter (state scoped to the Kafka key, i.e. connection + record):
    pass a record only if its version differs from the last one streamed."""
    version = message.get("version")
    if not version:
        return True
    if state.get("v") == version:
        return False
    state.set("v", version)
    return True


def create_http_clickhouse_app(settings: Optional[Settings] = None) -> Application:
    """Consume the raw HTTP records topic and land the records in ClickHouse."""
    s = settings or get_base_settings()
    http = s.http_connectors

    app = Application(
        broker_address=s.broker.servers,
        consumer_group=http.consumer_group,
        auto_offset_reset=s.broker.auto_offset_reset,
        commit_interval=s.broker.flush_interval,
        commit_every=s.broker.batch_size,
    )

    def json_topic(name: str):
        return app.topic(
            name,
            key_serializer="str",
            key_deserializer="str",
            value_serializer="json",
            value_deserializer="json",
        )

    raw, rejected = json_topic(http.topic_raw), json_topic(http.topic_rejected)

    messages = app.dataframe(topic=raw).apply(normalise)
    messages.filter(lambda m: bool(m.get("reject_reason"))).to_topic(rejected)
    records = messages.filter(lambda m: not m.get("reject_reason"))
    if http.dedup:
        records = records.filter(is_new_version, stateful=True)

    records.filter(lambda m: not is_metadata(m)).apply(data_values).sink(data_sink(s))
    metadata = records.filter(is_metadata).apply(metadata_values)
    metadata.sink(metadata_sink(s))
    if (search := index_sink(s)) is not None:
        metadata.filter(lambda row: bool(row.get("index"))).sink(search)
    return app


def main() -> None:
    """Run standalone: `uv run python -m smartai.connectors.http.pipeline`."""
    logging.basicConfig(level=logging.INFO)
    create_http_clickhouse_app().run()


if __name__ == "__main__":
    main()
