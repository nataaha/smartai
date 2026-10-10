"""`/auth/admin` — users, roles, groups and permissions of a Casdoor organisation.

    GET    /auth/admin/me                     the caller's admin capabilities, actions, access levels
    GET    /auth/admin/overview               counts for the dashboard
    GET    /auth/me/access                    the caller's own groups, roles and grants
    GET|POST /auth/admin/users                (?q=&group=&role=&status=&offset=&limit=)
    GET|PATCH|DELETE /auth/admin/users/{name}
    GET    /auth/admin/users/{name}/access    effective access, with where each grant comes from
    GET|POST /auth/admin/roles
    GET|PATCH|DELETE /auth/admin/roles/{name}
    GET|POST /auth/admin/groups
    GET|PATCH|DELETE /auth/admin/groups/{name}
    GET|POST /auth/admin/permissions          (?resource=org:app:resource)
    GET|PATCH|DELETE /auth/admin/permissions/{name}
    GET    /auth/admin/resources              what permissions can be about (system parts, forms, connections)
    POST   /auth/admin/resources/provision    default roles, group and permissions for a resource
    POST   /auth/admin/bootstrap              the organisation's default group and admin roles

Global administrators pass `?organization=` to manage another organisation.
"""

from __future__ import annotations

import logging
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Query, Request, Response, status

from smartai.auth.access import EffectiveAccess
from smartai.auth.admin.dependencies import ActorDep, AdminServiceDep
from smartai.auth.admin.provisioning import LEVELS
from smartai.auth.admin.schemas import (
    AdminMe,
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
    UserAccess,
    UserCreate,
    UserList,
    UserOut,
    UserUpdate,
)
from smartai.auth.admin.service import AdminError
from smartai.auth.casdoor_client import CasdoorRejected, CasdoorUnavailable
from smartai.auth.permissions import ACTIONS
from smartai.core.dependencies import SettingsDepends

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth", tags=["auth", "users"])


async def _call(call):
    try:
        return await call
    except AdminError as exc:
        raise HTTPException(exc.status_code, detail=str(exc)) from exc
    except CasdoorRejected as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail=f"Casdoor refused: {exc}") from exc
    except CasdoorUnavailable as exc:
        logger.warning("Casdoor unavailable: %s", exc)
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail="The user directory (Casdoor) is unavailable.") from exc


# ── the caller ────────────────────────────────────────────────────────────────


@router.get("/admin/me", response_model=AdminMe)
async def admin_me(actor: ActorDep, settings: SettingsDepends):
    """What the caller may manage — drives the Administration navigation."""
    application = settings.auth.access.application
    return AdminMe(
        organization=actor.organization,
        application=application,
        user=actor.username,
        is_admin=actor.is_admin,
        capabilities=actor.capabilities(actor.organization, application),
        actions=list(ACTIONS),
        default_group=settings.auth.access.default_group,
        levels=LEVELS,
        available=actor.access is not None or actor.is_admin,
    )


@router.get("/me/access", response_model=EffectiveAccess)
async def my_access(actor: ActorDep):
    """The caller's groups, roles and permissions, resolved from Casdoor."""
    if actor.access is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail="Your access could not be read from Casdoor.")
    return actor.access


@router.get("/admin/overview", response_model=Overview)
async def overview(service: AdminServiceDep):
    return await _call(service.overview())


# ── users ─────────────────────────────────────────────────────────────────────


@router.get("/admin/users", response_model=UserList)
async def list_users(
    service: AdminServiceDep,
    q: str = Query("", max_length=100),
    group: Optional[str] = None,
    role: Optional[str] = None,
    status_: Optional[str] = Query(None, alias="status", pattern="^(active|disabled)$"),
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=500),
):
    return await _call(service.list_users(q=q, group=group, role=role, status=status_, offset=offset, limit=limit))


@router.post("/admin/users", response_model=UserOut, status_code=status.HTTP_201_CREATED)
async def create_user(body: UserCreate, service: AdminServiceDep):
    """Create a user in the default group (unless `groups` says otherwise)."""
    return await _call(service.create_user(body))


@router.get("/admin/users/{name}", response_model=UserOut)
async def get_user(name: str, service: AdminServiceDep):
    return await _call(service.get_user(name))


@router.patch("/admin/users/{name}", response_model=UserOut)
async def update_user(name: str, body: UserUpdate, service: AdminServiceDep):
    """Profile, password, enabled; `groups` / `roles` replace the user's memberships."""
    return await _call(service.update_user(name, body))


