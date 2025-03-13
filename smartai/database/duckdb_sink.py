import logging
from datetime import datetime
import sys
import time
from typing import Any, Optional
from pydantic import BaseModel
try:
    import duckdb
except ImportError as exc:
    raise ImportError(
        'Package "duckdb" is missing: '
        "run pip install quixstreams[duckdb] to fix it"
    ) from exc

from quixstreams.sinks.base import (
    BatchingSink, 
    SinkBatch, 
    ClientConnectFailureCallback,
    ClientConnectSuccessCallback
)

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


class DuckDBSink(BatchingSink):
    def __init__(self, *args,db_path: str=":memory:", table_name: str="data", schema:dict = {}, buffer:list=[],batch_size:int=1000, on_client_connect_success: Optional[ClientConnectSuccessCallback] = None,
        on_client_connect_failure: Optional[ClientConnectFailureCallback] = None, **kwargs):
        super().__init__(*args, on_client_connect_success=on_client_connect_success,
            on_client_connect_failure=on_client_connect_failure,**kwargs)
        self.db_path = db_path
        self.table_name = table_name
        self.conn: Optional[duckdb.DuckDBPyConnection] = None
        self.schema = schema
        self.batch_size = batch_size
        self.buffer = buffer
        logger.info("Connecting to DuckDBSink")
    def _create_db_table(self):
        with self.conn.cursor() as cur:
            columns = ", ".join([f"{key} {dtype}" for key, dtype in self.schema.items()])
            create_table_query = f"CREATE TABLE IF NOT EXISTS {self.table_name} ({columns})"
            return cur.execute(create_table_query)

    def setup(self):
        self.conn = duckdb.connect(self.db_path)
        self._create_db_table()
    def write(self, batch: SinkBatch):
        """
        Write a batch of messages to the database

        :param batch: The batch of messages
        :type batch: SinkBatch
        """
        try:
            print("Start of table creation", batch)
            self._create_db_table()
            print("End of table creation")
            
            columns = ", ".join(self.schema.keys())
            placeholders = ", ".join(['?' for _ in self.schema.keys()])
            query = f"INSERT INTO {self.table_name} ({columns}) VALUES ({placeholders})"
            
            for write_batch in batch.iter_chunks(n=self.batch_size):
                values = []
                min_timestamp = sys.maxsize
                max_timestamp = -1
                self.conn.execute("BEGIN TRANSACTION")
                for item in write_batch:
                    value = item.value
                    if 'timestamp' not in value:
                        value['timestamp'] = datetime.utcnow().isoformat()
                    else:
                        value['timestamp'] = datetime.fromisoformat(value['timestamp']).isoformat()
                    ts = item.timestamp
                    values.append(list(value.values()))
                    min_timestamp = min(ts, min_timestamp)
                    max_timestamp = max(ts, max_timestamp)

                _start = time.monotonic()

                self.conn.executemany(query, values)
                self.conn.execute("COMMIT")

                elapsed = round(time.monotonic() - _start, 2)
                logger.info(
                    f"Sent data to InfluxDB; "
                    f"total_records={len(values)} "
                    f"min_timestamp={min_timestamp} "
                    f"max_timestamp={max_timestamp} "
                    f"time_elapsed={elapsed}s"
                )
        except duckdb.Error as exc:
            logger.error("Transaction failed, rolling back. Error: %s", exc)
            self.conn.execute("ROLLBACK")
            raise
        finally:
            self.close()
        return None
    def close(self):
        return self.conn.close()