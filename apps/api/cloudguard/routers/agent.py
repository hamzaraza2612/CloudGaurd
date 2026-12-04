"""Endpoints used by the Linux agent. The control plane never sends commands; responses carry only config."""

import os
from datetime import timedelta
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import PlainTextResponse
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from .. import audit, billing, ratelimit
from ..config import get_settings
from ..db import get_db, utcnow
from ..deps import AgentCtx, agent_ctx
from ..models import AgentCredential, Container, EnrollmentToken, Organization, Server, ServerHeartbeat, ServerMetric
from ..schemas import AgentHost, ContainerSnapshotIn, EnrollIn, HeartbeatIn, MetricsBatchIn
from ..security import new_token, token_hash

router = APIRouter(prefix="/api/v1/agent", tags=["agent"])
SUPPORTED_LOG_DRIVERS = {"json-file", "local", "journald"}
AGENT_DIR = Path(os.environ.get("CG_AGENT_DIST_DIR") or Path(__file__).resolve().parents[3] / "agent")


def _rl(request: Request, ctx: AgentCtx | None = None) -> None:
    s = get_settings()
    ratelimit.enforce(request, "agent", s.rl_agent_per_minute, str(ctx.server.id) if ctx else "")


def agent_config(db: Session, srv: Server) -> dict:
    org = db.get(Organization, srv.organization_id)
    s = get_settings()
    interval = max(s.agent_min_interval, min(s.agent_max_interval, srv.collect_interval))
    return {
        "server_id": str(srv.id),
        "interval_seconds": interval,
        "log_collection_enabled": bool(srv.log_collection_enabled and org.log_collection_enabled),
        "log_retention_days": s.log_retention_days,
        "max_chunk_bytes": s.log_chunk_max_uncompressed_bytes,
    }


def _apply_host(srv: Server, body: AgentHost) -> None:
    srv.hostname, srv.os_name, srv.os_version = body.hostname, body.os_name, body.os_version
    srv.kernel, srv.arch, srv.agent_version, srv.ip_addresses = body.kernel, body.arch, body.agent_version, body.ip_addresses


@router.post("/enroll", status_code=201)
def enroll(body: EnrollIn, request: Request, db: Session = Depends(get_db)):
    ratelimit.enforce(request, "agent-enroll", get_settings().rl_enroll_per_minute)
    tok = db.scalar(select(EnrollmentToken).where(EnrollmentToken.token_hash == token_hash(body.token)).with_for_update())
    if tok is None or tok.used_at is not None or tok.expires_at <= utcnow():
        raise HTTPException(status_code=401, detail="Enrollment token is invalid, already used, or expired")
    billing.check_server_limit(db, tok.organization_id)
    srv = Server(organization_id=tok.organization_id, name=tok.server_name or body.hostname, collect_interval=get_settings().agent_default_interval)
    _apply_host(srv, body)
    db.add(srv)
    db.flush()
    secret = new_token(nbytes=32)
    cred = AgentCredential(organization_id=srv.organization_id, server_id=srv.id, secret_hash=token_hash(secret))
    db.add(cred)
    db.flush()
    tok.used_at, tok.server_id = utcnow(), srv.id
    audit.record(db, "server.enrolled", request=request, org_id=srv.organization_id, actor_type="agent", resource_type="server", resource_id=srv.id, meta={"hostname": body.hostname})
    db.commit()
    return {"server_id": str(srv.id), "credential": f"cga_{cred.id.hex}_{secret}", "config": agent_config(db, srv)}


@router.post("/heartbeat")
def heartbeat(body: HeartbeatIn, request: Request, ctx: AgentCtx = Depends(agent_ctx), db: Session = Depends(get_db)):
    _rl(request, ctx)
    srv = ctx.server
    now = utcnow()
    _apply_host(srv, body)
    srv.last_seen_at = now
    if body.docker_available is not None:
        srv.docker_available, srv.docker_version, srv.docker_error = body.docker_available, body.docker_version, body.docker_error
    db.add(ServerHeartbeat(organization_id=srv.organization_id, server_id=srv.id, ts=now, agent_version=body.agent_version, queue_size=body.queue_size))
    db.commit()
    return {"ok": True, "server_time": now, "config": agent_config(db, srv)}


