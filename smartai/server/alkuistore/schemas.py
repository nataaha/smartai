from typing import Any, Optional
from beanie import Document
from pydantic import ConfigDict
import pymongo


class AlkuistoreModel(Document):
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
        indexes = [
            [
                ("appId",pymongo.TEXT),
                ("appName",pymongo.DESCENDING)
            ]
        ]