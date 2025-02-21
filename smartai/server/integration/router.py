from typing import Annotated
from fastapi import APIRouter, HTTPException, Request, Query
from fastapi.responses import JSONResponse
from beanie import PydanticObjectId as ObjectId
from smartai.auth.utils import ApiClient
from smartai.server.integration.schemas import IntegrationModel
from smartai.utils.encoders import mongo_json_encoder_decorator
from smartai.utils.query import AppIntegrationQueryRequest

router = APIRouter(
    prefix="/integration",
    tags =["integration"],
    # dependencies=[Depends(getCurrentUser)]
)

api_client =ApiClient()

@router.put("", response_model=IntegrationModel)
@router.put("/", response_model=IntegrationModel)
async def create_integration(document: IntegrationModel):
    data = IntegrationModel(**document.model_dump())
    await data.save()
    return data

@router.post("", response_class=JSONResponse)
@router.post("/", response_class=JSONResponse)
async def fetch_dhis2_data(params: Annotated[AppIntegrationQueryRequest, Query()]):
    """Fetch data from DHIS2"""
    print(f"Post Params:",params)
    query_params = {key: value for key, value in params.dict().items() if key not in ["source", "resource"]}
    query_params = {key: value for key, value in params.dict().items() if key not in ["source", "resource"]}
    session, url = await api_client.get_dhis2_auth_session(params=params.dict())
    if params.resource and session :
        response = session.get(f"{url}/api/{params.resource}", params=query_params)
        return response.json()
    else:
        return []


@router.get("", response_class=JSONResponse)
@router.get("/", response_class=JSONResponse)
async def get_integration(params: Annotated[AppIntegrationQueryRequest, Query()]):
    print(f"Params:",params)
    query_params = {key: value for key, value in params.dict().items() if key not in ["source", "resource"]}
    session, url = await api_client.get_dhis2_auth_session(params=params.dict())
    if params.resource and session :
        response = session.get(f"{url}/api/{params.resource}", params=query_params)
        return response.json()
    else:
        return []
    
@router.get("/count", response_model=int)
async def get_integration_count():
    count = await IntegrationModel.count()
    return {
        "total": count,
        "type": "schemas"
    }
    
@mongo_json_encoder_decorator
@router.get("/{id}", response_class=JSONResponse)
async def get_integration_by_id(id: ObjectId):
    data= await IntegrationModel.find_one(IntegrationModel.id == id)
    if data is None:
        raise HTTPException(404)
    return data

@mongo_json_encoder_decorator
@router.put("/{id}", response_class=JSONResponse)
async def update_integration_by_id(id: ObjectId,document: IntegrationModel):
    data= await IntegrationModel.find_one(IntegrationModel.id == id).get(document._id)
    if data is None:
        raise HTTPException(status_code=404,detail="Not found")
    updated_data = IntegrationModel(**document.model_dump())
    await updated_data.save()
    return updated_data
  
@mongo_json_encoder_decorator
@router.delete("/{id}", response_class=JSONResponse)
async def delete_integration_by_id(id: ObjectId):
    data = await IntegrationModel.find_one(IntegrationModel.id == id).delete()
    if data is None:
        raise HTTPException(404)
    return data
