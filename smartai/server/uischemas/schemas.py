import datetime
from typing import Any, Optional
from beanie import Document
from pydantic import ConfigDict
import pymongo


class UiSchemasModel(Document):
    appName: Optional[str] = None
    appId: Optional[str] = None
    name: Optional[str] = None
    type: str
    label: str
    action: str = "add"
    version: str ="1.0"
    description: Optional[str] = None
    uischema: dict[str,Any]
    isMenu: Optional[bool] = False
    enabled: Optional[bool] = False
    
    model_config = ConfigDict(
        parse_doc_with_default_factories= True,
        extra='allow'
    )
    class Settings:
        name = "uischemas"
        use_cache = True
        cache_expiration_time = datetime.timedelta(seconds=10)
        cache_capacity = 5
        indexes = [
            [
                ("appId",pymongo.TEXT),
                ("appName",pymongo.DESCENDING)
            ]
        ]