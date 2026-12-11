"""OpenTelemetry (OTLP) ingestion: traces (with errors inbox, service registry and auto-detected deployments), metrics and logs."""

import base64
import hashlib
import json
import uuid
from datetime import datetime, timedelta, timezone

from google.protobuf import json_format
from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import ExportLogsServiceRequest
from opentelemetry.proto.collector.metrics.v1.metrics_service_pb2 import ExportMetricsServiceRequest
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest
from sqlalchemy import case, func, insert
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from .config import get_settings
from .db import utcnow
from .incidents import _norm
from .models import ApmService, AppMetricPoint, Deployment, ErrorGroup, LogLine, Span

MAX_SPANS = 20_000
MAX_ATTRS = 64
MAX_POINTS = 20_000
MAX_LOGS = 10_000
INTERNAL, SERVER, CLIENT, PRODUCER, CONSUMER = 1, 2, 3, 4, 5
CACHE_SYSTEMS = {"redis", "memcached", "valkey", "hazelcast"}
STATUS_ERROR = 2


class BadPayload(ValueError):
    pass


def _hexfix(obj):
    """OTLP/JSON encodes ids as hex; protobuf's JSON parser expects base64 for bytes fields."""
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if k in ("traceId", "spanId", "parentSpanId", "trace_id", "span_id", "parent_span_id") and isinstance(v, str):
                try:
                    v = base64.b64encode(bytes.fromhex(v)).decode() if v else ""
                except ValueError:
                    raise BadPayload(f"{k} must be hex")
            else:
                v = _hexfix(v)
            out[k] = v
        return out
    if isinstance(obj, list):
        return [_hexfix(x) for x in obj]
    return obj


def parse(body: bytes, content_type: str, cls=ExportTraceServiceRequest):
    req = cls()
    try:
        if "json" in content_type:
            json_format.ParseDict(_hexfix(json.loads(body)), req, ignore_unknown_fields=True)
        else:
            req.ParseFromString(body)
    except BadPayload:
        raise
    except Exception as exc:
        raise BadPayload(f"Could not decode OTLP payload: {type(exc).__name__}") from exc
    return req


def _value(v):
    which = v.WhichOneof("value")
    if which in (None, "kvlist_value"):
        return None if which is None else {kv.key: _value(kv.value) for kv in v.kvlist_value.values[:MAX_ATTRS]}
    if which == "array_value":
        return [_value(x) for x in v.array_value.values[:50]]
    if which == "bytes_value":
        return v.bytes_value.hex()[:200]
    val = getattr(v, which)
    return val[:1000] if isinstance(val, str) else val


def _attrs(kvs) -> dict:
    return {kv.key[:100]: _value(kv.value) for kv in list(kvs)[:MAX_ATTRS]}


def _ts(nanos: int) -> datetime:
    return datetime.fromtimestamp(nanos / 1e9, tz=timezone.utc)


def _first(a: dict, *keys):
    for k in keys:
        if a.get(k) not in (None, ""):
            return a[k]
    return None


def _int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def categorize(kind: int, a: dict, is_root: bool) -> tuple[str, str | None]:
    """Layer of a span (for time breakdown) and what it talks to (for externals and the service map)."""
    dbs = a.get("db.system") or a.get("db.system.name")
    if dbs:
        peer = _first(a, "peer.service", "server.address", "net.peer.name", "db.namespace", "db.name") or dbs
        return ("cache" if str(dbs).lower() in CACHE_SYSTEMS else "db"), f"{dbs}:{peer}" if peer != dbs else str(dbs)
    if a.get("messaging.system"):
        return "messaging", str(_first(a, "messaging.destination.name", "messaging.destination", "messaging.system"))
    if kind in (CLIENT, PRODUCER):
        peer = _first(a, "peer.service", "server.address", "net.peer.name", "http.host")
        if peer is None and (url := _first(a, "url.full", "http.url")):
            peer = str(url).split("://", 1)[-1].split("/", 1)[0].split("@")[-1]
        return ("external" if kind == CLIENT else "messaging"), (str(peer) if peer else None)
    if kind in (SERVER, CONSUMER) or is_root:
        return "web", None
    return "internal", None


def fingerprint(service: str, exc_type: str, message: str) -> str:
    return hashlib.sha256(f"{service}\x00{exc_type}\x00{_norm(message)}".encode()).hexdigest()


