import asyncio
from contextlib import asynccontextmanager
import json
from datetime import datetime
import logging
from typing import Any, AsyncGenerator, List, Dict, Optional, Union

from smartai.connection.clickhouse_manager import ClickhouseManager
from smartai.connection.dhis2_httpx_manager import DHIS2ClientManager
from smartai.core.utils.helpers import get_duration_from_iso

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

class DHIS2ClickHouseSyncManager:
    """
    # Usage
    async def main():
        sync = await DHIS2ClickHouseSyncManager.create()  # Using factory method
        try:
            await sync.sync_all(['dataValueSets', 'organisationUnits'])
        finally:
            await sync.close()

    asyncio.run(main())
    """
    
    @classmethod
    async def create(cls, db_name: str = 'dhis2'):
        """Factory method for async construction"""
        instance = cls(db_name)
        await instance.initialize()
        return instance

    def __init__(self, db_name: str = 'dhis2'):
        self.clickhouse = ClickhouseManager(database=db_name)  # Using async version
        self.dhis2_client = DHIS2ClientManager(
            max_connections=5,
            rate_limit=10  # 10 requests per second
        )
        self.batch_size = 5000  # Optimal for ClickHouse inserts
        self._initialized = False

    async def initialize(self, client: Optional[Any]=None):
        """Async initialization"""
        await self.create_tables(client=client)
        self._initialized = True

    @asynccontextmanager
    async def get_ch_connection(self):
        """Get ClickHouse connection with initialization check"""
        async with self.clickhouse.get_connection() as conn: 
            #if not self._initialized:
            #    await self.initialize(client=conn)
            
            try:
                await self.create_tables(client=conn)
                yield conn
            except Exception as e:
                print("Error:",e)
            finally:
                pass

    async def get_last_sync_time(self, resource: str) -> Optional[datetime]:
        """Get last successful sync timestamp for a resource"""
        async with self.get_ch_connection() as conn:
            result = await conn.query(
                "SELECT last_updated FROM dhis2_sync_metadata "
                "WHERE resource = %(resource)s "
                "ORDER BY last_sync DESC LIMIT 1",
                {'resource': resource}
            )
            return result.first_item.get('last_updated') if result.row_count > 0 else None

    async def fetch_updated_data(
        self, 
        resource: str, 
        last_sync: datetime
    ) -> AsyncGenerator[List[Dict[str, Any]], None]:
        """Fetch only new/updated records from DHIS2."""
        last_sync_iso = last_sync.isoformat()
        if resource == 'dataValueSets':
            user_info = await self.dhis2_client.get_user_info()
            datasets = user_info.get('dataSets')
            org_units = user_info.get('organisationUnits')
            if not datasets or not org_units:
                yield []
                return
            dataValues = []
            for dataset in datasets:
                if dataset not in 'eZDhcZi6FLP':
                    params = {
                        'dataSet': dataset,
                        'lastUpdatedDuration': f"{get_duration_from_iso(last_sync_iso)}s",
                        'startDate': last_sync_iso,
                        'orgUnit': org_units[0]['id'],
                        'includeDeleted': False,
                        'children': True
                    }
                    async for page in self.dhis2_client.get_paginated_data(f"/{resource}", params=params):
                        dataValues.extend(page.get('dataValues', []))
            yield dataValues
        else:
            params = {
                'fields': 'id,name,code,shortName, parent[id,name,code],aggregationType, categoryCombo[id,name],created,lastUpdated',
                'filter': f'lastUpdated:gt:{last_sync_iso}',
                'paging': 'false'
            }
            async for page in self.dhis2_client.get_paginated_data(f"/{resource}", params=params):
                yield page.get(resource, [])

    async def batch_insert(self, data: List[Dict[str, Any]]) -> None:
        """Efficient bulk insert with deduplication."""
        if not data:
            return

        batch = [
            (
                item['dataElement'],
                item['orgUnit'],
                item['period'],
                item['categoryOptionCombo'],
                item['attributeOptionCombo'],
                item['value'],
                datetime.fromisoformat(item['lastUpdated'])
            )
            for item in data
        ]
        
        async with self.get_ch_connection() as conn:
            await conn.insert(table="dhis2_data_values",
               data=batch,
               column_names=['data_element_id', 'org_unit_id', 'period', 'category_option_combo', 'attribute_option_combo', 'value', 'last_updated']
            )

    async def sync_resource(self, resource: str):
        """Full sync workflow for one resource"""
        last_sync = await self.get_last_sync_time(resource) or datetime(1970, 1, 1)
        
        async for new_data in self.fetch_updated_data(resource, last_sync):
            if not new_data:
                print(f"No new data for {resource}")
                continue

            for i in range(0, len(new_data), self.batch_size):
                batch = new_data[i:i + self.batch_size]
                if resource == 'dataValueSets':
                    await self.batch_insert(batch)
                else:
                    await self.save(batch, resource)
                print(f"Inserted batch {i//self.batch_size + 1} for {resource}")

            latest_update = max(item['lastUpdated'] for item in new_data)
            async with self.get_ch_connection() as conn:
                await conn.insert(
                    table="dhis2_sync_metadata", 
                    data=[(resource, datetime.fromisoformat(latest_update))],
                    column_names=['resource', 'last_updated']   
                )

    async def sync_all(self, resources: List[str]):
        """Sync multiple resources in parallel"""
        await asyncio.gather(*[self.sync_resource(res) for res in resources])

    async def close(self):
        """Clean up resources"""
        #await self.dhis2_client.aclose()
        # Connection is managed by context manager, no need to explicitly close
        pass


    
    def prepare_data(self, data: List[Dict[str, Any]], resource: str) -> List[Dict[str, Any]]:
        """Prepare DHIS2 data for ClickHouse insertion.
           Querying:
                SELECT 
                    id,
                    groupArray((entity_type, data)) AS attributes
                FROM dhis2_metadata
                GROUP BY id;
            By column name:
                SELECT id, data.name AS name,data.code AS code
                FROM dhis2_metadata
                WHERE entity_type='dataElements';
        """
        return [
            {
                "id": d["id"],
                "entity_type": resource,
                "data": json.dumps(d),
                "extracted_keys": list(d.keys()),
                "last_updated": datetime.fromisoformat(d['lastUpdated'])
            }
            for d in data
        ]

    async def save(self, data: List[Dict[str, Any]], resource: str):
        """Save metadata to ClickHouse."""
        prepared = self.prepare_data(data, resource)
        async with self.get_ch_connection() as conn:
            await conn.insert(
                table='dhis2_metadata',
                data=[tuple(item.values()) for item in prepared],
                column_names=['id', 'entity_type', 'data', 'extracted_keys', 'last_updated']
            )
        print(f"Saved {len(prepared)} {resource} records")
    async def insert(self, table: str, data: Union[List[Dict[str, Any]], List[List[Any]], Dict[str, List[Any]]], column_names: List[str] = None, settings: Dict[str, Any] = None):
        """client.insert(
            table='dynamic_json_data',
            data=[[complex_json['id'], complex_json['event_time'], json.dumps(complex_json['data'])]],
            column_names=['id', 'event_time', 'data']
        )"""
        async with self.get_ch_connection() as conn:
            await conn.insert(
                table=table, 
                data=data, 
                column_names=column_names, 
                settings=settings
            )  
    async def create_tables(self, client: Optional[Any]=None):
        """Create required tables if they don't exist"""
        if client is None:
            return

        await client.command("""
            CREATE TABLE IF NOT EXISTS dhis2_sync_metadata (
                resource String,
                last_updated DateTime,
                last_sync DateTime DEFAULT now()
            ) ENGINE = ReplacingMergeTree()
            ORDER BY (resource)
        """)
        
        await client.command("""
            CREATE TABLE IF NOT EXISTS dhis2_data_values (
                data_element_id String,
                org_unit_id String,
                period String,
                category_option_combo String, 
                attribute_option_combo String,
                value Dynamic,
                last_updated DateTime,
                PRIMARY KEY (data_element_id, org_unit_id, period)
            ) ENGINE = ReplacingMergeTree()
            ORDER BY (data_element_id, org_unit_id, period, last_updated)
        """)
        
        await client.command("""
            CREATE TABLE IF NOT EXISTS dhis2_metadata (
                id String,
                entity_type String,
                data JSON,
                extracted_keys Array(String),
                last_updated DateTime,
                last_sync DateTime DEFAULT now()
            ) ENGINE = ReplacingMergeTree() 
            ORDER BY (entity_type, id)
        """)
        
        await client.command("""
            CREATE TABLE IF NOT EXISTS data_store (
                id UInt32,
                name String,
                short_name String,
                data JSON,
                updated_at DateTime DEFAULT now(),
                created_at DateTime DEFAULT now(),
                created_by String,
                updated_by String,
                PRIMARY KEY (id)
            ) ENGINE = ReplacingMergeTree() ORDER BY id
        """)
        
        await client.command("""
            CREATE TABLE IF NOT EXISTS connections (
                id UInt32,
                name String,
                code String,
                url String,
                auth_type String,
                auth_data JSON,
                updated_at DateTime DEFAULT now(),
                created_at DateTime DEFAULT now(),
                created_by String,
                updated_by String,
                PRIMARY KEY (id)   
            ) ENGINE = ReplacingMergeTree() ORDER BY id
        """)
            
