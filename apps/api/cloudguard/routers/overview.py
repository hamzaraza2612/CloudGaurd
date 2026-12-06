"""Fleet-wide views: the overview page and the all-containers list."""
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Query
from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from ..db import get_db, utcnow
from ..deps import OrgCtx, org_ctx
from ..models import (Alert, Container, ContainerEvent, ContainerStat, Deployment, EscalationPolicy, Invitation, Monitor, NotificationChannel,
                      OrganizationMember, Server, ServerMetric, Span)
from .servers import connection_state

router = APIRouter(prefix="/api/v1", tags=["overview"])

EPOCH = datetime(2000, 1, 1, tzinfo=timezone.utc)
STATS_FRESH = timedelta(minutes=3)  # container stats older than this describe a container that stopped reporting


def _bucket(minutes: int) -> int:
    return max(60, int(minutes * 60 / 40))


def _latest_stats(db: Session, server_ids: list) -> dict:
    """Newest stats sample per container, only if recent."""
    if not server_ids:
        return {}
    rows = db.scalars(
        select(ContainerStat).where(ContainerStat.server_id.in_(server_ids), ContainerStat.ts >= utcnow() - STATS_FRESH)
        .distinct(ContainerStat.container_id).order_by(ContainerStat.container_id, ContainerStat.ts.desc())
    ).all()
    return {r.container_id: r for r in rows}


def _stat_out(st: ContainerStat | None) -> dict:
    if st is None:
        return {"cpu_percent": None, "mem_used": None, "mem_limit": None, "mem_percent": None, "net_rx_rate": None, "net_tx_rate": None,
                "blk_read_rate": None, "blk_write_rate": None, "pids": None}
    limit = st.mem_limit if st.mem_limit and st.mem_limit < 2 ** 60 else None
    return {"cpu_percent": st.cpu_percent, "mem_used": st.mem_used, "mem_limit": limit,
            "mem_percent": round(100.0 * st.mem_used / limit, 1) if limit and st.mem_used is not None else None,
            "net_rx_rate": st.net_rx_rate, "net_tx_rate": st.net_tx_rate, "blk_read_rate": st.blk_read_rate, "blk_write_rate": st.blk_write_rate, "pids": st.pids}


def _event_text(ev: ContainerEvent, name: str) -> tuple[str, str]:
    d = ev.data or {}
    code = d.get("exit_code")
    if ev.event == "stopped":
        if code == 137:
            return f"{name} was killed (exit 137, out of memory or SIGKILL)", "critical"
        if code not in (None, 0):
            return f"{name} stopped with exit code {code}", "warning"
        return f"{name} stopped", "info"
    if ev.event == "restarted":
        n = d.get("restart_count")
        return (f"{name} restarted ({n} restarts so far)" if n else f"{name} restarted"), "warning"
    if ev.event == "started":
        return f"{name} started", "info"
    if ev.event == "created":
        return f"{name} was created", "info"
    if ev.event == "removed":
        return f"{name} was removed", "info"
    return f"{name}: {ev.event.replace('_', ' ')}", "info"


