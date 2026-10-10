"""Import the `dhis2.sources` config entries as DHIS2 connections.

Run by the worker when it starts. A source becomes a "DHIS2 connection" row —
owned by the global administrators (organisation NULL), with the intervals, scope
and tuning of the config entry, the password encrypted — unless a DHIS2
connection with that `source_id` exists already, so edits made in the web app
are never overwritten. The watermarks the old ingestion left in MongoDB are
copied, so syncing resumes where it stopped.
"""

from __future__ import annotations

import logging
from typing import Awaitable, Callable, Optional

from sqlmodel import select

from smartai.connection.postgres_manager import PostgreSQLManager
from smartai.connectors.dhis2.models import Dhis2ConnectionSpec, Dhis2Streams
from smartai.core.security.secrets import SecretBox
from smartai.core.settings import DHIS2SourceSettings, Settings
from smartai.server.connections.models import STATUS_ACTIVE, TYPE_DHIS2, DataConnection
from smartai.server.connections.warehouse import source_of

logger = logging.getLogger(__name__)

#: `source_id -> {stream: watermark}` of the old ingestion.
LegacyWatermarks = Callable[[str], Awaitable[dict[str, str]]]

SEEDED_BY = "config"
CONNECTION_NAME = "DHIS2 connection"


def spec_from_source(source: DHIS2SourceSettings, overlap_seconds: int) -> Dhis2ConnectionSpec:
    return Dhis2ConnectionSpec(
        url=source.url,
        username=source.username or "admin",
        source_id=source.id,
        data_sets=source.data_sets,
        programs=source.programs,
        org_units=source.org_units,
        metadata_resources=source.metadata_resources,
        streams=Dhis2Streams(
            data=source.data_interval, tracker=source.tracker_interval, metadata=source.metadata_interval
        ),
        initial_lookback_days=source.initial_lookback_days,
        overlap_seconds=overlap_seconds,
        page_size=source.page_size,
        timeout=source.timeout,
        max_connections=source.max_connections,
        tracker_legacy_params=source.tracker_legacy_params,
    )


async def seed_dhis2_connections(
    pg: PostgreSQLManager,
    settings: Settings,
    box: SecretBox,
    legacy_watermarks: Optional[LegacyWatermarks] = None,
) -> list[str]:
    """Create the missing DHIS2 connections. Returns the source ids imported."""
    dhis2 = settings.dhis2
    if not dhis2.seed_connections or not dhis2.sources:
        return []
    async with pg.session() as session:
        rows = (await session.exec(select(DataConnection).where(DataConnection.type == TYPE_DHIS2))).all()
        existing = {(row.spec or {}).get("source_id") for row in rows}

        imported: list[str] = []
        for source in dhis2.sources:
            if source.id in existing:
                continue
            try:
                spec = spec_from_source(source, dhis2.overlap_seconds)
            except ValueError as exc:
                logger.warning("DHIS2 source %s not imported: %s", source.id, exc)
                continue
            watermarks: dict[str, str] = {}
            if legacy_watermarks is not None:
                try:
                    watermarks = await legacy_watermarks(source.id)
                except Exception as exc:
                    logger.warning("old watermarks of DHIS2 source %s not read (%s); starting fresh", source.id, exc)
            enabled = spec.streams.enabled()
            name = CONNECTION_NAME if len(dhis2.sources) == 1 else f"{CONNECTION_NAME} ({source.id})"
            session.add(
                DataConnection(
                    name=name,
                    type=TYPE_DHIS2,
                    description=f"Imported from the dhis2.sources config entry {source.id!r}.",
                    organization=None,
                    source=source_of(spec),
                    spec=spec.model_dump(mode="json"),
                    secret_encrypted=box.encrypt(source.password) if source.password else None,
                    interval_minutes=min(enabled.values()) if enabled else 60,
                    status=STATUS_ACTIVE,
                    watermarks=watermarks or None,
                    created_by=SEEDED_BY,
                    updated_by=SEEDED_BY,
                )
            )
            imported.append(source.id)
        await session.commit()
    return imported
