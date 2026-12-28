import uuid
from datetime import timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import func, select, text, update
from sqlalchemy.orm import Session

from .. import audit, billing, ratelimit
from ..config import get_settings
from ..db import get_db, utcnow
from ..liveness import offline_after
from ..deps import OrgCtx, get_server, not_found, org_ctx, require
from ..models import AgentCredential, Container, ContainerDailyLogFile, ContainerEvent, ContainerStat, ProcessSnapshot, EnrollmentToken, Organization, Server, ServerMetric, ServiceInstance, ServiceSample
from ..schemas import EnrollTokenIn, LogCollectionIn, ServerPatchIn
from ..security import new_token, token_hash

router = APIRouter(prefix="/api/v1", tags=["servers"])


def connection_state(srv: Server) -> str:
    if srv.status in ("disabled", "revoked"):
        return srv.status
    if srv.last_seen_at is None:
        return "pending"
    age = (utcnow() - srv.last_seen_at).total_seconds()
    return "online" if age <= offline_after(srv) else "offline"


def server_out(srv: Server, latest: ServerMetric | None = None, containers: int | None = None, org: Organization | None = None) -> dict:
    d = {
        "id": str(srv.id), "name": srv.name, "hostname": srv.hostname, "os_name": srv.os_name, "os_version": srv.os_version,
        "kernel": srv.kernel, "arch": srv.arch, "agent_version": srv.agent_version, "agent_cpu_percent": srv.agent_cpu_percent, "agent_rss_bytes": srv.agent_rss_bytes, "ip_addresses": srv.ip_addresses or [],
        "status": srv.status, "connection": connection_state(srv), "last_seen_at": srv.last_seen_at, "last_metrics_at": srv.last_metrics_at,
        "docker_available": srv.docker_available, "docker_version": srv.docker_version, "docker_error": srv.docker_error,
        "log_collection_enabled": srv.log_collection_enabled, "collect_interval": srv.collect_interval, "created_at": srv.created_at,
        "offline_after_seconds": offline_after(srv), "platform": srv.platform,
    }
    if org is not None:
        d["log_collection_effective"] = srv.log_collection_enabled and org.log_collection_enabled
    if latest is not None:
        d["latest"] = metric_out(latest)
    if containers is not None:
        d["container_count"] = containers
    return d


def metric_out(m: ServerMetric) -> dict:
    return {
        "ts": m.ts, "cpu_percent": m.cpu_percent, "mem_percent": m.mem_percent, "mem_total": m.mem_total, "mem_used": m.mem_used,
        "mem_available": m.mem_available, "swap_percent": m.swap_percent, "load1": m.load1, "load5": m.load5, "load15": m.load15,
        "uptime_seconds": m.uptime_seconds, "disk_percent_max": m.disk_percent_max, "disks": m.disks or [], "interfaces": m.interfaces or [],
        "net_rx_rate": m.net_rx_rate, "net_tx_rate": m.net_tx_rate, "cpu_breakdown": m.cpu_breakdown, "cores": m.cores,
        "swap_total": m.swap_total, "swap_used": m.swap_used, "mem_cached": m.mem_cached, "mem_buffers": m.mem_buffers,
        "disk_io": m.disk_io or [], "tcp": m.tcp, "procs_total": m.procs_total,
    }


def _latest_map(db: Session, server_ids: list[uuid.UUID]) -> dict:
    if not server_ids:
        return {}
    sub = select(ServerMetric.server_id, func.max(ServerMetric.ts).label("ts")).where(ServerMetric.server_id.in_(server_ids)).group_by(ServerMetric.server_id).subquery()
    rows = db.scalars(select(ServerMetric).join(sub, (ServerMetric.server_id == sub.c.server_id) & (ServerMetric.ts == sub.c.ts))).all()
    return {r.server_id: r for r in rows}


def install_command(token: str) -> str:
    base = get_settings().agent_url
    return f"curl -fsSL {base}/api/v1/agent/install.sh | sudo bash -s -- --url {base} --token {token}"


def windows_install_command(token: str) -> str:
    base = get_settings().agent_url
    return f"& ([scriptblock]::Create((irm {base}/api/v1/agent/install.ps1))) -Url {base} -Token {token}"


def kubernetes_install_command(token: str) -> str:
    base = get_settings().agent_url
    return f"curl -fsSL {base}/api/v1/agent/kubernetes.yaml | sed 's/CLOUDGUARD_TOKEN_HERE/{token}/' | kubectl apply -f -"


