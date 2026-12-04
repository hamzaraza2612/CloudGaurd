import uuid
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from .. import audit, billing
from ..config import get_settings
from ..db import get_db, utcnow
from ..deps import Auth, OrgCtx, org_ctx, require_platform_admin
from ..models import Alert, AuditLog, Container, JobRecord, Organization, Plan, Server, Subscription
from .servers import connection_state

router = APIRouter(prefix="/api/v1", tags=["platform"])


@router.get("/health")
def health():
    return {"status": "ok"}


@router.get("/ready")
def ready(db: Session = Depends(get_db)):
    try:
        db.execute(text("SELECT 1"))
    except Exception as e:
        raise HTTPException(status_code=503, detail="database unavailable") from e
    s = get_settings()
    if s.redis_url:
        try:
            import redis

            redis.Redis.from_url(s.redis_url, socket_timeout=1).ping()
        except Exception as e:
            raise HTTPException(status_code=503, detail="redis unavailable") from e
    return {"status": "ready"}


@router.get("/dashboard")
def dashboard(ctx: OrgCtx = Depends(org_ctx), db: Session = Depends(get_db)):
    servers = db.scalars(select(Server).where(Server.organization_id == ctx.org_id, Server.status != "deleted")).all()
    states = [connection_state(s) for s in servers]
    containers = db.execute(
        select(Container.state, func.count()).where(Container.organization_id == ctx.org_id, Container.removed_at.is_(None)).group_by(Container.state)
    ).all()
    open_alerts = db.execute(
        select(Alert.severity, func.count()).where(Alert.organization_id == ctx.org_id, Alert.state != "resolved").group_by(Alert.severity)
    ).all()
    recent = db.scalars(select(AuditLog).where(AuditLog.organization_id == ctx.org_id).order_by(AuditLog.id.desc()).limit(10)).all()
    out = {
        "servers": {"total": len(servers), "online": states.count("online"), "offline": states.count("offline"), "pending": states.count("pending"),
                    "disabled": states.count("disabled") + states.count("revoked"), "docker_enabled": sum(1 for s in servers if s.docker_available)},
        "containers": {"total": sum(n for _, n in containers), "by_state": dict(containers)},
        "alerts": {"open": sum(n for _, n in open_alerts), "by_severity": dict(open_alerts)},
        "recent_activity": [{"action": r.action, "resource_type": r.resource_type, "created_at": r.created_at, "actor_type": r.actor_type} for r in recent],
    }
    if ctx.at_least("admin"):
        sub, plan = billing.effective(db, ctx.org_id)
        db.commit()
        out["subscription"] = {"plan": plan.name, "status": sub.status, "trial_ends_at": sub.trial_ends_at, "max_servers": plan.max_servers, **billing.usage(db, ctx.org_id)}
    return out


# ---------------- platform admin (internal operators) ----------------
@router.get("/admin/organizations")
def admin_orgs(request: Request, auth: Auth = Depends(require_platform_admin), db: Session = Depends(get_db)):
    rows = db.execute(
        select(Organization, Subscription).outerjoin(Subscription, Subscription.organization_id == Organization.id).order_by(Organization.created_at.desc()).limit(500)
    ).all()
    counts = dict(db.execute(select(Server.organization_id, func.count()).where(Server.status != "deleted").group_by(Server.organization_id)).all())
    audit.record(db, "platform.organizations_listed", request=request, actor_id=auth.user.id, actor_type="platform_admin")
    db.commit()
    return {"items": [{"id": str(o.id), "name": o.name, "created_at": o.created_at, "suspended": o.is_suspended, "servers": counts.get(o.id, 0),
                       "plan": s.plan_code if s else None, "status": s.status if s else None} for o, s in rows]}


@router.post("/admin/organizations/{org_id}/plan/{plan_code}")
def admin_set_plan(org_id: uuid.UUID, plan_code: str, request: Request, auth: Auth = Depends(require_platform_admin), db: Session = Depends(get_db)):
    org = db.get(Organization, org_id)
    if org is None or db.get(Plan, plan_code) is None:
        raise HTTPException(status_code=404, detail="Not found")
    sub = billing.ensure_subscription(db, org)
    old = sub.plan_code
    sub.plan_code, sub.status, sub.provider, sub.updated_at = plan_code, "active", sub.provider or "manual", utcnow()
    audit.record(db, "billing.plan_set_by_platform_admin", request=request, org_id=org.id, actor_id=auth.user.id, actor_type="platform_admin", meta={"from": old, "to": plan_code})
    db.commit()
    return {"ok": True}


@router.post("/admin/organizations/{org_id}/suspend")
def admin_suspend(org_id: uuid.UUID, request: Request, suspended: bool = True, auth: Auth = Depends(require_platform_admin), db: Session = Depends(get_db)):
    org = db.get(Organization, org_id)
    if org is None:
        raise HTTPException(status_code=404, detail="Not found")
    org.is_suspended = suspended
    audit.record(db, "organization.suspended" if suspended else "organization.unsuspended", request=request, org_id=org.id, actor_id=auth.user.id, actor_type="platform_admin")
    db.commit()
    return {"ok": True}


@router.get("/admin/jobs")
def admin_jobs(auth: Auth = Depends(require_platform_admin), db: Session = Depends(get_db)):
    since = utcnow() - timedelta(days=2)
    rows = db.scalars(select(JobRecord).where(JobRecord.started_at >= since).order_by(JobRecord.id.desc()).limit(200)).all()
    return {"items": [{"name": r.name, "status": r.status, "started_at": r.started_at, "finished_at": r.finished_at, "details": r.details, "error": r.error} for r in rows]}
