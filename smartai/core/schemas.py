from datetime import datetime
from beanie import Document, before_event, Replace
from typing import Optional, TypeVar
from pydantic import ConfigDict, BaseModel
from pydantic import BaseModel

T = TypeVar('T')


class CommonDocumentModel(BaseModel):
    created_by: Optional[str] = None
    updated_by: Optional[str] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None

class UserModel(Document,CommonDocumentModel ):
    username: Optional[str] = None
    display_name: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    
    model_config = ConfigDict(
        parse_doc_with_default_factories= True,
        extra='allow'
    )
    @before_event(Replace)
    async def set_created_fields(self):
        if not self.created_at:
            self.created_at = datetime.utcnow()
            self.updated_at = datetime.utcnow()
        if self.created_at:
            self.updated_at = datetime.utcnow()

class ApiAuditLog(Document, CommonDocumentModel):
    path: str
    method: str
    user_id: str | None
    status_code: int
    duration_ms: float
    timestamp: datetime = datetime.utcnow()

    class Settings:
        name = "api_audit_logs"

    @before_event(Replace)
    async def set_created_fields(self):
        if not self.created_at:
            self.created_at = datetime.utcnow()
            self.updated_at = datetime.utcnow()
        if self.created_at:
            self.updated_at = datetime.utcnow()


class OutboxEvent(Document):
    aggregate: str
    payload: dict
    processed: bool = False
    created_at: datetime = datetime.utcnow()

    class Settings:
        name = "outbox"
