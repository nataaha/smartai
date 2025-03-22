
from typing import Annotated, Any, Dict, List
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse
from beanie import PydanticObjectId as ObjectId
from smartai.auth.utils import get_user_from_session, get_user_groups, get_user_permissions, get_current_user
from smartai.server.uischemas.schemas import UiSchemasModel
from smartai.server.uischemas.utils import process_result_data
from smartai.utils.encoders import mongo_json_encoder, mongo_json_encoder_decorator
from smartai.utils.query import AppQueryRequest, generate_query_params, make_pipeline
from smartai.auth.userModel import User

router = APIRouter(
    prefix="/uischemas",
    tags =["uischemas"],
    # dependencies=[Depends(getCurrentUser)]
)

@router.post("", response_model=UiSchemasModel)
@router.post("/", response_model=UiSchemasModel)
async def create_uischemas(document: UiSchemasModel):
    data = UiSchemasModel(**document.model_dump())
    await data.save()
    return data
@router.put("", response_model=UiSchemasModel)
@router.put("/", response_model=UiSchemasModel)
async def update_uischemas(document: UiSchemasModel):
    data = UiSchemasModel(**document.model_dump())
    await data.save()
    return data

@router.get("",response_class=JSONResponse)
@router.get("/",response_class=JSONResponse)
async def get_uischemas(params: Annotated[AppQueryRequest, Query()],user: User=Depends(get_current_user)):
    dict_params = params.model_dump()
    print(f"dict_params: {dict_params}")
    print(f"params: {params}")
    print(f"user: {user}")
    limit = dict_params.get('$limit') or int(params.limit) or 10
    skip = dict_params.get('$skip') or int(params.skip)  or 0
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
    aggregate = params.aggregation or []
    filter_model = params.filterModel
    if filter_model:
        filter_model_items = filter_model.items or []
        filter_model_operator = filter_model.logicOperator or 'or'
        filter_model_quick_operator = filter_model.quickFilterLogicOperator or 'and'
        filter_model_quick_value = filter_model.quickFilterValues or 'and'
    else:
        pass
    """
    makePipelineQuery = makePipeline(pipeline,params)
    makeAggregateQuery = makePipeline(aggregate,params)
    makeFilterModelQuery = makeFilterModel(filterModelItems,filterModelOperator)
    """
    if pipeline or aggregate:
      pipeline_query = make_pipeline(pipeline,params)
      aggregate_query = make_pipeline(aggregate,params)
      pipeline_query_params = [*aggregate_query,*pipeline_query,*default_pipeline]
      uischemas = await UiSchemasModel.aggregate(aggregation_pipeline=pipeline_query_params).to_list()
      data = mongo_json_encoder(uischemas)
      return {**data[0],**{'limit': limit,'skip': skip}}
    else:
      query_params = generate_query_params(params)
      uischemas = await UiSchemasModel.find(query_params).limit(limit).skip(skip).to_list() #.aggregate(aggregation_pipeline=default_pipeline).to_list()
      data = mongo_json_encoder(uischemas)
      user_permissions = await get_user_groups(user)
      print(f"user_permissions: {user_permissions}")
      processed_data = process_result_data(data = data, user={
          'userGroups': user_permissions,
        })
      return {
        'data': processed_data,
        'total': len(processed_data),
        'limit': limit,
        'skip': skip
      }
      


@router.get("/count", response_class=JSONResponse)
async def get_uischemas_count(user=Depends(get_current_user)):
    count = await UiSchemasModel.count()
    return {
        "total": count,
        "type": "uischemas"
    }
    
@mongo_json_encoder_decorator
@router.get("/{id}", response_class=JSONResponse)
async def get_uischemas_by_id(id: ObjectId):
    data= await UiSchemasModel.find_one(UiSchemasModel.id == id)
    if data is None:
        raise HTTPException(404)
    return data

@mongo_json_encoder_decorator
@router.put("/{id}", response_class=JSONResponse)
async def get_uischemas_by_id(id: ObjectId,document: UiSchemasModel):
    data= await UiSchemasModel.find_one(UiSchemasModel.id == id).get(document._id)
    if data is None:
        raise HTTPException(status_code=404,detail="Not found")
    updated_data = UiSchemasModel(**document.model_dump())
    await updated_data.save()
    return updated_data
  
@mongo_json_encoder_decorator
@router.delete("/{id}", response_class=JSONResponse)
async def get_uischemas_by_id(id: ObjectId):
    data = await UiSchemasModel.find_one(UiSchemasModel.id == id).delete()
    if data is None:
        raise HTTPException(404)
    return data
