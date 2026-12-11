"""Infrastructure dashboard: every host (or a chosen few) on one screen, Grafana style.

One call returns what the dashboard draws: the hosts with their latest values, one series per host for each panel,
and the busiest containers. Series come from the agent's samples (every 30 s by default), averaged per bucket.
"""

import uuid
from datetime import timedelta

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from ..db import get_db, utcnow
from ..deps import OrgCtx, org_ctx
from ..models import Alert, Container, Server, ServerMetric
from .servers import connection_state

router = APIRouter(prefix="/api/v1", tags=["infrastructure"])

# panel key -> SQL expression per sample (averaged per bucket, except where noted)
HOST_SERIES = {
    "cpu": "avg(cpu_percent)",
    "iowait": "avg((cpu_breakdown->>'iowait')::float)",
    "mem": "avg(mem_percent)",
    "mem_used": "avg(mem_used)",
    "swap": "avg(swap_percent)",
    "load1": "avg(load1)",
    "disk": "max(disk_percent_max)",
    "disk_read": "avg(dio.r)",
    "disk_write": "avg(dio.w)",
    "disk_util": "max(dio.u)",
    "net_rx": "avg(net_rx_rate)",
    "net_tx": "avg(net_tx_rate)",
    "tcp": "avg((tcp->>'established')::float)",
    "procs": "avg(procs_total)",
}

CONTAINER_TOP = 8


