from typing import Optional
from beanie import Document
from pydantic import ConfigDict


class UssdModel(Document):
    sessionId: Optional[str] = None
    networkCode: Optional[str] = None
    serviceCode: Optional[str] = None
    text: Optional[str] = ""
    phoneNumber: Optional[str] = None
    
    model_config = ConfigDict(
        parse_doc_with_default_factories= True,
        extra='allow'
    )


class RegistrationData:
    def __init__(self):
        self.phone_number = None
        self.name = None
        self.last_activity = None