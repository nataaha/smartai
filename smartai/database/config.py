import os

from beanie import init_beanie
from fastapi import FastAPI
from motor.motor_asyncio import AsyncIOMotorClient, AsyncIOMotorGridFSBucket

from smartai.database.vector import MilvusVectorHandler, VectorStoreDB
from smartai.server.alkuistore.schemas import AlkuistoreModel
from smartai.server.email.schemas import EmailModel
from smartai.server.metadata.schemas import MetadataModel
from smartai.server.uischemas.schemas import UiSchemasModel
from smartai.server.uploads.schemas import UploadModel
from smartai.utils.config import init_config, sync_init_config
from smartai.server.schemas.schemas import SchemasModel

os.environ['TF_CPP_MIN_LOG_LEVEL'] = '3'

MILVUS_HOST = os.environ.get('MILVUS_HOST','localhost')
MILVUS_PORT = os.environ.get('MILVUS_PORT','19530')
MILVUS_USER = os.environ.get('MILVUS_USER','user')
MILVUS_PASSWORD = os.environ.get('MILVUS_PASSWORD','')
MILVUS_STORE = os.environ.get('MILVUS_STORE','vectorStore')
MILVUS_API_KEY = os.environ.get('MILVUS_API_KEY',None)

async def init_vector_db():
    config = await init_config()
    
    vector_conf = config.get('vector')
    if vector_conf is None:
        return None
    dimension =  vector_conf.get('dimension') or 4096
    drop_collection = vector_conf.get('drop_collection') or False
    vector_store = vector_conf.get('store') or MILVUS_STORE
    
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
        uri=vector_conf.get('uri') or MILVUS_HOST,
        token=vector_conf.get('token') or MILVUS_API_KEY,
        collection_name=vector_conf.get('database') or "default",
        host= vector_conf.get('host') or MILVUS_HOST, 
        port= vector_conf.get('port') or MILVUS_PORT,
        user= vector_conf.get('user') or MILVUS_USER,
        password= vector_conf.get('password') or MILVUS_PASSWORD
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
    config = await init_config()
    db_settings = config.get('database')
    db_name = db_settings.get('db') or "alkuiserver"
    db_port = db_settings.get('port') or 27017
    db_url = db_settings.get('url') or 'localhost'
    db_conn_type = db_settings.get('connectionType') or 'mongodb'
    db_options = db_settings.get('options') or {}
    db_username = db_settings.get('user') or 'admin'
    db_password = db_settings.get('password') or ''
    db_auth_source = db_settings.get('authSource') or 'admin'
    db_client = AsyncIOMotorClient(
        host = db_url,
        port = int(db_port),
        username = db_username,
        password = db_password,
        authSource = db_auth_source,
        **db_options
    )
    database = db_client[db_name]
    await init_beanie(database=database, document_models=[SchemasModel, UiSchemasModel, MetadataModel, AlkuistoreModel, UploadModel,EmailModel])
    return db_client, database

async def init_mongodb(app: FastAPI):
    model = {}
    mongodb_client, default_db = await get_config_mongodb()
    model['db'] = mongodb_client 
    model['fs'] = AsyncIOMotorGridFSBucket(default_db)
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
    config = sync_init_config()
    opensearch_conf = config.get('opensearch')
    if opensearch_conf is None:
        return None
    host = opensearch_conf.get('host') or 'localhost'
    port = opensearch_conf.get('port') or 9200
    username = opensearch_conf.get('username') or 'admin'
    password = opensearch_conf.get('password') or ''
    return {
        'host': host,
        'port': port,
        'username': username,
        "password": password
    }
def get_init_cache():
    config = sync_init_config()
    cache_conf = config.get('cache')
    if cache_conf is None:
        return None
    host = cache_conf.get('host') or 'localhost'
    port = cache_conf.get('port') or 6379
    username = cache_conf.get('username') or None
    password = cache_conf.get('password') or None
    return {
        'host': host,
        'port': port,
        'username': username,
        "password": password
    }