"""PostgreSQL table of the dashboards the app shows: the registry of Superset
dashboards, filled by `POST /bi/dashboards/sync`.

Who sees a dashboard is not stored here: it follows the Casdoor permissions on
`<org>:<app>:dashboards:<slug>` (viewer / subscriber / editor / manager roles are
provisioned when a dashboard is registered), so `slug` never changes once set.
"""

import uuid
from datetime import datetime
from typing import Optional

from sqlmodel import Field, SQLModel

from smartai.server.forms.models import _timestamp, utcnow


class BiDashboard(SQLModel, table=True):
    __tablename__ = "bi_dashboards"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    #: The sub-resource of its permission keys; unique within the organisation.
    slug: str = Field(index=True)
    title: str
    #: Superset's numeric dashboard id.
    superset_id: int = Field(index=True)
    #: Superset's embedded-dashboard UUID (what the embedding SDK loads).
    embedded_uuid: Optional[str] = None
    #: Casdoor organisation that owns it; NULL: shared with every organisation.
    organization: Optional[str] = Field(default=None, index=True)
    #: Order in the picker.
    position: int = 0
    #: Hidden from the picker when false (also set when it disappears from Superset).
    active: bool = True
    created_by: Optional[str] = None
    updated_by: Optional[str] = None
    created_at: datetime = Field(default_factory=utcnow, sa_column=_timestamp())
    updated_at: datetime = Field(default_factory=utcnow, sa_column=_timestamp())
