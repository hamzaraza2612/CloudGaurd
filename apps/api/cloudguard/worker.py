"""Celery worker + beat schedule.

worker:    celery -A cloudguard.worker worker -l info
scheduler: celery -A cloudguard.worker beat -l info
"""

from celery import Celery
from celery.schedules import crontab

from .config import get_settings
from .jobs import JOBS, run_job
from .logging_setup import setup_logging

setup_logging()
_s = get_settings()
app = Celery("cloudguard", broker=_s.redis_url or "redis://localhost:6379/0")
app.conf.update(task_acks_late=True, worker_prefetch_multiplier=1, task_time_limit=900, timezone="UTC", enable_utc=True, broker_connection_retry_on_startup=True)


@app.task(name="cloudguard.job", autoretry_for=(Exception,), retry_backoff=30, retry_backoff_max=600, max_retries=3)
def job(name: str):
    return run_job(name, JOBS[name])


app.conf.beat_schedule = {
    "uptime-checks": {"task": "cloudguard.job", "schedule": 20.0, "args": ("uptime_checks",), "options": {"expires": 18}},
    "alert-eval": {"task": "cloudguard.job", "schedule": 60.0, "args": ("alert_eval",)},
    "escalations": {"task": "cloudguard.job", "schedule": 30.0, "args": ("escalations",), "options": {"expires": 28}},
    "stale-status": {"task": "cloudguard.job", "schedule": 300.0, "args": ("stale_status",)},
    # retention runs hourly so a missed run is caught quickly; API enforces expiry regardless
    "log-retention": {"task": "cloudguard.job", "schedule": crontab(minute=5), "args": ("log_retention",)},
    "token-cleanup": {"task": "cloudguard.job", "schedule": crontab(minute=20, hour=2), "args": ("token_cleanup",)},
    "metric-retention": {"task": "cloudguard.job", "schedule": crontab(minute=40, hour="*/6"), "args": ("metric_retention",)},
    "subscription-reconcile": {"task": "cloudguard.job", "schedule": crontab(minute=15), "args": ("subscription_reconcile",)},
}
