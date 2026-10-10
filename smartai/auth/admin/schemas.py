"""Request/response models of `/auth/admin` (user management)."""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

from smartai.auth.access import EffectiveAccess
from smartai.auth.permissions import ActionInfo, parse_resource

#: Casdoor names of roles, groups and permissions.
NAME_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_.\-]{0,99}$"
USERNAME_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_.@\-]{0,99}$"

ResourceKind = Literal["system", "form", "integration", "dashboard", "custom"]


def _clean_names(values: Optional[list[str]]) -> Optional[list[str]]:
    if values is None:
        return None
    seen: list[str] = []
    for value in values:
        value = value.strip().rpartition("/")[2]
        if value and value not in seen:
            seen.append(value)
    return seen


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ── the caller ────────────────────────────────────────────────────────────────


class AreaCapabilities(BaseModel):
    read: bool = False
    write: bool = False
    update: bool = False
    delete: bool = False


class AdminCapabilities(BaseModel):
    users: AreaCapabilities = Field(default_factory=AreaCapabilities)
    roles: AreaCapabilities = Field(default_factory=AreaCapabilities)
    groups: AreaCapabilities = Field(default_factory=AreaCapabilities)
    permissions: AreaCapabilities = Field(default_factory=AreaCapabilities)
    #: Any of the above: show the Administration area.
    any: bool = False
    #: May pick another organisation (`?organization=`).
    manage_all_organizations: bool = False


class AccessLevel(BaseModel):
    """One row of a resource's default access: a role and the permission it holds."""

    level: str
    label: str
    actions: list[str]


class AdminMe(BaseModel):
    organization: Optional[str] = None
    application: str
    user: Optional[str] = None
    is_admin: bool = False
    capabilities: AdminCapabilities
    actions: list[ActionInfo]
    default_group: str
    #: The access levels created for each kind of resource.
    levels: dict[str, list[AccessLevel]]
    #: False when Casdoor could not be asked.
    available: bool = True


class Overview(BaseModel):
    organization: str
    users: int
    disabled_users: int
    roles: int
    groups: int
    permissions: int
    users_without_role: int


# ── users ─────────────────────────────────────────────────────────────────────


class UserOut(BaseModel):
    name: str
    id: str = ""
    display_name: str = ""
    email: str = ""
    phone: str = ""
    avatar: str = ""
    created_time: str = ""
    email_verified: bool = False
    is_admin: bool = False
    is_forbidden: bool = False
    groups: list[str] = Field(default_factory=list)
    #: Roles the user holds directly (groups and sub-roles add more: see `/access`).
    roles: list[str] = Field(default_factory=list)


class UserList(BaseModel):
    items: list[UserOut]
    total: int


class UserCreate(_Model):
    name: str = Field(pattern=USERNAME_PATTERN)
    display_name: str = Field(default="", max_length=100)
    email: str = Field(default="", max_length=254)
    phone: str = Field(default="", max_length=32)
    #: Empty: the user signs in with SSO or sets one via "forgot password".
    password: str = Field(default="", max_length=128)
    #: Default: `auth.access.default_group`.
    groups: Optional[list[str]] = None
    roles: list[str] = Field(default_factory=list)

    @field_validator("groups", "roles")
    @classmethod
    def _names(cls, value):
        return _clean_names(value)

    @field_validator("password")
    @classmethod
    def _password(cls, value: str) -> str:
        if value and (len(value) < 10 or not any(ch.isdigit() for ch in value)):
            raise ValueError("password must be at least 10 characters and contain a digit")
        return value


class UserUpdate(_Model):
    display_name: Optional[str] = Field(default=None, max_length=100)
    email: Optional[str] = Field(default=None, max_length=254)
    phone: Optional[str] = Field(default=None, max_length=32)
    password: Optional[str] = Field(default=None, max_length=128)
    is_forbidden: Optional[bool] = None
    groups: Optional[list[str]] = None
    roles: Optional[list[str]] = None

    @field_validator("groups", "roles")
    @classmethod
    def _names(cls, value):
        return _clean_names(value)

    @field_validator("password")
    @classmethod
    def _password(cls, value: Optional[str]) -> Optional[str]:
        if value and (len(value) < 10 or not any(ch.isdigit() for ch in value)):
            raise ValueError("password must be at least 10 characters and contain a digit")
        return value or None


# ── roles ─────────────────────────────────────────────────────────────────────


class RoleOut(BaseModel):
    name: str
    display_name: str = ""
    description: str = ""
    is_enabled: bool = True
    users: list[str] = Field(default_factory=list)
    groups: list[str] = Field(default_factory=list)
    #: Roles this one includes.
    roles: list[str] = Field(default_factory=list)
    #: Permissions held by this role.
    permissions: list[str] = Field(default_factory=list)
    #: Created by provisioning for a resource.
    generated: bool = False


class RoleCreate(_Model):
    name: str = Field(pattern=NAME_PATTERN)
    display_name: str = Field(default="", max_length=100)
    description: str = Field(default="", max_length=500)
    is_enabled: bool = True
    users: list[str] = Field(default_factory=list)
    groups: list[str] = Field(default_factory=list)
    roles: list[str] = Field(default_factory=list)
    permissions: list[str] = Field(default_factory=list)

    @field_validator("users", "groups", "roles", "permissions")
    @classmethod
    def _names(cls, value):
        return _clean_names(value)


