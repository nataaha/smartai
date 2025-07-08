from typing import Annotated, Any
from fastapi import APIRouter, Query, Body, Depends
from fastapi.responses import JSONResponse
from beanie import PydanticObjectId as ObjectId

from smartai.auth.userModel import User
from smartai.auth.utils import get_current_user
from smartai.connection.api_client_manager import ApiClient
from smartai.core.dependencies import get_api_client
from smartai.server.integration.schemas import IntegrationModel
from smartai.utils.encoders import mongo_json_encoder_decorator
from smartai.utils.query import AppIntegrationQueryRequest

apiClientManager = Annotated[ApiClient, Depends(get_api_client)]

router = APIRouter(
    prefix="/integration",
    tags =["integration"],
    dependencies=[Depends(get_current_user)]
)


@router.put("", response_model=IntegrationModel)
@router.put("/", response_model=IntegrationModel)
async def update_integration(document: IntegrationModel):
    """
    Update a integration document.

    Args:
    - document (IntegrationModel): The Integration to be updated.

    Returns:
    - IntegrationModel: The updated Integration.
    """
    data = IntegrationModel(**document.model_dump())
    await data.save()
    return data

@router.post("", response_class=JSONResponse)
@router.post("/", response_class=JSONResponse)
async def create_integration(params: Annotated[AppIntegrationQueryRequest, Body()], api_client: apiClientManager):
    """
    Create a integration document.

    Args:
    - params (AppIntegrationQueryRequest): The Integration to be created.

    Returns:
    - JSONResponse: The created Integration.
    """
    query_params = {key: value for key, value in params.dict().items() if key not in ["source", "resource"]}
    session, url = await api_client.get_dhis2_auth_session(params=params.dict())
    if params.resource and session :
        response = await session.get(f"{url}/api/{params.resource}", params=query_params)
        if response.json() is None:
            return None
        return response.json()
    else:
        return []

@router.post("/{id}", response_class=JSONResponse)
async def create_integration_by_id(id: str, params: Annotated[AppIntegrationQueryRequest, Body()], api_client: apiClientManager):
    """Fetch data from DHIS2"""
    query_params = {key: value for key, value in params.dict().items() if key not in ["source", "resource"]}
    session, url = await api_client.get_dhis2_auth_session(params=params.dict())
    if params.resource and session :
        response = await session.get(f"{url}/api/{params.resource}/{id}", params=query_params)
        if response.json() is None:
            return None
        return response.json()
    else:
        return []

@router.get("", response_class=JSONResponse)
@router.get("/", response_class=JSONResponse)
async def get_integration(params: Annotated[AppIntegrationQueryRequest, Query()], api_client: apiClientManager):
    query_params = {key: value for key, value in params.dict().items() if key not in ["source", "resource"]}
    session, url = await api_client.get_dhis2_auth_session(params=params.dict())
    if params.resource and session :
        response = await session.get(f"{url}/api/{params.resource}", params=query_params)
        if response.json() is None:
            return None
        return response.json()
    else:
        return []

@router.get("/count", response_model=int)
async def get_integration_count(user: User=Depends(get_current_user)):
    count = await IntegrationModel.count()
    return {
        "total": count,
        "type": "integration"
    }
    
@mongo_json_encoder_decorator
@router.get("/{id}", response_class=JSONResponse)
async def get_integration_by_id(id: ObjectId):
    data= await IntegrationModel.find_one(IntegrationModel.id == id)
    if data is None:
        return None
    return data

@mongo_json_encoder_decorator
@router.put("/{id}", response_class=JSONResponse)
async def update_integration_by_id(id: ObjectId,document: IntegrationModel):
    data= await IntegrationModel.find_one(IntegrationModel.id == id).get(document._id)
    if data is None:
        return None
    updated_data = IntegrationModel(**document.model_dump())
    await updated_data.save()
    return updated_data
  
@mongo_json_encoder_decorator
@router.delete("/{id}", response_class=JSONResponse)
async def delete_integration_by_id(id: ObjectId):
    """
    Delete a integration by id.

    Args:
        id (ObjectId): The integration id to delete.

    Returns:
        JSONResponse: The deleted integration if exists, otherwise None.
    """
    data = await IntegrationModel.find_one(IntegrationModel.id == id).delete()
    if data is None:
        return None
    return data
