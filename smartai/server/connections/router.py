"""`/connections` — HTTP connections and DHIS2 connections (`type`: `http` or `dhis2`),
pulled on a schedule into ClickHouse and/or queried by form fields (`usage`).

    GET    /connections/me              the caller's `workflow:` capabilities (navigation)
    GET    /connections/lookups         connections form fields can use           signed in
    GET    /connections                 connections of the caller's organisation   workflow:view
    POST   /connections                 create (and schedule)                     workflow:create
    POST   /connections/test            try an unsaved connection                 workflow:create|update
    GET    /connections/{id}                                                      workflow:view
    PATCH  /connections/{id}            change; an omitted secret is kept         workflow:update
    DELETE /connections/{id}            delete with its schedule and history      workflow:delete
    POST   /connections/{id}/test       try it (stored secret unless one is given) workflow:create|update
    POST   /connections/{id}/start      resume the schedule                       workflow:run
    POST   /connections/{id}/stop       pause the schedule, cancel a running pull workflow:run
    POST   /connections/{id}/run        pull now (DHIS2: `?stream=data|tracker|metadata`) workflow:run
    POST   /connections/{id}/backfill   DHIS2: reload a period range of a stream  workflow:run
    GET    /connections/{id}/runs       run history                               workflow:view
    GET    /connections/{id}/lookup     look values up (live, cache or index)     signed in
    POST   /connections/{id}/reindex    rebuild its Typesense search documents    workflow:run
"""

from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, Response, status

from smartai.auth.admin.dependencies import schedule_default_access

from smartai.server.connections.dependencies import ConnectionServiceDep, ConnectionUserDep, LookupServiceDep
from smartai.server.connections.exceptions import (
    ConnectionConflictError,
    ConnectionInvalidError,
    ConnectionNotFoundError,
    ConnectionPermissionError,
    ConnectionsError,
    LookupUnavailableError,
    OrchestratorUnavailableError,
    WarehouseUnavailableError,
)
from smartai.server.connections.lookup import FormConnection, LookupMode, LookupQuery, LookupResult
from smartai.connectors.dhis2.models import Stream
from smartai.server.connections.schemas import (
    BackfillRange,
    ConnectionCreate,
    ConnectionOut,
    ConnectionsMe,
    ConnectionTest,
    ConnectionTestResult,
    ConnectionUpdate,
    ReindexResult,
    RunOut,
    RunStarted,
)
from smartai.server.forms.dependencies import get_form_user

router = APIRouter(
    prefix="/connections",
    tags=["connections"],
    dependencies=[Depends(get_form_user)],
)


def _http_error(exc: ConnectionsError) -> HTTPException:
    codes: dict[type[ConnectionsError], int] = {
        ConnectionNotFoundError: status.HTTP_404_NOT_FOUND,
        ConnectionPermissionError: status.HTTP_403_FORBIDDEN,
        ConnectionConflictError: status.HTTP_409_CONFLICT,
        ConnectionInvalidError: 422,
        OrchestratorUnavailableError: status.HTTP_503_SERVICE_UNAVAILABLE,
        LookupUnavailableError: status.HTTP_503_SERVICE_UNAVAILABLE,
        WarehouseUnavailableError: status.HTTP_503_SERVICE_UNAVAILABLE,
    }
    return HTTPException(codes.get(type(exc), status.HTTP_400_BAD_REQUEST), detail=str(exc))


@router.get("/me", response_model=ConnectionsMe)
async def me(service: ConnectionServiceDep, user: ConnectionUserDep) -> ConnectionsMe:
    return await service.me(user)


@router.get("/lookups", response_model=list[FormConnection])
async def form_connections(service: LookupServiceDep, user: ConnectionUserDep) -> list[FormConnection]:
    """Connections enabled for forms, with what they can look up and how (for the form builder)."""
    return await service.available(user)


@router.get("", response_model=list[ConnectionOut])
async def list_connections(service: ConnectionServiceDep, user: ConnectionUserDep) -> list[ConnectionOut]:
    try:
        return await service.list(user)
    except ConnectionsError as exc:
        raise _http_error(exc) from exc


@router.post("", response_model=ConnectionOut, status_code=status.HTTP_201_CREATED)
async def create_connection(
    body: ConnectionCreate,
    service: ConnectionServiceDep,
    user: ConnectionUserDep,
    request: Request,
    background: BackgroundTasks,
) -> ConnectionOut:
    """Also gives it default access (viewer / operator / manager roles and a team
    group, `auth.access.auto_provision`)."""
    try:
        created = await service.create(body, user)
    except ConnectionsError as exc:
        raise _http_error(exc) from exc
    schedule_default_access(
        request, background, kind="integration", resource="integrations", sub=created.id,
        display_name=created.name, organization=created.organization or user.organization,
    )
    return created


