"""Alert evaluation: duration-based thresholds, deduplication, auto-resolve, notifications."""

import logging
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import channels, emailer, insights, oncall
from .config import get_settings
from .liveness import offline_after
from .db import utcnow
from .models import Alert, AlertEvent, AlertRule, Slo, Container, Monitor, OrganizationMember, Server, ServerMetric, ServiceInstance, ServiceSample, Span, User

log = logging.getLogger("cloudguard.alerts")
METRIC_COL = {"cpu_percent": ServerMetric.cpu_percent, "mem_percent": ServerMetric.mem_percent, "disk_percent": ServerMetric.disk_percent_max}
LABEL = {"cpu_percent": "CPU", "mem_percent": "Memory", "disk_percent": "Disk"}
NOTIFY_COOLDOWN = timedelta(minutes=30)


def _open(db: Session, key: str) -> Alert | None:
    return db.scalar(select(Alert).where(Alert.dedupe_key == key, Alert.state != "resolved"))


def _notify(db: Session, alert: Alert, rule: AlertRule) -> None:
    from .models import Notification

    members = db.execute(
        select(User).join(OrganizationMember, OrganizationMember.user_id == User.id).where(OrganizationMember.organization_id == alert.organization_id)
    ).scalars().all()
    for u in members:
        db.add(Notification(organization_id=alert.organization_id, user_id=u.id, alert_id=alert.id, title=alert.title))
    if rule.notify_email and alert.severity in ("warning", "critical"):
        # storm protection: one email per rule+target per cooldown window
        recent = db.scalar(
            select(func.count()).select_from(Alert).where(
                Alert.rule_id == rule.id, Alert.dedupe_key == alert.dedupe_key, Alert.triggered_at > utcnow() - NOTIFY_COOLDOWN, Alert.id != alert.id
            )
        )
        if not recent:
            link = f"{get_settings().public_url.rstrip('/')}/alerts/{alert.id}"
            for u in members:
                if u.email_verified_at:
                    emailer.send(u.email, f"[CloudGuard {alert.severity}] {alert.title}", f"{alert.title}\n\nTriggered at {alert.triggered_at:%Y-%m-%d %H:%M UTC}.\n\n{link}")


def _trigger(db: Session, rule: AlertRule, key: str, title: str, server_id, value, container_id=None, monitor_id=None, service=None) -> Alert | None:
    if _open(db, key):
        return None
    a = Alert(
        organization_id=rule.organization_id, rule_id=rule.id, server_id=server_id, container_id=container_id, monitor_id=monitor_id, service=service,
        dedupe_key=key, metric=rule.metric,
        severity=rule.severity, title=title, value=value, threshold=rule.threshold, last_value_at=utcnow(),
    )
    try:
        with db.begin_nested():
            db.add(a)
            db.flush()
    except IntegrityError:  # concurrent evaluator already opened it
        return None
    db.add(AlertEvent(organization_id=a.organization_id, alert_id=a.id, event="triggered", data={"value": value}))
    window = oncall.active_window(db, a)
    if window is not None:
        # still recorded and visible, but nobody is notified or paged during planned work
        a.suppressed = True
        db.add(AlertEvent(organization_id=a.organization_id, alert_id=a.id, event="suppressed",
                          data={"maintenance": window.name, "until": window.ends_at.isoformat()}))
        return a
    _notify(db, a, rule)
    channels.queue(db, a, "triggered")
    oncall.start(db, a, rule)
    return a


def _auto_resolve(db: Session, key: str, value=None) -> None:
    a = _open(db, key)
    if a:
        a.state, a.resolved_at, a.resolve_reason = "resolved", utcnow(), "auto"
        oncall.stop(a)
        db.add(AlertEvent(organization_id=a.organization_id, alert_id=a.id, event="resolved", data={"reason": "condition cleared", "value": value}))
        if not a.suppressed:
            channels.queue(db, a, "resolved")


SERVER_METRICS = {"server_offline", "cpu_percent", "mem_percent", "disk_percent", "container_unhealthy", "service_down"}
APM_MIN_REQUESTS = 20


def evaluate(db: Session) -> dict:
    now = utcnow()
    counts = {"triggered": 0, "resolved_checks": 0}
    rules = db.scalars(select(AlertRule).where(AlertRule.enabled.is_(True))).all()
    for rule in rules:
        if rule.metric in SERVER_METRICS:
            counts["triggered"] += _eval_servers(db, rule, now)
        elif rule.metric in ("monitor_down", "ssl_expiry"):
            counts["triggered"] += _eval_monitors(db, rule, now)
        elif rule.metric in ("apm_error_rate", "apm_p95_ms"):
            counts["triggered"] += _eval_apm(db, rule, now)
        elif rule.metric == "anomaly":
            counts["triggered"] += _eval_anomaly(db, rule, now)
        elif rule.metric == "slo_burn":
            counts["triggered"] += _eval_slo(db, rule, now)
        counts["resolved_checks"] += 1
    db.commit()
    channels.flush(db)
    return counts


