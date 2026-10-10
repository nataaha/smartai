"""Temporal worker of the connections (DHIS2 and HTTP pull):
`uv run python -m smartai.orchestration.worker`.

Registers the workflows and activities on the configured task queue, imports the
`dhis2.sources` config entries as DHIS2 connections, and makes the schedules and
the ClickHouse `connections` mirror (and mapped views) match the stored
connections before it starts polling.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from pydantic import BaseModel
from sqlmodel import select
from temporalio.worker import Worker

from smartai.connection.postgres_manager import PostgreSQLManager
from smartai.connectors.dhis2.models import Dhis2ConnectionSpec
from smartai.connectors.dhis2.state import LegacyStateStore
from smartai.connectors.http.models import ConnectionSpec
from smartai.core.security.secrets import get_secret_box
from smartai.core.settings import Settings, get_base_settings
from smartai.orchestration.activities import ACTIVITIES
from smartai.orchestration.client import connect
from smartai.orchestration.schedules import ScheduledConnection, ensure_connection_schedules
from smartai.orchestration.workflows import (
    Dhis2BackfillWorkflow,
    Dhis2PullWorkflow,
    FhirPullWorkflow,
    HttpPullWorkflow,
)
from smartai.server.connections.models import (
    STATUS_ACTIVE,
    TYPE_DHIS2,
    TYPE_HTTP,
    DataConnection,
    rename_legacy_connection_tables,
    upgrade_connection_tables,
)
from smartai.server.connections.seed import seed_dhis2_connections
from smartai.server.connections.warehouse import ConnectionWarehouse, mirror_values, pulls, source_of, spec_of
from smartai.server.forms.models import upgrade_form_tables

logger = logging.getLogger(__name__)

WORKFLOWS = [Dhis2PullWorkflow, Dhis2BackfillWorkflow, HttpPullWorkflow, FhirPullWorkflow]

_CONNECT_RETRY_INITIAL = 2.0
_CONNECT_RETRY_MAX = 30.0


def scheduled(row: DataConnection) -> ScheduledConnection:
    return ScheduledConnection(
        id=str(row.id),
        type=row.type,
        interval_minutes=row.interval_minutes,
        # A forms-only connection is never pulled on a schedule.
        active=row.status == STATUS_ACTIVE and pulls(row.usage),
        streams=Dhis2ConnectionSpec.model_validate(row.spec).streams.intervals() if row.type == TYPE_DHIS2 else {},
    )


class PreparedConnections(BaseModel):
    """What the worker reconciles on start: the schedules, and the ClickHouse mirror."""

    schedules: list[ScheduledConnection]
    mirror: list[dict[str, Any]]
    #: HTTP connections with a mapped view: (id, spec).
    views: list[tuple[str, dict[str, Any]]]


async def prepare_connections(settings: Settings) -> PreparedConnections:
    """Import the DHIS2 config sources, then list every stored connection."""
    pg = PostgreSQLManager(settings.postgres)
    legacy = LegacyStateStore()
    try:
        await pg.init_db(
            upgrade_form_tables, upgrade_connection_tables, prepare=(rename_legacy_connection_tables,)
        )
        imported = await seed_dhis2_connections(pg, settings, get_secret_box(), legacy.watermarks)
        if imported:
            logger.info("imported DHIS2 config sources as connections: %s", ", ".join(imported))
        async with pg.session() as session:
            rows = (await session.exec(select(DataConnection))).all()
            # Rows from before `source` existed.
            missing = [row for row in rows if not row.source]
            for row in missing:
                row.source = source_of(spec_of(row))
                session.add(row)
            prepared = PreparedConnections(
                schedules=[scheduled(row) for row in rows],
                mirror=[mirror_values(row) for row in rows],
                views=[(str(row.id), row.spec) for row in rows if row.type == TYPE_HTTP and row.spec.get("mapping")],
            )
            if missing:
                await session.commit()
        return prepared
    finally:
        await legacy.close()
        await pg.close()


def sync_warehouse(settings: Settings, prepared: PreparedConnections) -> None:
    """Bring the ClickHouse mirror and the mapped views in line with Postgres
    (changes the API could not apply while ClickHouse was down)."""
    warehouse = ConnectionWarehouse(settings)
    try:
        current = {row["id"] for row in prepared.mirror}
        gone = [
            {"id": key, "deleted": True, "capabilities": [], "spec": {}}
            for key in warehouse.mirrored_ids() - current
        ]
        warehouse.mirror([*prepared.mirror, *gone])
        for connection_id, spec in prepared.views:
            try:
                warehouse.apply_view(connection_id, ConnectionSpec.model_validate(spec))
            except Exception as exc:
                logger.warning("mapped view of connection %s not created: %s", connection_id, exc)
        logger.info("connections mirrored to ClickHouse: %s (%s removed)", len(current), len(gone))
    finally:
        warehouse.close()


async def run_worker() -> None:
    settings = get_base_settings()
    delay = _CONNECT_RETRY_INITIAL
    while True:
        try:
            client = await connect(settings)
            break
        except Exception as exc:
            # Temporal is often still starting when the container comes up.
            logger.warning(
                "temporal server %s not reachable yet (%s); retrying in %.0fs",
                settings.temporal.address,
                exc,
                delay,
            )
            await asyncio.sleep(delay)
            delay = min(delay * 2, _CONNECT_RETRY_MAX)

    try:
        prepared = await prepare_connections(settings)
        schedules = await ensure_connection_schedules(client, settings.temporal.task_queue, prepared.schedules)
        logger.info("connection schedules in place: %s", ", ".join(schedules) or "none")
    except Exception as exc:
        # Postgres may be down; the API keeps schedules in step as connections change.
        logger.warning("could not reconcile connection schedules: %s", exc)
        prepared = None
    if prepared is not None:
        try:
            await asyncio.to_thread(sync_warehouse, settings, prepared)
        except Exception as exc:
            logger.warning("could not reconcile the ClickHouse connections mirror: %s", exc)

    worker = Worker(
        client,
        task_queue=settings.temporal.task_queue,
        workflows=WORKFLOWS,
        activities=ACTIVITIES,
    )
    logger.info("temporal worker polling task queue %s", settings.temporal.task_queue)
    await worker.run()


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    asyncio.run(run_worker())


if __name__ == "__main__":
    main()