@router.post("/servers/enrollment-tokens", status_code=201)
def create_enrollment_token(body: EnrollTokenIn, request: Request, ctx: OrgCtx = Depends(require("admin")), db: Session = Depends(get_db)):
    ratelimit.enforce(request, "enroll-token", 30, str(ctx.org_id))
    billing.check_server_limit(db, ctx.org_id)
    raw = new_token("cge_")
    ttl = get_settings().enrollment_token_ttl_minutes
    tok = EnrollmentToken(organization_id=ctx.org_id, token_hash=token_hash(raw), server_name=body.server_name, created_by=ctx.user.id, expires_at=utcnow() + timedelta(minutes=ttl))
    db.add(tok)
    db.flush()
    audit.record(db, "server.enrollment_token_created", request=request, org_id=ctx.org_id, actor_id=ctx.user.id, resource_type="enrollment_token", resource_id=tok.id)
    db.commit()
    # The raw token is returned exactly once.
    return {"id": str(tok.id), "token": raw, "expires_at": tok.expires_at, "install_command": install_command(raw),
            "windows_install_command": windows_install_command(raw), "kubernetes_install_command": kubernetes_install_command(raw), "api_url": get_settings().agent_url}


@router.get("/servers/enrollment-tokens/{token_id}")
def enrollment_status(token_id: uuid.UUID, ctx: OrgCtx = Depends(org_ctx), db: Session = Depends(get_db)):
    tok = db.scalar(select(EnrollmentToken).where(EnrollmentToken.id == token_id, EnrollmentToken.organization_id == ctx.org_id))
    if tok is None:
        raise not_found("Enrollment token")
    return {"id": str(tok.id), "used": tok.used_at is not None, "expired": tok.expires_at <= utcnow(), "server_id": str(tok.server_id) if tok.server_id else None}


@router.get("/servers")
def list_servers(ctx: OrgCtx = Depends(org_ctx), db: Session = Depends(get_db)):
    servers = db.scalars(select(Server).where(Server.organization_id == ctx.org_id, Server.status != "deleted").order_by(Server.name)).all()
    ids = [s.id for s in servers]
    latest = _latest_map(db, ids)
    counts = dict(
        db.execute(
            select(Container.server_id, func.count()).where(Container.server_id.in_(ids), Container.removed_at.is_(None)).group_by(Container.server_id)
        ).all()
    ) if ids else {}
    return {"items": [server_out(s, latest.get(s.id), counts.get(s.id, 0), ctx.org) for s in servers]}


@router.get("/servers/{server_id}")
def get_one(server_id: uuid.UUID, ctx: OrgCtx = Depends(org_ctx), db: Session = Depends(get_db)):
    srv = get_server(db, ctx, server_id)
    count = db.scalar(select(func.count()).select_from(Container).where(Container.server_id == srv.id, Container.removed_at.is_(None)))
    return server_out(srv, _latest_map(db, [srv.id]).get(srv.id), count, ctx.org)


@router.patch("/servers/{server_id}")
def patch_server(server_id: uuid.UUID, body: ServerPatchIn, request: Request, ctx: OrgCtx = Depends(require("admin")), db: Session = Depends(get_db)):
    srv = get_server(db, ctx, server_id)
    changes = body.model_dump(exclude_none=True)
    if srv.status == "revoked" and "status" in changes:
        raise HTTPException(status_code=400, detail="A revoked server cannot be re-enabled. Enroll it again.")
    for k, v in changes.items():
        setattr(srv, k, v)
    if changes:
        action = {"active": "server.enabled", "disabled": "server.disabled"}.get(changes.get("status"), "server.updated")
        audit.record(db, action, request=request, org_id=ctx.org_id, actor_id=ctx.user.id, resource_type="server", resource_id=srv.id, meta=changes)
    db.commit()
    return server_out(srv, org=ctx.org)


def _revoke_creds(db: Session, srv: Server) -> None:
    db.execute(update(AgentCredential).where(AgentCredential.server_id == srv.id, AgentCredential.revoked_at.is_(None)).values(revoked_at=utcnow()))


@router.post("/servers/{server_id}/revoke")
def revoke(server_id: uuid.UUID, request: Request, ctx: OrgCtx = Depends(require("admin")), db: Session = Depends(get_db)):
    srv = get_server(db, ctx, server_id)
    _revoke_creds(db, srv)
    srv.status = "revoked"
    audit.record(db, "server.revoked", request=request, org_id=ctx.org_id, actor_id=ctx.user.id, resource_type="server", resource_id=srv.id)
    db.commit()
    return server_out(srv, org=ctx.org)


