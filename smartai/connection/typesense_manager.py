from contextlib import asynccontextmanager, contextmanager
from typing import Any, Dict, Iterable, List, Optional, Union
from typesense import Client
from pydantic import BaseModel, ConfigDict


class TypesenseManager(BaseModel):
    client: Optional[Client] = None
    host: Optional[str] = 'localhost'
    port: Optional[int] = 8108    
    api_key: Optional[str] = None
    connection_timeout_seconds: Optional[int] = 2
    protocol: Optional[str] = 'http'

    model_config = ConfigDict(
        extra = 'allow'
    )
    def __init__(self, **kwargs):
        super().__init__(**kwargs)

    @contextmanager
    def connect(self):
        with Client({
            'nodes': [{
                'host': self.host, # For Typesense Cloud use xxx.a1.typesense.net
                'port': self.port,      # For Typesense Cloud use 443
                'protocol': self.protocol   # For Typesense Cloud use https
            }],
            'api_key': self.api_key,
            'connection_timeout_seconds': self.connection_timeout_seconds
        }) as ts_client:
            self.client = ts_client

            yield self.ts_client
    
    def create_collection(self, name: str = 'default_analytics', fields: List[Dict[str,Any]] = [{"name": ".*", "type": "auto" }]):
        self.client.collections.create({
            'name': name,
            'fields': fields
        })

    def search_collection(self, name: str='default_analytics', query: Union[str,Dict[str,Any]] = None):
        return self.client.collections[name].documents.search(query)

    def get_collection(self, name: str='default_analytics'):
        return self.client.collections[name]

    def upsert_documents(self, name: str='default_analytics', document:Dict[str,Any]=None):
        return self.client.collections[name].documents.upsert(document)

    def delete_documents(self, name: str='default_analytics', query: Union[str,Dict[str,Any]] = None):
        return self.client.collections[name].documents.delete(query)


    def import_documents(self, name: str='default_analytics', documents: Iterable[Dict[str,Any]]=[]):
        return self.client.collections[name].documents.import_(documents,{ 'action': 'emplace'})
