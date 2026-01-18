from smartai.utils.config import sync_init_config
from valkey.asyncio import Valkey
from contextlib import asynccontextmanager
from typing import Any, AsyncGenerator, Dict, List, Optional, Tuple, Union
import json
from pydantic import BaseModel, ConfigDict

class ValkeyManager(BaseModel):
    """Async Valkey connection manager with USSD-specific operations."""
    username: Optional[str] = None
    password: Optional[str] = None
    url: str = "valkey://localhost:6379"
    host: str = "localhost"
    port: str | int = 6379
    client: Optional[Valkey] = None
    cache_type: str = 'amqp'

    model_config = ConfigDict(
        extra = 'allow',
        arbitrary_types_allowed=True
    )

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        
    def get_init_cache(self) -> Optional[Tuple[str, Dict[str, Any]]]:
        """
        Return a tuple of (url, conf) of the cache configuration, or None if no cache configuration is found.
        
        The conf is a dictionary containing the keys:
        - host: str, the host of the cache server
        - port: int, the port of the cache server
        - username: Optional[str], the username to use for authentication
        - password: Optional[str], the password to use for authentication
        - type: str, the type of cache server (e.g. 'redis' or 'memcached')
        - vhost: Optional[str], the virtual host to use for the cache server (if applicable)
        """
        config = sync_init_config()
        cache_conf = config.get('cache')
        if cache_conf is None:
            print(f"Cache configuration not found")
        self.host = cache_conf.get('host', 'localhost')
        self.port = cache_conf.get('port', 6379)
        self.username = cache_conf.get('username') or cache_conf.get('user')
        self.password = cache_conf.get('password')
        self.cache_type = cache_conf.get('type')
        self.url = self.get_cache_url(
            host=self.host, port=self.port, user=self.username, password=self.password,
            type=self.cache_type, vhost=cache_conf.get('vhost')
        )
        return (self.url, {
            'host': self.host,
            'port': self.port,
            'username': self.username,
            'password': self.password,
            'type': self.cache_type,
            'vhost': cache_conf.get('vhost')
        })

    def get_cache_url(
        self,
        host: str = 'localhost', 
        port: int = 6379, 
        type: str = 'amqp', 
        user: Optional[str] = None, 
        password: Optional[str] = None, 
        **kwargs: Any
    ) -> str:
        """
        Return a connection string for the given cache configuration.

        :param host: str, the host of the cache server
        :param port: int, the port of the cache server
        :param type: str, the type of cache ('amqp' or 'redis')
        :param user: Optional[str], the username to use for the connection
        :param password: Optional[str], the password to use for the connection
        :param **kwargs: any additional keyword arguments to pass to the connection string
        :return: str, the connection string

        Example:
            >>> get_cache_url(host='localhost', port=6379, type='redis')
            'redis://localhost:6379/0'
            >>> get_cache_url(host='localhost', port=5672, type='amqp', user='guest', password='guest')
            'amqp://guest:guest@localhost:5672//'
        """
        if type == 'redis' or type == 'valkey':
            if user and password:
                return f"redis://{user}:{password}@{host}:{port}/0"
            return f"redis://{host}:{port}/0"
        else:
            if user and password:
                if vhost := kwargs.get('vhost'):
                    return f'amqp://{user}:{password}@{host}:{ port or 5672}/{vhost}'
                return f'amqp://{user}:{password}@{host}:{ port or 5672}//'
            else:
                return f'amqp://{host}:{ port or 5672}//'


    @asynccontextmanager
    async def connect(self) -> AsyncGenerator[Valkey, None]:
        """Async context manager for connection lifecycle."""
        self.client = Valkey.from_url(
            self.url,
            decode_responses=True,
            max_connections=20,
            socket_keepalive=True,
            protocol=3
        )
        try:
            yield self.client
        finally:
            await self.client.aclose()
    
    async def set_cache_results(self,
            session_id: str, 
            search_results: Optional[Union[Dict[str,Any], List[Any] ,str]] = None, 
            key: Optional[str] = None,
            cache_type: Optional[str] =None
        ):
        """
        Executes a search in Typesense and caches the results in Valkey
        under a key based on the session_id.

        Args:
            session_id (str): The unique identifier for the user's session.
            search_parameters (dict): The search query parameters for Typesense.

        Returns:
            dict: The search results from Typesense.
        """
        async with self.connect() as client:
            cache_results_type = cache_type or "search_results"
            valkey_key = f"session:{session_id}:{cache_results_type}"
            if isinstance(search_results, (list,dict,str)):
                await client.set(
                    valkey_key,
                    json.dumps(search_results)
                )
            await client.expire(name = valkey_key, time= 300)
            
            return None
        
    async def get_cached_results(self, session_id: str , cache_type: Optional[str] = None):
        """
        Retrieves cached search results for a session. If not found,
        executes a new search and caches the results.

        Args:
            session_id (str): The unique identifier for the user's session.
            search_parameters (dict): The search query parameters for Typesense.

        Returns:
            dict: The search results (either from cache or a new search).
        """
        async with self.connect() as client:
            cache_results_type = "search_results"
            if cache_type:
                cache_results_type = cache_type
            valkey_key = f"session:{session_id}:{cache_results_type}"
        
            cached_results = await client.get(valkey_key)
            
            if cached_results:
                return json.loads(cached_results)
            else:
                return None
            
    async def get_cached_results_by_key(self, session_id: str , key: str,  cache_type: Optional[str] = None):
        """
        Retrieves cached search results for a session. If not found,
        executes a new search and caches the results.

        Args:
            session_id (str): The unique identifier for the user's session.
            search_parameters (dict): The search query parameters for Typesense.

        Returns:
            dict: The search results (either from cache or a new search).
        """
        async with self.connect() as client:
            cache_results_type = "search_results"
            if cache_type:
                cache_results_type = cache_type
            valkey_key = f"session:{session_id}:{cache_results_type}"
        
            cached_results = await client.hget(name=valkey_key, key=key)
            
            if cached_results:
                return cached_results
            else:
                return None
            
    async def delete_cached_results(self,
        session_id: str,
        cache_type: Optional[str] = None
    ):
        """
        Deletes cached results from Valkey for a specific session and cache type.

        Args:
            session_id (str): The unique identifier for the user's session.
            cache_type (str, optional): The type of cache to delete. 
                                    Defaults to "search_results".

        Returns:
            int: Number of keys deleted (0 or 1).
        """
        async with self.connect() as client:
            cache_results_type = cache_type or "search_results"
            valkey_key = f"session:{session_id}:{cache_results_type}"
            
            return await client.delete(valkey_key)  
               
    async def delete_all_session_data(self, session_id: str):
        """
        Deletes ALL cached data for a session (all cache types).
        
        Args:
            session_id (str): The session identifier
            
        Returns:
            int: Number of keys deleted
        """
        async with self.connect() as client:
            pattern = f"session:{session_id}:*"
            keys = await client.keys(pattern)
            
            if keys:
                return await client.delete(*keys)
            return 0

    async def exists_cached_results(self, session_id: str, cache_type: Optional[str] = None):
        """
        Check if cached results exist for a session.
        
        Args:
            session_id (str): The session identifier
            cache_type (str, optional): Cache type to check
            
        Returns:
            bool: True if key exists, False otherwise
        """
        async with self.connect() as client:
            cache_results_type = cache_type or "search_results"
            valkey_key = f"session:{session_id}:{cache_results_type}"
            
            return await client.exists(valkey_key) > 0
"""
async def get_cache_data():
    manager = ValkeyManager()
    async with manager.connect():
        await manager.log_ussd_transaction(...)
        data = await manager.get_ussd_transaction(...)
"""