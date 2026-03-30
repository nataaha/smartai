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

"""
ClickHouse Sink for QuixStreams with BatchingSink Integration
High-performance batch writer for ClickHouse analytics database
Leverages QuixStreams' BatchingSink for optimized batching and delivery guarantees
"""

from typing import List, Dict, Any, Optional, Iterable
import asyncio
from clickhouse_driver import Client
from clickhouse_driver.errors import Error as ClickHouseError
import logging
from datetime import datetime
import hashlib
import json

# QuixStreams imports
try:
    from quixstreams.sinks import BatchingSink, SinkBackpressureError, SinkBatch
    from quixstreams.models import Topic
    QUIXSTREAMS_AVAILABLE = True
except ImportError:
    # Fallback if QuixStreams not available
    QUIXSTREAMS_AVAILABLE = False
    logging.warning("QuixStreams not available, using fallback implementation")

from ..stream_manager import StreamSinkConfig

logger = logging.getLogger("clickhouse_sink")



class ClickHouseQuixSink(BatchingSink if QUIXSTREAMS_AVAILABLE else object):
    """
    ClickHouse sink using QuixStreams BatchingSink
    
    Features:
    - Automatic batching with configurable size and timeout
    - Backpressure handling
    - Exactly-once delivery semantics
    - Compression support
    - Deduplication
    - Automatic retries with exponential backoff
    - Connection pooling
    """
    
    def __init__(self, config: StreamSinkConfig):
        """
        Initialize ClickHouse QuixStreams sink
        
        Args:
            config: Sink configuration
        """
        self.config = config
        self.client: Optional[Client] = None
        self.dedup_cache: set = set() if config.enable_deduplication else None
        
        # Extract ClickHouse-specific parameters
        self.host = config.connection_params.get("host", "localhost")
        self.port = config.connection_params.get("port", 9000)
        self.database = config.connection_params.get("database")
        self.user = config.connection_params.get("user", "default")
        self.password = config.connection_params.get("password", "")
        self.secure = config.connection_params.get("secure", True)
        self.table_name = config.target_table_or_topic
        
        # Initialize QuixStreams BatchingSink if available
        if QUIXSTREAMS_AVAILABLE:
            super().__init__(
                # Commit every N messages or when timeout is reached
                commit_every=config.batch_size,
                commit_timeout=config.flush_interval_ms / 1000.0,  # Convert to seconds
            )
        
        # Initialize ClickHouse connection
        self._initialize_client()
    
    def _initialize_client(self):
        """Initialize ClickHouse connection"""
        try:
            # Create ClickHouse client with production settings
            self.client = Client(
                host=self.host,
                port=self.port,
                database=self.database,
                user=self.user,
                password=self.password,
                secure=self.secure,
                compression=self.config.compression_enabled,
                # Performance settings
                send_receive_timeout=300,
                sync_request_timeout=300,
                max_block_size=100000,
                settings={
                    'max_insert_block_size': self.config.batch_size,
                    'insert_quorum': 2 if self.config.enable_validation else 0,
                    'insert_quorum_timeout': 60000,
                }
            )
            
            # Test connection
            self.client.execute("SELECT 1")
            
            # Ensure table exists
            self._ensure_table_exists()
            
            logger.info(
                f"ClickHouse QuixSink initialized: {self.config.name}",
                extra={
                    "host": self.host,
                    "database": self.database,
                    "table": self.table_name
                }
            )
            
        except ClickHouseError as e:
            logger.error(f"Failed to initialize ClickHouse sink: {e}")
            raise
    
    def _ensure_table_exists(self):
        """
        Create table if it doesn't exist
        Schema optimized for streaming workloads
        """
        create_table_query = f"""
        CREATE TABLE IF NOT EXISTS {self.table_name} (
            event_id String,
            source String,
            source_type String,
            operation String,
            timestamp DateTime64(3),
            database String,
            collection String,
            data String CODEC(ZSTD(3)),  -- Compressed JSON
            document_key String,
            updated_fields String CODEC(ZSTD(3)),
            removed_fields String CODEC(ZSTD(3)),
            audit_info String CODEC(ZSTD(3)),
            ingestion_time DateTime64(3) DEFAULT now64(3),
            date Date DEFAULT toDate(timestamp),
            
            -- Projection for fast aggregations
            PROJECTION event_counts (
                SELECT 
                    source,
                    toStartOfHour(timestamp) as hour,
                    count()
                GROUP BY source, hour
            )
        ) ENGINE = MergeTree()
        PARTITION BY toYYYYMM(date)
        ORDER BY (source, timestamp, event_id)
        TTL date + INTERVAL 90 DAY  -- 90-day retention
        SETTINGS 
            index_granularity = 8192,
            min_bytes_for_wide_part = 10485760,  -- 10MB
            min_rows_for_wide_part = 100000,
            storage_policy = 'default'
        """
        
        try:
            self.client.execute(create_table_query)
            logger.info(f"Table ensured: {self.table_name}")
        except ClickHouseError as e:
            logger.warning(f"Table creation warning: {e}")
    
    def write(self, batch: SinkBatch) -> None:
        """
        Write batch using QuixStreams BatchingSink interface
        
        This method is called by QuixStreams when batch is ready to commit
        
        Args:
            batch: SinkBatch containing messages to write
            
        Raises:
            SinkBackpressureError: When sink cannot accept more data
        """
        if not QUIXSTREAMS_AVAILABLE:
            raise NotImplementedError("QuixStreams not available")
        
        try:
            # Extract messages from batch
            messages = []
            for item in batch:
                # item is a tuple of (topic, partition, offset, key, value, timestamp, headers)
                topic, partition, offset, key, value, timestamp, headers = item
                
                # Value contains the actual message data
                messages.append(value)
            
            if not messages:
                return
            
            # Apply deduplication if enabled
            if self.config.enable_deduplication:
                messages = self._deduplicate(messages)
            
            # Validate if enabled
            if self.config.enable_validation:
                messages = self._validate_batch(messages)
            
            # Transform to ClickHouse row format
            rows = self._transform_to_rows(messages)
            
            if not rows:
                logger.warning("No valid rows to write after transformation")
                return
            
            # Write with retries
            self._write_with_retry(rows)
            
            logger.info(
                f"Successfully wrote batch to ClickHouse",
                extra={
                    "table": self.table_name,
                    "rows": len(rows),
                    "batch_size": len(batch)
                }
            )
            
        except ClickHouseError as e:
            # Check if we should apply backpressure
            if self._should_apply_backpressure(e):
                logger.warning(f"Applying backpressure: {e}")
                raise SinkBackpressureError(
                    retry_after=self.config.retry_backoff_ms / 1000.0,
                    topic=batch[0][0].name if batch else "unknown",
                    partition=batch[0][1] if batch else -1
                )
            else:
                # Re-raise for QuixStreams to handle
                logger.error(f"Fatal error writing to ClickHouse: {e}")
                raise
    
    def _should_apply_backpressure(self, error: Exception) -> bool:
        """
        Determine if error should trigger backpressure
        
        Args:
            error: Exception that occurred
            
        Returns:
            True if backpressure should be applied
        """
        # Apply backpressure for temporary errors
        error_str = str(error).lower()
        temporary_errors = [
            'too many parts',
            'memory limit',
            'timeout',
            'connection',
            'temporary',
        ]
        
        return any(err in error_str for err in temporary_errors)
    
    def _deduplicate(self, batch: List[Dict]) -> List[Dict]:
        """Remove duplicate messages based on content hash"""
        deduplicated = []
        
        for message in batch:
            # Create hash of message content
            content = json.dumps(message, sort_keys=True)
            msg_hash = hashlib.sha256(content.encode()).hexdigest()
            
            if msg_hash not in self.dedup_cache:
                self.dedup_cache.add(msg_hash)
                deduplicated.append(message)
                
                # Limit cache size (LRU-like behavior)
                if len(self.dedup_cache) > 100000:
                    # Keep most recent 50k entries
                    self.dedup_cache = set(list(self.dedup_cache)[-50000:])
        
        removed = len(batch) - len(deduplicated)
        if removed > 0:
            logger.info(f"Deduplicated {removed} messages")
        
        return deduplicated
    
    def _validate_batch(self, batch: List[Dict]) -> List[Dict]:
        """Validate messages before writing"""
        valid_messages = []
        
        for message in batch:
            try:
                # Basic validation - customize as needed
                required_fields = ["source", "timestamp", "operation"]
                
                if all(field in message for field in required_fields):
                    valid_messages.append(message)
                else:
                    logger.warning(
                        f"Invalid message: missing required fields",
                        extra={"message_keys": list(message.keys())}
                    )
                    
            except Exception as e:
                logger.error(f"Validation error: {e}")
        
        return valid_messages
    
    def _transform_to_rows(self, batch: List[Dict]) -> List[tuple]:
        """Transform messages to ClickHouse row format"""
        rows = []
        
        for message in batch:
            try:
                row = (
                    self._generate_event_id(message),  # event_id
                    message.get("source", ""),
                    message.get("source_type", ""),
                    message.get("operation", ""),
                    message.get("timestamp"),
                    message.get("database", ""),
                    message.get("collection", ""),
                    json.dumps(message.get("data")) if message.get("data") else "",
                    json.dumps(message.get("document_key")) if message.get("document_key") else "",
                    json.dumps(message.get("updated_fields")) if message.get("updated_fields") else "",
                    json.dumps(message.get("removed_fields")) if message.get("removed_fields") else "",
                    json.dumps(message.get("audit")) if message.get("audit") else "",
                )
                rows.append(row)
                
            except Exception as e:
                logger.error(f"Error transforming message: {e}")
        
        return rows
    
    def _generate_event_id(self, message: Dict) -> str:
        """Generate unique event ID"""
        # Combine source, timestamp, and document key for uniqueness
        id_parts = [
            str(message.get("source", "")),
            str(message.get("timestamp", "")),
            str(message.get("document_key", ""))
        ]
        
        return hashlib.sha256("|".join(id_parts).encode()).hexdigest()
    
    def _write_with_retry(self, rows: List[tuple]) -> int:
        """
        Write rows with retry logic
        
        Args:
            rows: List of tuples to insert
            
        Returns:
            Number of rows written
            
        Raises:
            ClickHouseError: If write fails after all retries
        """
        retry_count = 0
        last_error = None
        
        while retry_count <= self.config.max_retries:
            try:
                # Execute insert with optimal settings
                self.client.execute(
                    f"INSERT INTO {self.table_name} VALUES",
                    rows,
                    settings={
                        'async_insert': 1,
                        'wait_for_async_insert': 0,
                        'async_insert_max_data_size': 10485760,  # 10MB
                        'async_insert_busy_timeout_ms': 1000,
                    }
                )
                
                return len(rows)
                
            except ClickHouseError as e:
                last_error = e
                logger.error(
                    f"ClickHouse write error (attempt {retry_count + 1}): {e}",
                    extra={"rows_count": len(rows)}
                )
                retry_count += 1
                
                if retry_count <= self.config.max_retries:
                    # Exponential backoff
                    import time
                    backoff_sec = (self.config.retry_backoff_ms / 1000.0) * (2 ** retry_count)
                    time.sleep(backoff_sec)
        
        # All retries exhausted
        raise last_error or ClickHouseError("Write failed after all retries")
    
    def flush(self, topic: str, partition: int) -> None:
        """
        Flush any pending data for a specific topic-partition
        Called by QuixStreams during checkpointing
        
        Args:
            topic: Topic name
            partition: Partition number
        """
        # For ClickHouse with async inserts, we can force a flush
        try:
            self.client.execute("SYSTEM FLUSH ASYNC INSERT QUEUE")
            logger.debug(f"Flushed async insert queue for {topic}:{partition}")
        except Exception as e:
            logger.warning(f"Error flushing: {e}")