def ingest(db: Session, org_id, req: ExportTraceServiceRequest) -> dict:
    now = utcnow()
    oldest = now - timedelta(days=get_settings().span_retention_days)
    newest = now + timedelta(hours=1)
    rows, rejected = [], 0
    errors: dict[str, dict] = {}
    services: dict[str, dict] = {}
    for rs in req.resource_spans:
        res = _attrs(rs.resource.attributes)
        service = str(res.get("service.name") or "unknown_service")[:120]
        version = str(res["service.version"])[:64] if res.get("service.version") else None
        host = str(_first(res, "host.name", "k8s.pod.name", "container.id") or "")[:255] or None
        sv = services.setdefault(service, {"version": None, "language": None, "sdk": None, "env": None, "last": None})
        sv["version"] = version or sv["version"]
        sv["language"] = str(res.get("telemetry.sdk.language") or "")[:32] or sv["language"]
        sdk = " ".join(str(res[k]) for k in ("telemetry.sdk.name", "telemetry.sdk.version") if res.get(k))
        sv["sdk"] = sdk[:64] or sv["sdk"]
        sv["env"] = str(_first(res, "deployment.environment.name", "deployment.environment") or "")[:64] or sv["env"]
        for ss in rs.scope_spans:
            for sp in ss.spans:
                if len(rows) >= MAX_SPANS:
                    rejected += 1
                    continue
                if len(sp.trace_id) != 16 or len(sp.span_id) != 8 or not sp.start_time_unix_nano:
                    rejected += 1
                    continue
                start = _ts(sp.start_time_unix_nano)
                if start < oldest or start > newest:
                    rejected += 1
                    continue
                a = _attrs(sp.attributes)
                dur = max(0.0, (sp.end_time_unix_nano - sp.start_time_unix_nano) / 1e6) if sp.end_time_unix_nano else 0.0
                status = _int(_first(a, "http.response.status_code", "http.status_code"))
                is_error = sp.status.code == STATUS_ERROR or (sp.kind == SERVER and status is not None and status >= 500)
                route = _first(a, "http.route", "url.path", "http.target")
                db_stmt = _first(a, "db.query.text", "db.statement")
                trace_id = sp.trace_id.hex()
                events = []
                for e in list(sp.events)[:20]:
                    ea = _attrs(e.attributes)
                    events.append({"name": e.name[:100], "ts": _ts(e.time_unix_nano).isoformat() if e.time_unix_nano else None, "attributes": ea})
                    if e.name == "exception":
                        et = str(ea.get("exception.type") or "Exception")[:255]
                        msg = str(ea.get("exception.message") or "")[:1000]
                        fp = fingerprint(service, et, msg)
                        g = errors.setdefault(fp, {"service": service, "exc_type": et, "message": msg, "stacktrace": None, "route": None,
                                                    "count": 0, "first": start, "last": start, "trace": trace_id})
                        g["count"] += 1
                        g["stacktrace"] = g["stacktrace"] or (str(ea.get("exception.stacktrace"))[:20000] if ea.get("exception.stacktrace") else None)
                        g["route"] = g["route"] or (str(route)[:300] if route else None)
                        if start >= g["last"]:
                            g["last"], g["trace"] = start, trace_id
                        g["first"] = min(g["first"], start)
                parent = sp.parent_span_id.hex() if sp.parent_span_id else None
                is_root = parent is None or sp.kind in (SERVER, CONSUMER)
                category, peer = categorize(int(sp.kind), a, is_root)
                if sv["last"] is None or start > sv["last"]:
                    sv["last"] = start
                rows.append({
                    "organization_id": org_id, "trace_id": trace_id, "span_id": sp.span_id.hex(), "parent_span_id": parent,
                    "service": service, "name": (sp.name or "span")[:300], "kind": int(sp.kind),
                    "is_root": is_root, "start_ts": start, "category": category, "peer": peer[:255] if peer else None,
                    "service_version": version, "host_name": host, "duration_ms": round(dur, 3),
                    "error": is_error, "status_message": (sp.status.message or None) and sp.status.message[:500],
                    "http_method": (str(_first(a, "http.request.method", "http.method") or "")[:16] or None),
                    "http_route": str(route)[:300] if route else None, "http_status": status,
                    "db_system": (str(a.get("db.system") or a.get("db.system.name") or "")[:32] or None),
                    "db_statement": str(db_stmt)[:2000] if db_stmt else None,
                    "attributes": {**{f"resource.{k}": v for k, v in res.items() if k != "service.name"}, **a} or None,
                    "events": events or None,
                })
    for i in range(0, len(rows), 2000):
        db.execute(insert(Span), rows[i : i + 2000])
    deployments = register_services(db, org_id, services)
    for fp, g in errors.items():
        stmt = pg_insert(ErrorGroup).values(
            organization_id=org_id, fingerprint=fp, service=g["service"], exc_type=g["exc_type"], message=g["message"], stacktrace=g["stacktrace"],
            route=g["route"], count=g["count"], first_seen_at=g["first"], last_seen_at=g["last"], last_trace_id=g["trace"], status="open",
        )
        ex = stmt.excluded
        db.execute(stmt.on_conflict_do_update(
            index_elements=[ErrorGroup.organization_id, ErrorGroup.fingerprint],
            set_={
                "count": ErrorGroup.count + ex.count,
                "last_seen_at": func.greatest(ErrorGroup.last_seen_at, ex.last_seen_at),
                "first_seen_at": func.least(ErrorGroup.first_seen_at, ex.first_seen_at),
                "last_trace_id": case((ex.last_seen_at >= ErrorGroup.last_seen_at, ex.last_trace_id), else_=ErrorGroup.last_trace_id),
                "stacktrace": func.coalesce(ex.stacktrace, ErrorGroup.stacktrace),
                "route": func.coalesce(ErrorGroup.route, ex.route),
                # a resolved error that happens again is a regression: reopen it; ignored stays ignored
                "status": case((ErrorGroup.status == "resolved", "open"), else_=ErrorGroup.status),
                "resolved_at": case((ErrorGroup.status == "resolved", None), else_=ErrorGroup.resolved_at),
            },
        ))
    db.commit()
    return {"accepted": len(rows), "rejected": rejected, "error_groups": len(errors), "deployments": deployments}


