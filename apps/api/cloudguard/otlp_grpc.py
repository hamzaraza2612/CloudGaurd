"""OTLP/gRPC receiver (traces, metrics, logs) on port 4317, for SDKs whose default exporter is gRPC (.NET, Go, Java agent).

nginx terminates TLS on 4317 and forwards plain HTTP/2 here. Auth is the same ingest key as OTLP/HTTP, sent as gRPC
metadata: `authorization: Bearer cgk_...` (OTEL_EXPORTER_OTLP_HEADERS=Authorization=Bearer cgk_...).
Run with: python -m cloudguard.otlp_grpc
"""

import logging
import signal
import threading
from concurrent import futures

import grpc
from fastapi import HTTPException
from opentelemetry.proto.collector.logs.v1 import logs_service_pb2, logs_service_pb2_grpc
from opentelemetry.proto.collector.metrics.v1 import metrics_service_pb2, metrics_service_pb2_grpc
from opentelemetry.proto.collector.trace.v1 import trace_service_pb2, trace_service_pb2_grpc

from . import apm, ratelimit
from .config import get_settings
from .db import session_factory
from .logging_setup import setup_logging
from .routers.apm import _authenticate

log = logging.getLogger("cloudguard.otlp_grpc")


def _org(context) -> object:
    md = dict(context.invocation_metadata())
    auth = md.get("authorization", "")
    raw = auth[7:].strip() if auth.lower().startswith("bearer ") else md.get("x-cloudguard-key", "").strip()
    if not raw.startswith("cgk_"):
        context.abort(grpc.StatusCode.UNAUTHENTICATED, "Missing or invalid ingest key")
    try:
        org_id = _authenticate(raw)
    except HTTPException:
        context.abort(grpc.StatusCode.UNAUTHENTICATED, "Missing or invalid ingest key")
    if not ratelimit.hit(f"otlp:{org_id}", get_settings().rl_otlp_per_minute):
        context.abort(grpc.StatusCode.RESOURCE_EXHAUSTED, "Too many requests")
    return org_id


def _run(fn, org_id, req) -> dict:
    db = session_factory()()
    try:
        return fn(db, org_id, req)
    finally:
        db.close()


class Traces(trace_service_pb2_grpc.TraceServiceServicer):
    def Export(self, request, context):
        r = _run(apm.ingest, _org(context), request)
        resp = trace_service_pb2.ExportTraceServiceResponse()
        if r["rejected"]:
            resp.partial_success.rejected_spans = r["rejected"]
        return resp


class Metrics(metrics_service_pb2_grpc.MetricsServiceServicer):
    def Export(self, request, context):
        r = _run(apm.ingest_metrics, _org(context), request)
        resp = metrics_service_pb2.ExportMetricsServiceResponse()
        if r["rejected"]:
            resp.partial_success.rejected_data_points = r["rejected"]
        return resp


class Logs(logs_service_pb2_grpc.LogsServiceServicer):
    def Export(self, request, context):
        r = _run(apm.ingest_logs, _org(context), request)
        resp = logs_service_pb2.ExportLogsServiceResponse()
        if r["rejected"]:
            resp.partial_success.rejected_log_records = r["rejected"]
        return resp


def build_server(address: str = "0.0.0.0:4317") -> tuple[grpc.Server, int]:
    limit = get_settings().otlp_max_body_bytes * 4  # gRPC messages arrive decompressed
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=8), maximum_concurrent_rpcs=64,
                         options=[("grpc.max_receive_message_length", limit), ("grpc.max_send_message_length", 1 << 20)])
    trace_service_pb2_grpc.add_TraceServiceServicer_to_server(Traces(), server)
    metrics_service_pb2_grpc.add_MetricsServiceServicer_to_server(Metrics(), server)
    logs_service_pb2_grpc.add_LogsServiceServicer_to_server(Logs(), server)
    port = server.add_insecure_port(address)
    return server, port


def main() -> None:
    setup_logging()
    server, port = build_server()
    server.start()
    log.info("OTLP gRPC receiver listening", extra={"port": port})
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    stop.wait()
    server.stop(grace=10).wait()


if __name__ == "__main__":
    main()
