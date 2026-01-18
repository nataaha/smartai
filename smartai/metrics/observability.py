import time
from prometheus_client import Counter, Histogram, generate_latest
from fastapi.responses import Response
from fastapi import FastAPI, Request
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

# -----------------------------
# Prometheus metrics
# -----------------------------
MONGO_OPS = Counter("mongo_operations_total", "MongoDB operations", ["operation"])
MONGO_LATENCY = Histogram("mongo_operation_latency_seconds", "MongoDB operation latency", ["operation"])

# -----------------------------
# OpenTelemetry
# -----------------------------
trace.set_tracer_provider(TracerProvider())
trace.get_tracer_provider().add_span_processor(
    BatchSpanProcessor(OTLPSpanExporter())
)
tracer = trace.get_tracer(__name__)

def instrument_app(app: FastAPI):
    FastAPIInstrumentor.instrument_app(app)

    @app.get("/metrics")
    def metrics():
        return Response(generate_latest(), media_type="text/plain")
