from contextlib import asynccontextmanager
from typing import Optional, List, Dict, Any
from pydantic import BaseModel, Field
from clickhouse_driver import Client as SyncClient
from clickhouse_driver.dbapi import Connection as SyncConnection
import logging

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

class ClickHouseConfig(BaseModel):
    """Pydantic model for ClickHouse configuration"""
    host: str = Field("localhost", description="ClickHouse server host")
    port: int = Field(9000, description="ClickHouse native protocol port")
    user: str = Field("default", description="ClickHouse user")
    password: str = Field("", description="ClickHouse password")
    database: str = Field("default", description="Default database")
    settings: Optional[Dict[str, Any]] = Field(
        None,
        description="Dictionary of settings for ClickHouse connection"
    )
    connect_timeout: int = Field(10, description="Connection timeout in seconds")


class ClickHouseManager:
    """Manager for ClickHouse connections"""
    
    def __init__(self, config: ClickHouseConfig):
        self.config = config
        self._connection_pool: List[SyncConnection] = []
        self._max_pool_size = 5

    @asynccontextmanager
    async def get_client(self):
        async with SyncClient(
            host=self.config.host,
            port=self.config.port,
            user=self.config.user,
            password=self.config.password,
            database=self.config.database,
            settings=self.config.settings,
            connect_timeout=self.config.connect_timeout
        ) as client:
            try:
                yield client
            finally:
                await client.close()


    def get_connection(self) -> SyncConnection:
        """Get a connection from the pool or create a new one"""
        if self._connection_pool:
            return self._connection_pool.pop()
        
        return self._create_connection()
    
    def release_connection(self, conn: SyncConnection):
        """Release a connection back to the pool"""
        if len(self._connection_pool) < self._max_pool_size:
            self._connection_pool.append(conn)
        else:
            conn.close()
    
    def _create_connection(self) -> SyncConnection:
        """Create a new ClickHouse connection"""
        client = SyncClient(
            host=self.config.host,
            port=self.config.port,
            user=self.config.user,
            password=self.config.password,
            database=self.config.database,
            settings=self.config.settings,
            connect_timeout=self.config.connect_timeout
        )
        return client.connection
    
    def execute_query(self, query: str, params: Optional[Dict] = None) -> List[Dict]:
        """Execute a query and return results as dictionaries"""
        conn = self.get_connection()
        try:
            with conn.cursor() as cursor:
                cursor.execute(query, params or {})
                columns = [col[0] for col in cursor.description]
                return [dict(zip(columns, row)) for row in cursor.fetchall()]
        finally:
            self.release_connection(conn)
    
    def execute_command(self, command: str, params: Optional[Dict] = None) -> None:
        """Execute a command that doesn't return results"""
        conn = self.get_connection()
        try:
            with conn.cursor() as cursor:
                cursor.execute(command, params or {})
        finally:
            self.release_connection(conn)
    
    def close_all_connections(self):
        """Close all connections in the pool"""
        for conn in self._connection_pool:
            try:
                conn.close()
            except Exception as e:
                logger.warning(f"Error closing ClickHouse connection: {e}")
        self._connection_pool.clear()
