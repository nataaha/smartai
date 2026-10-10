"""Permission keys: `organisation:application:resource[:subresource]:action`.

A Casdoor permission holds *resource keys* (`moh:smartai:lab-request`,
`moh:smartai:lab-request:lab-result`) in `resources` and the verbs in `actions`
(`read`, `review`, `approve`, ...). Expanding one gives *grants*, one per
resource × action: `moh:smartai:lab-request:lab-result:approve`.

Matching rules (`Grant.covers`):

* any segment may be `*`;
* a grant without a sub-resource covers every sub-resource of its resource;
* the action `*` (or `manage`) covers every action.

A grant whose permission's effect is `Deny` wins over every allow it matches.
"""

from __future__ import annotations

import re
from typing import Iterable, Literal, Optional

from pydantic import BaseModel, ConfigDict

__all__ = (
    "ACTIONS",
    "ALL_ACTIONS",
    "ActionInfo",
    "Grant",
    "ResourceKey",
    "SYSTEM_RESOURCES",
    "application_name",
    "granted",
    "parse_grant",
    "parse_resource",
)

ALL_ACTIONS = frozenset({"*", "manage"})
_SEGMENT = re.compile(r"^(\*|[A-Za-z0-9][A-Za-z0-9_.\-]{0,99})$")


class ActionInfo(BaseModel):
    name: str
    label: str
    description: str


#: The verbs the UI offers; Casdoor stores any string, so admins may add their own.
ACTIONS: tuple[ActionInfo, ...] = (
    ActionInfo(name="read", label="View", description="See records and pages"),
    ActionInfo(name="write", label="Create", description="Add new records or submissions"),
    ActionInfo(name="update", label="Edit", description="Change existing records"),
    ActionInfo(name="delete", label="Delete", description="Remove records"),
    ActionInfo(name="review", label="Review", description="Check and comment on submitted work"),
    ActionInfo(name="approve", label="Approve", description="Approve or reject submitted work"),
    ActionInfo(name="run", label="Run", description="Start jobs, syncs and imports"),
    ActionInfo(name="export", label="Export", description="Download and share data"),
    ActionInfo(name="design", label="Design", description="Change how a form or dashboard is built"),
    ActionInfo(name="notify", label="Receive", description="Receive emailed reports and alerts"),
    ActionInfo(name="manage", label="Full control", description="Every action, now and later"),
)

#: Resource names of the platform itself (`moh:smartai:users:update`).
SYSTEM_RESOURCES: dict[str, str] = {
    "users": "Users",
    "roles": "Roles",
    "groups": "User groups",
    "permissions": "Permissions",
    "settings": "Settings",
    "forms": "Form builder",
    "integrations": "Integrations",
    "dashboards": "Dashboards",
}


def _segment(value: str, what: str) -> str:
    value = value.strip()
    if not _SEGMENT.match(value):
        raise ValueError(f"invalid {what} {value!r}: letters, digits, '.', '_', '-' or '*'")
    return value


class ResourceKey(BaseModel):
    """`organisation:application:resource[:subresource]`."""

    model_config = ConfigDict(frozen=True)

    organization: str
    application: str
    resource: str
    sub: Optional[str] = None

    def __str__(self) -> str:
        parts = [self.organization, self.application, self.resource]
        if self.sub:
            parts.append(self.sub)
        return ":".join(parts)

    def grant(self, action: str) -> "Grant":
        return Grant(**self.model_dump(), action=action)


class Grant(ResourceKey):
    """A resource key and one action (and whether a Deny permission gave it)."""

    action: str
    effect: Literal["allow", "deny"] = "allow"

    def __str__(self) -> str:
        return f"{ResourceKey.__str__(self)}:{self.action}"

    @property
    def key(self) -> ResourceKey:
        return ResourceKey(
            organization=self.organization, application=self.application, resource=self.resource, sub=self.sub
        )

    def covers(
        self, organization: str, application: str, resource: str, action: str, sub: Optional[str] = None
    ) -> bool:
        def same(mine: str, theirs: str) -> bool:
            return mine == "*" or mine == theirs

        if not (same(self.organization, organization) and same(self.application, application)):
            return False
        if not same(self.resource, resource):
            return False
        if self.sub is not None and self.sub != "*" and self.sub != sub:
            return False
        return self.action in ALL_ACTIONS or self.action == action


def parse_resource(value: str) -> ResourceKey:
    parts = value.strip().split(":")
    if len(parts) not in (3, 4):
        raise ValueError(f"invalid resource {value!r}: organisation:application:resource[:subresource]")
    names = ("organisation", "application", "resource", "sub-resource")
    parts = [_segment(part, names[i]) for i, part in enumerate(parts)]
    return ResourceKey(organization=parts[0], application=parts[1], resource=parts[2], sub=parts[3] if len(parts) == 4 else None)


def parse_grant(value: str, effect: Literal["allow", "deny"] = "allow") -> Grant:
    parts = value.strip().split(":")
    if len(parts) not in (4, 5):
        raise ValueError(f"invalid permission {value!r}: organisation:application:resource[:subresource]:action")
    key = parse_resource(":".join(parts[:-1]))
    return key.grant(_segment(parts[-1], "action").lower()).model_copy(update={"effect": effect})


def expand(resources: Iterable[str], actions: Iterable[str], effect: Literal["allow", "deny"] = "allow") -> list[Grant]:
    """The grants of one Casdoor permission; malformed resources are skipped."""
    grants: list[Grant] = []
    verbs = [action.strip().lower() for action in actions if action and action.strip()]
    for resource in resources:
        try:
            key = parse_resource(resource)
        except ValueError:
            continue
        for verb in verbs:
            try:
                grants.append(key.grant(_segment(verb, "action")).model_copy(update={"effect": effect}))
            except ValueError:
                continue
    return grants


def granted(
    grants: Iterable[Grant | str],
    organization: Optional[str],
    application: str,
    resource: str,
    action: str,
    sub: Optional[str] = None,
) -> bool:
    """Whether `grants` allow `action` on the resource (and no deny covers it)."""
    allowed = False
    for grant in grants:
        if isinstance(grant, str):
            effect: Literal["allow", "deny"] = "deny" if grant.startswith("!") else "allow"
            try:
                grant = parse_grant(grant.lstrip("!"), effect)
            except ValueError:
                continue
        if not grant.covers(organization or "*", application, resource, action, sub):
            continue
        if grant.effect == "deny":
            return False
        allowed = True
    return allowed


def grant_strings(grants: Iterable[Grant]) -> list[str]:
    """Grants as strings; denies are prefixed with `!` (what `UserContext.grants` holds)."""
    return sorted({("!" if grant.effect == "deny" else "") + str(grant) for grant in grants})


_application: Optional[str] = None


def application_name() -> str:
    """The `application` segment this deployment checks (`auth.access.application`)."""
    global _application
    if _application is None:
        try:
            from smartai.core.settings import get_base_settings

            _application = get_base_settings().auth.access.application
        except Exception:  # no config file (tests, scripts): the default
            _application = "smartai"
    return _application


def slug(value: str, limit: int = 60) -> str:
    """A Casdoor-safe name: lowercase letters, digits and dashes."""
    text = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return text[:limit].strip("-") or "item"
