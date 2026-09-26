"""App roles and the permissions they imply — mirrors the client's `services/auth/Roles.ts`.

The UI uses the same table to decide what to show; the server enforces it.
"""

from __future__ import annotations

from typing import Iterable, Literal, Optional

AppRole = Literal["enumerator", "supervisor", "admin"]

#: Role -> (inherited role, own permissions).
_ROLES: dict[str, tuple[Optional[str], frozenset[str]]] = {
    "enumerator": (None, frozenset({"records:read:own", "records:capture", "review:read:own"})),
    "supervisor": ("enumerator", frozenset({"records:read:team", "records:review"})),
    "admin": ("supervisor", frozenset({"admin:read", "admin:users:read", "admin:policies:read"})),
}

APP_ROLES: tuple[str, ...] = tuple(_ROLES)


def role_permissions(role: str) -> frozenset[str]:
    """Every permission `role` grants, inherited ones included (empty for unknown roles)."""
    permissions: set[str] = set()
    current: Optional[str] = role
    while current in _ROLES:
        parent, own = _ROLES[current]
        permissions |= own
        current = parent
    return frozenset(permissions)


def expand_permissions(roles: Iterable[str], extra: Iterable[str] = ()) -> frozenset[str]:
    """Permissions granted by `roles` plus the `extra` grants."""
    granted: set[str] = set(extra)
    for role in roles:
        granted |= role_permissions(role)
    return frozenset(granted)


def app_roles(casdoor_roles: Iterable[str], role_map: Optional[dict[str, str]] = None) -> list[str]:
    """Casdoor role names mapped onto app roles, ordered from least to most privileged."""
    mapping = role_map or {}
    found = {mapping.get(name, name).lower() for name in casdoor_roles}
    return [role for role in APP_ROLES if role in found]
