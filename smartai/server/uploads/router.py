import datetime
from io import BytesIO
import os
from pathlib import Path
from typing import Annotated, Any
import pendulum
import tempfile

from fastapi import APIRouter, HTTPException, Request, UploadFile, Depends, BackgroundTasks, Query
from fastapi.datastructures import QueryParams
from fastapi.responses import JSONResponse, StreamingResponse, FileResponse
from fastapi.templating import Jinja2Templates
from beanie import PydanticObjectId as ObjectId

from smartai.auth.utils import get_current_user
from smartai.connection.mongodb_manager import MongoDBManager
from smartai.core.dependencies import get_mongo_client
from smartai.core.utils.helpers import is_pydantic_object_id
from smartai.server.alkuistore.schemas import AlkuistoreModel
from smartai.server.uploads.schemas import UploadModel
from smartai.utils.encoders import mongo_json_encoder, mongo_json_encoder_decorator
from smartai.utils.query import AppQueryRequest
from smartai.utils.optional import MissingExtraError, require

templates = Jinja2Templates(directory="smartai/templates")

router = APIRouter(
    prefix="/upload",
    tags =["upload"],
    dependencies=[Depends(get_current_user)]
)

@router.post("", response_model=UploadModel)
@router.post("/", response_model=UploadModel)
async def create_upload(
    file: UploadFile | None = None,
    description: str = None,
    db_client: MongoDBManager = Depends(get_mongo_client)
) -> UploadModel:
    """Uploads a file to GridFS and saves the file metadata to the database.

    Args:
        file (UploadFile): The file to upload.
        request (Request, optional): The request object. Defaults to None.
        description (str, optional): A description of the file. Defaults to None.

    Returns:
        UploadModel: A dictionary containing the message, file_id, and filename.
    """
    try:
        #file_system = db_client.get("fs")
        file_system = await db_client.get_gridfs_client()
        file_id = await file_system.upload_from_stream(
            filename=file.filename, 
            source = file.file,
            metadata={"contentType": file.content_type}
        )
        file_metadata = UploadModel(
            filename=file.filename,
            content_type=file.content_type,
            description=description,
            upload_id= file_id
        )
        await file_metadata.insert()
        return file_metadata
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.put("", response_model=UploadModel)
@router.put("/", response_model=UploadModel)
async def update_upload(document: UploadModel) -> UploadModel:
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
async def get_upload_by_id(id: ObjectId | str):
    data = await UploadModel.find_one(UploadModel.id == id)
    
    if data is None:
        file_meta_by_file = await UploadModel.find_one(UploadModel.file_id == id)
        if not file_meta_by_file:
            raise HTTPException(status_code=404, detail="File not found")
        else:
            data = file_meta_by_file
    return data

    #file_path = f"uploads/{data.filename}"
    #return FileResponse(file_path, media_type=data.content_type)

@router.get("/{id}/download")
async def get_file(id: ObjectId | str ,db_client: MongoDBManager = Depends(get_mongo_client)):
    if is_pydantic_object_id(id):
        file_oid = ObjectId(id)
        file_meta = await UploadModel.get(file_oid)
        if file_meta is None:
            raise HTTPException(status_code=404, detail="File not found")   
    else:
        file_meta_by_file = await UploadModel.find_one(UploadModel.file_id == id)
        if not file_meta_by_file:
            raise HTTPException(status_code=404, detail="File not found")
        else:
            file_meta = file_meta_by_file
    try:
        # Create a stream to download the file
        #fs = db_client.get('fs')
        fs = await db_client.get_gridfs_client()
        stream = BytesIO()
        await fs.download_to_stream(file_meta.upload_id, stream)
        stream.seek(0)

        return StreamingResponse(stream, media_type=file_meta.content_type, headers={"Content-Disposition": f"attachment; filename={file_meta.filename}"})

    except Exception as e:
        raise HTTPException(status_code=500, detail="File download failed")
    
