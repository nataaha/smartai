"""Temporal workflows of the connections: DHIS2, HTTP and FHIR connections.

Temporal owns the finite, retryable part of the pipeline — work out the window,
fetch it into Kafka, remember how far we got. The stream processing
(Kafka -> QuixStreams -> ClickHouse) runs continuously on its own and is not
started or stopped from here.
"""

from __future__ import annotations

import asyncio
from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError, ApplicationError

with workflow.unsafe.imports_passed_through():
    from smartai.connectors.dhis2.models import (
        MODE_BACKFILL,
        MODE_INCREMENTAL,
        Dhis2BackfillRequest,
        Dhis2PullRequest,
        Dhis2PullResult,
        Dhis2PullState,
        Dhis2PullUpdate,
        Dhis2SourceJob,
        Dhis2SourceResult,
        calculate_since,
        merge_counts,
        month_chunks,
    )
    from smartai.connectors.http.models import (
        HttpPullRequest,
        HttpPullResult,
        HttpPullState,
        HttpPullUpdate,
        HttpSourceJob,
        HttpSourceResult,
    )

# Activities are referenced by name so this module never imports their I/O stack.
BEGIN_DHIS2_PULL = "begin_dhis2_pull"
RUN_DHIS2_SOURCE = "run_dhis2_source"
FINISH_DHIS2_PULL = "finish_dhis2_pull"
BEGIN_HTTP_PULL = "begin_http_pull"
RUN_HTTP_SOURCE = "run_http_source"
FINISH_HTTP_PULL = "finish_http_pull"
BEGIN_FHIR_PULL = "begin_fhir_pull"
RUN_FHIR_SOURCE = "run_fhir_source"
FINISH_FHIR_PULL = "finish_fhir_pull"

_STATE_OPTIONS = dict(
    start_to_close_timeout=timedelta(minutes=1),
    retry_policy=RetryPolicy(initial_interval=timedelta(seconds=5), maximum_attempts=5),
)
_SOURCE_TIMEOUTS = dict(
    start_to_close_timeout=timedelta(hours=6),
    # The activity heartbeats while the source process runs; a dead worker is
    # noticed after this long and the fetch is retried elsewhere.
    heartbeat_timeout=timedelta(minutes=2),
)


def _source_options(max_attempts: int) -> dict:
    return dict(
        **_SOURCE_TIMEOUTS,
        retry_policy=RetryPolicy(
            initial_interval=timedelta(seconds=30),
            backoff_coefficient=2.0,
            maximum_interval=timedelta(minutes=10),
            maximum_attempts=max_attempts,
        ),
    )


async def _recorded(run, finish) -> object:
    """Await `run`; a failed or cancelled run is closed with `finish(status, error=...)`."""
    try:
        return await run
    except asyncio.CancelledError:
        await workflow.execute_activity(*finish("cancelled", error="stopped"), **_STATE_OPTIONS)
        raise
    except ActivityError as exc:
        cause = exc.cause or exc
        await workflow.execute_activity(*finish("failed", error=str(cause)[:2000]), **_STATE_OPTIONS)
        raise


@workflow.defn
class Dhis2PullWorkflow:
    """Incremental sync of one stream (`data`, `tracker` or `metadata`) of a DHIS2
    connection, scheduled or started by hand.

    The connection is looked up by id, so every DHIS2 connection shares this
    workflow. A scheduled run of a stopped connection does nothing. The stream's
    watermark is advanced last, and only if the fetch published everything — a
    failed run leaves it alone, so the next run covers the same window again.
    """

    @workflow.run
    async def run(self, request: Dhis2PullRequest) -> Dhis2PullResult:
        state = await workflow.execute_activity(
            BEGIN_DHIS2_PULL, request, result_type=Dhis2PullState, **_STATE_OPTIONS
        )
        if not state.found or state.run_record_id is None:
            return Dhis2PullResult(connection_id=request.connection_id, stream=request.stream, status="skipped")

        def finish(status: str, **fields) -> tuple:
            return (
                FINISH_DHIS2_PULL,
                Dhis2PullUpdate(
                    connection_id=request.connection_id,
                    stream=request.stream,
                    run_record_id=state.run_record_id,
                    status=status,
                    **fields,
                ),
            )

        job = Dhis2SourceJob(
            connection_id=request.connection_id,
            stream=request.stream,
            mode=MODE_INCREMENTAL,
            run_id=workflow.info().run_id,
            since=calculate_since(state.watermark, state.overlap_seconds),
        )
        result: Dhis2SourceResult = await _recorded(
            workflow.execute_activity(
                RUN_DHIS2_SOURCE,
                job,
                result_type=Dhis2SourceResult,
                **_source_options(state.max_run_attempts),
            ),
            finish,
        )
        await workflow.execute_activity(
            *finish("succeeded", watermark=result.server_time, records=sum(result.counts.values())),
            **_STATE_OPTIONS,
        )
        return Dhis2PullResult(
            connection_id=request.connection_id,
            stream=request.stream,
            status="succeeded",
            since=result.since,
            watermark=result.server_time,
            counts=result.counts,
        )


