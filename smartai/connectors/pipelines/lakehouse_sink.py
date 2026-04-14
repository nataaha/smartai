from quixstreams.sinks.base import BatchingSink
from typing import List, Dict, Any
import pyarrow as pa
from datetime import datetime, timezone

from pyiceberg.catalog.rest import RestCatalog

class IcebergBatchingSink(BatchingSink):
    def __init__(
        self,
        catalog: RestCatalog,
        namespace: str,
        table_name: str,
        batch_size: int = 500,
        flush_interval: float = 10.0,
    ):
        super().__init__(batch_size=batch_size, flush_interval=flush_interval)
        self.catalog = catalog
        self.namespace = namespace
        self.table_name = table_name

    def _to_arrow(self, batch: List[Dict[str, Any]]) -> pa.Table:
        return pa.table({
            "id": pa.array([r.get("id") for r in batch], type=pa.string()),
            "name": pa.array([r.get("name") for r in batch], type=pa.string()),
            "count": pa.array([r.get("count") for r in batch], type=pa.int64()),
            "lat": pa.array([r.get("lat") for r in batch], type=pa.float64()),
            "long": pa.array([r.get("long") for r in batch], type=pa.float64()),
            "image_path": pa.array([r.get("image_path") for r in batch], type=pa.string()),
            "comments": pa.array([r.get("comments") for r in batch], type=pa.string()),
            "ingested_at": pa.array([
                datetime.fromisoformat(r["ingested_at"]).replace(tzinfo=None)
                if isinstance(r.get("ingested_at"), str)
                else datetime.now(timezone.utc).replace(tzinfo=None)
                for r in batch
            ], type=pa.timestamp("us")),
        })
    


    def write(self, batch: List[Dict[str, Any]]) -> None:
        """
        Called automatically when:
        - batch_size reached OR
        - flush_interval elapsed
        """
        table = self.catalog.load_table((self.namespace, self.table_name))
        arrow_table = self._to_arrow(batch)

        table.append(arrow_table)

        snapshot_id = table.current_snapshot().snapshot_id
        print(f"Flushed {len(batch)} records → snapshot {snapshot_id}")


class ExactlyOnceIcebergSink(BatchingSink):
    def __init__(self, catalog, namespace, table_name, batch_size=500, flush_interval=10):
        super().__init__(batch_size=batch_size, flush_interval=flush_interval)
        self.catalog = catalog
        self.namespace = namespace
        self.table_name = table_name

    def _existing_ids(self, table, ids: list[str]) -> set[str]:
        """
        Lightweight dedup check (can be optimized with metadata tables later)
        """
        try:
            scan = table.scan(row_filter=f"id in ({','.join([repr(i) for i in ids])})")
            return {row["id"] for row in scan.to_arrow().to_pylist()}
        except Exception:
            return set()
    #def save_checkpoint(self,topic, partition, offset, snapshot_id):
    #    # store in DynamoDB / Postgres / Redis
    #    pass

    def write(self, batch):
        table = self.catalog.load_table((self.namespace, self.table_name))

        ids = [r["id"] for r in batch if "id" in r]
        existing = self._existing_ids(table, ids)

        filtered = [r for r in batch if r["id"] not in existing]

        if not filtered:
            print("All records already exist → skipping batch")
            return

        arrow_table = self._to_arrow(filtered)
        table.append(arrow_table)

        snapshot_id = table.current_snapshot().snapshot_id
        print(f"Committed snapshot {snapshot_id} with {len(filtered)} new records")