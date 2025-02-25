import logging
from datetime import datetime
from typing import Any
from pydantic import BaseModel
try:
    import duckdb
except ImportError as exc:
    raise ImportError(
        'Package "duckdb" is missing: '
        "run pip install quixstreams[duckdb] to fix it"
    ) from exc

from quixstreams.sinks.base import BatchingSink, SinkBatch

# Configure logging
logging.basicConfig(level=logging.DEBUG)
logger = logging.getLogger(__name__)


class DuckDBSink(BaseModel,BatchingSink):
    database_path: str = ":memory:"
    table_name: str = "data"
    schema: dict = {}
    batch_size: int = 1000
    buffer: list = []
    conn: Any = duckdb.connect(database_path)
    logger.debug("Connecting to DuckDBSink with database_path=%s, table_name=%s", database_path,table_name)
    def _create_db_table(self):
        with self.conn.cursor() as cur:
            columns = ", ".join([f"{key} {dtype}" for key, dtype in self.schema.items()])
            create_table_query = f"CREATE TABLE IF NOT EXISTS {self.table_name} ({columns})"
            print("Here")
            return cur.execute(create_table_query)


    def write(self, batch: SinkBatch):
        """
        Write a batch of messages to the database

        :param batch: The batch of messages
        :type batch: SinkBatch
        """
        try:
            print("Start of table creation")
            self._create_db_table()
            print("End of table creation")
            self.conn.execute("BEGIN TRANSACTION")
            columns = ", ".join(self.schema.keys())
            placeholders = ", ".join(['?' for _ in self.schema.keys()])
            query = f"INSERT INTO {self.table_name} ({columns}) VALUES ({placeholders})"
            values = []
            for write_batch in batch.iter_chunks(n=self.batch_size):
                for item in write_batch:
                    value = item.value
                    if 'timestamp' not in value:
                        value['timestamp'] = datetime.utcnow().isoformat()
                    else:
                        value['timestamp'] = datetime.fromisoformat(value['timestamp']).isoformat()
                    values.append(list(value.values()))
            self.conn.executemany(query, values)
            self.conn.execute("COMMIT")
        except duckdb.Error as exc:
            logger.error("Transaction failed, rolling back. Error: %s", exc)
            self.conn.execute("ROLLBACK")
            raise
        finally:
            self.close()
        return None
    def close(self):
        return self.conn.close()