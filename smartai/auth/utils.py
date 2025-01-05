from typing import Any, Dict, Optional
from fastapi import HTTPException, Request, Depends

from smartai.auth.config import Config
from smartai.auth.userModel import User
from starlette.status import HTTP_401_UNAUTHORIZED
from fastapi.security.utils import get_authorization_scheme_param

config = Config()



async def get_auth_scheme(req: Request):
    return req.app.oauth2_scheme

async def get_user_from_session(request: Request):
    #user = request.session.get("casdoorUser")
    #print("K:",request.session.keys())
    #print("K2:",request.cookies.get('fastapi-session'))
    user = request.app.CASDOOR_SDK.parse_jwt_token(request.cookies.get('fastapi-session'))
    if user is None:
        raise HTTPException(status_code=401, detail="Unauthorized")
    return user

def authRequired(request: Request):
    if "casdoorUser" in request.session.keys():
        return request.session["casdoorUser"]
    else:
        raise HTTPException(status_code=401, detail="Unauthorized")
    

async def get_current_user(req: Request):
    #print("Set cookie in req:",req.cookies.get("fastapi-session"))
    authorization = req.headers.get("Authorization")
    scheme, param = get_authorization_scheme_param(authorization)
    if not authorization or scheme.lower() != "bearer":
        raise HTTPException(
            status_code=HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
            headers={"WWW-Authenticate": "Bearer"},
        )
    else:
        pass
    user_info = req.app.CASDOOR_SDK.parse_jwt_token(param)
    if not user_info:
        raise HTTPException(status_code=401, detail="Invalid token")
    return User(**user_info)

async def get_user_permissions(user: User):
    return [{**permission, **{ 'code': permission.get('name')}} for permission in user.permissions] if user.permissions is not None else []
        

async def get_user_token(self, request: Request) -> Optional[str]:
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
