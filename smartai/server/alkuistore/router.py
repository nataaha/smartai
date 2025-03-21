from typing import Annotated, Any, Dict, List
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import JSONResponse
from beanie import PydanticObjectId as ObjectId
from smartai.server.alkuistore.schemas import AlkuistoreModel
from smartai.utils.encoders import mongo_json_encoder, mongo_json_encoder_decorator
from smartai.utils.query import AppQueryRequest, generate_query_params, make_pipeline

router = APIRouter(
    prefix="/alkuistore",
    tags =["alkuistore"],
    # dependencies=[Depends(getCurrentUser)]
)

@router.post("", response_model=AlkuistoreModel)
@router.post("/", response_model=AlkuistoreModel)
async def create_data(document: AlkuistoreModel):
    data = AlkuistoreModel(**document.model_dump())
    await data.save()
    return data

@router.put("", response_model=AlkuistoreModel)
@router.put("/", response_model=AlkuistoreModel)
async def create_data(document: AlkuistoreModel):
    data = AlkuistoreModel(**document.model_dump())
    await data.save()
    return data

@router.get("",response_class=JSONResponse)
@router.get("/",response_class=JSONResponse)
async def get_data(params: Annotated[AppQueryRequest, Query()]):
    dict_params = params.model_dump()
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
    aggregate = params.aggregation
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
      agg_data= await AlkuistoreModel.aggregate(aggregation_pipeline=pipeline_query_params).to_list()
      data = mongo_json_encoder(agg_data)
      return {**data[0],**{'limit': limit,'skip': skip}}
    else:
      query_params = generate_query_params(params)
      agg_data= await AlkuistoreModel.find(query_params).limit(limit).skip(skip).to_list() #.aggregate(aggregation_pipeline=default_pipeline).to_list()
      data = mongo_json_encoder(agg_data)
      return {
        'data': data,
        'total': len(data),
        'limit': limit,
        'skip': skip
      }


@router.get("/count", response_model=int)
async def get_data_count():
    count = await AlkuistoreModel.count()
    return {
        "total": count,
        "type": "alkuistore"
    }
@mongo_json_encoder_decorator
@router.get("/{id}", response_class=JSONResponse)
async def get_data_by_id(id: ObjectId):
    data = await AlkuistoreModel.find_one(AlkuistoreModel.id == id)
    if data is None:
        raise HTTPException(404)
    return data

@mongo_json_encoder_decorator
@router.put("/{id}", response_class=JSONResponse)
async def get_uischemas_by_id(id: ObjectId,document: AlkuistoreModel):
    data= await AlkuistoreModel.find_one(AlkuistoreModel.id == id).get(document._id)
    if data is None:
        raise HTTPException(status_code=404,detail="Not found")
    updated_data = AlkuistoreModel(**document.model_dump())
    await updated_data.save()
    return updated_data
  
@mongo_json_encoder_decorator
@router.delete("/{id}", response_class=JSONResponse)
async def get_uischemas_by_id(id: ObjectId):
    data = await AlkuistoreModel.find_one(AlkuistoreModel.id == id).delete()
    if data is None:
        raise HTTPException(404)
    return data
