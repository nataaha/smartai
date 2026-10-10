"""Connection state as the Temporal activities see it: load, record runs, advance the watermarks.

Used by the worker process (it opens its own `PostgreSQLManager`), not by request
handlers — those go through `ConnectionService`.
"""

from __future__ import annotations

import uuid
from typing import Optional

from sqlmodel import select

from smartai.connection.postgres_manager import PostgreSQLManager
from smartai.connectors.dhis2.models import Dhis2ConnectionSpec, Dhis2PullState, Dhis2PullUpdate
from smartai.connectors.fhir.models import FhirConnectionSpec, FhirRuntime
from smartai.connectors.hl7.models import Activity, Hl7ConnectionSpec, Sender
from smartai.connectors.http.models import (
    ConnectionRuntime,
    ConnectionSpec,
    HttpPullRequest,
    HttpPullState,
    HttpPullUpdate,
)
from smartai.core.security.secrets import SecretBox
from smartai.server.connections.models import (
    RUN_RUNNING,
    RUN_SUCCEEDED,
    STATUS_ACTIVE,
    TYPE_DHIS2,
    TYPE_FHIR,
    TYPE_HL7,
    TYPE_HTTP,
    DataConnection,
    DataConnectionRun,
)
from smartai.server.forms.models import utcnow


def _uuid(value: str) -> Optional[uuid.UUID]:
    try:
        return uuid.UUID(value)
    except (TypeError, ValueError):
        return None


