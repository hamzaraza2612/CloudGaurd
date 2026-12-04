"""APM: ingest keys, the OTLP/HTTP trace receiver, and the services / traces / errors read API."""

import uuid
import zlib
from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceResponse
from pydantic import BaseModel, Field
from sqlalchemy import Text, cast, func, select, update
from sqlalchemy.orm import Session

from .. import apm, audit, ratelimit
from ..config import get_settings
from ..db import get_db, session_factory, utcnow
from ..deps import OrgCtx, not_found, org_ctx, require
from ..models import ErrorGroup, IngestKey, Span
from ..security import new_token, token_hash

router = APIRouter(tags=["apm"])
WINDOWS = (15, 60, 180, 360, 720, 1440, 4320, 10080)


class IngestKeyIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)


class ErrorPatch(BaseModel):
    status: Literal["open", "resolved", "ignored"]


def _key_out(k: IngestKey) -> dict:
    return {"id": str(k.id), "name": k.name, "prefix": k.prefix, "created_at": k.created_at, "last_used_at": k.last_used_at, "revoked": k.revoked_at is not None}


@router.get("/api/v1/ingest-keys")
def list_keys(ctx: OrgCtx = Depends(require("admin")), db: Session = Depends(get_db)):
    keys = db.scalars(select(IngestKey).where(IngestKey.organization_id == ctx.org_id).order_by(IngestKey.created_at.desc())).all()
    return {"items": [_key_out(k) for k in keys], "endpoint": get_settings().public_url.rstrip("/") + "/v1/traces"}


@router.post("/api/v1/ingest-keys", status_code=201)
def create_key(body: IngestKeyIn, request: Request, ctx: OrgCtx = Depends(require("admin")), db: Session = Depends(get_db)):
    ratelimit.enforce(request, "ingest-key", 20, str(ctx.org_id))
    if db.scalar(select(func.count()).select_from(IngestKey).where(IngestKey.organization_id == ctx.org_id, IngestKey.revoked_at.is_(None))) >= 50:
        raise HTTPException(status_code=400, detail="Too many active ingest keys. Revoke unused keys first.")
    raw = new_token("cgk_")
    k = IngestKey(organization_id=ctx.org_id, name=body.name.strip(), prefix=raw[:12], key_hash=token_hash(raw), created_by=ctx.user.id)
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
        k = db.scalar(select(IngestKey).where(IngestKey.key_hash == token_hash(raw), IngestKey.revoked_at.is_(None)))
        if k is None:
            raise HTTPException(status_code=401, detail="Missing or invalid ingest key")
        now = utcnow()
        if k.last_used_at is None or now - k.last_used_at > timedelta(minutes=1):
            db.execute(update(IngestKey).where(IngestKey.id == k.id).values(last_used_at=now))
            db.commit()
        return k.organization_id
    finally:
        db.close()


def _ingest(org_id, req) -> dict:
    db = session_factory()()
    try:
        return apm.ingest(db, org_id, req)
    finally:
        db.close()


@router.post("/v1/traces", include_in_schema=False)
@router.post("/api/v1/otlp/v1/traces")
async def otlp_traces(request: Request):
    """OTLP/HTTP traces (protobuf or JSON, optional gzip). Auth: `Authorization: Bearer cgk_...` or `x-cloudguard-key`."""
    s = get_settings()
    raw = _raw_key(request)
    org_id = await run_in_threadpool(_authenticate, raw)
    if not ratelimit.hit(f"otlp:{org_id}", s.rl_otlp_per_minute):
        raise HTTPException(status_code=429, detail="Too many requests", headers={"Retry-After": "30"})
    ctype = request.headers.get("content-type", "application/x-protobuf").lower()
    if "protobuf" not in ctype and "json" not in ctype:
        raise HTTPException(status_code=415, detail="Use application/x-protobuf or application/json")
    body = await _read_body(request, s.otlp_max_body_bytes)
    try:
        req = apm.parse(body, ctype)
    except apm.BadPayload as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    result = await run_in_threadpool(_ingest, org_id, req)
    resp = ExportTraceServiceResponse()
    if result["rejected"]:
        resp.partial_success.rejected_spans = result["rejected"]
        resp.partial_success.error_message = "Some spans were outside the retention window, malformed, or over the per-request limit"
    if "json" in ctype:
        from google.protobuf import json_format

        return Response(json_format.MessageToJson(resp), media_type="application/json")
    return Response(resp.SerializeToString(), media_type="application/x-protobuf")


# ---------------------------------------------------------------- read API


