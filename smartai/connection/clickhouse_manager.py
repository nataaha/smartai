from contextlib import asynccontextmanager
import logging
import os
from typing import Any, Dict, List, Optional, Union

from clickhouse_connect import get_async_client
from clickhouse_connect.driver.asyncclient import AsyncClient
from clickhouse_connect.driver.exceptions import ClickHouseError
from dotenv import load_dotenv
from pydantic import BaseModel, ConfigDict, PrivateAttr

from smartai.core.settings import get_base_settings

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

load_dotenv()


class ClickhouseManager(BaseModel):
    database: Optional[str] = os.getenv("CLICKHOUSE_DATABASE") or "default"
    host: Optional[str] = os.getenv("CLICKHOUSE_HOST") or "localhost"
    user: Optional[str] = os.getenv("CLICKHOUSE_USERNAME") or "default"
    password: Optional[str] = os.getenv("CLICKHOUSE_PASSWORD") or ""
    port: Optional[int] = int(os.getenv("CLICKHOUSE_PORT", 8123)) or 8123
    table_definitions: Dict[str, str] = {}

    # Private attrs are not part of the model schema / validation.
    _client: Optional[AsyncClient] = PrivateAttr(default=None)
    _initialized: bool = PrivateAttr(default=False)
    _dw_config: Optional[dict] = PrivateAttr(default=None)

    model_config = ConfigDict(
        extra="allow",
        arbitrary_types_allowed=True,
    )

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._dw_config = self._load_config()

    def _load_config(self) -> Optional[dict]:
        """Apply the `dw:` section; keys it leaves out keep the env/constructor values."""
        try:
            dw = get_base_settings().dw
        except Exception as e:
            logger.warning("Failed to load config: %s", e)
            return None

        if dw is None:
            logger.info("Data warehouse profile not found in config file")
            return None

        given = dw.model_fields_set
        if "port" in given:
            self.port = dw.port
        if "username" in given and dw.username:
            self.user = dw.username
        if "password" in given:
            self.password = dw.password
        if "database" in given and dw.database:
            self.database = dw.database
        if "host" in given and dw.host:
            self.host = dw.host
        return dw.model_dump(include=given)

    async def initialize(self):
        """Async initialization. Idempotent."""
        if self._initialized and self._client is not None:
            return self

        # Connect without a database first so we can create it if needed.
        bootstrap = await get_async_client(
            host=self.host,
            username=self.user,
            password=self.password,
            port=self.port,
        )
        try:
            if not await self._check_database_exists(bootstrap, self.database):
                await self._create_database(bootstrap, self.database)
        finally:
            await bootstrap.close()

        # Reconnect bound to the target database.
        self._client = await get_async_client(
            host=self.host,
            username=self.user,
            password=self.password,
            port=self.port,
            database=self.database,
            settings={
                "allow_experimental_dynamic_type": 1,
                "allow_experimental_object_type": 1,
                "allow_suspicious_types_in_group_by": 1,
                "allow_suspicious_types_in_order_by": 1,
            },
        )

        if self.table_definitions:
            await self._initialize_tables(self._client)

        self._initialized = True
        return self

    async def _check_database_exists(self, client: AsyncClient, db_name: str) -> bool:
        result = await client.query(
            "EXISTS DATABASE {db:Identifier}", parameters={"db": db_name}
        )
        return bool(result.result_rows) and result.result_rows[0][0] == 1

    async def _create_database(self, client: AsyncClient, db_name: str):
        await client.command(f"CREATE DATABASE IF NOT EXISTS `{db_name}`")
        await client.command("SET allow_experimental_object_type = 1")
        await client.command("SET allow_suspicious_types_in_group_by = 1")
        await client.command("SET allow_suspicious_types_in_order_by = 1")

    @classmethod
    async def create(cls, **kwargs):
        """Factory method for async construction."""
        instance = cls(**kwargs)
        await instance.initialize()
        return instance

    async def close(self):
        if self._client is not None:
            await self._client.close()
            self._client = None
            self._initialized = False

    @asynccontextmanager
    async def get_connection(self):
        """Yield the shared async client, initializing on first use.

        Does NOT close the client on error — the client is long-lived and
        shared. It is only dropped/recreated if it's genuinely broken.
        """
        if not self._initialized or self._client is None:
            await self.initialize()
        yield self._client

    async def query(self, query, **kwargs):
        async with self.get_connection() as conn:
            return await conn.query(query, **kwargs)

    async def command(self, command, **kwargs):
        async with self.get_connection() as conn:
            return await conn.command(command, **kwargs)

    async def insert(
        self,
        table: str,
        data: Union[List[Dict[str, Any]], List[List[Any]], Dict[str, List[Any]]],
        column_names: Optional[List[str]] = None,
        settings: Optional[Dict[str, Any]] = None,
    ):
        """Insert data into a ClickHouse table.

        data formats:
          - List[Dict]            -> one dict per row
          - List[List]            -> requires column_names
          - Dict[str, List]       -> {column: [values]}
        """
        async with self.get_connection() as client:
            if isinstance(data, dict):
                column_names = list(data.keys())
                data = [list(row) for row in zip(*data.values())]
            elif data and isinstance(data[0], dict):
                # clickhouse-connect needs explicit column ordering for dict rows.
                column_names = column_names or list(data[0].keys())
                data = [[row.get(col) for col in column_names] for row in data]

            await client.insert(
                table=table,
                data=data,
                column_names=column_names if column_names else "*",
                settings=settings,
            )

    async def batch_insert(
        self,
        table: str,
        batch_data: List[Union[Dict[str, Any], List[Any]]],
        column_names: Optional[List[str]] = None,
        batch_size: int = 1000,
        settings: Optional[Dict[str, Any]] = None,
    ):
        for i in range(0, len(batch_data), batch_size):
            batch = batch_data[i : i + batch_size]
            await self.insert(table, batch, column_names, settings)

    async def _initialize_tables(self, client: AsyncClient):
        """Create all tables defined in `table_definitions`."""
        for table_name, create_sql in self.table_definitions.items():
            try:
                await client.command(create_sql)
            except ClickHouseError as e:
                raise RuntimeError(f"Failed to create table {table_name}: {e}") from e