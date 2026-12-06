"""Uptime monitors, notification channels and the public status page."""

import re
import secrets
import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import Field, model_validator
from sqlalchemy import Date, cast, func, select
from sqlalchemy.orm import Session

from .. import audit, channels, ratelimit, uptime
from ..config import get_settings
from ..crypto import decrypt_json, encrypt_json
from ..db import get_db, utcnow
from ..deps import OrgCtx, not_found, org_ctx, require
from ..models import Alert, Monitor, MonitorCheck, NotificationChannel, Organization, StatusPage
from ..schemas import Strict

router = APIRouter(prefix="/api/v1", tags=["monitoring"])
MAX_MONITORS = 500


# ------------------------------------------------------------------ monitors


class StepIn(Strict):
    name: str | None = Field(default=None, max_length=80)
    method: Literal["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"] = "GET"
    url: str = Field(min_length=8, max_length=2000)
    headers: dict[str, str] = Field(default_factory=dict, max_length=20)
    body: str | None = Field(default=None, max_length=20000)
    expect_status: str = Field(default="200-399", max_length=32, pattern=r"^[0-9x,\- ]+$")
    expect_text: str | None = Field(default=None, max_length=200)
    extract: dict[str, str] = Field(default_factory=dict, max_length=10)

    @model_validator(mode="after")
    def _check(self):
        u = urlsplit(uptime.VAR_RE.sub("x", self.url))
        if u.scheme not in ("http", "https") or not u.hostname or "{{" in self.url.split("//", 1)[-1].split("/", 1)[0]:
            raise ValueError("Each step needs a full http(s) URL; variables are allowed in the path and query, not the host")
        for var, spec in self.extract.items():
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,40}", var) or not spec.startswith(("json:", "regex:", "header:")):
                raise ValueError("extract maps a variable name to json:path, regex:pattern or header:Name")
            if spec.startswith("regex:"):
                try:
                    re.compile(spec[6:])
                except re.error as exc:
                    raise ValueError(f"invalid regex for {var}: {exc}")
        return self


class MonitorIn(Strict):
    name: str = Field(min_length=1, max_length=120)
    kind: Literal["http", "tcp", "multistep"] = "http"
    steps: list[StepIn] | None = Field(default=None, max_length=10)
    target: str = Field(min_length=3, max_length=2000)
    method: Literal["GET", "HEAD", "POST"] = "GET"
    expected_status: str = Field(default="200-399", max_length=32, pattern=r"^[0-9x,\- ]+$")
    keyword: str | None = Field(default=None, max_length=200)
    interval_seconds: int = Field(default=60, ge=10, le=3600)
    timeout_seconds: int = Field(default=10, ge=1, le=60)
    failure_threshold: int = Field(default=2, ge=1, le=10)
    ssl_expiry_days: int = Field(default=14, ge=1, le=90)
    enabled: bool = True
    public: bool = True

    @model_validator(mode="after")
    def _target(self):
        if self.kind == "multistep":
            if not self.steps:
                raise ValueError("Multi-step checks need at least one step")
            return self
        self.steps = None
        if self.kind == "http":
            u = urlsplit(self.target)
            if u.scheme not in ("http", "https") or not u.hostname:
                raise ValueError("HTTP monitors need a full http:// or https:// URL")
        else:
            host, _, port = self.target.rpartition(":")
            if not host or not port.isdigit() or not 0 < int(port) < 65536:
                raise ValueError("TCP monitors need host:port")
        if not self.keyword:
            self.keyword = None
        return self


class MonitorPatch(Strict):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    steps: list[StepIn] | None = Field(default=None, max_length=10)
    target: str | None = Field(default=None, min_length=3, max_length=2000)
    method: Literal["GET", "HEAD", "POST"] | None = None
    expected_status: str | None = Field(default=None, max_length=32, pattern=r"^[0-9x,\- ]+$")
    keyword: str | None = Field(default=None, max_length=200)
    interval_seconds: int | None = Field(default=None, ge=10, le=3600)
    timeout_seconds: int | None = Field(default=None, ge=1, le=60)
    failure_threshold: int | None = Field(default=None, ge=1, le=10)
    ssl_expiry_days: int | None = Field(default=None, ge=1, le=90)
    enabled: bool | None = None
    public: bool | None = None


