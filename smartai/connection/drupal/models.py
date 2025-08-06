from enum import Enum

from pydantic import BaseModel


class ContentType(str, Enum):
    ARTICLE = "article"
    PAGE = "page"


class DrupalContent(BaseModel):
    title: str
    body: str
    type: ContentType
    status: bool = False
