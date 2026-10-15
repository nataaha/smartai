"""Reads and stores the site settings (`site_settings`, key `site`)."""

from __future__ import annotations

import logging
from typing import Optional

from pydantic import ValidationError
from sqlmodel.ext.asyncio.session import AsyncSession

from smartai.auth.permissions import parse_grant
from smartai.server.forms.models import utcnow
from smartai.server.forms.schemas import UserContext
from smartai.server.forms.utils import has_grant, manages_all_organizations
from smartai.server.site.models import SiteSetting
from smartai.server.site.schemas import SiteMe, SiteSettings

logger = logging.getLogger(__name__)

KEY = "site"
#: The Casdoor role (and the permission it holds) that lets someone outside a global
#: organisation change the site settings — for deployments where the `built-in`
#: administrators cannot sign in to the app. Casdoor names cannot contain `:`.
SETTINGS_ROLE = "settings-admin"
#: The resource of that permission: `<org>:<app>:settings`, action `update`.
SETTINGS_RESOURCE = "settings"


def _explicit_settings_grant(user: UserContext) -> bool:
    """A grant on the `settings` resource itself: an organisation administrator's
    `<org>:<app>:*:manage` does not count, a deny on either still wins."""
    if not has_grant(user, SETTINGS_RESOURCE, "update"):
        return False
    for value in user.grants:
        if value.startswith("!"):
            continue
        try:
            grant = parse_grant(value)
        except ValueError:
            continue
        if grant.resource == SETTINGS_RESOURCE:
            return True
    return False


def can_edit(user: UserContext) -> bool:
    """The settings are shared by every organisation (they show before sign-in), so
    administrators of a global organisation change them, and whoever holds the
    `settings-admin` role or a grant on `<org>:<app>:settings` — never a tenant's admins
    merely for being admins."""
    if manages_all_organizations(user):
        return True
    if SETTINGS_ROLE in user.roles or SETTINGS_ROLE in user.permissions:
        return True
    return _explicit_settings_grant(user)


class SiteService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def _row(self) -> Optional[SiteSetting]:
        return await self.session.get(SiteSetting, KEY)

    async def get(self) -> SiteSettings:
        row = await self._row()
        if row is None:
            return SiteSettings()
        try:
            return SiteSettings.model_validate(row.value)
        except ValidationError:
            # Stored before a rule tightened: show the defaults rather than unchecked text.
            logger.warning("site settings in the database are invalid; using the defaults")
            return SiteSettings()

    async def me(self, user: UserContext) -> SiteMe:
        row = await self._row()
        editable = can_edit(user)
        return SiteMe(
            can_edit=editable,
            updated_by=row.updated_by if row and editable else None,
            updated_at=row.updated_at if row and editable else None,
        )

    async def update(self, body: SiteSettings, user: UserContext) -> SiteSettings:
        row = await self._row()
        if row is None:
            row = SiteSetting(key=KEY)
        row.value = body.model_dump(mode="json")
        row.updated_by = user.username or user.id
        row.updated_at = utcnow()
        self.session.add(row)
        await self.session.commit()
        logger.info("site settings changed by %s", row.updated_by)
        return body
