from datetime import timedelta

from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import Field
from sqlalchemy import func, select, text, update
from sqlalchemy.orm import Session

from .. import audit, emailer, mfa, ratelimit, sso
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
from ..crypto import decrypt_json, encrypt_json
from ..schemas import EmailIn, LoginIn, PasswordChangeIn, ProfileIn, RegisterIn, ResetIn, Strict, TokenIn
from ..security import hash_password, needs_rehash, new_token, token_hash, verify_password
from .orgs import create_org, me_payload

router = APIRouter(prefix="/api/v1", tags=["auth"])


def _rl(request: Request, name: str, key: str = "") -> None:
    ratelimit.enforce(request, f"auth-{name}", get_settings().rl_auth_per_minute, key.lower())


def start_session(db: Session, user: User, request: Request, response: Response, method: str = "password", org_id=None) -> UserSession:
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
    sess.active_organization_id = org_id or (first.organization_id if first else None)
    sess.auth_method = method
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


def _sso_blocks_password(db: Session, user: User) -> bool:
    """Organizations that enforce SSO keep password sign-in only for their owners (break-glass access)."""
    rows = db.execute(select(OrganizationMember.role, Organization.sso_enforced, Organization.sso_enabled)
                      .join(Organization, Organization.id == OrganizationMember.organization_id).where(OrganizationMember.user_id == user.id)).all()
    return any(enf and on and role != "owner" for role, enf, on in rows)


@router.post("/auth/login")
def login(body: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)):
    _rl(request, "login")
    _rl(request, "login-email", body.email)
    user = db.scalar(select(User).where(User.email == body.email.lower()))
    if not verify_password(user.password_hash if user else None, body.password) or not user.is_active:
        audit.record(db, "auth.login_failed", request=request, actor_id=user.id if user else None, meta={"reason": "bad_credentials"})
        db.commit()
        raise HTTPException(status_code=401, detail="Invalid email or password")
    if _sso_blocks_password(db, user):
        raise HTTPException(status_code=403, detail="Your organization signs in with single sign-on. Use \"Sign in with SSO\".")
    if needs_rehash(user.password_hash):
        user.password_hash = hash_password(body.password)
    if user.totp_enabled_at:
        db.commit()
        # password is right; a code from the authenticator app (or a recovery code) finishes sign-in
        return {"mfa_required": True, "mfa_ticket": mfa.make_ticket(str(user.id))}
    sess = start_session(db, user, request, response)
    audit.record(db, "auth.login", request=request, org_id=sess.active_organization_id, actor_id=user.id)
    db.commit()
    return me_payload(db, user, sess)


class MfaLoginIn(Strict):
    mfa_ticket: str = Field(max_length=500)
    code: str = Field(min_length=6, max_length=20)


def _check_second_factor(db: Session, user: User, code: str) -> str | None:
    """Verify a TOTP code or consume a recovery code. Returns 'totp', 'recovery' or None."""
    secret = decrypt_json(user.totp_secret_encrypted)["secret"]
    counter = mfa.verify_totp(secret, code, user.totp_last_counter)
    if counter is not None:
        user.totp_last_counter = counter
        return "totp"
    left = mfa.use_recovery_code(user.recovery_codes, code)
    if left is not None:
        user.recovery_codes = left
        return "recovery"
    return None


@router.post("/auth/login/mfa")
def login_mfa(body: MfaLoginIn, request: Request, response: Response, db: Session = Depends(get_db)):
    _rl(request, "login-mfa")
    uid = mfa.read_ticket(body.mfa_ticket)
    if uid is None:
        raise HTTPException(status_code=401, detail="Sign-in took too long. Enter your password again.")
    _rl(request, "login-mfa-user", uid)
    user = db.scalar(select(User).where(User.id == uid).with_for_update())
    if user is None or not user.is_active or not user.totp_enabled_at:
        raise HTTPException(status_code=401, detail="Sign-in failed. Enter your password again.")
    used = _check_second_factor(db, user, body.code)
    if used is None:
        audit.record(db, "auth.login_failed", request=request, actor_id=user.id, meta={"reason": "bad_mfa_code"})
        db.commit()
        raise HTTPException(status_code=401, detail="That code is not valid. Check the time on your phone and try again.")
    sess = start_session(db, user, request, response, method="mfa")
    audit.record(db, "auth.login", request=request, org_id=sess.active_organization_id, actor_id=user.id, meta={"second_factor": used})
    if used == "recovery" and emailer.email_configured():
        emailer.send(user.email, "A CloudGuard recovery code was used", f"Someone signed in to your CloudGuard account with a recovery code. {len(user.recovery_codes or [])} codes are left.\n\nIf this was not you, reset your password and your two-factor settings now.")
    db.commit()
    return me_payload(db, user, sess)


