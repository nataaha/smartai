from typing import Annotated, AsyncIterator, Callable, Optional

from fastapi import Depends, HTTPException, Request, status
from sqlmodel.ext.asyncio.session import AsyncSession

from smartai.auth.admin.dependencies import resolver_of
from smartai.auth.userModel import User
from smartai.auth.utils import get_current_user
from smartai.core.dependencies import SettingsDepends
from smartai.core.security.secrets import secret_box_for
from smartai.server.connections.lookup import LookupService
from smartai.server.connections.warehouse import get_warehouse
from smartai.server.forms.schemas import UserContext
from smartai.server.forms.service import FileStore, FormService
from smartai.server.forms.utils import user_context


async def get_form_session(request: Request) -> AsyncIterator[AsyncSession]:
    pg = getattr(request.app, "pg_client", None)
    if pg is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail="The forms database is not available.")
    async with pg.session() as session:
        yield session


def get_form_files(request: Request) -> Optional[FileStore]:
    return getattr(request.app, "s3_client", None)


def get_event_notifier(request: Request) -> Callable[[], None]:
    """Wakes the Kafka relay after a commit (a no-op when the relay is not running)."""
    relay = getattr(request.app, "form_event_relay", None)
    return relay.notify if relay is not None else (lambda: None)


async def get_form_user(request: Request, user: User = Depends(get_current_user)) -> UserContext:
    context = user_context(user)
    if not context.id:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="Token has no subject.")
    # Casdoor permissions in the `org:app:resource:action` form, through the
    # user's groups and roles (cached; none when Casdoor cannot be asked).
    resolver = resolver_of(request.app)
    if resolver is not None:
        access = await resolver.grants_for(context.organization, context.username)
        if access is not None:
            context.grants = access.grant_strings
            context.is_admin = context.is_admin or access.is_admin
    return context


def get_form_service(
    request: Request,
    settings: SettingsDepends,
    session: Annotated[AsyncSession, Depends(get_form_session)],
    files: Annotated[Optional[FileStore], Depends(get_form_files)],
    notify: Annotated[Callable[[], None], Depends(get_event_notifier)],
) -> FormService:
    # Values backed by a connection are checked against it on save.
    lookups = LookupService(
        session, settings, secret_box_for(settings), get_warehouse(settings), getattr(request.app, "cache_client", None)
    )
    return FormService(
        session, files=files, notify=notify, max_image_bytes=settings.max_image_bytes, lookups=lookups
    )


FormServiceDep = Annotated[FormService, Depends(get_form_service)]
FormUserDep = Annotated[UserContext, Depends(get_form_user)]
