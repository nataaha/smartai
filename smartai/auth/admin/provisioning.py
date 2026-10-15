"""Default access for new resources.

Creating a form, connection or dashboard gives it, in its organisation:

* one Casdoor **role** per access level (`form-lab-request-viewer`, `-editor`,
  `-reviewer`, `-approver`, `-manager`);
* one **permission** per level, held by that role, whose resource is the
  resource key and whose actions are the level's (`read`, `review`, ...);
* one **user group** (`form-lab-request-team`) whose members get the level in
  `TEAM_LEVEL`.

Administrators then only put people in the group or give them a role, and add
more specific roles, groups and permissions when the defaults are not enough.
Provisioning is idempotent: whatever already exists is left alone.

`bootstrap` sets up an organisation: the default group, the administrator roles
and a group that receives emailed reports.
"""

from __future__ import annotations

import logging
from typing import Optional

from pydantic import BaseModel, Field

from smartai.auth.access import AccessResolver
from smartai.auth.admin.schemas import AccessLevel, ProvisionRequest, ProvisionResult, ResourceKind
from smartai.auth.casdoor_client import CasdoorClient, CasdoorRejected, CasdoorUnavailable
from smartai.auth.casdoor_models import CasdoorGroup, CasdoorPermission, CasdoorRole
from smartai.auth.permissions import ResourceKey, slug
from smartai.core.settings import AccessSettings
from smartai.server.site.service import SETTINGS_RESOURCE, SETTINGS_ROLE

logger = logging.getLogger(__name__)

#: Descriptions of generated objects start with this (the UI marks them).
GENERATED = "Generated for"

LEVELS: dict[str, list[AccessLevel]] = {
    "form": [
        AccessLevel(level="viewer", label="Viewer", actions=["read"]),
        AccessLevel(level="editor", label="Data entry", actions=["read", "write", "update"]),
        AccessLevel(level="reviewer", label="Reviewer", actions=["read", "review"]),
        AccessLevel(level="approver", label="Approver", actions=["read", "review", "approve"]),
        AccessLevel(level="manager", label="Manager", actions=["manage"]),
    ],
    "integration": [
        AccessLevel(level="viewer", label="Viewer", actions=["read"]),
        AccessLevel(level="operator", label="Operator", actions=["read", "run"]),
        AccessLevel(level="manager", label="Manager", actions=["manage"]),
    ],
    "dashboard": [
        AccessLevel(level="viewer", label="Viewer", actions=["read"]),
        AccessLevel(level="subscriber", label="Report recipient", actions=["read", "notify"]),
        AccessLevel(level="editor", label="Editor", actions=["read", "update", "design"]),
        AccessLevel(level="manager", label="Manager", actions=["manage"]),
    ],
    "custom": [
        AccessLevel(level="viewer", label="Viewer", actions=["read"]),
        AccessLevel(level="editor", label="Editor", actions=["read", "write", "update"]),
        AccessLevel(level="manager", label="Manager", actions=["manage"]),
    ],
}

#: The level the resource's team group gets.
TEAM_LEVEL = {"form": "editor", "integration": "viewer", "dashboard": "viewer", "custom": "viewer"}

KIND_LABELS = {"form": "form", "integration": "connection", "dashboard": "dashboard", "custom": "resource", "system": "system"}


class Blueprint(BaseModel):
    """The Casdoor objects provisioning creates for one resource."""

    roles: list[CasdoorRole] = Field(default_factory=list)
    groups: list[CasdoorGroup] = Field(default_factory=list)
    permissions: list[CasdoorPermission] = Field(default_factory=list)


def base_name(kind: ResourceKind, resource: str, sub: Optional[str] = None) -> str:
    """`form-lab-request`, `integration-<id>`: the prefix of generated names."""
    return slug(f"{kind}-{sub or resource}", 80)


def level_role(kind: ResourceKind, resource: str, level: str, sub: Optional[str] = None) -> str:
    return f"{base_name(kind, resource, sub)}-{level}"


def team_group(kind: ResourceKind, resource: str, sub: Optional[str] = None) -> str:
    return f"{base_name(kind, resource, sub)}-team"


def blueprint(
    request: ProvisionRequest, organization: str, application: str, *, model: str = ""
) -> Blueprint:
    kind = request.kind if request.kind in LEVELS else "custom"
    key = ResourceKey(organization=organization, application=application, resource=request.resource, sub=request.sub)
    title = request.display_name or request.sub or request.resource
    what = f'{KIND_LABELS.get(kind, "resource")} "{title}"'
    plan = Blueprint()
    for level in LEVELS[kind]:
        name = level_role(kind, request.resource, level.level, request.sub)
        description = f"{GENERATED} {what}: {', '.join(level.actions)}."
        plan.roles.append(
            CasdoorRole(owner=organization, name=name, display_name=f"{title} · {level.label}", description=description)
        )
        plan.permissions.append(
            CasdoorPermission(
                owner=organization,
                name=name,
                display_name=f"{title} · {level.label}",
                description=description,
                resources=[str(key)],
                actions=list(level.actions),
                roles=[f"{organization}/{name}"],
                model=model,
            )
        )
    team = team_group(kind, request.resource, request.sub)
    plan.groups.append(
        CasdoorGroup(owner=organization, name=team, display_name=f"{title} team", parent_id=organization)
    )
    team_role = next(role for role in plan.roles if role.name.endswith(f"-{TEAM_LEVEL[kind]}"))
    team_role.groups.append(f"{organization}/{team}")
    return plan


