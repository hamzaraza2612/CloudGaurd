"""Alert evaluation: duration-based thresholds, deduplication, auto-resolve, notifications."""

import logging
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import emailer
from .config import get_settings
from .db import utcnow
from .models import Alert, AlertEvent, AlertRule, Container, OrganizationMember, Server, ServerMetric, User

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


def _trigger(db: Session, rule: AlertRule, key: str, title: str, server_id, value, container_id=None) -> Alert | None:
    if _open(db, key):
        return None
    a = Alert(
        organization_id=rule.organization_id, rule_id=rule.id, server_id=server_id, container_id=container_id, dedupe_key=key, metric=rule.metric,
        severity=rule.severity, title=title, value=value, threshold=rule.threshold, last_value_at=utcnow(),
    )
    try:
        with db.begin_nested():
            db.add(a)
            db.flush()
    except IntegrityError:  # concurrent evaluator already opened it
        return None
    db.add(AlertEvent(organization_id=a.organization_id, alert_id=a.id, event="triggered", data={"value": value}))
    _notify(db, a, rule)
    return a


def _auto_resolve(db: Session, key: str, value=None) -> None:
    a = _open(db, key)
    if a:
        a.state, a.resolved_at, a.resolve_reason = "resolved", utcnow(), "auto"
        db.add(AlertEvent(organization_id=a.organization_id, alert_id=a.id, event="resolved", data={"reason": "condition cleared", "value": value}))


def evaluate(db: Session) -> dict:
    now = utcnow()
    s = get_settings()
    counts = {"triggered": 0, "resolved_checks": 0}
    rules = db.scalars(select(AlertRule).where(AlertRule.enabled.is_(True))).all()
    for rule in rules:
        q = select(Server).where(Server.organization_id == rule.organization_id, Server.status == "active", Server.last_seen_at.is_not(None))
        if rule.server_id:
            q = q.where(Server.id == rule.server_id)
        for srv in db.scalars(q):
            key = f"{rule.id}:{srv.id}"
            if rule.metric == "server_offline":
                silent = (now - srv.last_seen_at).total_seconds()
                limit = s.offline_after_seconds + rule.duration_seconds
                if silent > limit:
                    counts["triggered"] += bool(_trigger(db, rule, key, f"{srv.name} is offline", srv.id, round(silent)))
                elif silent <= s.offline_after_seconds:
                    _auto_resolve(db, key)
            elif rule.metric in METRIC_COL:
                col = METRIC_COL[rule.metric]
                window = max(rule.duration_seconds, srv.collect_interval * 2)
                rows = db.execute(
                    select(func.min(col), func.max(col), func.count(col)).where(ServerMetric.server_id == srv.id, ServerMetric.ts >= now - timedelta(seconds=window))
                ).one()
                mn, mx, n = rows
                # need enough samples to cover the duration (allow one missed sample)
                needed = max(1, window // max(srv.collect_interval, 1) - 1)
                if n and n >= needed and mn is not None and mn > rule.threshold:
                    title = f"{LABEL[rule.metric]} above {rule.threshold:g}% on {srv.name}"
                    counts["triggered"] += bool(_trigger(db, rule, key, title, srv.id, round(mn, 1)))
                elif n and mx is not None and mx <= rule.threshold:
                    _auto_resolve(db, key, round(mx, 1))
            elif rule.metric == "container_unhealthy":
                for c in db.scalars(select(Container).where(Container.server_id == srv.id, Container.removed_at.is_(None))):
                    ckey = f"{rule.id}:{srv.id}:{c.docker_id[:24]}"
                    bad = c.state in ("restarting", "dead") or (c.state == "exited" and (c.exit_code or 0) != 0)
                    if bad and c.last_seen_at and (now - c.last_seen_at).total_seconds() < 600:
                        counts["triggered"] += bool(_trigger(db, rule, ckey, f"Container {c.name} is {c.state} on {srv.name}", srv.id, None, c.id))
                    elif not bad:
                        _auto_resolve(db, ckey)
                # Containers that were removed can no longer recover: close their open alerts.
                gone = select(Container).where(Container.server_id == srv.id, Container.removed_at.is_not(None), Container.removed_at >= now - timedelta(days=1))
                for c in db.scalars(gone):
                    _auto_resolve(db, f"{rule.id}:{srv.id}:{c.docker_id[:24]}")
        counts["resolved_checks"] += 1
    db.commit()
    return counts


DEFAULT_RULES = [
    ("Server offline", "server_offline", None, 60, "critical"),
    ("High CPU", "cpu_percent", 90.0, 300, "warning"),
    ("High memory", "mem_percent", 90.0, 300, "warning"),
    ("Disk almost full", "disk_percent", 90.0, 300, "critical"),
    ("Container crashing", "container_unhealthy", None, 0, "warning"),
]


def create_default_rules(db: Session, org_id) -> None:
    for name, metric, thr, dur, sev in DEFAULT_RULES:
        db.add(AlertRule(organization_id=org_id, name=name, metric=metric, threshold=thr, duration_seconds=dur, severity=sev))
