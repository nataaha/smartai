import logging
from datetime import datetime
import sys
import time
from typing import Any, List, Optional
import polars as pd
from smartai.utils.polars_extensions import FlattenFrame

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
    def create_json_table(self, data: List[dict] = [], resource: str = "dataValues"):
        """
        Create a table in the DuckDB database from a list of JSON objects

        :param data: The list of JSON objects
        :type data: List[Dict]
        :param resource: The name of the resource to create the table from
        :type resource: str
        """
        if not data:
            logger.warning("No data provided to create table")
            return

        df = pd.json_normalize([]).flatten.json_normalize(data)
        if df.empty:
            logger.warning("No valid data to create table")
            return

        table_name = f"dhis2_{resource}"
        try:
            self.conn.register(f"{resource}_temp", df)
            self.conn.execute(f"DROP TABLE IF EXISTS {table_name}")
            self.conn.execute(
                f"CREATE TABLE {table_name} AS SELECT * FROM {resource}_temp"
            )
            self.conn.unregister(f"{resource}_temp")
        except Exception as e:
            logger.error("Failed to create table: %s", e)

    def write(self, batch: SinkBatch):
        """
        Write a batch of messages to the database

        :param batch: The batch of messages
        :type batch: SinkBatch
        """
        try:            
            for write_batch in batch:
                min_timestamp = sys.maxsize
                max_timestamp = -1
                ts = write_batch.timestamp
                min_timestamp = min(ts, min_timestamp)
                max_timestamp = max(ts, max_timestamp)
                _start = time.monotonic()
                if write_batch.value.get('doc_event') is not None:
                    self.conn.execute("BEGIN TRANSACTION")
                    self.create_json_table(
                        write_batch.value.get('doc_event',[]),
                        write_batch.value.get('doc_resource')
                    )
                    self.conn.execute("COMMIT")

                elapsed = round(time.monotonic() - _start, 2)
                logger.info(
                    f"Sent data to DuckDB; "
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