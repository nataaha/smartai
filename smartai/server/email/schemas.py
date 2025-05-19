import datetime
from pathlib import Path
from typing import Any, List, Optional, Union
from beanie import Document, before_event, Replace, Insert, Save
from pydantic import ConfigDict
import pymongo
from smartai.core.schemas import CommonDocumentModel


class EmailModel(Document, CommonDocumentModel):
    appName: Optional[str] = None
    appId: Optional[str] = None
    sender: Optional[str] = None
    to: Optional[Union[str, List[str]]] = None
    cc: Optional[Union[str, List[str]]] = None
    bcc: Optional[Union[str, List[str]]] = None
    subject: str
    body: Optional[Union[str,Any]] = None
    body_html: Optional[Union[str,Any]] = None
    attachments: Optional[List[Union[str, Path]]] = None
    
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
        name = "email"
        use_cache = True
        cache_expiration_time = datetime.timedelta(seconds=10)
        cache_capacity = 5
        indexes = [
            [
                ("appId",pymongo.TEXT),
                ("appName",pymongo.DESCENDING)
            ]
        ]