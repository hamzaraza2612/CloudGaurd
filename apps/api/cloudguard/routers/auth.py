from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import func, select, text, update
from sqlalchemy.orm import Session

from .. import audit, emailer, ratelimit
from ..config import get_settings
from ..db import get_db, utcnow
from ..deps import CSRF_COOKIE, SESSION_COOKIE, Auth, current_auth
from ..models import (
    EmailVerificationToken,
    Invitation,
    Organization,
    OrganizationMember,
    PasswordResetToken,
    User,
    UserSession,
)
from ..schemas import EmailIn, LoginIn, PasswordChangeIn, ProfileIn, RegisterIn, ResetIn, TokenIn
from ..security import hash_password, needs_rehash, new_token, token_hash, verify_password
from .orgs import create_org, me_payload

router = APIRouter(prefix="/api/v1", tags=["auth"])


def _rl(request: Request, name: str, key: str = "") -> None:
    ratelimit.enforce(request, f"auth-{name}", get_settings().rl_auth_per_minute, key.lower())


def start_session(db: Session, user: User, request: Request, response: Response) -> UserSession:
    s = get_settings()
    raw = new_token("cgs_")
    sess = UserSession(
        user_id=user.id,
        token_hash=token_hash(raw),
        csrf_token=new_token(nbytes=24),
        expires_at=utcnow() + timedelta(hours=s.session_ttl_hours),
        ip=ratelimit.client_ip(request),
        user_agent=(request.headers.get("user-agent") or "")[:255],
    )
    first = db.scalar(select(OrganizationMember).where(OrganizationMember.user_id == user.id).order_by(OrganizationMember.created_at))
    sess.active_organization_id = first.organization_id if first else None
    db.add(sess)
    kw = dict(max_age=s.session_ttl_hours * 3600, secure=s.cookie_secure, samesite="lax", path="/", domain=s.cookie_domain or None)
    response.set_cookie(SESSION_COOKIE, raw, httponly=True, **kw)
    response.set_cookie(CSRF_COOKIE, sess.csrf_token, httponly=False, **kw)
    return sess


def _send_verification(db: Session, user: User) -> None:
    if not emailer.email_configured():
        return
    raw = new_token()
    db.add(EmailVerificationToken(user_id=user.id, token_hash=token_hash(raw), expires_at=utcnow() + timedelta(hours=get_settings().email_verify_ttl_hours)))
    link = f"{get_settings().public_url.rstrip('/')}/verify-email?token={raw}"
    emailer.send(user.email, "Verify your CloudGuard email", f"Confirm your email address:\n\n{link}\n\nThis link expires in {get_settings().email_verify_ttl_hours} hours.")


def _accept_invitation(db: Session, request: Request, user: User, raw: str) -> Invitation:
    inv = db.scalar(select(Invitation).where(Invitation.token_hash == token_hash(raw)).with_for_update())
    if inv is None or inv.accepted_at or inv.revoked_at or inv.expires_at <= utcnow() or inv.email.lower() != user.email.lower():
        raise HTTPException(status_code=400, detail="Invitation is invalid or has expired")
    exists = db.scalar(select(OrganizationMember).where(OrganizationMember.organization_id == inv.organization_id, OrganizationMember.user_id == user.id))
    if not exists:
        db.add(OrganizationMember(organization_id=inv.organization_id, user_id=user.id, role=inv.role))
    inv.accepted_at = utcnow()
    audit.record(db, "member.joined", request=request, org_id=inv.organization_id, actor_id=user.id, resource_type="invitation", resource_id=inv.id, meta={"role": inv.role})
    return inv


def _user_count(db: Session) -> int:
    return db.scalar(select(func.count()).select_from(User)) or 0