# ------------------------------------------------------------------ two-factor setup (signed-in user)
class PasswordConfirmIn(Strict):
    password: str = Field(default="", max_length=256)
    code: str = Field(default="", max_length=20)


def _confirm_password(user: User, password: str) -> None:
    # SSO-only accounts have an unusable password; they confirm with a current code instead
    if not verify_password(user.password_hash, password):
        raise HTTPException(status_code=400, detail="Password is incorrect")


@router.post("/me/mfa/setup")
def mfa_setup(request: Request, auth: Auth = Depends(current_auth), db: Session = Depends(get_db)):
    _rl(request, "mfa-setup", str(auth.user.id))
    if auth.user.totp_enabled_at:
        raise HTTPException(status_code=409, detail="Two-factor authentication is already on")
    secret = mfa.new_secret()
    auth.user.totp_secret_encrypted = encrypt_json({"secret": secret})
    db.commit()
    return {"secret": secret, "otpauth_url": mfa.otpauth_url(secret, auth.user.email)}


@router.post("/me/mfa/enable")
def mfa_enable(body: PasswordConfirmIn, request: Request, auth: Auth = Depends(current_auth), db: Session = Depends(get_db)):
    _rl(request, "mfa-enable", str(auth.user.id))
    u = auth.user
    if u.totp_enabled_at:
        raise HTTPException(status_code=409, detail="Two-factor authentication is already on")
    if not u.totp_secret_encrypted:
        raise HTTPException(status_code=400, detail="Start the setup first")
    if auth.session.auth_method != "sso":
        _confirm_password(u, body.password)
    counter = mfa.verify_totp(decrypt_json(u.totp_secret_encrypted)["secret"], body.code, None)
    if counter is None:
        raise HTTPException(status_code=400, detail="That code is not valid. Scan the QR code again and enter the current 6 digits.")
    plain, hashes = mfa.new_recovery_codes()
    u.totp_enabled_at, u.totp_last_counter, u.recovery_codes = utcnow(), counter, hashes
    # other sessions were opened without the second factor
    db.execute(update(UserSession).where(UserSession.user_id == u.id, UserSession.id != auth.session.id, UserSession.revoked_at.is_(None)).values(revoked_at=utcnow()))
    auth.session.auth_method = "mfa" if auth.session.auth_method == "password" else auth.session.auth_method
    audit.record(db, "auth.mfa_enabled", request=request, org_id=auth.session.active_organization_id, actor_id=u.id)
    db.commit()
    return {"ok": True, "recovery_codes": plain}


@router.post("/me/mfa/disable")
def mfa_disable(body: PasswordConfirmIn, request: Request, auth: Auth = Depends(current_auth), db: Session = Depends(get_db)):
    _rl(request, "mfa-disable", str(auth.user.id))
    u = auth.user
    if not u.totp_enabled_at:
        return {"ok": True}
    _confirm_password(u, body.password)
    if _check_second_factor(db, u, body.code) is None:
        raise HTTPException(status_code=400, detail="That code is not valid")
    u.totp_enabled_at = u.totp_secret_encrypted = u.recovery_codes = u.totp_last_counter = None
    audit.record(db, "auth.mfa_disabled", request=request, org_id=auth.session.active_organization_id, actor_id=u.id)
    db.commit()
    return {"ok": True}


@router.post("/me/mfa/recovery-codes")
def mfa_new_codes(body: PasswordConfirmIn, request: Request, auth: Auth = Depends(current_auth), db: Session = Depends(get_db)):
    _rl(request, "mfa-codes", str(auth.user.id))
    u = auth.user
    if not u.totp_enabled_at:
        raise HTTPException(status_code=400, detail="Two-factor authentication is off")
    _confirm_password(u, body.password)
    plain, u.recovery_codes = mfa.new_recovery_codes()
    audit.record(db, "auth.mfa_recovery_regenerated", request=request, org_id=auth.session.active_organization_id, actor_id=u.id)
    db.commit()
    return {"recovery_codes": plain}


# ------------------------------------------------------------------ single sign-on
SSO_COOKIE = "cg_sso"


def _callback_url() -> str:
    return get_settings().public_url.rstrip("/") + "/api/v1/auth/sso/callback"


def _sso_org(db: Session, email: str | None) -> Organization | None:
    orgs = db.scalars(select(Organization).where(Organization.sso_enabled.is_(True), Organization.sso_config_encrypted.is_not(None))).all()
    if get_settings().company and len(orgs) == 1:
        return orgs[0]
    if not email or "@" not in email:
        return None
    dom = email.rsplit("@", 1)[1].lower()
    for o in orgs:
        cfg = sso.config(o) or {}
        if dom in [d.strip().lower().lstrip("@") for d in str(cfg.get("allowed_domains") or "").split(",") if d.strip()]:
            return o
    return None


