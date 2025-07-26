from typing import Optional
from pendulum import now
from pydantic import NaiveDatetime, ConfigDict
from beanie import PydanticObjectId as ObjectId, Document, before_event, Replace, Insert, Save

import pymongo


class UploadModel(Document):
    appName: Optional[str] = None
    appId: Optional[str] = None
    name: Optional[str] = None
    type: Optional[str] = None
    filename: str
    content_type: str
    file_id: Optional[str | ObjectId ] = None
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
    @before_event(Insert, Replace, Save)
    async def set_created_fields(self):
        if not self.created_at:
            self.created_at = now(tz="UTC")
            self.updated_at = now(tz="UTC")
            self.upload_time = now(tz="UTC")
        if self.created_at:
            self.updated_at = now(tz="UTC")
            self.upload_time = now(tz="UTC")
    class Settings:
        name = "uploads"
        indexes = [
            [
                ("appId",pymongo.TEXT),
                ("appName",pymongo.DESCENDING)
            ]
        ]