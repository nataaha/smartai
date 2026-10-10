"""QuixStreams source for one finite DHIS2 extraction.

Unlike a streaming source, :class:`DHIS2Source` is handed a *job* — one connection,
one stream, one window — fetches exactly that from the DHIS2 API, produces every
record to Kafka and returns. The source-only `Application` around it then exits,
which is what lets a Temporal activity run it to completion (see
:func:`smartai.orchestration.activities.run_dhis2_source`).

The source (a `DHIS2SourceSettings` dict built from the stored DHIS2 connection,
password included) and the job (a dumped `Dhis2SourceJob`) are plain dicts so they
survive being pickled into the source subprocess::

    {"connection_id": "<uuid>", "stream": "data" | "tracker" | "metadata",
     "mode": "incremental" | "backfill", "run_id": "<uuid>",
     "since": "<server-local ISO timestamp>" | None,     # incremental
     "start": "YYYY-MM-DD" | None, "end": "YYYY-MM-DD" | None}   # backfill

On success the source writes `{"server_time": ..., "since": ..., "counts": {...}}`
to `result_path`; the file's absence means the run did not complete.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from datetime import datetime, timedelta
from typing import Any, AsyncIterator, Optional

from quixstreams import Application
from quixstreams.models.topics import Topic
from quixstreams.sources.base import Source

from smartai.connection.dhis2_httpx_manager import DHIS2ClientManager, ids
from smartai.connectors.dhis2.schema import (
    KIND_AGGREGATE,
    KIND_ENROLLMENT,
    KIND_EVENT,
    KIND_METADATA,
    envelope,
    metadata_fields,
    record_key,
)
from smartai.core.settings import DHIS2SourceSettings, Settings, get_base_settings

logger = logging.getLogger(__name__)

STREAM_DATA = "data"
STREAM_TRACKER = "tracker"
STREAM_METADATA = "metadata"
STREAMS = (STREAM_DATA, STREAM_TRACKER, STREAM_METADATA)


def resolve_since(job: dict[str, Any], source: DHIS2SourceSettings, server_time: datetime) -> Optional[str]:
    """Lower bound of an incremental window, in the DHIS2 server's clock.

    With no watermark yet, data and tracker look back `initial_lookback_days`
    (history is the backfill workflow's job); metadata is read in full.
    """
    if job.get("mode") != "incremental":
        return None
    if job.get("since"):
        return job["since"]
    if job["stream"] == STREAM_METADATA:
        return None
    return (server_time - timedelta(days=source.initial_lookback_days)).isoformat(timespec="milliseconds")


def _tags(source: DHIS2SourceSettings, job: dict[str, Any]) -> dict[str, Any]:
    """What every envelope of the job carries besides the record."""
    return {"connection_id": job.get("connection_id") or "", "index": source.search_index}


async def _org_units(client: DHIS2ClientManager, source: DHIS2SourceSettings) -> list[str]:
    if source.org_units:
        return list(source.org_units)
    user = await client.get_user_info({"fields": "organisationUnits[id]"})
    return ids(user.get("organisationUnits"))


async def _aggregate(client, source, job, since) -> AsyncIterator[dict[str, Any]]:
    data_sets = list(source.data_sets) or ids(
        await client.get_datasets({"fields": "id", "paging": "false"})
    )
    org_units = await _org_units(client, source)
    if not data_sets or not org_units:
        logger.warning("dhis2 source %s: no data sets or org units to read", source.id)
        return
    window = (
        {"last_updated": since}
        if job["mode"] == "incremental"
        else {"start_date": job["start"], "end_date": job["end"]}
    )
    async for values in client.iter_data_values(data_sets, org_units, **window):
        for value in values:
            yield envelope(source.id, KIND_AGGREGATE, value, job["run_id"], **_tags(source, job))


async def _tracker(client, source, job, since) -> AsyncIterator[dict[str, Any]]:
    programs = await client.get_programs() or []
    if source.programs:
        programs = [p for p in programs if p["id"] in source.programs]
    if job["mode"] == "incremental":
        window: dict[str, Any] = {"updated_after": since}
    else:
        # `occurredBefore` is exclusive of later times that day; include the last day.
        window = {"occurred_after": job["start"], "occurred_before": f"{job['end']}T23:59:59.999"}

    for kind, resource, wanted in (
        (KIND_EVENT, "events", programs),
        (KIND_ENROLLMENT, "enrollments", [p for p in programs if p.get("programType") == "WITH_REGISTRATION"]),
    ):
        async for records in client.iter_tracker(
            resource, ids(wanted), org_units=source.org_units, **window
        ):
            for record in records:
                yield envelope(source.id, kind, record, job["run_id"], **_tags(source, job))


async def _metadata(client, source, job, since) -> AsyncIterator[dict[str, Any]]:
    for resource in source.metadata_resources:
        async for records in client.iter_metadata(
            resource, fields=metadata_fields(resource), last_updated=since
        ):
            for record in records:
                yield envelope(
                    source.id, KIND_METADATA, record, job["run_id"], resource=resource, **_tags(source, job)
                )


_STREAMS = {STREAM_DATA: _aggregate, STREAM_TRACKER: _tracker, STREAM_METADATA: _metadata}


async def iter_envelopes(
    client: DHIS2ClientManager,
    source: DHIS2SourceSettings,
    job: dict[str, Any],
    since: Optional[str],
) -> AsyncIterator[dict[str, Any]]:
    """Every record the job covers, wrapped in its Kafka envelope."""
    if job["stream"] not in _STREAMS:
        raise ValueError(f"unknown DHIS2 stream: {job['stream']}")
    async for message in _STREAMS[job["stream"]](client, source, job, since):
        yield message


class DHIS2Source(Source):
    """Fetch one job's window from DHIS2 and produce it to the raw topic.

    :param job: what to fetch (see the module docstring).
    :param source: the `dhis2.sources` entry, as a dict (it is pickled).
    :param result_path: where the run's outcome is written on success.
    :param flush_every: flush the producer after this many records.
    """

    def __init__(
        self,
        job: dict[str, Any],
        source: dict[str, Any],
        result_path: Optional[str] = None,
        flush_every: int = 5000,
        **kwargs: Any,
    ) -> None:
        super().__init__(name=f"dhis2-{source['id']}-{job['stream']}", **kwargs)
        self._job = job
        self._source = source
        self._result_path = result_path
        self._flush_every = max(1, flush_every)

    def run(self) -> None:
        result = asyncio.run(self._publish())
        if result is None:
            return  # stopped early: no result file, so the run counts as incomplete
        # Success is only reported once everything is actually on the broker.
        self.flush()
        if self._result_path:
            tmp = f"{self._result_path}.tmp"
            with open(tmp, "w") as handle:
                json.dump(result, handle)
            os.replace(tmp, self._result_path)

    async def _publish(self) -> Optional[dict[str, Any]]:
        source = DHIS2SourceSettings(**self._source)
        client = DHIS2ClientManager.from_source(source)
        # Taken before fetching: anything updated while we read is re-read next time.
        server_time = await client.get_server_time()
        since = resolve_since(self._job, source, server_time)

        counts: dict[str, int] = {}
        pending = 0
        async for message in iter_envelopes(client, source, self._job, since):
            if not self.running:
                logger.warning("%s stopped before the window was fully read", self.name)
                return None
            serialized = self.serialize(key=record_key(message), value=message)
            self.produce(key=serialized.key, value=serialized.value)
            label = message["resource"] or message["kind"]
            counts[label] = counts.get(label, 0) + 1
            pending += 1
            if pending >= self._flush_every:
                self.flush()
                pending = 0

        logger.info("%s published %s (since=%s)", self.name, counts or "nothing", since)
        return {
            "server_time": server_time.isoformat(timespec="milliseconds"),
            "since": since,
            "counts": counts,
        }

    def default_topic(self) -> Topic:
        return Topic(
            name=self.name,
            key_serializer="str",
            key_deserializer="str",
            value_serializer="json",
            value_deserializer="json",
        )


def raw_topic_name(settings: Settings, stream: str) -> str:
    dhis2 = settings.dhis2
    return dhis2.topic_raw_metadata if stream == STREAM_METADATA else dhis2.topic_raw_data


def create_source_app(
    source: dict[str, Any],
    job: dict[str, Any],
    result_path: Optional[str] = None,
    *,
    settings: Optional[Settings] = None,
) -> Application:
    """Source-only Application for one job; `run()` returns when the job is done."""
    s = settings or get_base_settings()
    source = DHIS2SourceSettings.model_validate(source)

    app = Application(
        broker_address=s.broker.servers,
        consumer_group=f"dhis2-source-{source.id}",
        auto_offset_reset=s.broker.auto_offset_reset,
    )
    topic = app.topic(
        raw_topic_name(s, job["stream"]),
        key_serializer="str",
        value_serializer="json",
    )
    app.add_source(
        DHIS2Source(job=job, source=source.model_dump(), result_path=result_path),
        topic=topic,
    )
    return app


def run_source_app(source: dict[str, Any], job: dict[str, Any], result_path: Optional[str] = None) -> None:
    """Child-process entrypoint — runs in that process's main thread."""
    logging.basicConfig(level=logging.INFO)
    create_source_app(source, job, result_path).run()