class ConnectionStore:
    """HTTP pull and DHIS2 connections share the tables, the run rows and this store."""

    def __init__(self, pg: PostgreSQLManager, box: SecretBox) -> None:
        self._pg = pg
        self._box = box

    async def begin_run(
        self, request: HttpPullRequest, workflow_id: str, run_id: str, connection_type: str = TYPE_HTTP
    ) -> HttpPullState:
        """The connection's watermark, with a `running` row recording this run.

        HTTP and FHIR connections share this single-watermark run. A connection
        that is gone (or of another type) — or stopped, for a scheduled run — is
        reported as such and no run is recorded.
        """
        key = _uuid(request.connection_id)
        async with self._pg.session() as session:
            connection = await session.get(DataConnection, key) if key else None
            if connection is None or connection.type != connection_type:
                return HttpPullState(found=False, active=False)
            active = connection.status == STATUS_ACTIVE
            if not active and request.trigger == "schedule":
                return HttpPullState(active=False, watermark=connection.watermark)
            run = DataConnectionRun(
                connection_id=connection.id,
                workflow_id=workflow_id,
                run_id=run_id,
                trigger=request.trigger,
            )
            connection.last_status = RUN_RUNNING
            connection.last_run_at = run.started_at
            session.add(run)
            session.add(connection)
            await session.commit()
            return HttpPullState(
                active=active,
                watermark=connection.watermark,
                run_record_id=str(run.id),
                max_run_attempts=int(((connection.spec or {}).get("retry") or {}).get("max_run_attempts") or 3),
            )

    async def runtime(self, connection_id: str) -> ConnectionRuntime:
        key = _uuid(connection_id)
        async with self._pg.session() as session:
            connection = await session.get(DataConnection, key) if key else None
            if connection is None:
                raise LookupError(f"unknown connection {connection_id}")
            return ConnectionRuntime(
                id=str(connection.id),
                organization=connection.organization,
                spec=ConnectionSpec.model_validate(connection.spec),
                secret=self._box.decrypt(connection.secret_encrypted) if connection.secret_encrypted else None,
                search_index=connection.search_index,
            )

    async def fhir_runtime(self, connection_id: str) -> FhirRuntime:
        """A FHIR connection as its source process needs it — secret included."""
        key = _uuid(connection_id)
        async with self._pg.session() as session:
            connection = await session.get(DataConnection, key) if key else None
            if connection is None or connection.type != TYPE_FHIR:
                raise LookupError(f"unknown FHIR connection {connection_id}")
            return FhirRuntime(
                id=str(connection.id),
                organization=connection.organization,
                spec=FhirConnectionSpec.model_validate(connection.spec),
                secret=self._box.decrypt(connection.secret_encrypted) if connection.secret_encrypted else None,
                search_index=connection.search_index,
            )

    # ── HL7 v2 connections ───────────────────────────────────────────────────

    async def hl7_senders(self) -> list[Sender]:
        """Every HL7 v2 connection, as the MLLP listener matches messages to them."""
        async with self._pg.session() as session:
            rows = (await session.exec(select(DataConnection).where(DataConnection.type == TYPE_HL7))).all()
            senders = []
            for row in rows:
                try:
                    spec = Hl7ConnectionSpec.model_validate(row.spec)
                except ValueError:
                    continue
                senders.append(
                    Sender(
                        id=str(row.id),
                        organization=row.organization,
                        spec=spec,
                        active=row.status == STATUS_ACTIVE,
                        search_index=row.search_index,
                    )
                )
            return senders

    async def record_hl7_activity(self, activity: dict[str, Activity]) -> None:
        """Write each sender's last message (and last rejection) onto its connection."""
        if not activity:
            return
        async with self._pg.session() as session:
            for connection_id, seen in activity.items():
                connection = await session.get(DataConnection, _uuid(connection_id))
                if connection is None:
                    continue
                connection.last_run_at = seen.last_at
                connection.last_status = "received" if seen.accepted else "rejected"
                connection.last_records = seen.accepted
                connection.last_error = seen.last_error if seen.rejected else None
                session.add(connection)
            await session.commit()

    async def finish_run(self, update: HttpPullUpdate) -> None:
        """Close the run row; on success also advance the watermark."""
        key = _uuid(update.connection_id)
        now = utcnow()
        async with self._pg.session() as session:
            if update.run_record_id and (run_key := _uuid(update.run_record_id)):
                run = await session.get(DataConnectionRun, run_key)
                if run is not None:
                    run.status = update.status
                    run.finished_at = now
                    run.records = update.records
                    run.pages = update.pages
                    run.watermark = update.watermark
                    run.error = update.error
                    session.add(run)
            connection = await session.get(DataConnection, key) if key else None
            if connection is not None:
                connection.last_status = update.status
                connection.last_error = update.error
                connection.last_records = update.records
                if update.status == RUN_SUCCEEDED and update.watermark is not None:
                    connection.watermark = update.watermark
                session.add(connection)
            await session.commit()


    # ── DHIS2 connections ────────────────────────────────────────────────────

    async def begin_dhis2_run(
        self, connection_id: str, stream: str, trigger: str, workflow_id: str, run_id: str
    ) -> Dhis2PullState:
        """The stream's watermark, with a `running` row recording this run.

        A connection that is gone (or not a DHIS2 one) — or stopped, for a
        scheduled run — is reported as such and no run is recorded.
        """
        key = _uuid(connection_id)
        async with self._pg.session() as session:
            connection = await session.get(DataConnection, key) if key else None
            if connection is None or connection.type != TYPE_DHIS2:
                return Dhis2PullState(found=False, active=False)
            spec = Dhis2ConnectionSpec.model_validate(connection.spec)
            watermark = (connection.watermarks or {}).get(stream)
            active = connection.status == STATUS_ACTIVE
            if not active and trigger == "schedule":
                return Dhis2PullState(active=False, watermark=watermark)
            run = DataConnectionRun(
                connection_id=connection.id,
                workflow_id=workflow_id,
                run_id=run_id,
                trigger=trigger,
                stream=stream,
            )
            connection.last_status = RUN_RUNNING
            connection.last_run_at = run.started_at
            session.add(run)
            session.add(connection)
            await session.commit()
            return Dhis2PullState(
                active=active,
                watermark=watermark,
                overlap_seconds=spec.overlap_seconds,
                run_record_id=str(run.id),
                max_run_attempts=spec.retry.max_run_attempts,
            )

    async def dhis2_source(self, connection_id: str) -> dict:
        """The `DHIS2SourceSettings` fields of a connection — password included."""
        key = _uuid(connection_id)
        async with self._pg.session() as session:
            connection = await session.get(DataConnection, key) if key else None
            if connection is None or connection.type != TYPE_DHIS2:
                raise LookupError(f"unknown DHIS2 connection {connection_id}")
            spec = Dhis2ConnectionSpec.model_validate(connection.spec)
            password = self._box.decrypt(connection.secret_encrypted) if connection.secret_encrypted else None
            return {**spec.source_settings(password), "search_index": connection.search_index}

    async def finish_dhis2_run(self, update: Dhis2PullUpdate) -> None:
        """Close the run row; a successful incremental run also advances the stream's watermark."""
        key = _uuid(update.connection_id)
        now = utcnow()
        async with self._pg.session() as session:
            if update.run_record_id and (run_key := _uuid(update.run_record_id)):
                run = await session.get(DataConnectionRun, run_key)
                if run is not None:
                    run.status = update.status
                    run.finished_at = now
                    run.records = update.records
                    run.watermark = update.watermark
                    run.error = update.error
                    session.add(run)
            # Locked: the streams of one connection finish independently.
            connection = (
                (await session.exec(select(DataConnection).where(DataConnection.id == key).with_for_update())).first()
                if key
                else None
            )
            if connection is not None:
                connection.last_status = update.status
                connection.last_error = update.error
                connection.last_records = update.records
                if update.status == RUN_SUCCEEDED and update.watermark is not None:
                    # A new dict, so the JSON column is seen as changed.
                    connection.watermarks = {**(connection.watermarks or {}), update.stream: update.watermark}
                session.add(connection)
            await session.commit()
