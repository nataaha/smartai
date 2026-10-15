import os
from typing import Optional, Tuple, Dict, Any

from beanie import init_beanie
from fastapi import FastAPI
from pymongo import AsyncMongoClient
from gridfs import AsyncGridFSBucket

from smartai.core.models.security_models import AuditLog, Device, OAuthState, RefreshToken, RevokedToken, RevokedUser
from smartai.database.vector import MilvusVectorHandler
from smartai.server.alkuistore.schemas import AlkuistoreModel
from smartai.server.email.schemas import EmailModel
from smartai.server.gateways.schemas import UssdModel
from smartai.server.metadata.schemas import MetadataModel
from smartai.server.uischemas.schemas import UiSchemasModel
from smartai.server.uploads.schemas import UploadModel
from smartai.core.settings import get_base_settings
from smartai.server.schemas.schemas import SchemasModel

os.environ['TF_CPP_MIN_LOG_LEVEL'] = '3'

MILVUS_HOST = os.environ.get('MILVUS_HOST','localhost')
MILVUS_PORT = os.environ.get('MILVUS_PORT','19530')
MILVUS_USER = os.environ.get('MILVUS_USER','user')
MILVUS_PASSWORD = os.environ.get('MILVUS_PASSWORD','')
MILVUS_STORE = os.environ.get('MILVUS_STORE','vectorStore')
MILVUS_API_KEY = os.environ.get('MILVUS_API_KEY',None)

async def init_vector_db():
    vector_conf = get_base_settings().vector
    if vector_conf is None:
        return None
    dimension = vector_conf.dimension
    drop_collection = vector_conf.drop_collection
    vector_store = vector_conf.store or MILVUS_STORE
    
    """vector_db_client = VectorStoreDB(
        uri = vector_conf.get('uri') or MILVUS_HOST,
        token = vector_conf.get('token') or MILVUS_API_KEY,
        db_name= vector_conf.get('database') or "default",
        host= vector_conf.get('host') or MILVUS_HOST, 
        port= vector_conf.get('port') or MILVUS_PORT,
        user= vector_conf.get('user') or MILVUS_USER,
        password= vector_conf.get('password') or MILVUS_PASSWORD
        
    )""" 

    # Initialize the Milvus handler
    milvus_handler = MilvusVectorHandler(
        uri=vector_conf.uri or MILVUS_HOST,
        token=vector_conf.token or MILVUS_API_KEY,
        collection_name=vector_conf.database or "default",
        host=vector_conf.host or MILVUS_HOST,
        port=vector_conf.port or MILVUS_PORT,
        user=vector_conf.user or MILVUS_USER,
        password=vector_conf.password or MILVUS_PASSWORD
    )
    return {
        #'client': vector_db_client,
        'dimension': dimension,
        'store': vector_store,
        'drop_collection': drop_collection,
        'client': milvus_handler
        #'milvus_handler': milvus_handler
    }
async def get_config_mongodb():
    # Database Settings
    db_settings = get_base_settings().database
    if db_settings is None:
        raise RuntimeError("MongoDB is not configured (no `database:` section)")
    db_name = db_settings.db_name
    db_options = db_settings.options or {}
    db_username = db_settings.user or 'admin'
    db_password = db_settings.password or ''
    db_auth_source = db_settings.auth_source or 'admin'
    db_client = AsyncMongoClient(
        host = db_settings.url,
        port = db_settings.port,
        username = db_username,
        password = db_password,
        authSource = db_auth_source,
        **db_options
    )
    database = db_client[db_name]
    await init_beanie(database=database, document_models=[SchemasModel, UiSchemasModel, MetadataModel, AlkuistoreModel, UploadModel,EmailModel, UssdModel,Device, RefreshToken, AuditLog, OAuthState, RevokedUser, RevokedToken])
    return db_client, database

async def init_mongodb(app: FastAPI):
    model = {}
    mongodb_client, default_db = await get_config_mongodb()
    model['db'] = mongodb_client 
    model['fs'] = AsyncGridFSBucket(default_db)
    ping_response = await default_db.command("ping")
    if int(ping_response["ok"]) != 1:
        raise Exception("Problem connecting to database cluster.")
    else:
        print("Connected to database cluster.")
    return model
    
async def create_vector_db(vector_client=None):
    if vector_client is None:
        return None
    return vector_client.get('client').create_vector_db(vector_client.get('store')) 

def sync_init_opensearch():
    opensearch_conf = get_base_settings().opensearch
    if opensearch_conf is None:
        return None
    return opensearch_conf.model_dump()


def get_init_cache() -> Optional[Tuple[str, Dict[str, Any]]]:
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
    cache_conf = get_base_settings().cache
    cache_url: str = get_cache_url(
        host=cache_conf.host, port=cache_conf.port, user=cache_conf.username,
        password=cache_conf.password, type=cache_conf.type, vhost=cache_conf.vhost
    )
    return (cache_url, cache_conf.model_dump())

def get_cache_url(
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
