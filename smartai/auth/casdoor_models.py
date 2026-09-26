"""Pydantic models for what Casdoor sends and receives.

Casdoor's management API is camelCase (`displayName`, `emailVerified`), its OAuth
endpoints are snake_case (`access_token`, `error_description`). The models use
snake_case in Python and the wire names as aliases.

`CasdoorUser` keeps every field it does not declare (`extra="allow"`) and writes
them back on `model_dump(by_alias=True)`. That matters: `update-user` replaces
the whole record, so a model that dropped unknown fields would wipe them.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator
from pydantic.alias_generators import to_camel

__all__ = (
    "CasdoorApplication",
    "CasdoorCert",
    "CasdoorEnvelope",
    "CasdoorNamed",
    "CasdoorToken",
    "CasdoorTokenClaims",
    "CasdoorTokenError",
    "CasdoorUser",
    "NewCasdoorUser",
)


class _CamelModel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="allow")


def _list_or_empty(value: Any) -> Any:
    # Casdoor sends `null` for an empty list.
    return [] if value is None else value


class CasdoorNamed(_CamelModel):
    """A role or permission as Casdoor embeds it in a user (only `name` is used)."""

    name: str
    owner: Optional[str] = None


class CasdoorUser(_CamelModel):
    owner: str
    name: str
    #: Casdoor's user UUID; becomes the token `sub` (and `capturedBy` on records).
    id: str = ""
    display_name: str = ""
    email: str = ""
    email_verified: bool = False
    is_forbidden: bool = False
    is_deleted: bool = False
    roles: list[CasdoorNamed] = Field(default_factory=list)
    permissions: list[CasdoorNamed] = Field(default_factory=list)
    properties: dict[str, str] = Field(default_factory=dict)

    @field_validator("roles", "permissions", mode="before")
    @classmethod
    def _null_lists(cls, value: Any) -> Any:
        return _list_or_empty(value)

    @field_validator("properties", mode="before")
    @classmethod
    def _null_properties(cls, value: Any) -> Any:
        return {} if value is None else value

    @property
    def key(self) -> str:
        """`owner/name`, how Casdoor's API addresses a user."""
        return f"{self.owner}/{self.name}"

    @property
    def role_names(self) -> list[str]:
        return [role.name for role in self.roles]

    @property
    def permission_names(self) -> list[str]:
        return [permission.name for permission in self.permissions]

    def field(self, path: str) -> Any:
        """A value by its Casdoor field path, e.g. `properties.area` or `affiliation`."""
        value: Any = self.model_dump(by_alias=True)
        for part in path.split("."):
            value = value.get(part) if isinstance(value, dict) else None
        return value

    def to_api(self) -> dict[str, Any]:
        """The full record for `update-user`, unknown fields included."""
        return self.model_dump(by_alias=True, mode="json")


class NewCasdoorUser(_CamelModel):
    """Body of `add-user` for a self-registered, not yet verified account."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="forbid")

    owner: str
    name: str
    display_name: str
    email: str
    password: str
    signup_application: str
    email_verified: bool = False
    type: str = "normal-user"
    properties: dict[str, str] = Field(default_factory=dict)
    created_time: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def to_api(self) -> dict[str, Any]:
        return self.model_dump(by_alias=True, mode="json")


class CasdoorEnvelope(BaseModel):
    """`{status, msg, data}` wrapper of Casdoor's management API."""

    model_config = ConfigDict(extra="ignore")

    status: str = "ok"
    msg: str = ""
    data: Any = None

    @property
    def ok(self) -> bool:
        return self.status != "error"


class CasdoorToken(BaseModel):
    """Successful answer of `/api/login/oauth/access_token`."""

    model_config = ConfigDict(extra="ignore")

    access_token: str = Field(..., min_length=1)
    token_type: str = "Bearer"
    expires_in: Optional[int] = None
    refresh_token: Optional[str] = None
    id_token: Optional[str] = None
    scope: Optional[str] = None


class CasdoorTokenError(BaseModel):
    """OAuth error answer (`invalid_grant`, ...)."""

    model_config = ConfigDict(extra="ignore")

    error: str = "invalid_grant"
    error_description: Optional[str] = None


class CasdoorTokenClaims(BaseModel):
    """The claims of a Casdoor access token this API relies on."""

    model_config = ConfigDict(extra="allow")

    sub: str
    exp: int
    owner: Optional[str] = None
    name: Optional[str] = None


class CasdoorApplication(_CamelModel):
    owner: str = "admin"
    name: str
    #: Name of the cert Casdoor signs this application's tokens with.
    cert: str = ""
    client_id: str = ""


class CasdoorCert(_CamelModel):
    """A Casdoor cert: an X.509 certificate plus, for signing certs, its private key.

    Casdoor puts the cert's `name` in the `kid` header of the tokens it signs.
    """

    owner: str
    name: str
    #: "x509" for token-signing certs.
    type: str = ""
    #: "JWT" for token-signing certs.
    scope: str = ""
    #: "RS256", "RS512", "ES256", "ES384", "ES512", "PS256", ...
    crypto_algorithm: str = ""
    certificate: str = ""
    #: SecretStr keeps the key out of reprs, logs and tracebacks.
    private_key: SecretStr = SecretStr("")

    @property
    def has_private_key(self) -> bool:
        # A caller without admin rights may get the field empty or masked.
        return "PRIVATE KEY" in self.private_key.get_secret_value()