def monitor_out(m: Monitor, db: Session | None = None) -> dict:
    d = {k: getattr(m, k) for k in ("name", "kind", "target", "method", "expected_status", "keyword", "interval_seconds", "timeout_seconds",
                                     "failure_threshold", "ssl_expiry_days", "enabled", "public", "steps", "state", "consecutive_failures", "last_checked_at",
                                     "state_changed_at", "last_response_ms", "last_status_code", "last_error", "ssl_expires_at", "ssl_issuer", "created_at")}
    d["id"] = str(m.id)
    if not m.enabled:
        d["state"] = "paused"
    if db is not None:
        now = utcnow()
        d["uptime_24h"] = uptime.uptime_percent(db, m.id, now - timedelta(hours=24))
        d["uptime_30d"] = uptime.uptime_percent(db, m.id, now - timedelta(days=30))
    return d


def _min_interval(v: int) -> int:
    return max(v, get_settings().monitor_min_interval)


def _get_monitor(db: Session, ctx: OrgCtx, monitor_id: uuid.UUID) -> Monitor:
    m = db.scalar(select(Monitor).where(Monitor.id == monitor_id, Monitor.organization_id == ctx.org_id))
    if m is None:
        raise not_found("Monitor")
    return m


@router.get("/monitors")
def list_monitors(ctx: OrgCtx = Depends(org_ctx), db: Session = Depends(get_db)):
    rows = db.scalars(select(Monitor).where(Monitor.organization_id == ctx.org_id).order_by(Monitor.name)).all()
    return {"items": [monitor_out(m, db) for m in rows]}


@router.post("/monitors", status_code=201)
def create_monitor(body: MonitorIn, request: Request, ctx: OrgCtx = Depends(require("admin")), db: Session = Depends(get_db)):
    if db.scalar(select(func.count()).select_from(Monitor).where(Monitor.organization_id == ctx.org_id)) >= MAX_MONITORS:
        raise HTTPException(status_code=400, detail="Monitor limit reached")
    data = body.model_dump()
    data["interval_seconds"] = _min_interval(data["interval_seconds"])
    if body.kind == "multistep":
        data["target"] = body.steps[0].url[:2000]
    m = Monitor(organization_id=ctx.org_id, **data)
    db.add(m)
    db.flush()
    audit.record(db, "monitor.created", request=request, org_id=ctx.org_id, actor_id=ctx.user.id, resource_type="monitor", resource_id=m.id, meta={"target": m.target})
    db.commit()
    return monitor_out(m, db)


@router.get("/monitors/{monitor_id}")
def get_monitor(monitor_id: uuid.UUID, ctx: OrgCtx = Depends(org_ctx), db: Session = Depends(get_db)):
    return monitor_out(_get_monitor(db, ctx, monitor_id), db)


@router.patch("/monitors/{monitor_id}")
def patch_monitor(monitor_id: uuid.UUID, body: MonitorPatch, request: Request, ctx: OrgCtx = Depends(require("admin")), db: Session = Depends(get_db)):
    m = _get_monitor(db, ctx, monitor_id)
    changes = body.model_dump(exclude_unset=True)
    if "interval_seconds" in changes:
        changes["interval_seconds"] = _min_interval(changes["interval_seconds"])
    merged = MonitorIn(**{**{k: getattr(m, k) for k in MonitorIn.model_fields}, **changes})  # re-validate target/kind
    for k in changes:
        setattr(m, k, getattr(merged, k) if k != "steps" else ([st.model_dump() for st in merged.steps] if merged.steps else None))
    if m.kind == "multistep" and m.steps:
        m.target = m.steps[0]["url"][:2000]
    if changes.get("enabled") is True or "target" in changes:
        m.next_check_at, m.consecutive_failures = None, 0
        if "target" in changes:
            m.state = "pending"
    audit.record(db, "monitor.updated", request=request, org_id=ctx.org_id, actor_id=ctx.user.id, resource_type="monitor", resource_id=m.id, meta={k: str(v) for k, v in changes.items()})
    db.commit()
    return monitor_out(m, db)


@router.delete("/monitors/{monitor_id}")
def delete_monitor(monitor_id: uuid.UUID, request: Request, ctx: OrgCtx = Depends(require("admin")), db: Session = Depends(get_db)):
    m = _get_monitor(db, ctx, monitor_id)
    db.delete(m)
    audit.record(db, "monitor.deleted", request=request, org_id=ctx.org_id, actor_id=ctx.user.id, resource_type="monitor", resource_id=m.id)
    db.commit()
    return {"ok": True}


@router.post("/monitors/{monitor_id}/check")
def check_now(monitor_id: uuid.UUID, request: Request, ctx: OrgCtx = Depends(require("operator")), db: Session = Depends(get_db)):
    ratelimit.enforce(request, "monitor-check", 30, str(ctx.org_id))
    m = _get_monitor(db, ctx, monitor_id)
    r = uptime.run_check(m)
    uptime.apply(db, m, r)
    db.commit()
    return {"ok": r.ok, "status_code": r.status_code, "response_ms": r.response_ms, "error": r.error, "monitor": monitor_out(m, db)}


