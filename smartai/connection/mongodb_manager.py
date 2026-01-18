from contextlib import asynccontextmanager
from pydantic import BaseModel, ConfigDict
from typing import AsyncGenerator, Optional, Dict, Any, Type, TypeVar

from beanie import init_beanie
from pymongo import AsyncMongoClient
from gridfs import AsyncGridFSBucket

from smartai.auth.userModel import User
from smartai.core.models.security_models import AuditLog, Device, OAuthState, RefreshToken, RevokedToken, RevokedUser
from smartai.core.utils.helpers import is_pydantic_object_id
from smartai.server.alkuistore.schemas import AlkuistoreModel
from smartai.server.email.schemas import EmailModel
from smartai.server.gateways.schemas import UssdModel
from smartai.server.metadata.schemas import MetadataModel
from smartai.server.uischemas.schemas import UiSchemasModel
from smartai.server.uploads.schemas import UploadModel
from smartai.utils.config import sync_init_config
from smartai.server.schemas.schemas import SchemasModel
from fastapi import UploadFile

T = TypeVar('T')
D = TypeVar('D')

class MongoDBManager(BaseModel):
    db_settings: Optional[str] = None
    db_name: str = "alkuiserver"
    db_port: int = 27017
    db_url: str = 'localhost'
    db_conn_type: str = 'mongodb'
    db_options: Optional[Dict[str,Any]] = None
    db_username: str = 'admin'
    db_password: str = ''
    db_auth_source: str = 'admin'
    db_client: Optional[AsyncMongoClient] = None
    database: Optional[str] = None
    model: Optional[Dict[str,Any]] = None

    model_config = ConfigDict(
        extra = 'allow',
        arbitrary_types_allowed=True
    )
    def __init__(self,**kwargs):
        super().__init__(**kwargs)
        self.get_config_mongodb()

    def get_config_mongodb(self):
        # Database Settings
        config = sync_init_config()
        self.db_settings = config.get('database')
        self.db_name = self.db_settings.get('db') or "alkuiserver"
        self.db_port = self.db_settings.get('port') or 27017
        self.db_url = self.db_settings.get('url') or 'localhost'
        self.db_conn_type = self.db_settings.get('connectionType') or 'mongodb'
        self.db_options = self.db_settings.get('options') or {}
        self.db_username = self.db_settings.get('user') or 'admin'
        self.db_password = self.db_settings.get('password') or ''
        self.db_auth_source = self.db_settings.get('authSource') or 'admin'

    @asynccontextmanager
    async def connect(self) -> AsyncGenerator[AsyncMongoClient, None]:
        """Async context manager for connection lifecycle."""
        self.db_client = AsyncMongoClient(
            host = self.db_url,
            port = int(self.db_port),
            username = self.db_username,
            password = self.db_password,
            authSource = self.db_auth_source,
            **self.db_options
        )
        try:
            self.database = self.db_client[self.db_name]
            await init_beanie(database=self.database, document_models=[SchemasModel, UiSchemasModel, MetadataModel, AlkuistoreModel, UploadModel,EmailModel, UssdModel,Device, RefreshToken, AuditLog, OAuthState, RevokedUser, RevokedToken])
            #self.model['fs'] = AsyncGridFSBucket(self.database)
            ping_response = await self.database.command("ping")
            if int(ping_response["ok"]) != 1:
                raise Exception("Problem connecting to database cluster.")
            else:
                print("Connected to database cluster.")
            yield self.db_client
        finally:
            #await self.db_client.close()
            pass

    async def get_gridfs_client(self) -> AsyncGenerator[AsyncGridFSBucket, None]:
        yield AsyncGridFSBucket(self.database)


    async def upload_file(
        self,
        file: UploadFile | None = None,
        description: str = None,
    ) -> UploadModel | None:
        """Uploads a file to GridFS and saves the file metadata to the database.

        Args:
            file (UploadFile): The file to upload.
            request (Request, optional): The request object. Defaults to None.
            description (str, optional): A description of the file. Defaults to None.

        Returns:
            UploadModel: A dictionary containing the message, file_id, and filename.
        """
        try:
            #file_system = db_client.get("fs")
            file_system = await self.get_gridfs_client()
            file_id = await file_system.upload_from_stream(
                filename=file.filename, 
                source = file.file,
                metadata={"contentType": file.content_type}
            )
            file_metadata = UploadModel(
                filename=file.filename,
                content_type=file.content_type,
                description=description,
                upload_id= file_id
            )
            await file_metadata.insert()
            return file_metadata
        except Exception as e:
            print(f"Failed to save file: {e}")
            return None
    async def update_document(self, dataModel: Type[D], document: Type[T], user: User):
                try:
                    if is_pydantic_object_id(id) and is_pydantic_object_id(document.id):
                        old_document = await dataModel.get(document.id)
                        if old_document is None:
                            document.created_by = user.id
                        document.updated_by = user.id
                        data = dataModel(**document.model_dump())
                        await data.save()
                        return data
                    else:
                        document = dataModel.set({self.model.id: id})
                        old_document = await dataModel.get(document.id)
                        if old_document is None:
                            document.created_by = user.id
                        document.updated_by = user.id
                        data = dataModel(**document.model_dump())
                        await data.save()
                        return data
                except Exception as e:
                    print(f"Error: {e}")
                    return document            