@router.get("/overview")
def overview(minutes: int = Query(60, ge=15, le=10080), ctx: OrgCtx = Depends(org_ctx), db: Session = Depends(get_db)):
    now = utcnow()
    since = now - timedelta(minutes=minutes)
    bucket = _bucket(minutes)
    servers = db.scalars(select(Server).where(Server.organization_id == ctx.org_id, Server.status != "deleted").order_by(Server.name)).all()
    ids = [s.id for s in servers]
    names = {s.id: s.name for s in servers}
    b = func.date_bin(timedelta(seconds=bucket), ServerMetric.ts, EPOCH).label("bucket_ts")

    # per-host sparkline and latest values
    per_host = db.execute(
        select(ServerMetric.server_id, b, func.avg(ServerMetric.cpu_percent).label("cpu"), func.avg(ServerMetric.mem_percent).label("mem"))
        .where(ServerMetric.organization_id == ctx.org_id, ServerMetric.ts >= since).group_by(ServerMetric.server_id, b).order_by(b)
    ).all() if ids else []
    spark: dict = {}
    for r in per_host:
        spark.setdefault(r.server_id, []).append({"t": r.bucket_ts, "cpu": round(r.cpu, 1) if r.cpu is not None else None,
                                                  "mem": round(r.mem, 1) if r.mem is not None else None})
    latest = {m.server_id: m for m in db.scalars(
        select(ServerMetric).where(ServerMetric.server_id.in_(ids)).distinct(ServerMetric.server_id).order_by(ServerMetric.server_id, ServerMetric.ts.desc())
    ).all()} if ids else {}

    # fleet series: one line per host for CPU and memory, plus total network
    fleet = db.execute(
        select(b, func.sum(ServerMetric.net_rx_rate).label("rx"), func.sum(ServerMetric.net_tx_rate).label("tx"),
               func.avg(ServerMetric.cpu_percent).label("cpu"), func.avg(ServerMetric.mem_percent).label("mem"))
        .where(ServerMetric.organization_id == ctx.org_id, ServerMetric.ts >= since).group_by(b).order_by(b)
    ).all() if ids else []

    # containers
    conts = db.execute(select(Container, Server.name).join(Server, Server.id == Container.server_id)
                       .where(Container.organization_id == ctx.org_id, Container.removed_at.is_(None), Container.kind != "logsource")).all()
    stats = _latest_stats(db, ids)
    by_state: dict = {}
    per_server: dict = {}
    items = []
    for c, sname in conts:
        by_state[c.state] = by_state.get(c.state, 0) + 1
        ps = per_server.setdefault(c.server_id, {"running": 0, "total": 0})
        ps["total"] += 1
        ps["running"] += c.state == "running"
        st = stats.get(c.id)
        if st is not None:
            items.append({"id": str(c.id), "name": c.name, "server": sname, "server_id": str(c.server_id), "image": c.image, "kind": c.kind, **_stat_out(st)})
    problem = [{"id": str(c.id), "name": c.name, "server": sname, "state": c.state, "exit_code": c.exit_code, "restart_count": c.restart_count, "status": c.status}
               for c, sname in conts if c.state in ("restarting", "dead") or (c.state == "exited" and c.exit_code not in (None, 0))]
    top_cpu = sorted((i for i in items if i["cpu_percent"] is not None), key=lambda i: -i["cpu_percent"])[:8]
    top_mem = sorted((i for i in items if i["mem_used"] is not None), key=lambda i: -i["mem_used"])[:8]

    # alerts and events
    open_alerts = db.execute(select(Alert, Server.name).outerjoin(Server, Server.id == Alert.server_id)
                             .where(Alert.organization_id == ctx.org_id, Alert.state != "resolved")
                             .order_by(Alert.triggered_at.desc()).limit(200)).all()
    sev_rank = {"critical": 0, "warning": 1, "info": 2}
    alerts = sorted(({"id": str(a.id), "title": a.title, "severity": a.severity, "state": a.state, "triggered_at": a.triggered_at, "server": sname}
                     for a, sname in open_alerts), key=lambda x: (sev_rank.get(x["severity"], 3), -x["triggered_at"].timestamp()))
    day = now - timedelta(hours=24)
    events = []
    for ev, cname, sname in db.execute(
        select(ContainerEvent, Container.name, Server.name).join(Container, Container.id == ContainerEvent.container_id).join(Server, Server.id == ContainerEvent.server_id)
        .where(ContainerEvent.organization_id == ctx.org_id, ContainerEvent.ts >= day, ContainerEvent.event.in_(("stopped", "restarted", "removed", "created")))
        .order_by(ContainerEvent.ts.desc()).limit(40)
    ).all():
        text, sev = _event_text(ev, cname)
        events.append({"ts": ev.ts, "kind": "container", "text": text, "severity": sev, "server": sname, "href": f"/containers/{ev.container_id}"})
    for a, sname in db.execute(select(Alert, Server.name).outerjoin(Server, Server.id == Alert.server_id)
                               .where(Alert.organization_id == ctx.org_id, Alert.triggered_at >= day).order_by(Alert.triggered_at.desc()).limit(30)).all():
        events.append({"ts": a.triggered_at, "kind": "alert", "text": f"Alert: {a.title}", "severity": a.severity, "server": sname, "href": f"/alerts/{a.id}"})
        if a.resolved_at and a.resolved_at >= day:
            events.append({"ts": a.resolved_at, "kind": "resolved", "text": f"Resolved: {a.title}", "severity": "ok", "server": sname, "href": f"/alerts/{a.id}"})
    for d in db.scalars(select(Deployment).where(Deployment.organization_id == ctx.org_id, Deployment.ts >= day).order_by(Deployment.ts.desc()).limit(20)).all():
        events.append({"ts": d.ts, "kind": "deploy", "text": f"Deployed {d.service} {d.version or ''}".strip(), "severity": "info", "server": None,
                       "href": f"/apm/{d.service}"})
    events.sort(key=lambda e: e["ts"], reverse=True)

    hosts = []
    for s in servers:
        m = latest.get(s.id)
        ps = per_server.get(s.id, {"running": 0, "total": 0})
        hosts.append({
            "id": str(s.id), "name": s.name, "state": connection_state(s), "platform": s.platform, "os": " ".join(x for x in (s.os_name, s.os_version) if x) or None,
            "cpu": m.cpu_percent if m else None, "mem": m.mem_percent if m else None, "disk": m.disk_percent_max if m else None,
            "load1": m.load1 if m else None, "net_rx_rate": m.net_rx_rate if m else None, "net_tx_rate": m.net_tx_rate if m else None,
            "uptime_seconds": m.uptime_seconds if m else None, "last_seen_at": s.last_seen_at,
            "containers_running": ps["running"], "containers_total": ps["total"], "spark": spark.get(s.id, []),
        })
    states = [h["state"] for h in hosts]
    return {
        "minutes": minutes, "bucket_seconds": bucket,
        "summary": {
            "hosts": len(hosts), "online": states.count("online"), "offline": states.count("offline"), "pending": states.count("pending"),
            "containers": sum(by_state.values()), "containers_by_state": by_state, "containers_problem": len(problem),
            "restarts": sum((c.restart_count or 0) for c, _ in conts),
            "container_cpu": round(sum(i["cpu_percent"] or 0 for i in items), 1), "container_mem": sum(i["mem_used"] or 0 for i in items),
            "alerts_open": len(alerts), "alerts_critical": sum(1 for a in alerts if a["severity"] == "critical"),
        },
        "fleet": [{"t": r.bucket_ts, "cpu": round(r.cpu, 1) if r.cpu is not None else None, "mem": round(r.mem, 1) if r.mem is not None else None,
                   "rx": r.rx, "tx": r.tx} for r in fleet],
        "hosts": hosts, "top_cpu": top_cpu, "top_mem": top_mem, "problem_containers": problem[:10],
        "alerts": alerts[:8], "events": events[:20],
    }


