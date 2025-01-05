from typing import Optional
from beanie import Document
from pydantic import ConfigDict
import pymongo


class IntegrationModel(Document):
    appName: Optional[str] = None
    appId: Optional[str] = None
    name: Optional[str] = None
    source: Optional[str] = 'dhis2'
    resource: Optional[str] = None
    fields: Optional[str]='id,name,code'
    
    model_config = ConfigDict(
        parse_doc_with_default_factories= True,
        extra='allow'
    )
    class Settings:
        name = "integration"
        indexes = [
            [
                ("appId",pymongo.TEXT),
                ("appName",pymongo.DESCENDING)
            ]
        ]