@router.delete("/servers/{server_id}")
def delete_server(server_id: uuid.UUID, request: Request, ctx: OrgCtx = Depends(require("admin")), db: Session = Depends(get_db)):
    srv = get_server(db, ctx, server_id)
    _revoke_creds(db, srv)
    srv.status, srv.deleted_at = "deleted", utcnow()
    # Logs of a deleted server become inaccessible now; the cleanup job removes the objects.
    db.execute(update(ContainerDailyLogFile).where(ContainerDailyLogFile.server_id == srv.id).values(expires_at=utcnow()))
    audit.record(db, "server.deleted", request=request, org_id=ctx.org_id, actor_id=ctx.user.id, resource_type="server", resource_id=srv.id, meta={"name": srv.name})
    db.commit()
    return {"ok": True}


@router.patch("/servers/{server_id}/log-collection")
def set_log_collection(server_id: uuid.UUID, body: LogCollectionIn, request: Request, ctx: OrgCtx = Depends(require("admin")), db: Session = Depends(get_db)):
    srv = get_server(db, ctx, server_id)
    srv.log_collection_enabled = body.enabled
    audit.record(db, "logs.collection_changed", request=request, org_id=ctx.org_id, actor_id=ctx.user.id, resource_type="server", resource_id=srv.id, meta={"enabled": body.enabled})
    db.commit()
    return server_out(srv, org=ctx.org)


RANGES = {"1h": (3600, 30), "6h": (6 * 3600, 120), "24h": (86400, 300), "7d": (7 * 86400, 1800)}


@router.get("/servers/{server_id}/metrics")
def metrics(server_id: uuid.UUID, range: Literal["1h", "6h", "24h", "7d"] = "6h", ctx: OrgCtx = Depends(org_ctx), db: Session = Depends(get_db)):
    srv = get_server(db, ctx, server_id)
    span, bucket = RANGES[range]
    since = utcnow() - timedelta(seconds=span)
    rows = db.execute(
        text(
            """
            SELECT date_bin(make_interval(secs => :bucket), ts, TIMESTAMPTZ '2000-01-01') AS bucket_ts,
                   avg(cpu_percent) cpu, avg(mem_percent) mem, max(disk_percent_max) disk,
                   avg(load1) load1, avg(net_rx_rate) rx, avg(net_tx_rate) tx, avg(swap_percent) swap,
                   avg((cpu_breakdown->>'user')::float) c_user, avg((cpu_breakdown->>'system')::float) c_system,
                   avg((cpu_breakdown->>'iowait')::float) c_iowait, avg((cpu_breakdown->>'steal')::float) c_steal,
                   avg(dio.r) disk_read, avg(dio.w) disk_write, max(dio.u) disk_util,
                   avg((tcp->>'established')::float) tcp_est
            FROM server_metrics
            LEFT JOIN LATERAL (
                SELECT sum((d->>'read_bps')::float) r, sum((d->>'write_bps')::float) w, max((d->>'util')::float) u
                FROM jsonb_array_elements(CASE WHEN jsonb_typeof(disk_io) = 'array' THEN disk_io ELSE '[]'::jsonb END) d
            ) dio ON true
            WHERE server_id = :sid AND organization_id = :oid AND ts >= :since
            GROUP BY 1 ORDER BY 1 LIMIT 2000
            """
        ),
        {"bucket": bucket, "sid": srv.id, "oid": ctx.org_id, "since": since},
    ).all()
    r2 = lambda v: None if v is None else round(float(v), 2)  # noqa: E731
    return {
        "range": range, "bucket_seconds": bucket, "since": since, "now": utcnow(),
        "points": [{"ts": r.bucket_ts, "cpu_percent": r2(r.cpu), "mem_percent": r2(r.mem), "disk_percent": r2(r.disk), "load1": r2(r.load1), "net_rx_rate": r2(r.rx), "net_tx_rate": r2(r.tx),
                    "swap_percent": r2(r.swap), "cpu_user": r2(r.c_user), "cpu_system": r2(r.c_system), "cpu_iowait": r2(r.c_iowait), "cpu_steal": r2(r.c_steal),
                    "disk_read_bps": r2(r.disk_read), "disk_write_bps": r2(r.disk_write), "disk_util": r2(r.disk_util), "tcp_established": r2(r.tcp_est)} for r in rows],
    }


def container_out(c: Container) -> dict:
    return {
        "id": str(c.id), "server_id": str(c.server_id), "docker_id": c.docker_id, "short_id": c.docker_id[:12], "name": c.name, "image": c.image,
        "kind": c.kind, "namespace": c.namespace,
        "state": "removed" if c.removed_at else c.state, "status": c.status, "created_at": c.docker_created_at, "started_at": c.started_at,
        "finished_at": c.finished_at, "restart_count": c.restart_count, "exit_code": c.exit_code, "log_driver": c.log_driver,
        "log_supported": c.log_supported, "labels": c.labels or {}, "first_seen_at": c.first_seen_at, "last_seen_at": c.last_seen_at, "removed_at": c.removed_at,
    }


