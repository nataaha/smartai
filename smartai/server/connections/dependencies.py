from typing import Annotated, Any

from fastapi import Depends, Request
from sqlmodel.ext.asyncio.session import AsyncSession

from smartai.core.dependencies import SettingsDepends
from smartai.core.security.secrets import secret_box_for
from smartai.orchestration.client import get_temporal_client
from smartai.orchestration.schedules import ConnectionScheduler
from smartai.server.connections.lookup import LookupService
from smartai.server.connections.service import ConnectionService
from smartai.server.connections.warehouse import ConnectionWarehouse, get_warehouse
from smartai.server.forms.dependencies import get_form_session, get_form_user
from smartai.server.forms.schemas import UserContext


def get_connection_warehouse(settings: SettingsDepends) -> ConnectionWarehouse:
    # Connected on first use, so the API boots while ClickHouse is down.
    return get_warehouse(settings)


def get_connection_service(
    settings: SettingsDepends,
    session: Annotated[AsyncSession, Depends(get_form_session)],
    warehouse: Annotated[ConnectionWarehouse, Depends(get_connection_warehouse)],
) -> ConnectionService:
    async def scheduler() -> ConnectionScheduler:
        # Connected on first use, so the API boots while Temporal is down.
        return ConnectionScheduler(await get_temporal_client(), settings.temporal.task_queue)

    return ConnectionService(session, settings, secret_box_for(settings), scheduler, warehouse=warehouse)


def get_lookup_service(
    request: Request,
    settings: SettingsDepends,
    session: Annotated[AsyncSession, Depends(get_form_session)],
    warehouse: Annotated[ConnectionWarehouse, Depends(get_connection_warehouse)],
) -> LookupService:
    cache: Any = getattr(request.app, "cache_client", None)
    return LookupService(session, settings, secret_box_for(settings), warehouse, cache)


ConnectionServiceDep = Annotated[ConnectionService, Depends(get_connection_service)]
LookupServiceDep = Annotated[LookupService, Depends(get_lookup_service)]
ConnectionUserDep = Annotated[UserContext, Depends(get_form_user)]
