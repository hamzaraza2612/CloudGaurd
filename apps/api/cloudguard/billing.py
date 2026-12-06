"""Plans, subscriptions, usage limits and provider adapters.

Paid access is only granted from verified provider webhooks (see handle_event); never from browser redirects.
"""

import hashlib
import hmac
import json
import logging
import time
import uuid
from datetime import UTC, datetime, timedelta

import httpx
from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .config import get_settings
from .db import utcnow
from .models import BillingEvent, Invoice, Organization, OrganizationMember, Plan, Server, Subscription

log = logging.getLogger("cloudguard.billing")
USABLE = {"trialing", "active", "past_due"}


def ensure_subscription(db: Session, org: Organization) -> Subscription:
    sub = db.scalar(select(Subscription).where(Subscription.organization_id == org.id))
    if sub is None:
        s = get_settings()
        sub = Subscription(
            organization_id=org.id,
            plan_code=s.trial_plan,
            status="trialing",
            trial_ends_at=utcnow() + timedelta(days=s.trial_days),
            provider=None,
        )
        db.add(sub)
        db.flush()
    return sub


def refresh_status(sub: Subscription) -> Subscription:
    now = utcnow()
    if sub.status == "trialing" and sub.trial_ends_at and sub.trial_ends_at <= now:
        sub.status = "expired"
        sub.updated_at = now
    return sub


def effective(db: Session, org_id: uuid.UUID) -> tuple[Subscription, Plan]:
    org = db.get(Organization, org_id)
    sub = refresh_status(ensure_subscription(db, org))
    plan = db.get(Plan, sub.plan_code)
    return sub, plan


def usage(db: Session, org_id: uuid.UUID) -> dict:
    servers = db.scalar(select(func.count()).select_from(Server).where(Server.organization_id == org_id, Server.status.in_(("active", "disabled")))) or 0
    members = db.scalar(select(func.count()).select_from(OrganizationMember).where(OrganizationMember.organization_id == org_id)) or 0
    return {"servers": servers, "members": members}


def require_usable(db: Session, org_id: uuid.UUID) -> tuple[Subscription, Plan]:
    sub, plan = effective(db, org_id)
    if get_settings().company:  # a company's own install has no plans or limits
        return sub, plan
    if sub.status not in USABLE:
        raise HTTPException(status_code=402, detail="Your subscription is not active. Choose a plan on the Subscription page to continue.")
    return sub, plan


def check_server_limit(db: Session, org_id: uuid.UUID) -> None:
    if get_settings().company:
        return
    _, plan = require_usable(db, org_id)
    if plan.max_servers is not None and usage(db, org_id)["servers"] >= plan.max_servers:
        raise HTTPException(status_code=402, detail=f"Your {plan.name} plan allows {plan.max_servers} servers. Upgrade to add more.")


def check_member_limit(db: Session, org_id: uuid.UUID, pending: int = 0) -> None:
    if get_settings().company:
        return
    _, plan = require_usable(db, org_id)
    if plan.max_members is not None and usage(db, org_id)["members"] + pending >= plan.max_members:
        raise HTTPException(status_code=402, detail=f"Your {plan.name} plan allows {plan.max_members} members. Upgrade to add more.")


# ---------------- providers ----------------
class ManualProvider:
    name = "manual"

    def checkout(self, db, org, plan, user_email) -> str:
        raise HTTPException(
            status_code=400,
            detail="Online payment is not configured on this installation. Ask the platform administrator to change your plan.",
        )

    def cancel(self, db, sub) -> None:
        raise HTTPException(status_code=400, detail="Online payment is not configured on this installation.")

    def verify(self, payload: bytes, headers) -> dict:
        raise HTTPException(status_code=400, detail="Unsupported provider")


class StripeProvider:
    name = "stripe"
    api = "https://api.stripe.com/v1"
    tolerance = 300

    def __init__(self):
        s = get_settings()
        self.key, self.whsec = s.stripe_secret_key, s.stripe_webhook_secret

    def _post(self, path: str, data: dict) -> dict:
        if not self.key:
            raise HTTPException(status_code=400, detail="Stripe is not configured")
        r = httpx.post(self.api + path, data=data, auth=(self.key, ""), timeout=20)
        if r.status_code >= 400:
            log.warning("stripe api error", extra={"status": r.status_code})
            raise HTTPException(status_code=502, detail="Payment provider error. Please try again.")
        return r.json()

    def checkout(self, db, org, plan, user_email) -> str:
        if not plan.provider_price_id:
            raise HTTPException(status_code=400, detail="This plan is not purchasable online")
        base = get_settings().public_url.rstrip("/")
        data = {
            "mode": "subscription",
            "line_items[0][price]": plan.provider_price_id,
            "line_items[0][quantity]": "1",
            "client_reference_id": str(org.id),
            "subscription_data[metadata][organization_id]": str(org.id),
            "subscription_data[metadata][plan_code]": plan.code,
            "success_url": f"{base}/billing?checkout=success",
            "cancel_url": f"{base}/billing?checkout=cancel",
            "customer_email": user_email,
        }
        return self._post("/checkout/sessions", data)["url"]

    def cancel(self, db, sub) -> None:
        if not sub.provider_subscription_id:
            raise HTTPException(status_code=400, detail="No paid subscription to cancel")
        self._post(f"/subscriptions/{sub.provider_subscription_id}", {"cancel_at_period_end": "true"})

    def verify(self, payload: bytes, headers) -> dict:
        if not self.whsec:
            raise HTTPException(status_code=400, detail="Webhook secret not configured")
        sig = headers.get("stripe-signature", "")
        parts = dict(p.split("=", 1) for p in sig.split(",") if "=" in p)
        t = parts.get("t", "")
        v1s = [v for k, v in (p.split("=", 1) for p in sig.split(",") if "=" in p) if k == "v1"]
        if not t.isdigit() or abs(time.time() - int(t)) > self.tolerance:
            raise HTTPException(status_code=400, detail="Invalid signature timestamp")
        expected = hmac.new(self.whsec.encode(), f"{t}.".encode() + payload, hashlib.sha256).hexdigest()
        if not any(hmac.compare_digest(expected, v) for v in v1s):
            raise HTTPException(status_code=400, detail="Invalid signature")
        return json.loads(payload)


