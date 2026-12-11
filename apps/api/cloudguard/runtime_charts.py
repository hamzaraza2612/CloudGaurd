"""Runtime charts for an APM service, built from the OTLP metrics it sends.

OpenTelemetry SDKs and auto-instrumentation report process and runtime metrics
(CPU time, memory, GC, threads, exceptions) under names that differ by language
and by semantic-convention version. Each chart below lists the names it
understands; the first one the service actually sends is used.

Counters arrive as running totals, so they are shown as a rate: each series
(attribute set and process instance) is differenced on its own, and a drop is
read as a restart.
"""

from collections import defaultdict
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import AppMetricPoint

EPOCH = datetime(2000, 1, 1, tzinfo=timezone.utc)
MAX_ROWS = 200_000

# (label, [(metric name, scale, split attributes)], combine across series: sum|avg)
# A label of None means "use the split value"; "{}" in a label is replaced by it.
CHARTS: list[dict] = [
    {"key": "cpu", "title": "CPU usage (% of one core)", "unit": "%", "series": [
        ("CPU", [("process.cpu.time", 100, ()), ("process.runtime.cpython.cpu_time", 100, ()), ("process.runtime.go.cpu.time", 100, ()),
                 ("jvm.cpu.recent_utilization", 100, ()), ("process.cpu.utilization", 100, ())], "sum")]},
    {"key": "memory", "title": "Memory", "unit": "B", "series": [
        ("Process memory (RSS)", [("process.memory.usage", 1, ()), ("process.runtime.cpython.memory", 1, ("type",))], "sum"),
        ("GC committed", [("dotnet.gc.last_collection.memory.committed_size", 1, ()), ("process.runtime.dotnet.gc.committed_memory.size", 1, ())], "sum"),
        ("JVM {}", [("jvm.memory.used", 1, ("jvm.memory.type", "type"))], "sum"),
        ("V8 heap used", [("v8js.memory.heap.used", 1, ()), ("nodejs.memory.heap.used", 1, ())], "sum"),
        ("Go heap", [("go.memory.used", 1, ()), ("process.runtime.go.mem.heap_alloc", 1, ())], "sum")]},
    {"key": "heap", "title": "GC heap by generation", "unit": "B", "series": [
        (None, [("dotnet.gc.last_collection.heap.size", 1, ("gc.heap.generation",)), ("process.runtime.dotnet.gc.heap.size", 1, ("generation",))], "sum")]},
    {"key": "gc", "title": "GC collections per minute", "unit": "", "series": [
        (None, [("dotnet.gc.collections", 60, ("gc.heap.generation",)), ("process.runtime.dotnet.gc.collections.count", 60, ("generation",)),
                ("process.runtime.cpython.gc_count", 60, ("count",)), ("process.runtime.go.gc.count", 60, ())], "sum")]},
    {"key": "gc_time", "title": "Time paused in GC (%)", "unit": "%", "series": [
        ("GC pause", [("dotnet.gc.pause.time", 100, ()), ("process.runtime.dotnet.gc.duration", 100 / 1e9, ())], "avg")]},
    {"key": "alloc", "title": "Allocation rate", "unit": "B/s", "series": [
        ("Allocated", [("dotnet.gc.heap.total_allocated", 1, ()), ("process.runtime.dotnet.gc.allocations.size", 1, ())], "sum")]},
    {"key": "threads", "title": "Threads", "unit": "", "series": [
        ("Thread pool threads", [("dotnet.thread_pool.thread.count", 1, ()), ("process.runtime.dotnet.thread_pool.threads.count", 1, ())], "sum"),
        ("Thread pool queue", [("dotnet.thread_pool.queue.length", 1, ()), ("process.runtime.dotnet.thread_pool.queue.length", 1, ())], "sum"),
        ("Threads", [("process.thread.count", 1, ()), ("jvm.thread.count", 1, ()), ("process.runtime.cpython.thread_count", 1, ())], "sum"),
        ("Goroutines", [("go.goroutine.count", 1, ()), ("process.runtime.go.goroutines", 1, ())], "sum")]},
    {"key": "exceptions", "title": "Exceptions per minute", "unit": "", "series": [
        ("Exceptions", [("dotnet.exceptions", 60, ()), ("process.runtime.dotnet.exceptions.count", 60, ())], "sum")]},
    {"key": "contention", "title": "Lock contentions per minute", "unit": "", "series": [
        ("Contentions", [("dotnet.monitor.lock_contentions", 60, ()), ("process.runtime.dotnet.monitor.lock_contention.count", 60, ())], "sum")]},
    {"key": "active", "title": "Active requests and connections", "unit": "", "series": [
        ("Active requests", [("http.server.active_requests", 1, ())], "sum"),
        ("Open connections", [("kestrel.active_connections", 1, ())], "sum")]},
    {"key": "eventloop", "title": "Event loop delay p99", "unit": "ms", "series": [
        ("p99", [("nodejs.eventloop.delay.p99", 1000, ())], "avg")]},
]

