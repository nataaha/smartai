from __future__ import annotations

import logging
from typing import Annotated, Any, Optional

from fastapi import BackgroundTasks, Depends, HTTPException, Query, Request, status

from smartai.auth.access import AccessResolver
from smartai.auth.admin.provisioning import Provisioner
from smartai.auth.admin.schemas import ProvisionRequest, ResourceKind
from smartai.auth.admin.service import Actor, AdminService
from smartai.auth.userModel import User
from smartai.auth.utils import get_current_user
from smartai.core.dependencies import SettingsDepends, get_app_settings, get_mobile_auth

logger = logging.getLogger(__name__)


def _names(values: Any) -> list[str]:
    return [str(v.get("name") if isinstance(v, dict) else v) for v in values or [] if v]


def claims_identity(claims: dict[str, Any]) -> tuple[Optional[str], Optional[str]]:
    """(organisation, Casdoor user name) of a Casdoor or mobile token."""
    organization = claims.get("owner") or claims.get("organization") or None
    username = claims.get("preferred_username") or claims.get("name") or claims.get("username") or None
    return organization, username


def resolver_of(app: Any) -> Optional[AccessResolver]:
    """The app's resolver, built on first use from the mobile auth service's Casdoor client."""
    resolver = getattr(app, "access_resolver", None)
    if resolver is None:
        mobile = getattr(app, "mobile_auth", None)
        if mobile is None:
            return None
        resolver = AccessResolver(mobile.casdoor, get_app_settings().auth.access)
        app.access_resolver = resolver
    return resolver


async def get_access_resolver(request: Request, mobile=Depends(get_mobile_auth)) -> AccessResolver:
    resolver = resolver_of(request.app)
    if resolver is None:
        resolver = AccessResolver(mobile.casdoor, get_app_settings().auth.access)
        request.app.access_resolver = resolver
    return resolver


ResolverDep = Annotated[AccessResolver, Depends(get_access_resolver)]


async def get_actor(resolver: ResolverDep, settings: SettingsDepends, user: User = Depends(get_current_user)) -> Actor:
    # Imported here: the auth package must not depend on the forms package at import time.
    from smartai.server.forms.constants import GLOBAL_ORGANIZATIONS

    claims = user.model_dump()
    organization, username = claims_identity(claims)
    admin_roles = {name.lower() for name in settings.auth.access.admin_roles}
    is_admin = bool(claims.get("isAdmin")) or bool({name.lower() for name in _names(claims.get("roles"))} & admin_roles)
    access = await resolver.grants_for(organization, username)
    manages_all = (is_admin or bool(access and access.is_admin)) and (organization is None or organization in GLOBAL_ORGANIZATIONS)
    return Actor(organization=organization, username=username, access=access, is_admin=is_admin, manages_all=manages_all)


ActorDep = Annotated[Actor, Depends(get_actor)]


async def get_admin_service(
    actor: ActorDep,
    resolver: ResolverDep,
    settings: SettingsDepends,
    organization: Optional[str] = Query(None, description="Global administrators: the organisation to manage"),
) -> AdminService:
    target = organization if organization and actor.manages_all else actor.organization
    if not target:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Your account belongs to no organisation.")
    return AdminService(
        resolver.casdoor, resolver, settings.auth.access, actor, target, application_name=settings.auth.application_name
    )


AdminServiceDep = Annotated[AdminService, Depends(get_admin_service)]


def schedule_default_access(
    request: Request,
    background: BackgroundTasks,
    *,
    kind: ResourceKind,
    resource: str,
    organization: Optional[str],
    display_name: str = "",
    sub: Optional[str] = None,
) -> None:
    """After a resource is created: give it its default roles, group and permissions
    (`auth.access.auto_provision`). Best effort, in the background."""
    resolver = resolver_of(request.app)
    if resolver is None or not organization:
        return
    try:
        provision = ProvisionRequest(kind=kind, resource=resource, sub=sub, display_name=display_name[:100])
    except ValueError:
        logger.warning("no default access for %s %r: not a valid resource name", kind, resource)
        return
    provisioner = Provisioner(resolver.casdoor, resolver.settings, resolver)
    background.add_task(provisioner.provision_quietly, provision, organization)
