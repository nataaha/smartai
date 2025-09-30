from typing import Any, AsyncGenerator, Dict, Optional
from core.config import get_config
from sqlmodel import SQLModel
from pydantic import BaseModel, ConfigDict
from contextlib import asynccontextmanager
from sqlmodel.ext.asyncio.session import AsyncSession
from sqlalchemy.ext.asyncio import create_async_engine, AsyncEngine
from sqlalchemy.orm import sessionmaker

class SQLModelSession(AsyncSession):
    def __init__(self,**kwargs):
        super().__init__(**kwargs)

class PostgreSQLManager(BaseModel):
    """Class to manage PostgreSQL connections using SQLModel"""
    host: Optional[str] = 'localhost'
    port: Optional[int] = 5432 
    username: Optional[str] = None
    password: Optional[str] = None
    engine: Optional[AsyncEngine] = None
    ts_config: Optional[Dict[str, Any]] = None
    database_url: Optional[str] = None
    db_name: Optional[str] = None
    
    model_config = ConfigDict(
        extra = 'allow',
        arbitrary_types_allowed=True
    )
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.pg_config = self._load_config()
        self.database_url = f"postgresql+asyncpg://{self.username}:{self.password}@{self.host}:{self.port}/{self.db_name}"
        self.connect()

    def _load_config(self) -> dict:
        """Load Database configuration from YAML file."""
        try:
            config = get_config()
            if config.get('database') is None :
                print(f"Database not found in config file")
            else:
                if config['database'].get('port'):
                    self.port = config['database']['port'] or 5432
                if config['database'].get('username'):
                    self.username = config['database']['username'] or 'username'

                if config['database'].get('password'):
                    self.password = config['database']['password'] or ''
                if config['database'].get('host'):
                    self.host = config['database']['host'] or 'localhost'
                if config['database'].get('db_name'):
                    self.db_name= config['database']['db_name'] or ''
            return config['database']
        except KeyError:
            print(f"Database profile not found in config file")
            return None
        
    def connect(self):
        """Create database engine and initialize tables"""
        self.engine = create_async_engine(self.database_url)

    async def init_db(self):
        async with self.engine.begin() as conn:
            await conn.run_sync(SQLModel.metadata.create_all)
    
    async def disconnect(self):
        """Close all database connections"""
        if self.engine:
            await self.engine.dispose()
    
    @asynccontextmanager
    async def get_session(self) -> AsyncGenerator[AsyncSession, None]:
        """Get an async database session"""
        #if not self.engine:
        #    raise RuntimeError("Database engine not initialized")
        async_session = sessionmaker(self.engine, class_=AsyncSession, expire_on_commit=False)
        async with async_session() as session:
            try:
                yield session
                await session.commit()
            except Exception as e:
                await session.rollback()
                raise RuntimeError(f"Error {e}")
            finally:
                await self.disconnect()
    async def exec(self, *kwarg):
        async with self.get_session() as session:
            return await session.exec(*kwarg)
        
    async def delete(self, *kwarg):
        async with self.get_session() as session:
            data = await session.delete(*kwarg)

    async def add(self, *kwarg):
        async with self.get_session() as session:
            data = session.add(*kwarg)
            #return await session.refresh(*kwarg)
            