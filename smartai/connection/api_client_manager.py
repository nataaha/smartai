from typing import Any, AsyncGenerator, Dict, List, Optional, Tuple

from smartai.connection.auth_manager import BearerAuth
from smartai.utils.config import init_config
from smartai.utils.query import AppIntegrationQueryRequest
from httpx import AsyncClient
from pydantic import BaseModel, ConfigDict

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
            self.client.auth = BearerAuth(self.oauth_token)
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
        await self.client.aclose()
        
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