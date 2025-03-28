import datetime
from typing import Any, Optional
from beanie import Document
from pydantic import ConfigDict, Field
import pymongo


class AlkuistoreModel(Document):
    #data_id: Optional[str] = Field(..., alias="id")
    appName: Optional[str] = None
    appId: Optional[str] = None
    name: Optional[str] = None
    type: Optional[str] = None
    
    model_config = ConfigDict(
        parse_doc_with_default_factories= True,
        extra='allow'
    )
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