def register_services(db: Session, org_id, services: dict[str, dict]) -> int:
    """Keep the service registry current; a new service.version is recorded as an automatic deployment marker."""
    n = 0
    for name, sv in services.items():
        if sv["last"] is None:
            continue
        row = db.query(ApmService).filter(ApmService.organization_id == org_id, ApmService.name == name).with_for_update().one_or_none()
        if row is None:
            if db.query(ApmService).filter(ApmService.organization_id == org_id).count() >= 500:
                continue
            # concurrent exports may register the same service: insert-if-absent, then lock the row
            db.execute(pg_insert(ApmService).values(id=uuid.uuid4(), organization_id=org_id, name=name, version=sv["version"], last_seen_at=sv["last"],
                                                    apdex_t_ms=500.0).on_conflict_do_nothing(index_elements=["organization_id", "name"]))
            row = db.query(ApmService).filter(ApmService.organization_id == org_id, ApmService.name == name).with_for_update().one()
        if sv["version"] and row.version and sv["version"] != row.version and sv["last"] >= row.last_seen_at - timedelta(minutes=5):
            row.version = sv["version"]
            # rolling deploys interleave old and new versions: one marker per version per day
            if db.query(Deployment.id).filter(Deployment.organization_id == org_id, Deployment.service == name, Deployment.version == sv["version"],
                                              Deployment.ts >= sv["last"] - timedelta(hours=24)).first() is not None:
                continue
            db.add(Deployment(organization_id=org_id, service=name, version=sv["version"], source="auto", ts=sv["last"],
                              description="new service.version seen in traces"))
            n += 1
        elif sv["version"] and not row.version:
            row.version = sv["version"]
        row.language = sv["language"] or row.language
        row.sdk = sv["sdk"] or row.sdk
        row.environment = sv["env"] or row.environment
        if sv["last"] > row.last_seen_at:
            row.last_seen_at = sv["last"]
    db.flush()
    return n


# ---------------------------------------------------------------- OTLP metrics


