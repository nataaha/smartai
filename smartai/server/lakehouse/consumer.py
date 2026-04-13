"""
QuixStreams long-running Kafka consumer — writes micro-batches to Apache Iceberg.

Architecture:
  FastAPI → Kafka topic "observations.raw"
      → QuixStreams consumer (this file)
          → PyIceberg append (Bronze layer)

Run:
    python consumer.py

The process stays alive indefinitely, committing Kafka offsets only AFTER
each Iceberg snapshot succeeds (at-least-once delivery guarantee).
"""

from __future__ import annotations

import logging
import os
import signal
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import pyarrow as pa
from pyiceberg.catalog.rest import RestCatalog
from pyiceberg.exceptions import NoSuchTableError
from pyiceberg.partitioning import PartitionField, PartitionSpec
from pyiceberg.schema import Schema
from pyiceberg.transforms import DayTransform
from pyiceberg.types import (
    DoubleType,
    LongType,
    NestedField,
    StringType,
    TimestampType,
)
from quixstreams import Application

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s — %(message)s",
    datefmt="%Y-%m-%dT%H:%M:%S",
)
log = logging.getLogger("observations-consumer")


# ── Configuration (all from environment variables) ────────────────────────────

KAFKA_BROKER          = os.environ["KAFKA_BROKER"]           # e.g. localhost:9092
KAFKA_TOPIC           = os.environ.get("KAFKA_TOPIC", "observations.raw")
KAFKA_CONSUMER_GROUP  = os.environ.get("KAFKA_CONSUMER_GROUP", "iceberg-bronze-writer")

ICEBERG_CATALOG_URI   = os.environ["ICEBERG_CATALOG_URI"]    # Gravitino REST endpoint
ICEBERG_WAREHOUSE     = os.environ["ICEBERG_WAREHOUSE"]      # s3://bucket/warehouse
ICEBERG_NAMESPACE     = os.environ.get("ICEBERG_NAMESPACE", "bronze")
ICEBERG_TABLE         = os.environ.get("ICEBERG_TABLE", "observations")

AWS_ACCESS_KEY_ID     = os.environ["AWS_ACCESS_KEY_ID"]
AWS_SECRET_ACCESS_KEY = os.environ["AWS_SECRET_ACCESS_KEY"]
AWS_REGION            = os.environ.get("AWS_REGION", "us-east-1")

# Micro-batch tuning
BATCH_SIZE_MAX        = int(os.environ.get("BATCH_SIZE_MAX", "500"))   # flush at N records
BATCH_TIMEOUT_SECS    = float(os.environ.get("BATCH_TIMEOUT_SECS", "10"))  # flush every N secs


# ── Iceberg schema (mirrors FastAPI's ObservationRecord) ─────────────────────

OBSERVATION_SCHEMA = Schema(
    NestedField(1,  "id",          StringType(),    required=True),
    NestedField(2,  "name",        StringType(),    required=True),
    NestedField(3,  "count",       LongType(),      required=False),
    NestedField(4,  "lat",         DoubleType(),    required=False),
    NestedField(5,  "long",        DoubleType(),    required=False),
    NestedField(6,  "image_path",  StringType(),    required=False),
    NestedField(7,  "comments",    StringType(),    required=False),
    NestedField(8,  "ingested_at", TimestampType(), required=True),
)

PARTITION_SPEC = PartitionSpec(
    PartitionField(
        source_id=8, field_id=1000,
        transform=DayTransform(), name="ingested_day",
    )
)


# ── Iceberg catalog helper ────────────────────────────────────────────────────

def build_catalog() -> RestCatalog:
    return RestCatalog(
        "rest",
        **{
            "uri": ICEBERG_CATALOG_URI,
            "warehouse": ICEBERG_WAREHOUSE,
            "s3.access-key-id": AWS_ACCESS_KEY_ID,
            "s3.secret-access-key": AWS_SECRET_ACCESS_KEY,
            "s3.region": AWS_REGION,
        },
    )


def ensure_table(catalog: RestCatalog) -> None:
    identifier = (ICEBERG_NAMESPACE, ICEBERG_TABLE)
    try:
        catalog.load_table(identifier)
        log.info("Iceberg table %s.%s found.", ICEBERG_NAMESPACE, ICEBERG_TABLE)
    except NoSuchTableError:
        log.info("Creating Iceberg table %s.%s …", ICEBERG_NAMESPACE, ICEBERG_TABLE)
        catalog.create_namespace_if_not_exists(ICEBERG_NAMESPACE)
        catalog.create_table(
            identifier=identifier,
            schema=OBSERVATION_SCHEMA,
            partition_spec=PARTITION_SPEC,
            location=f"{ICEBERG_WAREHOUSE}/{ICEBERG_NAMESPACE}/{ICEBERG_TABLE}",
        )


# ── Micro-batch buffer ────────────────────────────────────────────────────────

