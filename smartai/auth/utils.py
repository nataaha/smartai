from typing import Optional
from fastapi import HTTPException, Request, Depends, status

from smartai.auth.userModel import User
from smartai.core.dependencies import get_auth_config
from starlette.status import HTTP_401_UNAUTHORIZED
from fastapi.security.utils import get_authorization_scheme_param
from casdoor import AsyncCasdoorSDK
from yarl import URL


async def get_auth_scheme(req: Request,auth = Depends(get_auth_config)):
    return auth.oauth2_scheme

async def get_current_session(request: Request,auth = Depends(get_auth_config)):
    session_token = request.cookies.get("session_token")
    if not session_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session token missing"
        )
    
    # Verify session with Casdoor
    session = await auth.sdk.casdoor_sdk.get_session(session_token)
    if not session:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid session"
        )
    return session

async def get_user_from_session(request: Request, auth = Depends(get_auth_config)):
    if request.session is None or request.cookies.get('fastapi-session') is None:
        raise HTTPException(
            status_code=HTTP_401_UNAUTHORIZED,
            detail={
                "error": "Not authenticated",
                "status_code": HTTP_401_UNAUTHORIZED
            },
            headers={"WWW-Authenticate": "Bearer"},
        )
    user = auth.sdk.parse_jwt_token(request.cookies.get('fastapi-session'))
    if user is None:
        raise HTTPException(
            status_code=HTTP_401_UNAUTHORIZED,
            detail={
                "error": "Token is invalid",
                "status_code": HTTP_401_UNAUTHORIZED
            },
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user

def authRequired(request: Request):
    """
    Verify if the user is authenticated.

    Returns:
        user (dict): User profile data
    Raises:
        HTTPException: 401 if the user is not authenticated
    """
    if "casdoorUser" in request.session.keys():
        return request.session["casdoorUser"]
    else:
        raise HTTPException(status_code=401, detail="Unauthorized")
    

async def get_current_user(req: Request, auth = Depends(get_auth_config)):
    authorization = req.headers.get("Authorization")
    scheme, param = get_authorization_scheme_param(authorization)
    print(f"auth param: {param}")
    if not authorization or scheme.lower() != "bearer":
        raise HTTPException(
            status_code=HTTP_401_UNAUTHORIZED,
            detail={
                "error": "Not authenticated",
                "status_code": HTTP_401_UNAUTHORIZED
            },
            headers={"WWW-Authenticate": "Bearer"},
        )
    else:
        user_info = auth.sdk.parse_jwt_token(param)
        if not user_info:
            raise HTTPException(
                status_code=HTTP_401_UNAUTHORIZED,
                detail={
                    "error": "Token is invalid",
                    "status_code": HTTP_401_UNAUTHORIZED
                },
                headers={"WWW-Authenticate": "Bearer"},
            )
        return User(**user_info)

def get_user_permissions(user: User):
    return [{**permission, **{ 'code': permission.get('name')}} for permission in user.permissions] if user.permissions is not None else []
        

def get_user_groups(user: User):
    return [{**{ 'code': group}} for group in user.groups] if user.groups is not None else []

def can_user_approve(user: User):
    return any([group.lower().endswith('approve') for group in user.groups] if user.groups is not None else [])

def can_user_delete(user: User):
    return any([group.lower().endswith('delete_approve') for group in user.groups] if user.groups is not None else [])
        
def get_user_token(self, request: Request) -> Optional[str]:
    authorization = request.headers.get("Authorization")
    scheme, param = get_authorization_scheme_param(authorization)
    if not authorization or scheme.lower() != "bearer":
        if self.auto_error:
            raise HTTPException(
                status_code=HTTP_401_UNAUTHORIZED,
                detail="Not authenticated",
                headers={"WWW-Authenticate": "Bearer"},
            )
        else:
            return None  # pragma: nocover
    return param


async def get_auth_link(
        sdk: AsyncCasdoorSDK,
        redirect_uri: str,
        response_type: str = "code",
        scope: str = "read",
        state: str | None = None
    ) -> str:
    url = sdk.front_endpoint + "/login/oauth/authorize"
    params = {
        "client_id": sdk.client_id,
        "response_type": response_type,
        "redirect_uri": redirect_uri,
        "scope": scope,
        "app_name": sdk.application_name,
        "state": state
    }
    return str(URL(url).with_query(params))