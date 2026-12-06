import uuid
from datetime import timedelta

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import audit, billing, emailer, ratelimit, sso
from ..config import get_settings
from ..db import get_db, utcnow
from ..deps import Auth, OrgCtx, current_auth, not_found, org_ctx, require
from ..models import AuditLog, Invitation, Organization, OrganizationMember, User, UserSession
from ..crypto import encrypt_json
from ..schemas import InviteIn, MemberPatchIn, OrgCreateIn, OrgPatchIn, Strict
from ..security import new_token, token_hash

router = APIRouter(prefix="/api/v1", tags=["organizations"])


def create_org(db: Session, request: Request, user: User, name: str) -> Organization:
    org = Organization(name=name)
    db.add(org)
    db.flush()
    db.add(OrganizationMember(organization_id=org.id, user_id=user.id, role="owner"))
    billing.ensure_subscription(db, org)
    from ..alerting import create_default_rules

    create_default_rules(db, org.id)
    audit.record(db, "organization.created", request=request, org_id=org.id, actor_id=user.id, resource_type="organization", resource_id=org.id)
    return org


def me_payload(db: Session, user: User, sess: UserSession) -> dict:
    rows = db.execute(
        select(OrganizationMember, Organization).join(Organization, Organization.id == OrganizationMember.organization_id).where(OrganizationMember.user_id == user.id)
    ).all()
    orgs = [{"id": str(o.id), "name": o.name, "role": m.role} for m, o in rows]
    active = next((o for o in orgs if o["id"] == str(sess.active_organization_id)), orgs[0] if orgs else None)
    return {
        "user": {
            "id": str(user.id),
            "email": user.email,
            "name": user.name,
            "timezone": user.timezone,
            "email_verified": user.email_verified_at is not None,
            "is_platform_admin": user.is_platform_admin,
            "phone": user.phone,
            "mfa_enabled": user.totp_enabled_at is not None,
            "recovery_codes_left": len(user.recovery_codes or []) if user.totp_enabled_at else 0,
        },
        "organizations": orgs,
        "active_organization": active,
        "csrf_token": sess.csrf_token,
        "email_configured": emailer.email_configured(),
        "edition": "company" if get_settings().company else "saas",
        "auth_method": sess.auth_method,
        "mfa_setup_required": bool(active) and user.totp_enabled_at is None and sess.auth_method != "sso"
        and any(o.require_2fa for m, o in rows if str(o.id) == active["id"]),
    }


def org_payload(db: Session, org: Organization, role: str) -> dict:
    return {"id": str(org.id), "name": org.name, "log_collection_enabled": org.log_collection_enabled, "role": role, "created_at": org.created_at}


@router.post("/organizations", status_code=201)
def create_organization(body: OrgCreateIn, request: Request, auth: Auth = Depends(current_auth), db: Session = Depends(get_db)):
    ratelimit.enforce(request, "org-create", 5, str(auth.user.id))
    if get_settings().company and db.scalar(select(func.count()).select_from(Organization)) > 0:
        raise HTTPException(status_code=403, detail="This installation has one organization. Ask an administrator for an invitation.")
    org = create_org(db, request, auth.user, body.name)
    auth.session.active_organization_id = org.id
    db.commit()
    return org_payload(db, org, "owner")


@router.post("/organizations/{org_id}/switch")
def switch_org(org_id: uuid.UUID, auth: Auth = Depends(current_auth), db: Session = Depends(get_db)):
    m = db.scalar(select(OrganizationMember).where(OrganizationMember.organization_id == org_id, OrganizationMember.user_id == auth.user.id))
    if m is None:
        raise not_found("Organization")
    auth.session.active_organization_id = org_id
    db.commit()
    return me_payload(db, auth.user, auth.session)


@router.get("/organizations/current")
def get_current(ctx: OrgCtx = Depends(org_ctx), db: Session = Depends(get_db)):
    return org_payload(db, ctx.org, ctx.role)


@router.patch("/organizations/current")
def patch_current(body: OrgPatchIn, request: Request, ctx: OrgCtx = Depends(require("admin")), db: Session = Depends(get_db)):
    changes = body.model_dump(exclude_none=True)
    for k, v in changes.items():
        setattr(ctx.org, k, v)
    if changes:
        action = "logs.collection_changed" if "log_collection_enabled" in changes else "organization.updated"
        audit.record(db, action, request=request, org_id=ctx.org_id, actor_id=ctx.user.id, resource_type="organization", resource_id=ctx.org_id, meta=changes)
    db.commit()
    return org_payload(db, ctx.org, ctx.role)


def _member_out(m: OrganizationMember) -> dict:
    return {"id": str(m.id), "user_id": str(m.user_id), "email": m.user.email, "name": m.user.name, "role": m.role, "joined_at": m.created_at,
            "mfa_enabled": m.user.totp_enabled_at is not None, "has_phone": bool(m.user.phone)}


