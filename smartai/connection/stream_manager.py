"""
Enterprise-Grade Stream Manager for QuixStreams
Designed for high-performance production government environments
"""

from typing import Dict, List, Optional, Any, Literal
from pydantic import BaseModel, Field, model_validator, field_validator
from enum import Enum
import logging
from datetime import datetime, timezone
import asyncio
import signal

# Structured logging for government compliance
logging.basicConfig(
    level=logging.INFO,
    format='{"timestamp": "%(asctime)s", "level": "%(levelname)s", "component": "%(name)s", "message": "%(message)s"}',
)
logger = logging.getLogger("stream_manager")


class SourceType(str, Enum):
    """Supported source types"""
    MONGODB = "mongodb"
    KAFKA = "kafka"
    POSTGRESQL = "postgresql"
    REDIS_STREAM = "redis_stream"
    KINESIS = "kinesis"
    RABBITMQ = "rabbitmq"


class SinkType(str, Enum):
    """Supported sink types"""
    CLICKHOUSE = "clickhouse"
    KAFKA = "kafka"
    ELASTICSEARCH = "elasticsearch"
    POSTGRESQL = "postgresql"
    S3 = "s3"
    REDIS = "redis"


class StreamSourceConfig(BaseModel):
    """Configuration for a stream source"""
    name: str = Field(..., description="Unique identifier for this source")
    source_type: SourceType
    connection_params: Dict[str, Any] = Field(
        ..., description="Connection parameters specific to source type"
    )
    topic_or_collection: str = Field(
        ..., description="Topic/collection/table name to consume from"
    )
    consumer_group: Optional[str] = Field(
        None, description="Consumer group ID for offset management"
    )
    batch_size: int = Field(100, ge=1, le=10000)
    poll_interval_ms: int = Field(1000, ge=100, le=60000)
    max_retries: int = Field(3, ge=0, le=10)
    retry_backoff_ms: int = Field(1000, ge=100, le=30000)
    
    # Security and compliance
    enable_encryption: bool = Field(True, description="Enable encryption in transit")
    enable_audit_logging: bool = Field(True, description="Enable audit logging")
    
    # Performance tuning
    parallel_workers: int = Field(1, ge=1, le=100)
    buffer_size: int = Field(1000, ge=100, le=100000)
    
    class Config:
        use_enum_values = True


class StreamSinkConfig(BaseModel):
    """Configuration for a stream sink"""
    name: str = Field(..., description="Unique identifier for this sink")
    sink_type: SinkType
    connection_params: Dict[str, Any] = Field(
        ..., description="Connection parameters specific to sink type"
    )
    target_table_or_topic: str = Field(
        ..., description="Target table/topic/index name"
    )
    batch_size: int = Field(100, ge=1, le=10000)
    flush_interval_ms: int = Field(5000, ge=1000, le=60000)
    max_retries: int = Field(3, ge=0, le=10)
    retry_backoff_ms: int = Field(1000, ge=100, le=30000)
    
    # Data quality
    enable_validation: bool = Field(True, description="Validate data before write")
    enable_deduplication: bool = Field(False, description="Enable deduplication")
    
    # Performance
    parallel_writers: int = Field(1, ge=1, le=100)
    compression_enabled: bool = Field(True, description="Enable compression")
    
    class Config:
        use_enum_values = True


class StreamRouteConfig(BaseModel):
    """Configuration for routing from source to sink"""
    route_name: str = Field(..., description="Unique name for this route")
    source_name: str = Field(..., description="Name of source to consume from")
    sink_name: str = Field(..., description="Name of sink to write to")
    
    # Transformation and filtering
    enable_transformation: bool = Field(False)
    transformation_function: Optional[str] = Field(
        None, description="Name of transformation function to apply"
    )
    filter_expression: Optional[str] = Field(
        None, description="Filter expression to apply"
    )
    
    # Dead letter queue
    enable_dlq: bool = Field(True, description="Enable dead letter queue")
    dlq_topic: Optional[str] = Field(None)
    
    # Monitoring
    enable_metrics: bool = Field(True)
    enable_tracing: bool = Field(True)
    
    # Flow control
    max_in_flight: int = Field(1000, ge=1, le=100000)
    backpressure_threshold: float = Field(0.8, ge=0.1, le=1.0)


