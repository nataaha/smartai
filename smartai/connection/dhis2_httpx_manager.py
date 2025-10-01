from datetime import datetime, timezone
import httpx
import asyncio
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Optional, Tuple
from smartai.core.utils.helpers import get_duration_from_iso
from smartai.utils.config import sync_init_config
from tenacity import retry, stop_after_attempt, wait_exponential
from dotenv import load_dotenv
from pydantic import BaseModel, ConfigDict
import os
from dateutil.relativedelta import relativedelta


load_dotenv()
class DHIS2ClientManager(BaseModel):
    """
    # Usage Example
    async def main():
        dhis2 = DHIS2ClientManager(
            base_url="https://dhis2-instance.org/api",
            username="api_user",
            password="secure_password",
            max_connections=5,
            rate_limit=10  # 10 requests per second
        )

        try:
            # Example 1: Single request
            async with dhis2.client_session() as client:
                response = await dhis2._make_request(
                    client,
                    "/organisationUnits/xyz",
                    params={"fields": "id,name,code"}
                )
                print(response.json())

            # Example 2: Paginated data
            async for page in dhis2.get_paginated_data(
                "/dataValueSets",
                params={"dataSet": "abc123"}
            ):
                process_data(page['dataValues'])

        except httpx.HTTPStatusError as e:
            print(f"HTTP error: {e.response.status_code} - {e.response.text}")
        finally:
            # Cleanup is handled automatically by the context manager
            pass

    if __name__ == "__main__":
        asyncio.run(main())
    """
    base_url: Optional[str] = os.getenv("DHIS2_BASE_URL") or 'http://localhost',
    username: Optional[str] = os.getenv("DHIS2_USERNAME") or None,
    password: Optional[str] = os.getenv("DHIS2_PASSWORD") or None,
    timeout: float = 5.0,
    max_connections: Optional[int] = 100,
    rate_limit: Optional[int] = None
    auth: Optional[Tuple] = None
    _rate_limiter: Optional[Any] = None

    model_config = ConfigDict(
        extra = 'allow',
        arbitrary_types_allowed=True
    )
    def __init__(
        self,
        **kwargs
    ):
        super().__init__(**kwargs)
        self.httpx_config = self._load_config()
        self.base_url = self.base_url.rstrip('/')
        self.auth = (self.username, self.password)
        self._semaphore = asyncio.Semaphore(self.max_connections)
        if self.rate_limit:
            self._rate_limiter = asyncio.Semaphore(self.rate_limit)
        


    def _load_config(self) -> dict:
        """Load Data Lake configuration from YAML file."""
        try:
            config = sync_init_config()
            if config.get('dhis2') is None:
                print(f"DHIS2 profile not found in config file")
            else:
                if config['dhis2'].get('username'):
                    self.username = config['dhis2']['username']
                if config['dhis2'].get('password'):
                    self.password = config['dhis2']['password']
                if config['dhis2'].get('url'):
                    self.base_url = f"{config['dhis2']['url']}/api" or 'https://localhost'
            return config['dhis2']
        except KeyError:
            print(f"DHIS2 profile not found in config file")
            return None

    @asynccontextmanager
    async def client_session(self) -> AsyncIterator[httpx.AsyncClient]:
        """Managed async client with connection pooling and cleanup"""
        limits = httpx.Limits(
            max_connections=self.max_connections,
            max_keepalive_connections=20,
            keepalive_expiry=5
        )
        async with httpx.AsyncClient(
            base_url= self.base_url,
            auth=self.auth,
           # timeout=self.timeout,
           # limits=limits,
            follow_redirects=True,
            http2= True,
            event_hooks={
                'request': [self._log_request],
                'response': [self._log_response]
            }
        ) as client:
            try:
                yield client
            finally:
                await client.aclose()

    async def _log_request(self, request: httpx.Request):
        """Log outgoing requests"""
        print(f"Request: {request.method} {request.url}")

    async def _log_response(self, response: httpx.Response):
        """Log responses"""
        print(f"Response: {response.status_code} {response.request.method} {response.request.url}")

    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=4, max=10),
        reraise=True
    )
    async def _make_request(
        self,
        client: httpx.AsyncClient,
        endpoint: str,
        params: Optional[dict] = None,
        method: str = "GET"
    ) -> httpx.Response:
        """Execute request with retry logic and rate limiting"""
        if self._rate_limiter:
            async with self._rate_limiter:
                return await self._execute_request(client, endpoint, params, method)
        return await self._execute_request(client, endpoint, params, method)

    async def _execute_request(
        self,
        client: httpx.AsyncClient,
        endpoint: str,
        params: Optional[dict],
        method: str
    ) -> httpx.Response:
        """Execute the actual HTTP request with connection pooling"""
        async with self._semaphore:
            response = await client.request(
                method,
                endpoint,
                params=params
            )
            response.raise_for_status()
            return response

    async def get_paginated_data(
        self,
        endpoint: str,
        params: Optional[dict] = None,
        page_size: int = 250
    ) -> AsyncIterator[dict]:
        """Generator for paginated DHIS2 API responses with special handling for dataValueSets"""
        if params is None:
            params = {}

        # Special handling for dataValueSets endpoint
        if endpoint == 'dataValueSets':
            current_params = {
                **params
            }
            
            # Remove paging parameters since they don't work with dataValueSets
            current_params.pop('page', None)
            current_params.pop('pageSize', None)
            del current_params['lastUpdatedDuration']

            async with self.client_session() as client:
                while True:
                    if 'startDate' in current_params:
                        start_date = datetime.fromisoformat(current_params['startDate'])
                        end_date =  start_date + relativedelta(months=2)
                        current_params["endDate"] = end_date
                        duration = get_duration_from_iso(end_date)
                    response = await self._make_request(
                        client,
                        endpoint,
                        params=current_params
                    )
                    data = response.json()
                    data_values = data.get('dataValues')

                    if not data_values and duration >= 0:
                        break
                        
                    yield data
                    
                    # For subsequent requests, use lastUpdatedDuration instead of startDate

                    current_params['startDate'] = end_date
                    
                    
        # Standard pagination for other endpoints
        else:
            current_params = {
                **params,
                'pageSize': page_size,
                'page': 1
            }

            async with self.client_session() as client:
                while True:
                    response = await self._make_request(
                        client,
                        endpoint,
                        params=current_params
                    )
                    data = response.json()
                    
                    if not data.get('pager', {}).get('nextPage'):
                        yield data
                        break
                        
                    yield data
                    current_params['page'] += 1


    async def get_datasets(
        self,
        params: Optional[dict] = None        
    ):
        async with self.client_session() as client:
            response = await self._make_request(
                client,
                "/dataSets",
                params= params or {"fields": "id,name,code", "paging": "false"}
            )
            return response.json().get("dataSets")
        
    async def get_user_info(
        self,
        params: Optional[dict] = None        
    ):
        async with self.client_session() as client:
            response = await self._make_request(
                client,
                "/me",
                params= params or {"fields": "id,username,displayName,organisationUnits,dataSets,programs", "paging": "false"}
            )
            return response.json()
        
    async def get_root_organisation_units(
        self,
        params: Optional[dict] = None        
    ):
        async with self.client_session() as client:
            response = await self._make_request(
                client,
                "/organisationUnits",
                params= params or {"fields": "id,name,code", "paging": "false", 'filter': 'level:eq:1'}
            )
            return response.json().get("organisationUnits")

    async def get_data(
        self,
        resource: str,
        params: Optional[dict] = None        
    ):
        async with self.client_session() as client:
            response = await self._make_request(
                client,
                f"/{resource}",
                params= params or {"fields": "id,name,code,shortName", "paging": "false"}
            )
            return response.json().get(f"{resource}")