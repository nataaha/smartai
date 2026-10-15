"""Request and response bodies of the `/site` API.

Everything here is shown on public pages, before anyone signs in, so it is plain
text only: no HTML, Markdown, links, images or colours — the web app renders it
as text — with bounded lengths and no control characters. Empty texts fall back
to the web app's defaults."""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

#: Line breaks are allowed in the longer texts; every other control or format
#: character (bidi overrides, zero-width joiners…) is refused, so a text cannot
#: render differently from how it reads in the settings form.
_MULTILINE = {"login_message", "login_notice", "hero_text"}
_BLANK_LINES = re.compile(r"\n{3,}")


class SiteSettings(BaseModel):
    """What the public pages show. Readable by anyone; changed by platform administrators."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    #: Where `#/` goes: the marketing page, or straight to sign-in (`#/login`).
    landing_page: Literal["landing", "login"] = "landing"
    #: Shown in the brand, the sign-in title and the browser tab.
    platform_name: str = Field(default="SmartAI", min_length=1, max_length=60)
    #: The small line above the landing page headline.
    tagline: str = Field(default="", max_length=80)
    #: Landing page headline, and the highlighted words after it.
    hero_title: str = Field(default="", max_length=120)
    hero_highlight: str = Field(default="", max_length=80)
    hero_text: str = Field(default="", max_length=500)
    #: The sign-in page's side panel.
    login_headline: str = Field(default="", max_length=120)
    login_message: str = Field(default="", max_length=300)
    #: A notice above the sign-in form (maintenance, who to contact…).
    login_notice: str = Field(default="", max_length=300)

    @field_validator("*", mode="after")
    @classmethod
    def _plain_text(cls, value: str, info) -> str:
        if not isinstance(value, str):
            return value
        value = value.replace("\r\n", "\n").replace("\r", "\n")
        multiline = info.field_name in _MULTILINE
        for char in value:
            if char == "\n" and multiline:
                continue
            if unicodedata.category(char) in {"Cc", "Cf", "Co", "Cs"} or char in "  ":
                raise ValueError("must be plain text, without control or formatting characters")
        return _BLANK_LINES.sub("\n\n", value)


class SiteMe(BaseModel):
    """What the caller may do with the site settings — drives the Administration navigation."""

    can_edit: bool = False
    updated_by: Optional[str] = None
    updated_at: Optional[datetime] = None
