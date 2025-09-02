from valkey.asyncio import Valkey
from contextlib import asynccontextmanager
from typing import Any, AsyncGenerator, Dict, List, Optional, Union
import json
from datetime import datetime, timedelta

class ValkeyManager:
    """Async Valkey connection manager with USSD-specific operations."""
    
    def __init__(self, url: str = "valkey://localhost:6379"):
        self.url = url
        self.client: Optional[Valkey] = None
    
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