@dataclass
class MicroBatch:
    records: list[dict[str, Any]] = field(default_factory=list)
    opened_at: float = field(default_factory=time.monotonic)

    @property
    def size(self) -> int:
        return len(self.records)

    @property
    def age_secs(self) -> float:
        return time.monotonic() - self.opened_at

    def should_flush(self) -> bool:
        return self.size >= BATCH_SIZE_MAX or self.age_secs >= BATCH_TIMEOUT_SECS

    def to_arrow(self) -> pa.Table:
        return pa.table(
            {
                "id":          pa.array([r.get("id")          for r in self.records], type=pa.string()),
                "name":        pa.array([r.get("name")        for r in self.records], type=pa.string()),
                "count":       pa.array([r.get("count")       for r in self.records], type=pa.int64()),
                "lat":         pa.array([r.get("lat")         for r in self.records], type=pa.float64()),
                "long":        pa.array([r.get("long")        for r in self.records], type=pa.float64()),
                "image_path":  pa.array([r.get("image_path")  for r in self.records], type=pa.string()),
                "comments":    pa.array([r.get("comments")    for r in self.records], type=pa.string()),
                "ingested_at": pa.array(
                    [
                        datetime.fromisoformat(r["ingested_at"]).replace(tzinfo=None)
                        if isinstance(r.get("ingested_at"), str)
                        else datetime.now(timezone.utc).replace(tzinfo=None)
                        for r in self.records
                    ],
                    type=pa.timestamp("us"),
                ),
            }
        )


# ── Flush: write batch to Iceberg, return snapshot id ────────────────────────

def flush_batch(catalog: RestCatalog, batch: MicroBatch) -> int | None:
    if batch.size == 0:
        return None

    arrow_table = batch.to_arrow()
    table = catalog.load_table((ICEBERG_NAMESPACE, ICEBERG_TABLE))
    table.append(arrow_table)
    snapshot_id = table.current_snapshot().snapshot_id  # type: ignore[union-attr]

    log.info(
        "Flushed %d records to Iceberg — snapshot %d (batch age %.1fs)",
        batch.size, snapshot_id, batch.age_secs,
    )
    return snapshot_id


# ── Graceful shutdown ─────────────────────────────────────────────────────────

_shutdown_requested = False

def _handle_signal(signum: int, _frame: Any) -> None:
    global _shutdown_requested
    log.info("Signal %d received — draining and shutting down …", signum)
    _shutdown_requested = True

signal.signal(signal.SIGTERM, _handle_signal)
signal.signal(signal.SIGINT,  _handle_signal)


# ── Main consumer loop ────────────────────────────────────────────────────────

def main() -> None:
    log.info("Starting observations consumer (group=%s, topic=%s)", KAFKA_CONSUMER_GROUP, KAFKA_TOPIC)

    catalog = build_catalog()
    ensure_table(catalog)

    # QuixStreams Application — manages the Kafka consumer lifecycle
    app = Application(
        broker_address=KAFKA_BROKER,
        consumer_group=KAFKA_CONSUMER_GROUP,
        auto_offset_reset="earliest",    # start from beginning if no committed offset
        commit_interval=0,               # we commit manually, after each Iceberg flush
    )

    input_topic = app.topic(KAFKA_TOPIC, value_deserializer="json")
    batch = MicroBatch()
    consecutive_errors = 0
    MAX_CONSECUTIVE_ERRORS = 5

    with app.get_consumer() as consumer:
        consumer.subscribe([input_topic.name])
        log.info("Subscribed. Waiting for messages …")

        while not _shutdown_requested:
            # Poll with a short timeout so the timeout flush path runs regularly
            msg = consumer.poll(timeout=1.0)

            if msg is None:
                # No message — check if we should flush on age
                if batch.size > 0 and batch.age_secs >= BATCH_TIMEOUT_SECS:
                    try:
                        flush_batch(catalog, batch)
                        consumer.commit()
                        batch = MicroBatch()
                        consecutive_errors = 0
                    except Exception:
                        log.exception("Iceberg flush failed (timeout path)")
                        consecutive_errors += 1
                        _maybe_abort(consecutive_errors, MAX_CONSECUTIVE_ERRORS)
                continue

            if msg.error():
                log.error("Kafka error: %s", msg.error())
                continue

            # Deserialise and accumulate
            try:
                record: dict[str, Any] = input_topic.deserialize(msg).value
                batch.records.append(record)
            except Exception:
                log.exception("Failed to deserialise message — skipping")
                continue

            # Flush on size threshold
            if batch.should_flush():
                try:
                    flush_batch(catalog, batch)
                    # Commit Kafka offset ONLY after successful Iceberg write
                    consumer.commit()
                    batch = MicroBatch()
                    consecutive_errors = 0
                except Exception:
                    log.exception("Iceberg flush failed (size path)")
                    consecutive_errors += 1
                    _maybe_abort(consecutive_errors, MAX_CONSECUTIVE_ERRORS)

        # Drain remaining records on shutdown
        if batch.size > 0:
            log.info("Draining %d buffered records before exit …", batch.size)
            try:
                flush_batch(catalog, batch)
                consumer.commit()
            except Exception:
                log.exception("Final drain failed — records may be reprocessed on restart")

    log.info("Consumer exited cleanly.")


def _maybe_abort(consecutive: int, limit: int) -> None:
    if consecutive >= limit:
        log.critical("%d consecutive flush failures — exiting so the scheduler can restart.", consecutive)
        sys.exit(1)


if __name__ == "__main__":
    main()