from typing import Any, Dict, Optional, Iterable, Tuple
from fastapi import HTTPException, Request, Depends

from smartai.auth.config import Config
from smartai.auth.userModel import User
from smartai.utils.config import init_config
from starlette.status import HTTP_401_UNAUTHORIZED
from fastapi.security.utils import get_authorization_scheme_param
from httpx import BasicAuth, Client, Auth
from pydantic import BaseModel


#config = Config()

class BearerAuth(Auth, BaseModel):
    token: str

    def auth_flow(self, request: Request) -> Iterable[Request]:
        """
        Adds the token to the request headers and yields the modified request.

        Args:
            request: The incoming request.

        Yields:
            The request with the Authorization header set.
        """
        request.headers["Authorization"] = f"Bearer {self.token}"
        yield request

def get_session(
        username : str = None,
        password: str = None,
        api_key: str = None ,
        api_key_name: str = "X-API-Key",
        token: str = None, 
        oauth_token: str = None
    ):
    session = Client()
    if token:
        session.headers.update({"Authorization": token })
    elif api_key:
        session = Client(headers={ api_key_name: api_key })
    elif oauth_token:
        session = Client(auth=BearerAuth(oauth_token))
    else:
        session.auth = (username, password)
    return session

async def get_dhis2_auth_session(params: Dict[str, str]) -> Optional[Tuple[Client, str]]:
    """Get DHIS2 auth session

    Args:
        params (Dict[str, str]): Dictionary with source as key and value as dhis2
            Also contains other parameters

    Returns:
        Optional[Tuple[Client, str]]: Authenticated client and the URL
    """
    config = await init_config()
    dhis2_config = config.get("dhis2")
    if params.get("source") == "dhis2" and dhis2_config:
        url = dhis2_config["url"]
        username = dhis2_config["username"]
        password = dhis2_config["password"]
        if not password or not username:
            raise ValueError("dhis2 username and password are required")
        return get_session(username=username, password=password), url
    return None, None
    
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
