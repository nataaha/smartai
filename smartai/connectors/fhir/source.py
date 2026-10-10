"""QuixStreams source for one run of a FHIR connection.

Like the HTTP source, :class:`FhirSource` does a finite job — search every
configured resource type from the watermark on, page through the Bundles, produce
each resource to `fhir.topic_raw`, and return — so a Temporal activity can run it
to completion in a process of its own (see
:func:`smartai.orchestration.activities.run_fhir_source`).

The next watermark is the server's clock (`Date` header) when the run's first
search was answered, so nothing updated during the run is missed; the
connection's overlap re-reads a little behind it. It is handed the connection
(`FhirRuntime`, secret included) and the job (`HttpSourceJob`) as plain dicts.
On success it writes `HttpSourceResult` JSON to `result_path`.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from datetime import timedelta, timezone
from typing import Any, Optional

from quixstreams import Application
from quixstreams.models.topics import Topic
from quixstreams.sources.base import Source

from smartai.connectors.fhir.client import FhirClient, utc_now_iso
from smartai.connectors.fhir.models import FhirRuntime
from smartai.connectors.fhir.schema import envelope, message_key
from smartai.connectors.http.client import describe_error, is_retryable
from smartai.connectors.http.models import HttpSourceJob, HttpSourceResult, parse_timestamp
from smartai.core.settings import HttpConnectorSettings, Settings, get_base_settings

logger = logging.getLogger(__name__)


def fhir_instant(value: str) -> str:
    """A timestamp as a FHIR instant (UTC, milliseconds, `Z`)."""
    parsed = parse_timestamp(value)
    if parsed is None:
        return value
    return parsed.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def since_for(runtime: FhirRuntime, watermark: Optional[str]) -> Optional[str]:
    """The `_lastUpdated` lower bound of this run: the watermark minus the overlap,
    or the connection's initial value on the first run."""
    if not watermark:
        return fhir_instant(runtime.spec.initial_since) if runtime.spec.initial_since else None
    parsed = parse_timestamp(watermark)
    if parsed is None:
        return watermark
    return fhir_instant((parsed - timedelta(seconds=runtime.spec.overlap_seconds)).isoformat())


async def pull(
    runtime: FhirRuntime,
    job: HttpSourceJob,
    client: FhirClient,
    emit,
    *,
    running=lambda: True,
) -> Optional[HttpSourceResult]:
    """Read every resource type and hand each resource's envelope to `emit`.

    Returns the result, or `None` when `running()` turned false part-way.
    """
    since = since_for(runtime, job.watermark)
    started: Optional[str] = None
    records = pages = 0
    for resource in runtime.spec.resources:
        async for page in client.iter_pages(resource, since):
            pages += 1
            started = started or page.server_time
            for item in page.resources:
                if not running():
                    return None
                emit(
                    envelope(
                        connection_id=runtime.id,
                        organization=runtime.organization,
                        run_id=job.run_id,
                        resource=item,
                        table=resource.target,
                        index=runtime.search_index,
                    )
                )
                records += 1
    return HttpSourceResult(watermark=started or utc_now_iso(), records=records, pages=pages)


class FhirSource(Source):
    """Pull one FHIR connection run and produce it to the raw topic."""

    def __init__(
        self,
        runtime: dict[str, Any],
        job: dict[str, Any],
        settings: dict[str, Any],
        result_path: Optional[str] = None,
        flush_every: int = 5000,
        **kwargs: Any,
    ) -> None:
        super().__init__(name=f"fhir-{runtime['id']}", **kwargs)
        self._runtime = runtime
        self._job = job
        self._settings = settings
        self._result_path = result_path
        self._flush_every = max(1, flush_every)

    def run(self) -> None:
        try:
            result = asyncio.run(self._publish())
        except Exception as exc:
            self._write_error(exc)
            raise
        if result is None:
            return  # stopped early: no result file, so the run counts as incomplete
        self.flush()
        if self._result_path:
            tmp = f"{self._result_path}.tmp"
            with open(tmp, "w") as handle:
                handle.write(result.model_dump_json())
            os.replace(tmp, self._result_path)

    def _write_error(self, exc: Exception) -> None:
        if not self._result_path:
            return
        with open(f"{self._result_path}.error", "w") as handle:
            json.dump({"error": describe_error(exc), "retryable": is_retryable(exc)}, handle)

    async def _publish(self) -> Optional[HttpSourceResult]:
        runtime = FhirRuntime.model_validate(self._runtime)
        job = HttpSourceJob.model_validate(self._job)
        client = FhirClient(runtime, HttpConnectorSettings.model_validate(self._settings))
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
            logger.warning("%s stopped before every resource was read", self.name)
        else:
            logger.info("%s published %s resources from %s pages", self.name, result.records, result.pages)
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
        consumer_group=f"fhir-source-{runtime['id']}",
        auto_offset_reset=s.broker.auto_offset_reset,
    )
    topic = app.topic(s.fhir.topic_raw, key_serializer="str", value_serializer="json")
    app.add_source(
        FhirSource(runtime=runtime, job=job, settings=s.http_connectors.model_dump(), result_path=result_path),
        topic=topic,
    )
    return app


def run_source_app(runtime: dict[str, Any], job: dict[str, Any], result_path: Optional[str] = None) -> None:
    """Child-process entrypoint — runs in that process's main thread."""
    logging.basicConfig(level=logging.INFO)
    create_source_app(runtime, job, result_path).run()
