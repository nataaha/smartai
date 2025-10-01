from contextlib import asynccontextmanager
from typing import Annotated, Any, AsyncGenerator, Dict, List, Optional
from fastapi import HTTPException, Query
from httpx import AsyncClient, TimeoutException, RequestError, Limits, AsyncHTTPTransport
from pydantic import BaseModel, ConfigDict
from smartai.connection.auth_manager import BearerAuth
from smartai.utils.config import init_config
from smartai.utils.query import AppIntegrationQueryRequest

class ClientAuthParams:
    url: str = None
    username : str = None
    password: str = None
    api_key: str = None
    api_key_name: str = "X-API-Key"
    token: str = None 
    oauth_token: str = None
    query_params: Dict[str, str] = None

"""
http_manager = HTTPXManager()
async def get_httpx_client() -> AsyncGenerator[AsyncClient, None]:
    async with http_manager.session(
        base_url="https://api.example.com",
        headers={"User-Agent": "MyFastAPIApp/1.0"}
    ) as client:
        yield client
        
@asynccontextmanager
async def lifespan(app: FastAPI):
    manager = HTTPXManager()
    await manager.startup()  # Initialize connection pools
    app.state.httpx = manager
    yield
    await manager.shutdown()  # Cleanup all pools

app = FastAPI(lifespan=lifespan)

@app.get("/service1-data")
async def get_service1_data():
    async with app.state.httpx.get_client("https://api.service1.com") as client:
        response = await client.get("/data")
        return response.json()
"""
class HTTPXManager(BaseModel):
    url: str = None
    username : str = None
    password: str = None
    api_key: str = None
    api_key_name: str = "X-API-Key"
    token: str = None 
    oauth_token: str = None
    query_params: Dict[str, str] = None
    _client_auth: Optional[ClientAuthParams] = None
    _clients: Dict[str, AsyncClient] = {} 
    _default_timeout = 30.0
    _default_limits = Limits(
        max_connections=100,
        max_keepalive_connections=20
    )
    model_config = ConfigDict(
        extra = 'allow'
    )
    def __init__(self, **kwargs):
        super().__init__(**kwargs)

    async def get_config(self,params: Dict[str, str]) -> Optional[ str]:
        """Get DHIS2 auth session

        Args:
            params (Dict[str, str]): Dictionary with source as key and value as dhis2
                Also contains other parameters

        Returns:
            Optional[Tuple[Client, str]]: Authenticated client and the URL
        """
        config = await init_config()
        dhis2_config = config.get("dhis2")
        self._client_auth["dhis2"] =  { key: value for key, value in dhis2_config if dhis2_config is not None }
        
        if params.source == "dhis2" and dhis2_config:
            self.url = dhis2_config["url"]
            self.username = dhis2_config["username"]
            self.password = dhis2_config["password"]
            
            if not self.password or not self.username:
                raise ValueError("dhis2 username and password are required")
            return self.url
        return None

    @asynccontextmanager
    async def session(self, timeout: float = 30.0, **kwargs)->AsyncGenerator[AsyncClient, None]:
        """Async context manager for httpx sessions with built-in error handling"""
        url = await self.get_config(params=self.params)
        async with AsyncClient(
            base_url=url,
            #timeout=timeout,
            http2 =True,
            **kwargs
        ) as client:
            try:
                if self.token:
                    client.headers.update({"Authorization": self.token })
                elif self.api_key:
                    client.headers.update({ [self.api_key_name]: self.api_key })
                elif self.oauth_token:
                    client.auth=BearerAuth(self.oauth_token)
                else:
                    client.auth = (self.username, self.password)
                yield client
            except TimeoutException:
                raise HTTPException(status_code=504, detail="Upstream service timeout")
            except RequestError as e:
                raise HTTPException(
                    status_code=502,
                    detail=f"Upstream connection error: {str(e)}"
                )
            finally:
                await client.aclose()
    async def startup(self):
        """Pre-warm connections to frequently used domains"""
        await self.get_client()

    async def shutdown(self):
        """Gracefully close all connection pools"""
        for client in self._clients.values():
            await client.aclose()
        self._clients.clear()

    @asynccontextmanager
    async def get_client(
        self,
        base_url: str = None,
        timeout: float = None,
        limits: Limits = None,
        **kwargs
    ) -> AsyncGenerator[AsyncClient, None]:
        """Get or create a domain-specific connection pool"""
        # Make an array to connect to multiple domains apis
        ext_url = await self.get_config(params=self.params) or base_url
        if ext_url not in self._clients:
            self._clients[ext_url] = AsyncClient(
                base_url= ext_url,
                #timeout=timeout or self._default_timeout,
                #limits=limits or self._default_limits,
                transport= AsyncHTTPTransport(retries=2),
                **kwargs
            )
            if self.token[ext_url]:
                client.headers.update({"Authorization": self.token[ext_url] })
            elif self.api_key[ext_url]:
                client.headers.update({ [self.api_key_name[ext_url]]: self.api_key[ext_url] })
            elif self.oauth_token[ext_url]:
                client.auth=BearerAuth(self.oauth_token[ext_url])
            else:
                client.auth = (self.username[ext_url], self.password[ext_url])
        
        client = self._clients[ext_url]
        try:
            yield client
        except TimeoutException:
            raise HTTPException(504, detail=f"Timeout with {ext_url}")
        except RequestError as e:
            raise HTTPException(502, detail=f"Connection error to {ext_url}: {e}")

    def get_query_params(self, params: Annotated[AppIntegrationQueryRequest,Query()]) -> Dict[str, str]:
        query_params = {key: value for key, value in params.dict().items() if key not in ["source", "resource"]}
        self.query_params = query_params
        return self.query_params
    
    async def get_data(
        self,
        params: Annotated[AppIntegrationQueryRequest,Query()],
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
        self.params = params
        self.get_query_params(params=params)
        try:
            response: Any = await self.session.get(
                f"{self.url}/api/{ params.resource }", params=self.query_params
            )
            if response.status_code == 200:
                data: List[Dict[str, Any]] = response.json().get(f"{params.resource}", [])
                yield data
            else:
                yield []
        finally:
            pass




            