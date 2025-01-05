
#import aiofiles
from io import BytesIO
from typing import Any
from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from fastapi.datastructures import QueryParams
from fastapi.responses import JSONResponse, StreamingResponse
from beanie import PydanticObjectId as ObjectId
from smartai.server.uploads.schemas import UploadModel
from smartai.utils.encoders import mongo_json_encoder, mongo_json_encoder_decorator

router = APIRouter(
    prefix="/upload",
    tags =["upload"],
    # dependencies=[Depends(getCurrentUser)]
)

@router.post("",response_model=UploadModel)
@router.post("/",response_model=UploadModel)
async def upload_file(
    file: UploadFile = File(...),
    req: Request = None,
    description: str = None
) -> dict[str, Any]:
  print(f"File request:",req)
  #print(f"File :",file)
  file = req.file
  try:
    # Save file to disk
    #file_path = f"uploads/{file.filename}"
    #async with aiofiles.open(file_path, "wb") as out_file:
    #    content = await file.read()
    #    await out_file.write(content)
    fs: Any = req.app.db_conn.get('fs')
    print(f"F:{ fs }")
    file_id: Any = await fs.upload_from_stream(file.filename, file.file, metadata={"contentType": file.content_type})
    # Save file metadata to the database
    file_metadata = UploadModel(
        filename=file.filename,
        content_type=file.content_type,
        description=description,
    )
    await file_metadata.insert()

    return {
      "message": "File uploaded successfully", 
      "file_id": str(file_metadata.id), 
      "filename": file.filename
    }
  except Exception as e:
    raise HTTPException(status_code=500, detail=str(e))

@router.put("", response_model=UploadModel)
@router.put("/", response_model=UploadModel)
async def create_upload(document: UploadModel) -> UploadModel:
    data = UploadModel(**document.model_dump())
    await data.save()
    return data

@router.get("",response_class=JSONResponse)
@router.get("/",response_class=JSONResponse)
async def get_upload(req: Request, skip:int = 0, limit:int =10) -> Any:
    
    params: QueryParams = req.query_params
    limit = params.get('$limit') or limit
    skip = params.get('$skip') or skip
    from_collection:str = params.get('from') or 'alkuistore'
    skip = int(skip) if int(skip) > 0 else 0
    limit = int(limit) if int(limit) > 0 else 10
    pipeline: str | list = params.get('pipeline') or [{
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
    aggregate: str | list = params.get('aggregation') or []
    filter_model: str | None = params.get('filterModel')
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
    uploads = await UploadModel.aggregate(aggregation_pipeline=pipeline).to_list()
    data = mongo_json_encoder(uploads)
    return data[0]


@router.get("/count", response_model=int)
async def get_upload_count():
    count = await UploadModel.count()
    return {
        "total": count,
        "type": "metadata"
    }
@mongo_json_encoder_decorator
@router.get("/{id}", response_class=JSONResponse)
async def get_upload_by_id(id: ObjectId):
    data = await UploadModel.find_one(UploadModel.id == id)
    
    if data is None:
        raise HTTPException(404)
    return data

    #file_path = f"uploads/{data.filename}"
    #return FileResponse(file_path, media_type=data.content_type)

@router.get("/{id}/download")
async def get_file(file_id: str,req: Request):
    try:
        file_oid = ObjectId(file_id)
        fs = req.app.db_conn.get('fs')
        print(f"F:{ fs }")

        # Check if file exists
        file_meta = await UploadModel.get(file_oid)
        print(f"FMeta:{ file_meta }")
        if not file_meta:
            raise HTTPException(status_code=404, detail="File not found")

        # Create a stream to download the file
        stream = BytesIO()
        await fs.download_to_stream(file_oid, stream)
        stream.seek(0)

        return StreamingResponse(stream, media_type=file_meta.content_type, headers={"Content-Disposition": f"attachment; filename={file_meta.filename}"})

    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