@router.get("/monitors/{monitor_id}/checks")
def monitor_checks(monitor_id: uuid.UUID, hours: int = Query(24, ge=1, le=720), ctx: OrgCtx = Depends(org_ctx), db: Session = Depends(get_db)):
    m = _get_monitor(db, ctx, monitor_id)
    since = utcnow() - timedelta(hours=hours)
    bucket = 60 if hours <= 6 else 300 if hours <= 48 else 3600
    b = func.date_bin(timedelta(seconds=bucket), MonitorCheck.ts, datetime(2000, 1, 1, tzinfo=timezone.utc)).label("bucket_ts")
    rows = db.execute(
        select(b, func.avg(MonitorCheck.response_ms), func.count(), func.count().filter(MonitorCheck.ok.is_(True)))
        .where(MonitorCheck.monitor_id == m.id, MonitorCheck.ts >= since).group_by(b).order_by(b)
    ).all()
    recent = db.scalars(select(MonitorCheck).where(MonitorCheck.monitor_id == m.id, MonitorCheck.ok.is_(False)).order_by(MonitorCheck.ts.desc()).limit(20)).all()
    return {
        "bucket_seconds": bucket,
        "points": [{"ts": r[0], "response_ms": round(r[1], 1) if r[1] is not None else None, "checks": r[2], "ok": r[3]} for r in rows],
        "recent_failures": [{"ts": c.ts, "status_code": c.status_code, "error": c.error} for c in recent],
    }


# ------------------------------------------------------------------ notification channels


class ChannelIn(Strict):
    name: str = Field(min_length=1, max_length=120)
    kind: Literal["email", "sms", "slack", "telegram", "webhook", "whatsapp"]
    config: dict
    min_severity: Literal["info", "warning", "critical"] = "warning"
    notify_resolved: bool = True
    enabled: bool = True


class ChannelPatch(Strict):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    config: dict | None = None
    min_severity: Literal["info", "warning", "critical"] | None = None
    notify_resolved: bool | None = None
    enabled: bool | None = None


REQUIRED = {"email": ("to",), "sms": ("account_sid", "auth_token", "from_number", "to"), "slack": ("url",), "telegram": ("bot_token", "chat_id"), "webhook": ("url",), "whatsapp": ("access_token", "phone_number_id", "to")}
ALLOWED = {"email": ("to",), "sms": ("account_sid", "auth_token", "from_number", "to"), "slack": ("url",), "telegram": ("bot_token", "chat_id"), "webhook": ("url", "secret"),
           "whatsapp": ("access_token", "phone_number_id", "to", "template", "language", "api_version")}


def _clean_config(kind: str, cfg: dict) -> dict:
    out = {}
    for k, v in cfg.items():
        if k not in ALLOWED[kind]:
            raise HTTPException(status_code=422, detail=f"Unknown setting '{k}' for {kind}")
        v = str(v).strip()
        if len(v) > 2000:
            raise HTTPException(status_code=422, detail=f"'{k}' is too long")
        if v:
            out[k] = v
    for k in REQUIRED[kind]:
        if not out.get(k):
            raise HTTPException(status_code=422, detail=f"'{k}' is required for {kind}")
    if "url" in out and not re.match(r"^https?://", out["url"]):
        raise HTTPException(status_code=422, detail="URL must start with https://")
    if kind == "whatsapp" and not re.fullmatch(r"[0-9]{5,20}", out["phone_number_id"]):
        raise HTTPException(status_code=422, detail="phone_number_id must be the numeric id from Meta")
    if kind == "whatsapp" and not all(re.fullmatch(r"\+?[0-9]{8,15}", t.strip()) for t in out["to"].split(",")):
        raise HTTPException(status_code=422, detail="'to' must be phone numbers in international format, comma separated")
    if kind == "whatsapp" and "api_version" in out and not re.fullmatch(r"v[0-9]{1,3}\.[0-9]", out["api_version"]):
        raise HTTPException(status_code=422, detail="api_version looks like v21.0")
    if kind == "email":
        addrs = channels.split_list(out["to"])
        if not addrs or len(addrs) > 50 or not all(re.fullmatch(r"[^@\s,]+@[^@\s,]+\.[^@\s,]+", a) for a in addrs):
            raise HTTPException(status_code=422, detail="'to' must be email addresses, comma separated")
        out["to"] = ", ".join(addrs)
    if kind == "sms":
        nums = channels.split_list(out["to"])
        if not nums or not all(re.fullmatch(r"\+[0-9]{8,15}", t) for t in nums + [out["from_number"]]):
            raise HTTPException(status_code=422, detail="Phone numbers must be in international format, e.g. +923001234567")
        if not re.fullmatch(r"AC[0-9a-fA-F]{32}", out["account_sid"]):
            raise HTTPException(status_code=422, detail="account_sid is the Twilio Account SID that starts with AC")
        out["to"] = ", ".join(nums)
    if kind == "telegram" and not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]{20,}", out["bot_token"]):
        raise HTTPException(status_code=422, detail="bot_token should look like 123456:ABC…")
    return out


