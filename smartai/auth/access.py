"""Effective access: what a Casdoor user may do, and why.

    user ──member of──▶ groups (and their parent groups)
      │                    │
      └──holds──▶ roles ◀──┘   (a role lists users and groups; it includes sub-roles)
                    │
    permissions list users, groups and roles; each holds resource keys × actions

`AccessResolver` reads an organisation's roles, groups and permissions from
Casdoor (cached for `auth.access.cache_seconds`) and resolves one user against
them, keeping the path to every grant so the admin UI can show *why* someone
can approve lab results. The grammar of the grants is in `smartai.auth.permissions`.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from smartai.auth.casdoor_client import CasdoorClient, CasdoorRejected, CasdoorUnavailable
from smartai.auth.casdoor_models import CasdoorGroup, CasdoorPermission, CasdoorRole, CasdoorUser
from smartai.auth.permissions import expand
from smartai.core.settings import AccessSettings

logger = logging.getLogger(__name__)

__all__ = ("AccessResolver", "EffectiveAccess", "EffectiveGrant", "HeldRole", "OrgDirectory", "grants_of", "resolve", "short")


def short(name: str) -> str:
    """`org/name` -> `name`."""
    return name.rpartition("/")[2]


class OrgDirectory(BaseModel):
    """An organisation's roles, groups and permissions, as read from Casdoor."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    organization: str
    roles: list[CasdoorRole] = Field(default_factory=list)
    groups: list[CasdoorGroup] = Field(default_factory=list)
    permissions: list[CasdoorPermission] = Field(default_factory=list)

    def group_with_ancestors(self, names: list[str]) -> dict[str, list[str]]:
        """Group name -> the chain that made the user a member (`[]`: directly)."""
        parents = {group.name: group.parent_id for group in self.groups if not group.is_top_group}
        result: dict[str, list[str]] = {}
        for name in names:
            result.setdefault(name, [])
            chain, current = [name], parents.get(name)
            while current and current not in chain and current != self.organization:
                result.setdefault(current, list(chain))
                chain.append(current)
                current = parents.get(current)
        return result


class HeldRole(BaseModel):
    name: str
    #: How the user got it: `direct`, `group:<name>` or `role:<name>` (a role including it).
    via: list[str] = Field(default_factory=list)


class EffectiveGrant(BaseModel):
    grant: str
    effect: Literal["allow", "deny"] = "allow"
    permission: str
    via: list[str] = Field(default_factory=list)


class EffectiveAccess(BaseModel):
    organization: str
    user: str
    is_admin: bool = False
    groups: dict[str, list[str]] = Field(default_factory=dict)
    roles: list[HeldRole] = Field(default_factory=list)
    grants: list[EffectiveGrant] = Field(default_factory=list)

    @property
    def grant_strings(self) -> list[str]:
        return sorted({("!" if g.effect == "deny" else "") + g.grant for g in self.grants})


