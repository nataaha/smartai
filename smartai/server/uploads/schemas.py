from datetime import datetime
from typing import Any, Optional
from beanie import Document
from pendulum import DateTime, now
from pydantic import AwareDatetime, ConfigDict, Field
import pymongo


class UploadModel(Document):
    appName: Optional[str] = None
    appId: Optional[str] = None
    name: Optional[str] = None
    type: Optional[str] = None
    filename: str
    content_type: str
    upload_time: AwareDatetime = Field(default_factory=lambda: now(tz="UTC"))
    created_at: AwareDatetime = Field(default_factory=lambda:now(tz="UTC"))
    updated_at: AwareDatetime = Field(default_factory=lambda:now(tz="UTC"))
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