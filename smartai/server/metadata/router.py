from fastapi import APIRouter, HTTPException, Request, Depends
from fastapi.responses import JSONResponse
from beanie import PydanticObjectId as ObjectId
from smartai.auth.utils import get_current_user
from smartai.server.metadata.schemas import MetadataModel
from smartai.utils.encoders import mongo_json_encoder, mongo_json_encoder_decorator

router = APIRouter(
    prefix="/metadata",
    tags =["metadata"],
    dependencies=[Depends(get_current_user)]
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

    metadata = await MetadataModel.aggregate(aggregation_pipeline=pipeline).to_list()
    data = mongo_json_encoder(metadata)
    return data


@router.get("/count", response_class=JSONResponse)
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
