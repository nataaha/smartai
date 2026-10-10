"""QuixStreams source for one run of an HTTP pull connection.

Like the DHIS2 source, :class:`HttpSource` does a finite job — read every page
the connection's request returns (from the watermark on), produce each record to
`http_connectors.topic_raw`, and return — so a Temporal activity can run it to
completion in a process of its own (see
:func:`smartai.orchestration.activities.run_http_source`).

It is handed the connection (`ConnectionRuntime`, secret included) and the job
(`HttpSourceJob`) as plain dicts, which survive being pickled into the process.
On success it writes `HttpSourceResult` JSON to `result_path`; the file's absence
means the run did not complete.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from datetime import datetime, timezone
from typing import Any, Optional

from quixstreams import Application
from quixstreams.models.topics import Topic
from quixstreams.sources.base import Source

from smartai.connectors.http.client import HttpPullClient, describe_error, is_retryable, request_watermark
from smartai.connectors.http.models import (
    ConnectionRuntime,
    HttpSourceJob,
    HttpSourceResult,
    resolve_path,
    watermark_order,
)
from smartai.connectors.http.schema import envelope, message_key
from smartai.core.settings import HttpConnectorSettings, Settings, get_base_settings

logger = logging.getLogger(__name__)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


async def pull(
    runtime: ConnectionRuntime,
    job: HttpSourceJob,
    client: HttpPullClient,
    emit,
    *,
    running=lambda: True,
) -> Optional[HttpSourceResult]:
    """Read every page and hand each record's envelope to `emit`.

    Returns the result, or `None` when `running()` turned false part-way.
    """
    spec = runtime.spec
    # Taken before fetching: anything changed while we read is re-read next time.
    started_at = utc_now_iso()
    sent = request_watermark(runtime, job.watermark)
    target = spec.target.model_dump()

    newest: Any = None
    records = pages = 0
    async for page in client.iter_pages(sent):
        pages += 1
        for record in page.records:
            if not running():
                return None
            emit(
                envelope(
                    connection_id=runtime.id,
                    organization=runtime.organization,
                    run_id=job.run_id,
                    record=record,
                    fetched_at=started_at,
                    key_path=spec.response.record_key,
                    version_path=spec.response.version_field,
                    target=target,
                    index=runtime.search_index,
                )
            )
            records += 1
            if spec.incremental.mode == "record_field":
                value = resolve_path(record, spec.incremental.field)
                if value is not None and (newest is None or watermark_order(value) > watermark_order(newest)):
                    newest = value

    if spec.incremental.mode == "fetch_time":
        watermark: Optional[str] = started_at
    elif spec.incremental.mode == "record_field":
        previous = job.watermark
        if newest is not None and (previous is None or watermark_order(newest) > watermark_order(previous)):
            watermark = str(newest)
        else:
            watermark = previous
    else:
        watermark = None
    return HttpSourceResult(watermark=watermark, records=records, pages=pages)


class HttpSource(Source):
    """Pull one connection run and produce it to the raw topic."""

    def __init__(
        self,
        runtime: dict[str, Any],
        job: dict[str, Any],
        settings: dict[str, Any],
        result_path: Optional[str] = None,
        flush_every: int = 5000,
        **kwargs: Any,
    ) -> None:
        super().__init__(name=f"http-{runtime['id']}", **kwargs)
        self._runtime = runtime
        self._job = job
        self._settings = settings
        self._result_path = result_path
        self._flush_every = max(1, flush_every)

    def run(self) -> None:
        try:
            result = asyncio.run(self._publish())
        except Exception as exc:
            # Tell the activity why, and whether trying again could help.
            self._write_error(exc)
            raise
        if result is None:
            return  # stopped early: no result file, so the run counts as incomplete
        # Success is only reported once everything is actually on the broker.
        self.flush()
        if self._result_path:
            tmp = f"{self._result_path}.tmp"
            with open(tmp, "w") as handle:
                handle.write(result.model_dump_json())
            os.replace(tmp, self._result_path)

    def _write_error(self, exc: Exception) -> None:
        if not self._result_path:
            return
        retryable = is_retryable(exc)
        with open(f"{self._result_path}.error", "w") as handle:
            json.dump({"error": describe_error(exc), "retryable": retryable}, handle)

    async def _publish(self) -> Optional[HttpSourceResult]:
        runtime = ConnectionRuntime.model_validate(self._runtime)
        job = HttpSourceJob.model_validate(self._job)
        client = HttpPullClient(runtime, HttpConnectorSettings.model_validate(self._settings))
        pending = 0

        def emit(message: dict[str, Any]) -> None:
            nonlocal pending
            serialized = self.serialize(key=message_key(message), value=message)
            self.produce(key=serialized.key, value=serialized.value)
            pending += 1
            if pending >= self._flush_every:
                self.flush()
                pending = 0

        result = await pull(runtime, job, client, emit, running=lambda: self.running)
        if result is None:
            logger.warning("%s stopped before every page was read", self.name)
        else:
            logger.info("%s published %s records from %s pages", self.name, result.records, result.pages)
        return result

    def default_topic(self) -> Topic:
        return Topic(
            name=self.name,
            key_serializer="str",
            key_deserializer="str",
            value_serializer="json",
            value_deserializer="json",
        )


def create_source_app(
    runtime: dict[str, Any],
    job: dict[str, Any],
    result_path: Optional[str] = None,
    *,
    settings: Optional[Settings] = None,
) -> Application:
    """Source-only Application for one run; `run()` returns when the run is done."""
    s = settings or get_base_settings()
    app = Application(
        broker_address=s.broker.servers,
        consumer_group=f"http-source-{runtime['id']}",
        auto_offset_reset=s.broker.auto_offset_reset,
    )
    topic = app.topic(s.http_connectors.topic_raw, key_serializer="str", value_serializer="json")
    app.add_source(
        HttpSource(
            runtime=runtime,
            job=job,
            settings=s.http_connectors.model_dump(),
            result_path=result_path,
        ),
        topic=topic,
    )
    return app


def run_source_app(runtime: dict[str, Any], job: dict[str, Any], result_path: Optional[str] = None) -> None:
    """Child-process entrypoint — runs in that process's main thread."""
    logging.basicConfig(level=logging.INFO)
    create_source_app(runtime, job, result_path).run()
