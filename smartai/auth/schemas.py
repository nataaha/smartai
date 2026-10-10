"""Request/response models for the mobile auth endpoints (`/auth/*`)."""

from __future__ import annotations

import re
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
PHONE_RE = re.compile(r"^\+\d{7,15}$")
#: RFC 7636 §4.1 code_verifier.
CODE_VERIFIER_RE = re.compile(r"^[A-Za-z0-9\-._~]{43,128}$")


class Claims(BaseModel):
    """What the app reads from the access token (it decodes, it does not verify)."""

    sub: str
    exp: int
    name: Optional[str] = None
    email: Optional[str] = None
    preferred_username: Optional[str] = None
    roles: list[Literal["enumerator", "supervisor", "admin"]] = Field(default_factory=list)
    #: Extra grants; the roles already imply their own permissions.
    permissions: list[str] = Field(default_factory=list)
    #: Project / area shown in the UI.
    org: Optional[str] = None
    #: Casdoor organisation and `org/group` names (form permissions).
    organization: Optional[str] = None
    groups: list[str] = Field(default_factory=list)


class TokenResponse(BaseModel):
    """Shared by login, callback and refresh."""

    access_token: str
    #: Same value; older clients read `token`.
    token: str
    token_type: Literal["Bearer"] = "Bearer"
    expires_in: int
    claims: Claims


class PasswordLoginRequest(BaseModel):
    # Plain strings: a malformed login must be a 400 ("invalid credentials"),
    # not FastAPI's 422, which the app shows as "server unreachable".
    username: str = ""
    password: str = ""


class CodeExchangeRequest(BaseModel):
    """Mobile SSO: the code Casdoor issued after the app's PKCE authorize request."""

    model_config = ConfigDict(extra="ignore")

    code: str = Field(..., min_length=1, max_length=2048)
    state: Optional[str] = Field(default=None, max_length=2048)
    code_verifier: str
    redirect_uri: Optional[str] = Field(default=None, max_length=2048)

    @field_validator("code_verifier")
    @classmethod
    def _rfc7636(cls, v: str) -> str:
        if not CODE_VERIFIER_RE.match(v):
            raise ValueError("code_verifier must be 43-128 unreserved characters (RFC 7636)")
        return v


class RegisterRequest(BaseModel):
    name: str = Field(..., max_length=100)
    email: str = Field(..., max_length=254)
    phone: Optional[str] = None
    password: str = Field(..., max_length=128)

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        v = " ".join(v.split())
        if not v:
            raise ValueError("name is required")
        return v

    @field_validator("email")
    @classmethod
    def _email(cls, v: str) -> str:
        v = v.strip().lower()
        if not EMAIL_RE.match(v):
            raise ValueError("invalid email address")
        return v

    @field_validator("phone")
    @classmethod
    def _phone(cls, v: Optional[str]) -> Optional[str]:
        if v is None or not v.strip():
            return None
        v = v.strip()
        if not PHONE_RE.match(v):
            raise ValueError("phone must be E.164, e.g. +256700000000")
        return v

    @field_validator("password")
    @classmethod
    def _password(cls, v: str) -> str:
        if len(v) < 10 or not any(ch.isdigit() for ch in v):
            raise ValueError("password must be at least 10 characters and contain a digit")
        return v


class RegisterResponse(BaseModel):
    status: Literal["pending_verification"] = "pending_verification"


class SessionRevokeResponse(BaseModel):
    revoked: int


class DirectoryEntry(BaseModel):
    name: str
    display_name: Optional[str] = Field(default=None, serialization_alias="displayName")


class Directory(BaseModel):
    """The roles and groups of the caller's Casdoor organisation, for permission pickers."""

    model_config = ConfigDict(serialize_by_alias=True)

    organization: Optional[str] = None
    roles: list[DirectoryEntry] = Field(default_factory=list)
    groups: list[DirectoryEntry] = Field(default_factory=list)
    #: The roles this API's own tokens carry (mapped from Casdoor roles).
    app_roles: list[str] = Field(default_factory=list, serialization_alias="appRoles")
    #: False when Casdoor could not be asked: type role and group names by hand.
    available: bool = True