def channel_out(ch: NotificationChannel) -> dict:
    try:
        cfg = channels.public_config(ch.kind, decrypt_json(ch.config_encrypted))
    except ValueError:
        cfg = {}
    return {"id": str(ch.id), "name": ch.name, "kind": ch.kind, "config": cfg, "min_severity": ch.min_severity, "notify_resolved": ch.notify_resolved,
            "enabled": ch.enabled, "last_sent_at": ch.last_sent_at, "last_error": ch.last_error, "last_error_at": ch.last_error_at, "created_at": ch.created_at}


def _get_channel(db: Session, ctx: OrgCtx, channel_id: uuid.UUID) -> NotificationChannel:
    ch = db.scalar(select(NotificationChannel).where(NotificationChannel.id == channel_id, NotificationChannel.organization_id == ctx.org_id))
    if ch is None:
        raise not_found("Channel")
    return ch


@router.get("/notification-channels")
def list_channels(ctx: OrgCtx = Depends(require("admin")), db: Session = Depends(get_db)):
    rows = db.scalars(select(NotificationChannel).where(NotificationChannel.organization_id == ctx.org_id).order_by(NotificationChannel.created_at)).all()
    return {"items": [channel_out(c) for c in rows]}


@router.post("/notification-channels", status_code=201)
def create_channel(body: ChannelIn, request: Request, ctx: OrgCtx = Depends(require("admin")), db: Session = Depends(get_db)):
    cfg = _clean_config(body.kind, body.config)
    secret = None
    if body.kind == "webhook" and not cfg.get("secret"):
        secret = cfg["secret"] = secrets.token_hex(24)
    ch = NotificationChannel(organization_id=ctx.org_id, name=body.name, kind=body.kind, config_encrypted=encrypt_json(cfg),
                             min_severity=body.min_severity, notify_resolved=body.notify_resolved, enabled=body.enabled)
    db.add(ch)
    db.flush()
    audit.record(db, "channel.created", request=request, org_id=ctx.org_id, actor_id=ctx.user.id, resource_type="channel", resource_id=ch.id, meta={"kind": ch.kind})
    db.commit()
    out = channel_out(ch)
    if secret:
        out["signing_secret"] = secret  # shown once
    return out


@router.patch("/notification-channels/{channel_id}")
def patch_channel(channel_id: uuid.UUID, body: ChannelPatch, request: Request, ctx: OrgCtx = Depends(require("admin")), db: Session = Depends(get_db)):
    ch = _get_channel(db, ctx, channel_id)
    changes = body.model_dump(exclude_unset=True)
    if "config" in changes:
        old = decrypt_json(ch.config_encrypted)
        merged = {**old, **{k: v for k, v in changes.pop("config").items() if str(v).strip() != ""}}  # blank = keep stored secret
        ch.config_encrypted = encrypt_json(_clean_config(ch.kind, merged))
    for k, v in changes.items():
        setattr(ch, k, v)
    audit.record(db, "channel.updated", request=request, org_id=ctx.org_id, actor_id=ctx.user.id, resource_type="channel", resource_id=ch.id)
    db.commit()
    return channel_out(ch)


@router.delete("/notification-channels/{channel_id}")
def delete_channel(channel_id: uuid.UUID, request: Request, ctx: OrgCtx = Depends(require("admin")), db: Session = Depends(get_db)):
    ch = _get_channel(db, ctx, channel_id)
    db.delete(ch)
    audit.record(db, "channel.deleted", request=request, org_id=ctx.org_id, actor_id=ctx.user.id, resource_type="channel", resource_id=ch.id)
    db.commit()
    return {"ok": True}


