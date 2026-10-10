from typing import Annotated, Optional

from fastapi import Depends, Request
from sqlmodel.ext.asyncio.session import AsyncSession

from smartai.core.dependencies import SettingsDepends
from smartai.core.state import StateStore, ValkeyStateStore
from smartai.server.bi.client import SupersetClient, get_superset_client
from smartai.server.bi.service import BiService
from smartai.server.forms.dependencies import get_form_session, get_form_user
from smartai.server.forms.schemas import UserContext


def get_bi_state(request: Request) -> StateStore:
    """The one-time sign-in codes (Valkey, shared by every worker; connects lazily)."""
    state = getattr(request.app, "bi_state", None)
    if state is None:
        state = request.app.bi_state = ValkeyStateStore.from_config(prefix="smartai:bi:")
    return state


def get_superset(settings: SettingsDepends) -> Optional[SupersetClient]:
    # Connected on first use, so the API boots while Superset is down.
    return get_superset_client(settings.superset) if settings.superset is not None else None


def get_bi_service(
    settings: SettingsDepends,
    session: Annotated[AsyncSession, Depends(get_form_session)],
    client: Annotated[Optional[SupersetClient], Depends(get_superset)],
    state: Annotated[StateStore, Depends(get_bi_state)],
) -> BiService:
    return BiService(session, settings.superset, client, state)


BiServiceDep = Annotated[BiService, Depends(get_bi_service)]
BiUserDep = Annotated[UserContext, Depends(get_form_user)]
