import logging
from datetime import datetime
import sys
import time
from typing import Any, List, Optional
from pydantic import BaseModel
import pendulum
import polars as pd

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
)

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


class DuckDBSink(BatchingSink):
    def __init__(self, *args,db_path: str=":memory:", table_name: str="data", schema:dict = {}, buffer:list=[],batch_size:int=1000, **kwargs):
        super().__init__(*args,**kwargs)
        self.db_path = db_path
        self.table_name = table_name
        self.conn: Optional[duckdb.DuckDBPyConnection] = None
        self.schema = schema
        self.batch_size = batch_size
        self.buffer = buffer
        self.setup()
        print("Connected to DuckDBSink")
    def _create_db_table(self):
        with self.conn.cursor() as cur:
            try:
                columns = ", ".join([f"{key} {dtype}" for key, dtype in self.schema.items()])
                create_table_query = f"CREATE TABLE IF NOT EXISTS {self.table_name} ({columns})"
                return cur.execute(create_table_query)
            except Exception as e:
                logger.error("Failed to create table: %s", e)

    def setup(self):
        if self.conn is None:
            try:
                self.conn = duckdb.connect(self.db_path)
            except Exception as e:
                print("Failed to connect to DuckDB: %s", e)
        self._create_db_table()
        return 
    def select_all(self):
        with self.conn.cursor() as cur:
            try:
                create_table_query = f"SELECT * FROM {self.table_name} LIMIT 10"
                return cur.execute(create_table_query)
            except Exception as e:
                logger.error("Failed to select table: %s", e)
    def create_json_table(self,data: List[dict]=[], resource: str="dataValues"):
        df = pd.json_normalize([]).flatten.json_normalize(data)
        table_name = f"dhis2_{resource}"
        self.conn.register(f"{resource}_temp", df)
        self.conn.execute(f"DROP TABLE IF EXISTS {resource}")
        self.conn.execute(f"CREATE TABLE { table_name } AS SELECT * FROM {resource}_temp")
        self.conn.unregister(f"{resource}_temp")

    def write(self, batch: SinkBatch):
        """
        Write a batch of messages to the database

        :param batch: The batch of messages
        :type batch: SinkBatch
        """
        try:            
            
            #for write_batch in batch.iter_chunks(n=self.batch_size):
            for write_batch in batch:
                print(f"value:::,{write_batch.value}")
                values = []
                min_timestamp = sys.maxsize
                max_timestamp = -1
                
                """
                for item in write_batch:
                    print(f"Value Item:{item.value}")
                    value = item.value
                    if 'timestamp' not in value:
                        value['timestamp'] = pendulum.now('UTC').to_iso8601_string()
                    else:
                        pass
                    ts = item.timestamp
                    print(f"Values:", value)
                    values.append(list(value))
                    min_timestamp = min(ts, min_timestamp)
                    max_timestamp = max(ts, max_timestamp)
                """
                ts = write_batch.timestamp
                min_timestamp = min(ts, min_timestamp)
                max_timestamp = max(ts, max_timestamp)
                _start = time.monotonic()
                if write_batch.value.get('doc_event'):
                    self.conn.execute("BEGIN TRANSACTION")
                    self.create_json_table(
                        write_batch.value.doc_event,
                        write_batch.value.doc_resource
                    )
                    self.conn.execute("COMMIT")

                elapsed = round(time.monotonic() - _start, 2)
                logger.info(
                    f"Sent data to DuckDB; "
                    f"total_records={len(values)} "
                    f"min_timestamp={min_timestamp} "
                    f"max_timestamp={max_timestamp} "
                    f"time_elapsed={elapsed}s"
                )
        except duckdb.Error as exc:
            logger.error("Transaction failed, rolling back. Error: %s", exc)
            self.conn.execute("ROLLBACK")
            raise

        return None
    def close(self):
        return self.conn.close()