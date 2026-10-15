"""`/site` — the platform's public pages: landing page, platform name and texts.

    GET  /site/settings     the settings, for anyone (the web app reads them before sign-in)
    GET  /site/me           whether the caller may change them
    PUT  /site/settings     replace them (administrators of a global organisation, `<org>:<app>:settings:update`)
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, status

from smartai.server.site.dependencies import SiteServiceDep, SiteUserDep
from smartai.server.site.schemas import SiteMe, SiteSettings
from smartai.server.site.service import can_edit

router = APIRouter(prefix="/site", tags=["site"])


@router.get("/settings", response_model=SiteSettings)
async def get_settings(service: SiteServiceDep) -> SiteSettings:
    return await service.get()


@router.get("/me", response_model=SiteMe)
async def me(service: SiteServiceDep, user: SiteUserDep) -> SiteMe:
    return await service.me(user)


@router.put("/settings", response_model=SiteSettings)
async def update_settings(body: SiteSettings, service: SiteServiceDep, user: SiteUserDep) -> SiteSettings:
    if not can_edit(user):
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Changing the site settings needs the settings-admin role (<org>:<app>:settings, update).")
    return await service.update(body, user)
