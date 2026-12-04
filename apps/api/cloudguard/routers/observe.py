"""Custom dashboards and the CGQL query API, SLOs with error budgets, and browser real-user monitoring (RUM)."""

import json
import re
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import func, insert, select, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from .. import audit, cgql, insights, ratelimit
from ..db import get_db, session_factory, utcnow
from ..deps import OrgCtx, not_found, org_ctx, require
from ..models import Dashboard, IngestKey, RumEvent, Slo
from ..security import new_token, token_hash

router = APIRouter(tags=["observe"])

# ---------------------------------------------------------------- query


class QueryIn(BaseModel):
    query: str = Field(min_length=6, max_length=2000)


@router.post("/api/v1/query")
def run_query(body: QueryIn, request: Request, ctx: OrgCtx = Depends(org_ctx), db: Session = Depends(get_db)):
    ratelimit.enforce(request, "query", 120, str(ctx.user.id))
    try:
        db.execute(text("SET LOCAL statement_timeout = 15000"))  # a heavy query cannot hold a connection for long
        return cgql.run(db, ctx.org_id, body.query)
    except cgql.QueryError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except DBAPIError as exc:  # e.g. comparing a text field with a number, or the statement timeout
        db.rollback()
        reason = "took too long; narrow the time range or add a WHERE" if "statement timeout" in str(exc.orig) else "check that values match the field types"
        raise HTTPException(status_code=422, detail=f"Query failed: {reason}")


@router.get("/api/v1/query/schema")
def query_schema(ctx: OrgCtx = Depends(org_ctx)):
    """Sources and fields for the query editor's autocomplete."""
    names = {"transaction": "Transaction", "span": "Span", "log": "Log", "hostsample": "HostSample", "metric": "Metric", "pageview": "PageView", "check": "Check"}
    return {"functions": list(cgql.AGGS), "sources": [{"name": names[k], "fields": list(v["fields"])} for k, v in cgql.SOURCES.items()],
            "examples": [
                "SELECT count(*), percentile(duration, 95) FROM Transaction FACET service TIMESERIES SINCE 6 hours ago",
                "SELECT avg(cpu), max(memory) FROM HostSample FACET server TIMESERIES",
                "SELECT count(*) FROM Log WHERE level = 'error' FACET source SINCE 1 day ago",
                "SELECT percentile(value, 75) FROM PageView WHERE kind = 'vital' AND name = 'LCP' FACET page",
                "SELECT average(response_ms) FROM Check FACET monitor TIMESERIES".replace("average", "avg"),
            ]}


# ---------------------------------------------------------------- dashboards


class Widget(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1, max_length=40, pattern=r"^[A-Za-z0-9_-]+$")
    title: str = Field(min_length=1, max_length=120)
    query: str = Field(min_length=6, max_length=2000)
    viz: Literal["line", "area", "bar", "number", "table", "pie"] = "line"
    x: int = Field(default=0, ge=0, le=11)
    y: int = Field(default=0, ge=0, le=500)
    w: int = Field(default=6, ge=1, le=12)
    h: int = Field(default=4, ge=2, le=12)
    unit: str | None = Field(default=None, max_length=16)

    @model_validator(mode="after")
    def _valid(self):
        try:
            cgql.parse(self.query)
        except cgql.QueryError as exc:
            raise ValueError(f"widget '{self.title}': {exc}")
        return self


class DashboardIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=500)
    widgets: list[Widget] = Field(default_factory=list, max_length=40)


class DashboardPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=500)
    widgets: list[Widget] | None = Field(default=None, max_length=40)


def _dash_out(d: Dashboard) -> dict:
    return {"id": str(d.id), "name": d.name, "description": d.description, "widgets": d.widgets or [], "created_at": d.created_at, "updated_at": d.updated_at}


def _get_dash(db: Session, ctx: OrgCtx, dash_id: uuid.UUID) -> Dashboard:
    d = db.scalar(select(Dashboard).where(Dashboard.id == dash_id, Dashboard.organization_id == ctx.org_id))
    if d is None:
        raise not_found("Dashboard")
    return d


