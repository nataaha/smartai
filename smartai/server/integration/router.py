
from typing import Any, Dict, List, Optional
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from beanie import PydanticObjectId as ObjectId
from smartai.server.integration.schemas import IntegrationModel
from smartai.utils.encoders import mongo_json_encoder, mongo_json_encoder_decorator
from smartai.utils.query import AppIntegrationQueryRequest
from smartai.utils.config import init_config
import httpx

router = APIRouter(
    prefix="/integration",
    tags =["integration"],
    # dependencies=[Depends(getCurrentUser)]
)

@router.put("", response_model=IntegrationModel)
@router.put("/", response_model=IntegrationModel)
async def create_integration(document: IntegrationModel):
    data = IntegrationModel(**document.model_dump())
    await data.save()
    return data

@router.post("",response_class=JSONResponse)
@router.post("/",response_class=JSONResponse)
async def get_integration(params: AppIntegrationQueryRequest, req: Request):
    config = await init_config()
    dhis2_config = config.get('dhis2')
    if(params.source == 'dhis2'):
      url = dhis2_config.get('url')
      username = dhis2_config.get('username')
      secret = dhis2_config.get('password')
      auth = httpx.BasicAuth(username=username, password=secret)
      query_params = { key: value for key,value in params if key not in ['source','resource'] }
      res = await req.app.http_client.get(
        f'{url}/api/{params.resource}',
        params= query_params,
        auth = auth  
      )   
      return res.json()
    else:
      return {
        'data':[]
      }
    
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
