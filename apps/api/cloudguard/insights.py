"""Baselines for anomaly alerts, and SLO / error-budget math."""

import math
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .db import utcnow
from .models import Monitor, MonitorCheck, ServerMetric, Slo, Span

# ---------------------------------------------------------------- anomaly detection

ANOMALY_METRICS = ("cpu_percent", "mem_percent", "apm_p95_ms", "apm_error_rate", "apm_throughput")
SENSITIVITY = {"low": 4.0, "medium": 3.0, "high": 2.0}
# smallest spread that counts as "normal noise", and the smallest change worth an alert
FLOOR = {"cpu_percent": (2.0, 10.0), "mem_percent": (1.0, 5.0), "apm_p95_ms": (10.0, 50.0), "apm_error_rate": (0.5, 2.0), "apm_throughput": (1.0, 5.0)}


def _hourly(db: Session, metric: str, org_id, target, since: datetime, until: datetime) -> list[tuple[datetime, float]]:
    h = func.date_trunc("hour", ServerMetric.ts if metric in ("cpu_percent", "mem_percent") else Span.start_ts).label("h")
    if metric in ("cpu_percent", "mem_percent"):
        col = ServerMetric.cpu_percent if metric == "cpu_percent" else ServerMetric.mem_percent
        q = select(h, func.avg(col)).where(ServerMetric.server_id == target, ServerMetric.ts >= since, ServerMetric.ts < until)
    else:
        base = (Span.organization_id == org_id, Span.service == target, Span.is_root.is_(True), Span.start_ts >= since, Span.start_ts < until)
        if metric == "apm_p95_ms":
            q = select(h, func.percentile_cont(0.95).within_group(Span.duration_ms)).where(*base)
        elif metric == "apm_error_rate":
            q = select(h, 100.0 * func.count().filter(Span.error.is_(True)) / func.count()).where(*base)
        else:
            q = select(h, func.count() / 60.0).where(*base)
    return [(t, float(v)) for t, v in db.execute(q.group_by(h).order_by(h)).all() if v is not None]


def current_value(db: Session, metric: str, org_id, target, window_s: int, now: datetime) -> tuple[float | None, int]:
    since = now - timedelta(seconds=window_s)
    if metric in ("cpu_percent", "mem_percent"):
        col = ServerMetric.cpu_percent if metric == "cpu_percent" else ServerMetric.mem_percent
        v, n = db.execute(select(func.avg(col), func.count(col)).where(ServerMetric.server_id == target, ServerMetric.ts >= since)).one()
        return (float(v) if v is not None else None), n
    base = (Span.organization_id == org_id, Span.service == target, Span.is_root.is_(True), Span.start_ts >= since)
    n = db.scalar(select(func.count()).where(*base)) or 0
    if metric == "apm_throughput":
        return n / (window_s / 60.0), n
    if metric == "apm_p95_ms":
        v = db.scalar(select(func.percentile_cont(0.95).within_group(Span.duration_ms)).where(*base))
    else:
        e = db.scalar(select(func.count().filter(Span.error.is_(True))).where(*base)) or 0
        v = 100.0 * e / n if n else None
    return (float(v) if v is not None else None), n


def baseline(db: Session, metric: str, org_id, target, now: datetime) -> dict | None:
    """Mean and spread of the same hour of day over the past week (falls back to the last 24 hours while history is short)."""
    rows = _hourly(db, metric, org_id, target, now - timedelta(days=7), now - timedelta(hours=1))
    same_hour = [v for t, v in rows if t.hour == now.hour]
    vals = same_hour if len(same_hour) >= 3 else [v for t, v in rows if t >= now - timedelta(hours=25)]
    if len(vals) < 6 and len(same_hour) < 3:
        return None
    mean = sum(vals) / len(vals)
    std = math.sqrt(sum((v - mean) ** 2 for v in vals) / len(vals))
    noise, min_change = FLOOR[metric]
    if metric == "apm_p95_ms":
        noise, min_change = max(noise, 0.1 * mean), max(min_change, 0.2 * mean)
    return {"mean": mean, "std": max(std, noise), "min_change": min_change, "samples": len(vals), "seasonal": len(same_hour) >= 3}