@router.get("/api/v1/dashboards")
def list_dashboards(ctx: OrgCtx = Depends(org_ctx), db: Session = Depends(get_db)):
    rows = db.scalars(select(Dashboard).where(Dashboard.organization_id == ctx.org_id).order_by(Dashboard.name)).all()
    return {"items": [{**_dash_out(d), "widget_count": len(d.widgets or [])} for d in rows]}


@router.post("/api/v1/dashboards", status_code=201)
def create_dashboard(body: DashboardIn, request: Request, ctx: OrgCtx = Depends(require("operator")), db: Session = Depends(get_db)):
    if db.scalar(select(func.count()).select_from(Dashboard).where(Dashboard.organization_id == ctx.org_id)) >= 100:
        raise HTTPException(status_code=400, detail="Too many dashboards")
    d = Dashboard(organization_id=ctx.org_id, name=body.name, description=body.description, widgets=[w.model_dump() for w in body.widgets], created_by=ctx.user.id)
    db.add(d)
    db.flush()
    audit.record(db, "dashboard.created", request=request, org_id=ctx.org_id, actor_id=ctx.user.id, resource_type="dashboard", resource_id=d.id)
    db.commit()
    return _dash_out(d)


@router.get("/api/v1/dashboards/{dash_id}")
def get_dashboard(dash_id: uuid.UUID, ctx: OrgCtx = Depends(org_ctx), db: Session = Depends(get_db)):
    return _dash_out(_get_dash(db, ctx, dash_id))


@router.patch("/api/v1/dashboards/{dash_id}")
def patch_dashboard(dash_id: uuid.UUID, body: DashboardPatch, request: Request, ctx: OrgCtx = Depends(require("operator")), db: Session = Depends(get_db)):
    d = _get_dash(db, ctx, dash_id)
    if body.name is not None:
        d.name = body.name
    if "description" in body.model_fields_set:
        d.description = body.description
    if body.widgets is not None:
        d.widgets = [w.model_dump() for w in body.widgets]
    d.updated_at = utcnow()
    audit.record(db, "dashboard.updated", request=request, org_id=ctx.org_id, actor_id=ctx.user.id, resource_type="dashboard", resource_id=d.id)
    db.commit()
    return _dash_out(d)


@router.delete("/api/v1/dashboards/{dash_id}")
def delete_dashboard(dash_id: uuid.UUID, request: Request, ctx: OrgCtx = Depends(require("operator")), db: Session = Depends(get_db)):
    d = _get_dash(db, ctx, dash_id)
    db.delete(d)
    audit.record(db, "dashboard.deleted", request=request, org_id=ctx.org_id, actor_id=ctx.user.id, resource_type="dashboard", resource_id=d.id)
    db.commit()
    return {"ok": True}


# ---------------------------------------------------------------- SLOs


class SloIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=120)
    kind: Literal["apm_availability", "apm_latency", "monitor_uptime"]
    service: str | None = Field(default=None, max_length=120)
    monitor_id: uuid.UUID | None = None
    latency_ms: float | None = Field(default=None, gt=0, le=600000)
    target: float = Field(gt=50, lt=100)
    window_days: int = Field(default=30, ge=1, le=90)

    @model_validator(mode="after")
    def _shape(self):
        if self.kind.startswith("apm_") and not self.service:
            raise ValueError("APM SLOs need a service")
        if self.kind == "apm_latency" and not self.latency_ms:
            raise ValueError("Latency SLOs need latency_ms")
        if self.kind == "monitor_uptime" and not self.monitor_id:
            raise ValueError("Uptime SLOs need a monitor_id")
        return self


def _slo_out(db: Session, s: Slo, full: bool = True) -> dict:
    d = {"id": str(s.id), "name": s.name, "kind": s.kind, "service": s.service, "monitor_id": str(s.monitor_id) if s.monitor_id else None,
         "latency_ms": s.latency_ms, "target": s.target, "window_days": s.window_days, "created_at": s.created_at}
    if full:
        d.update(insights.evaluate_slo(db, s))
    return d


def _get_slo(db: Session, ctx: OrgCtx, slo_id: uuid.UUID) -> Slo:
    s = db.scalar(select(Slo).where(Slo.id == slo_id, Slo.organization_id == ctx.org_id))
    if s is None:
        raise not_found("SLO")
    return s


