"""PostgreSQL table of the platform's site settings: the landing page, the platform
name and the texts of the public pages. One row per settings document (`key`);
the web app reads the `site` row before anyone signs in."""

from datetime import datetime
from typing import Any, Optional

from sqlmodel import Field, SQLModel

from smartai.server.forms.models import _json_column, _timestamp, utcnow


class SiteSetting(SQLModel, table=True):
    __tablename__ = "site_settings"

    key: str = Field(primary_key=True)
    #: A validated `SiteSettings` document (`schemas.py`).
    value: dict[str, Any] = Field(default_factory=dict, sa_column=_json_column())
    updated_by: Optional[str] = None
    updated_at: datetime = Field(default_factory=utcnow, sa_column=_timestamp())
