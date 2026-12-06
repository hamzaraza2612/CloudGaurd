"""Endpoints used by the Linux agent. The control plane never sends commands; responses carry only config."""

import hashlib
import os
from datetime import timedelta
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import PlainTextResponse
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from .. import audit, billing, logindex, ratelimit
from ..config import get_settings
from ..db import get_db, utcnow
from ..deps import AgentCtx, agent_ctx
from ..models import AgentCredential, Container, ContainerEvent, ContainerStat, LogLine, ProcessSnapshot, EnrollmentToken, Organization, Server, ServerHeartbeat, ServerMetric, ServiceInstance, ServiceSample
from ..schemas import AgentHost, ContainerSnapshotIn, EnrollIn, HeartbeatIn, LogLinesIn, MetricsBatchIn, ServicesIn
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
    if body.platform:
        srv.platform = body.platform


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
    if body.agent_cpu_percent is not None or body.agent_rss_bytes is not None:
        srv.agent_cpu_percent, srv.agent_rss_bytes = body.agent_cpu_percent, body.agent_rss_bytes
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
    rows, rejected, procs = [], 0, []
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
                cpu_breakdown=m.cpu_breakdown, cores=m.cores, swap_total=m.swap_total, swap_used=m.swap_used, mem_cached=m.mem_cached,
                mem_buffers=m.mem_buffers, disk_io=[d.model_dump() for d in m.disk_io] or None, tcp=m.tcp, procs_total=m.procs_total,
            )
        )
        if m.processes:
            procs.append((t, m.procs_total, [p.model_dump() for p in m.processes]))
    if rows:
        db.execute(insert(ServerMetric).values(rows).on_conflict_do_nothing(index_elements=["server_id", "ts"]))
        if procs:  # keep the newest process list per batch; history is thinned to one per minute by the agent cadence
            t, total, plist = max(procs, key=lambda x: x[0])
            db.add(ProcessSnapshot(organization_id=srv.organization_id, server_id=srv.id, ts=t, total=total, processes=plist))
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
    existing = {c.docker_id: c for c in db.scalars(select(Container).where(Container.server_id == srv.id, Container.kind != "logsource"))}
    first_sync = not existing
    seen = set()
    events: list[tuple[Container, str, dict]] = []
    for ci in body.containers:
        seen.add(ci.docker_id)
        c = existing.get(ci.docker_id)
        if c is None:
            c = Container(organization_id=srv.organization_id, server_id=srv.id, docker_id=ci.docker_id, name=ci.name, state=ci.state, kind=ci.kind)
            db.add(c)
            if not first_sync:
                events.append((c, "created", {"state": ci.state, "image": ci.image}))
        else:
            if c.state != ci.state:
                ev = {"running": "started", "exited": "stopped", "dead": "died", "restarting": "restarting"}.get(ci.state, "state_changed")
                events.append((c, ev, {"from": c.state, "to": ci.state, "exit_code": ci.exit_code}))
            if (ci.restart_count or 0) > (c.restart_count or 0):
                events.append((c, "restarted", {"restart_count": ci.restart_count, "exit_code": ci.exit_code}))
        c.name, c.image, c.state, c.status = ci.name.lstrip("/"), ci.image, ci.state, ci.status
        c.docker_created_at, c.started_at, c.finished_at = ci.created_at, ci.started_at, ci.finished_at
        c.restart_count, c.exit_code, c.log_driver, c.labels = ci.restart_count, ci.exit_code, ci.log_driver, ci.labels
        c.log_supported = (ci.log_driver or "json-file") in SUPPORTED_LOG_DRIVERS
        c.last_seen_at, c.removed_at, c.namespace = now, None, ci.namespace
    for did, c in existing.items():
        if did not in seen and c.removed_at is None:
            c.removed_at, c.state = now, "removed"
            events.append((c, "removed", {}))
    db.flush()
    by_docker = {c.docker_id: c for c in db.scalars(select(Container).where(Container.server_id == srv.id))}
    stat_rows = []
    for st in body.stats:
        c = by_docker.get(st.docker_id)
        if c is None:
            continue
        t = min(st.ts, now) if st.ts else now
        stat_rows.append(dict(organization_id=srv.organization_id, server_id=srv.id, container_id=c.id, ts=t, **st.model_dump(exclude={"docker_id", "ts"})))
    if stat_rows:
        db.execute(insert(ContainerStat).values(stat_rows))
    for c, ev, data in events:
        db.add(ContainerEvent(organization_id=srv.organization_id, server_id=srv.id, container_id=c.id, ts=now, event=ev, data=data))
    db.commit()
    return {"ok": True, "containers": len(seen)}