def _window(minutes: int) -> tuple[datetime, datetime, int]:
    if minutes not in WINDOWS:
        raise HTTPException(status_code=422, detail=f"minutes must be one of {WINDOWS}")
    end = utcnow()
    return end - timedelta(minutes=minutes), end, max(60, minutes * 60 // 60)


def _stats_cols():
    return (
        func.count().label("requests"),
        func.count().filter(Span.error.is_(True)).label("errors"),
        func.percentile_cont(0.5).within_group(Span.duration_ms).label("p50"),
        func.percentile_cont(0.95).within_group(Span.duration_ms).label("p95"),
        func.avg(Span.duration_ms).label("avg"),
    )


def _stats(r, minutes) -> dict:
    return {"requests": r.requests, "errors": r.errors, "error_rate": round(100 * r.errors / r.requests, 2) if r.requests else 0.0,
            "throughput_rpm": round(r.requests / minutes, 2), "p50_ms": round(r.p50 or 0, 1), "p95_ms": round(r.p95 or 0, 1), "avg_ms": round(r.avg or 0, 1)}


@router.get("/api/v1/apm/services")
def services(minutes: int = 60, ctx: OrgCtx = Depends(org_ctx), db: Session = Depends(get_db)):
    start, end, _ = _window(minutes)
    rows = db.execute(select(Span.service, *_stats_cols(), func.max(Span.start_ts).label("last_seen")).where(
        Span.organization_id == ctx.org_id, Span.is_root.is_(True), Span.start_ts >= start).group_by(Span.service).order_by(Span.service)).all()
    open_errors = dict(db.execute(select(ErrorGroup.service, func.count()).where(ErrorGroup.organization_id == ctx.org_id, ErrorGroup.status == "open")
                                  .group_by(ErrorGroup.service)).all())
    has_any = db.scalar(select(Span.id).where(Span.organization_id == ctx.org_id).limit(1)) is not None
    return {"minutes": minutes, "has_data": has_any,
            "items": [{"service": r.service, **_stats(r, minutes), "last_seen": r.last_seen, "open_errors": open_errors.get(r.service, 0)} for r in rows]}


@router.get("/api/v1/apm/services/{service}")
def service_detail(service: str, minutes: int = 60, ctx: OrgCtx = Depends(org_ctx), db: Session = Depends(get_db)):
    start, end, bucket = _window(minutes)
    base = (Span.organization_id == ctx.org_id, Span.service == service, Span.start_ts >= start)
    roots = (*base, Span.is_root.is_(True))
    summary = db.execute(select(*_stats_cols()).where(*roots)).one()
    if not summary.requests and db.scalar(select(Span.id).where(*base).limit(1)) is None:
        raise not_found("Service")
    endpoint = func.coalesce(func.nullif(func.concat_ws(" ", Span.http_method, Span.http_route), ""), Span.name)
    eps = db.execute(select(endpoint.label("endpoint"), *_stats_cols()).where(*roots).group_by(endpoint)
                     .order_by((func.count() * func.avg(Span.duration_ms)).desc()).limit(50)).all()
    b = func.date_bin(timedelta(seconds=bucket), Span.start_ts, datetime(2000, 1, 1, tzinfo=timezone.utc)).label("bucket")
    series = db.execute(select(b, *_stats_cols()).where(*roots).group_by(b).order_by(b)).all()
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
        "service": service, "minutes": minutes, "bucket_seconds": bucket, "summary": _stats(summary, minutes),
        "endpoints": [{"endpoint": r.endpoint, **_stats(r, minutes)} for r in eps],
        "series": [{"t": r.bucket, "requests": r.requests, "errors": r.errors, "p50_ms": round(r.p50 or 0, 1), "p95_ms": round(r.p95 or 0, 1)} for r in series],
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
    minutes: int = 60, limit: int = Query(50, ge=1, le=200), ctx: OrgCtx = Depends(org_ctx), db: Session = Depends(get_db),
):
    start, _, _ = _window(minutes)
    cond = [Span.organization_id == ctx.org_id, Span.is_root.is_(True), Span.start_ts >= start]
    if service:
        cond.append(Span.service == service)
    if min_ms is not None:
        cond.append(Span.duration_ms >= min_ms)
    if error is not None:
        cond.append(Span.error.is_(error))
    if q:
        esc = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        cond.append(Span.name.ilike(f"%{esc}%", escape="\\") | Span.http_route.ilike(f"%{esc}%", escape="\\") | (Span.trace_id == q.lower()))
    rows = db.scalars(select(Span).where(*cond).order_by(Span.start_ts.desc()).limit(limit)).all()
    return {"items": [_root_out(s) for s in rows]}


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
    return {**_err_out(e), "stacktrace": e.stacktrace, "resolved_at": e.resolved_at, "hourly": [{"t": t, "count": n} for t, n in hits]}


@router.patch("/api/v1/apm/errors/{error_id}")
def patch_error(error_id: uuid.UUID, body: ErrorPatch, request: Request, ctx: OrgCtx = Depends(require("operator")), db: Session = Depends(get_db)):
    e = _get_error(db, ctx, error_id)
    e.status = body.status
    e.resolved_at = utcnow() if body.status == "resolved" else None
    audit.record(db, f"apm_error.{body.status}", request=request, org_id=ctx.org_id, actor_id=ctx.user.id, resource_type="error_group", resource_id=e.id)
    db.commit()
    return _err_out(e)
