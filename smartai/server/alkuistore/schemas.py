import datetime
from typing import Optional
from beanie import Document, before_event, Replace, Insert, Save
from pydantic import ConfigDict
import pymongo
from smartai.core.schemas import CommonDocumentModel


class AlkuistoreModel(Document, CommonDocumentModel):
    #data_id: Optional[str] = Field(..., alias="id")
    appName: Optional[str] = None
    appId: Optional[str] = None
    name: Optional[str] = None
    type: Optional[str] = None
    pid: Optional[str] = None
    
    model_config = ConfigDict(
        parse_doc_with_default_factories= True,
        extra='allow'
    )
    @before_event(Insert, Replace, Save)
    async def set_created_fields(self):
        if not self.created_at:
            self.created_at = datetime.datetime.now()
            self.updated_at = datetime.datetime.now()
        if self.created_at:
            self.updated_at = datetime.datetime.now()

    class Settings:
        name = "alkuistore"
        use_cache = True
        cache_expiration_time = datetime.timedelta(seconds=10)
        cache_capacity = 5
        indexes = [
            [
                ("appId",pymongo.TEXT),
                ("appName",pymongo.DESCENDING)
            ]
        ]