@router.post("/auth/register", status_code=201)
def register(body: RegisterIn, request: Request, response: Response, db: Session = Depends(get_db)):
    _rl(request, "register")
    email = body.email.lower()
    first_run = False
    if get_settings().company:
        db.execute(text("SELECT pg_advisory_xact_lock(727001)"))  # two first sign-ups at once must not both become owner
        # One company per install: the very first account sets it up, everyone else joins by invitation.
        first_run = _user_count(db) == 0
        if not first_run and not body.invitation_token:
            raise HTTPException(status_code=403, detail="Sign-up is closed. Ask an administrator for an invitation.")
        if first_run and not body.organization_name:
            raise HTTPException(status_code=422, detail="Enter your company name")
    if db.scalar(select(User).where(User.email == email)):
        raise HTTPException(status_code=400, detail="Unable to register with this email address")
    user = User(email=email, name=body.name, password_hash=hash_password(body.password))
    if first_run:
        user.is_platform_admin = True
        user.email_verified_at = utcnow()  # nobody else could have received a verification mail yet
    db.add(user)
    db.flush()
    audit.record(db, "user.registered", request=request, actor_id=user.id, resource_type="user", resource_id=user.id)
    if body.invitation_token:
        inv = _accept_invitation(db, request, user, body.invitation_token)
        user.email_verified_at = utcnow()  # invitation link proves mailbox ownership
        db.flush()
        _ = inv
    elif body.organization_name:
        create_org(db, request, user, body.organization_name)
    _send_verification(db, user)
    sess = start_session(db, user, request, response)
    db.commit()
    return me_payload(db, user, sess)


@router.post("/auth/login")
def login(body: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)):
    _rl(request, "login")
    _rl(request, "login-email", body.email)
    user = db.scalar(select(User).where(User.email == body.email.lower()))
    if not verify_password(user.password_hash if user else None, body.password) or not user.is_active:
        audit.record(db, "auth.login_failed", request=request, actor_id=user.id if user else None, meta={"reason": "bad_credentials"})
        db.commit()
        raise HTTPException(status_code=401, detail="Invalid email or password")
    if needs_rehash(user.password_hash):
        user.password_hash = hash_password(body.password)
    sess = start_session(db, user, request, response)
    audit.record(db, "auth.login", request=request, org_id=sess.active_organization_id, actor_id=user.id)
    db.commit()
    return me_payload(db, user, sess)


@router.post("/auth/logout")
def logout(response: Response, request: Request, auth: Auth = Depends(current_auth), db: Session = Depends(get_db)):
    auth.session.revoked_at = utcnow()
    audit.record(db, "auth.logout", request=request, org_id=auth.session.active_organization_id, actor_id=auth.user.id)
    db.commit()
    response.delete_cookie(SESSION_COOKIE, path="/")
    response.delete_cookie(CSRF_COOKIE, path="/")
    return {"ok": True}


@router.post("/auth/forgot-password")
def forgot(body: EmailIn, request: Request, db: Session = Depends(get_db)):
    _rl(request, "forgot")
    _rl(request, "forgot-email", body.email)
    user = db.scalar(select(User).where(User.email == body.email.lower()))
    if user and user.is_active and emailer.email_configured():
        raw = new_token()
        db.add(PasswordResetToken(user_id=user.id, token_hash=token_hash(raw), expires_at=utcnow() + timedelta(minutes=get_settings().password_reset_ttl_minutes)))
        link = f"{get_settings().public_url.rstrip('/')}/reset-password?token={raw}"
        emailer.send(user.email, "Reset your CloudGuard password", f"Reset your password:\n\n{link}\n\nThis link expires in {get_settings().password_reset_ttl_minutes} minutes and can be used once. If you did not request it, ignore this email.")
        audit.record(db, "auth.password_reset_requested", request=request, actor_id=user.id)
        db.commit()
    # identical response whether or not the account exists
    return {"ok": True, "email_configured": emailer.email_configured()}


@router.post("/auth/reset-password")
def reset_password(body: ResetIn, request: Request, db: Session = Depends(get_db)):
    _rl(request, "reset")
    tok = db.scalar(select(PasswordResetToken).where(PasswordResetToken.token_hash == token_hash(body.token)).with_for_update())
    if tok is None or tok.used_at or tok.expires_at <= utcnow():
        raise HTTPException(status_code=400, detail="Reset link is invalid or has expired")
    tok.used_at = utcnow()
    user = db.get(User, tok.user_id)
    user.password_hash = hash_password(body.password)
    db.execute(update(UserSession).where(UserSession.user_id == user.id, UserSession.revoked_at.is_(None)).values(revoked_at=utcnow()))
    db.execute(update(PasswordResetToken).where(PasswordResetToken.user_id == user.id, PasswordResetToken.used_at.is_(None)).values(used_at=utcnow()))
    audit.record(db, "auth.password_reset", request=request, actor_id=user.id)
    db.commit()
    return {"ok": True}