def _bucket(minutes: int) -> int:
    return max(30, (minutes * 60 // 120) // 30 * 30 or 30)  # about 120 points, in whole agent intervals


@router.get("/infra/dashboard")
def dashboard(minutes: int = Query(60, ge=5, le=10080), servers: str | None = Query(None, max_length=4000),
              ctx: OrgCtx = Depends(org_ctx), db: Session = Depends(get_db)):
    bucket = _bucket(minutes)
    since = utcnow() - timedelta(minutes=minutes)
    all_hosts = db.scalars(select(Server).where(Server.organization_id == ctx.org_id, Server.status != "deleted").order_by(Server.name)).all()
    wanted = set()
    for part in (servers or "").split(","):
        try:
            wanted.add(uuid.UUID(part.strip()))
        except ValueError:
            continue
    hosts = [h for h in all_hosts if not wanted or h.id in wanted]
    ids = [h.id for h in hosts]

    latest = {}
    if ids:
        for m in db.scalars(select(ServerMetric).where(ServerMetric.server_id.in_(ids), ServerMetric.ts >= utcnow() - timedelta(minutes=10))
                            .distinct(ServerMetric.server_id).order_by(ServerMetric.server_id, ServerMetric.ts.desc())).all():
            latest[m.server_id] = m

    series: dict[str, dict[str, list]] = {k: {} for k in HOST_SERIES}
    if ids:
        cols = ", ".join(f"{expr} AS {k}" for k, expr in HOST_SERIES.items())
        rows = db.execute(text(f"""
            SELECT server_id, date_bin(make_interval(secs => :bucket), ts, TIMESTAMPTZ '2000-01-01') AS t, {cols}
            FROM server_metrics
            LEFT JOIN LATERAL (
                SELECT sum((d->>'read_bps')::float) r, sum((d->>'write_bps')::float) w, max((d->>'util')::float) u
                FROM jsonb_array_elements(CASE WHEN jsonb_typeof(disk_io) = 'array' THEN disk_io ELSE '[]'::jsonb END) d
            ) dio ON true
            WHERE organization_id = :oid AND server_id = ANY(:ids) AND ts >= :since
            GROUP BY 1, 2 ORDER BY 2 LIMIT 50000"""), {"bucket": bucket, "oid": ctx.org_id, "ids": ids, "since": since}).mappings().all()
        for r in rows:
            sid = str(r["server_id"])
            for k in HOST_SERIES:
                v = r[k]
                series[k].setdefault(sid, []).append({"t": r["t"], "v": None if v is None else round(float(v), 2)})

    # busiest containers in the window, with their CPU and memory over time
    containers = []
    if ids:
        top = db.execute(text("""
            SELECT container_id, avg(cpu_percent) cpu, avg(mem_used) mem FROM container_stats
            WHERE organization_id = :oid AND server_id = ANY(:ids) AND ts >= :since
            GROUP BY 1 ORDER BY avg(cpu_percent) DESC NULLS LAST LIMIT :n"""),
            {"oid": ctx.org_id, "ids": ids, "since": since, "n": CONTAINER_TOP}).all()
        top_mem = db.execute(text("""
            SELECT container_id FROM container_stats
            WHERE organization_id = :oid AND server_id = ANY(:ids) AND ts >= :since
            GROUP BY 1 ORDER BY avg(mem_used) DESC NULLS LAST LIMIT :n"""),
            {"oid": ctx.org_id, "ids": ids, "since": since, "n": CONTAINER_TOP}).scalars().all()
        cids = list(dict.fromkeys([r.container_id for r in top] + list(top_mem)))
        if cids:
            meta = {c.id: c for c in db.scalars(select(Container).where(Container.id.in_(cids))).all()}
            pts = db.execute(text("""
                SELECT container_id, date_bin(make_interval(secs => :bucket), ts, TIMESTAMPTZ '2000-01-01') bt,
                       avg(cpu_percent) cpu, avg(mem_used) mem
                FROM container_stats WHERE organization_id = :oid AND container_id = ANY(:cids) AND ts >= :since
                GROUP BY 1, 2 ORDER BY 2"""), {"bucket": bucket, "oid": ctx.org_id, "cids": cids, "since": since}).all()
            by: dict = {}
            for p in pts:
                d = by.setdefault(p.container_id, {"cpu": [], "mem": []})
                d["cpu"].append({"t": p.bt, "v": None if p.cpu is None else round(float(p.cpu), 2)})
                d["mem"].append({"t": p.bt, "v": None if p.mem is None else float(p.mem)})
            host_name = {h.id: h.name for h in hosts}
            cpu_rank = {r.container_id: i for i, r in enumerate(top)}
            mem_rank = {c: i for i, c in enumerate(top_mem)}
            for cid in cids:
                c = meta.get(cid)
                if c is None:
                    continue
                containers.append({"id": str(cid), "name": c.name, "host": host_name.get(c.server_id), "state": c.state,
                                   "cpu_rank": cpu_rank.get(cid), "mem_rank": mem_rank.get(cid), **by.get(cid, {"cpu": [], "mem": []})})

    running = db.scalar(select(func.count()).select_from(Container).where(
        Container.organization_id == ctx.org_id, Container.server_id.in_(ids), Container.state == "running", Container.removed_at.is_(None))) if ids else 0
    alerts = db.scalar(select(func.count()).select_from(Alert).where(Alert.organization_id == ctx.org_id, Alert.state != "resolved")) or 0

    def host_out(h: Server) -> dict:
        m = latest.get(h.id)
        return {"id": str(h.id), "name": h.name, "os": " ".join(x for x in (h.os_name, h.os_version) if x) or None, "platform": h.platform,
                "connection": connection_state(h), "last_seen_at": h.last_seen_at,
                "latest": None if m is None else {
                    "cpu": m.cpu_percent, "mem": m.mem_percent, "mem_total": m.mem_total, "mem_used": m.mem_used, "disk": m.disk_percent_max,
                    "load1": m.load1, "cores": len(m.cores) if m.cores else None, "uptime": m.uptime_seconds, "net_rx": m.net_rx_rate,
                    "net_tx": m.net_tx_rate, "swap": m.swap_percent}}

    return {
        "minutes": minutes, "bucket_seconds": bucket, "now": utcnow(),
        "all_hosts": [{"id": str(h.id), "name": h.name} for h in all_hosts],
        "hosts": [host_out(h) for h in hosts],
        "series": series,
        "containers": containers,
        "stats": {"hosts": len(hosts), "online": sum(1 for h in hosts if connection_state(h) == "online"),
                  "containers_running": running, "open_alerts": alerts},
    }