CHARTED = {n for c in CHARTS for _l, names, _c in c["series"] for n, _s, _a in names}


def _bucket(ts: datetime, size: int) -> datetime:
    return EPOCH + timedelta(seconds=(int((ts - EPOCH).total_seconds()) // size) * size)


def _split_value(attrs: dict, keys: tuple) -> str:
    for k in keys:
        if attrs.get(k) not in (None, ""):
            return str(attrs[k])
    return ""


def series(db: Session, org_id, service: str, name: str, start: datetime, bucket: int, scale: float = 1, split: tuple = (),
           combine: str = "sum") -> dict[str, list[dict]]:
    """One metric as {split value: [{t, v}]}: gauges averaged per bucket, counters as a rate per second (times `scale`)."""
    rows = db.execute(
        select(AppMetricPoint.ts, AppMetricPoint.value, AppMetricPoint.kind, AppMetricPoint.attributes)
        .where(AppMetricPoint.organization_id == org_id, AppMetricPoint.service == service, AppMetricPoint.name == name,
               AppMetricPoint.ts >= start - timedelta(seconds=bucket * 2))
        .order_by(AppMetricPoint.ts).limit(MAX_ROWS)
    ).all()
    # per bucket, per split value, per series: values to average
    acc: dict = defaultdict(lambda: defaultdict(lambda: defaultdict(list)))
    prev: dict = {}
    for ts, value, kind, attrs in rows:
        attrs = attrs or {}
        sid = tuple(sorted((k, str(v)) for k, v in attrs.items()))
        sv = _split_value(attrs, split)
        if kind == "counter":
            p = prev.get(sid)
            prev[sid] = (ts, value)
            if p is None or ts <= p[0]:
                continue
            dt = (ts - p[0]).total_seconds()
            v = (value - p[1]) / dt if value >= p[1] else value / dt  # a drop means the process restarted
        elif kind == "delta":
            p = prev.get(sid)
            prev[sid] = (ts, value)
            if p is None or ts <= p[0]:
                continue
            v = value / (ts - p[0]).total_seconds()
        else:
            v = value
        if ts < start:
            continue
        acc[_bucket(ts, bucket)][sv][sid].append(v)
    out: dict[str, list[dict]] = defaultdict(list)
    for b in sorted(acc):
        for sv, per_series in acc[b].items():
            means = [sum(vs) / len(vs) for vs in per_series.values()]
            v = sum(means) if combine == "sum" else sum(means) / len(means)
            out[sv].append({"t": b, "v": round(v * scale, 4)})
    return dict(out)


def charts(db: Session, org_id, service: str, start: datetime, bucket: int, available: set[str]) -> list[dict]:
    result = []
    for c in CHARTS:
        lines = []
        for label, names, combine in c["series"]:
            hit = next(((n, s, a) for n, s, a in names if n in available), None)
            if not hit:
                continue
            n, s, a = hit
            for sv, pts in sorted(series(db, org_id, service, n, start, bucket, s, a, combine).items()):
                name = label.replace("{}", sv).strip() if label else (sv or n)
                if label and sv and "{}" not in label:
                    name = f"{label} {sv}"
                lines.append({"name": name or n, "metric": n, "points": pts})
        if lines:
            result.append({"key": c["key"], "title": c["title"], "unit": c["unit"], "series": lines})
    return result
