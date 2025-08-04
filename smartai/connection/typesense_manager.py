from contextlib import asynccontextmanager, contextmanager
from typing import Any, AsyncGenerator, Dict, Iterable, List, Optional, Union
from typesense import Client
from pydantic import BaseModel, ConfigDict
from fastapi import HTTPException
from smartai.utils.config import sync_init_config

class TypesenseManager(BaseModel):
    client: Optional[Client] = None
    host: Optional[str] = 'localhost'
    port: Optional[int] = 8108    
    api_key: Optional[str] = None
    connection_timeout_seconds: Optional[int] = 2
    protocol: Optional[str] = 'http'
    ts_config: Optional[Dict[str, Any]] = None

    model_config = ConfigDict(
        extra = 'allow',
        arbitrary_types_allowed=True
    )
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.ts_config = self._load_config()
        

    def _load_config(self) -> dict:
        """Load Search configuration from YAML file."""
        try:
            config = sync_init_config()
            if config.get('search') is None:
                raise Exception("Search profile not found in config file")
            else:
                if config['search'].get('port'):
                    self.port = config['search']['port']
                if config['search'].get('api_key'):
                    self.api_key = config['search']['api_key']
                if config['search'].get('protocol'):
                    self.protocol = config['search']['protocol']
                if config['search'].get('connection_timeout_seconds'):
                    self.connection_timeout_seconds = config['search']['connection_timeout_seconds']
                if config['search'].get('host'):
                    self.host = config['search']['host']
            return config['search']
        except KeyError:
            raise Exception(f"Search profile not found in config file")

    @asynccontextmanager
    async def connect(self) -> AsyncGenerator[Client,None]:
        async with Client({
            'nodes': [{
                'host': self.host, # For Typesense Cloud use xxx.a1.typesense.net
                'port': self.port,      # For Typesense Cloud use 443
                'protocol': self.protocol   # For Typesense Cloud use https
            }],
            'api_key': self.api_key,
            'connection_timeout_seconds': self.connection_timeout_seconds
        }) as ts_client:
            try:
                self.client = ts_client
                ts_client.collections.retrieve()
                yield ts_client
            except Exception as e:
                raise HTTPException(
                    status_code=500,
                    detail=f"Typesense connection error: {str(e)}"
                )
            finally:
                pass
    
    async def create_collection(self, name: str = 'default_analytics', fields: List[Dict[str,Any]] = [{"name": ".*", "type": "auto" }]):

        """
        Asynchronously creates a collection with the specified name and fields in the Typesense server.

        :param name: The name of the collection to create. Defaults to 'default_analytics'.
        :param fields: A list of field definitions for the collection. Each field is specified as a dictionary.
                       Defaults to a single field with automatic type inference.
        """
        async with self.connect() as client:
            client.collections.create({
                'name': name,
                'fields': fields
            })

    async def search_collection(self, name: str='default_analytics', query: Union[str,Dict[str,Any]] = None):
        async with self.connect() as client:
            results = client.collections[name].documents.search(query)
            print(f"Results:",results)
            return results

    def get_collection(self, name: str='default_analytics'):
        return self.client.collections[name]

    def upsert_documents(self, name: str='default_analytics', document:Dict[str,Any]=None):
        return self.client.collections[name].documents.upsert(document)

    def delete_documents(self, name: str='default_analytics', query: Union[str,Dict[str,Any]] = None):
        return self.client.collections[name].documents.delete(query)


    def import_documents(self, name: str='default_analytics', documents: Iterable[Dict[str,Any]]=[]):
        return self.client.collections[name].documents.import_(documents,{ 'action': 'emplace'})
