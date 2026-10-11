"""Dashboards (Superset): who sees which, guest tokens, and signing in to Superset.

Everything is decided here, from the caller's Casdoor grants on the `dashboards`
resource (`<org>:<app>:dashboards[:<slug>]:<action>`):

- `read` on a dashboard (or on `dashboards`) shows it in the app, embedded with a
  guest token minted for that dashboard only;
- `update` / `design` on a dashboard opens it in Superset with the caller as owner;
- `design` on `dashboards` is BI setup: syncing the registry and Superset's editor role;
- `manage` on `dashboards` (or an administrator) is Superset's `Admin`.

Signing in to Superset never asks for a password: `start_sso` stores a one-time
code (Valkey) holding an :class:`SsoTicket` and returns a link to Superset's
`/smartai/sso`; the `smartai_superset` module redeems the code server to server
(`redeem_sso`) and signs the user in.
"""

from __future__ import annotations

import hmac
import logging
import secrets
import uuid
from typing import Iterable, Optional
from urllib.parse import quote, urlsplit

from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from smartai.auth.permissions import slug as safe_slug
from smartai.core.settings import SupersetSettings
from smartai.core.state import StateStore, StateUnavailable
from smartai.server.bi.client import SupersetClient
from smartai.server.bi.exceptions import (
    BiNotConfiguredError,
    BiPermissionError,
    DashboardNotFoundError,
    EmbedOriginError,
    SsoCodeError,
    SupersetUnavailableError,
)
from smartai.server.bi.models import BiDashboard
from smartai.server.bi.schemas import (
    BiCapabilities,
    BiMe,
    DashboardOut,
    DashboardUpdate,
    EmbedOut,
    SsoStart,
    SsoTicket,
    SsoUrl,
    SyncRequest,
    SyncResult,
)
from smartai.server.forms.models import utcnow
from smartai.server.forms.schemas import UserContext
from smartai.server.forms.utils import has_grant, in_organization, manages_all_organizations

logger = logging.getLogger(__name__)

RESOURCE = "dashboards"
_CODE_PREFIX = "sso:"
_USED_PREFIX = "sso-used:"


# ── permissions ───────────────────────────────────────────────────────────────


def can_manage(user: UserContext) -> bool:
    return user.is_admin or has_grant(user, RESOURCE, "manage")


def can_design(user: UserContext) -> bool:
    return can_manage(user) or has_grant(user, RESOURCE, "design")


def can_read(user: UserContext, dashboard: BiDashboard) -> bool:
    return can_design(user) or has_grant(user, RESOURCE, "read", dashboard.slug)


def can_edit(user: UserContext, dashboard: BiDashboard) -> bool:
    return (
        can_design(user)
        or has_grant(user, RESOURCE, "update", dashboard.slug)
        or has_grant(user, RESOURCE, "design", dashboard.slug)
    )


def superset_roles(user: UserContext, role_map: dict[str, list[str]], edits_some: bool) -> list[str]:
    """Superset roles of the caller, or [] when they may not open Superset."""
    if can_manage(user):
        return list(role_map.get("admin", ["Admin"]))
    if can_design(user):
        return list(role_map.get("editor", ["Alpha"]))
    if edits_some:
        return list(role_map.get("dashboard_editor", ["Gamma"]))
    return []


def _safe_next(path: Optional[str]) -> Optional[str]:
    """A path inside Superset only — never another host."""
    if not path or not path.startswith("/") or path.startswith("//") or "\\" in path:
        return None
    return path


def superset_username(user: UserContext) -> str:
    """Casdoor's `<organisation>/<name>`, so two organisations' users never share a Superset account."""
    name = user.username or user.id
    return f"{user.organization}/{name}" if user.organization else name


# ── service ───────────────────────────────────────────────────────────────────


