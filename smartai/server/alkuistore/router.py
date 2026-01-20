from typing import Annotated, Any, Dict, List
from fastapi import APIRouter, Body, Depends, HTTPException
from fastapi.responses import JSONResponse
from beanie import PydanticObjectId as ObjectId
from smartai.auth.userModel import User
from smartai.core.utils.helpers import is_pydantic_object_id
from smartai.server.alkuistore.schemas import AlkuistoreModel
from smartai.utils.encoders import mongo_json_encoder, mongo_json_encoder_decorator
from smartai.utils.query import AppQueryRequest, generate_query_params, make_pipeline
from smartai.auth.utils import can_user_approve, can_user_delete, get_current_user


router = APIRouter(
    prefix="/alkuistore",
    tags =["alkuistore"],
)

@router.put("/{id}", response_model=AlkuistoreModel )
async def update_data(id: ObjectId | str, document: Annotated[AlkuistoreModel,Body()],user: User=Depends(get_current_user)):
  print(f"{is_pydantic_object_id(id)}:{is_pydantic_object_id(document.pid)}:ID:{id}::: doc::{document}")
  try:
    if is_pydantic_object_id(id) and is_pydantic_object_id(document.pid):
      old_document = await AlkuistoreModel.get(id)
      if old_document is None:
        document.created_by = user.id
      document.updated_by = user.id
      data = AlkuistoreModel(**document.model_dump())
      await data.save()
      return data
    else:
      old_document = await AlkuistoreModel.get(ObjectId(document.pid))
      document = AlkuistoreModel.set({AlkuistoreModel.id: ObjectId(id)})
      if old_document is None:
        document.created_by = user.id
      document.updated_by = user.id
      data = AlkuistoreModel(**document.model_dump())
      await data.save()
      return data
  except Exception as e:
     print(f"Error: {e}")
     return document
  
@router.put("", response_model=AlkuistoreModel | List[AlkuistoreModel])
@router.put("/", response_model=AlkuistoreModel | List[AlkuistoreModel])
async def create_data(document: Annotated[AlkuistoreModel | List[AlkuistoreModel], Body()],user: User=Depends(get_current_user)):

  if isinstance(document, AlkuistoreModel):
    old_document = await AlkuistoreModel.find_one(AlkuistoreModel.id == ObjectId(document.pid)).get(ObjectId(document.pid))
    if old_document is None:
      document.created_by = user.id
    document.updated_by = user.id
    data = AlkuistoreModel(**document.model_dump())
    await data.save()
    return data
  else:
    for doc in document:
      old_doc = await AlkuistoreModel.get(ObjectId(doc.pid))
      if old_doc is None:
        doc.created_by = user.id
      doc.updated_by = user.id
      data = AlkuistoreModel(**doc.model_dump())
      await data.save()
    return document
  

     

@router.post("",response_class=JSONResponse)
@router.post("/",response_class=JSONResponse)
async def get_data(params: Annotated[AppQueryRequest, Body()],user: User=Depends(get_current_user)):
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
    
    if pipeline or aggregate:
      pipeline_query = make_pipeline(pipeline,params)
      aggregate_query = make_pipeline(aggregate,params)
      pipeline_query_params = [*aggregate_query,*pipeline_query,*default_pipeline]
      # Test if user has permissions to approve or is Admin
      if can_user_approve(user):
        agg_data= await AlkuistoreModel.aggregate(aggregation_pipeline=pipeline_query_params).to_list()
      else:
        agg_data= await AlkuistoreModel.find(AlkuistoreModel.created_by == user.id).aggregate(aggregation_pipeline=pipeline_query_params).to_list()
      data = mongo_json_encoder(agg_data)
      if len(data) == 0:
        return {'data': [],'total': 0,'limit': limit,'skip': skip}
      return {**data[0],**{'limit': limit,'skip': skip}}
    else:
      query_params = generate_query_params(params)
      if can_user_approve(user):
        agg_data= await AlkuistoreModel.find(query_params).limit(limit).skip(skip).to_list()
      else:
        agg_data= await AlkuistoreModel.find(AlkuistoreModel.created_by == user.id).find(query_params).limit(limit).skip(skip).to_list() 
      data = mongo_json_encoder(agg_data)
      return {
        'data': data,
        'total': len(data),
        'limit': limit,
        'skip': skip
      }


@router.get("/count", response_model=int)
async def get_data_count(user: User=Depends(get_current_user)):
    count = await AlkuistoreModel.find(AlkuistoreModel.created_by == user.id).count()
    return {
        "total": count,
        "type": "alkuistore"
    }
@mongo_json_encoder_decorator
@router.get("/{id}", response_class=JSONResponse)
async def get_data_by_id(id: ObjectId | str,user: User=Depends(get_current_user)):
    if can_user_approve(user):
        if id == 'latest':
            data = await AlkuistoreModel.find_many().sort(-AlkuistoreModel.created_at).first_or_none()
            return data
        else:
            data = await AlkuistoreModel.find(AlkuistoreModel.id == id).first_or_none()
            return data
    else:
        if id == 'latest':
            data = await AlkuistoreModel.find_many(AlkuistoreModel.created_by == user.id).sort(-AlkuistoreModel.created_at).first_or_none()
            return data
        else:
          data = await AlkuistoreModel.find(AlkuistoreModel.created_by == user.id).find(AlkuistoreModel.id == id).first_or_none()
          return data


@router.delete("/{id}", response_class=JSONResponse)
async def delete_data_by_id(id: ObjectId | str, user: User=Depends(get_current_user)):
    if can_user_delete(user):
        if is_pydantic_object_id(id):
            file_oid = ObjectId(id)
            try:
                data = await AlkuistoreModel.find(AlkuistoreModel.id == file_oid).delete()
                print(f"Deleted { data}")
                return {
                    "id": id,
                    "action":"deleted",
                    "message": "File deleted successfully"
                }
            except Exception as e:
                raise HTTPException(status_code=500, detail="File not deleted")
              
        else:
            raise HTTPException(status_code=500, detail="File not deleted")
    else:
        if is_pydantic_object_id(id):
            file_oid = ObjectId(id)
            try:
                data = await AlkuistoreModel.find(AlkuistoreModel.created_by == user.id ).find(AlkuistoreModel.id == id).delete()
                print(f"Deleted by user { data}")
                return {
                    "id": id,
                    "action":"deleted",
                    "message": "File deleted successfully"
                }
            except Exception as e:
                raise HTTPException(status_code=500, detail="File not deleted")
        else:
            raise HTTPException(status_code=500, detail="File not deleted")
