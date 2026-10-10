"""Lakehouse streaming pipelines: FastAPI -> Kafka -> Iceberg on S3.

Three pieces live here:

* :func:`create_ingest_app` — one QuixStreams `Application` that runs the
  push-based `FastAPISource` **and** the Iceberg sink: records pushed by the API
  are produced to the raw topic, consumed back, and appended to Iceberg.
* :func:`create_lakehouse_app` — sink only, for running the Iceberg writer as a
  separate deployment against an existing topic.
* :class:`LakehouseStreamService` — the glue the FastAPI process uses. QuixStreams'
  ``Application.run()`` installs signal handlers, so it must own the main thread of
  a process; the service therefore runs the pipeline in a spawned child process and
  hands records to it over a shared `multiprocessing.Queue`.
"""

from __future__ import annotations

import logging
import time
from typing import Any, Optional

from confluent_kafka import KafkaException
from pyiceberg.catalog import Catalog
from quixstreams import Application
from quixstreams.sources.base.multiprocessing import multiprocessing

from smartai.connectors.pipelines.fastapi_source import (
    FastAPISource,
    Pushable,
    new_push_queue,
    to_record_dict,
)
from smartai.connectors.pipelines.lakehouse_sink import (
    ExactlyOnceIcebergSink,
    IcebergBatchingSink,
)
from smartai.connectors.sink_config import BrokerSinkConfig
from smartai.core.settings import Settings, get_base_settings
from smartai.server.lakehouse.schema import CAPTURE_TABLE_SPEC

logger = logging.getLogger(__name__)

SOURCE_NAME = "observations-api-source"

#: Backoff (seconds) between attempts to reach the broker when the pipeline starts.
_BROKER_RETRY_INITIAL = 2.0
_BROKER_RETRY_MAX = 30.0


def load_catalog(settings: Optional[Settings] = None) -> Catalog:
    """Iceberg REST catalog served by Gravitino (which owns the schema)."""
    return (settings or get_base_settings()).load_iceberg_catalog()


def _build_application(config: BrokerSinkConfig, consumer_group: str) -> Application:
    return Application(
        broker_address=config.broker_address,
        consumer_group=consumer_group,
        auto_offset_reset=config.auto_offset_reset,
        commit_interval=config.commit_interval,
        commit_every=config.commit_every,
    )


def _build_sink(
    config: BrokerSinkConfig,
    catalog: Catalog,
    exactly_once: bool,
    settings: Optional[Settings] = None,
) -> IcebergBatchingSink:
    s = settings or get_base_settings()
    sink_cls = ExactlyOnceIcebergSink if exactly_once else IcebergBatchingSink
    return sink_cls(
        catalog=catalog,
        namespace=config.namespace,
        table_name=config.table_name,
        table_spec=CAPTURE_TABLE_SPEC,
        location=f"{s.iceberg.warehouse.rstrip('/')}/{config.namespace}/{config.table_name}",
    )


def create_lakehouse_app(
    config: Optional[BrokerSinkConfig] = None,
    *,
    settings: Optional[Settings] = None,
    catalog: Optional[Catalog] = None,
    exactly_once: bool = False,
) -> Application:
    """Consume the raw topic and append the records to Iceberg."""
    s = settings or get_base_settings()
    config = config or BrokerSinkConfig.from_settings(s)
    app = _build_application(config, config.app_id or "iceberg-sink")

    topic = app.topic(config.topic_name, value_deserializer="json", key_deserializer="bytes")
    sdf = app.dataframe(topic=topic)
    sdf.sink(_build_sink(config, catalog or load_catalog(s), exactly_once, s))
    return app


def create_lakehouse_exactly_once_app(
    config: Optional[BrokerSinkConfig] = None,
    **kwargs: Any,
) -> Application:
    """`create_lakehouse_app` with idempotent (replay-safe) appends."""
    kwargs.setdefault("exactly_once", True)
    return create_lakehouse_app(config, **kwargs)