class BiService:
    def __init__(
        self,
        session: AsyncSession,
        settings: Optional[SupersetSettings],
        client: Optional[SupersetClient],
        state: StateStore,
    ) -> None:
        self.session = session
        self.settings = settings
        self.client = client
        self.state = state

    def _configured(self) -> tuple[SupersetSettings, SupersetClient]:
        if self.settings is None or self.client is None:
            raise BiNotConfiguredError("Dashboards are not set up: the config has no `superset:` section.")
        return self.settings, self.client

    async def _visible(self, user: UserContext, *, include_inactive: bool = False) -> list[BiDashboard]:
        query = select(BiDashboard).order_by(BiDashboard.position, BiDashboard.title)
        if not include_inactive:
            query = query.where(BiDashboard.active == True)  # noqa: E712
        rows = (await self.session.exec(query)).all()
        return [row for row in rows if in_organization(row.organization, user)]

    def _out(self, row: BiDashboard, user: UserContext) -> DashboardOut:
        return DashboardOut(
            id=str(row.id),
            slug=row.slug,
            title=row.title,
            organization=row.organization,
            position=row.position,
            active=row.active,
            embeddable=bool(row.embedded_uuid),
            can_edit=can_edit(user, row),
            superset_id=row.superset_id if can_design(user) else None,
            updated_at=row.updated_at,
        )

    async def me(self, user: UserContext) -> BiMe:
        if self.settings is None:
            return BiMe(organization=user.organization, configured=False, capabilities=BiCapabilities())
        rows = await self._visible(user)
        design = can_design(user)
        edits_some = any(can_edit(user, row) for row in rows)
        return BiMe(
            organization=user.organization,
            capabilities=BiCapabilities(
                view=design or any(can_read(user, row) for row in rows),
                design=design,
                manage=can_manage(user),
                superset=bool(superset_roles(user, self.settings.role_map, edits_some)),
            ),
        )

    async def list(self, user: UserContext, *, include_inactive: bool = False) -> list[DashboardOut]:
        self._configured()
        rows = await self._visible(user, include_inactive=include_inactive and can_design(user))
        return [self._out(row, user) for row in rows if can_read(user, row)]

    async def _get(self, user: UserContext, *, slug: Optional[str] = None, id: Optional[str] = None) -> BiDashboard:
        query = select(BiDashboard)
        query = query.where(BiDashboard.slug == slug) if slug is not None else query.where(BiDashboard.id == _uuid(id))
        rows = [
            row for row in (await self.session.exec(query)).all()
            if in_organization(row.organization, user) and can_read(user, row)
        ]
        if not rows:
            raise DashboardNotFoundError("No such dashboard.")
        # A slug can repeat across organisations: the caller's own comes first.
        return next((row for row in rows if row.organization == user.organization), rows[0])

    async def embed(self, user: UserContext, slug: str, origin: Optional[str] = None) -> EmbedOut:
        settings, client = self._configured()
        _check_origin(origin, settings.allowed_domains)
        row = await self._get(user, slug=slug)
        if not row.active:
            raise DashboardNotFoundError("No such dashboard.")
        if not row.embedded_uuid:
            row.embedded_uuid = await client.enable_embedding(row.superset_id, settings.allowed_domains)
            row.updated_at = utcnow()
            self.session.add(row)
            await self.session.commit()
            await self.session.refresh(row)
        names = (user.name or user.username or user.id).split(" ", 1)
        token = await client.guest_token(
            {"username": superset_username(user), "first_name": names[0], "last_name": names[1] if len(names) > 1 else ""},
            [row.embedded_uuid],
            self._rls(row, user),
        )
        return EmbedOut(
            dashboard_id=str(row.id),
            embedded_id=row.embedded_uuid,
            superset_domain=settings.url.rstrip("/"),
            guest_token=token,
        )

    def _rls(self, row: BiDashboard, user: UserContext) -> list[dict[str, str]]:
        assert self.settings is not None
        values = {"organization": user.organization or "", "username": user.username or user.id}
        clauses = [*self.settings.rls.get("*", []), *self.settings.rls.get(row.slug, [])]
        return [{"clause": clause.format(**{k: v.replace("'", "''") for k, v in values.items()})} for clause in clauses]

    # ── registry ──────────────────────────────────────────────────────────────

    async def sync(self, body: SyncRequest, user: UserContext) -> tuple[SyncResult, list[BiDashboard]]:
        """Registers Superset's dashboards in the caller's organisation (shared, for
        an administrator of a global organisation). Returns the rows it added too,
        which get default access."""
        settings, client = self._configured()
        if not can_design(user):
            raise BiPermissionError("Syncing dashboards needs the dashboards:design permission.")
        organization = None if manages_all_organizations(user) else user.organization
        listed = await client.list_dashboards()
        if body.superset_ids is not None:
            wanted = set(body.superset_ids)
            listed = [item for item in listed if item.id in wanted]
        # `== None` is `IS NULL`: the shared dashboards.
        rows = await self.session.exec(select(BiDashboard).where(BiDashboard.organization == organization))
        existing = {row.superset_id: row for row in rows.all()}
        taken = {row.slug for row in existing.values()}
        result = SyncResult()
        added: list[BiDashboard] = []
        now = utcnow()
        for item in listed:
            title = item.dashboard_title or f"Dashboard {item.id}"
            row = existing.get(item.id)
            if row is None:
                slug = _unique(safe_slug(item.slug or title), taken)
                taken.add(slug)
                row = BiDashboard(
                    slug=slug, title=title, superset_id=item.id, organization=organization,
                    position=len(existing) + len(added), created_by=user.id, updated_by=user.id,
                )
                added.append(row)
                result.added += 1
            else:
                if not row.active and body.superset_ids is not None:
                    row.active = True
                row.title = title
                row.updated_by = user.id
                row.updated_at = now
                result.updated += 1
            # Every sync, not only the first: keeps Superset's `allowed_domains` (checked
            # against the iframe's referrer) in step with the config.
            row.embedded_uuid = await client.enable_embedding(item.id, settings.allowed_domains)
            self.session.add(row)
        if body.superset_ids is None:
            present = {item.id for item in listed}
            for superset_id, row in existing.items():
                if superset_id not in present and row.active:
                    row.active = False
                    row.updated_at = now
                    self.session.add(row)
                    result.deactivated += 1
        await self.session.commit()
        result.dashboards = [self._out(row, user) for row in await self._visible(user, include_inactive=True)]
        return result, added

    async def update(self, dashboard_id: str, body: DashboardUpdate, user: UserContext) -> DashboardOut:
        self._configured()
        if not can_manage(user):
            raise BiPermissionError("Changing dashboards needs the dashboards:manage permission.")
        row = await self._get(user, id=dashboard_id)
        for field, value in body.model_dump(exclude_unset=True).items():
            setattr(row, field, value)
        row.updated_by = user.id
        row.updated_at = utcnow()
        self.session.add(row)
        await self.session.commit()
        await self.session.refresh(row)
        return self._out(row, user)

    async def delete(self, dashboard_id: str, user: UserContext) -> None:
        """Removes it from the app only; the dashboard stays in Superset."""
        self._configured()
        if not can_manage(user):
            raise BiPermissionError("Removing dashboards needs the dashboards:manage permission.")
        row = await self._get(user, id=dashboard_id)
        await self.session.delete(row)
        await self.session.commit()

    # ── single sign-on ────────────────────────────────────────────────────────

    async def start_sso(self, body: SsoStart, user: UserContext, email: Optional[str]) -> SsoUrl:
        settings, _ = self._configured()
        rows = await self._visible(user)
        owned = [row.superset_id for row in rows if can_edit(user, row)]
        roles = superset_roles(user, settings.role_map, bool(owned))
        if not roles:
            raise BiPermissionError("Opening Superset needs dashboards:design, or update on a dashboard.")
        target = _safe_next(body.next)
        if body.dashboard is not None:
            row = await self._get(user, slug=body.dashboard)
            target = f"/superset/dashboard/{row.superset_id}/"
        username = superset_username(user)
        names = (user.name or user.username or user.id).split(" ", 1)
        ticket = SsoTicket(
            username=username,
            email=email or f"{safe_slug(username)}@users.smartai.invalid",
            first_name=names[0],
            last_name=names[1] if len(names) > 1 else "-",
            organization=user.organization,
            roles=roles,
            owned_dashboards=[] if can_design(user) else owned,
            next=target or "/superset/welcome/",
        )
        code = secrets.token_urlsafe(32)
        try:
            await self.state.set(_CODE_PREFIX + code, ticket.model_dump_json(), ttl=settings.sso_code_ttl_seconds)
        except StateUnavailable as exc:
            raise SupersetUnavailableError("The sign-in could not be prepared (Valkey is unavailable).") from exc
        url = f"{settings.url.rstrip('/')}/smartai/sso?code={quote(code)}"
        return SsoUrl(url=url, expires_in=settings.sso_code_ttl_seconds)

    async def redeem_sso(self, client_id: str, client_secret: str, code: str) -> SsoTicket:
        """For the Superset module: a code works once, within `sso_code_ttl_seconds`."""
        settings, _ = self._configured()
        id_ok = hmac.compare_digest(client_id.encode(), settings.sso_client_id.encode())
        secret_ok = bool(settings.sso_client_secret) and hmac.compare_digest(
            client_secret.encode(), settings.sso_client_secret.encode()
        )
        if not (id_ok and secret_ok):
            raise SsoCodeError("Unknown client.")
        try:
            raw = await self.state.get(_CODE_PREFIX + code)
            first = raw is not None and await self.state.set(
                _USED_PREFIX + code, "1", ttl=settings.sso_code_ttl_seconds, nx=True
            )
            await self.state.delete(_CODE_PREFIX + code)
        except StateUnavailable as exc:
            raise SupersetUnavailableError("Valkey is unavailable.") from exc
        if raw is None or not first:
            raise SsoCodeError("The sign-in code is unknown, expired or already used.")
        return SsoTicket.model_validate_json(raw)


