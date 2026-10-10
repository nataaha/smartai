"""Request and response bodies of the `/bi` API, and the sign-in ticket the
`smartai_superset` module redeems."""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field


class BiCapabilities(BaseModel):
    #: Has at least one dashboard to look at.
    view: bool = False
    #: BI setup: registers / syncs dashboards and opens Superset as an editor.
    design: bool = False
    #: Changes or removes registered dashboards.
    manage: bool = False
    #: May open Superset itself (single sign-on).
    superset: bool = False


class BiMe(BaseModel):
    organization: Optional[str] = None
    #: False when the config has no `superset:` section.
    configured: bool = True
    capabilities: BiCapabilities


class DashboardOut(BaseModel):
    id: str
    slug: str
    title: str
    organization: Optional[str] = None
    position: int = 0
    active: bool = True
    #: Embedding is set up for it in Superset.
    embeddable: bool = False
    #: The caller may edit it in Superset.
    can_edit: bool = False
    #: Only for callers who manage dashboards.
    superset_id: Optional[int] = None
    updated_at: Optional[datetime] = None


class DashboardUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: Optional[str] = Field(default=None, min_length=1, max_length=200)
    position: Optional[int] = None
    active: Optional[bool] = None


class SyncRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: Superset dashboard ids to register; omitted: every dashboard Superset lists.
    superset_ids: Optional[list[int]] = None


class SyncResult(BaseModel):
    added: int = 0
    updated: int = 0
    deactivated: int = 0
    dashboards: list[DashboardOut] = Field(default_factory=list)


class EmbedOut(BaseModel):
    """What `@superset-ui/embedded-sdk` needs; `superset_domain` is only ever handed out here."""

    dashboard_id: str
    embedded_id: str
    superset_domain: str
    guest_token: str


class SsoStart(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: Path inside Superset to land on, e.g. `/superset/dashboard/12/`.
    next: Optional[str] = None
    #: Or a registered dashboard to open (its slug).
    dashboard: Optional[str] = None


class SsoUrl(BaseModel):
    url: str
    expires_in: int


class SsoRedeem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_id: str
    client_secret: str
    code: str


class SsoTicket(BaseModel):
    """Who signs in to Superset and with what: the Superset module creates or
    updates the user, replaces their roles with `roles` and makes them an owner of
    `owned_dashboards`."""

    username: str
    email: str
    first_name: str
    last_name: str
    organization: Optional[str] = None
    roles: list[str]
    #: Superset ids of the dashboards the user may edit.
    owned_dashboards: list[int] = Field(default_factory=list)
    next: str = "/superset/welcome/"


class SupersetDashboard(BaseModel):
    """One row of Superset's `GET /api/v1/dashboard/`."""

    model_config = ConfigDict(extra="ignore")

    id: int
    dashboard_title: str = ""
    slug: Optional[str] = None
    published: bool = False
