from typing import Optional
from beanie import Document
from pydantic import BaseModel, ConfigDict

class User(BaseModel):
    username: Optional[str] = None
    email: Optional[str] = None
    
    model_config = ConfigDict(
        parse_doc_with_default_factories= True,
        extra='allow'
    )
    # Add more fields as needed

class UserResponse(BaseModel):
    username: Optional[str] = None
    email: Optional[str] = None
    
    model_config = ConfigDict(
        parse_doc_with_default_factories= True,
        extra='allow'
    )