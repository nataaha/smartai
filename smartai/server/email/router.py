from typing import Annotated, Any, Dict, List
from fastapi import APIRouter, Depends, HTTPException, Body
from fastapi.responses import JSONResponse
from beanie import PydanticObjectId as ObjectId
from smartai.auth.utils import get_current_user
from smartai.connection.email_manager import EmailSender
from smartai.core.dependencies import get_email_sender
from smartai.server.email.schemas import EmailModel
from smartai.utils.encoders import mongo_json_encoder, mongo_json_encoder_decorator
from smartai.utils.query import AppQueryRequest, generate_query_params, make_pipeline
from smartai.auth.userModel import User

router = APIRouter(
    prefix="/email",
    tags =["email"],
)
emailSenderManager = Annotated[EmailSender, Depends(get_email_sender)]

@router.put("", response_class=JSONResponse)
@router.put("/", response_class=JSONResponse)
async def create_and_update_email(document: EmailModel, email_sender: emailSenderManager, user: User=Depends(get_current_user)):
    if not user:
        return {
            "error": "Unauthorized"
        }
    data = EmailModel(**document.model_dump())
    await data.save()
    email_sent = email_sender.send_email(
        to = document.to or user.email,
        cc = document.cc,
        bcc = document.bcc,
        subject = document.subject,
        body = document.body or "",
        body_html = document.body_html, 
    )
    return {
        "status": "success" if email_sent else "failed"
    }

@router.post("",response_class=JSONResponse)
@router.post("/",response_class=JSONResponse)
async def get_email(params: Annotated[AppQueryRequest, Body()],user: User=Depends(get_current_user)):
    if not user:
        return {
            "error": "Unauthorized"
        }
    dict_params = params.model_dump()
    limit = dict_params.get('$limit') or int(params.limit) or 10
    skip = dict_params.get('$skip') or int(params.skip)  or 0

    default_pipeline: List[Dict[str,Any] | str ] = list([{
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

    if pipeline or aggregate:
      pipeline_query = make_pipeline(pipeline,params)
      aggregate_query = make_pipeline(aggregate,params)
      pipeline_query_params = [*aggregate_query,*pipeline_query,*default_pipeline]
      email = await EmailModel.aggregate(aggregation_pipeline=pipeline_query_params).to_list()
      data = mongo_json_encoder(email)
      return {**data[0],**{'limit': limit,'skip': skip}}

    else:
      query_params = generate_query_params(params)
      email = await EmailModel.find(query_params).limit(limit).skip(skip).to_list() 
      data = mongo_json_encoder(email)      
      return {
        'data': data,
        'total': len(data),
        'limit': limit,
        'skip': skip
      }
      


@router.get("/count", response_class=JSONResponse)
async def get_email_count(user=Depends(get_current_user)):
    if not user:
        return {
            "error": "Unauthorized"
        }
    count = await EmailModel.count()
    return {
        "total": count,
        "type": "email"
    }
    
@mongo_json_encoder_decorator
@router.get("/{id}", response_class=JSONResponse)
async def get_email_by_id(id: ObjectId, user: User =Depends(get_current_user)):
    if not user:
        return {
            "error": "Unauthorized"
        }
    data= await EmailModel.find_one(EmailModel.id == id)
    if data is None:
        return { "error": HTTPException(404) }
    return data

@mongo_json_encoder_decorator
@router.put("/{id}", response_class=JSONResponse)
async def get_email_by_id(id: ObjectId,document: EmailModel, user: User =Depends(get_current_user)):
    if not user:
        return {
            "error": "Unauthorized"
        }
    data= await EmailModel.find_one(EmailModel.id == id).get(document._id)
    if data is None:
        raise HTTPException(status_code=404,detail="Not found")
    updated_data = EmailModel(**document.model_dump())
    await updated_data.save()
    return updated_data
  
@mongo_json_encoder_decorator
@router.delete("/{id}", response_class=JSONResponse)
async def get_email_by_id(id: ObjectId, user: User =Depends(get_current_user)):
    if not user:
        return {
            "error": "Unauthorized"
        }
    data = await EmailModel.find_one(EmailModel.id == id).delete()
    if data is None:
        return { "error": HTTPException(404) }
    return data
