"""User management over Casdoor's model: users, groups, roles and permissions.

Casdoor stores each relation on one side only, and this service keeps them in
step so that the UI can edit them from either side:

    user.groups ─────────────── "org/group"         (group members)
    role.users / role.groups ── "org/user", "org/group"
    role.roles ──────────────── "org/role"          (included roles)
    permission.users / .groups / .roles

Every change needs a grant on the area (`<org>:<app>:users|roles|groups|permissions:<action>`)
or an administrator role; it is scoped to one Casdoor organisation.
"""

from __future__ import annotations

import asyncio
import secrets
import uuid
from datetime import datetime, timezone
from typing import Iterable, Optional

from smartai.auth.access import AccessResolver, EffectiveAccess, OrgDirectory, resolve, short
from smartai.auth.admin.provisioning import GENERATED, LEVELS, Provisioner, level_role, team_group
from smartai.auth.admin.schemas import (
    AdminCapabilities,
    AreaCapabilities,
    GroupCreate,
    GroupOut,
    GroupUpdate,
    Overview,
    PermissionCreate,
    PermissionOut,
    PermissionUpdate,
    ProvisionRequest,
    ProvisionResult,
    ResourceEntry,
    RoleCreate,
    RoleOut,
    RoleUpdate,
    SubResource,
    UserAccess,
    UserCreate,
    UserList,
    UserOut,
    UserUpdate,
)
from smartai.auth.casdoor_client import CasdoorClient
from smartai.auth.casdoor_models import CasdoorGroup, CasdoorPermission, CasdoorRole, CasdoorUser
from smartai.auth.permissions import SYSTEM_RESOURCES, ResourceKey, expand, granted
from smartai.core.settings import AccessSettings

AREAS = ("users", "roles", "groups", "permissions")


class AdminError(Exception):
    status_code = 400


class AdminPermissionError(AdminError):
    status_code = 403


class AdminNotFoundError(AdminError):
    status_code = 404


class AdminConflictError(AdminError):
    status_code = 409


class Actor:
    """The caller: their organisation, effective grants and admin status."""

    def __init__(
        self,
        *,
        organization: Optional[str],
        username: Optional[str],
        access: Optional[EffectiveAccess],
        is_admin: bool = False,
        manages_all: bool = False,
    ) -> None:
        self.organization = organization
        self.username = username
        self.access = access
        self.is_admin = is_admin or bool(access and access.is_admin)
        self.manages_all = manages_all

    def can(self, organization: str, application: str, area: str, action: str) -> bool:
        if self.manages_all or (self.is_admin and organization == self.organization):
            return True
        if organization != self.organization or self.access is None:
            return False
        return granted(self.access.grant_strings, organization, application, area, action)

    def capabilities(self, organization: Optional[str], application: str) -> AdminCapabilities:
        if organization is None:
            return AdminCapabilities(manage_all_organizations=self.manages_all)
        areas = {
            area: AreaCapabilities(
                **{action: self.can(organization, application, area, action) for action in ("read", "write", "update", "delete")}
            )
            for area in AREAS
        }
        return AdminCapabilities(
            **areas,
            any=any(caps.read for caps in areas.values()),
            manage_all_organizations=self.manages_all,
        )


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _key(organization: str, name: str) -> str:
    return f"{organization}/{name}"


def _names(keys: Iterable[str]) -> list[str]:
    return sorted({short(key) for key in keys})


def _keys(organization: str, names: Iterable[str]) -> list[str]:
    return [_key(organization, name) for name in names]