@router.delete("/admin/users/{name}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_user(name: str, service: AdminServiceDep):
    await _call(service.delete_user(name))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/admin/users/{name}/access", response_model=UserAccess)
async def user_access(name: str, service: AdminServiceDep):
    """Every group, role and grant of the user, with how they got it."""
    return await _call(service.user_access(name))


# ── roles ─────────────────────────────────────────────────────────────────────


@router.get("/admin/roles", response_model=list[RoleOut])
async def list_roles(service: AdminServiceDep):
    return await _call(service.list_roles())


@router.post("/admin/roles", response_model=RoleOut, status_code=status.HTTP_201_CREATED)
async def create_role(body: RoleCreate, service: AdminServiceDep):
    return await _call(service.create_role(body))


@router.get("/admin/roles/{name}", response_model=RoleOut)
async def get_role(name: str, service: AdminServiceDep):
    return await _call(service.get_role(name))


@router.patch("/admin/roles/{name}", response_model=RoleOut)
async def update_role(name: str, body: RoleUpdate, service: AdminServiceDep):
    """`users`, `groups`, `roles` (included roles) and `permissions` replace the current lists."""
    return await _call(service.update_role(name, body))


@router.delete("/admin/roles/{name}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_role(name: str, service: AdminServiceDep):
    await _call(service.delete_role(name))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ── groups ────────────────────────────────────────────────────────────────────


@router.get("/admin/groups", response_model=list[GroupOut])
async def list_groups(service: AdminServiceDep):
    return await _call(service.list_groups())


@router.post("/admin/groups", response_model=GroupOut, status_code=status.HTTP_201_CREATED)
async def create_group(body: GroupCreate, service: AdminServiceDep):
    return await _call(service.create_group(body))


@router.get("/admin/groups/{name}", response_model=GroupOut)
async def get_group(name: str, service: AdminServiceDep):
    return await _call(service.get_group(name))


@router.patch("/admin/groups/{name}", response_model=GroupOut)
async def update_group(name: str, body: GroupUpdate, service: AdminServiceDep):
    """`members` and `roles` replace the current lists."""
    return await _call(service.update_group(name, body))


@router.delete("/admin/groups/{name}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_group(name: str, service: AdminServiceDep):
    await _call(service.delete_group(name))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ── permissions ───────────────────────────────────────────────────────────────


@router.get("/admin/permissions", response_model=list[PermissionOut])
async def list_permissions(service: AdminServiceDep, resource: Optional[str] = Query(None, max_length=400)):
    return await _call(service.list_permissions(resource=resource))


@router.post("/admin/permissions", response_model=PermissionOut, status_code=status.HTTP_201_CREATED)
async def create_permission(body: PermissionCreate, service: AdminServiceDep):
    """`resources` are `org:application:resource[:sub]` keys, `actions` the verbs."""
    return await _call(service.create_permission(body))


@router.get("/admin/permissions/{name}", response_model=PermissionOut)
async def get_permission(name: str, service: AdminServiceDep):
    return await _call(service.get_permission(name))


@router.patch("/admin/permissions/{name}", response_model=PermissionOut)
async def update_permission(name: str, body: PermissionUpdate, service: AdminServiceDep):
    return await _call(service.update_permission(name, body))


@router.delete("/admin/permissions/{name}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_permission(name: str, service: AdminServiceDep):
    await _call(service.delete_permission(name))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ── resources ─────────────────────────────────────────────────────────────────


async def _catalog_sources(request: Request, organization: str) -> tuple[list[tuple[str, str, list[str]]], list[tuple[str, str]]]:
    """(form key, name, sub-form keys) and (connection id, name) of the organisation,
    from Postgres; empty when the forms database is not configured."""
    pg = getattr(request.app, "pg_client", None)
    if pg is None:
        return [], []
    # Imported here: the auth package must not depend on the forms package at import time.
    from sqlalchemy import or_
    from sqlmodel import select

    from smartai.server.connections.models import DataConnection
    from smartai.server.forms.models import FormDefinition

    forms: dict[str, tuple[int, str, list[str]]] = {}
    connections: list[tuple[str, str]] = []
    try:
        async with pg.session() as session:
            rows = await session.exec(
                select(FormDefinition).where(
                    or_(FormDefinition.organization.is_(None), FormDefinition.organization == organization)
                )
            )
            for row in rows.all():
                definition: dict[str, Any] = row.definition or {}
                children = [link.get("form") for link in definition.get("subforms") or [] if isinstance(link, dict) and link.get("form")]
                if row.form_key not in forms or forms[row.form_key][0] < row.version:
                    forms[row.form_key] = (row.version, row.name, children)
            for connection in (await session.exec(select(DataConnection).where(DataConnection.organization == organization))).all():
                connections.append((str(connection.id), connection.name))
    except Exception:
        logger.exception("could not read forms and connections for the resource catalogue")
    return (
        sorted(((key, name, children) for key, (_, name, children) in forms.items()), key=lambda f: f[1].lower()),
        sorted(connections, key=lambda c: c[1].lower()),
    )


@router.get("/admin/resources", response_model=list[ResourceEntry])
async def list_resources(request: Request, service: AdminServiceDep):
    """System parts, forms (with their sub-forms as sub-resources) and connections,
    with their keys and whether their default access exists."""
    forms, connections = await _catalog_sources(request, service.org)
    return await _call(service.resources(forms, connections))


@router.post("/admin/resources/provision", response_model=ProvisionResult)
async def provision_resource(body: ProvisionRequest, service: AdminServiceDep):
    """Create the resource's default roles, team group and permissions (idempotent)."""
    return await _call(service.provision(body))


@router.post("/admin/bootstrap", response_model=ProvisionResult)
async def bootstrap(service: AdminServiceDep):
    """The default group, administrator / designer / integration roles and the report recipients group."""
    return await _call(service.provision(ProvisionRequest(kind="system", resource="settings")))