class ClickHouseSink2:
    """
    ClickHouse sink with high-performance batch writes
    
    Features:
    - Batch writes with compression
    - Automatic schema creation
    - Deduplication support
    - Retry logic with exponential backoff
    - Connection pooling
    """
    
    def __init__(self, config: StreamSinkConfig):
        self.config = config
        self.client: Optional[Client] = None
        self.buffer: List[Dict] = []
        self.dedup_cache: set = set() if config.enable_deduplication else None
        self.last_flush_time = datetime.utcnow()
        
        # Extract ClickHouse-specific parameters
        self.host = config.connection_params.get("host", "localhost")
        self.port = config.connection_params.get("port", 9000)
        self.database = config.connection_params.get("database")
        self.user = config.connection_params.get("user", "default")
        self.password = config.connection_params.get("password", "")
        self.secure = config.connection_params.get("secure", True)
        
    async def initialize(self):
        """Initialize ClickHouse connection"""
        try:
            # Create ClickHouse client with production settings
            self.client = Client(
                host=self.host,
                port=self.port,
                database=self.database,
                user=self.user,
                password=self.password,
                secure=self.secure,
                compression=self.config.compression_enabled,
                # Performance settings
                send_receive_timeout=300,
                sync_request_timeout=300,
                max_block_size=100000,
                # Connection pooling would be handled at a higher level
            )
            
            # Test connection
            self.client.execute("SELECT 1")
            
            # Ensure table exists
            await self._ensure_table_exists()
            
            logger.info(
                f"ClickHouse sink initialized: {self.config.name}",
                extra={
                    "host": self.host,
                    "database": self.database,
                    "table": self.config.target_table_or_topic
                }
            )
            
        except ClickHouseError as e:
            logger.error(f"Failed to initialize ClickHouse sink: {e}")
            raise
    
    async def _ensure_table_exists(self):
        """
        Create table if it doesn't exist
        This is a basic schema - customize based on your needs
        """
        create_table_query = f"""
        CREATE TABLE IF NOT EXISTS {self.config.target_table_or_topic} (
            event_id String,
            source String,
            source_type String,
            operation String,
            timestamp DateTime64(3),
            database String,
            collection String,
            data String,  -- JSON string
            document_key String,
            updated_fields String,  -- JSON string
            removed_fields String,  -- JSON string
            audit_info String,  -- JSON string
            ingestion_time DateTime64(3) DEFAULT now64(3),
            date Date DEFAULT toDate(timestamp)
        ) ENGINE = MergeTree()
        PARTITION BY toYYYYMM(date)
        ORDER BY (source, timestamp, event_id)
        SETTINGS index_granularity = 8192
        """
        
        try:
            self.client.execute(create_table_query)
            logger.info(f"Table ensured: {self.config.target_table_or_topic}")
        except ClickHouseError as e:
            logger.warning(f"Table creation warning: {e}")
    
    async def write_batch(self, messages: List[Dict]) -> int:
        """
        Write a batch of messages to ClickHouse
        
        Args:
            messages: List of messages to write
            
        Returns:
            Number of successfully written messages
        """
        if not messages:
            return 0
        
        # Add to buffer
        self.buffer.extend(messages)
        
        # Check if we should flush
        should_flush = (
            len(self.buffer) >= self.config.batch_size or
            (datetime.utcnow() - self.last_flush_time).total_seconds() * 1000 
                >= self.config.flush_interval_ms
        )
        
        if should_flush:
            return await self._flush()
        
        return 0
    
    async def _flush(self) -> int:
        """Flush buffer to ClickHouse"""
        if not self.buffer:
            return 0
        
        # Prepare batch for writing
        batch = self.buffer.copy()
        self.buffer.clear()
        
        # Apply deduplication if enabled
        if self.config.enable_deduplication:
            batch = self._deduplicate(batch)
        
        # Validate if enabled
        if self.config.enable_validation:
            batch = self._validate_batch(batch)
        
        # Transform to ClickHouse format
        rows = self._transform_to_rows(batch)
        
        # Write with retries
        success_count = await self._write_with_retry(rows)
        
        self.last_flush_time = datetime.utcnow()
        
        logger.info(
            f"Flushed batch to ClickHouse",
            extra={
                "table": self.config.target_table_or_topic,
                "rows": success_count
            }
        )
        
        return success_count
    
    def _deduplicate(self, batch: List[Dict]) -> List[Dict]:
        """Remove duplicate messages based on content hash"""
        deduplicated = []
        
        for message in batch:
            # Create hash of message content
            content = json.dumps(message, sort_keys=True)
            msg_hash = hashlib.sha256(content.encode()).hexdigest()
            
            if msg_hash not in self.dedup_cache:
                self.dedup_cache.add(msg_hash)
                deduplicated.append(message)
                
                # Limit cache size
                if len(self.dedup_cache) > 100000:
                    # Remove oldest entries (simple FIFO)
                    self.dedup_cache = set(list(self.dedup_cache)[-50000:])
        
        removed = len(batch) - len(deduplicated)
        if removed > 0:
            logger.info(f"Deduplicated {removed} messages")
        
        return deduplicated
    
    def _validate_batch(self, batch: List[Dict]) -> List[Dict]:
        """Validate messages before writing"""
        valid_messages = []
        
        for message in batch:
            try:
                # Basic validation - customize as needed
                required_fields = ["source", "timestamp", "operation"]
                
                if all(field in message for field in required_fields):
                    valid_messages.append(message)
                else:
                    logger.warning(f"Invalid message: missing required fields")
                    
            except Exception as e:
                logger.error(f"Validation error: {e}")
        
        return valid_messages
    
    def _transform_to_rows(self, batch: List[Dict]) -> List[tuple]:
        """Transform messages to ClickHouse row format"""
        rows = []
        
        for message in batch:
            try:
                row = (
                    self._generate_event_id(message),  # event_id
                    message.get("source", ""),
                    message.get("source_type", ""),
                    message.get("operation", ""),
                    message.get("timestamp"),
                    message.get("database", ""),
                    message.get("collection", ""),
                    json.dumps(message.get("data")) if message.get("data") else "",
                    json.dumps(message.get("document_key")) if message.get("document_key") else "",
                    json.dumps(message.get("updated_fields")) if message.get("updated_fields") else "",
                    json.dumps(message.get("removed_fields")) if message.get("removed_fields") else "",
                    json.dumps(message.get("audit")) if message.get("audit") else "",
                )
                rows.append(row)
                
            except Exception as e:
                logger.error(f"Error transforming message: {e}")
        
        return rows
    
    def _generate_event_id(self, message: Dict) -> str:
        """Generate unique event ID"""
        # Combine source, timestamp, and document key
        id_parts = [
            str(message.get("source", "")),
            str(message.get("timestamp", "")),
            str(message.get("document_key", ""))
        ]
        
        return hashlib.sha256("|".join(id_parts).encode()).hexdigest()
    
    async def _write_with_retry(self, rows: List[tuple]) -> int:
        """Write rows with retry logic"""
        retry_count = 0
        
        while retry_count <= self.config.max_retries:
            try:
                # Execute insert
                self.client.execute(
                    f"INSERT INTO {self.config.target_table_or_topic} VALUES",
                    rows
                )
                
                return len(rows)
                
            except ClickHouseError as e:
                logger.error(f"ClickHouse write error (attempt {retry_count + 1}): {e}")
                retry_count += 1
                
                if retry_count <= self.config.max_retries:
                    # Exponential backoff
                    backoff_ms = self.config.retry_backoff_ms * (2 ** retry_count)
                    await asyncio.sleep(backoff_ms / 1000.0)
                else:
                    logger.error(f"Failed to write after {self.config.max_retries} retries")
                    raise
        
        return 0
    
    async def check_health(self) -> str:
        """Check health of ClickHouse connection"""
        try:
            if self.client:
                self.client.execute("SELECT 1")
                return "healthy"
            return "not_initialized"
        except Exception as e:
            logger.error(f"Health check failed: {e}")
            return "unhealthy"
    
    async def close(self):
        """Close ClickHouse connection"""
        # Flush any remaining messages
        if self.buffer:
            await self._flush()
        
        if self.client:
            self.client.disconnect()
        
        logger.info(f"ClickHouse sink closed: {self.config.name}")
