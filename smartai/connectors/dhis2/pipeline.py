"""The always-on half of the DHIS2 pipeline: Kafka -> QuixStreams -> ClickHouse.

Temporal schedules the finite fetches that fill the raw topics; this Application
just keeps consuming them::

    dhis2.raw.data ──normalise──validate──dedup──▶ dhis2.clean.data ──▶ connection_data
                                  └─ invalid ───▶ dhis2.rejected.data
    dhis2.raw.metadata ──normalise──────────────────────────────────▶ connection_metadata
                                                   └─ search_index ─▶ Typesense

Rows land in the tables every connection shares (`smartai.connectors.tables`);
the `dhis2_*` views over them are created with the tables.

Run it as its own deployment: ``uv run python -m smartai.connectors.dhis2.pipeline``. If
ClickHouse is down the sink backs off and the records wait in Kafka.
"""

from __future__ import annotations

import logging
from typing import Any, Optional

from quixstreams import Application, State

from smartai.connectors.dhis2.schema import normalise_data, normalise_metadata
from smartai.connectors.pipelines.connection_sinks import data_sink, index_sink, metadata_sink
from smartai.core.settings import Settings, get_base_settings

logger = logging.getLogger(__name__)

__all__ = ("create_dhis2_clickhouse_app", "is_new_version")


def is_new_version(row: dict[str, Any], state: State) -> bool:
    """Stateful filter: pass a row only if it is newer than the last one streamed.

    State is scoped to the Kafka key (the record's natural id); an event's rows
    share a key, so each data element (`item_id`) is tracked under its own entry. Overlapping
    windows re-read records that have not changed — those stop here.
    """
    version = row.get("last_updated")
    if not version:
        return True
    entry = f"v:{row.get('item_id') or ''}"
    seen = state.get(entry)
    # ISO timestamps of one format compare correctly as strings.
    if seen is not None and seen >= version:
        return False
    state.set(entry, version)
    return True


def create_dhis2_clickhouse_app(settings: Optional[Settings] = None) -> Application:
    """Consume the raw DHIS2 topics and land clean rows in ClickHouse."""
    s = settings or get_base_settings()
    dhis2 = s.dhis2

    app = Application(
        broker_address=s.broker.servers,
        consumer_group=dhis2.consumer_group,
        auto_offset_reset=s.broker.auto_offset_reset,
        commit_interval=s.broker.flush_interval,
        commit_every=s.broker.batch_size,
    )
    json_topic = dict(
        key_serializer="str", key_deserializer="str", value_serializer="json", value_deserializer="json"
    )
    raw_data = app.topic(dhis2.topic_raw_data, **json_topic)
    raw_metadata = app.topic(dhis2.topic_raw_metadata, **json_topic)
    clean = app.topic(dhis2.topic_clean, **json_topic)
    rejected = app.topic(dhis2.topic_rejected, **json_topic)

    # Facts: one raw record may become several rows (an event's data values).
    rows = app.dataframe(topic=raw_data).apply(normalise_data, expand=True)
    rows.filter(lambda row: bool(row.get("reject_reason"))).to_topic(rejected)
    facts = rows.filter(lambda row: not row.get("reject_reason"))
    if dhis2.dedup:
        facts = facts.filter(is_new_version, stateful=True)
    facts.to_topic(clean).sink(data_sink(s))

    metadata = app.dataframe(topic=raw_metadata).apply(normalise_metadata)
    metadata = metadata.filter(lambda row: row is not None)
    metadata.sink(metadata_sink(s))
    if (search := index_sink(s)) is not None:
        metadata.filter(lambda row: bool(row.get("index"))).sink(search)
    return app


def main() -> None:
    """Run standalone: `uv run python -m smartai.connectors.dhis2.pipeline`."""
    logging.basicConfig(level=logging.INFO)
    create_dhis2_clickhouse_app().run()


if __name__ == "__main__":
    main()