def resolve(directory: OrgDirectory, user: CasdoorUser, *, admin_roles: frozenset[str] = frozenset()) -> EffectiveAccess:
    org = directory.organization
    user_key = f"{user.owner}/{user.name}"
    groups = directory.group_with_ancestors([short(g) for g in user.groups])
    group_keys = {f"{org}/{name}": name for name in groups}

    held: dict[str, HeldRole] = {}
    enabled = {role.name: role for role in directory.roles if role.is_enabled}

    def hold(name: str, via: str) -> bool:
        entry = held.setdefault(name, HeldRole(name=name))
        if via in entry.via:
            return False
        entry.via.append(via)
        return True

    for role in enabled.values():
        if user_key in role.users:
            hold(role.name, "direct")
        for key in role.groups:
            if key in group_keys:
                hold(role.name, f"group:{group_keys[key]}")
    # Sub-roles: holding a role means holding the roles it includes.
    pending = list(held)
    while pending:
        role = enabled.get(pending.pop())
        if role is None:
            continue
        for included in role.roles:
            name = short(included)
            if name in enabled and hold(name, f"role:{role.name}"):
                pending.append(name)

    role_keys = {f"{org}/{name}" for name in held}
    grants: list[EffectiveGrant] = []
    for permission in directory.permissions:
        if not permission.is_enabled or permission.state.lower() not in ("", "approved"):
            continue
        via = []
        if user_key in permission.users:
            via.append("direct")
        via += [f"role:{short(key)}" for key in permission.roles if key in role_keys]
        via += [f"group:{group_keys[key]}" for key in permission.groups if key in group_keys]
        if not via:
            continue
        effect: Literal["allow", "deny"] = "deny" if permission.denies else "allow"
        for grant in expand(permission.resources, permission.actions, effect):
            grants.append(EffectiveGrant(grant=str(grant), effect=effect, permission=permission.name, via=via))

    is_admin = user.is_admin or bool({name.lower() for name in held} & admin_roles)
    return EffectiveAccess(
        organization=org,
        user=user.name,
        is_admin=is_admin,
        groups=groups,
        roles=sorted(held.values(), key=lambda r: r.name),
        grants=sorted(grants, key=lambda g: g.grant),
    )


class AccessResolver:
    """Cached organisation directories and per-user resolution."""

    def __init__(self, casdoor: CasdoorClient, settings: AccessSettings) -> None:
        self.casdoor = casdoor
        self.settings = settings
        self._directories: dict[str, tuple[float, OrgDirectory]] = {}
        self._users: dict[tuple[str, str], tuple[float, Optional[CasdoorUser]]] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    @property
    def admin_roles(self) -> frozenset[str]:
        return frozenset(name.lower() for name in self.settings.admin_roles)

    def invalidate(self, organization: Optional[str] = None) -> None:
        if organization is None:
            self._directories.clear()
            self._users.clear()
            return
        self._directories.pop(organization, None)
        for key in [key for key in self._users if key[0] == organization]:
            self._users.pop(key, None)

    async def directory(self, organization: str) -> OrgDirectory:
        now = time.monotonic()
        cached = self._directories.get(organization)
        if cached and cached[0] > now:
            return cached[1]
        async with self._locks.setdefault(organization, asyncio.Lock()):
            cached = self._directories.get(organization)
            if cached and cached[0] > time.monotonic():
                return cached[1]
            roles, groups, permissions = await asyncio.gather(
                self.casdoor.list_role_records(organization),
                self.casdoor.list_group_records(organization),
                self.casdoor.list_permissions(organization),
            )
            directory = OrgDirectory(organization=organization, roles=roles, groups=groups, permissions=permissions)
            self._directories[organization] = (time.monotonic() + self.settings.cache_seconds, directory)
            return directory

    async def access(self, user: CasdoorUser) -> EffectiveAccess:
        return resolve(await self.directory(user.owner), user, admin_roles=self.admin_roles)

    async def _user(self, organization: str, username: str) -> Optional[CasdoorUser]:
        key = (organization, username)
        cached = self._users.get(key)
        if cached and cached[0] > time.monotonic():
            return cached[1]
        user = await self.casdoor.get_user(organization, username)
        self._users[key] = (time.monotonic() + self.settings.cache_seconds, user)
        return user

    async def grants_for(self, organization: Optional[str], username: Optional[str]) -> Optional[EffectiveAccess]:
        """The caller's effective access, or None when it cannot be worked out
        (no organisation or user name in the token, Casdoor down)."""
        if not organization or not username:
            return None
        try:
            user = await self._user(organization, username)
            return await self.access(user) if user else None
        except (CasdoorUnavailable, CasdoorRejected) as exc:
            logger.warning("access of %s/%s unavailable: %s", organization, username, exc)
            return None


def grants_of(access: Optional[EffectiveAccess]) -> list[str]:
    return access.grant_strings if access else []