@router.get("/api/v1/slos")
def list_slos(ctx: OrgCtx = Depends(org_ctx), db: Session = Depends(get_db)):
    rows = db.scalars(select(Slo).where(Slo.organization_id == ctx.org_id).order_by(Slo.name)).all()
    out = []
    for s in rows:
        d = _slo_out(db, s)
        d.pop("daily", None)
        out.append(d)
    return {"items": out}


@router.post("/api/v1/slos", status_code=201)
def create_slo(body: SloIn, request: Request, ctx: OrgCtx = Depends(require("admin")), db: Session = Depends(get_db)):
    if body.monitor_id and not insights.monitor_exists(db, ctx.org_id, body.monitor_id):
        raise not_found("Monitor")
    if db.scalar(select(func.count()).select_from(Slo).where(Slo.organization_id == ctx.org_id)) >= 100:
        raise HTTPException(status_code=400, detail="Too many SLOs")
    s = Slo(organization_id=ctx.org_id, **body.model_dump())
    db.add(s)
    db.flush()
    audit.record(db, "slo.created", request=request, org_id=ctx.org_id, actor_id=ctx.user.id, resource_type="slo", resource_id=s.id)
    db.commit()
    return _slo_out(db, s)


@router.get("/api/v1/slos/{slo_id}")
def get_slo(slo_id: uuid.UUID, ctx: OrgCtx = Depends(org_ctx), db: Session = Depends(get_db)):
    return _slo_out(db, _get_slo(db, ctx, slo_id))


@router.put("/api/v1/slos/{slo_id}")
def update_slo(slo_id: uuid.UUID, body: SloIn, request: Request, ctx: OrgCtx = Depends(require("admin")), db: Session = Depends(get_db)):
    s = _get_slo(db, ctx, slo_id)
    if body.monitor_id and not insights.monitor_exists(db, ctx.org_id, body.monitor_id):
        raise not_found("Monitor")
    for k, v in body.model_dump().items():
        setattr(s, k, v)
    audit.record(db, "slo.updated", request=request, org_id=ctx.org_id, actor_id=ctx.user.id, resource_type="slo", resource_id=s.id)
    db.commit()
    return _slo_out(db, s)


@router.delete("/api/v1/slos/{slo_id}")
def delete_slo(slo_id: uuid.UUID, request: Request, ctx: OrgCtx = Depends(require("admin")), db: Session = Depends(get_db)):
    s = _get_slo(db, ctx, slo_id)
    db.delete(s)
    audit.record(db, "slo.deleted", request=request, org_id=ctx.org_id, actor_id=ctx.user.id, resource_type="slo", resource_id=s.id)
    db.commit()
    return {"ok": True}


# ---------------------------------------------------------------- browser RUM

RUM_JS = Path(__file__).resolve().parents[1] / "static" / "rum.js"
VITALS = {"LCP", "INP", "CLS", "FCP", "TTFB", "load"}
MAX_EVENTS = 50


def _browser_key(raw: str) -> tuple[uuid.UUID, list[str]]:
    db = session_factory()()
    try:
        k = db.scalar(select(IngestKey).where(IngestKey.key_hash == token_hash(raw), IngestKey.revoked_at.is_(None), IngestKey.kind == "browser"))
        if k is None:
            raise HTTPException(status_code=401, detail="Unknown browser key")
        now = utcnow()
        if k.last_used_at is None or now - k.last_used_at > timedelta(minutes=1):
            db.execute(update(IngestKey).where(IngestKey.id == k.id).values(last_used_at=now))
            db.commit()
        return k.organization_id, list(k.allowed_origins or [])
    finally:
        db.close()


def _origin_ok(origin: str | None, allowed: list[str]) -> bool:
    if not allowed:
        return True
    if not origin:
        return False
    host = urlsplit(origin).hostname or ""
    for a in allowed:
        a = a.lower().strip()
        if a.startswith("*.") and (host == a[2:] or host.endswith(a[1:])):
            return True
        if origin.lower().rstrip("/") == a.rstrip("/") or host == a:
            return True
    return False


def _cors(origin: str | None) -> dict:
    return {"Access-Control-Allow-Origin": origin or "*", "Access-Control-Allow-Methods": "POST, OPTIONS",
            "Access-Control-Allow-Headers": "content-type", "Access-Control-Max-Age": "86400", "Vary": "Origin"}