@router.post("/notification-channels/{channel_id}/test")
def test_channel(channel_id: uuid.UUID, request: Request, ctx: OrgCtx = Depends(require("admin")), db: Session = Depends(get_db)):
    ratelimit.enforce(request, "channel-test", 10, str(ctx.org_id))
    ch = _get_channel(db, ctx, channel_id)
    try:
        channels.send(ch.kind, decrypt_json(ch.config_encrypted), "test", channels.test_payload(ctx.org.name))
    except Exception as exc:  # report the provider's error to the admin
        ch.last_error, ch.last_error_at = str(exc)[:500], utcnow()
        db.commit()
        raise HTTPException(status_code=400, detail=f"Delivery failed: {str(exc)[:300]}")
    ch.last_sent_at, ch.last_error = utcnow(), None
    db.commit()
    return {"ok": True}


# ------------------------------------------------------------------ status page


class StatusPageIn(Strict):
    slug: str = Field(min_length=3, max_length=64, pattern=r"^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$")
    title: str = Field(min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=500)
    enabled: bool = True


def page_out(p: StatusPage | None) -> dict | None:
    if p is None:
        return None
    return {"slug": p.slug, "title": p.title, "description": p.description, "enabled": p.enabled, "url": f"{get_settings().public_url.rstrip('/')}/status/{p.slug}"}


@router.get("/status-page")
def get_status_page(ctx: OrgCtx = Depends(org_ctx), db: Session = Depends(get_db)):
    return {"page": page_out(db.scalar(select(StatusPage).where(StatusPage.organization_id == ctx.org_id)))}


@router.put("/status-page")
def put_status_page(body: StatusPageIn, request: Request, ctx: OrgCtx = Depends(require("admin")), db: Session = Depends(get_db)):
    taken = db.scalar(select(StatusPage).where(StatusPage.slug == body.slug, StatusPage.organization_id != ctx.org_id))
    if taken:
        raise HTTPException(status_code=409, detail="This address is already taken")
    p = db.scalar(select(StatusPage).where(StatusPage.organization_id == ctx.org_id))
    if p is None:
        p = StatusPage(organization_id=ctx.org_id, **body.model_dump())
        db.add(p)
    else:
        for k, v in body.model_dump().items():
            setattr(p, k, v)
    audit.record(db, "status_page.updated", request=request, org_id=ctx.org_id, actor_id=ctx.user.id, resource_type="status_page", meta={"slug": body.slug, "enabled": body.enabled})
    db.commit()
    return {"page": page_out(p)}


@router.get("/public/status/{slug}")
def public_status(slug: str, request: Request, db: Session = Depends(get_db)):
    ratelimit.enforce(request, "public-status", 120)
    p = db.scalar(select(StatusPage).where(StatusPage.slug == slug, StatusPage.enabled.is_(True)))
    if p is None:
        raise not_found("Status page")
    org = db.get(Organization, p.organization_id)
    mons = db.scalars(select(Monitor).where(Monitor.organization_id == p.organization_id, Monitor.public.is_(True), Monitor.enabled.is_(True)).order_by(Monitor.name)).all()
    today = utcnow().date()
    start = today - timedelta(days=29)
    day = cast(MonitorCheck.ts, Date)
    out = []
    for m in mons:
        rows = db.execute(
            select(day, func.count(), func.count().filter(MonitorCheck.ok.is_(True))).where(MonitorCheck.monitor_id == m.id, MonitorCheck.ts >= datetime.combine(start, datetime.min.time(), tzinfo=timezone.utc)).group_by(day)
        ).all()
        by = {r[0]: (r[1], r[2]) for r in rows}
        days = []
        for i in range(30):
            d: date = start + timedelta(days=i)
            t, g = by.get(d, (0, 0))
            days.append({"date": d.isoformat(), "uptime": round(100 * g / t, 2) if t else None})
        tot = sum(v[0] for v in by.values())
        good = sum(v[1] for v in by.values())
        out.append({"name": m.name, "state": m.state, "uptime_30d": round(100 * good / tot, 3) if tot else None, "days": days})
    ids = [m.id for m in mons]
    incidents = []
    if ids:
        rows = db.scalars(select(Alert).where(Alert.monitor_id.in_(ids), Alert.metric == "monitor_down", Alert.triggered_at >= utcnow() - timedelta(days=14)).order_by(Alert.triggered_at.desc()).limit(20)).all()
        names = {m.id: m.name for m in mons}
        incidents = [{"monitor": names.get(a.monitor_id), "title": f"{names.get(a.monitor_id)} was unavailable", "started_at": a.triggered_at,
                      "resolved_at": a.resolved_at, "ongoing": a.state != "resolved"} for a in rows]
    overall = "operational" if all(m["state"] in ("up", "pending") for m in out) else ("major_outage" if all(m["state"] == "down" for m in out) else "partial_outage")
    return {"title": p.title, "description": p.description, "organization": org.name if org else "", "status": overall, "monitors": out,
            "incidents": incidents, "generated_at": utcnow()}
