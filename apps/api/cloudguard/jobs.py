"""Idempotent background jobs. Each run is recorded in background_job_records."""

import logging
import traceback
from collections.abc import Callable
from datetime import timedelta

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from . import alerting, billing, logstore
from .config import get_settings
from .db import session_factory, utcnow
from .models import (
    BillingEvent,
    ContainerDailyLogFile,
    EmailVerificationToken,
    EnrollmentToken,
    Invitation,
    JobRecord,
    LogUploadSession,
    PasswordResetToken,
    ServerHeartbeat,
    ServerMetric,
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
    if dry_run:
        return {"would_delete": [f"{c.container_id}/{c.log_date}" for c in candidates], "dry_run": True}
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
    return {"deleted": deleted, "failed": failed, "stale_uploads": len(stale), "oldest_kept": oldest_kept.isoformat()}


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
    db.commit()
    return {"metrics": m, "heartbeats": h, "jobs": j}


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


def stale_status(db: Session) -> dict:
    # Connection state is computed on read from last_seen_at; offline alerts come from alert_eval.
    # This job closes upload sessions that can no longer complete.
    n = db.execute(
        update(LogUploadSession).where(LogUploadSession.status == "pending", LogUploadSession.expires_at < utcnow()).values(status="failed")
    ).rowcount
    db.commit()
    return {"expired_upload_sessions": n}


JOBS = {
    "log_retention": log_retention,
    "token_cleanup": token_cleanup,
    "metric_retention": metric_retention,
    "subscription_reconcile": subscription_reconcile,
    "alert_eval": alert_eval,
    "stale_status": stale_status,
}
