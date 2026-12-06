"""Idempotent background jobs. Each run is recorded in background_job_records."""

import logging
import traceback
from collections.abc import Callable
from datetime import datetime, time, timedelta, timezone

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from . import alerting, billing, logstore, oncall, uptime
from .config import get_settings
from .db import session_factory, utcnow
from .models import (
    AppMetricPoint,
    ContainerStat,
    ProcessSnapshot,
    RumEvent,
    BillingEvent,
    ContainerEvent,
    ContainerDailyLogFile,
    EmailVerificationToken,
    EnrollmentToken,
    Invitation,
    JobRecord,
    LogLine,
    LogUploadSession,
    MonitorCheck,
    PasswordResetToken,
    ServerHeartbeat,
    ServerMetric,
    ServiceSample,
    Span,
    Subscription,
    UserSession,
)
from .storage import get_storage

log = logging.getLogger("cloudguard.jobs")
MAX_DELETE_ATTEMPTS_BACKOFF = 6


def run_job(name: str, fn: Callable[[Session], dict]) -> dict:
    db = session_factory()()
    rec = JobRecord(name=name, status="running")
    db.add(rec)
    db.commit()
    try:
        details = fn(db) or {}
        rec.status, rec.details = "success", details
        log.info("job finished", extra={"job": name, "details": details})
    except Exception:
        db.rollback()
        rec = db.merge(rec)
        rec.status, rec.error = "failed", traceback.format_exc()[-4000:]
        log.exception("job failed", extra={"job": name})
        details = {"error": True}
    rec.finished_at = utcnow()
    db.commit()
    db.close()
    return details


def log_retention(db: Session, dry_run: bool = False) -> dict:
    """Delete day partitions outside the retention window (or explicitly expired). Failures are retried next run;
    the API refuses expired dates independently, so failed deletes never re-expose data."""
    now = utcnow()
    keep = set(logstore.retained_dates(now))
    oldest_kept = min(keep)
    candidates = db.scalars(
        select(ContainerDailyLogFile).where((ContainerDailyLogFile.log_date < oldest_kept) | (ContainerDailyLogFile.expires_at <= now)).limit(5000)
    ).all()
    storage = get_storage()
    deleted = failed = 0
    cutoff = datetime.combine(oldest_kept, time.min, tzinfo=timezone.utc)
    if dry_run:
        lines = db.scalar(select(func.count()).select_from(LogLine).where(LogLine.ts < cutoff))
        return {"would_delete": [f"{c.container_id}/{c.log_date}" for c in candidates], "would_delete_index_lines": lines, "dry_run": True}
    # searchable index rows follow the same UTC-day window as the files
    index_deleted = 0
    while True:
        ids = db.scalars(select(LogLine.id).where(LogLine.ts < cutoff).limit(50000)).all()
        if not ids:
            break
        index_deleted += db.execute(delete(LogLine).where(LogLine.id.in_(ids))).rowcount
        db.commit()
    for f in candidates:
        # sanity guard against timezone mistakes: never delete a date inside the window unless explicitly expired
        if f.log_date in keep and f.expires_at > now:
            continue
        f.status = "deleting"
        db.commit()
        try:
            storage.delete_prefix(f.object_key[: -len(".log.gz")] + "/")
            db.delete(f)
            db.commit()
            deleted += 1
        except Exception as exc:
            db.rollback()
            f = db.get(ContainerDailyLogFile, f.id)
            f.status = "delete_failed"
            f.delete_attempts += 1
            f.last_delete_error = f"{type(exc).__name__}: {str(exc)[:200]}"
            db.commit()
            failed += 1
    # stale staged uploads
    stale = db.scalars(select(LogUploadSession).where(LogUploadSession.expires_at < now - timedelta(hours=1)).limit(5000)).all()
    for s in stale:
        if s.status in ("pending", "uploaded", "failed") and s.staged_key:
            try:
                storage.delete(s.staged_key)
            except Exception:
                continue
        db.delete(s)
    db.commit()
    return {"deleted": deleted, "failed": failed, "index_lines_deleted": index_deleted, "stale_uploads": len(stale), "oldest_kept": oldest_kept.isoformat()}