def _origin(url: str) -> tuple[str, str, Optional[int]]:
    parts = urlsplit(url.strip())
    scheme = parts.scheme.lower()
    return scheme, (parts.hostname or "").lower(), parts.port or {"http": 80, "https": 443}.get(scheme)


def _check_origin(origin: Optional[str], allowed_domains: list[str]) -> None:
    """Superset serves an embedded dashboard only to a page whose origin is in the
    `allowed_domains` it was embedded with (empty: any), and refuses the iframe
    with a bare 403 otherwise. Says so here, naming the origin, instead."""
    if not origin or not allowed_domains:
        return
    if _origin(origin) not in {_origin(domain) for domain in allowed_domains}:
        raise EmbedOriginError(
            f"Dashboards cannot be embedded in a page served from {origin}: add it to "
            "superset.allowed_domains (and SMARTAI_APP_ORIGINS on Superset), then sync the dashboards again."
        )


def _unique(base: str, taken: Iterable[str]) -> str:
    taken = set(taken)
    candidate, n = base, 2
    while candidate in taken:
        candidate = f"{base}-{n}"
        n += 1
    return candidate


def _uuid(value: Optional[str]) -> uuid.UUID:
    try:
        return uuid.UUID(str(value))
    except ValueError as exc:
        raise DashboardNotFoundError("No such dashboard.") from exc