def is_anomalous(value: float, b: dict, sensitivity: str, metric: str) -> tuple[bool, float]:
    k = SENSITIVITY.get(sensitivity, 3.0)
    z = (value - b["mean"]) / b["std"]
    if metric == "apm_throughput":  # traffic drops matter as much as spikes
        return abs(z) >= k and abs(value - b["mean"]) >= b["min_change"], z
    return z >= k and value - b["mean"] >= b["min_change"], z


# ---------------------------------------------------------------- SLOs


def _good_total(db: Session, slo: Slo, since: datetime, until: datetime) -> tuple[int, int]:
    if slo.kind == "monitor_uptime":
        total, good = db.execute(select(func.count(), func.count().filter(MonitorCheck.ok.is_(True)))
                                 .where(MonitorCheck.monitor_id == slo.monitor_id, MonitorCheck.ts >= since, MonitorCheck.ts < until)).one()
        return good, total
    base = (Span.organization_id == slo.organization_id, Span.service == slo.service, Span.is_root.is_(True), Span.start_ts >= since, Span.start_ts < until)
    if slo.kind == "apm_latency":
        good_f = func.count().filter(Span.error.is_(False), Span.duration_ms <= (slo.latency_ms or 0))
    else:
        good_f = func.count().filter(Span.error.is_(False))
    total, good = db.execute(select(func.count(), good_f).where(*base)).one()
    return good, total


def _daily(db: Session, slo: Slo, since: datetime, until: datetime) -> list:
    if slo.kind == "monitor_uptime":
        d = func.date_trunc("day", MonitorCheck.ts).label("d")
        q = select(d, func.count().filter(MonitorCheck.ok.is_(True)), func.count()).where(
            MonitorCheck.monitor_id == slo.monitor_id, MonitorCheck.ts >= since, MonitorCheck.ts < until)
    else:
        d = func.date_trunc("day", Span.start_ts).label("d")
        ok = (Span.error.is_(False), Span.duration_ms <= (slo.latency_ms or 0)) if slo.kind == "apm_latency" else (Span.error.is_(False),)
        q = select(d, func.count().filter(*ok), func.count()).where(Span.organization_id == slo.organization_id, Span.service == slo.service,
                                                                   Span.is_root.is_(True), Span.start_ts >= since, Span.start_ts < until)
    return db.execute(q.group_by(d).order_by(d)).all()


def burn_rate(db: Session, slo: Slo, hours: float, now: datetime | None = None) -> float | None:
    """How fast the error budget is being spent: 1.0 uses exactly the whole budget over the SLO window."""
    now = now or utcnow()
    good, total = _good_total(db, slo, now - timedelta(hours=hours), now)
    if not total:
        return None
    allowed = 1 - slo.target / 100.0
    return round(((total - good) / total) / allowed, 2) if allowed > 0 else None


def evaluate_slo(db: Session, slo: Slo, now: datetime | None = None) -> dict:
    now = now or utcnow()
    since = now - timedelta(days=slo.window_days)
    good, total = _good_total(db, slo, since, now)
    sli = 100.0 * good / total if total else None
    allowed_bad = (1 - slo.target / 100.0) * total
    bad = total - good
    remaining = (100.0 * (allowed_bad - bad) / allowed_bad) if allowed_bad > 0 else (100.0 if bad == 0 else -100.0)
    daily = [{"day": d.date().isoformat(), "sli": round(100.0 * g / t, 3) if t else None, "total": t} for d, g, t in _daily(db, slo, since, now)]
    status = "no_data" if sli is None else ("breached" if sli < slo.target else ("at_risk" if remaining < 25 else "healthy"))
    return {"sli": round(sli, 3) if sli is not None else None, "good": good, "total": total, "bad": bad,
            "error_budget_remaining": round(remaining, 1) if total else None, "allowed_bad": round(allowed_bad, 1),
            "burn_rate_1h": burn_rate(db, slo, 1, now), "burn_rate_6h": burn_rate(db, slo, 6, now), "status": status, "daily": daily}


def monitor_exists(db: Session, org_id, monitor_id) -> bool:
    return db.scalar(select(Monitor.id).where(Monitor.id == monitor_id, Monitor.organization_id == org_id)) is not None
