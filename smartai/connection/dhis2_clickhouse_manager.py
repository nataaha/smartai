import asyncio
from contextlib import asynccontextmanager
import json
from datetime import datetime
import logging
from typing import Any, AsyncGenerator, List, Dict, Optional, Union

from smartai.connection.clickhouse_manager import ClickhouseManager
from smartai.connection.dhis2_httpx_manager import DHIS2ClientManager
from smartai.core.utils.helpers import get_duration_from_iso

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


class DHIS2ClickHouseSyncManager:
    """
    # Usage
    async def main():
        sync = await DHIS2ClickHouseSyncManager.create()
        try:
            await sync.sync_all(['dataValueSets', 'organisationUnits'])
        finally:
            await sync.close()

    asyncio.run(main())
    """

    @classmethod
    async def create(cls, db_name: str = "dhis2"):
        """Factory method for async construction."""
        instance = cls(db_name)
        await instance.initialize()
        return instance

    def __init__(self, db_name: str = "dhis2"):
        self.clickhouse = ClickhouseManager(database=db_name)
        self.dhis2_client = DHIS2ClientManager(
            max_connections=5,
            rate_limit=10,  # 10 requests per second
        )
        self.batch_size = 5000  # Optimal for ClickHouse inserts
        self._initialized = False

    async def initialize(self):
        """Async initialization. Creates tables exactly once."""
        if self._initialized:
            return
        # Ensures the ClickhouseManager has connected and the DB exists.
        await self.clickhouse.initialize()
        async with self.clickhouse.get_connection() as conn:
            await self.create_tables(client=conn)
        self._initialized = True

    @asynccontextmanager
    async def get_ch_connection(self):
        """Yield a ClickHouse connection.

        Tables are created during initialize(), NOT on every connection.
        Exceptions propagate so callers can see real failures.
        """
        if not self._initialized:
            await self.initialize()
        async with self.clickhouse.get_connection() as conn:
            yield conn

    async def get_last_sync_time(self, resource: str) -> Optional[datetime]:
        """Get last successful sync timestamp for a resource."""
        async with self.get_ch_connection() as conn:
            result = await conn.query(
                "SELECT last_updated FROM dhis2_sync_metadata "
                "WHERE resource = {resource:String} "
                "ORDER BY last_sync DESC LIMIT 1",
                parameters={"resource": resource},
            )
            if not result.result_rows:
                return None
            return result.result_rows[0][0]

    async def fetch_updated_data(
        self,
        resource: str,
        last_sync: datetime,
    ) -> AsyncGenerator[List[Dict[str, Any]], None]:
        """Fetch only new/updated records from DHIS2."""
        last_sync_iso = last_sync.isoformat()
        if resource == "dataValueSets":
            user_info = await self.dhis2_client.get_user_info()
            datasets = user_info.get("dataSets")
            org_units = user_info.get("organisationUnits")
            if not datasets or not org_units:
                yield []
                return
            data_values = []
            for dataset in datasets:
                ds_id = dataset["id"] if isinstance(dataset, dict) else dataset
                if ds_id == "eZDhcZi6FLP":  # skip excluded dataset
                    continue
                params = {
                    "dataSet": ds_id,
                    "lastUpdatedDuration": f"{get_duration_from_iso(last_sync_iso)}s",
                    "startDate": last_sync_iso,
                    "orgUnit": org_units[0]["id"],
                    "includeDeleted": False,
                    "children": True,
                }
                async for page in self.dhis2_client.get_paginated_data(
                    f"/{resource}", params=params
                ):
                    data_values.extend(page.get("dataValues", []))
            yield data_values
        else:
            params = {
                "fields": "id,name,code,shortName,parent[id,name,code],"
                "aggregationType,categoryCombo[id,name],created,lastUpdated",
                "filter": f"lastUpdated:gt:{last_sync_iso}",
                "paging": "false",
            }
            async for page in self.dhis2_client.get_paginated_data(
                f"/{resource}", params=params
            ):
                yield page.get(resource, [])

    async def batch_insert(self, data: List[Dict[str, Any]]) -> None:
        """Efficient bulk insert of data values."""
        if not data:
            return

        batch = [
            [
                item["dataElement"],
                item["orgUnit"],
                item["period"],
                item["categoryOptionCombo"],
                item["attributeOptionCombo"],
                item["value"],
                datetime.fromisoformat(item["lastUpdated"]),
            ]
            for item in data
        ]

        async with self.get_ch_connection() as conn:
            await conn.insert(
                table="dhis2_data_values",
                data=batch,
                column_names=[
                    "data_element_id",
                    "org_unit_id",
                    "period",
                    "category_option_combo",
                    "attribute_option_combo",
                    "value",
                    "last_updated",
                ],
                settings={"allow_experimental_dynamic_type": 1},
            )

    async def sync_resource(self, resource: str):
        """Full sync workflow for one resource."""
        last_sync = await self.get_last_sync_time(resource) or datetime(1970, 1, 1)

        async for new_data in self.fetch_updated_data(resource, last_sync):
            if not new_data:
                logger.info("No new data for %s", resource)
                continue

            for i in range(0, len(new_data), self.batch_size):
                batch = new_data[i : i + self.batch_size]
                if resource == "dataValueSets":
                    await self.batch_insert(batch)
                else:
                    await self.save(batch, resource)
                logger.info(
                    "Inserted batch %d for %s", i // self.batch_size + 1, resource
                )

            latest_update = max(item["lastUpdated"] for item in new_data)
            async with self.get_ch_connection() as conn:
                await conn.insert(
                    table="dhis2_sync_metadata",
                    data=[[resource, datetime.fromisoformat(latest_update)]],
                    column_names=["resource", "last_updated"],
                )

    async def sync_all(self, resources: List[str]):
        """Sync multiple resources.

        Note: a single shared async client is not safe for true concurrent
        queries, so resources are synced sequentially.
        """
        for res in resources:
            await self.sync_resource(res)

    async def close(self):
        """Clean up resources."""
        await self.clickhouse.close()
        # If your DHIS2 client needs closing, do it here:
        # await self.dhis2_client.aclose()

    def prepare_data(
        self, data: List[Dict[str, Any]], resource: str
    ) -> List[Dict[str, Any]]:
        """Prepare DHIS2 metadata for ClickHouse insertion."""
        return [
            {
                "id": d["id"],
                "entity_type": resource,
                "data": json.dumps(d),
                "extracted_keys": list(d.keys()),
                "last_updated": datetime.fromisoformat(d["lastUpdated"]),
            }
            for d in data
        ]

    async def save(self, data: List[Dict[str, Any]], resource: str):
        """Save metadata to ClickHouse."""
        prepared = self.prepare_data(data, resource)
        column_names = ["id", "entity_type", "data", "extracted_keys", "last_updated"]
        async with self.get_ch_connection() as conn:
            await conn.insert(
                table="dhis2_metadata",
                data=[[item[c] for c in column_names] for item in prepared],
                column_names=column_names,
            )
        logger.info("Saved %d %s records", len(prepared), resource)

    async def insert(
        self,
        table: str,
        data: Union[List[Dict[str, Any]], List[List[Any]], Dict[str, List[Any]]],
        column_names: List[str] = None,
        settings: Dict[str, Any] = None,
    ):
        async with self.get_ch_connection() as conn:
            await conn.insert(
                table=table,
                data=data,
                column_names=column_names if column_names else "*",
                settings=settings,
            )

    async def create_tables(self, client: Optional[Any] = None):
        """Create required tables if they don't exist."""
        if client is None:
            async with self.clickhouse.get_connection() as conn:
                return await self.create_tables(client=conn)

        await client.command(
            """
            CREATE TABLE IF NOT EXISTS dhis2_sync_metadata (
                resource String,
                last_updated DateTime,
                last_sync DateTime DEFAULT now()
            ) ENGINE = ReplacingMergeTree()
            ORDER BY (resource)
            """
        )

        await client.command(
            """
            CREATE TABLE IF NOT EXISTS dhis2_data_values (
                data_element_id String,
                org_unit_id String,
                period String,
                category_option_combo String,
                attribute_option_combo String,
                value Dynamic,
                last_updated DateTime
            ) ENGINE = ReplacingMergeTree(last_updated)
            ORDER BY (data_element_id, org_unit_id, period)
            """,
            settings={"allow_experimental_dynamic_type": 1},
        )

        await client.command(
            """
            CREATE TABLE IF NOT EXISTS dhis2_metadata (
                id String,
                entity_type String,
                data JSON,
                extracted_keys Array(String),
                last_updated DateTime,
                last_sync DateTime DEFAULT now()
            ) ENGINE = ReplacingMergeTree()
            ORDER BY (entity_type, id)
            """
        )

        await client.command(
            """
            CREATE TABLE IF NOT EXISTS data_store (
                id UInt32,
                name String,
                short_name String,
                data JSON,
                updated_at DateTime DEFAULT now(),
                created_at DateTime DEFAULT now(),
                created_by String,
                updated_by String
            ) ENGINE = ReplacingMergeTree(updated_at) ORDER BY id
            """
        )

        await client.command(
            """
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
                updated_by String
            ) ENGINE = ReplacingMergeTree(updated_at) ORDER BY id
            """
        )