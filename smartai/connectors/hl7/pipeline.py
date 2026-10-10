"""HL7 v2 connections: Kafka -> QuixStreams -> ClickHouse.

    hl7.raw.messages ──parse──┬─▶ hl7.rejected.messages     (unparsable)
                              ├─▶ connection_data          (messages, OBX results)
                              └─▶ connection_metadata      (patients from PID)
                                     └─ search_index ─▶ Typesense

The MLLP listener (`smartai.connectors.hl7.listener`) puts every accepted message
on `hl7.raw.messages`; this always-on Application lands it in the tables every
connection shares. A message sent twice (same control id) collapses onto one row
in ClickHouse. Run it as its own process:
``uv run python -m smartai.connectors.hl7.pipeline``.
"""

from __future__ import annotations

import logging
from typing import Optional

from quixstreams import Application

from smartai.connectors.hl7.schema import is_metadata, normalise
from smartai.connectors.pipelines.connection_sinks import data_sink, index_sink, metadata_sink
from smartai.core.settings import Settings, get_base_settings

logger = logging.getLogger(__name__)

__all__ = ("create_hl7_clickhouse_app",)


def create_hl7_clickhouse_app(settings: Optional[Settings] = None) -> Application:
    """Consume the raw HL7 topic and land the parsed messages in ClickHouse."""
    s = settings or get_base_settings()
    hl7 = s.hl7
    app = Application(
        broker_address=s.broker.servers,
        consumer_group=hl7.consumer_group,
        auto_offset_reset=s.broker.auto_offset_reset,
        commit_interval=s.broker.flush_interval,
        commit_every=s.broker.batch_size,
    )

    def json_topic(name: str):
        return app.topic(
            name, key_serializer="str", key_deserializer="str", value_serializer="json", value_deserializer="json"
        )

    raw, rejected = json_topic(hl7.topic_raw), json_topic(hl7.topic_rejected)
    rows = app.dataframe(topic=raw).apply(normalise, expand=True)
    rows.filter(lambda row: bool(row.get("reject_reason"))).to_topic(rejected)
    rows = rows.filter(lambda row: not row.get("reject_reason"))
    rows.filter(lambda row: not is_metadata(row)).sink(data_sink(s))
    metadata = rows.filter(is_metadata)
    metadata.sink(metadata_sink(s))
    if (search := index_sink(s)) is not None:
        metadata.filter(lambda row: bool(row.get("index"))).sink(search)
    return app


def main() -> None:
    """Run standalone: `uv run python -m smartai.connectors.hl7.pipeline`."""
    logging.basicConfig(level=logging.INFO)
    create_hl7_clickhouse_app().run()


if __name__ == "__main__":
    main()