@router.get("/containers")
def all_containers(
    state: str | None = Query(None, max_length=32), server_id: uuid.UUID | None = None, q: str | None = Query(None, max_length=120),
    include_removed: bool = False, ctx: OrgCtx = Depends(org_ctx), db: Session = Depends(get_db),
):
    """Every container on every server with its latest Docker stats (the fleet containers page)."""
    cond = [Container.organization_id == ctx.org_id, Container.kind != "logsource"]
    if not include_removed:
        cond.append(Container.removed_at.is_(None))
    if state == "problem":
        cond.append(Container.state.in_(("restarting", "dead", "exited")))
    elif state:
        cond.append(Container.state == state)
    if server_id:
        cond.append(Container.server_id == server_id)
    if q:
        like = f"%{q.lower()}%"
        cond.append(func.lower(Container.name).like(like) | func.lower(func.coalesce(Container.image, "")).like(like))
    rows = db.execute(select(Container, Server.name).join(Server, and_(Server.id == Container.server_id, Server.status != "deleted"))
                      .where(*cond).order_by(Server.name, Container.name).limit(2000)).all()
    stats = _latest_stats(db, list({c.server_id for c, _ in rows}))
    items = [{"id": str(c.id), "name": c.name, "image": c.image, "state": c.state, "status": c.status, "kind": c.kind, "namespace": c.namespace,
              "server": sname, "server_id": str(c.server_id), "restart_count": c.restart_count, "exit_code": c.exit_code, "started_at": c.started_at,
              "log_supported": c.log_supported, **_stat_out(stats.get(c.id))} for c, sname in rows]
    return {"items": items, "total": len(items)}


# ------------------------------------------------------------------ getting started
@router.get("/onboarding")
def onboarding(ctx: OrgCtx = Depends(org_ctx), db: Session = Depends(get_db)):
    """A short, ordered checklist of the set-up most teams need, with what is already done."""
    org = ctx.org_id

    def has(model, *where) -> bool:
        return db.scalar(select(model.id).where(model.organization_id == org, *where).limit(1)) is not None

    team = (db.scalar(select(func.count()).select_from(OrganizationMember).where(OrganizationMember.organization_id == org)) or 0) > 1 \
        or has(Invitation, Invitation.accepted_at.is_(None), Invitation.revoked_at.is_(None), Invitation.expires_at > utcnow())
    steps = [
        ("host", "Install the agent on a server", "One command; metrics, Docker containers and logs appear within a minute.", "/servers/new", "admin",
         has(Server, Server.last_seen_at.is_not(None), Server.status != "deleted")),
        ("channel", "Choose where alerts go", "Email, Slack, Telegram, WhatsApp, SMS or a webhook.", "/channels", "admin",
         has(NotificationChannel, NotificationChannel.enabled.is_(True))),
        ("uptime", "Watch your website", "Get told when a URL or port stops answering or its certificate is about to expire.", "/uptime", "operator", has(Monitor)),
        ("team", "Invite your team", "Give people viewer, operator or admin access.", "/team", "admin", team),
        ("oncall", "Decide who gets woken up", "An escalation policy pages the person on call and moves on if nobody answers.", "/oncall", "admin", has(EscalationPolicy)),
        ("apm", "Connect an application (optional)", "Traces, errors and slow requests from any OpenTelemetry app.", "/apm/setup", "admin", has(Span)),
        ("mfa", "Protect your account with 2FA", "A code from your phone at sign-in.", "/profile", "viewer", ctx.user.totp_enabled_at is not None),
    ]
    items = [{"id": i, "title": t, "detail": d, "href": h, "role": r, "done": bool(done)} for i, t, d, h, r, done in steps]
    return {"steps": items, "done": sum(1 for x in items if x["done"]), "total": len(items)}