def token_cleanup(db: Session) -> dict:
    now = utcnow()
    old = now - timedelta(days=7)
    n = 0
    for model in (EnrollmentToken, PasswordResetToken, EmailVerificationToken):
        n += db.execute(delete(model).where(model.expires_at < old)).rowcount
    n += db.execute(delete(Invitation).where(Invitation.expires_at < old, Invitation.accepted_at.is_(None))).rowcount
    n += db.execute(delete(UserSession).where(UserSession.expires_at < old)).rowcount
    db.commit()
    return {"deleted": n}


def metric_retention(db: Session) -> dict:
    s = get_settings()
    now = utcnow()
    m = db.execute(delete(ServerMetric).where(ServerMetric.ts < now - timedelta(days=s.metric_retention_days))).rowcount
    h = db.execute(delete(ServerHeartbeat).where(ServerHeartbeat.ts < now - timedelta(days=s.heartbeat_retention_days))).rowcount
    j = db.execute(delete(JobRecord).where(JobRecord.started_at < now - timedelta(days=14))).rowcount
    chk = db.execute(delete(MonitorCheck).where(MonitorCheck.ts < now - timedelta(days=s.monitor_check_retention_days))).rowcount
    svc = db.execute(delete(ServiceSample).where(ServiceSample.ts < now - timedelta(days=s.metric_retention_days))).rowcount
    ev = db.execute(delete(ContainerEvent).where(ContainerEvent.ts < now - timedelta(days=s.metric_retention_days))).rowcount
    sp = db.execute(delete(Span).where(Span.start_ts < now - timedelta(days=s.span_retention_days))).rowcount
    mcut = now - timedelta(days=s.metric_retention_days)
    ps = db.execute(delete(ProcessSnapshot).where(ProcessSnapshot.ts < now - timedelta(days=min(7, s.metric_retention_days)))).rowcount
    cs = db.execute(delete(ContainerStat).where(ContainerStat.ts < mcut)).rowcount
    amp = db.execute(delete(AppMetricPoint).where(AppMetricPoint.ts < mcut)).rowcount
    rum = db.execute(delete(RumEvent).where(RumEvent.ts < now - timedelta(days=s.span_retention_days))).rowcount
    db.commit()
    return {"metrics": m, "heartbeats": h, "jobs": j, "monitor_checks": chk, "service_samples": svc, "container_events": ev, "spans": sp,
            "process_snapshots": ps, "container_stats": cs, "app_metrics": amp, "rum_events": rum}


def subscription_reconcile(db: Session) -> dict:
    n = 0
    for sub in db.scalars(select(Subscription).where(Subscription.status == "trialing", Subscription.trial_ends_at <= utcnow())):
        billing.refresh_status(sub)
        n += 1
    retried = 0
    for be in db.scalars(select(BillingEvent).where(BillingEvent.status == "failed", BillingEvent.attempts < 5).limit(100)):
        if be.payload:
            billing.handle_event(db, be.provider, be.payload)
            retried += 1
    db.commit()
    return {"expired_trials": n, "retried_events": retried}


def alert_eval(db: Session) -> dict:
    return alerting.evaluate(db)


def escalations(db: Session) -> dict:
    return oncall.run(db)


def stale_status(db: Session) -> dict:
    # Connection state is computed on read from last_seen_at; offline alerts come from alert_eval.
    # This job closes upload sessions that can no longer complete.
    n = db.execute(
        update(LogUploadSession).where(LogUploadSession.status == "pending", LogUploadSession.expires_at < utcnow()).values(status="failed")
    ).rowcount
    db.commit()
    return {"expired_upload_sessions": n}


def uptime_checks(db: Session) -> dict:
    r = uptime.run_due(db)
    if r["changed"]:
        alerting.evaluate(db)  # alert on up/down changes right away instead of waiting for the next minute
    return r


JOBS = {
    "uptime_checks": uptime_checks,
    "log_retention": log_retention,
    "token_cleanup": token_cleanup,
    "metric_retention": metric_retention,
    "subscription_reconcile": subscription_reconcile,
    "alert_eval": alert_eval,
    "escalations": escalations,
    "stale_status": stale_status,
}
