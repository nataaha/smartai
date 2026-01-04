from uuid import uuid4
from beanie import Document
from pydantic import Field
from datetime import datetime,timezone
from typing import Optional


class Device(Document):
    user_id: str
    public_key_pem: str
    revoked: bool = False
    revoked_at: datetime | None = None
    rotated_at: datetime | None = None
    ios_attested: bool = False
    android_attested: bool = False
    integrity_level: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    class Settings:
        name = "devices"


class RefreshToken(Document):
    user_id: str
    device_id: str
    token_hash: str
    revoked: bool = False
    expires_at: datetime
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    class Settings:
        name = "refresh_tokens"


class AuditLog(Document):
    user_id: Optional[str]
    device_id: Optional[str]
    event: str
    ip: str
    country: Optional[str] = None
    city: Optional[str] = None
    asn: Optional[int] = None
    org: Optional[str] = None
    user_agent: str
    risk_score: int = 0
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    class Settings:
        name = "audit_logs"

class OAuthState(Document):
    auth_state_id: str = Field(default_factory=lambda: str(uuid4()))
    nonce: str | None = None
    redirect_uri: str | None = None
    code_verifier_hash: str |  None = None
    tenant_id: Optional[str] = None 
    used: bool = False
    expires_at: datetime

    class Settings:
        name = "oauth_states"

class RevokedUser(Document):
    user_id: str
    reason: str | None = None
    revoked_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    class Settings:
        name = "revoked_users"

class RevokedToken(Document):
    jti: str
    reason: str | None = None
    revoked_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    expires_at: datetime

    class Settings:
        name = "revoked_tokens"
        indexes = ["jti", "expires_at"]