@router.post("/test", response_model=ConnectionTestResult)
async def test_draft(body: ConnectionTest, service: ConnectionServiceDep, user: ConnectionUserDep) -> ConnectionTestResult:
    try:
        return await service.test(body, user)
    except ConnectionsError as exc:
        raise _http_error(exc) from exc


@router.get("/{connection_id}", response_model=ConnectionOut)
async def get_connection(connection_id: str, service: ConnectionServiceDep, user: ConnectionUserDep) -> ConnectionOut:
    try:
        return await service.get(connection_id, user)
    except ConnectionsError as exc:
        raise _http_error(exc) from exc


@router.patch("/{connection_id}", response_model=ConnectionOut)
async def update_connection(
    connection_id: str, body: ConnectionUpdate, service: ConnectionServiceDep, user: ConnectionUserDep
) -> ConnectionOut:
    try:
        return await service.update(connection_id, body, user)
    except ConnectionsError as exc:
        raise _http_error(exc) from exc


@router.delete("/{connection_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_connection(connection_id: str, service: ConnectionServiceDep, user: ConnectionUserDep) -> Response:
    try:
        await service.delete(connection_id, user)
    except ConnectionsError as exc:
        raise _http_error(exc) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{connection_id}/test", response_model=ConnectionTestResult)
async def test_connection(
    connection_id: str, body: ConnectionTest, service: ConnectionServiceDep, user: ConnectionUserDep
) -> ConnectionTestResult:
    try:
        return await service.test(body, user, connection_id)
    except ConnectionsError as exc:
        raise _http_error(exc) from exc


@router.post("/{connection_id}/start", response_model=ConnectionOut)
async def start_connection(connection_id: str, service: ConnectionServiceDep, user: ConnectionUserDep) -> ConnectionOut:
    try:
        return await service.start(connection_id, user)
    except ConnectionsError as exc:
        raise _http_error(exc) from exc


@router.post("/{connection_id}/stop", response_model=ConnectionOut)
async def stop_connection(connection_id: str, service: ConnectionServiceDep, user: ConnectionUserDep) -> ConnectionOut:
    try:
        return await service.stop(connection_id, user)
    except ConnectionsError as exc:
        raise _http_error(exc) from exc


@router.post("/{connection_id}/run", response_model=RunStarted, status_code=status.HTTP_202_ACCEPTED)
async def run_connection(
    connection_id: str,
    service: ConnectionServiceDep,
    user: ConnectionUserDep,
    stream: Optional[Stream] = Query(None, description="DHIS2: the stream to sync (default data)"),
) -> RunStarted:
    try:
        return await service.run_now(connection_id, user, stream)
    except ConnectionsError as exc:
        raise _http_error(exc) from exc


@router.post("/{connection_id}/backfill", response_model=RunStarted, status_code=status.HTTP_202_ACCEPTED)
async def backfill_connection(
    connection_id: str, body: BackfillRange, service: ConnectionServiceDep, user: ConnectionUserDep
) -> RunStarted:
    """DHIS2: reload a period range of one stream, month by month (metadata: a full reload)."""
    try:
        return await service.backfill(connection_id, body, user)
    except ConnectionsError as exc:
        raise _http_error(exc) from exc


@router.get("/{connection_id}/runs", response_model=list[RunOut])
async def connection_runs(connection_id: str, service: ConnectionServiceDep, user: ConnectionUserDep) -> list[RunOut]:
    try:
        return await service.runs(connection_id, user)
    except ConnectionsError as exc:
        raise _http_error(exc) from exc


@router.get("/{connection_id}/lookup", response_model=LookupResult)
async def lookup(
    connection_id: str,
    service: LookupServiceDep,
    user: ConnectionUserDep,
    resource: str = Query("", description="DHIS2: a metadata resource; HTTP: the connection's resource"),
    q: str = Query("", max_length=200, description="Search text (name, code or id)"),
    mode: LookupMode = Query("cache", description="live: ask the source; cache: ClickHouse; index: Typesense"),
    limit: int = Query(20, ge=1, le=1000),
    ids: list[str] = Query(default_factory=list, description="Look these values up instead of searching"),
    parent: Optional[str] = Query(None, description="Only children of this parent id"),
) -> LookupResult:
    """Options for a form field backed by this connection."""
    try:
        query = LookupQuery(resource=resource, q=q, mode=mode, limit=limit, ids=ids, parent=parent)
        return await service.lookup(connection_id, query, user)
    except ConnectionsError as exc:
        raise _http_error(exc) from exc


@router.post("/{connection_id}/reindex", response_model=ReindexResult)
async def reindex_connection(connection_id: str, service: ConnectionServiceDep, user: ConnectionUserDep) -> ReindexResult:
    """Rebuild the connection's Typesense documents from its metadata in ClickHouse."""
    try:
        return await service.reindex(connection_id, user)
    except ConnectionsError as exc:
        raise _http_error(exc) from exc
