from typing import Annotated

from fastapi import Depends
from sqlmodel.ext.asyncio.session import AsyncSession

from smartai.server.forms.dependencies import get_form_session, get_form_user
from smartai.server.forms.schemas import UserContext
from smartai.server.site.service import SiteService


def get_site_service(session: Annotated[AsyncSession, Depends(get_form_session)]) -> SiteService:
    return SiteService(session)


SiteServiceDep = Annotated[SiteService, Depends(get_site_service)]
SiteUserDep = Annotated[UserContext, Depends(get_form_user)]
