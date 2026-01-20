from contextlib import asynccontextmanager
import logging
from clickhouse_connect import get_async_client as Client
from clickhouse_connect.driver.exceptions import ClickHouseError
from dotenv import load_dotenv
import os
from typing import Any, Dict, List, Optional, Union
from pydantic import BaseModel, ConfigDict

from smartai.utils.config import sync_init_config

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

load_dotenv()


class ClickhouseManager(BaseModel):
    database: Optional[str] = os.getenv("CLICKHOUSE_DATABASE") or 'default'
    host: Optional[str] = os.getenv("CLICKHOUSE_HOST") or 'localhost'
    user: Optional[str] = os.getenv("CLICKHOUSE_USERNAME") or 'default'
    password: Optional[str] = os.getenv("CLICKHOUSE_PASSWORD") or ''
    port: Optional[int] = int(os.getenv("CLICKHOUSE_PORT",8123)) or 8123
    client: Optional[Client] = None 
    table_definitions: Optional[Any] = {} 
    _initialized: Optional[bool] = False

    model_config = ConfigDict(
        extra = 'allow',
        arbitrary_types_allowed=True
    )
    def __init__(self,**kwargs):
        super().__init__(**kwargs)
        self.dw_config = self._load_config()


    def _load_config(self) -> dict:
        """Load Data Lake configuration from YAML file."""
        try:
            config = sync_init_config()
            if config.get('dw') is None:
                print(f"Data lake profile not found in config file")
            else:
                if config['dw'].get('port'):
                    self.port = config['dw']['port'] or 8123
                if config['dw'].get('user'):
                    self.user = config['dw']['user'] or 'default'
                if config['dw'].get('password'):
                    self.password = config['dw']['password']
                if config['dw'].get('database'):
                    self.database = config['dw']['database']
                if config['dw'].get('host'):
                    self.host = config['dw']['host'] or 'localhost'
            return config['dw']
        except KeyError:
            print(f"Data lake profile not found in config file")
            return None
    async def initialize(self):
        """Async initialization method to be called after construction"""
        self._client = await Client(
            host=self.host,
            user=self.user,
            password=self.password,
            port=self.port
        )
        db_exists = await self._check_database_exists(client=self._client, db_name=self.database)
        if not db_exists:
            await self._create_database(client=self._client, db_name=self.database)
            self._initialized = False
        await self._client.close()
        self._client = await Client(
            host=self.host,
            user=self.user,
            password=self.password,
            port=self.port,
            database=self.database
        )
        return self
    async def _check_database_exists(self, client, db_name: str) -> bool:
        """Check if a database exists."""
        result = await client.query(f"EXISTS DATABASE {db_name}")
        return result.result_rows[0][0] == 1  # Returns 1 if exists, 0 otherwise

    async def _create_database(self, client, db_name: str):
        """Create a database if it doesn't exist."""
        await client.command(f"CREATE DATABASE IF NOT EXISTS {db_name}")
        await client.command("SET allow_experimental_object_type = 1")
        await client.command("SET allow_suspicious_types_in_group_by = 1")
        await client.command("SET allow_suspicious_types_in_order_by = 1")
        await client.command(f"USE {db_name}")
        

    @classmethod
    async def create(cls, **kwargs):
        """Factory method for async construction"""
        instance = cls(**kwargs)
        await instance.initialize()
        return instance

    @asynccontextmanager
    async def get_connection(self):
        """Async context manager for database connections"""
        if not self._initialized:
            await self.initialize()
            self._initialized = True
            
        try:
            yield self._client
        except Exception as e:
            await self._client.close()
            self._client = None
            raise e
    async def query(self, query,**kwargs):
        async with self.get_connection() as conn:
            return await conn.query(query,**kwargs)
    async def command(self, command):
        async with self.get_connection() as conn:
            return await conn.command(command)
    async def insert(
        self,
        table: str,
        data: Union[List[Dict[str, Any]], List[List[Any]], Dict[str, List[Any]]],
        column_names: List[str] = None,
        settings: Dict[str, Any] = None
    ):
        """
        Insert data into ClickHouse table
        
        Args:
            table: Table name (including database if needed)
            data: Data to insert in one of these formats:
                - List of dictionaries (each dict represents a row)
                - List of lists (each inner list represents a row)
                - Dictionary of columns {column_name: [values]}
            column_names: List of column names (required if data is List[List])
            settings: Additional ClickHouse settings for the insert
        """
        async with self.get_connection() as client:
            if isinstance(data, dict):
                # Convert {column: [values]} format to column_names + row data
                column_names = list(data.keys())
                data = list(zip(*data.values()))
            
            await client.insert(
                table=table,
                data=data,
                column_names=column_names,
                settings=settings
            )

    async def batch_insert(
        self,
        table: str,
        batch_data: List[Union[Dict[str, Any], List[Any]]],
        column_names: List[str] = None,
        batch_size: int = 1000,
        settings: Dict[str, Any] = None
    ):
        """
        Insert large datasets in batches
        
        Args:
            table: Table name
            batch_data: List of rows (either dicts or lists)
            column_names: List of column names (required if data is List[List])
            batch_size: Number of rows per batch
            settings: ClickHouse settings for insert
        """
        for i in range(0, len(batch_data), batch_size):
            batch = batch_data[i:i + batch_size]
            await self.insert(table, batch, column_names, settings)
            
    async def _initialize_tables(self, client):
        """Create all tables defined in `table_definitions`."""
        for table_name, create_sql in self.table_definitions.items():
            try:
                client.command(create_sql)
            except ClickHouseError as e:
                raise RuntimeError(f"Failed to create table {table_name}: {e}") from e