@router.post("/services")
def service_samples(body: ServicesIn, request: Request, ctx: AgentCtx = Depends(agent_ctx), db: Session = Depends(get_db)):
    """Local service checks (mysql, postgres, redis, nginx) reported by the agent."""
    _rl(request, ctx)
    billing.require_usable(db, ctx.server.organization_id)
    srv = ctx.server
    now = utcnow()
    srv.last_seen_at = now
    for svc in body.services:
        inst = db.scalar(select(ServiceInstance).where(ServiceInstance.server_id == srv.id, ServiceInstance.kind == svc.kind, ServiceInstance.name == svc.name))
        if inst is None:
            if db.query(ServiceInstance).filter(ServiceInstance.server_id == srv.id).count() >= 50:
                continue
            inst = ServiceInstance(organization_id=srv.organization_id, server_id=srv.id, kind=svc.kind, name=svc.name)
            db.add(inst)
            db.flush()
        ts_ = min(svc.ts, now) if svc.ts else now
        inst.ok, inst.last_error, inst.last_data, inst.last_seen_at = svc.ok, (svc.error or None), svc.data, now
        db.add(ServiceSample(instance_id=inst.id, ts=ts_, ok=svc.ok, data=svc.data))
    db.commit()
    return {"ok": True}


@router.post("/logs/lines")
def log_lines(body: LogLinesIn, request: Request, ctx: AgentCtx = Depends(agent_ctx), db: Session = Depends(get_db)):
    """Searchable lines from a host log source that is not a Docker container (e.g. Windows Event Log)."""
    _rl(request, ctx)
    srv = ctx.server
    billing.require_usable(db, srv.organization_id)
    org = db.get(Organization, srv.organization_id)
    if not (srv.log_collection_enabled and org.log_collection_enabled):
        return {"accepted": 0, "disabled": True}
    now = utcnow()
    key = hashlib.sha256(f"logsource:{body.source}".encode()).hexdigest()
    c = db.scalar(select(Container).where(Container.server_id == srv.id, Container.docker_id == key))
    if c is None:
        if db.query(Container).filter(Container.server_id == srv.id, Container.kind == "logsource").count() >= 20:
            raise HTTPException(status_code=409, detail="Too many log sources on this server")
        c = Container(organization_id=srv.organization_id, server_id=srv.id, docker_id=key, name=body.source, state="running", kind="logsource",
                      log_driver="agent", log_supported=False, first_seen_at=now)
        db.add(c)
        db.flush()
    c.last_seen_at, srv.last_seen_at = now, now
    oldest = now - timedelta(days=get_settings().log_retention_days)
    rows = []
    for ln in body.lines:
        t = ln.ts if ln.ts and ln.ts.tzinfo else (ln.ts.replace(tzinfo=now.tzinfo) if ln.ts else now)
        if t < oldest:
            continue
        msg = ln.message[: logindex.MAX_MESSAGE].replace("\x00", "")
        tid, sid = logindex.trace_ids(msg) if "trace" in msg.lower() else (None, None)
        rows.append(dict(organization_id=srv.organization_id, server_id=srv.id, container_id=c.id, ts=min(t, now), stream="stdout",
                         level=ln.level or logindex.detect_level(msg), message=msg, trace_id=tid, span_id=sid))
    if rows:
        db.execute(insert(LogLine), rows)
    db.commit()
    return {"accepted": len(rows), "source_id": str(c.id)}


@router.get("/install.sh", response_class=PlainTextResponse)
def install_script():
    return PlainTextResponse((AGENT_DIR / "install.sh").read_text(), media_type="text/x-shellscript")


@router.get("/cloudguard-agent.py", response_class=PlainTextResponse)
def agent_source():
    return PlainTextResponse((AGENT_DIR / "cloudguard_agent.py").read_text(), media_type="text/x-python")


@router.get("/cloudguard-agent.service", response_class=PlainTextResponse)
def agent_unit():
    return PlainTextResponse((AGENT_DIR / "cloudguard-agent.service").read_text(), media_type="text/plain")


@router.get("/install.ps1", response_class=PlainTextResponse)
def install_ps1():
    return PlainTextResponse((AGENT_DIR / "windows" / "install.ps1").read_text(), media_type="text/plain")


@router.get("/cloudguard-agent.ps1", response_class=PlainTextResponse)
def agent_ps1():
    return PlainTextResponse((AGENT_DIR / "windows" / "cloudguard-agent.ps1").read_text(), media_type="text/plain")


@router.get("/kubernetes.yaml", response_class=PlainTextResponse)
def kubernetes_manifest(cluster: str = "kubernetes"):
    """Cluster agent manifest with this server's URL filled in; the enrollment token is substituted by the install command."""
    import re as _re

    name = cluster if _re.fullmatch(r"[A-Za-z0-9._-]{1,63}", cluster) else "kubernetes"
    text = (AGENT_DIR / "kubernetes" / "cloudguard-agent.yaml").read_text()
    return PlainTextResponse(text.replace("CLOUDGUARD_URL_HERE", get_settings().agent_url.rstrip("/")).replace("CLOUDGUARD_CLUSTER_NAME_HERE", name),
                             media_type="text/yaml")
