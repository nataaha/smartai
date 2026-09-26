"""FastAPI dependencies for the mobile sync endpoints: the caller and the service."""

from __future__ import annotations

from typing import Annotated, Any, Callable, Iterable

from fastapi import Depends, HTTPException, status

from smartai.auth.roles import expand_permissions
from smartai.auth.userModel import User
from smartai.auth.utils import get_current_user
from smartai.core.dependencies import (
    IcebergClickHouseDepends,
    LakehouseStreamDepends,
    ObservationStateDepends,
    S3Depends,
    SettingsDepends,
)
from smartai.server.lakehouse.service import Observer, ObservationSyncService

#: Permissions the mobile contract names.
CAPTURE = "records:capture"
REVIEW = "records:review"
READ_TEAM = "records:read:team"


def _names(items: Any) -> Iterable[str]:
    """Casdoor lists permissions/roles as objects with a `name`, groups as strings."""
    for item in items or ():
        if isinstance(item, str):
            yield item
        elif isinstance(item, dict) and item.get("name"):
            yield str(item["name"])


def observer_from_claims(user: User, *, enforce: bool = True) -> Observer:
    claims = user.model_dump()
    sub = claims.get("sub") or claims.get("id") or claims.get("name")
    if not sub:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="Token has no subject.")
    roles = list(_names(claims.get("roles")))
    # Roles imply their permissions (`smartai.auth.roles`); Casdoor role or group
    # names that are themselves permission names are honoured too.
    permissions = expand_permissions(
        roles,
        {
            *roles,
            *_names(claims.get("permissions")),
            *_names(claims.get("groups")),
            *str(claims.get("scope") or "").split(),
        },
    )
    return Observer(
        sub=str(sub),
        name=str(claims.get("displayName") or claims.get("name") or sub),
        # Mobile tokens carry the area as `org`; Casdoor tokens the organisation as `owner`.
        org=claims.get("org") or claims.get("owner") or claims.get("tenant"),
        permissions=frozenset(permissions),
        is_admin=bool(claims.get("isAdmin")),
        enforce=enforce,
    )


async def get_observer(
    settings: SettingsDepends, user: User = Depends(get_current_user)
) -> Observer:
    return observer_from_claims(user, enforce=settings.observations.enforce_permissions)


ObserverDepends = Annotated[Observer, Depends(get_observer)]


def require(permission: str) -> Callable[[Observer], Observer]:
    """Dependency: the caller, if they hold `permission` (403 otherwise)."""

    def _check(observer: ObserverDepends) -> Observer:
        if not observer.can(permission):
            raise HTTPException(status.HTTP_403_FORBIDDEN, detail=f"Missing permission {permission}.")
        return observer

    return _check


def get_observation_sync(
    state: ObservationStateDepends,
    clickhouse: IcebergClickHouseDepends,
    stream: LakehouseStreamDepends,
    s3: S3Depends,
    settings: SettingsDepends,
) -> ObservationSyncService:
    return ObservationSyncService(
        state=state, clickhouse=clickhouse, stream=stream, s3=s3, settings=settings
    )


ObservationSyncDepends = Annotated[ObservationSyncService, Depends(get_observation_sync)]
