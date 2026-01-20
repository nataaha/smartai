from contextlib import contextmanager
from datetime import datetime, timezone
import json
import logging
import sys
import time
from typing import Callable, List, Optional, Dict, Any, Union

from clickhouse_connect import get_client as Client
from clickhouse_connect.driver.exceptions import ClickHouseError

from quixstreams.sinks import BatchingSink, SinkBackpressureError, SinkBatch
from quixstreams.sinks.base.item import SinkItem
from smartai.utils.config import sync_init_config

__all__ = ("ClickHouseSink",)

logger = logging.getLogger(__name__)

_ATTEMPT_BACKOFF = 5
_SINK_BACKOFF = 30


class ClickHouseSink(BatchingSink):
    def __init__(
        self,
        host: str,
        database: str,
        table: str,
        port: int = 8123,
        username: Optional[str] = None,
        password: Optional[str] = None,
        secure: bool = False,
        add_message_metadata: bool = False,
        add_topic_metadata: bool = False,
        value_selector: Optional[Callable[[Dict[str, Any]], Dict[str, Any]]] = None,
        settings: Optional[Dict[str, Any]] = None,
    ) -> None:
        """
        Quix Streams ClickHouse Sink (batching, retry-safe)

        Table is expected to already exist.

        Recommended engine:
        ReplacingMergeTree(version)
        ORDER BY (id)

        :param host: ClickHouse host
        :param database: database name
        :param table: table name
        :param port: native TCP port (default 9000)
        :param add_message_metadata: add __key, __timestamp, __headers
        :param add_topic_metadata: add __topic, __partition, __offset
        :param value_selector: optional final transform before insert
        """
        super().__init__()
        self._host = host
        self._database = database
        self._table = table
        self._port = port
        self._username = username
        self._password = password
        self._secure = secure
        self._add_message_metadata = add_message_metadata
        self._add_topic_metadata = add_topic_metadata
        self._value_selector = value_selector
        self._settings = settings or {}

        self._client: Optional[Client] = None
        self._load_config()

    def _load_config(self) -> dict:
        """Load Data Lake configuration from YAML file."""
        try:
            config = sync_init_config()
            if config.get('dw') is None:
                print(f"Data lake profile not found in config file")
            else:
                if config['dw'].get('port'):
                    self.port = config['dw']['port'] or 8123
                if config['dw'].get('user'):
                    self.user = config['dw']['user'] or 'default'
                if config['dw'].get('password'):
                    self.password = config['dw']['password']
                if config['dw'].get('database'):
                    self.database = config['dw']['database']
                if config['dw'].get('host'):
                    self.host = config['dw']['host'] or 'localhost'
            return config['dw']
        except KeyError:
            print(f"Data lake profile not found in config file")
            return None
        
    @contextmanager
    def _client_ctx(self):
        self._client = Client(
            host=self._host,
            port=self._port,
            database=self._database,
            user=self._username,
            password=self._password,
            secure=self._secure,
            settings=self._settings,
        )
        try:
            yield self._client
        finally:
            self._client.close()

    def setup(self):
        with self._client_ctx() as client:
            client.query("SELECT 1")
            self._ensure_schema(client)

    def _add_metadata(self, topic: str, partition: int, record: SinkItem) -> Dict[str, Any]:
        value = dict(record.value)

        if self._add_message_metadata:
            value["__key"] = record.key
            value["__timestamp"] = datetime.datetime.fromtimestamp(
                record.timestamp / 1000, tz=datetime.timezone.utc
            )
            value["__headers"] = dict(record.headers or {})

        if self._add_topic_metadata:
            value["__topic"] = topic
            value["__partition"] = partition
            value["__offset"] = record.offset

        return value
    
    def _ensure_schema(self, client: Client):
        create_sql = f"""
        CREATE TABLE IF NOT EXISTS {self._database}.{self._table} (
            topic String,
            partition UInt32,
            offset UInt64,
            timestamp DateTime64(3),
            key String,
            payload JSON,
            extracted_keys Array(String),
            version UInt64
        )
        ENGINE = ReplacingMergeTree(version)
        ORDER BY (topic, partition, offset)
        """
        client.command(create_sql)

    def write(self, batch: SinkBatch) -> None:
        start = time.monotonic()
        min_ts = sys.maxsize
        max_ts = -1

        rows: Union[List[Dict[str, Any]], List[List[Any]], Dict[str, List[Any]]]= []

        for record in batch:
            ts = record.timestamp
            value = (
                self._add_metadata(batch.topic, batch.partition, record)
                if self._add_message_metadata or self._add_topic_metadata
                else dict(record.value)
            )
            #if self._value_selector:
            #    value = self._value_selector(value)
            payload = record.value
            if self._value_selector:
                payload = self._value_selector(payload)

            row = {
                "topic": batch.topic,
                "partition": batch.partition,
                "offset": record.offset,
                "timestamp": datetime.fromtimestamp(
                record.timestamp / 1000, tz=timezone.utc ),
                "key": str(record.key),
                "payload": json.dumps(payload),
                "extracted_keys": list(payload.keys()),
                "version": record.offset,
            }

            rows.append(row)
            min_ts = min(min_ts, ts)
            max_ts = max(max_ts, ts)

        if not rows:
            return

        attempts_remaining = 3

        while attempts_remaining:
            try:
                self.insert(table=self._table, data=[tuple(item.values()) for item in rows])
            except ClickHouseError as e:
                logger.error(f"ClickHouse write error: {e}")
                attempts_remaining -= 1
                if attempts_remaining:
                    logger.error(
                        f"Retrying in {_ATTEMPT_BACKOFF}s. "
                        f"Attempts remaining: {attempts_remaining}"
                    )
                    time.sleep(_ATTEMPT_BACKOFF)
            else:
                logger.info(
                    "Sent batch to ClickHouse; "
                    f"messages_processed={batch.size} "
                    f"database={self._database} "
                    f"table={self._table} "
                    f"min_timestamp={min_ts} "
                    f"max_timestamp={max_ts} "
                    f"time_elapsed={round(time.monotonic() - start, 2)}s"
                )
                return

        logger.error(
            "Consecutive ClickHouse write attempts failed; "
            f"backing off for {_SINK_BACKOFF} seconds"
        )
        raise SinkBackpressureError(retry_after=_SINK_BACKOFF)
    
    def insert(
        self,
        table: str,
        data: Union[List[Dict[str, Any]], List[List[Any]], Dict[str, List[Any]]],
        column_names: List[str] = None,
        settings: Dict[str, Any] = None
    ):
        """
        Insert data into ClickHouse table
        
        Args:
            table: Table name (including database if needed)
            data: Data to insert in one of these formats:
                - List of dictionaries (each dict represents a row)
                - List of lists (each inner list represents a row)
                - Dictionary of columns {column_name: [values]}
            column_names: List of column names (required if data is List[List])
            settings: Additional ClickHouse settings for the insert
        """
        with self._client_ctx() as client:
            if isinstance(data, dict):
                # Convert {column: [values]} format to column_names + row data
                column_names = list(data.keys())
                data = list(zip(*data.values()))
            
            client.insert(
                table=table,
                data=data,
                column_names=column_names,
                settings=settings
            )

    def batch_insert(
        self,
        table: str,
        batch_data: List[Union[Dict[str, Any], List[Any]]],
        column_names: List[str] = None,
        batch_size: int = 1000,
        settings: Dict[str, Any] = None
    ):
        """
        Insert large datasets in batches
        
        Args:
            table: Table name
            batch_data: List of rows (either dicts or lists)
            column_names: List of column names (required if data is List[List])
            batch_size: Number of rows per batch
            settings: ClickHouse settings for insert
        """
        for i in range(0, len(batch_data), batch_size):
            batch = batch_data[i:i + batch_size]
            self.insert(table, batch, column_names, settings)