def provider(name: str | None = None):
    name = name or get_settings().billing_provider
    if name == "stripe":
        return StripeProvider()
    return ManualProvider()


_STRIPE_STATUS = {"trialing": "active", "active": "active", "past_due": "past_due", "unpaid": "past_due", "canceled": "canceled", "incomplete_expired": "canceled"}


def _ts(v) -> datetime | None:
    return datetime.fromtimestamp(int(v), UTC) if v else None


def handle_event(db: Session, provider_name: str, event: dict) -> BillingEvent:
    """Idempotent processing of a verified provider event."""
    event_id = str(event.get("id", ""))
    if not event_id:
        raise HTTPException(status_code=400, detail="Missing event id")
    existing = db.scalar(select(BillingEvent).where(BillingEvent.provider == provider_name, BillingEvent.event_id == event_id))
    if existing and existing.status in ("processed", "ignored"):
        return existing
    be = existing or BillingEvent(provider=provider_name, event_id=event_id, type=str(event.get("type", ""))[:128], payload=event, attempts=0, status="received")
    if existing is None:
        db.add(be)
    be.attempts += 1
    try:
        _apply_stripe(db, be, event)
        be.processed_at = utcnow()
    except Exception as exc:
        be.status, be.error = "failed", type(exc).__name__
        log.exception("billing event failed")
    db.commit()
    return be


def _apply_stripe(db: Session, be: BillingEvent, event: dict) -> None:
    obj = (event.get("data") or {}).get("object") or {}
    typ = be.type
    if typ.startswith("customer.subscription."):
        org_id = (obj.get("metadata") or {}).get("organization_id")
        plan_code = (obj.get("metadata") or {}).get("plan_code")
        sub = db.scalar(select(Subscription).where(Subscription.provider_subscription_id == obj.get("id")))
        if sub is None and org_id:
            sub = db.scalar(select(Subscription).where(Subscription.organization_id == uuid.UUID(org_id)))
        if sub is None:
            be.status = "ignored"
            return
        be.organization_id = sub.organization_id
        sub.provider = "stripe"
        sub.provider_subscription_id = obj.get("id")
        sub.provider_customer_id = obj.get("customer")
        if plan_code and db.get(Plan, plan_code):
            sub.plan_code = plan_code
        status = "canceled" if typ.endswith(".deleted") else _STRIPE_STATUS.get(obj.get("status"), "past_due")
        sub.status = status
        sub.current_period_end = _ts(obj.get("current_period_end"))
        sub.cancel_at_period_end = bool(obj.get("cancel_at_period_end"))
        sub.updated_at = utcnow()
        be.status = "processed"
    elif typ in ("invoice.paid", "invoice.payment_failed", "invoice.finalized"):
        sub = db.scalar(select(Subscription).where(Subscription.provider_subscription_id == obj.get("subscription")))
        if sub is None:
            be.status = "ignored"
            return
        be.organization_id = sub.organization_id
        inv = db.scalar(select(Invoice).where(Invoice.provider == "stripe", Invoice.provider_invoice_id == obj.get("id")))
        if inv is None:
            inv = Invoice(organization_id=sub.organization_id, provider="stripe", provider_invoice_id=obj.get("id"), amount_cents=0, currency="USD", status="open")
            db.add(inv)
        inv.amount_cents = int(obj.get("amount_paid") or obj.get("amount_due") or 0)
        inv.currency = str(obj.get("currency") or "usd").upper()[:3]
        inv.status = "paid" if typ == "invoice.paid" else ("failed" if typ == "invoice.payment_failed" else str(obj.get("status") or "open"))
        inv.hosted_url = obj.get("hosted_invoice_url")
        if typ == "invoice.payment_failed" and sub.status == "active":
            sub.status = "past_due"
        be.status = "processed"
    else:
        be.status = "ignored"