@workflow.defn
class Dhis2BackfillWorkflow:
    """Manually triggered reload of a period range, one calendar month at a time.

    Each month is its own activity, so a failure retries that month only. The
    incremental watermark is never touched. A metadata backfill is a single full
    read (metadata has no periods).
    """

    @workflow.run
    async def run(self, request: Dhis2BackfillRequest) -> Dhis2PullResult:
        if request.stream == "metadata":
            chunks: list[tuple] = [(None, None)]
        elif not request.start or not request.end:
            raise ApplicationError("backfill needs start and end dates", non_retryable=True)
        else:
            try:
                chunks = month_chunks(request.start, request.end)
            except ValueError as exc:
                raise ApplicationError(str(exc), non_retryable=True) from exc

        state = await workflow.execute_activity(
            BEGIN_DHIS2_PULL,
            Dhis2PullRequest(connection_id=request.connection_id, stream=request.stream, trigger="backfill"),
            result_type=Dhis2PullState,
            **_STATE_OPTIONS,
        )
        if not state.found or state.run_record_id is None:
            return Dhis2PullResult(
                connection_id=request.connection_id, stream=request.stream, status="skipped", mode=MODE_BACKFILL
            )

        counts: dict[str, int] = {}

        def finish(status: str, **fields) -> tuple:
            return (
                FINISH_DHIS2_PULL,
                Dhis2PullUpdate(
                    connection_id=request.connection_id,
                    stream=request.stream,
                    run_record_id=state.run_record_id,
                    status=status,
                    records=sum(counts.values()),
                    **fields,
                ),
            )

        for start, end in chunks:
            result: Dhis2SourceResult = await _recorded(
                workflow.execute_activity(
                    RUN_DHIS2_SOURCE,
                    Dhis2SourceJob(
                        connection_id=request.connection_id,
                        stream=request.stream,
                        mode=MODE_BACKFILL,
                        run_id=workflow.info().run_id,
                        start=start,
                        end=end,
                    ),
                    result_type=Dhis2SourceResult,
                    **_source_options(state.max_run_attempts),
                ),
                finish,
            )
            merge_counts(counts, result.counts)

        await workflow.execute_activity(*finish("succeeded"), **_STATE_OPTIONS)
        return Dhis2PullResult(
            connection_id=request.connection_id,
            stream=request.stream,
            status="succeeded",
            mode=MODE_BACKFILL,
            counts=counts,
        )


@workflow.defn
class HttpPullWorkflow:
    """One run of a user-defined HTTP pull connection, scheduled or started by hand.

    The connection is looked up by id, so every connection shares this workflow.
    A scheduled run of a stopped connection does nothing. The watermark only moves
    after a run that published everything; a failed or cancelled run is recorded
    with its error and leaves it alone.
    """

    @workflow.run
    async def run(self, request: HttpPullRequest) -> HttpPullResult:
        return await _single_watermark_pull(request, BEGIN_HTTP_PULL, RUN_HTTP_SOURCE, FINISH_HTTP_PULL)


async def _single_watermark_pull(request: HttpPullRequest, begin: str, run: str, finish_name: str) -> HttpPullResult:
    """begin -> pull from the watermark -> finish, advancing it (HTTP and FHIR runs)."""
    state = await workflow.execute_activity(begin, request, result_type=HttpPullState, **_STATE_OPTIONS)
    if not state.found or state.run_record_id is None:
        return HttpPullResult(connection_id=request.connection_id, status="skipped")

    def finish(status: str, **fields) -> HttpPullUpdate:
        return HttpPullUpdate(
            connection_id=request.connection_id, run_record_id=state.run_record_id, status=status, **fields
        )

    result: HttpSourceResult = await _recorded(
        workflow.execute_activity(
            run,
            HttpSourceJob(
                connection_id=request.connection_id, run_id=workflow.info().run_id, watermark=state.watermark
            ),
            result_type=HttpSourceResult,
            **_source_options(state.max_run_attempts),
        ),
        lambda status, **fields: (finish_name, finish(status, **fields)),
    )
    await workflow.execute_activity(
        finish_name,
        finish("succeeded", watermark=result.watermark, records=result.records, pages=result.pages),
        **_STATE_OPTIONS,
    )
    return HttpPullResult(
        connection_id=request.connection_id,
        status="succeeded",
        watermark=result.watermark,
        records=result.records,
        pages=result.pages,
    )


@workflow.defn
class FhirPullWorkflow:
    """One run of a FHIR connection, scheduled or started by hand: every configured
    resource type searched from the watermark (`_lastUpdated`) on. A scheduled run
    of a stopped connection does nothing; the watermark only moves after a run that
    published everything."""

    @workflow.run
    async def run(self, request: HttpPullRequest) -> HttpPullResult:
        return await _single_watermark_pull(request, BEGIN_FHIR_PULL, RUN_FHIR_SOURCE, FINISH_FHIR_PULL)
