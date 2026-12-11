"""APM: ingest keys, the OTLP/HTTP trace receiver, and the services / traces / errors read API."""

import asyncio
import json
import re
import uuid
import zlib
from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse
from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import ExportLogsServiceRequest, ExportLogsServiceResponse
from opentelemetry.proto.collector.metrics.v1.metrics_service_pb2 import ExportMetricsServiceRequest, ExportMetricsServiceResponse
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest, ExportTraceServiceResponse
from pydantic import BaseModel, Field
from sqlalchemy import Float, Text, and_, case, cast, func, literal, select, update
from sqlalchemy.orm import aliased
from sqlalchemy.orm import Session

from .. import apm, audit, ratelimit, runtime_charts
from ..config import get_settings
from ..db import get_db, session_factory, utcnow
from ..deps import OrgCtx, not_found, org_ctx, require
from ..models import ApmService, AppMetricPoint, Container, Deployment, ErrorGroup, IngestKey, LogLine, Span
from ..security import new_token, token_hash

router = APIRouter(tags=["apm"])
WINDOWS = (5, 10, 15, 60, 180, 360, 720, 1440, 4320, 10080)


class IngestKeyIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    kind: Literal["server", "browser"] = "server"
    allowed_origins: list[str] = Field(default_factory=list, max_length=20)


class ErrorPatch(BaseModel):
    status: Literal["open", "resolved", "ignored"]


class ServiceSettingsIn(BaseModel):
    apdex_t_ms: float = Field(ge=10, le=60000)


class DeploymentIn(BaseModel):
    service: str = Field(min_length=1, max_length=120)
    version: str = Field(min_length=1, max_length=64)
    description: str | None = Field(default=None, max_length=500)
    revision: str | None = Field(default=None, max_length=64)
    deployed_by: str | None = Field(default=None, max_length=120)
    ts: datetime | None = None


def _key_out(k: IngestKey) -> dict:
    return {"id": str(k.id), "name": k.name, "prefix": k.prefix, "kind": k.kind, "allowed_origins": k.allowed_origins or [], "created_at": k.created_at,
            "last_used_at": k.last_used_at, "revoked": k.revoked_at is not None}


@router.get("/api/v1/ingest-keys")
def list_keys(ctx: OrgCtx = Depends(require("admin")), db: Session = Depends(get_db)):
    keys = db.scalars(select(IngestKey).where(IngestKey.organization_id == ctx.org_id).order_by(IngestKey.created_at.desc())).all()
    base = get_settings().public_url.rstrip("/")
    host = base.split("://", 1)[-1].split("/", 1)[0].rsplit(":", 1)[0] if "]" not in base else base.split("://", 1)[-1].split("]")[0] + "]"
    return {"items": [_key_out(k) for k in keys], "endpoint": base + "/v1/traces", "base_url": base, "grpc_endpoint": f"https://{host}:{get_settings().otlp_grpc_port}"}


@router.post("/api/v1/ingest-keys", status_code=201)
def create_key(body: IngestKeyIn, request: Request, ctx: OrgCtx = Depends(require("admin")), db: Session = Depends(get_db)):
    ratelimit.enforce(request, "ingest-key", 20, str(ctx.org_id))
    if db.scalar(select(func.count()).select_from(IngestKey).where(IngestKey.organization_id == ctx.org_id, IngestKey.revoked_at.is_(None))) >= 50:
        raise HTTPException(status_code=400, detail="Too many active ingest keys. Revoke unused keys first.")
    origins = []
    for o in body.allowed_origins:
        o = o.strip().lower().rstrip("/")
        if not re.fullmatch(r"(https?://)?(\*\.)?[a-z0-9.-]+(:\d+)?", o):
            raise HTTPException(status_code=422, detail=f"Invalid origin '{o}' (use https://shop.example.com or *.example.com)")
        origins.append(o)
    # Browser keys are embedded in web pages, so they are public and can only write RUM events.
    raw = new_token("cgb_" if body.kind == "browser" else "cgk_")
    k = IngestKey(organization_id=ctx.org_id, name=body.name.strip(), prefix=raw[:12], key_hash=token_hash(raw), created_by=ctx.user.id,
                  kind=body.kind, allowed_origins=origins or None)
    db.add(k)
    db.flush()
    audit.record(db, "ingest_key.created", request=request, org_id=ctx.org_id, actor_id=ctx.user.id, resource_type="ingest_key", resource_id=k.id, meta={"name": k.name})
    db.commit()
    return {**_key_out(k), "key": raw}  # shown once


@router.delete("/api/v1/ingest-keys/{key_id}")
def revoke_key(key_id: uuid.UUID, request: Request, ctx: OrgCtx = Depends(require("admin")), db: Session = Depends(get_db)):
    k = db.scalar(select(IngestKey).where(IngestKey.id == key_id, IngestKey.organization_id == ctx.org_id))
    if k is None:
        raise not_found("Ingest key")
    if k.revoked_at is None:
        k.revoked_at = utcnow()
        audit.record(db, "ingest_key.revoked", request=request, org_id=ctx.org_id, actor_id=ctx.user.id, resource_type="ingest_key", resource_id=k.id)
        db.commit()
    return {"ok": True}


# ---------------------------------------------------------------- OTLP/HTTP receiver