# ------------------------------------------------------------------ security: required 2FA and single sign-on
class SsoIn(Strict):
    issuer: str = Field(min_length=8, max_length=300)
    client_id: str = Field(min_length=1, max_length=300)
    client_secret: str = Field(default="", max_length=500)  # blank = keep the stored one
    allowed_domains: str = Field(default="", max_length=500)
    default_role: Literal["viewer", "operator", "admin"] = "viewer"
    auto_provision: bool = False


class SecurityIn(Strict):
    require_2fa: bool | None = None
    sso_enabled: bool | None = None
    sso_enforced: bool | None = None
    sso: SsoIn | None = None


def _security_out(org: Organization) -> dict:
    cfg = sso.config(org) or {}
    return {
        "require_2fa": org.require_2fa, "sso_enabled": org.sso_enabled, "sso_enforced": org.sso_enforced,
        "sso": {k: cfg.get(k) for k in ("issuer", "client_id", "allowed_domains", "default_role", "auto_provision")} | {"has_secret": bool(cfg.get("client_secret"))} if cfg else None,
        "callback_url": get_settings().public_url.rstrip("/") + "/api/v1/auth/sso/callback",
    }


@router.get("/organizations/current/security")
def get_security(ctx: OrgCtx = Depends(require("admin"))):
    return _security_out(ctx.org)


@router.put("/organizations/current/security")
def put_security(body: SecurityIn, request: Request, ctx: OrgCtx = Depends(require("admin")), db: Session = Depends(get_db)):
    org = ctx.org
    if body.sso is not None:
        old = sso.config(org) or {}
        new = body.sso.model_dump()
        if not new["client_secret"]:
            new["client_secret"] = old.get("client_secret", "")
        if not new["issuer"].startswith("https://") and not (new["issuer"].startswith("http://") and get_settings().allow_private_targets):
            raise HTTPException(status_code=422, detail="Issuer URL must start with https://")
        org.sso_config_encrypted = encrypt_json(new)
    if body.sso_enabled:
        cfg = sso.config(org)
        if not cfg:
            raise HTTPException(status_code=422, detail="Save the identity provider settings first")
        try:
            sso.discover(cfg["issuer"])  # fail now, not when people try to sign in
        except sso.SsoError as exc:
            raise HTTPException(status_code=422, detail=f"Cannot use this issuer: {exc}") from exc
    if body.sso_enabled is not None:
        org.sso_enabled = body.sso_enabled
    if body.sso_enforced is not None:
        if body.sso_enforced and not org.sso_enabled:
            raise HTTPException(status_code=422, detail="Turn on single sign-on before enforcing it")
        org.sso_enforced = body.sso_enforced and org.sso_enabled
    if not org.sso_enabled:
        org.sso_enforced = False
    if body.require_2fa is not None:
        if body.require_2fa and ctx.user.totp_enabled_at is None and ctx.session.auth_method != "sso":
            raise HTTPException(status_code=422, detail="Turn on two-factor authentication for your own account first")
        org.require_2fa = body.require_2fa
    audit.record(db, "organization.security_changed", request=request, org_id=org.id, actor_id=ctx.user.id,
                 meta={"require_2fa": org.require_2fa, "sso_enabled": org.sso_enabled, "sso_enforced": org.sso_enforced})
    db.commit()
    return _security_out(org)


@router.get("/organizations/current/members")
def list_members(ctx: OrgCtx = Depends(org_ctx), db: Session = Depends(get_db)):
    members = db.scalars(select(OrganizationMember).where(OrganizationMember.organization_id == ctx.org_id).order_by(OrganizationMember.created_at)).all()
    out = {"members": [_member_out(m) for m in members]}
    if ctx.at_least("admin"):
        invs = db.scalars(
            select(Invitation).where(Invitation.organization_id == ctx.org_id, Invitation.accepted_at.is_(None), Invitation.revoked_at.is_(None), Invitation.expires_at > utcnow())
        ).all()
        out["invitations"] = [{"id": str(i.id), "email": i.email, "role": i.role, "expires_at": i.expires_at} for i in invs]
    return out


@router.post("/organizations/current/invitations", status_code=201)
def invite(body: InviteIn, request: Request, ctx: OrgCtx = Depends(require("admin")), db: Session = Depends(get_db)):
    ratelimit.enforce(request, "invite", 30, str(ctx.org_id))
    email = body.email.lower()
    existing_user = db.scalar(select(User).where(User.email == email))
    if existing_user and db.scalar(select(OrganizationMember).where(OrganizationMember.organization_id == ctx.org_id, OrganizationMember.user_id == existing_user.id)):
        raise HTTPException(status_code=409, detail="This person is already a member")
    pending = db.scalar(
        select(func.count()).select_from(Invitation).where(Invitation.organization_id == ctx.org_id, Invitation.accepted_at.is_(None), Invitation.revoked_at.is_(None), Invitation.expires_at > utcnow())
    ) or 0
    billing.check_member_limit(db, ctx.org_id, pending)
    raw = new_token("cgi_")
    inv = Invitation(
        organization_id=ctx.org_id, email=email, role=body.role, token_hash=token_hash(raw), invited_by=ctx.user.id,
        expires_at=utcnow() + timedelta(hours=get_settings().invitation_ttl_hours),
    )
    db.add(inv)
    db.flush()
    link = f"{get_settings().public_url.rstrip('/')}/invite/{raw}"
    sent = emailer.send(email, f"You're invited to {ctx.org.name} on CloudGuard", f"{ctx.user.name or ctx.user.email} invited you to join {ctx.org.name} as {body.role}.\n\nAccept: {link}\n\nThis link expires in {get_settings().invitation_ttl_hours} hours.")
    audit.record(db, "member.invited", request=request, org_id=ctx.org_id, actor_id=ctx.user.id, resource_type="invitation", resource_id=inv.id, meta={"email": email, "role": body.role})
    db.commit()
    # The link is shown once to the inviter so invitations work without SMTP.
    return {"id": str(inv.id), "email": email, "role": body.role, "expires_at": inv.expires_at, "email_sent": sent, "invite_link": link}


