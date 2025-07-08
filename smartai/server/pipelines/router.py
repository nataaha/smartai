from typing import Annotated

from fastapi import Depends, APIRouter
from fastapi.responses import JSONResponse
from smartai.connection.dhis2_clickhouse_manager import DHIS2ClickHouseSyncManager
from smartai.connection.dhis2_httpx_manager import DHIS2ClientManager
from smartai.core.dependencies import get_dhis2_clickhouse_sync_manager, get_dhis2_client_manager


dhis2ClickhouseManager = Annotated[DHIS2ClickHouseSyncManager, Depends(get_dhis2_clickhouse_sync_manager)]
dhis2ClientManager = Annotated[DHIS2ClientManager, Depends(get_dhis2_client_manager)]


router = APIRouter(
    prefix="/pipelines",
    tags =["pipelines"],
)

@router.post("/sync-data")
async def sync_data(sync: dhis2ClickhouseManager):
    """
    Asynchronously synchronize DHIS2 metadata resources with ClickHouse.

    This function establishes a connection to ClickHouse, performs synchronization
    of multiple DHIS2 resources including 'dataValueSets', 'organisationUnits',
    'dataElements', and 'categoryOptionCombos', and then closes the connection.
    It returns a JSONResponse indicating the success of the sync operation.

    Args:
        sync (DHIS2ClickHouseSyncManager): Dependency injected instance of the
        DHIS2ClickHouseSyncManager responsible for managing the sync process.

    Returns:
        JSONResponse: A response with a message indicating successful data synchronization.
    """
    try:
        await sync.sync_all(['dataValueSets', 'organisationUnits','dataElements','categoryOptionCombos'])
    finally:
        pass
    return JSONResponse(content={"message": "Data synced successfully"})