class RoleUpdate(_Model):
    display_name: Optional[str] = Field(default=None, max_length=100)
    description: Optional[str] = Field(default=None, max_length=500)
    is_enabled: Optional[bool] = None
    users: Optional[list[str]] = None
    groups: Optional[list[str]] = None
    roles: Optional[list[str]] = None
    permissions: Optional[list[str]] = None

    @field_validator("users", "groups", "roles", "permissions")
    @classmethod
    def _names(cls, value):
        return _clean_names(value)


# ── groups ────────────────────────────────────────────────────────────────────


class GroupOut(BaseModel):
    name: str
    display_name: str = ""
    #: Parent group name; None for a top group.
    parent: Optional[str] = None
    type: str = "Virtual"
    is_enabled: bool = True
    members: list[str] = Field(default_factory=list)
    #: Roles every member holds.
    roles: list[str] = Field(default_factory=list)
    #: Permissions given to the group itself.
    permissions: list[str] = Field(default_factory=list)
    generated: bool = False


class GroupCreate(_Model):
    name: str = Field(pattern=NAME_PATTERN)
    display_name: str = Field(default="", max_length=100)
    parent: Optional[str] = None
    members: list[str] = Field(default_factory=list)
    roles: list[str] = Field(default_factory=list)

    @field_validator("members", "roles")
    @classmethod
    def _names(cls, value):
        return _clean_names(value)


class GroupUpdate(_Model):
    display_name: Optional[str] = Field(default=None, max_length=100)
    parent: Optional[str] = None
    #: True with `parent: null` makes it a top group.
    clear_parent: bool = False
    is_enabled: Optional[bool] = None
    members: Optional[list[str]] = None
    roles: Optional[list[str]] = None

    @field_validator("members", "roles")
    @classmethod
    def _names(cls, value):
        return _clean_names(value)


# ── permissions ───────────────────────────────────────────────────────────────


def _resources(values: Optional[list[str]]) -> Optional[list[str]]:
    if values is None:
        return None
    keys: list[str] = []
    for value in values:
        key = str(parse_resource(value))
        if key not in keys:
            keys.append(key)
    return keys


def _actions(values: Optional[list[str]]) -> Optional[list[str]]:
    if values is None:
        return None
    actions: list[str] = []
    for value in values:
        value = value.strip().lower()
        if value and value not in actions:
            actions.append(value)
    return actions


class PermissionOut(BaseModel):
    name: str
    display_name: str = ""
    description: str = ""
    is_enabled: bool = True
    resources: list[str] = Field(default_factory=list)
    actions: list[str] = Field(default_factory=list)
    effect: Literal["allow", "deny"] = "allow"
    users: list[str] = Field(default_factory=list)
    groups: list[str] = Field(default_factory=list)
    roles: list[str] = Field(default_factory=list)
    #: resource × action, e.g. `moh:smartai:lab-request:lab-result:approve`.
    grants: list[str] = Field(default_factory=list)
    generated: bool = False


class PermissionCreate(_Model):
    name: str = Field(pattern=NAME_PATTERN)
    display_name: str = Field(default="", max_length=100)
    description: str = Field(default="", max_length=500)
    is_enabled: bool = True
    resources: list[str] = Field(min_length=1)
    actions: list[str] = Field(min_length=1)
    effect: Literal["allow", "deny"] = "allow"
    users: list[str] = Field(default_factory=list)
    groups: list[str] = Field(default_factory=list)
    roles: list[str] = Field(default_factory=list)

    @field_validator("resources")
    @classmethod
    def _keys(cls, value):
        return _resources(value)
    @field_validator("actions")
    @classmethod
    def _verbs(cls, value):
        return _actions(value)
    @field_validator("users", "groups", "roles")
    @classmethod
    def _names(cls, value):
        return _clean_names(value)


class PermissionUpdate(_Model):
    display_name: Optional[str] = Field(default=None, max_length=100)
    description: Optional[str] = Field(default=None, max_length=500)
    is_enabled: Optional[bool] = None
    resources: Optional[list[str]] = None
    actions: Optional[list[str]] = None
    effect: Optional[Literal["allow", "deny"]] = None
    users: Optional[list[str]] = None
    groups: Optional[list[str]] = None
    roles: Optional[list[str]] = None

    @field_validator("resources")
    @classmethod
    def _keys(cls, value):
        return _resources(value)
    @field_validator("actions")
    @classmethod
    def _verbs(cls, value):
        return _actions(value)
    @field_validator("users", "groups", "roles")
    @classmethod
    def _names(cls, value):
        return _clean_names(value)


# ── resources & provisioning ──────────────────────────────────────────────────


class SubResource(BaseModel):
    name: str
    display_name: str = ""


class ResourceEntry(BaseModel):
    kind: ResourceKind
    #: The resource segment of the key (a form key, `integrations`, `users`, ...).
    resource: str
    #: Set for an entry that is itself a sub-resource (a connection under `integrations`).
    sub: Optional[str] = None
    display_name: str
    #: `org:application:resource[:sub]`.
    key: str
    subresources: list[SubResource] = Field(default_factory=list)
    #: Its default roles exist in Casdoor.
    provisioned: bool = False
    #: Names of the roles provisioning creates (or created) for it.
    roles: list[str] = Field(default_factory=list)
    group: Optional[str] = None


class ProvisionRequest(_Model):
    kind: ResourceKind
    resource: str = Field(pattern=NAME_PATTERN)
    sub: Optional[str] = Field(default=None, pattern=NAME_PATTERN)
    display_name: str = Field(default="", max_length=100)


class ProvisionResult(BaseModel):
    created: list[str] = Field(default_factory=list)
    existing: list[str] = Field(default_factory=list)


class UserAccess(EffectiveAccess):
    """`EffectiveAccess` for one user."""
