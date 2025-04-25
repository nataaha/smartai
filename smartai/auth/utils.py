import asyncio
from functools import lru_cache
from typing import Any, AsyncGenerator, Dict, List, Optional, Iterable, Tuple
from fastapi import HTTPException, Request, Depends, status

from smartai.auth.config import Config
from smartai.auth.userModel import User
from smartai.utils.config import init_config
from smartai.utils.query import AppIntegrationQueryRequest
from starlette.status import HTTP_401_UNAUTHORIZED
from fastapi.security.utils import get_authorization_scheme_param
from httpx import AsyncClient, Auth
from pydantic import BaseModel, ConfigDict


#config = Config()

class BearerAuth(BaseModel, Auth):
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

class ApiClient(BaseModel):
    url: str = None
    username : str = None
    password: str = None
    api_key: str = None
    api_key_name: str = "X-API-Key"
    token: str = None 
    oauth_token: str = None
    client: Optional[Any] = AsyncClient()
    model_config = ConfigDict(
        extra = 'allow'
    )
    def get_session(self):
        if self.token:
            self.client.headers.update({"Authorization": self.token })
        elif self.api_key:
            self.client.headers.update({ [self.api_key_name]: self.api_key })
        elif self.oauth_token:
            self.client.auth=BearerAuth(self.oauth_token)
        else:
            self.client.auth = (self.username, self.password)
        return self.client

    #@lru_cache()
    async def get_dhis2_auth_session(self,params: Dict[str, str]) -> Optional[Tuple[AsyncClient, str]]:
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
            self.url = dhis2_config["url"]
            self.username = dhis2_config["username"]
            self.password = dhis2_config["password"]
            if not self.password or not self.username:
                raise ValueError("dhis2 username and password are required")
            return self.get_session(), self.url
        return None, None
    
   # @lru_cache(maxsize=None)
    async def fetch_dhis2_stream(
        self,
        params: AppIntegrationQueryRequest,
    ) -> AsyncGenerator[List[Dict[str, Any]], None]:
        """Fetch tracked entity instances from a DHIS2 server.

        Args:
            params (AppIntegrationQueryRequest): The parameters for the request.
                The source and resource are required, and the query parameters
                will be passed to the DHIS2 API.

        Yields:
            AsyncGenerator[List[Tuple[str, Dict[str, Any]]], None]: A generator of tuples.
                Each tuple contains a unique ID and the corresponding data.
                The structure of the data is determined by the DHIS2 API.
        """
        query_params = {key: value for key, value in params.items() if key not in ["source", "resource"]}
        try:
            session, url = await self.get_dhis2_auth_session(params=params)
            response: Any = await session.get(
                f"{url}/api/{params.get('resource')}", params=query_params
            )
            if response.status_code == 200:
                data: List[Dict[str, Any]] = response.json().get(f"{params.get('resource')}", [])
                yield data
            else:
                yield []
        finally:
            await self.close()

    async def close(self):
        self.client.aclose()
    async def fetch_multiple(
        self, params: List[AppIntegrationQueryRequest]
    ) -> AsyncGenerator[List[Tuple[str, Dict[str, Any]]], None]:
        """Fetch multiple endpoints from an API server.

        Args:
            params (List[AppIntegrationQueryRequest]): A list of parameters for the requests.
                Each parameter is the same as the parameter for the fetch_dhis2_stream method.

        Yields:
            AsyncGenerator[List[Tuple[str, Dict[str, Any]]], None]: A generator of lists of tuples.
                Each tuple contains a unique ID and the corresponding data.
                The structure of the data is determined by the API endpoint results.
        """
        tasks = { self.fetch_dhis2_stream(param): f"{param.get('resource')}" for param in params }
        for task in tasks:
            resource = tasks[task]
            result = task
            yield resource, result

async def get_auth_scheme(req: Request):
    return req.app.oauth2_scheme
async def get_current_session(request: Request):
    session_token = request.cookies.get("session_token")
    if not session_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session token missing"
        )
    
    # Verify session with Casdoor
    session = await request.app.CASDOOR_SDK.casdoor_sdk.get_session(session_token)
    if not session:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid session"
        )
    return session
async def get_user_from_session(request: Request):
    #user = request.session.get("casdoorUser")
    #print("K:",request.session.keys())
    #print("K2:",request.cookies.get('fastapi-session'))
    if request.session is None or request.cookies.get('fastapi-session') is None:
        raise HTTPException(status_code=401, detail="Unauthorized")
    # session = get_current_session(request)
    # user = await casdoor_sdk.get_user(session.user_id)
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

def get_user_permissions(user: User):
    return [{**permission, **{ 'code': permission.get('name')}} for permission in user.permissions] if user.permissions is not None else []
        

def get_user_groups(user: User):
    return [{**{ 'code': group}} for group in user.groups] if user.groups is not None else []

def can_user_approve(user: User):
    return any([group.lower().endswith('approve') for group in user.groups] if user.groups is not None else [])
        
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