@router.get("/servers/{server_id}/containers")
def list_containers(server_id: uuid.UUID, include_removed: bool = False, ctx: OrgCtx = Depends(org_ctx), db: Session = Depends(get_db)):
    srv = get_server(db, ctx, server_id)
    q = select(Container).where(Container.server_id == srv.id, Container.organization_id == ctx.org_id)
    if not include_removed:
        q = q.where(Container.removed_at.is_(None))
    rows = db.scalars(q.order_by(Container.removed_at.is_not(None), Container.name).limit(1000)).all()
    return {"server": server_out(srv, org=ctx.org), "items": [container_out(c) for c in rows]}


def get_container(db: Session, ctx: OrgCtx, container_id: uuid.UUID) -> tuple[Container, Server]:
    row = db.execute(
        select(Container, Server).join(Server, Server.id == Container.server_id)
        .where(Container.id == container_id, Container.organization_id == ctx.org_id, Server.organization_id == ctx.org_id, Server.status != "deleted")
    ).first()
    if row is None:
        raise not_found("Container")
    return row[0], row[1]


@router.get("/containers/{container_id}")
def get_container_detail(container_id: uuid.UUID, ctx: OrgCtx = Depends(org_ctx), db: Session = Depends(get_db)):
    c, srv = get_container(db, ctx, container_id)
    return {**container_out(c), "server": server_out(srv, org=ctx.org)}


@router.get("/servers/{server_id}/services")
def server_services(server_id: uuid.UUID, ctx: OrgCtx = Depends(org_ctx), db: Session = Depends(get_db)):
    srv = get_server(db, ctx, server_id)
    rows = db.scalars(select(ServiceInstance).where(ServiceInstance.server_id == srv.id).order_by(ServiceInstance.kind, ServiceInstance.name)).all()
    stale = timedelta(seconds=max(srv.collect_interval * 4, 120))
    return {"items": [{"id": str(i.id), "kind": i.kind, "name": i.name, "ok": i.ok and utcnow() - i.last_seen_at <= stale, "stale": utcnow() - i.last_seen_at > stale,
                       "last_error": i.last_error, "data": i.last_data or {}, "last_seen_at": i.last_seen_at} for i in rows]}


@router.get("/services")
def all_services(ctx: OrgCtx = Depends(org_ctx), db: Session = Depends(get_db)):
    """Every database and service check across all hosts, for the Databases page."""
    rows = db.execute(select(ServiceInstance, Server).join(Server, Server.id == ServiceInstance.server_id)
                      .where(ServiceInstance.organization_id == ctx.org_id, Server.status != "deleted")
                      .order_by(ServiceInstance.kind, Server.name, ServiceInstance.name)).all()
    out = []
    for i, srv in rows:
        stale = utcnow() - i.last_seen_at > timedelta(seconds=max(srv.collect_interval * 4, 120))
        out.append({"id": str(i.id), "kind": i.kind, "name": i.name, "server_id": str(srv.id), "server": srv.name, "ok": i.ok and not stale, "stale": stale,
                    "last_error": i.last_error, "data": i.last_data or {}, "last_seen_at": i.last_seen_at})
    return {"items": out}