def _eval_servers(db: Session, rule: AlertRule, now) -> int:
    s = get_settings()
    n = 0
    q = select(Server).where(Server.organization_id == rule.organization_id, Server.status == "active", Server.last_seen_at.is_not(None))
    if rule.server_id:
        q = q.where(Server.id == rule.server_id)
    for srv in db.scalars(q):
        key = f"{rule.id}:{srv.id}"
        if rule.metric == "server_offline":
            silent = (now - srv.last_seen_at).total_seconds()
            limit = offline_after(srv)
            if silent > limit + rule.duration_seconds:
                n += bool(_trigger(db, rule, key, f"{srv.name} is offline", srv.id, round(silent)))
            elif silent <= limit:
                _auto_resolve(db, key)
        elif rule.metric in METRIC_COL:
            col = METRIC_COL[rule.metric]
            window = max(rule.duration_seconds, srv.collect_interval * 2)
            mn, mx, cnt = db.execute(
                select(func.min(col), func.max(col), func.count(col)).where(ServerMetric.server_id == srv.id, ServerMetric.ts >= now - timedelta(seconds=window))
            ).one()
            # need enough samples to cover the duration (allow one missed sample)
            needed = max(1, window // max(srv.collect_interval, 1) - 1)
            if cnt and cnt >= needed and mn is not None and mn > rule.threshold:
                n += bool(_trigger(db, rule, key, f"{LABEL[rule.metric]} above {rule.threshold:g}% on {srv.name}", srv.id, round(mn, 1)))
            elif cnt and mx is not None and mx <= rule.threshold:
                _auto_resolve(db, key, round(mx, 1))
        elif rule.metric == "container_unhealthy":
            for c in db.scalars(select(Container).where(Container.server_id == srv.id, Container.removed_at.is_(None))):
                ckey = f"{rule.id}:{srv.id}:{c.docker_id[:24]}"
                bad = c.state in ("restarting", "dead") or (c.state == "exited" and (c.exit_code or 0) != 0)
                if bad and c.last_seen_at and (now - c.last_seen_at).total_seconds() < 600:
                    n += bool(_trigger(db, rule, ckey, f"Container {c.name} is {c.state} on {srv.name}", srv.id, None, c.id))
                elif not bad:
                    _auto_resolve(db, ckey)
            # Containers that were removed can no longer recover: close their open alerts.
            gone = select(Container).where(Container.server_id == srv.id, Container.removed_at.is_not(None), Container.removed_at >= now - timedelta(days=1))
            for c in db.scalars(gone):
                _auto_resolve(db, f"{rule.id}:{srv.id}:{c.docker_id[:24]}")
        elif rule.metric == "service_down":
            window = max(rule.duration_seconds, srv.collect_interval * 2)
            for inst in db.scalars(select(ServiceInstance).where(ServiceInstance.server_id == srv.id)):
                ikey = f"{rule.id}:{inst.id}"
                oks = db.execute(
                    select(func.count(), func.count().filter(ServiceSample.ok.is_(True))).where(ServiceSample.instance_id == inst.id, ServiceSample.ts >= now - timedelta(seconds=window))
                ).one()
                total, good = oks
                if total and good == 0 and not inst.ok:
                    n += bool(_trigger(db, rule, ikey, f"{inst.kind} '{inst.name}' is down on {srv.name}", srv.id, None))
                elif inst.ok:
                    _auto_resolve(db, ikey)
    return n


def _eval_monitors(db: Session, rule: AlertRule, now) -> int:
    n = 0
    for m in db.scalars(select(Monitor).where(Monitor.organization_id == rule.organization_id)):
        key = f"{rule.id}:{m.id}"
        if not m.enabled:
            _auto_resolve(db, key)
            continue
        if rule.metric == "monitor_down":
            if m.state == "down":
                n += bool(_trigger(db, rule, key, f"{m.name} is down" + (f" ({m.last_error})" if m.last_error else ""), None, m.last_status_code, monitor_id=m.id))
            elif m.state == "up":
                _auto_resolve(db, key)
        else:
            days_left = (m.ssl_expires_at - now).total_seconds() / 86400 if m.ssl_expires_at else None
            limit = rule.threshold if rule.threshold is not None else m.ssl_expiry_days
            if days_left is not None and days_left < limit:
                what = "has expired" if days_left <= 0 else f"expires in {max(1, round(days_left))} days"
                n += bool(_trigger(db, rule, key, f"TLS certificate for {m.name} {what}", None, round(days_left, 1), monitor_id=m.id))
            elif days_left is not None:
                _auto_resolve(db, key, round(days_left, 1))
    return n


def _eval_apm(db: Session, rule: AlertRule, now) -> int:
    n = 0
    window = max(rule.duration_seconds, 300)
    since = now - timedelta(seconds=window)
    base = (Span.organization_id == rule.organization_id, Span.is_root.is_(True), Span.start_ts >= since)
    services = [rule.service] if rule.service else db.scalars(select(Span.service).where(*base).distinct()).all()
    for svc in services:
        key = f"{rule.id}:{svc}"
        if rule.metric == "apm_error_rate":
            total, errs = db.execute(select(func.count(), func.count().filter(Span.error.is_(True))).where(*base, Span.service == svc)).one()
            if total < APM_MIN_REQUESTS:
                continue
            val = 100.0 * errs / total
            label = f"Error rate {val:.1f}% on {svc} (threshold {rule.threshold:g}%)"
        else:
            total, val = db.execute(select(func.count(), func.percentile_cont(0.95).within_group(Span.duration_ms)).where(*base, Span.service == svc)).one()
            if total < APM_MIN_REQUESTS or val is None:
                continue
            label = f"p95 latency {val:.0f} ms on {svc} (threshold {rule.threshold:g} ms)"
        if val > (rule.threshold or 0):
            n += bool(_trigger(db, rule, key, label, None, round(val, 1), service=svc))
        else:
            _auto_resolve(db, key, round(val, 1))
    return n


ANOMALY_LABEL = {"cpu_percent": ("CPU", "%"), "mem_percent": ("Memory", "%"), "apm_p95_ms": ("p95 latency", " ms"),
                 "apm_error_rate": ("Error rate", "%"), "apm_throughput": ("Throughput", " rpm")}


def _eval_anomaly(db: Session, rule: AlertRule, now) -> int:
    """Value over the last `duration` compared with the usual value for this hour of day (mean + k standard deviations)."""
    p = rule.params or {}
    metric, sens = p.get("base_metric"), p.get("sensitivity", "medium")
    if metric not in insights.ANOMALY_METRICS:
        return 0
    window = max(rule.duration_seconds, 600)
    n = 0
    if metric in ("cpu_percent", "mem_percent"):
        q = select(Server).where(Server.organization_id == rule.organization_id, Server.status == "active")
        if rule.server_id:
            q = q.where(Server.id == rule.server_id)
        targets = [(srv.id, srv.name, srv.id) for srv in db.scalars(q)]
    else:
        names = [rule.service] if rule.service else db.scalars(select(Span.service).where(
            Span.organization_id == rule.organization_id, Span.is_root.is_(True), Span.start_ts >= now - timedelta(seconds=window)).distinct()).all()
        targets = [(name, name, None) for name in names]
    label, unit = ANOMALY_LABEL[metric]
    for target, name, server_id in targets:
        key = f"{rule.id}:{target}"
        value, samples = insights.current_value(db, metric, rule.organization_id, target, window, now)
        if value is None or (metric.startswith("apm_") and metric != "apm_throughput" and samples < APM_MIN_REQUESTS):
            continue
        b = insights.baseline(db, metric, rule.organization_id, target, now)
        if b is None:
            continue
        bad, z = insights.is_anomalous(value, b, sens, metric)
        if bad:
            word = "unusually low" if z < 0 else "unusually high"
            title = f"{label} {word} on {name}: {value:.1f}{unit} (usually {b['mean']:.1f}{unit} at this hour)"
            n += bool(_trigger(db, rule, key, title, server_id, round(value, 2), service=None if server_id else name))
        elif abs(value - b["mean"]) <= 1.5 * b["std"]:  # back to normal (hysteresis avoids flapping)
            _auto_resolve(db, key, round(value, 2))
    return n


def _eval_slo(db: Session, rule: AlertRule, now) -> int:
    """Multi-window burn rate: alert when both the last hour and the last 5 minutes burn faster than the threshold (default 14.4x)."""
    slo_id = (rule.params or {}).get("slo_id")
    slo = db.scalar(select(Slo).where(Slo.id == slo_id, Slo.organization_id == rule.organization_id)) if slo_id else None
    if slo is None:
        return 0
    key = f"{rule.id}:{slo.id}"
    limit = rule.threshold or 14.4
    long_, short = insights.burn_rate(db, slo, 1, now), insights.burn_rate(db, slo, 5 / 60, now)
    if long_ is None:
        return 0
    if long_ >= limit and (short is None or short >= limit):
        return int(bool(_trigger(db, rule, key, f"SLO '{slo.name}' is burning its error budget {long_:g}x too fast", None, long_, service=slo.service)))
    if long_ < limit / 2:
        _auto_resolve(db, key, long_)
    return 0


DEFAULT_RULES = [
    ("Server offline", "server_offline", None, 60, "critical"),
    ("High CPU", "cpu_percent", 90.0, 300, "warning"),
    ("High memory", "mem_percent", 90.0, 300, "warning"),
    ("Disk almost full", "disk_percent", 90.0, 300, "critical"),
    ("Container crashing", "container_unhealthy", None, 0, "warning"),
    ("Website or endpoint down", "monitor_down", None, 0, "critical"),
    ("TLS certificate expiring", "ssl_expiry", 14.0, 0, "warning"),
    ("Database or service down", "service_down", None, 60, "critical"),
]


def create_default_rules(db: Session, org_id) -> None:
    for name, metric, thr, dur, sev in DEFAULT_RULES:
        db.add(AlertRule(organization_id=org_id, name=name, metric=metric, threshold=thr, duration_seconds=dur, severity=sev))
