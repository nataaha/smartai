from typing import Optional
from beanie import Document
from pendulum import now
from pydantic import NaiveDatetime, ConfigDict
from beanie import PydanticObjectId as ObjectId
import pymongo


class UploadModel(Document):
    appName: Optional[str] = None
    appId: Optional[str] = None
    name: Optional[str] = None
    type: Optional[str] = None
    filename: str
    content_type: str
    upload_id: Optional[str | ObjectId ] = None
    upload_time: Optional[NaiveDatetime] = now(tz="UTC")
    created_at: Optional[NaiveDatetime] = now(tz="UTC")
    updated_at: Optional[NaiveDatetime] = now(tz="UTC")
    description: Optional[str] = None
    
    model_config = ConfigDict(
        parse_doc_with_default_factories= True,
        extra='allow',
        arbitrary_types_allowed=True
    )
    class Settings:
        name = "uploads"
        indexes = [
            [
                ("appId",pymongo.TEXT),
                ("appName",pymongo.DESCENDING)
            ]
        ]