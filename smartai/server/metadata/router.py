from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from beanie import PydanticObjectId as ObjectId
from smartai.server.metadata.schemas import MetadataModel
from smartai.utils.encoders import mongo_json_encoder, mongo_json_encoder_decorator

router = APIRouter(
    prefix="/metadata",
    tags =["metadata"],
    # dependencies=[Depends(getCurrentUser)]
)

@router.post("", response_model=MetadataModel)
@router.post("/", response_model=MetadataModel)
async def create_metadata(document: MetadataModel):
    data = MetadataModel(**document.model_dump())
    await data.save()
    return data

@router.put("", response_model=MetadataModel)
@router.put("/", response_model=MetadataModel)
async def update_metadata(document: MetadataModel):
    data = MetadataModel(**document.model_dump())
    await data.save()
    return data

@router.get("",response_class=JSONResponse)
@router.get("/",response_class=JSONResponse)
async def get_metadata(req: Request, skip:int = 0, limit:int =10):
    
    params = req.query_params
    limit = params.get('$limit') or limit
    skip = params.get('$skip') or skip
    from_collection = params.get('from') or 'alkuistore'
    skip = int(skip) if int(skip) > 0 else 0
    limit = int(limit) if int(limit) > 0 else 10
    pipeline = params.get('pipeline') or [{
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
    }]
    aggregate = params.get('aggregation') or []
    filter_model = params.get('filterModel')
    if filter_model:
        filter_model_items = filter_model.get('items') or []
        filter_model_operator = filter_model.get('logicOperator') or 'or'
        filter_model_quick_operator = filter_model.get('quickFilterLogicOperator') or 'and'
        filter_model_quick_value = filter_model.get('quickFilterValues') or 'and'
    else:
        pass
    """
    makePipelineQuery = makePipeline(pipeline,params)
    makeAggregateQuery = makePipeline(aggregate,params)
    makeFilterModelQuery = makeFilterModel(filterModelItems,filterModelOperator)
    """
    metadata = await MetadataModel.aggregate(aggregation_pipeline=pipeline).to_list()
    data = mongo_json_encoder(metadata)
    return data[0]


@router.get("/count", response_model=int)
async def get_metadata_count():
    count = await MetadataModel.count()
    return {
        "total": count,
        "type": "metadata"
    }
@mongo_json_encoder_decorator
@router.get("/{id}", response_class=JSONResponse)
async def get_metadata_by_id(id: ObjectId):
    data = await MetadataModel.find_one(MetadataModel.id == id)
    if data is None:
        raise HTTPException(404)
    return data