@router.get("/services/{instance_id}/samples")
def service_history(instance_id: uuid.UUID, hours: int = 6, ctx: OrgCtx = Depends(org_ctx), db: Session = Depends(get_db)):
    inst = db.scalar(select(ServiceInstance).where(ServiceInstance.id == instance_id, ServiceInstance.organization_id == ctx.org_id))
    if inst is None:
        raise not_found("Service")
    hours = max(1, min(hours, 24 * 14))
    rows = db.scalars(select(ServiceSample).where(ServiceSample.instance_id == inst.id, ServiceSample.ts >= utcnow() - timedelta(hours=hours)).order_by(ServiceSample.ts)).all()
    step = max(1, len(rows) // 500)  # thin to at most ~500 points
    return {"kind": inst.kind, "name": inst.name, "points": [{"ts": r.ts, "ok": r.ok, **{k: v for k, v in (r.data or {}).items() if isinstance(v, (int, float))}} for r in rows[::step]]}


@router.get("/servers/{server_id}/events")
def server_events(server_id: uuid.UUID, hours: int = 24, ctx: OrgCtx = Depends(org_ctx), db: Session = Depends(get_db)):
    srv = get_server(db, ctx, server_id)
    hours = max(1, min(hours, 24 * 14))
    rows = db.execute(
        select(ContainerEvent, Container.name).join(Container, Container.id == ContainerEvent.container_id)
        .where(ContainerEvent.server_id == srv.id, ContainerEvent.ts >= utcnow() - timedelta(hours=hours)).order_by(ContainerEvent.ts.desc()).limit(200)
    ).all()
    return {"items": [{"ts": e.ts, "event": e.event, "container_id": str(e.container_id), "container": name, "data": e.data} for e, name in rows]}


@router.get("/servers/{server_id}/processes")
def server_processes(server_id: uuid.UUID, at: str | None = None, ctx: OrgCtx = Depends(org_ctx), db: Session = Depends(get_db)):
    """Latest process list, or the one closest before `at` (ISO time) for incident look-back."""
    from datetime import datetime

    srv = get_server(db, ctx, server_id)
    q = select(ProcessSnapshot).where(ProcessSnapshot.server_id == srv.id, ProcessSnapshot.organization_id == ctx.org_id)
    if at:
        try:
            q = q.where(ProcessSnapshot.ts <= datetime.fromisoformat(at.replace("Z", "+00:00")))
        except ValueError:
            raise HTTPException(422, "at must be an ISO timestamp")
    snap = db.scalar(q.order_by(ProcessSnapshot.ts.desc()).limit(1))
    if snap is None:
        return {"ts": None, "total": None, "items": []}
    return {"ts": snap.ts, "total": snap.total, "items": snap.processes}


def _stat_out(st: ContainerStat | None) -> dict | None:
    if st is None:
        return None
    return {"ts": st.ts, "cpu_percent": st.cpu_percent, "mem_used": st.mem_used, "mem_limit": st.mem_limit, "net_rx_rate": st.net_rx_rate,
            "net_tx_rate": st.net_tx_rate, "blk_read_rate": st.blk_read_rate, "blk_write_rate": st.blk_write_rate, "pids": st.pids}


@router.get("/servers/{server_id}/container-stats")
def server_container_stats(server_id: uuid.UUID, ctx: OrgCtx = Depends(org_ctx), db: Session = Depends(get_db)):
    """Latest resource usage per live container on a host."""
    srv = get_server(db, ctx, server_id)
    sub = (select(ContainerStat.container_id, func.max(ContainerStat.ts).label("ts"))
           .where(ContainerStat.server_id == srv.id, ContainerStat.ts >= utcnow() - timedelta(minutes=15)).group_by(ContainerStat.container_id).subquery())
    rows = db.execute(select(ContainerStat, Container.name).join(sub, (ContainerStat.container_id == sub.c.container_id) & (ContainerStat.ts == sub.c.ts))
                      .join(Container, Container.id == ContainerStat.container_id).where(Container.removed_at.is_(None))).all()
    return {"items": sorted(({"container_id": str(st.container_id), "name": name, **_stat_out(st)} for st, name in rows), key=lambda x: -(x["cpu_percent"] or 0))}


@router.get("/containers/{container_id}/stats")
def container_stats(container_id: uuid.UUID, range: Literal["1h", "6h", "24h", "7d"] = "6h", ctx: OrgCtx = Depends(org_ctx), db: Session = Depends(get_db)):
    c, _ = get_container(db, ctx, container_id)
    span, bucket = RANGES[range]
    since = utcnow() - timedelta(seconds=span)
    rows = db.execute(
        text(
            """
            SELECT date_bin(make_interval(secs => :bucket), ts, TIMESTAMPTZ '2000-01-01') AS bucket_ts, avg(cpu_percent) cpu, avg(mem_used) mem,
                   max(mem_limit) lim, avg(net_rx_rate) rx, avg(net_tx_rate) tx, avg(blk_read_rate) br, avg(blk_write_rate) bw, max(pids) pids
            FROM container_stats WHERE container_id = :cid AND organization_id = :oid AND ts >= :since GROUP BY 1 ORDER BY 1 LIMIT 2000
            """
        ),
        {"bucket": bucket, "cid": c.id, "oid": ctx.org_id, "since": since},
    ).all()
    r2 = lambda v: None if v is None else round(float(v), 2)  # noqa: E731
    return {"range": range, "bucket_seconds": bucket, "points": [
        {"ts": r.bucket_ts, "cpu_percent": r2(r.cpu), "mem_used": r2(r.mem), "mem_limit": r.lim, "net_rx_rate": r2(r.rx), "net_tx_rate": r2(r.tx),
         "blk_read_rate": r2(r.br), "blk_write_rate": r2(r.bw), "pids": r.pids} for r in rows]}