@router.get("/api/v1/rum.js", include_in_schema=False)
def rum_script():
    return PlainTextResponse(RUM_JS.read_text(), media_type="application/javascript", headers={"Cache-Control": "public, max-age=3600"})


@router.options("/api/v1/rum/collect", include_in_schema=False)
def rum_preflight(request: Request):
    return Response(status_code=204, headers=_cors(request.headers.get("origin")))


def _device(ua: str) -> str:
    u = ua.lower()
    if "ipad" in u or "tablet" in u:
        return "tablet"
    return "mobile" if "mobi" in u or "android" in u else "desktop"


def _browser(ua: str) -> str:
    for name, pat in (("Edge", "edg/"), ("Opera", "opr/"), ("Samsung", "samsungbrowser"), ("Chrome", "chrome/"), ("Firefox", "firefox/"), ("Safari", "safari/")):
        if pat in ua.lower():
            return name
    return "Other"


@router.post("/api/v1/rum/collect", include_in_schema=False)
async def rum_collect(request: Request, key: str = Query(..., min_length=10, max_length=100)):
    """Beacon endpoint for rum.js (text/plain body to avoid CORS preflight). The key is public by design: it can only write RUM events."""
    origin = request.headers.get("origin")
    if not key.startswith("cgb_"):
        raise HTTPException(status_code=401, detail="Unknown browser key")
    org_id, allowed = await run_in_threadpool(_browser_key, key)
    if not _origin_ok(origin, allowed):
        raise HTTPException(status_code=403, detail="Origin not allowed for this key")
    if not ratelimit.hit(f"rum:{org_id}", 6000) or not ratelimit.hit(f"rum-ip:{request.client.host if request.client else '-'}", 120):
        return Response(status_code=429, headers=_cors(origin))
    raw = await request.body()
    if len(raw) > 64 * 1024:
        raise HTTPException(status_code=413, detail="Payload too large")
    try:
        data = json.loads(raw)
    except ValueError:
        raise HTTPException(status_code=400, detail="Body must be JSON")
    if not isinstance(data, dict) or not isinstance(data.get("events"), list):
        raise HTTPException(status_code=400, detail="Expected {app, events: [...]}")
    app = str(data.get("app") or "web")[:120]
    ua = request.headers.get("user-agent", "")
    browser, device = _browser(ua), _device(ua)
    session = re.sub(r"[^A-Za-z0-9-]", "", str(data.get("session") or ""))[:64] or None
    now = utcnow()
    rows = []
    for ev in data["events"][:MAX_EVENTS]:
        if not isinstance(ev, dict):
            continue
        kind = ev.get("kind")
        if kind not in ("pageview", "vital", "error", "resource"):
            continue
        name = str(ev.get("name") or "")[:64] or None
        if kind == "vital" and name not in VITALS:
            continue
        try:
            value = float(ev["value"]) if ev.get("value") is not None else None
        except (TypeError, ValueError):
            value = None
        if value is not None and not (0 <= value < 1e7):
            continue
        page = str(ev.get("page") or "/")[:500]
        page = page.split("?", 1)[0].split("#", 1)[0]  # never store query strings: they often carry tokens and emails
        tid = str(ev.get("trace_id") or "").lower()
        rows.append({"organization_id": org_id, "app": app, "ts": now, "kind": kind, "page": page or "/", "name": name, "value": value,
                     "message": str(ev.get("message"))[:1000] if ev.get("message") else None, "session": session, "browser": browser, "device": device,
                     "trace_id": tid if re.fullmatch(r"[0-9a-f]{32}", tid) else None})

    def store():
        db = session_factory()()
        try:
            if rows:
                db.execute(insert(RumEvent), rows)
                db.commit()
        finally:
            db.close()

    await run_in_threadpool(store)
    return Response(status_code=204, headers=_cors(origin))