@router.delete("/organizations/current/invitations/{inv_id}")
def revoke_invitation(inv_id: uuid.UUID, request: Request, ctx: OrgCtx = Depends(require("admin")), db: Session = Depends(get_db)):
    inv = db.scalar(select(Invitation).where(Invitation.id == inv_id, Invitation.organization_id == ctx.org_id))
    if inv is None:
        raise not_found("Invitation")
    inv.revoked_at = utcnow()
    audit.record(db, "member.invitation_revoked", request=request, org_id=ctx.org_id, actor_id=ctx.user.id, resource_type="invitation", resource_id=inv.id)
    db.commit()
    return {"ok": True}


def _get_member(db: Session, ctx: OrgCtx, member_id: uuid.UUID) -> OrganizationMember:
    m = db.scalar(select(OrganizationMember).where(OrganizationMember.id == member_id, OrganizationMember.organization_id == ctx.org_id))
    if m is None:
        raise not_found("Member")
    return m


@router.patch("/organizations/current/members/{member_id}")
def change_role(member_id: uuid.UUID, body: MemberPatchIn, request: Request, ctx: OrgCtx = Depends(require("admin")), db: Session = Depends(get_db)):
    m = _get_member(db, ctx, member_id)
    if m.role == "owner" or body.role == "owner":
        raise HTTPException(status_code=403, detail="Use ownership transfer to change the owner")
    if m.user_id == ctx.user.id:
        raise HTTPException(status_code=400, detail="You cannot change your own role")
    old = m.role
    m.role = body.role
    audit.record(db, "member.role_changed", request=request, org_id=ctx.org_id, actor_id=ctx.user.id, resource_type="member", resource_id=m.id, meta={"from": old, "to": body.role})
    db.commit()
    return _member_out(m)


@router.delete("/organizations/current/members/{member_id}")
def remove_member(member_id: uuid.UUID, request: Request, ctx: OrgCtx = Depends(require("admin")), db: Session = Depends(get_db)):
    m = _get_member(db, ctx, member_id)
    if m.role == "owner":
        raise HTTPException(status_code=403, detail="The owner cannot be removed")
    db.delete(m)
    audit.record(db, "member.removed", request=request, org_id=ctx.org_id, actor_id=ctx.user.id, resource_type="member", resource_id=m.id, meta={"user_id": str(m.user_id)})
    db.commit()
    return {"ok": True}


@router.post("/organizations/current/transfer-ownership/{member_id}")
def transfer(member_id: uuid.UUID, request: Request, ctx: OrgCtx = Depends(require("owner")), db: Session = Depends(get_db)):
    m = _get_member(db, ctx, member_id)
    if m.user_id == ctx.user.id:
        raise HTTPException(status_code=400, detail="You already own this organization")
    me = db.scalar(select(OrganizationMember).where(OrganizationMember.organization_id == ctx.org_id, OrganizationMember.user_id == ctx.user.id))
    me.role, m.role = "admin", "owner"
    audit.record(db, "organization.ownership_transferred", request=request, org_id=ctx.org_id, actor_id=ctx.user.id, resource_type="member", resource_id=m.id)
    db.commit()
    return {"ok": True}


@router.get("/audit-logs")
def audit_logs(
    ctx: OrgCtx = Depends(require("admin")), db: Session = Depends(get_db),
    limit: int = Query(50, ge=1, le=200), before_id: int | None = None,
):
    q = select(AuditLog).where(AuditLog.organization_id == ctx.org_id)
    if before_id:
        q = q.where(AuditLog.id < before_id)
    rows = db.scalars(q.order_by(AuditLog.id.desc()).limit(limit)).all()
    users = {u.id: u.email for u in db.scalars(select(User).where(User.id.in_({r.actor_user_id for r in rows if r.actor_user_id})))}
    return {
        "items": [
            {"id": r.id, "action": r.action, "actor": users.get(r.actor_user_id), "actor_type": r.actor_type, "resource_type": r.resource_type,
             "resource_id": r.resource_id, "metadata": r.meta, "created_at": r.created_at, "ip": r.ip}
            for r in rows
        ],
        "next_before_id": rows[-1].id if len(rows) == limit else None,
    }
