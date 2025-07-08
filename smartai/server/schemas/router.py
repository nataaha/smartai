
from typing import Annotated, Any, Dict, List
from fastapi import APIRouter, HTTPException, Body, Depends
from fastapi.responses import JSONResponse
from beanie import PydanticObjectId as ObjectId
from smartai.auth.userModel import User
from smartai.auth.utils import get_current_user
from smartai.server.schemas.schemas import SchemasModel
from smartai.utils.encoders import mongo_json_encoder, mongo_json_encoder_decorator
from smartai.utils.query import AppQueryRequest, generate_query_params, make_pipeline

router = APIRouter(
    prefix="/schemas",
    tags =["schemas"],
    # dependencies=[Depends(getCurrentUser)]
)

@router.put("", response_model=SchemasModel)
@router.put("/", response_model=SchemasModel)
async def create_and_update_schemas(document: SchemasModel,user: User=Depends(get_current_user)):
    if not user:
        return {
            "error": "Unauthorized"
        }
    else:
      data = SchemasModel(**document.model_dump())
      await data.save()
      return data

@router.post("",response_class=JSONResponse)
@router.post("/",response_class=JSONResponse)
async def get_schemas(params: Annotated[AppQueryRequest, Body()],user: User=Depends(get_current_user)):
    if not user:
        return {
            "error": "Unauthorized"
        }
    else:
      limit = int(params.limit) or 10
      skip = int(params.skip) or 0
      #from_collection = params.from_store or 'alkuistore'

      default_pipeline: List[Dict[str,Any]] = list([{
          "$facet":{
            "metadata": [
              {
                "$count" : "total"
              }
            ],
            "data": [
              {
                "$skip": skip
              },
              {
                "$limit":limit
              }
            ],
          }
        },
        {
          "$unwind": "$metadata"
        },
        {
          "$project":{
            "total": "$metadata.total",
            "data": 1
          }
      }])
      pipeline = params.pipeline
      """
      makePipelineQuery = makePipeline(pipeline,params)
      makeAggregateQuery = makePipeline(aggregate,params)
      makeFilterModelQuery = makeFilterModel(filterModelItems,filterModelOperator)
      """
      if pipeline:
        pipeline_query = make_pipeline(pipeline,params)
        pipeline_query_params = [*pipeline_query,*default_pipeline]
        uischemas = await SchemasModel.aggregate(aggregation_pipeline=pipeline_query_params).to_list()
        data = mongo_json_encoder(uischemas)
        return {**data[0],**{'limit': limit,'skip': skip}}
      else:
        query_params = generate_query_params(params)
        uischemas = await SchemasModel.find(query_params).limit(limit).skip(skip).to_list() #.aggregate(aggregation_pipeline=default_pipeline).to_list()
        data = mongo_json_encoder(uischemas)
        return {
          'data': data,
          'limit': limit,
          'skip': skip
        }
      
      


@router.get("/count", response_class=JSONResponse)
async def get_schemas_count(user: User=Depends(get_current_user)):
    if not user:
        return {
            "error": "Unauthorized"
        }
    else:
      count = await SchemasModel.count()
      return {
          "total": count,
          "type": "schemas"
      }
@mongo_json_encoder_decorator
@router.get("/{id}", response_class=JSONResponse)
async def get_schemas_by_id(id: ObjectId,user: User=Depends(get_current_user)):
    if not user:
        return {
            "error": "Unauthorized"
        }
    else:
      data = await SchemasModel.find_one(SchemasModel.id == id)
      if data is None:
          raise HTTPException(404)
      return data
