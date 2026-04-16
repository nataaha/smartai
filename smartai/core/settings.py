from __future__ import annotations

from pathlib import Path
from typing import Any, Dict

import boto3
from pydantic import BaseModel
from pyiceberg.catalog.rest import RestCatalog
from pydantic_settings import BaseSettings, SettingsConfigDict
from smartai.utils.config import sync_init_config

class AWSSettings(BaseModel):
    access_key_id: str = ""
    secret_access_key: str = ""
    region: str = "us-east-1"
    s3_bucket_name: str = ""
    s3_image_prefix: str = "images"


class IcebergSettings(BaseModel):
    catalog_uri: str = "http://localhost:8090/iceberg"
    warehouse: str = "s3://smartai_lakehouse/warehouse"
    namespace: str = "bronze"
    table: str = "observations"
    gravitino_metalake: str = ""

class Settings(BaseSettings):
    model_config = SettingsConfigDict(extra="allow")
    aws: AWSSettings | None  = None
    iceberg: IcebergSettings | None = None

    @classmethod
    def from_yaml(cls):
        data = sync_init_config()
        return cls(**data)

class AppState:
    catalog: RestCatalog
    table_identifier: tuple[str, ...]
    s3: boto3.client
    s3_settings: Dict[str, Any]