class AdminService:
    def __init__(
        self,
        casdoor: CasdoorClient,
        resolver: AccessResolver,
        settings: AccessSettings,
        actor: Actor,
        organization: str,
        *,
        application_name: str = "",
    ) -> None:
        self.casdoor = casdoor
        self.resolver = resolver
        self.settings = settings
        self.actor = actor
        self.org = organization
        self.app = settings.application
        #: Casdoor application new users sign up with.
        self.application_name = application_name

    # ── guards & helpers ─────────────────────────────────────────────────────

    def require(self, area: str, action: str) -> None:
        if not self.actor.can(self.org, self.app, area, action):
            raise AdminPermissionError(f"This needs the {self.org}:{self.app}:{area}:{action} permission.")

    async def directory(self, *, fresh: bool = False) -> OrgDirectory:
        if fresh:
            self.resolver.invalidate(self.org)
        return await self.resolver.directory(self.org)

    def _changed(self) -> None:
        self.resolver.invalidate(self.org)

    async def _user(self, name: str) -> CasdoorUser:
        user = await self.casdoor.get_user(self.org, name)
        if user is None or user.is_deleted:
            raise AdminNotFoundError(f"User {name} was not found.")
        return user

    async def _role(self, name: str) -> CasdoorRole:
        role = await self.casdoor.get_role(self.org, name)
        if role is None:
            raise AdminNotFoundError(f"Role {name} was not found.")
        return role

    async def _group(self, name: str) -> CasdoorGroup:
        group = await self.casdoor.get_group(self.org, name)
        if group is None:
            raise AdminNotFoundError(f"Group {name} was not found.")
        return group

    async def _permission(self, name: str) -> CasdoorPermission:
        permission = await self.casdoor.get_permission(self.org, name)
        if permission is None:
            raise AdminNotFoundError(f"Permission {name} was not found.")
        return permission

    def _check_resources(self, resources: list[str]) -> None:
        """Only global administrators write keys of other organisations (or `*`)."""
        if self.actor.manages_all:
            return
        for resource in resources:
            organization = resource.split(":", 1)[0]
            if organization != self.org:
                raise AdminPermissionError(f"{resource} is not a resource of {self.org}.")

    async def _known(self, directory: OrgDirectory, *, roles=(), groups=(), users=(), permissions=()) -> None:
        def missing(asked: Iterable[str], have: set[str], what: str) -> None:
            unknown = sorted(set(asked) - have)
            if unknown:
                raise AdminNotFoundError(f"Unknown {what}: {', '.join(unknown)}.")

        missing(roles, {role.name for role in directory.roles}, "roles")
        missing(groups, {group.name for group in directory.groups}, "groups")
        missing(permissions, {p.name for p in directory.permissions}, "permissions")
        if users:
            existing = {user.name for user in await self.casdoor.list_users(self.org)}
            missing(users, existing, "users")

    @staticmethod
    def _membership(current: list[str], key: str, member: bool) -> Optional[list[str]]:
        """`current` with `key` added or removed; None when nothing changes."""
        if member and key not in current:
            return [*current, key]
        if not member and key in current:
            return [item for item in current if item != key]
        return None

    async def _sync_roles_of(self, directory: OrgDirectory, field: str, key: str, wanted: Iterable[str]) -> None:
        """Make `key` (a user or group) be in `role.<field>` exactly for the `wanted` roles."""
        wanted = set(wanted)
        for role in directory.roles:
            members = getattr(role, field)
            changed = self._membership(members, key, role.name in wanted)
            if changed is not None:
                await self.casdoor.update_role(role.model_copy(update={field: changed}))

    async def _sync_permissions_of(self, directory: OrgDirectory, field: str, key: str, wanted: Iterable[str]) -> None:
        wanted = set(wanted)
        for permission in directory.permissions:
            members = getattr(permission, field)
            changed = self._membership(members, key, permission.name in wanted)
            if changed is not None:
                await self.casdoor.update_permission(permission.model_copy(update={field: changed}))

    # ── the caller & overview ────────────────────────────────────────────────

    async def overview(self) -> Overview:
        if not any(self.actor.can(self.org, self.app, area, "read") for area in AREAS):
            raise AdminPermissionError("You cannot see this organisation's users and access.")
        users, directory = await asyncio.gather(self.casdoor.list_users(self.org), self.directory())
        live = [user for user in users if not user.is_deleted]
        holders = {short(key) for role in directory.roles for key in role.users}
        grouped_roles = {short(key) for role in directory.roles for key in role.groups}
        without = [
            user for user in live
            if user.name not in holders and not ({short(g) for g in user.groups} & grouped_roles) and not user.is_admin
        ]
        return Overview(
            organization=self.org,
            users=len(live),
            disabled_users=sum(1 for user in live if user.is_forbidden),
            roles=len(directory.roles),
            groups=len(directory.groups),
            permissions=len(directory.permissions),
            users_without_role=len(without),
        )

    # ── users ────────────────────────────────────────────────────────────────

    @staticmethod
    def _user_out(user: CasdoorUser, directory: OrgDirectory) -> UserOut:
        key = user.key
        return UserOut(
            name=user.name,
            id=user.id,
            display_name=user.display_name,
            email=user.email,
            phone=str(user.extra("phone", "") or ""),
            avatar=str(user.extra("avatar", "") or ""),
            created_time=str(user.extra("createdTime", "") or ""),
            email_verified=user.email_verified,
            is_admin=user.is_admin,
            is_forbidden=user.is_forbidden,
            groups=_names(user.groups),
            roles=sorted(role.name for role in directory.roles if key in role.users),
        )

    async def list_users(
        self,
        *,
        q: str = "",
        group: Optional[str] = None,
        role: Optional[str] = None,
        status: Optional[str] = None,
        offset: int = 0,
        limit: int = 50,
    ) -> UserList:
        self.require("users", "read")
        users, directory = await asyncio.gather(self.casdoor.list_users(self.org), self.directory())
        rows = [self._user_out(user, directory) for user in users if not user.is_deleted]
        needle = q.strip().lower()
        if needle:
            rows = [r for r in rows if any(needle in text.lower() for text in (r.name, r.display_name, r.email, r.phone))]
        if group:
            rows = [r for r in rows if group in r.groups]
        if role:
            # Held in any way: directly, through a group or an including role.
            holders = {user.name for user in users if role in {held.name for held in resolve(directory, user).roles}}
            rows = [r for r in rows if r.name in holders]
        if status == "disabled":
            rows = [r for r in rows if r.is_forbidden]
        elif status == "active":
            rows = [r for r in rows if not r.is_forbidden]
        rows.sort(key=lambda r: (r.display_name or r.name).lower())
        return UserList(items=rows[offset : offset + limit], total=len(rows))

    async def get_user(self, name: str) -> UserOut:
        self.require("users", "read")
        return self._user_out(await self._user(name), await self.directory())

    async def user_access(self, name: str) -> UserAccess:
        self.require("users", "read")
        user = await self._user(name)
        access = resolve(await self.directory(), user, admin_roles=self.resolver.admin_roles)
        return UserAccess.model_validate(access.model_dump())

    async def create_user(self, body: UserCreate) -> UserOut:
        self.require("users", "write")
        if body.roles:
            self.require("roles", "update")
        directory = await self.directory(fresh=True)
        groups = body.groups if body.groups is not None else [self.settings.default_group]
        groups = [g for g in groups if g]
        known_groups = {group.name for group in directory.groups}
        if self.settings.default_group in groups and self.settings.default_group not in known_groups:
            # The default group is created on first use.
            await self.casdoor.add_group(
                CasdoorGroup(owner=self.org, name=self.settings.default_group, display_name="Everyone", parent_id=self.org)
            )
            directory = await self.directory(fresh=True)
        await self._known(directory, roles=body.roles, groups=groups)
        if await self.casdoor.get_user(self.org, body.name):
            raise AdminConflictError(f"User {body.name} already exists.")
        user = CasdoorUser.model_validate(
            {
                "owner": self.org,
                "name": body.name,
                "id": str(uuid.uuid4()),
                "displayName": body.display_name or body.name,
                "email": body.email,
                "phone": body.phone,
                "password": body.password or secrets.token_urlsafe(24),
                "type": "normal-user",
                "createdTime": _now(),
                "signupApplication": self.application_name,
                "emailVerified": False,
                "groups": _keys(self.org, groups),
            }
        )
        await self.casdoor.add_member(user)
        await self._sync_roles_of(directory, "users", user.key, body.roles)
        self._changed()
        return self._user_out(user, await self.directory(fresh=True))

    async def update_user(self, name: str, body: UserUpdate) -> UserOut:
        self.require("users", "update")
        if body.roles is not None:
            self.require("roles", "update")
        user = await self._user(name)
        directory = await self.directory(fresh=True)
        await self._known(directory, roles=body.roles or [], groups=body.groups or [])
        if body.is_forbidden is not None and name == self.actor.username and body.is_forbidden:
            raise AdminConflictError("You cannot disable your own account.")
        changes: dict = {}
        if body.display_name is not None:
            changes["display_name"] = body.display_name
        if body.email is not None:
            changes["email"] = body.email
        if body.is_forbidden is not None:
            changes["is_forbidden"] = body.is_forbidden
        if body.groups is not None:
            changes["groups"] = _keys(self.org, body.groups)
        updated = user.model_copy(update=changes)
        extras = {}
        if body.phone is not None:
            extras["phone"] = body.phone
        if body.password:
            extras["password"] = body.password
        if extras:
            updated = CasdoorUser.model_validate({**updated.to_api(), **extras})
        if changes or extras:
            await self.casdoor.update_user(updated)
        if body.roles is not None:
            await self._sync_roles_of(directory, "users", user.key, body.roles)
        self._changed()
        return self._user_out(updated, await self.directory(fresh=True))

    async def delete_user(self, name: str) -> None:
        self.require("users", "delete")
        if name == self.actor.username:
            raise AdminConflictError("You cannot delete your own account.")
        user = await self._user(name)
        directory = await self.directory(fresh=True)
        await self._sync_roles_of(directory, "users", user.key, [])
        await self._sync_permissions_of(directory, "users", user.key, [])
        await self.casdoor.delete_user(user)
        self._changed()

    # ── roles ────────────────────────────────────────────────────────────────

    @staticmethod
    def _role_out(role: CasdoorRole, directory: OrgDirectory) -> RoleOut:
        key = role.key
        return RoleOut(
            name=role.name,
            display_name=role.display_name,
            description=role.description,
            is_enabled=role.is_enabled,
            users=_names(role.users),
            groups=_names(role.groups),
            roles=_names(role.roles),
            permissions=sorted(p.name for p in directory.permissions if key in p.roles),
            generated=role.description.startswith(GENERATED),
        )

    async def list_roles(self) -> list[RoleOut]:
        self.require("roles", "read")
        directory = await self.directory()
        return sorted((self._role_out(role, directory) for role in directory.roles), key=lambda r: r.name)

    async def get_role(self, name: str) -> RoleOut:
        self.require("roles", "read")
        return self._role_out(await self._role(name), await self.directory())

    async def create_role(self, body: RoleCreate) -> RoleOut:
        self.require("roles", "write")
        if body.permissions:
            self.require("permissions", "update")
        directory = await self.directory(fresh=True)
        if any(role.name == body.name for role in directory.roles):
            raise AdminConflictError(f"Role {body.name} already exists.")
        await self._known(directory, roles=body.roles, groups=body.groups, users=body.users, permissions=body.permissions)
        role = CasdoorRole(
            owner=self.org,
            name=body.name,
            display_name=body.display_name or body.name,
            description=body.description,
            is_enabled=body.is_enabled,
            users=_keys(self.org, body.users),
            groups=_keys(self.org, body.groups),
            roles=_keys(self.org, body.roles),
        )
        await self.casdoor.add_role(role)
        await self._sync_permissions_of(directory, "roles", role.key, body.permissions)
        self._changed()
        return self._role_out(role, await self.directory(fresh=True))

    async def update_role(self, name: str, body: RoleUpdate) -> RoleOut:
        self.require("roles", "update")
        if body.permissions is not None:
            self.require("permissions", "update")
        role = await self._role(name)
        directory = await self.directory(fresh=True)
        await self._known(
            directory, roles=body.roles or [], groups=body.groups or [], users=body.users or [], permissions=body.permissions or []
        )
        if body.roles and name in body.roles:
            raise AdminConflictError("A role cannot include itself.")
        changes = body.model_dump(exclude_unset=True, exclude={"permissions", "users", "groups", "roles"})
        for field in ("users", "groups", "roles"):
            value = getattr(body, field)
            if value is not None:
                changes[field] = _keys(self.org, value)
        updated = role.model_copy(update=changes)
        if changes:
            await self.casdoor.update_role(updated)
        if body.permissions is not None:
            await self._sync_permissions_of(directory, "roles", role.key, body.permissions)
        self._changed()
        return self._role_out(updated, await self.directory(fresh=True))

    async def delete_role(self, name: str) -> None:
        self.require("roles", "delete")
        role = await self._role(name)
        directory = await self.directory(fresh=True)
        await self._sync_permissions_of(directory, "roles", role.key, [])
        for other in directory.roles:
            if role.key in other.roles:
                await self.casdoor.update_role(other.model_copy(update={"roles": [r for r in other.roles if r != role.key]}))
        await self.casdoor.delete_role(role)
        self._changed()

    # ── groups ───────────────────────────────────────────────────────────────

    def _group_out(self, group: CasdoorGroup, directory: OrgDirectory, users: list[CasdoorUser]) -> GroupOut:
        key = group.key
        parent = None if group.is_top_group or group.parent_id in ("", self.org) else group.parent_id
        return GroupOut(
            name=group.name,
            display_name=group.display_name,
            parent=parent,
            type=group.type,
            is_enabled=group.is_enabled,
            members=sorted(user.name for user in users if key in user.groups and not user.is_deleted),
            roles=sorted(role.name for role in directory.roles if key in role.groups),
            permissions=sorted(p.name for p in directory.permissions if key in p.groups),
            generated=group.name == self.settings.default_group or group.display_name.endswith(" team"),
        )

    async def list_groups(self) -> list[GroupOut]:
        self.require("groups", "read")
        directory, users = await asyncio.gather(self.directory(), self.casdoor.list_users(self.org))
        return sorted((self._group_out(group, directory, users) for group in directory.groups), key=lambda g: g.name)

    async def get_group(self, name: str) -> GroupOut:
        self.require("groups", "read")
        group = await self._group(name)
        directory, users = await asyncio.gather(self.directory(), self.casdoor.list_users(self.org))
        return self._group_out(group, directory, users)

    async def _set_members(self, group_key: str, wanted: Iterable[str], users: list[CasdoorUser]) -> None:
        wanted = set(wanted)
        for user in users:
            if user.is_deleted:
                continue
            changed = self._membership(user.groups, group_key, user.name in wanted)
            if changed is not None:
                await self.casdoor.update_user(user.model_copy(update={"groups": changed}))

    async def create_group(self, body: GroupCreate) -> GroupOut:
        self.require("groups", "write")
        if body.roles:
            self.require("roles", "update")
        if body.members:
            self.require("users", "update")
        directory = await self.directory(fresh=True)
        if any(group.name == body.name for group in directory.groups):
            raise AdminConflictError(f"Group {body.name} already exists.")
        await self._known(directory, roles=body.roles, groups=[body.parent] if body.parent else [], users=body.members)
        group = CasdoorGroup(
            owner=self.org,
            name=body.name,
            display_name=body.display_name or body.name,
            parent_id=body.parent or self.org,
            is_top_group=not body.parent,
        )
        await self.casdoor.add_group(group)
        users = await self.casdoor.list_users(self.org)
        await self._set_members(group.key, body.members, users)
        await self._sync_roles_of(directory, "groups", group.key, body.roles)
        self._changed()
        return self._group_out(group, await self.directory(fresh=True), await self.casdoor.list_users(self.org))

    async def update_group(self, name: str, body: GroupUpdate) -> GroupOut:
        self.require("groups", "update")
        if body.roles is not None:
            self.require("roles", "update")
        if body.members is not None:
            self.require("users", "update")
        group = await self._group(name)
        directory = await self.directory(fresh=True)
        await self._known(directory, roles=body.roles or [], groups=[body.parent] if body.parent else [], users=body.members or [])
        changes: dict = {}
        if body.display_name is not None:
            changes["display_name"] = body.display_name
        if body.is_enabled is not None:
            changes["is_enabled"] = body.is_enabled
        if body.parent:
            if body.parent == name or name in self._ancestors(directory, body.parent):
                raise AdminConflictError("A group cannot be inside itself.")
            changes.update(parent_id=body.parent, is_top_group=False)
        elif body.clear_parent:
            changes.update(parent_id=self.org, is_top_group=True)
        updated = group.model_copy(update={**changes, "updated_time": _now()})
        if changes:
            await self.casdoor.update_group(updated)
        if body.members is not None:
            await self._set_members(group.key, body.members, await self.casdoor.list_users(self.org))
        if body.roles is not None:
            await self._sync_roles_of(directory, "groups", group.key, body.roles)
        self._changed()
        return self._group_out(updated, await self.directory(fresh=True), await self.casdoor.list_users(self.org))

    def _ancestors(self, directory: OrgDirectory, name: str) -> list[str]:
        return [n for n in directory.group_with_ancestors([name]) if n != name]

    async def delete_group(self, name: str) -> None:
        self.require("groups", "delete")
        group = await self._group(name)
        directory = await self.directory(fresh=True)
        children = [g.name for g in directory.groups if not g.is_top_group and g.parent_id == name]
        if children:
            raise AdminConflictError(f"Move or delete its sub-groups first: {', '.join(sorted(children))}.")
        await self._set_members(group.key, [], await self.casdoor.list_users(self.org))
        await self._sync_roles_of(directory, "groups", group.key, [])
        await self._sync_permissions_of(directory, "groups", group.key, [])
        await self.casdoor.delete_group(group)
        self._changed()

    # ── permissions ──────────────────────────────────────────────────────────

    @staticmethod
    def _permission_out(permission: CasdoorPermission) -> PermissionOut:
        effect = "deny" if permission.denies else "allow"
        return PermissionOut(
            name=permission.name,
            display_name=permission.display_name,
            description=permission.description,
            is_enabled=permission.is_enabled,
            resources=permission.resources,
            actions=permission.actions,
            effect=effect,
            users=_names(permission.users),
            groups=_names(permission.groups),
            roles=_names(permission.roles),
            grants=sorted({str(g) for g in expand(permission.resources, permission.actions)}),
            generated=permission.description.startswith(GENERATED),
        )

    async def list_permissions(self, *, resource: Optional[str] = None) -> list[PermissionOut]:
        self.require("permissions", "read")
        rows = [self._permission_out(p) for p in (await self.directory()).permissions]
        if resource:
            rows = [p for p in rows if any(key == resource or key.startswith(f"{resource}:") for key in p.resources)]
        return sorted(rows, key=lambda p: p.name)

    async def get_permission(self, name: str) -> PermissionOut:
        self.require("permissions", "read")
        return self._permission_out(await self._permission(name))

    async def create_permission(self, body: PermissionCreate) -> PermissionOut:
        self.require("permissions", "write")
        self._check_resources(body.resources)
        directory = await self.directory(fresh=True)
        if any(p.name == body.name for p in directory.permissions):
            raise AdminConflictError(f"Permission {body.name} already exists.")
        await self._known(directory, roles=body.roles, groups=body.groups, users=body.users)
        permission = CasdoorPermission(
            owner=self.org,
            name=body.name,
            display_name=body.display_name or body.name,
            description=body.description,
            is_enabled=body.is_enabled,
            resources=body.resources,
            actions=body.actions,
            effect="Deny" if body.effect == "deny" else "Allow",
            users=_keys(self.org, body.users),
            groups=_keys(self.org, body.groups),
            roles=_keys(self.org, body.roles),
            model=self.settings.casdoor_model,
            submitter=self.actor.username or "",
            approver=self.actor.username or "",
            approve_time=_now(),
        )
        await self.casdoor.add_permission(permission)
        self._changed()
        return self._permission_out(permission)

    async def update_permission(self, name: str, body: PermissionUpdate) -> PermissionOut:
        self.require("permissions", "update")
        if body.resources is not None:
            self._check_resources(body.resources)
        permission = await self._permission(name)
        directory = await self.directory(fresh=True)
        await self._known(directory, roles=body.roles or [], groups=body.groups or [], users=body.users or [])
        if body.resources is not None and not body.resources:
            raise AdminError("A permission needs at least one resource.")
        if body.actions is not None and not body.actions:
            raise AdminError("A permission needs at least one action.")
        changes = body.model_dump(exclude_unset=True, exclude={"users", "groups", "roles", "effect"})
        if body.effect is not None:
            changes["effect"] = "Deny" if body.effect == "deny" else "Allow"
        for field in ("users", "groups", "roles"):
            value = getattr(body, field)
            if value is not None:
                changes[field] = _keys(self.org, value)
        updated = permission.model_copy(update=changes)
        await self.casdoor.update_permission(updated)
        self._changed()
        return self._permission_out(updated)

    async def delete_permission(self, name: str) -> None:
        self.require("permissions", "delete")
        await self.casdoor.delete_permission(await self._permission(name))
        self._changed()

    # ── resources ────────────────────────────────────────────────────────────

    def _entry(
        self,
        directory_roles: set[str],
        kind,
        resource: str,
        display_name: str,
        *,
        sub: Optional[str] = None,
        subresources: Iterable[SubResource] = (),
    ) -> ResourceEntry:
        key = ResourceKey(organization=self.org, application=self.app, resource=resource, sub=sub)
        entry = ResourceEntry(
            kind=kind, resource=resource, sub=sub, display_name=display_name, key=str(key), subresources=list(subresources)
        )
        if kind in LEVELS:
            entry.roles = [level_role(kind, resource, level.level, sub) for level in LEVELS[kind]]
            entry.group = team_group(kind, resource, sub)
            entry.provisioned = all(name in directory_roles for name in entry.roles)
        return entry

    async def resources(
        self,
        forms: Iterable[tuple[str, str, list[str]]] = (),
        connections: Iterable[tuple[str, str]] = (),
    ) -> list[ResourceEntry]:
        """The catalogue the permission builder offers: the platform's own parts,
        then the organisation's forms (sub-forms as sub-resources) and connections."""
        if not any(self.actor.can(self.org, self.app, area, "read") for area in ("permissions", "roles")):
            raise AdminPermissionError("You cannot see this organisation's permissions.")
        directory = await self.directory()
        roles = {role.name for role in directory.roles}
        entries = [self._entry(roles, "system", name, label) for name, label in SYSTEM_RESOURCES.items()]
        for entry in entries:
            entry.provisioned = "org-admin" in roles
        names = {key: name for key, name, _ in forms}
        for key, name, children in forms:
            subs = [SubResource(name=child, display_name=names.get(child, child)) for child in children]
            entries.append(self._entry(roles, "form", key, name, subresources=subs))
        for connection_id, name in connections:
            entries.append(self._entry(roles, "integration", "integrations", name, sub=connection_id))
        return entries

    async def provision(self, request: ProvisionRequest) -> ProvisionResult:
        for area in ("roles", "groups", "permissions"):
            self.require(area, "write")
        result = await Provisioner(self.casdoor, self.settings, self.resolver).provision(request, self.org)
        self._changed()
        return result