def _raw_key(request: Request) -> str:
    auth = request.headers.get("authorization", "")
    raw = auth[7:].strip() if auth.lower().startswith("bearer ") else request.headers.get("x-cloudguard-key", "").strip()
    if not raw.startswith("cgk_"):
        raise HTTPException(status_code=401, detail="Missing or invalid ingest key")
    return raw


async def _read_body(request: Request, limit: int) -> bytes:
    if int(request.headers.get("content-length") or 0) > limit:
        raise HTTPException(status_code=413, detail="Payload too large")
    buf = bytearray()
    async for chunk in request.stream():
        buf += chunk
        if len(buf) > limit:
            raise HTTPException(status_code=413, detail="Payload too large")
    enc = request.headers.get("content-encoding", "").lower()
    if enc in ("gzip", "deflate"):
        d = zlib.decompressobj(16 + zlib.MAX_WBITS if enc == "gzip" else zlib.MAX_WBITS)
        try:
            out = d.decompress(bytes(buf), limit * 4)
        except zlib.error:
            raise HTTPException(status_code=400, detail="Invalid compressed body")
        if d.unconsumed_tail:
            raise HTTPException(status_code=413, detail="Payload too large")
        return out
    if enc not in ("", "identity"):
        raise HTTPException(status_code=415, detail="Unsupported content-encoding")
    return bytes(buf)


def _authenticate(raw: str) -> uuid.UUID:
    db = session_factory()()
    try:
        k = db.scalar(select(IngestKey).where(IngestKey.key_hash == token_hash(raw), IngestKey.revoked_at.is_(None), IngestKey.kind == "server"))
        if k is None:
            raise HTTPException(status_code=401, detail="Missing or invalid ingest key")
        now = utcnow()
        if k.last_used_at is None or now - k.last_used_at > timedelta(minutes=1):
            db.execute(update(IngestKey).where(IngestKey.id == k.id).values(last_used_at=now))
            db.commit()
        return k.organization_id
    finally:
        db.close()


def _ingest(org_id, req, fn=None) -> dict:
    db = session_factory()()
    try:
        return (fn or apm.ingest)(db, org_id, req)
    finally:
        db.close()


SIGNALS = {
    "traces": (ExportTraceServiceRequest, ExportTraceServiceResponse, apm.ingest, "rejected_spans"),
    "metrics": (ExportMetricsServiceRequest, ExportMetricsServiceResponse, apm.ingest_metrics, "rejected_data_points"),
    "logs": (ExportLogsServiceRequest, ExportLogsServiceResponse, apm.ingest_logs, "rejected_log_records"),
}


async def _otlp(request: Request, signal: str):
    s = get_settings()
    req_cls, resp_cls, fn, rejected_field = SIGNALS[signal]
    raw = _raw_key(request)
    org_id = await run_in_threadpool(_authenticate, raw)
    if not ratelimit.hit(f"otlp:{org_id}", s.rl_otlp_per_minute):
        raise HTTPException(status_code=429, detail="Too many requests", headers={"Retry-After": "30"})
    ctype = request.headers.get("content-type", "application/x-protobuf").lower()
    if "protobuf" not in ctype and "json" not in ctype:
        raise HTTPException(status_code=415, detail="Use application/x-protobuf or application/json")
    body = await _read_body(request, s.otlp_max_body_bytes)
    try:
        req = apm.parse(body, ctype, req_cls)
    except apm.BadPayload as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    result = await run_in_threadpool(_ingest, org_id, req, fn)
    resp = resp_cls()
    if result["rejected"]:
        setattr(resp.partial_success, rejected_field, result["rejected"])
        resp.partial_success.error_message = "Some items were outside the retention window, malformed, or over the per-request limit"
    if "json" in ctype:
        from google.protobuf import json_format

        return Response(json_format.MessageToJson(resp), media_type="application/json")
    return Response(resp.SerializeToString(), media_type="application/x-protobuf")


@router.post("/v1/traces", include_in_schema=False)
@router.post("/api/v1/otlp/v1/traces")
async def otlp_traces(request: Request):
    """OTLP/HTTP traces (protobuf or JSON, optional gzip). Auth: `Authorization: Bearer cgk_...` or `x-cloudguard-key`."""
    return await _otlp(request, "traces")


@router.post("/v1/metrics", include_in_schema=False)
@router.post("/api/v1/otlp/v1/metrics")
async def otlp_metrics(request: Request):
    """OTLP/HTTP metrics: gauges and sums are stored as-is, histograms as the mean per export."""
    return await _otlp(request, "metrics")


@router.post("/v1/logs", include_in_schema=False)
@router.post("/api/v1/otlp/v1/logs")
async def otlp_logs(request: Request):
    """OTLP/HTTP logs; records carrying trace_id appear in the trace view (logs in context)."""
    return await _otlp(request, "logs")


def _deploy_out(d: Deployment) -> dict:
    return {"id": str(d.id), "service": d.service, "version": d.version, "description": d.description, "revision": d.revision,
            "deployed_by": d.deployed_by, "source": d.source, "ts": d.ts}


def _record_deployment(db: Session, org_id, body: DeploymentIn) -> Deployment:
    now = utcnow()
    t = body.ts if body.ts and body.ts.tzinfo else now
    d = Deployment(organization_id=org_id, service=body.service.strip(), version=body.version.strip(), description=body.description, revision=body.revision,
                   deployed_by=body.deployed_by, source="api", ts=min(t, now))
    db.add(d)
    svc = db.scalar(select(ApmService).where(ApmService.organization_id == org_id, ApmService.name == d.service))
    if svc is not None:
        svc.version = d.version  # so the next traces with this version do not add a second, automatic marker
    db.commit()
    return d


