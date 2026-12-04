"""OpenTelemetry (OTLP/HTTP) trace ingestion: maps spans to rows and groups exceptions into the Errors inbox."""

import base64
import hashlib
import json
from datetime import datetime, timedelta, timezone

from google.protobuf import json_format
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest
from sqlalchemy import case, func, insert
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from .config import get_settings
from .db import utcnow
from .incidents import _norm
from .models import ErrorGroup, Span

MAX_SPANS = 20_000
MAX_ATTRS = 64
SERVER, CONSUMER = 2, 5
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


def parse(body: bytes, content_type: str) -> ExportTraceServiceRequest:
    req = ExportTraceServiceRequest()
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


def fingerprint(service: str, exc_type: str, message: str) -> str:
    return hashlib.sha256(f"{service}\x00{exc_type}\x00{_norm(message)}".encode()).hexdigest()


def ingest(db: Session, org_id, req: ExportTraceServiceRequest) -> dict:
    now = utcnow()
    oldest = now - timedelta(days=get_settings().span_retention_days)
    newest = now + timedelta(hours=1)
    rows, rejected = [], 0
    errors: dict[str, dict] = {}
    for rs in req.resource_spans:
        res = _attrs(rs.resource.attributes)
        service = str(res.get("service.name") or "unknown_service")[:120]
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
                rows.append({
                    "organization_id": org_id, "trace_id": trace_id, "span_id": sp.span_id.hex(), "parent_span_id": parent,
                    "service": service, "name": (sp.name or "span")[:300], "kind": int(sp.kind),
                    "is_root": parent is None or sp.kind in (SERVER, CONSUMER), "start_ts": start, "duration_ms": round(dur, 3),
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
    return {"accepted": len(rows), "rejected": rejected, "error_groups": len(errors)}
