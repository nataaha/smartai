"""FHIR connections: Kafka -> QuixStreams -> ClickHouse.

    fhir.raw.resources ──normalise──┬─▶ fhir.rejected.resources       (malformed envelopes)
                                    └─dedup─┬─▶ connection_data       (clinical resources)
                                            └─▶ connection_metadata   (administrative ones)
                                                   └─ search_index ─▶ Typesense

The Temporal workflow (`FhirPullWorkflow`) publishes what each connection reads
to `fhir.raw.resources`; this always-on Application lands it in the tables every
connection shares. Run it as its own process:
``uv run python -m smartai.connectors.fhir.pipeline``.
"""

from __future__ import annotations

import logging
from typing import Any, Optional

from quixstreams import Application
from quixstreams.state import State

from smartai.connectors.fhir.schema import is_metadata, normalise
from smartai.connectors.pipelines.connection_sinks import data_sink, index_sink, metadata_sink
from smartai.core.settings import Settings, get_base_settings

logger = logging.getLogger(__name__)

__all__ = ("create_fhir_clickhouse_app", "is_new_version")


def is_new_version(row: dict[str, Any], state: State) -> bool:
    """Stateful filter (state scoped to the Kafka key: connection + resource):
    pass a resource only if its `meta.lastUpdated` is newer than the last one streamed."""
    version = row.get("last_updated")
    if not version:
        return True
    seen = state.get("v")
    # ISO timestamps of one format compare correctly as strings.
    if seen is not None and seen >= version:
        return False
    state.set("v", version)
    return True


def create_fhir_clickhouse_app(settings: Optional[Settings] = None) -> Application:
    """Consume the raw FHIR topic and land the resources in ClickHouse."""
    s = settings or get_base_settings()
    fhir = s.fhir
    app = Application(
        broker_address=s.broker.servers,
        consumer_group=fhir.consumer_group,
        auto_offset_reset=s.broker.auto_offset_reset,
        commit_interval=s.broker.flush_interval,
        commit_every=s.broker.batch_size,
    )

    def json_topic(name: str):
        return app.topic(
            name, key_serializer="str", key_deserializer="str", value_serializer="json", value_deserializer="json"
        )

    raw, rejected = json_topic(fhir.topic_raw), json_topic(fhir.topic_rejected)
    rows = app.dataframe(topic=raw).apply(normalise)
    rows.filter(lambda row: bool(row.get("reject_reason"))).to_topic(rejected)
    rows = rows.filter(lambda row: not row.get("reject_reason"))
    if fhir.dedup:
        rows = rows.filter(is_new_version, stateful=True)

    rows.filter(lambda row: not is_metadata(row)).sink(data_sink(s))
    metadata = rows.filter(is_metadata)
    metadata.sink(metadata_sink(s))
    if (search := index_sink(s)) is not None:
        metadata.filter(lambda row: bool(row.get("index"))).sink(search)
    return app


def main() -> None:
    """Run standalone: `uv run python -m smartai.connectors.fhir.pipeline`."""
    logging.basicConfig(level=logging.INFO)
    create_fhir_clickhouse_app().run()


if __name__ == "__main__":
    main()