@router.post("/auth/verify-email")
def verify_email(body: TokenIn, request: Request, db: Session = Depends(get_db)):
    _rl(request, "verify")
    tok = db.scalar(select(EmailVerificationToken).where(EmailVerificationToken.token_hash == token_hash(body.token)).with_for_update())
    if tok is None or tok.used_at or tok.expires_at <= utcnow():
        raise HTTPException(status_code=400, detail="Verification link is invalid or has expired")
    tok.used_at = utcnow()
    user = db.get(User, tok.user_id)
    user.email_verified_at = user.email_verified_at or utcnow()
    audit.record(db, "auth.email_verified", request=request, actor_id=user.id)
    db.commit()
    return {"ok": True}


@router.post("/auth/resend-verification")
def resend_verification(request: Request, auth: Auth = Depends(current_auth), db: Session = Depends(get_db)):
    _rl(request, "resend", str(auth.user.id))
    if auth.user.email_verified_at is None:
        _send_verification(db, auth.user)
        db.commit()
    return {"ok": True, "email_configured": emailer.email_configured()}


@router.get("/setup")
def setup_state(db: Session = Depends(get_db)):
    """Public: which edition runs here and whether the first account still has to be created."""
    company = get_settings().company
    return {"edition": "company" if company else "saas",
            "needs_setup": company and _user_count(db) == 0}


@router.get("/me")
def me(auth: Auth = Depends(current_auth), db: Session = Depends(get_db)):
    return me_payload(db, auth.user, auth.session)


@router.patch("/me")
def update_me(body: ProfileIn, auth: Auth = Depends(current_auth), db: Session = Depends(get_db)):
    if body.name is not None:
        auth.user.name = body.name
    if body.timezone is not None:
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

        try:
            ZoneInfo(body.timezone)
        except (ZoneInfoNotFoundError, ValueError) as e:
            raise HTTPException(status_code=422, detail="Unknown timezone") from e
        auth.user.timezone = body.timezone
    db.commit()
    return me_payload(db, auth.user, auth.session)


@router.post("/me/password")
def change_password(body: PasswordChangeIn, request: Request, auth: Auth = Depends(current_auth), db: Session = Depends(get_db)):
    _rl(request, "pwchange", str(auth.user.id))
    if not verify_password(auth.user.password_hash, body.current_password):
        raise HTTPException(status_code=400, detail="Current password is incorrect")
    auth.user.password_hash = hash_password(body.new_password)
    db.execute(
        update(UserSession)
        .where(UserSession.user_id == auth.user.id, UserSession.id != auth.session.id, UserSession.revoked_at.is_(None))
        .values(revoked_at=utcnow())
    )
    audit.record(db, "auth.password_changed", request=request, org_id=auth.session.active_organization_id, actor_id=auth.user.id)
    db.commit()
    return {"ok": True}


@router.get("/invitations/{token}")
def invitation_info(token: str, request: Request, db: Session = Depends(get_db)):
    _rl(request, "invite-info")
    inv = db.scalar(select(Invitation).where(Invitation.token_hash == token_hash(token)))
    if inv is None or inv.accepted_at or inv.revoked_at or inv.expires_at <= utcnow():
        raise HTTPException(status_code=404, detail="Invitation not found or expired")
    org = db.get(Organization, inv.organization_id)
    has_account = db.scalar(select(User.id).where(User.email == inv.email.lower())) is not None
    return {"email": inv.email, "role": inv.role, "organization_name": org.name, "has_account": has_account}


@router.post("/invitations/{token}/accept")
def accept_invitation(token: str, request: Request, auth: Auth = Depends(current_auth), db: Session = Depends(get_db)):
    inv = _accept_invitation(db, request, auth.user, token)
    auth.session.active_organization_id = inv.organization_id
    db.commit()
    return me_payload(db, auth.user, auth.session)
