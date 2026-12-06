from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit, billing, ratelimit
from ..config import get_settings
from ..db import get_db
from ..deps import OrgCtx, org_ctx, require
from ..models import Invoice, Plan
from ..schemas import CheckoutIn



def _saas_only():
    if get_settings().company:  # a company's own install has no billing
        raise HTTPException(status_code=404, detail="Not found")


router = APIRouter(prefix="/api/v1/billing", tags=["billing"], dependencies=[Depends(_saas_only)])


def plan_out(p: Plan) -> dict:
    return {"code": p.code, "name": p.name, "price_cents": p.price_cents, "currency": p.currency, "interval": p.interval, "max_servers": p.max_servers,
            "max_members": p.max_members, "log_quota_mb_per_day": p.log_quota_mb_per_day, "features": p.features or {}, "is_trial": p.is_trial,
            "purchasable": bool(p.provider_price_id) and get_settings().billing_provider != "manual"}


@router.get("/plans")
def plans(db: Session = Depends(get_db)):
    return {"items": [plan_out(p) for p in db.scalars(select(Plan).where(Plan.is_public.is_(True)).order_by(Plan.sort))], "provider": get_settings().billing_provider}


@router.get("/subscription")
def subscription(ctx: OrgCtx = Depends(org_ctx), db: Session = Depends(get_db)):
    sub, plan = billing.effective(db, ctx.org_id)
    db.commit()
    out = {"plan": plan_out(plan), "status": sub.status, "trial_ends_at": sub.trial_ends_at, "current_period_end": sub.current_period_end,
           "cancel_at_period_end": sub.cancel_at_period_end, "provider": sub.provider, "usable": sub.status in billing.USABLE}
    if ctx.at_least("owner"):
        invs = db.scalars(select(Invoice).where(Invoice.organization_id == ctx.org_id).order_by(Invoice.issued_at.desc()).limit(24)).all()
        out["invoices"] = [{"id": str(i.id), "amount_cents": i.amount_cents, "currency": i.currency, "status": i.status, "url": i.hosted_url, "issued_at": i.issued_at} for i in invs]
    return out


@router.get("/usage")
def usage(ctx: OrgCtx = Depends(org_ctx), db: Session = Depends(get_db)):
    _, plan = billing.effective(db, ctx.org_id)
    u = billing.usage(db, ctx.org_id)
    return {**u, "max_servers": plan.max_servers, "max_members": plan.max_members, "log_quota_mb_per_day": plan.log_quota_mb_per_day}


@router.post("/checkout")
def checkout(body: CheckoutIn, request: Request, ctx: OrgCtx = Depends(require("owner")), db: Session = Depends(get_db)):
    ratelimit.enforce(request, "checkout", 10, str(ctx.org_id))
    plan = db.get(Plan, body.plan_code)
    if plan is None or not plan.is_public or plan.is_trial:
        raise HTTPException(status_code=404, detail="Plan not found")
    url = billing.provider().checkout(db, ctx.org, plan, ctx.user.email)
    audit.record(db, "billing.checkout_started", request=request, org_id=ctx.org_id, actor_id=ctx.user.id, meta={"plan": plan.code})
    db.commit()
    # Subscription state only changes after a verified webhook.
    return {"checkout_url": url}


@router.post("/cancel")
def cancel(request: Request, ctx: OrgCtx = Depends(require("owner")), db: Session = Depends(get_db)):
    sub, _ = billing.effective(db, ctx.org_id)
    billing.provider(sub.provider or None).cancel(db, sub)
    audit.record(db, "billing.cancel_requested", request=request, org_id=ctx.org_id, actor_id=ctx.user.id)
    db.commit()
    return {"ok": True, "message": "Cancellation requested. Your plan stays active until the provider confirms the change."}


@router.post("/webhooks/{provider_name}")
async def webhook(provider_name: str, request: Request, db: Session = Depends(get_db)):
    if provider_name != "stripe":
        raise HTTPException(status_code=404, detail="Unknown provider")
    payload = await request.body()
    if len(payload) > 512 * 1024:
        raise HTTPException(status_code=413, detail="Payload too large")
    event = billing.provider("stripe").verify(payload, request.headers)
    be = billing.handle_event(db, "stripe", event)
    if be.status == "failed":
        raise HTTPException(status_code=500, detail="Event processing failed")  # provider retries
    if be.organization_id:
        audit.record(db, "billing.event_processed", org_id=be.organization_id, actor_type="system", resource_type="billing_event", resource_id=be.id, meta={"type": be.type})
        db.commit()
    return {"received": True, "status": be.status}