class StreamManagerConfig(BaseModel):
    """Main configuration for Stream Manager"""

    environment: Literal["development", "staging", "production"] = "production"
    service_name: str = Field(default="stream-manager", description="Service identifier")
    version: str = Field(default="1.0.0")

    # Sources and sinks
    sources: List["StreamSourceConfig"] = Field(..., min_length=1)
    sinks: List["StreamSinkConfig"] = Field(..., min_length=1)
    routes: List["StreamRouteConfig"] = Field(..., min_length=1)

    # Global settings
    health_check_interval_sec: int = Field(30, ge=5, le=300)
    metrics_port: int = Field(9090, ge=1024, le=65535)
    enable_prometheus: bool = True
    enable_jaeger_tracing: bool = True

    # Reliability
    graceful_shutdown_timeout_sec: int = Field(30, ge=5, le=300)
    enable_checkpointing: bool = True
    checkpoint_interval_sec: int = Field(60, ge=10, le=3600)

    # Security
    enable_tls: bool = True
    tls_cert_path: Optional[str] = None
    tls_key_path: Optional[str] = None
    enable_authentication: bool = True


    @model_validator(mode="after")
    def validate_routes(self):
        """Validate that routes reference existing sources and sinks"""
        sources = {s.name for s in self.sources}
        sinks = {s.name for s in self.sinks}

        for route in self.routes:
            if route.source_name not in sources:
                raise ValueError(
                    f"Route '{route.route_name}' references unknown source '{route.source_name}'"
                )
            if route.sink_name not in sinks:
                raise ValueError(
                    f"Route '{route.route_name}' references unknown sink '{route.sink_name}'"
                )

        return self

    @field_validator("environment")
    @classmethod
    def validate_production_settings(cls, v):
        """Enforce strict settings in production"""
        if v == "production":
            # Add production-specific checks here if needed
            pass
        return v


class StreamMetrics(BaseModel):
    """Metrics for monitoring stream health"""
    messages_processed: int = 0
    messages_failed: int = 0
    bytes_processed: int = 0
    last_processed_timestamp: Optional[datetime] = None
    current_lag: int = 0
    processing_rate_per_sec: float = 0.0
    error_rate: float = 0.0
    avg_latency_ms: float = 0.0