@router.post("/v1/deployments", status_code=201, include_in_schema=False)
@router.post("/api/v1/otlp/v1/deployments", status_code=201)
async def ingest_deployment(body: DeploymentIn, request: Request):
    """Deployment marker from CI/CD with the ingest key: `curl -H 'Authorization: Bearer cgk_...' -d '{"service":"api","version":"1.4.2"}'`."""
    org_id = await run_in_threadpool(_authenticate, _raw_key(request))
    if not ratelimit.hit(f"deploy:{org_id}", 60):
        raise HTTPException(status_code=429, detail="Too many requests")

    def go():
        db = session_factory()()
        try:
            return _deploy_out(_record_deployment(db, org_id, body))
        finally:
            db.close()

    return await run_in_threadpool(go)


@router.post("/api/v1/apm/deployments", status_code=201)
def create_deployment(body: DeploymentIn, request: Request, ctx: OrgCtx = Depends(require("operator")), db: Session = Depends(get_db)):
    d = _record_deployment(db, ctx.org_id, body)
    audit.record(db, "deployment.recorded", request=request, org_id=ctx.org_id, actor_id=ctx.user.id, resource_type="deployment", resource_id=d.id)
    db.commit()
    return _deploy_out(d)


@router.get("/api/v1/apm/deployments")
def list_deployments(service: str | None = None, minutes: int = 10080, ctx: OrgCtx = Depends(org_ctx), db: Session = Depends(get_db)):
    start, _, _ = _window(minutes)
    q = select(Deployment).where(Deployment.organization_id == ctx.org_id, Deployment.ts >= start)
    if service:
        q = q.where(Deployment.service == service)
    return {"items": [_deploy_out(d) for d in db.scalars(q.order_by(Deployment.ts.desc()).limit(200))]}


# ---------------------------------------------------------------- read API


def _window(minutes: int) -> tuple[datetime, datetime, int]:
    if minutes not in WINDOWS:
        raise HTTPException(status_code=422, detail=f"minutes must be one of {WINDOWS}")
    end = utcnow()
    # about 60 buckets per window; 10-second buckets for the live (5 and 10 minute) views
    return end - timedelta(minutes=minutes), end, max(10, minutes)


def _stats_cols():
    return (
        func.count().label("requests"),
        func.count().filter(Span.error.is_(True)).label("errors"),
        func.percentile_cont(0.5).within_group(Span.duration_ms).label("p50"),
        func.percentile_cont(0.95).within_group(Span.duration_ms).label("p95"),
        func.avg(Span.duration_ms).label("avg"),
    )


def _apdex_cols(t_ms):
    """Apdex: satisfied <= T, tolerating <= 4T, errors and slower requests are frustrated."""
    ok = Span.error.is_(False)
    return (
        func.count().filter(ok, Span.duration_ms <= t_ms).label("satisfied"),
        func.count().filter(ok, Span.duration_ms > t_ms, Span.duration_ms <= 4 * t_ms).label("tolerating"),
    )


def _apdex(r) -> float | None:
    return round((r.satisfied + r.tolerating / 2) / r.requests, 2) if r.requests else None


def _stats(r, minutes) -> dict:
    return {"requests": r.requests, "errors": r.errors, "error_rate": round(100 * r.errors / r.requests, 2) if r.requests else 0.0,
            "throughput_rpm": round(r.requests / minutes, 2), "p50_ms": round(r.p50 or 0, 1), "p95_ms": round(r.p95 or 0, 1), "avg_ms": round(r.avg or 0, 1)}