@router.get("/api/v1/rum/apps")
def rum_apps(minutes: int = 1440, ctx: OrgCtx = Depends(org_ctx), db: Session = Depends(get_db)):
    since = utcnow() - timedelta(minutes=max(15, min(minutes, 43200)))
    rows = db.execute(select(RumEvent.app, func.count().filter(RumEvent.kind == "pageview"), func.count().filter(RumEvent.kind == "error"),
                             func.count(func.distinct(RumEvent.session)), func.max(RumEvent.ts))
                      .where(RumEvent.organization_id == ctx.org_id, RumEvent.ts >= since).group_by(RumEvent.app).order_by(RumEvent.app)).all()
    return {"items": [{"app": a, "page_views": pv, "errors": e, "sessions": s, "last_seen": t} for a, pv, e, s, t in rows]}


def _p75(col):
    return func.percentile_cont(0.75).within_group(col)


@router.get("/api/v1/rum/apps/{app}")
def rum_app(app: str, minutes: int = 1440, ctx: OrgCtx = Depends(org_ctx), db: Session = Depends(get_db)):
    """Core Web Vitals at the 75th percentile (how Google scores them), page views, slowest pages and JavaScript errors."""
    minutes = max(15, min(minutes, 43200))
    since = utcnow() - timedelta(minutes=minutes)
    base = (RumEvent.organization_id == ctx.org_id, RumEvent.app == app, RumEvent.ts >= since)
    vit = dict(db.execute(select(RumEvent.name, _p75(RumEvent.value)).where(*base, RumEvent.kind == "vital").group_by(RumEvent.name)).all())
    bucket = max(60, minutes * 60 // 60)
    b = func.date_bin(timedelta(seconds=bucket), RumEvent.ts, datetime(2000, 1, 1, tzinfo=timezone.utc)).label("t")
    series = db.execute(select(b, func.count().filter(RumEvent.kind == "pageview"), func.count().filter(RumEvent.kind == "error"))
                        .where(*base).group_by(b).order_by(b)).all()
    lcp_series = db.execute(select(b, _p75(RumEvent.value)).where(*base, RumEvent.kind == "vital", RumEvent.name == "LCP").group_by(b).order_by(b)).all()
    pages = db.execute(select(RumEvent.page, func.count().filter(RumEvent.kind == "pageview").label("views"),
                              _p75(RumEvent.value).filter(RumEvent.name == "LCP").label("lcp"), _p75(RumEvent.value).filter(RumEvent.name == "load").label("load"),
                              func.count().filter(RumEvent.kind == "error").label("errors"))
                       .where(*base).group_by(RumEvent.page).order_by(func.count().filter(RumEvent.kind == "pageview").desc()).limit(30)).all()
    errs = db.execute(select(RumEvent.name, RumEvent.message, func.count().label("n"), func.max(RumEvent.ts).label("last"), func.max(RumEvent.page).label("page"))
                      .where(*base, RumEvent.kind == "error").group_by(RumEvent.name, RumEvent.message).order_by(func.count().desc()).limit(30)).all()
    split = db.execute(select(RumEvent.device, RumEvent.browser, func.count()).where(*base, RumEvent.kind == "pageview")
                       .group_by(RumEvent.device, RumEvent.browser)).all()

    def grade(name, v):
        if v is None:
            return None
        good, poor = {"LCP": (2500, 4000), "INP": (200, 500), "CLS": (0.1, 0.25), "FCP": (1800, 3000), "TTFB": (800, 1800), "load": (3000, 6000)}[name]
        return "good" if v <= good else ("needs_improvement" if v <= poor else "poor")

    return {
        "app": app, "minutes": minutes, "bucket_seconds": bucket,
        "vitals": {n: {"p75": round(vit[n], 3 if n == "CLS" else 0) if vit.get(n) is not None else None, "rating": grade(n, vit.get(n))} for n in sorted(VITALS)},
        "series": [{"t": t, "page_views": pv, "errors": e} for t, pv, e in series],
        "lcp_series": [{"t": t, "p75": round(v, 0) if v is not None else None} for t, v in lcp_series],
        "pages": [{"page": r.page, "views": r.views, "lcp_p75": round(r.lcp) if r.lcp is not None else None, "load_p75": round(r.load) if r.load is not None else None,
                   "errors": r.errors} for r in pages],
        "errors": [{"type": r.name, "message": r.message, "count": r.n, "last_seen": r.last, "page": r.page} for r in errs],
        "devices": [{"device": d, "browser": br, "views": n} for d, br, n in split],
    }
