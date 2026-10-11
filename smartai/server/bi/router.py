"""`/bi` — Superset dashboards in the app, and signing in to Superset without a password.

    GET    /bi/me                       the caller's capabilities (navigation)          signed in
    GET    /bi/dashboards               dashboards the caller may see (`?all=true`: hidden ones too, BI setup)  read
    POST   /bi/dashboards/sync          register Superset's dashboards                  dashboards:design
    PATCH  /bi/dashboards/{id}          title, order, shown/hidden                      dashboards:manage
    DELETE /bi/dashboards/{id}          remove from the app (stays in Superset)         dashboards:manage
    POST   /bi/dashboards/{slug}/embed  Superset address + guest token for the SDK      dashboards:<slug>:read
    POST   /bi/sso                      one-time link signing the caller in to Superset  dashboards:design, or update on one
    POST   /bi/sso/token                redeem a sign-in code (the Superset module, server to server)  client credentials

Permissions are Casdoor grants on `<org>:<app>:dashboards[:<slug>]:<action>`
(`smartai.server.bi.service`). Superset's address is only returned by `embed` and `sso`.
"""

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, Response, status

from smartai.auth.admin.dependencies import schedule_default_access
from smartai.auth.utils import get_current_user
from smartai.server.bi.dependencies import BiServiceDep, BiUserDep
from smartai.server.bi.exceptions import (
    BiError,
    BiNotConfiguredError,
    BiPermissionError,
    DashboardNotFoundError,
    EmbedOriginError,
    SsoCodeError,
    SupersetRequestError,
    SupersetUnavailableError,
)
from smartai.server.bi.schemas import (
    BiMe,
    DashboardOut,
    DashboardUpdate,
    EmbedOut,
    SsoRedeem,
    SsoStart,
    SsoTicket,
    SsoUrl,
    SyncRequest,
    SyncResult,
)
from smartai.server.forms.dependencies import get_form_user

router = APIRouter(prefix="/bi", tags=["bi"], dependencies=[Depends(get_form_user)])
#: Called by Superset, not by a user: authenticated by the SSO client credentials.
sso_router = APIRouter(prefix="/bi", tags=["bi"])


def _http_error(exc: BiError) -> HTTPException:
    codes: dict[type[BiError], int] = {
        DashboardNotFoundError: status.HTTP_404_NOT_FOUND,
        BiPermissionError: status.HTTP_403_FORBIDDEN,
        EmbedOriginError: status.HTTP_403_FORBIDDEN,
        SsoCodeError: status.HTTP_401_UNAUTHORIZED,
        BiNotConfiguredError: status.HTTP_503_SERVICE_UNAVAILABLE,
        SupersetUnavailableError: status.HTTP_503_SERVICE_UNAVAILABLE,
        SupersetRequestError: status.HTTP_502_BAD_GATEWAY,
    }
    return HTTPException(codes.get(type(exc), status.HTTP_400_BAD_REQUEST), detail=str(exc))


@router.get("/me", response_model=BiMe)
async def me(service: BiServiceDep, user: BiUserDep) -> BiMe:
    return await service.me(user)


@router.get("/dashboards", response_model=list[DashboardOut])
async def list_dashboards(
    service: BiServiceDep, user: BiUserDep, all: bool = Query(False, description="Hidden ones too (BI setup).")
) -> list[DashboardOut]:
    try:
        return await service.list(user, include_inactive=all)
    except BiError as exc:
        raise _http_error(exc) from exc


@router.post("/dashboards/sync", response_model=SyncResult)
async def sync_dashboards(
    service: BiServiceDep, user: BiUserDep, request: Request, background: BackgroundTasks, body: SyncRequest | None = None
) -> SyncResult:
    """New dashboards also get default access (viewer / subscriber / editor / manager
    roles and a team group, `auth.access.auto_provision`)."""
    try:
        result, added = await service.sync(body or SyncRequest(), user)
    except BiError as exc:
        raise _http_error(exc) from exc
    for row in added:
        schedule_default_access(
            request, background, kind="dashboard", resource="dashboards", sub=row.slug,
            display_name=row.title, organization=row.organization or user.organization,
        )
    return result


@router.patch("/dashboards/{dashboard_id}", response_model=DashboardOut)
async def update_dashboard(
    dashboard_id: str, body: DashboardUpdate, service: BiServiceDep, user: BiUserDep
) -> DashboardOut:
    try:
        return await service.update(dashboard_id, body, user)
    except BiError as exc:
        raise _http_error(exc) from exc


@router.delete("/dashboards/{dashboard_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_dashboard(dashboard_id: str, service: BiServiceDep, user: BiUserDep) -> Response:
    try:
        await service.delete(dashboard_id, user)
    except BiError as exc:
        raise _http_error(exc) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/dashboards/{slug}/embed", response_model=EmbedOut)
async def embed_dashboard(slug: str, request: Request, service: BiServiceDep, user: BiUserDep) -> EmbedOut:
    """Called again whenever the embedding SDK needs a fresh guest token."""
    try:
        return await service.embed(user, slug, origin=request.headers.get("origin"))
    except BiError as exc:
        raise _http_error(exc) from exc


@router.post("/sso", response_model=SsoUrl)
async def start_sso(
    service: BiServiceDep, user: BiUserDep, claims=Depends(get_current_user), body: SsoStart | None = None
) -> SsoUrl:
    try:
        return await service.start_sso(body or SsoStart(), user, getattr(claims, "email", None))
    except BiError as exc:
        raise _http_error(exc) from exc


@sso_router.post("/sso/token", response_model=SsoTicket)
async def redeem_sso(body: SsoRedeem, service: BiServiceDep) -> SsoTicket:
    try:
        return await service.redeem_sso(body.client_id, body.client_secret, body.code)
    except BiError as exc:
        raise _http_error(exc) from exc
