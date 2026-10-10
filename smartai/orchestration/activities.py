"""Temporal activities of the connections (DHIS2, HTTP and FHIR) — everything that touches the outside."""

from __future__ import annotations

import asyncio
import json
import logging
import multiprocessing
import os
import tempfile
from typing import Any, Callable, Optional

from temporalio import activity
from temporalio.exceptions import ApplicationError

from smartai.connection.postgres_manager import PostgreSQLManager
from smartai.connectors.dhis2.models import (
    Dhis2PullRequest,
    Dhis2PullState,
    Dhis2PullUpdate,
    Dhis2SourceJob,
    Dhis2SourceResult,
)
from smartai.connectors.dhis2.source import run_source_app
from smartai.connectors.fhir.source import run_source_app as run_fhir_source_app
from smartai.connectors.http.models import (
    HttpPullRequest,
    HttpPullState,
    HttpPullUpdate,
    HttpSourceJob,
    HttpSourceResult,
)
from smartai.connectors.http.source import run_source_app as run_http_source_app
from smartai.core.security.secrets import get_secret_box
from smartai.core.settings import get_base_settings
from smartai.server.connections.models import TYPE_FHIR
from smartai.server.connections.store import ConnectionStore

logger = logging.getLogger(__name__)

#: Seconds between liveness checks of the source process (and heartbeats).
_POLL_INTERVAL = 2.0
_STOP_TIMEOUT = 15.0

_connection_store: Optional[ConnectionStore] = None


def get_connection_store() -> ConnectionStore:
    global _connection_store
    if _connection_store is None:
        settings = get_base_settings()
        _connection_store = ConnectionStore(PostgreSQLManager(settings.postgres), get_secret_box())
    return _connection_store


async def run_in_process(target: Callable[..., None], args: tuple, name: str) -> dict[str, Any]:
    """Run `target(*args, result_path)` in a spawned process and return the JSON it
    wrote to `result_path`.

    A QuixStreams source Application needs a process of its own (it installs
    signal handlers and must run on a main thread), so it is spawned, watched
    and — on cancellation — stopped from here. Records never travel through
    Temporal; only the outcome comes back. A target that fails may leave
    `{"error": ..., "retryable": bool}` in `<result_path>.error`.
    """
    with tempfile.TemporaryDirectory(prefix=f"{name}-") as workdir:
        result_path = os.path.join(workdir, "result.json")
        process = multiprocessing.get_context("spawn").Process(
            target=target, args=(*args, result_path), name=name
        )
        process.start()
        try:
            while process.is_alive():
                activity.heartbeat()
                await asyncio.sleep(_POLL_INTERVAL)
        except asyncio.CancelledError:
            await asyncio.shield(asyncio.to_thread(_stop, process))
            raise
        finally:
            if process.is_alive():
                _stop(process)

        if not os.path.exists(result_path):
            error_path = f"{result_path}.error"
            if os.path.exists(error_path):
                with open(error_path) as handle:
                    error = json.load(handle)
                raise ApplicationError(
                    f"{name} failed: {error.get('error')}",
                    non_retryable=not error.get("retryable", True),
                )
            raise ApplicationError(f"{name} did not complete (exit code {process.exitcode})")
        with open(result_path) as handle:
            return json.load(handle)


def _stop(process: multiprocessing.Process) -> None:
    process.terminate()
    process.join(_STOP_TIMEOUT)
    if process.is_alive():
        logger.warning("source process %s did not exit; killing it", process.name)
        process.kill()
        process.join(_STOP_TIMEOUT)


# ── DHIS2 connections ─────────────────────────────────────────────────────────


@activity.defn
async def begin_dhis2_pull(request: Dhis2PullRequest) -> Dhis2PullState:
    """The stream's watermark; records the run unless the connection is gone or stopped."""
    info = activity.info()
    return await get_connection_store().begin_dhis2_run(
        request.connection_id, request.stream, request.trigger, info.workflow_id, info.workflow_run_id
    )


@activity.defn
async def run_dhis2_source(job: Dhis2SourceJob) -> Dhis2SourceResult:
    """Fetch the job's window from DHIS2 and publish it to Kafka (see `run_in_process`).

    The connection — password included — is loaded here and handed to the source
    process directly, so the password never enters Temporal's history. The job's
    run id is the workflow's, so every attempt tags rows the same way.
    """
    try:
        source = await get_connection_store().dhis2_source(job.connection_id)
    except LookupError as exc:
        raise ApplicationError(str(exc), non_retryable=True) from exc
    result = await run_in_process(
        run_source_app, (source, job.model_dump()), f"dhis2-source-{source['id']}-{job.stream}"
    )
    return Dhis2SourceResult.model_validate(result)


@activity.defn
async def finish_dhis2_pull(update: Dhis2PullUpdate) -> None:
    """Close the run; a successful incremental one also advances the stream's watermark."""
    await get_connection_store().finish_dhis2_run(update)


# ── HTTP pull connections ─────────────────────────────────────────────────────

@activity.defn
async def begin_http_pull(request: HttpPullRequest) -> HttpPullState:
    """The connection's watermark; records the run unless the connection is gone or stopped."""
    info = activity.info()
    return await get_connection_store().begin_run(request, info.workflow_id, info.workflow_run_id)


@activity.defn
async def run_http_source(job: HttpSourceJob) -> HttpSourceResult:
    """Pull the connection from `job.watermark` on and publish the records to Kafka.

    The connection — secret included — is loaded here and handed to the source
    process directly, so the secret never enters Temporal's history.
    """
    try:
        runtime = await get_connection_store().runtime(job.connection_id)
    except LookupError as exc:
        raise ApplicationError(str(exc), non_retryable=True) from exc
    result = await run_in_process(
        run_http_source_app, (runtime.model_dump(), job.model_dump()), f"http-source-{job.connection_id}"
    )
    return HttpSourceResult.model_validate(result)


@activity.defn
async def finish_http_pull(update: HttpPullUpdate) -> None:
    """Close the run; a successful one also advances the watermark."""
    await get_connection_store().finish_run(update)


# ── FHIR connections ──────────────────────────────────────────────────────────


@activity.defn
async def begin_fhir_pull(request: HttpPullRequest) -> HttpPullState:
    """The connection's watermark; records the run unless the connection is gone or stopped."""
    info = activity.info()
    return await get_connection_store().begin_run(request, info.workflow_id, info.workflow_run_id, TYPE_FHIR)


@activity.defn
async def run_fhir_source(job: HttpSourceJob) -> HttpSourceResult:
    """Search the server from `job.watermark` on and publish the resources to Kafka.

    The connection — secret included — is loaded here and handed to the source
    process directly, so the secret never enters Temporal's history.
    """
    try:
        runtime = await get_connection_store().fhir_runtime(job.connection_id)
    except LookupError as exc:
        raise ApplicationError(str(exc), non_retryable=True) from exc
    result = await run_in_process(
        run_fhir_source_app, (runtime.model_dump(), job.model_dump()), f"fhir-source-{job.connection_id}"
    )
    return HttpSourceResult.model_validate(result)


@activity.defn
async def finish_fhir_pull(update: HttpPullUpdate) -> None:
    """Close the run; a successful one also advances the watermark."""
    await get_connection_store().finish_run(update)


ACTIVITIES = [
    begin_dhis2_pull,
    run_dhis2_source,
    finish_dhis2_pull,
    begin_http_pull,
    run_http_source,
    finish_http_pull,
    begin_fhir_pull,
    run_fhir_source,
    finish_fhir_pull,
]
