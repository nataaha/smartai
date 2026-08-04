from __future__ import annotations

import logging
import sys
import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

from clickhouse_connect import get_client, get_async_client
from clickhouse_connect.driver.client import Client
from clickhouse_connect.driver.exceptions import ClickHouseError, OperationalError

from quixstreams.sinks.base import BatchingSink, SinkBackpressureError, SinkBatch
from quixstreams.sinks.base.item import SinkItem

from smartai.utils.config import sync_init_config

__all__ = ("ClickHouseSink",)

logger = logging.getLogger(__name__)

_ATTEMPT_BACKOFF = 5
_SINK_BACKOFF = 30
_MAX_ATTEMPTS = 3

# Explicit column order — never rely on dict insertion order matching the table.
_COLUMNS = [
    "topic",
    "partition",
    "offset",
    "timestamp",
    "key",
    "payload",
    "extracted_keys",
    "version",
]


class ClickHouseSink(BatchingSink):
    """
    Quix Streams ClickHouse sink (batching, retry-safe) for clickhouse-connect 1.3.0.

    The target table is created on setup() if absent. Recommended engine:

        ReplacingMergeTree(version) ORDER BY (topic, partition, offset)

    :param host: ClickHouse host
    :param database: database name
    :param table: table name
    :param port: HTTP(S) port (default 8123; 8443 for secure)
    :param add_message_metadata: add __key, __timestamp, __headers to payload
    :param add_topic_metadata: add __topic, __partition, __offset to payload
    :param value_selector: optional final transform applied to the record value
                           before insert; must return a dict
    """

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

        # Overlay values from the data-lake profile, if present.
        self._load_config()

    # ------------------------------------------------------------------ config

    def _load_config(self) -> Optional[dict]:
        """Overlay Data Lake (`dw`) configuration from YAML onto instance attrs."""
        try:
            config = sync_init_config()
        except Exception as e:  # config loading is best-effort
            logger.warning("Could not load config: %s", e)
            return None

        dw = (config or {}).get("dw")
        if not dw:
            logger.warning("Data lake profile ('dw') not found in config file")
            return None

        # Only override when the profile actually supplies a value.
        self._host = dw.get("host") or self._host
        self._port = dw.get("port") or self._port
        self._username = dw.get("user") or self._username
        self._password = dw.get("password") or self._password
        self._database = dw.get("database") or self._database
        return dw

    # ------------------------------------------------------------------ client

    def _get_client(self) -> Client:
        """Lazily create and reuse a long-lived client."""
        if self._client is None:
            self._client = get_client(
                host=self._host,
                port=self._port,
                database=self._database,
                username=self._username,
                password=self._password,
                secure=self._secure,
                settings=self._settings,
            )
        return self._client

    def setup(self) -> None:
        """Called once by Quix Streams before processing starts."""
        client = self._get_client()
        client.query("SELECT 1")
        self._ensure_schema(client)

    def _ensure_schema(self, client: Client) -> None:
        create_sql = f"""
        CREATE TABLE IF NOT EXISTS {self._database}.{self._table} (
            topic String,
            partition UInt32,
            offset UInt64,
            timestamp DateTime64(3, 'UTC'),
            key String,
            payload JSON,
            extracted_keys Array(String),
            version UInt64
        )
        ENGINE = ReplacingMergeTree(version)
        ORDER BY (topic, partition, offset)
        """
        client.command(create_sql)

    # ------------------------------------------------------------------ helpers

    def _add_metadata(
        self, topic: str, partition: int, record: SinkItem, value: Dict[str, Any]
    ) -> Dict[str, Any]:
        if self._add_message_metadata:
            value["__key"] = None if record.key is None else str(record.key)
            value["__timestamp"] = datetime.fromtimestamp(
                record.timestamp / 1000, tz=timezone.utc
            ).isoformat()
            value["__headers"] = dict(record.headers or {})

        if self._add_topic_metadata:
            value["__topic"] = topic
            value["__partition"] = partition
            value["__offset"] = record.offset

        return value

    # ------------------------------------------------------------------ write

    def write(self, batch: SinkBatch) -> None:
        start = time.monotonic()
        min_ts = sys.maxsize
        max_ts = -1

        rows: List[List[Any]] = []

        for record in batch:
            ts = record.timestamp

            payload: Dict[str, Any] = dict(record.value)
            if self._value_selector:
                payload = self._value_selector(payload)

            if self._add_message_metadata or self._add_topic_metadata:
                payload = self._add_metadata(
                    batch.topic, batch.partition, record, payload
                )

            rows.append(
                [
                    batch.topic,
                    batch.partition,
                    record.offset,
                    datetime.fromtimestamp(record.timestamp / 1000, tz=timezone.utc),
                    "" if record.key is None else str(record.key),
                    payload,  # dict inserted directly into JSON column (chc 1.x)
                    list(payload.keys()),
                    record.offset,  # version
                ]
            )

            min_ts = min(min_ts, ts)
            max_ts = max(max_ts, ts)

        if not rows:
            return

        attempts_remaining = _MAX_ATTEMPTS
        while attempts_remaining:
            try:
                self._get_client().insert(
                    table=self._table,
                    data=rows,
                    column_names=_COLUMNS,
                )
            except (ClickHouseError, OperationalError) as e:
                attempts_remaining -= 1
                logger.error("ClickHouse write error: %s", e)
                # Drop a possibly-broken connection so it gets rebuilt.
                self._reset_client()
                if attempts_remaining:
                    logger.error(
                        "Retrying in %ss. Attempts remaining: %s",
                        _ATTEMPT_BACKOFF,
                        attempts_remaining,
                    )
                    time.sleep(_ATTEMPT_BACKOFF)
            else:
                logger.info(
                    "Sent batch to ClickHouse; messages_processed=%s database=%s "
                    "table=%s min_timestamp=%s max_timestamp=%s time_elapsed=%ss",
                    batch.size,
                    self._database,
                    self._table,
                    min_ts,
                    max_ts,
                    round(time.monotonic() - start, 2),
                )
                return

        logger.error(
            "Consecutive ClickHouse write attempts failed; backing off for %ss",
            _SINK_BACKOFF,
        )
        raise SinkBackpressureError(retry_after=_SINK_BACKOFF)

    # ------------------------------------------------------------------ teardown

    def _reset_client(self) -> None:
        if self._client is not None:
            try:
                self._client.close()
            except Exception:
                pass
            self._client = None

    def on_paused(self) -> None:
        # Release the connection while the sink is paused.
        self._reset_client()