def create_ingest_app(
    push_queue: "multiprocessing.Queue",
    config: Optional[BrokerSinkConfig] = None,
    *,
    settings: Optional[Settings] = None,
    catalog: Optional[Catalog] = None,
    exactly_once: bool = False,
) -> Application:
    """End-to-end pipeline: pushed records -> raw topic -> Iceberg.

    `push_queue` must be the queue the API process pushes into; it is inherited by
    the source subprocess when the Application starts it.
    """
    s = settings or get_base_settings()
    config = config or BrokerSinkConfig.from_settings(s)
    
    app = _build_application(config, config.app_id or "iceberg-sink")

    topic = app.topic(
        config.topic_name,
        key_serializer="bytes",
        key_deserializer="bytes",
        value_serializer="json",
        value_deserializer="json",
    )
    source = FastAPISource(
        name=SOURCE_NAME,
        push_queue=push_queue,
        key_field="device_id",
    )

    # Source writes to `topic`, and the same Application consumes it back.
    sdf = app.dataframe(topic=topic, source=source)
    sdf.sink(_build_sink(config, catalog or load_catalog(s), exactly_once, s))
    return app


def _run_ingest_app(
    push_queue: "multiprocessing.Queue",
    config: BrokerSinkConfig,
    exactly_once: bool,
    settings: Optional[Settings] = None,
) -> None:
    """Child-process entrypoint — runs in that process's main thread."""
    logging.basicConfig(level=logging.INFO)
    delay = _BROKER_RETRY_INITIAL
    while True:
        try:
            # Declaring the topic fetches broker metadata, which fails with a
            # transport error while Kafka is still coming up alongside the API.
            app = create_ingest_app(
                push_queue, config, settings=settings, exactly_once=exactly_once
            )
            break
        except KafkaException as exc:
            logger.warning(
                "kafka broker %s not reachable yet (%s); retrying in %.0fs",
                config.broker_address,
                exc,
                delay,
            )
            time.sleep(delay)
            delay = min(delay * 2, _BROKER_RETRY_MAX)
    app.run()


class LakehouseStreamService:
    """Owns the ingest pipeline process and the queue the API pushes into."""

    def __init__(
        self,
        config: Optional[BrokerSinkConfig] = None,
        *,
        settings: Optional[Settings] = None,
        exactly_once: bool = False,
        queue_maxsize: int = 10_000,
        restart_interval: float = 30.0,
    ) -> None:
        self._settings = settings or get_base_settings()
        self._config = config or BrokerSinkConfig.from_settings(self._settings)
        self._exactly_once = exactly_once
        self._queue = new_push_queue(maxsize=queue_maxsize)
        self._process: Optional[multiprocessing.Process] = None
        # Minimum seconds between restarts, so a broken broker/catalog doesn't
        # turn every request into a process spawn.
        self._restart_interval = restart_interval
        self._last_start = 0.0

    @property
    def topic_name(self) -> str:
        return self._config.topic_name

    @property
    def running(self) -> bool:
        return self._process is not None and self._process.is_alive()

    def start(self) -> None:
        if self.running:
            return
        self._process = multiprocessing.Process(
            target=_run_ingest_app,
            args=(self._queue, self._config, self._exactly_once, self._settings),
            name="lakehouse-ingest",
            daemon=False,
        )
        self._last_start = time.monotonic()
        self._process.start()
        logger.info(
            "started lakehouse ingest pipeline (pid=%s, topic=%s, table=%s.%s)",
            self._process.pid,
            self._config.topic_name,
            self._config.namespace,
            self._config.table_name,
        )

    def ensure_running(self) -> bool:
        """Restart the pipeline if its process died; returns whether it is running.

        Records already queued survive the restart, because the queue is owned by
        this (API) process and handed to each new pipeline process.
        """
        if self.running:
            return True
        if time.monotonic() - self._last_start >= self._restart_interval:
            if self._process is not None:
                logger.error(
                    "lakehouse ingest pipeline exited (exitcode=%s); restarting",
                    self._process.exitcode,
                )
            try:
                self.start()
            except Exception:
                logger.exception("failed to restart lakehouse ingest pipeline")
        return self.running

    def push(self, record: Pushable) -> None:
        """Hand a record to the pipeline. Raises `queue.Full` under backpressure."""
        self._queue.put_nowait(to_record_dict(record))

    def stop(self, timeout: float = 15.0) -> None:
        if self._process is None:
            return
        if self._process.is_alive():
            self._process.terminate()
            self._process.join(timeout)
            if self._process.is_alive():
                logger.warning("lakehouse ingest pipeline did not exit; killing it")
                self._process.kill()
                self._process.join(timeout)
        self._process = None


def main() -> None:
    """Run the sink as a standalone deployment: `uv run python -m smartai.connectors.sinks.lakehouse`."""
    logging.basicConfig(level=logging.INFO)
    create_lakehouse_app().run()


if __name__ == "__main__":
    main()