@router.delete("/{id}")
async def delete_upload(id: ObjectId | str, req: Request,db_client: Any = Depends(get_mongo_client)):
    if is_pydantic_object_id(id):
        file_oid = ObjectId(id)
        data = await UploadModel.get(file_oid)
        if data is None:
            raise HTTPException(status_code=404, detail="File not found")
    else:  
        file_meta_by_file = await UploadModel.find_one(UploadModel.file_id == id)
        if not file_meta_by_file:
            raise HTTPException(status_code=404, detail="File not found")
        else:
            data = file_meta_by_file
    try:
        #fs = db_client.get('fs')
        fs = await db_client.get_gridfs_client()
        await fs.delete(data.upload_id)
        await data.delete()
        return {
            "id": id,
            "action":"deleted",
            "message": "File deleted successfully"
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail="File not deleted")

@router.get("/pdf/{id}", response_model= None)
async def generate_pdf(
    id: ObjectId | str, 
    params: Annotated[AppQueryRequest, Query()],
    background_tasks: BackgroundTasks,
    ):
    """
    Generate a PDF document for the given `id` using the `certificate.html` template.

    Args:
        id (ObjectId | str): The id of the document to generate.
        params (AppQueryRequest): The query parameters to use for generating the PDF.
        background_tasks (BackgroundTasks): The background tasks to add the PDF deletion task to.

    Returns:
        FileResponse: The generated PDF file as a `FileResponse`.

    Raises:
        HTTPException: If the PDF generation fails.
    """
    try:
        HTML = require("weasyprint", "pdf").HTML
        qrcode = require("qrcode", "pdf")
    except MissingExtraError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    import base64
    from io import BytesIO

    def generate_qr_code(data: str) -> str:
        qr = qrcode.QRCode(version=1, box_size=10, border=4)
        qr.add_data(data)
        qr.make(fit=True)
        img = qr.make_image(fill_color="black", back_color="white")
        
        buffered = BytesIO()
        img.save(buffered, format="PNG")
        img_str = base64.b64encode(buffered.getvalue()).decode()
        return f"data:image/png;base64,{img_str}"
    try:
        #if user.id is not None:
        template = templates.get_template("certificate.html")
        data_raw = await AlkuistoreModel.find_one(AlkuistoreModel.id == id)
        if data_raw is None:
            return None
        data = data_raw.model_dump()
        if not data_raw.approval4:
            data['issue_date'] = None
            data['expiry_date']
        html_content = template.render({ 
            **data, 
            "now": datetime.datetime.now().strftime("%Y-%m-%d"), 
            "issue_date": pendulum.parse(data_raw.approval4.get('approved_at')).format('DD-MM-YYYY'),
            "expiry_date": pendulum.parse(data_raw.approval4.get('approved_at')).add(years=1).format('DD-MM-YYYY'),
            "qr_code_url": generate_qr_code(f"Accreditation for { data_raw.profile.get('legalName')} { id } { data_raw.approval4.get('status') }")
        })
        pdf_bytes = HTML(string=html_content).write_pdf()
               
        with tempfile.NamedTemporaryFile(delete=False, suffix=".pdf") as tmp:
            tmp.write(pdf_bytes)
            temp_file_path = tmp.name
        background_tasks.add_task(lambda: Path(temp_file_path).unlink())
        return FileResponse(
            temp_file_path,
            media_type='application/pdf',
            filename=f'document { data_raw.profile.get('id')}.pdf'       
         )

    except HTTPException:
        if 'temp_file_path' in locals() and os.path.exists(temp_file_path):
            os.unlink(temp_file_path)
        raise
    except Exception as e:
        if 'temp_file_path' in locals() and os.path.exists(temp_file_path):
            os.unlink(temp_file_path)
        raise HTTPException(
            status_code=500,
            detail=f"PDF generation failed: {str(e)}"
        )