@router.get("/api/v1/apm/services")
def services(minutes: int = 60, ctx: OrgCtx = Depends(org_ctx), db: Session = Depends(get_db)):
    start, end, _ = _window(minutes)
    t = func.coalesce(ApmService.apdex_t_ms, literal(500.0, Float))
    rows = db.execute(select(Span.service, *_stats_cols(), *_apdex_cols(t), func.max(Span.start_ts).label("last_seen"),
                             func.max(ApmService.language).label("language"), func.max(ApmService.version).label("version"),
                             func.max(ApmService.environment).label("environment"))
                      .outerjoin(ApmService, and_(ApmService.organization_id == Span.organization_id, ApmService.name == Span.service))
                      .where(Span.organization_id == ctx.org_id, Span.is_root.is_(True), Span.start_ts >= start).group_by(Span.service).order_by(Span.service)).all()
    open_errors = dict(db.execute(select(ErrorGroup.service, func.count()).where(ErrorGroup.organization_id == ctx.org_id, ErrorGroup.status == "open")
                                  .group_by(ErrorGroup.service)).all())
    has_any = db.scalar(select(Span.id).where(Span.organization_id == ctx.org_id).limit(1)) is not None
    # small trend per service: requests and average duration per bucket (12 buckets across the window)
    step = max(10, minutes * 60 // 12)
    b = func.date_bin(timedelta(seconds=step), Span.start_ts, datetime(2000, 1, 1, tzinfo=timezone.utc)).label("b")
    trend: dict[str, dict] = {}
    for svc, bt, n, avg in db.execute(select(Span.service, b, func.count(), func.avg(Span.duration_ms))
                                      .where(Span.organization_id == ctx.org_id, Span.is_root.is_(True), Span.start_ts >= start)
                                      .group_by(Span.service, b)).all():
        trend.setdefault(svc, {})[bt] = (n, avg)
    first = datetime(2000, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=((start - datetime(2000, 1, 1, tzinfo=timezone.utc)).total_seconds() // step) * step)
    slots = [first + timedelta(seconds=step * i) for i in range(int((end - first).total_seconds() // step) + 1)]

    def spark(svc):
        t = trend.get(svc, {})
        return {"rpm": [round(t[x][0] * 60 / step, 2) if x in t else 0 for x in slots], "avg_ms": [round(t[x][1], 1) if x in t else None for x in slots]}

    items = [{"service": r.service, **_stats(r, minutes), "apdex": _apdex(r), "last_seen": r.last_seen, "open_errors": open_errors.get(r.service, 0),
              "language": r.language, "version": r.version, "environment": r.environment, "active": True, "spark": spark(r.service)} for r in rows]
    # services seen this week but quiet in this window stay listed, so a short window never looks empty
    seen = {r.service for r in rows}
    for reg in db.scalars(select(ApmService).where(ApmService.organization_id == ctx.org_id, ApmService.last_seen_at >= end - timedelta(days=7))
                          .order_by(ApmService.name)).all():
        if reg.name not in seen:
            items.append({"service": reg.name, "requests": 0, "errors": 0, "error_rate": 0.0, "throughput_rpm": 0, "p50_ms": None, "p95_ms": None,
                          "avg_ms": None, "apdex": None, "last_seen": reg.last_seen_at, "open_errors": open_errors.get(reg.name, 0),
                          "language": reg.language, "version": reg.version, "environment": reg.environment, "active": False, "spark": None})
    return {"minutes": minutes, "has_data": has_any, "items": items}


def _filled(series, start: datetime, end: datetime, bucket: int) -> list[dict]:
    """Request series with every bucket present: a quiet minute is 0 requests, not a gap in the throughput chart."""
    epoch = datetime(2000, 1, 1, tzinfo=timezone.utc)
    have = {r.bucket: r for r in series}
    t = epoch + timedelta(seconds=((start - epoch).total_seconds() // bucket) * bucket)
    out = []
    while t <= end:
        r = have.get(t)
        out.append({"t": t, "requests": r.requests, "errors": r.errors, "p50_ms": round(r.p50 or 0, 1), "p95_ms": round(r.p95 or 0, 1), "apdex": _apdex(r)}
                   if r else {"t": t, "requests": 0, "errors": 0, "p50_ms": None, "p95_ms": None, "apdex": None})
        t += timedelta(seconds=bucket)
    return out


@router.get("/api/v1/apm/services/{service}")
def service_detail(service: str, minutes: int = 60, ctx: OrgCtx = Depends(org_ctx), db: Session = Depends(get_db)):
    start, end, bucket = _window(minutes)
    base = (Span.organization_id == ctx.org_id, Span.service == service, Span.start_ts >= start)
    roots = (*base, Span.is_root.is_(True))
    reg = db.scalar(select(ApmService).where(ApmService.organization_id == ctx.org_id, ApmService.name == service))
    t_ms = reg.apdex_t_ms if reg else 500.0
    summary = db.execute(select(*_stats_cols(), *_apdex_cols(t_ms)).where(*roots)).one()
    if not summary.requests and db.scalar(select(Span.id).where(*base).limit(1)) is None:
        raise not_found("Service")
    endpoint = func.coalesce(func.nullif(func.concat_ws(" ", Span.http_method, Span.http_route), ""), Span.name)
    eps = db.execute(select(endpoint.label("endpoint"), *_stats_cols()).where(*roots).group_by(endpoint)
                     .order_by((func.count() * func.avg(Span.duration_ms)).desc()).limit(50)).all()
    b = func.date_bin(timedelta(seconds=bucket), Span.start_ts, datetime(2000, 1, 1, tzinfo=timezone.utc)).label("bucket")
    series = db.execute(select(b, *_stats_cols(), *_apdex_cols(t_ms)).where(*roots).group_by(b).order_by(b)).all()
    # time per request by layer: client/db time is measured directly, the rest of the entry span is application code
    layer = db.execute(select(b, Span.category, func.sum(Span.duration_ms)).where(*base, Span.category.in_(("db", "cache", "external", "messaging")))
                       .group_by(b, Span.category)).all()
    root_time = {r.bucket: (r.requests, (r.avg or 0) * r.requests) for r in series}
    layers: dict = {}
    for bt, cat, total in layer:
        layers.setdefault(bt, {})[cat] = total
    breakdown = []
    for bt, (n, total) in sorted(root_time.items()):
        parts = layers.get(bt, {})
        per = {k: round(v / n, 2) if n else 0 for k, v in parts.items()}
        per["app"] = round(max(0.0, total - sum(parts.values())) / n, 2) if n else 0
        breakdown.append({"t": bt, **{k: per.get(k, 0) for k in ("app", "db", "cache", "external", "messaging")}})
    ext = db.execute(select(Span.category, Span.peer, func.count().label("calls"), func.avg(Span.duration_ms).label("avg"),
                            func.percentile_cont(0.95).within_group(Span.duration_ms).label("p95"), func.count().filter(Span.error.is_(True)).label("errors"))
                     .where(*base, Span.peer.is_not(None), Span.category.in_(("db", "cache", "external", "messaging")))
                     .group_by(Span.category, Span.peer).order_by(func.sum(Span.duration_ms).desc()).limit(30)).all()
    hosts = db.execute(select(Span.host_name, Span.service_version, func.count().label("n"), func.max(Span.start_ts).label("last"))
                       .where(*roots, Span.host_name.is_not(None)).group_by(Span.host_name, Span.service_version).order_by(func.count().desc()).limit(50)).all()
    deploys = db.scalars(select(Deployment).where(Deployment.organization_id == ctx.org_id, Deployment.service == service, Deployment.ts >= start)
                         .order_by(Deployment.ts)).all()
    q = db.execute(select(Span.db_system, Span.db_statement, func.count().label("calls"), func.avg(Span.duration_ms).label("avg"),
                          func.percentile_cont(0.95).within_group(Span.duration_ms).label("p95"), func.max(Span.duration_ms).label("max"),
                          func.sum(Span.duration_ms).label("total"))
                   .where(*base, Span.db_statement.is_not(None)).group_by(Span.db_system, Span.db_statement)
                   .order_by(func.sum(Span.duration_ms).desc()).limit(20)).all()
    recent = db.scalars(select(Span).where(*roots).order_by(Span.start_ts.desc()).limit(30)).all()
    slow = db.scalars(select(Span).where(*roots).order_by(Span.duration_ms.desc()).limit(15)).all()
    errs = db.scalars(select(ErrorGroup).where(ErrorGroup.organization_id == ctx.org_id, ErrorGroup.service == service, ErrorGroup.status == "open")
                      .order_by(ErrorGroup.last_seen_at.desc()).limit(10)).all()
    return {
        "service": service, "minutes": minutes, "bucket_seconds": bucket, "summary": {**_stats(summary, minutes), "apdex": _apdex(summary)},
        "settings": {"apdex_t_ms": t_ms}, "language": reg.language if reg else None, "sdk": reg.sdk if reg else None,
        "version": reg.version if reg else None, "environment": reg.environment if reg else None,
        "breakdown": breakdown, "deployments": [_deploy_out(d) for d in deploys],
        "externals": [{"category": r.category, "peer": r.peer, "calls": r.calls, "throughput_rpm": round(r.calls / minutes, 2), "avg_ms": round(r.avg or 0, 1),
                       "p95_ms": round(r.p95 or 0, 1), "errors": r.errors} for r in ext],
        "instances": [{"host": r.host_name, "version": r.service_version, "requests": r.n, "last_seen": r.last} for r in hosts],
        "endpoints": [{"endpoint": r.endpoint, **_stats(r, minutes)} for r in eps],
        "series": _filled(series, start, end, bucket),
        "db_queries": [{"system": r.db_system, "statement": r.db_statement, "calls": r.calls, "avg_ms": round(r.avg, 1), "p95_ms": round(r.p95, 1),
                        "max_ms": round(r.max, 1), "total_ms": round(r.total, 1)} for r in q],
        "recent_traces": [_root_out(s) for s in recent], "slowest_traces": [_root_out(s) for s in slow],
        "errors": [_err_out(e) for e in errs],
    }


def _root_out(s: Span) -> dict:
    return {"trace_id": s.trace_id, "name": s.name, "service": s.service, "start": s.start_ts, "duration_ms": s.duration_ms, "error": s.error,
            "http_method": s.http_method, "http_route": s.http_route, "http_status": s.http_status}


@router.get("/api/v1/apm/traces")
def search_traces(
    service: str | None = None, min_ms: float | None = Query(None, ge=0), error: bool | None = None, q: str | None = Query(None, max_length=200),
    minutes: int = 60, limit: int = Query(50, ge=1, le=500), sort: Literal["recent", "slowest"] = "recent",
    ctx: OrgCtx = Depends(org_ctx), db: Session = Depends(get_db),
):
    """Traces (by their root span) with span, service and error counts, newest or slowest first."""
    start, _, _ = _window(minutes)
    # the trace's first span: no parent, or a parent that never reached CloudGuard (an uninstrumented caller)
    parent = aliased(Span)
    has_parent = select(parent.id).where(parent.organization_id == Span.organization_id, parent.trace_id == Span.trace_id,
                                         parent.span_id == Span.parent_span_id).exists()
    cond = [Span.organization_id == ctx.org_id, Span.is_root.is_(True), Span.start_ts >= start, ~has_parent]
    if service:
        # a service's traces include those it took part in, not only those it started
        member = aliased(Span)
        cond.append(Span.trace_id.in_(select(member.trace_id).where(member.organization_id == ctx.org_id, member.service == service, member.start_ts >= start)))
    if min_ms is not None:
        cond.append(Span.duration_ms >= min_ms)
    if error is not None:
        cond.append(Span.error.is_(error))
    if q:
        esc = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        cond.append(Span.name.ilike(f"%{esc}%", escape="\\") | Span.http_route.ilike(f"%{esc}%", escape="\\") | (Span.trace_id == q.lower()))
    order = Span.duration_ms.desc() if sort == "slowest" else Span.start_ts.desc()
    rows = db.scalars(select(Span).where(*cond).order_by(order).limit(limit)).all()
    counts = {}
    if rows:
        counts = {t: (n, sv, e) for t, n, sv, e in db.execute(
            select(Span.trace_id, func.count(), func.count(func.distinct(Span.service)), func.count().filter(Span.error.is_(True)))
            .where(Span.organization_id == ctx.org_id, Span.trace_id.in_({r.trace_id for r in rows}), Span.start_ts >= start - timedelta(hours=1))
            .group_by(Span.trace_id)).all()}
    return {"items": [{**_root_out(s), "span_count": counts.get(s.trace_id, (1, 1, 0))[0], "service_count": counts.get(s.trace_id, (1, 1, 0))[1],
                       "error_spans": counts.get(s.trace_id, (1, 1, 0))[2]} for s in rows]}


@router.get("/api/v1/apm/traces/{trace_id}")
def trace(trace_id: str, ctx: OrgCtx = Depends(org_ctx), db: Session = Depends(get_db)):
    if len(trace_id) != 32 or any(ch not in "0123456789abcdef" for ch in trace_id.lower()):
        raise not_found("Trace")
    spans = db.scalars(select(Span).where(Span.organization_id == ctx.org_id, Span.trace_id == trace_id.lower()).order_by(Span.start_ts, Span.id).limit(5000)).all()
    if not spans:
        raise not_found("Trace")
    t0 = spans[0].start_ts
    end = max(s.start_ts + timedelta(milliseconds=s.duration_ms) for s in spans)
    ids = {s.span_id for s in spans}
    children: dict[str | None, list[Span]] = {}
    for s in spans:
        children.setdefault(s.parent_span_id if s.parent_span_id in ids else None, []).append(s)
    ordered = []

    def walk(parent, depth):
        for s in children.get(parent, []):
            ordered.append((s, depth))
            if depth < 64:
                walk(s.span_id, depth + 1)

    walk(None, 0)
    return {
        "trace_id": trace_id.lower(), "start": t0, "duration_ms": round((end - t0).total_seconds() * 1000, 3),
        "services": sorted({s.service for s in spans}), "error": any(s.error for s in spans), "span_count": len(spans),
        "logs": (logs := _trace_logs(db, ctx.org_id, trace_id.lower(), t0)),
        "nearby_logs": [] if logs else _nearby_logs(db, ctx.org_id, sorted({s.service for s in spans}), t0, end),
        "spans": [{"span_id": s.span_id, "parent_span_id": s.parent_span_id, "depth": d, "service": s.service, "name": s.name, "kind": s.kind,
                   "offset_ms": round((s.start_ts - t0).total_seconds() * 1000, 3), "duration_ms": s.duration_ms, "error": s.error,
                   "status_message": s.status_message, "http_method": s.http_method, "http_route": s.http_route, "http_status": s.http_status,
                   "db_system": s.db_system, "db_statement": s.db_statement, "attributes": s.attributes, "events": s.events} for s, d in ordered],
    }


def _err_out(e: ErrorGroup) -> dict:
    return {"id": str(e.id), "service": e.service, "exc_type": e.exc_type, "message": e.message, "route": e.route, "count": e.count,
            "first_seen_at": e.first_seen_at, "last_seen_at": e.last_seen_at, "last_trace_id": e.last_trace_id, "status": e.status}


@router.get("/api/v1/apm/errors")
def errors(status: Literal["open", "resolved", "ignored", "all"] = "open", service: str | None = None,
           limit: int = Query(100, ge=1, le=200), ctx: OrgCtx = Depends(org_ctx), db: Session = Depends(get_db)):
    q = select(ErrorGroup).where(ErrorGroup.organization_id == ctx.org_id)
    if status != "all":
        q = q.where(ErrorGroup.status == status)
    if service:
        q = q.where(ErrorGroup.service == service)
    rows = db.scalars(q.order_by(ErrorGroup.last_seen_at.desc()).limit(limit)).all()
    return {"items": [_err_out(e) for e in rows]}


def _get_error(db, ctx, error_id) -> ErrorGroup:
    e = db.scalar(select(ErrorGroup).where(ErrorGroup.id == error_id, ErrorGroup.organization_id == ctx.org_id))
    if e is None:
        raise not_found("Error")
    return e


@router.get("/api/v1/apm/errors/{error_id}")
def error_detail(error_id: uuid.UUID, ctx: OrgCtx = Depends(org_ctx), db: Session = Depends(get_db)):
    e = _get_error(db, ctx, error_id)
    since = utcnow() - timedelta(days=7)
    b = func.date_trunc("hour", Span.start_ts).label("t")
    # hourly occurrences, from spans that carried this exception (best effort: same service, type and an error)
    hits = db.execute(select(b, func.count()).where(
        Span.organization_id == ctx.org_id, Span.service == e.service, Span.start_ts >= since, Span.error.is_(True),
        Span.events.is_not(None), cast(Span.events, Text).contains(e.exc_type)).group_by(b).order_by(b)).all()
    logs = _trace_logs(db, ctx.org_id, e.last_trace_id, e.last_seen_at) if e.last_trace_id else []
    return {**_err_out(e), "stacktrace": e.stacktrace, "resolved_at": e.resolved_at, "hourly": [{"t": t, "count": n} for t, n in hits], "logs": logs}


@router.patch("/api/v1/apm/errors/{error_id}")
def patch_error(error_id: uuid.UUID, body: ErrorPatch, request: Request, ctx: OrgCtx = Depends(require("operator")), db: Session = Depends(get_db)):
    e = _get_error(db, ctx, error_id)
    e.status = body.status
    e.resolved_at = utcnow() if body.status == "resolved" else None
    audit.record(db, f"apm_error.{body.status}", request=request, org_id=ctx.org_id, actor_id=ctx.user.id, resource_type="error_group", resource_id=e.id)
    db.commit()
    return _err_out(e)


def _trace_logs(db: Session, org_id, trace_id: str, around: datetime) -> list[dict]:
    rows = db.scalars(select(LogLine).where(LogLine.organization_id == org_id, LogLine.trace_id == trace_id,
                                            LogLine.ts >= around - timedelta(hours=1), LogLine.ts <= around + timedelta(hours=1))
                      .order_by(LogLine.ts, LogLine.id).limit(500)).all()
    return [{"ts": r.ts, "level": r.level, "message": r.message, "span_id": r.span_id, "service": r.service} for r in rows]


def _nearby_logs(db: Session, org_id, services: list[str], start: datetime, end: datetime) -> list[dict]:
    """When no line carries the trace id: what the trace's services logged at the same moment. That is OTLP logs of those
    services, and the stdout of containers named like them (CMSPortal for the service cmsportal), a few seconds either side."""
    lo, hi = start - timedelta(seconds=5), end + timedelta(seconds=5)
    names = [n.lower() for n in services][:20]
    containers = {c.id: c.name for c in db.scalars(select(Container).where(
        Container.organization_id == org_id, func.lower(func.ltrim(Container.name, "/")).in_(names))).all()}
    cond = LogLine.service.in_(services)
    if containers:
        cond = cond | LogLine.container_id.in_(containers)
    rows = db.scalars(select(LogLine).where(LogLine.organization_id == org_id, LogLine.ts >= lo, LogLine.ts <= hi, cond)
                      .order_by(LogLine.ts, LogLine.id).limit(200)).all()
    return [{"ts": r.ts, "level": r.level, "message": r.message, "span_id": None, "service": r.service or containers.get(r.container_id)} for r in rows]


@router.patch("/api/v1/apm/services/{service}/settings")
def service_settings(service: str, body: ServiceSettingsIn, request: Request, ctx: OrgCtx = Depends(require("admin")), db: Session = Depends(get_db)):
    reg = db.scalar(select(ApmService).where(ApmService.organization_id == ctx.org_id, ApmService.name == service))
    if reg is None:
        raise not_found("Service")
    reg.apdex_t_ms = body.apdex_t_ms
    audit.record(db, "apm_service.settings", request=request, org_id=ctx.org_id, actor_id=ctx.user.id, resource_type="apm_service", resource_id=reg.id,
                 meta={"apdex_t_ms": body.apdex_t_ms})
    db.commit()
    return {"service": service, "apdex_t_ms": reg.apdex_t_ms}


@router.get("/api/v1/apm/map")
def service_map(minutes: int = 60, ctx: OrgCtx = Depends(org_ctx), db: Session = Depends(get_db)):
    """Services and what they call: service-to-service edges from parent/child spans, plus databases, caches and external hosts."""
    start, _, _ = _window(minutes)
    child, parent = aliased(Span), aliased(Span)
    svc_edges = db.execute(
        select(parent.service.label("src"), child.service.label("dst"), func.count().label("calls"), func.avg(child.duration_ms).label("avg"),
               func.count().filter(child.error.is_(True)).label("errors"))
        .join(parent, and_(parent.organization_id == child.organization_id, parent.trace_id == child.trace_id, parent.span_id == child.parent_span_id))
        .where(child.organization_id == ctx.org_id, child.start_ts >= start, parent.start_ts >= start - timedelta(minutes=10),
               child.service != parent.service, child.is_root.is_(True))
        .group_by(parent.service, child.service).limit(500)
    ).all()
    leaf_edges = db.execute(
        select(Span.service.label("src"), Span.peer.label("dst"), Span.category, func.count().label("calls"), func.avg(Span.duration_ms).label("avg"),
               func.count().filter(Span.error.is_(True)).label("errors"))
        .where(Span.organization_id == ctx.org_id, Span.start_ts >= start, Span.peer.is_not(None), Span.category.in_(("db", "cache", "external", "messaging")))
        .group_by(Span.service, Span.peer, Span.category).order_by(func.count().desc()).limit(300)
    ).all()
    svc = {i["service"]: i for i in services(minutes, ctx, db)["items"]}
    known = set(svc)
    nodes = {name: {"id": name, "type": "service", **{k: v for k, v in data.items() if k != "service"}} for name, data in svc.items()}
    edges = []
    for e in svc_edges:
        for n in (e.src, e.dst):
            nodes.setdefault(n, {"id": n, "type": "service"})
        edges.append({"source": e.src, "target": e.dst, "type": "service", "calls": e.calls, "avg_ms": round(e.avg or 0, 1), "errors": e.errors})
    called = {(e["source"], e["target"]) for e in edges}
    for e in leaf_edges:
        # a client span whose peer is a monitored service is already drawn as a service edge
        if e.dst in known and (e.src, e.dst) in called:
            continue
        nodes.setdefault(e.dst, {"id": e.dst, "type": e.category})
        edges.append({"source": e.src, "target": e.dst, "type": e.category, "calls": e.calls, "avg_ms": round(e.avg or 0, 1), "errors": e.errors})
    return {"minutes": minutes, "nodes": list(nodes.values()), "edges": edges}


@router.get("/api/v1/apm/metrics")
def app_metrics(service: str | None = None, name: str | None = Query(None, max_length=200), minutes: int = 60,
                ctx: OrgCtx = Depends(org_ctx), db: Session = Depends(get_db)):
    """Without `name`: the metric names received. With `name`: the series (average per bucket)."""
    start, _, bucket = _window(minutes)
    bucket = max(60, bucket)
    cond = [AppMetricPoint.organization_id == ctx.org_id, AppMetricPoint.ts >= start]
    if service:
        cond.append(AppMetricPoint.service == service)
    if not name:
        rows = db.execute(select(AppMetricPoint.service, AppMetricPoint.name, AppMetricPoint.unit, AppMetricPoint.kind, func.count())
                          .where(*cond).group_by(AppMetricPoint.service, AppMetricPoint.name, AppMetricPoint.unit, AppMetricPoint.kind)
                          .order_by(AppMetricPoint.service, AppMetricPoint.name).limit(1000)).all()
        return {"items": [{"service": s_, "name": n, "unit": u, "kind": k, "points": c} for s_, n, u, k, c in rows]}
    b = func.date_bin(timedelta(seconds=bucket), AppMetricPoint.ts, datetime(2000, 1, 1, tzinfo=timezone.utc)).label("bucket")
    agg = func.avg(AppMetricPoint.value)  # gauges, cumulative sums (latest level) and histogram means all read best as an average per bucket
    rows = db.execute(select(b, agg.label("v"), func.max(AppMetricPoint.unit)).where(*cond, AppMetricPoint.name == name).group_by(b).order_by(b)).all()
    return {"name": name, "bucket_seconds": bucket, "points": [{"t": t, "value": round(v, 4) if v is not None else None} for t, v, _ in rows],
            "unit": rows[0][2] if rows else None}


@router.get("/api/v1/apm/services/{service}/runtime")
def service_runtime(service: str, minutes: int = 60, ctx: OrgCtx = Depends(org_ctx), db: Session = Depends(get_db)):
    """Process and runtime charts (CPU, memory, GC, threads, exceptions) from the service's OTLP metrics, plus every other metric name."""
    start, _, bucket = _window(minutes)
    bucket = max(60, bucket)  # SDKs export metrics about once a minute
    names = db.execute(select(AppMetricPoint.name, func.max(AppMetricPoint.unit), func.max(AppMetricPoint.kind))
                       .where(AppMetricPoint.organization_id == ctx.org_id, AppMetricPoint.service == service, AppMetricPoint.ts >= start)
                       .group_by(AppMetricPoint.name).order_by(AppMetricPoint.name).limit(1000)).all()
    available = {n for n, _, _ in names}
    return {"minutes": minutes, "bucket_seconds": bucket, "charts": runtime_charts.charts(db, ctx.org_id, service, start, bucket, available),
            "metrics": [{"name": n, "unit": u, "kind": k, "charted": n in runtime_charts.CHARTED} for n, u, k in names]}


@router.get("/api/v1/apm/services/{service}/metric")
def service_metric(service: str, name: str = Query(..., max_length=200), split: str | None = Query(None, max_length=100), minutes: int = 60,
                   ctx: OrgCtx = Depends(org_ctx), db: Session = Depends(get_db)):
    """Any one metric of the service: gauges averaged per bucket, counters as a rate per second; `split` groups by an attribute."""
    start, _, bucket = _window(minutes)
    bucket = max(60, bucket)
    data = runtime_charts.series(db, ctx.org_id, service, name, start, bucket, 1, (split,) if split else ())
    return {"name": name, "bucket_seconds": bucket, "series": [{"name": k or name, "points": v} for k, v in sorted(data.items())]}


LIVE_TICK = 0.5  # seconds between checks for new spans
LIVE_MAX = 30 * 60  # a stream ends after this; the browser reconnects on its own


def _new_spans(org_id, after: int, service: str | None) -> tuple[int, int, list[str]]:
    """Spans stored after id `after`: (newest id, how many, services)."""
    with session_factory()() as db:
        cond = [Span.id > after, Span.organization_id == org_id]
        if service:
            cond.append(Span.service == service)
        rows = db.execute(select(func.max(Span.id), func.count(), func.array_agg(func.distinct(Span.service))).where(*cond)).one()
        return (rows[0] or after), rows[1], [s for s in (rows[2] or []) if s]


def _top_span_id() -> int:
    with session_factory()() as db:
        return db.scalar(select(func.max(Span.id))) or 0


@router.get("/api/v1/apm/live")
async def live_stream(request: Request, service: str | None = Query(None, max_length=120), ctx: OrgCtx = Depends(org_ctx),
                      db: Session = Depends(get_db)):
    """Server-sent events: a `spans` event within about a second of new spans arriving, so Live views refresh at once."""
    org_id = ctx.org_id
    db.close()  # the stream must not hold a database connection while it waits

    async def gen():
        last = await run_in_threadpool(_top_span_id)
        yield "retry: 2000\n\nevent: ready\ndata: {}\n\n"
        waited = idle = 0.0
        while waited < LIVE_MAX and not await request.is_disconnected():
            await asyncio.sleep(LIVE_TICK)
            waited += LIVE_TICK
            idle += LIVE_TICK
            newest, n, svcs = await run_in_threadpool(_new_spans, org_id, last, service)
            if n:
                last, idle = newest, 0.0
                yield f"event: spans\ndata: {json.dumps({'count': n, 'services': svcs})}\n\n"
            elif idle >= 15:
                idle = 0.0
                yield ": keep-alive\n\n"  # keeps proxies from closing a quiet stream

    # X-Accel-Buffering stops nginx (ours and any proxy in front) from holding events back
    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"cache-control": "no-cache", "x-accel-buffering": "no", "connection": "keep-alive"})