def ingest_metrics(db: Session, org_id, req: ExportMetricsServiceRequest) -> dict:
    now = utcnow()
    oldest = now - timedelta(days=get_settings().metric_retention_days)
    rows, rejected = [], 0

    def add(service, inst, m, kind, dp, value):
        nonlocal rejected
        if len(rows) >= MAX_POINTS:
            rejected += 1
            return
        t = _ts(dp.time_unix_nano) if dp.time_unix_nano else now
        if t < oldest or t > now + timedelta(hours=1) or value is None or value != value:  # NaN check
            rejected += 1
            return
        attrs = _attrs(dp.attributes)
        if inst:
            attrs["_instance"] = inst  # keeps cumulative counters of each process apart
        attrs = attrs or None
        rows.append({"organization_id": org_id, "service": service, "name": m.name[:200], "unit": (m.unit or None) and m.unit[:32], "kind": kind,
                     "ts": t, "value": float(value), "attributes": attrs})

    for rm in req.resource_metrics:
        res = _attrs(rm.resource.attributes)
        service = str(res.get("service.name") or "unknown_service")[:120]
        inst = str(_first(res, "service.instance.id", "host.name", "container.id", "process.pid") or "")[:120]
        for sm in rm.scope_metrics:
            for m in sm.metrics:
                which = m.WhichOneof("data")
                if which in ("gauge", "sum"):
                    kind = which
                    if which == "sum" and m.sum.is_monotonic:
                        # counters: charts show their rate; cumulative ones are differenced per series
                        kind = "delta" if m.sum.aggregation_temporality == 1 else "counter"
                    for dp in getattr(m, which).data_points:
                        v = dp.as_double if dp.WhichOneof("value") == "as_double" else dp.as_int
                        add(service, inst, m, kind, dp, v)
                elif which in ("histogram", "exponential_histogram"):
                    for dp in getattr(m, which).data_points:
                        if dp.count:
                            add(service, inst, m, "histogram", dp, dp.sum / dp.count)  # mean per export interval
                elif which == "summary":
                    for dp in m.summary.data_points:
                        if dp.count:
                            add(service, inst, m, "histogram", dp, dp.sum / dp.count)
    for i in range(0, len(rows), 2000):
        db.execute(insert(AppMetricPoint), rows[i : i + 2000])
    db.commit()
    return {"accepted": len(rows), "rejected": rejected}


# ---------------------------------------------------------------- OTLP logs


def _severity(n: int, text: str) -> str | None:
    if n >= 17 or text.upper() in ("ERROR", "FATAL", "CRITICAL"):
        return "error"
    if n >= 13 or text.upper().startswith("WARN"):
        return "warn"
    if n >= 9 or text.upper() == "INFO":
        return "info"
    if n >= 1:
        return "debug"
    return None


def ingest_logs(db: Session, org_id, req: ExportLogsServiceRequest) -> dict:
    now = utcnow()
    oldest = now - timedelta(days=get_settings().log_retention_days)
    rows, rejected = [], 0
    for rl in req.resource_logs:
        res = _attrs(rl.resource.attributes)
        service = str(res.get("service.name") or "unknown_service")[:120]
        for sl in rl.scope_logs:
            for lr in sl.log_records:
                if len(rows) >= MAX_LOGS:
                    rejected += 1
                    continue
                nanos = lr.time_unix_nano or lr.observed_time_unix_nano
                t = _ts(nanos) if nanos else now
                if t < oldest or t > now + timedelta(hours=1):
                    rejected += 1
                    continue
                body = _value(lr.body)
                msg = body if isinstance(body, str) else json.dumps(body, default=str)
                attrs = _attrs(lr.attributes)
                if attrs.get("exception.type"):
                    msg = f"{msg} [{attrs.get('exception.type')}: {attrs.get('exception.message') or ''}]"
                rows.append({"organization_id": org_id, "server_id": None, "container_id": None, "ts": min(t, now), "stream": "stdout",
                             "level": _severity(int(lr.severity_number), lr.severity_text or ""), "message": (msg or "")[:2000].replace("\x00", ""),
                             "trace_id": lr.trace_id.hex() if len(lr.trace_id) == 16 else None, "span_id": lr.span_id.hex() if len(lr.span_id) == 8 else None,
                             "service": service})
    for i in range(0, len(rows), 2000):
        db.execute(insert(LogLine), rows[i : i + 2000])
    db.commit()
    return {"accepted": len(rows), "rejected": rejected}