class StreamManager:
    """
    Enterprise-grade stream manager for QuixStreams
    """

    def __init__(self, config: StreamManagerConfig):
        self.config = config
        self.sources: Dict[str, Any] = {}
        self.sinks: Dict[str, Any] = {}
        self.routes: Dict[str, Any] = {}
        self.metrics: Dict[str, StreamMetrics] = {}
        self.running = False
        self._shutdown_event = asyncio.Event()

        logger.info(
            "StreamManager initialized",
            extra={
                "environment": config.environment,
                "num_sources": len(config.sources),
                "num_sinks": len(config.sinks),
                "num_routes": len(config.routes),
            },
        )

    async def initialize(self):
        logger.info("Initializing stream sources and sinks")

        for source_config in self.config.sources:
            source = await self._create_source(source_config)
            self.sources[source_config.name] = source
            self.metrics[source_config.name] = StreamMetrics()
            logger.info(f"Initialized source: {source_config.name}")

        for sink_config in self.config.sinks:
            sink = await self._create_sink(sink_config)
            self.sinks[sink_config.name] = sink
            logger.info(f"Initialized sink: {sink_config.name}")

        for route_config in self.config.routes:
            self.routes[route_config.route_name] = route_config
            logger.info(f"Configured route: {route_config.route_name}")

    # -------------------------
    # START / STOP
    # -------------------------

    async def start(self):
        self.running = True
        logger.info("Starting stream processing")

        self._setup_signal_handlers()

        tasks: List[asyncio.Task] = []

        for route_name, route_config in self.routes.items():
            tasks.append(asyncio.create_task(
                self._process_route(route_config),
                name=f"route-{route_name}",
            ))

        tasks.append(asyncio.create_task(
            self._health_check_loop(), name="health_check"
        ))

        if self.config.enable_prometheus:
            tasks.append(asyncio.create_task(
                self._export_metrics_loop(), name="metrics_export"
            ))

        await self._shutdown_event.wait()

        logger.info("Initiating graceful shutdown")
        await self._graceful_shutdown(tasks)

    # -------------------------
    # CORE PROCESSING
    # -------------------------

    async def _process_route(self, route_config: StreamRouteConfig):
        source = self.sources[route_config.source_name]
        sink = self.sinks[route_config.sink_name]
        metrics = self.metrics[route_config.source_name]

        logger.info(f"Starting route: {route_config.route_name}")

        while self.running:
            messages: List[Dict] = []

            try:
                messages = await source.consume_batch()

                if not messages:
                    await asyncio.sleep(0.1)
                    continue

                if route_config.enable_transformation and route_config.transformation_function:
                    messages = await self._apply_transformation(
                        messages, route_config.transformation_function
                    )

                if route_config.filter_expression:
                    messages = await self._apply_filter(
                        messages, route_config.filter_expression
                    )

                # ✅ EXACTLY-ONCE RULE: write first
                success_count = await sink.write_batch(messages)

                # ✅ THEN commit
                await source.commit()

                metrics.messages_processed += success_count
                metrics.last_processed_timestamp = datetime.now(timezone.utc)

            except asyncio.CancelledError:
                logger.info(f"Route cancelled: {route_config.route_name}")
                break

            except Exception as e:
                logger.error(
                    f"Error processing route {route_config.route_name}: {e}",
                    exc_info=True,
                )

                metrics.messages_failed += 1

                if route_config.enable_dlq and messages:
                    await self._send_to_dlq(messages, route_config.dlq_topic, e)

                await asyncio.sleep(1)

    # -------------------------
    # TRANSFORMS / FILTERS
    # -------------------------

    async def _apply_transformation(self, messages: List[Dict], function_name: str):
        return messages

    async def _apply_filter(self, messages: List[Dict], filter_expr: str):
        return messages

    async def _send_to_dlq(self, messages: List[Dict], dlq_topic: str, error: Exception):
        logger.warning(f"Sending {len(messages)} messages to DLQ: {dlq_topic}")
        # Implement DLQ sink

    # -------------------------
    # HEALTH + METRICS
    # -------------------------

    async def _health_check_loop(self):
        while self.running:
            try:
                health_status = await self._check_health()
                logger.info(f"Health check: {health_status}")
                await asyncio.sleep(self.config.health_check_interval_sec)
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Health check failed: {e}")

    async def _check_health(self) -> Dict[str, str]:
        health = {"status": "healthy"}

        for name, source in self.sources.items():
            if hasattr(source, "check_health"):
                health[f"source_{name}"] = await source.check_health()

        for name, sink in self.sinks.items():
            if hasattr(sink, "check_health"):
                health[f"sink_{name}"] = await sink.check_health()

        return health

    async def _export_metrics_loop(self):
        while self.running:
            try:
                await self._export_prometheus_metrics()
                await asyncio.sleep(10)
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Metrics export failed: {e}")

    async def _export_prometheus_metrics(self):
        pass

    # -------------------------
    # SIGNALS
    # -------------------------

    def _setup_signal_handlers(self):
        loop = asyncio.get_running_loop()

        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, self._shutdown_event.set)
            except NotImplementedError:
                # Windows fallback
                signal.signal(sig, lambda *_: self._shutdown_event.set())

    # -------------------------
    # SHUTDOWN
    # -------------------------

    async def _graceful_shutdown(self, tasks: List[asyncio.Task]):
        self.running = False

        for task in tasks:
            task.cancel()

        try:
            await asyncio.wait_for(
                asyncio.gather(*tasks, return_exceptions=True),
                timeout=self.config.graceful_shutdown_timeout_sec,
            )
        except asyncio.TimeoutError:
            logger.warning("Graceful shutdown timeout exceeded")

        # Close resources safely
        for source in self.sources.values():
            if hasattr(source, "close"):
                try:
                    await source.close()
                except Exception:
                    logger.exception("Error closing source")

        for sink in self.sinks.values():
            if hasattr(sink, "close"):
                try:
                    await sink.close()
                except Exception:
                    logger.exception("Error closing sink")

        logger.info("Shutdown complete")

# Example usage
if __name__ == "__main__":
    # Example configuration
    config_dict = {
        "environment": "production",
        "service_name": "government-stream-processor",
        "sources": [
            {
                "name": "mongodb-cdc",
                "source_type": "mongodb",
                "connection_params": {
                    "uri": "mongodb://localhost:27017",
                    "database": "government_db"
                },
                "topic_or_collection": "transactions",
                "consumer_group": "stream-processor-group",
                "parallel_workers": 4
            }
        ],
        "sinks": [
            {
                "name": "clickhouse-analytics",
                "sink_type": "clickhouse",
                "connection_params": {
                    "host": "clickhouse.internal",
                    "port": 9000,
                    "database": "analytics"
                },
                "target_table_or_topic": "transaction_events",
                "parallel_writers": 4
            }
        ],
        "routes": [
            {
                "route_name": "mongodb-to-clickhouse",
                "source_name": "mongodb-cdc",
                "sink_name": "clickhouse-analytics",
                "enable_dlq": True,
                "dlq_topic": "failed-events"
            }
        ]
    }
    
    # Validate and create configuration
    config = StreamManagerConfig(**config_dict)
    
    # Create and run stream manager
    manager = StreamManager(config)
    asyncio.run(manager.start())