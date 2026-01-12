from typing import Any, List, Optional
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
    id: Optional[str] = None
    phone: Optional[str] = None
    name: Optional[str] = None
    displayName: Optional[str] = None
    groups: Optional[List[str]] = None
    isDeleted: Optional[bool] = None
    isAdmin: Optional[bool] = None
    isForbidden: Optional[bool] = None
    isOnline: Optional[bool] = None
    owner: Optional[str] = None
    roles: Optional[List[Any]] = None
    permissions: Optional[List[Any]] = None
    tenant: Optional[str] = None
    phone: Optional[str] = None
    emailVerified: Optional[bool] = None
    
    model_config = ConfigDict(
        parse_doc_with_default_factories= True,
        extra='allow'
    )

class RefreshBody(BaseModel):
    token: str