def organization_blueprint(organization: str, application: str, settings: AccessSettings) -> Blueprint:
    def key(resource: str, sub: Optional[str] = None) -> str:
        return str(ResourceKey(organization=organization, application=application, resource=resource, sub=sub))

    def permission(name: str, title: str, resources: list[str], actions: list[str], *, roles=(), groups=()) -> CasdoorPermission:
        return CasdoorPermission(
            owner=organization, name=name, display_name=title, description=f"{GENERATED} the organisation.",
            resources=resources, actions=actions, model=settings.casdoor_model,
            roles=[f"{organization}/{r}" for r in roles], groups=[f"{organization}/{g}" for g in groups],
        )

    def role(name: str, title: str) -> CasdoorRole:
        return CasdoorRole(owner=organization, name=name, display_name=title, description=f"{GENERATED} the organisation.")

    def group(name: str, title: str) -> CasdoorGroup:
        return CasdoorGroup(owner=organization, name=name, display_name=title, parent_id=organization)

    return Blueprint(
        roles=[
            role("org-admin", "Organisation administrator"),
            role("user-admin", "User administrator"),
            role("form-designer", "Form designer"),
            role("workflow-admin", "Integration administrator"),
            role(SETTINGS_ROLE, "Platform settings administrator"),
        ],
        groups=[group(settings.default_group, "Everyone"), group("report-recipients", "Report recipients")],
        permissions=[
            permission("org-admin", "Everything in the organisation", [key("*")], ["manage"], roles=["org-admin"]),
            permission(
                "user-admin", "Manage users and access",
                [key("users"), key("roles"), key("groups"), key("permissions")], ["manage"], roles=["user-admin"],
            ),
            permission("form-designer", "Design forms", [key("forms")], ["read", "write", "update", "design"], roles=["form-designer"]),
            permission("workflow-admin", "Manage integrations", [key("integrations")], ["manage"], roles=["workflow-admin"]),
            # The landing page and public texts are shared by every organisation: this is
            # the one organisation permission that reaches beyond it (`site/service.py`).
            permission(
                SETTINGS_ROLE, "Change the platform settings (landing page, public texts)",
                [key(SETTINGS_RESOURCE)], ["update"], roles=[SETTINGS_ROLE],
            ),
            permission("report-recipients", "Receive emailed reports", [key("dashboards")], ["read", "notify"], groups=["report-recipients"]),
        ],
    )


class Provisioner:
    def __init__(self, casdoor: CasdoorClient, settings: AccessSettings, resolver: Optional[AccessResolver] = None) -> None:
        self.casdoor = casdoor
        self.settings = settings
        self.resolver = resolver

    async def apply(self, organization: str, plan: Blueprint) -> ProvisionResult:
        """Create what does not exist yet (groups, then roles, then permissions)."""
        roles = {role.name for role in await self.casdoor.list_role_records(organization)}
        groups = {group.name for group in await self.casdoor.list_group_records(organization)}
        permissions = {p.name for p in await self.casdoor.list_permissions(organization)}
        result = ProvisionResult()

        async def create(kind: str, existing: set[str], obj, add) -> None:
            label = f"{kind}:{obj.name}"
            if obj.name in existing:
                result.existing.append(label)
                return
            await add(obj)
            result.created.append(label)

        for group in plan.groups:
            await create("group", groups, group, self.casdoor.add_group)
        for role in plan.roles:
            await create("role", roles, role, self.casdoor.add_role)
        for permission in plan.permissions:
            await create("permission", permissions, permission, self.casdoor.add_permission)
        if self.resolver is not None:
            self.resolver.invalidate(organization)
        return result

    async def provision(self, request: ProvisionRequest, organization: str) -> ProvisionResult:
        if request.kind == "system":
            return await self.bootstrap(organization)
        plan = blueprint(request, organization, self.settings.application, model=self.settings.casdoor_model)
        return await self.apply(organization, plan)

    async def bootstrap(self, organization: str) -> ProvisionResult:
        return await self.apply(organization, organization_blueprint(organization, self.settings.application, self.settings))

    async def provision_quietly(self, request: ProvisionRequest, organization: Optional[str]) -> None:
        """For background tasks: log instead of raising (the resource exists either way)."""
        if not organization or not self.settings.auto_provision:
            return
        try:
            result = await self.provision(request, organization)
        except (CasdoorUnavailable, CasdoorRejected) as exc:
            logger.warning("default access for %s %s in %s not created: %s", request.kind, request.resource, organization, exc)
            return
        except Exception:
            logger.exception("default access for %s %s in %s not created", request.kind, request.resource, organization)
            return
        if result.created:
            logger.info("default access for %s %s in %s: %s", request.kind, request.resource, organization, result.created)