@router.post("/metrics")
def ingest_metrics(body: MetricsBatchIn, request: Request, ctx: AgentCtx = Depends(agent_ctx), db: Session = Depends(get_db)):
    _rl(request, ctx)
    srv = ctx.server
    billing.require_usable(db, srv.organization_id)
    now = utcnow()
    oldest = now - timedelta(days=get_settings().metric_retention_days)
    rows, rejected = [], 0
    for m in body.samples:
        t = m.ts if m.ts.tzinfo else m.ts.replace(tzinfo=now.tzinfo)
        if t > now + timedelta(minutes=5) or t < oldest:
            rejected += 1
            continue
        ifaces = [i.model_dump() for i in m.interfaces]
        rows.append(
            dict(
                organization_id=srv.organization_id, server_id=srv.id, ts=t, cpu_percent=m.cpu_percent, mem_total=m.mem_total, mem_used=m.mem_used,
                mem_available=m.mem_available, mem_percent=m.mem_percent, swap_percent=m.swap_percent, load1=m.load1, load5=m.load5, load15=m.load15,
                uptime_seconds=m.uptime_seconds, disks=[d.model_dump() for d in m.disks], disk_percent_max=max((d.percent for d in m.disks), default=None),
                interfaces=ifaces, net_rx_bytes=sum(i["rx_bytes"] for i in ifaces if i["name"] != "lo"),
                net_tx_bytes=sum(i["tx_bytes"] for i in ifaces if i["name"] != "lo"), net_rx_rate=m.net_rx_rate, net_tx_rate=m.net_tx_rate,
            )
        )
    if rows:
        db.execute(insert(ServerMetric).values(rows).on_conflict_do_nothing(index_elements=["server_id", "ts"]))
        latest = max(r["ts"] for r in rows)
        if srv.last_metrics_at is None or latest > srv.last_metrics_at:
            srv.last_metrics_at = latest
    srv.last_seen_at = now
    db.commit()
    return {"accepted": len(rows), "rejected": rejected}


@router.post("/containers/snapshot")
def container_snapshot(body: ContainerSnapshotIn, request: Request, ctx: AgentCtx = Depends(agent_ctx), db: Session = Depends(get_db)):
    _rl(request, ctx)
    srv = ctx.server
    now = utcnow()
    srv.docker_available, srv.docker_version, srv.docker_error = body.docker_available, body.docker_version, body.docker_error
    srv.last_seen_at = now
    if not body.docker_available:
        db.commit()
        return {"ok": True, "containers": 0}
    existing = {c.docker_id: c for c in db.scalars(select(Container).where(Container.server_id == srv.id))}
    seen = set()
    for ci in body.containers:
        seen.add(ci.docker_id)
        c = existing.get(ci.docker_id)
        if c is None:
            c = Container(organization_id=srv.organization_id, server_id=srv.id, docker_id=ci.docker_id, name=ci.name, state=ci.state)
            db.add(c)
        c.name, c.image, c.state, c.status = ci.name.lstrip("/"), ci.image, ci.state, ci.status
        c.docker_created_at, c.started_at, c.finished_at = ci.created_at, ci.started_at, ci.finished_at
        c.restart_count, c.exit_code, c.log_driver, c.labels = ci.restart_count, ci.exit_code, ci.log_driver, ci.labels
        c.log_supported = (ci.log_driver or "json-file") in SUPPORTED_LOG_DRIVERS
        c.last_seen_at, c.removed_at = now, None
    for did, c in existing.items():
        if did not in seen and c.removed_at is None:
            c.removed_at, c.state = now, "removed"
    db.commit()
    return {"ok": True, "containers": len(seen)}


@router.get("/install.sh", response_class=PlainTextResponse)
def install_script():
    return PlainTextResponse((AGENT_DIR / "install.sh").read_text(), media_type="text/x-shellscript")


@router.get("/cloudguard-agent.py", response_class=PlainTextResponse)
def agent_source():
    return PlainTextResponse((AGENT_DIR / "cloudguard_agent.py").read_text(), media_type="text/x-python")


@router.get("/cloudguard-agent.service", response_class=PlainTextResponse)
def agent_unit():
    return PlainTextResponse((AGENT_DIR / "cloudguard-agent.service").read_text(), media_type="text/plain")