def _signin_error(msg: str) -> RedirectResponse:
    r = RedirectResponse(f"/signin?sso_error={quote(msg[:200])}", status_code=303)
    r.delete_cookie(SSO_COOKIE, path="/api/v1/auth/sso")
    return r


@router.get("/auth/sso/start")
def sso_start(request: Request, email: str | None = None, db: Session = Depends(get_db)):
    _rl(request, "sso")
    org = _sso_org(db, (email or "").strip().lower())
    if org is None:
        return _signin_error("Single sign-on is not set up for this email address.")
    try:
        url, sealed = sso.start(str(org.id), sso.config(org), _callback_url(), login_hint=email or None)
    except (sso.SsoError, KeyError) as exc:
        return _signin_error(f"Single sign-on is not available: {exc}")
    r = RedirectResponse(url, status_code=303)
    r.set_cookie(SSO_COOKIE, sealed, max_age=sso.STATE_TTL, httponly=True, secure=get_settings().cookie_secure, samesite="lax", path="/api/v1/auth/sso")
    return r


@router.get("/auth/sso/callback")
def sso_callback(request: Request, code: str = "", state: str = "", error: str = "", db: Session = Depends(get_db)):
    _rl(request, "sso-callback")
    if error:
        return _signin_error(f"The identity provider refused sign-in ({error[:60]}).")
    st = sso.unseal(request.cookies.get(SSO_COOKIE, ""))
    if not st or not code or not state or state != st.get("state"):
        return _signin_error("Sign-in expired or was started in another browser. Try again.")
    org = db.get(Organization, st["org"])
    cfg = sso.config(org) if org else None
    if not org or not org.sso_enabled or not cfg:
        return _signin_error("Single sign-on is turned off.")
    try:
        ident = sso.finish(cfg, code, st["verifier"], _callback_url())
    except (sso.SsoError, KeyError, ValueError) as exc:
        audit.record(db, "auth.sso_failed", request=request, org_id=org.id, meta={"reason": str(exc)[:200]})
        db.commit()
        return _signin_error(str(exc))
    user = db.scalar(select(User).where(User.email == ident["email"]))
    member = db.scalar(select(OrganizationMember).where(OrganizationMember.organization_id == org.id, OrganizationMember.user_id == user.id)) if user else None
    if member is None:
        if not cfg.get("auto_provision"):
            return _signin_error("You do not have access yet. Ask an administrator to invite you.")
        if user is None:
            # random password nobody knows: this account signs in through SSO (or a password reset)
            user = User(email=ident["email"], name=ident["name"], password_hash=hash_password(new_token()), email_verified_at=utcnow())
            db.add(user)
            db.flush()
            audit.record(db, "user.registered", request=request, actor_id=user.id, resource_type="user", resource_id=user.id, meta={"via": "sso"})
        role = cfg.get("default_role") if cfg.get("default_role") in sso.ROLES else "viewer"
        db.add(OrganizationMember(organization_id=org.id, user_id=user.id, role=role))
        audit.record(db, "member.joined", request=request, org_id=org.id, actor_id=user.id, meta={"role": role, "via": "sso"})
    if not user.is_active:
        return _signin_error("This account is disabled.")
    user.email_verified_at = user.email_verified_at or utcnow()
    if not user.name and ident["name"]:
        user.name = ident["name"]
    r = RedirectResponse("/dashboard", status_code=303)
    sess = start_session(db, user, request, r, method="sso", org_id=org.id)
    audit.record(db, "auth.login", request=request, org_id=org.id, actor_id=user.id, meta={"via": "sso"})
    db.commit()
    _ = sess
    r.delete_cookie(SSO_COOKIE, path="/api/v1/auth/sso")
    return r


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
    sso_orgs = db.scalar(select(func.count()).select_from(Organization).where(Organization.sso_enabled.is_(True))) or 0
    return {"edition": "company" if company else "saas",
            "needs_setup": company and _user_count(db) == 0,
            # company installs sign in with one button; hosted installs ask for the email to find the organization
            "sso": "button" if company and sso_orgs == 1 else ("email" if sso_orgs else None)}


@router.get("/me")
def me(auth: Auth = Depends(current_auth), db: Session = Depends(get_db)):
    return me_payload(db, auth.user, auth.session)


@router.patch("/me")
def update_me(body: ProfileIn, auth: Auth = Depends(current_auth), db: Session = Depends(get_db)):
    if body.name is not None:
        auth.user.name = body.name
    if body.phone is not None:
        auth.user.phone = body.phone or None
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
