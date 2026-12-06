"""Request dependencies: session auth, CSRF, organization scoping, role checks, agent auth."""

import uuid
from dataclasses import dataclass
from datetime import timedelta

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import get_settings
from .db import get_db, utcnow
from .models import AgentCredential, Organization, OrganizationMember, Server, User, UserSession
from .security import consteq, token_hash

SESSION_COOKIE = "cg_session"
CSRF_COOKIE = "cg_csrf"
ROLE_RANK = {"viewer": 0, "operator": 1, "admin": 2, "owner": 3}
UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}


def not_found(what: str = "Resource") -> HTTPException:
    return HTTPException(status_code=404, detail=f"{what} not found")


@dataclass
class Auth:
    user: User
    session: UserSession


@dataclass
class OrgCtx:
    user: User
    session: UserSession
    org: Organization
    role: str

    @property
    def org_id(self) -> uuid.UUID:
        return self.org.id

    def at_least(self, role: str) -> bool:
        return ROLE_RANK[self.role] >= ROLE_RANK[role]


def current_auth(request: Request, db: Session = Depends(get_db)) -> Auth:
    raw = request.cookies.get(SESSION_COOKIE)
    if not raw:
        raise HTTPException(status_code=401, detail="Not authenticated")
    sess = db.scalar(select(UserSession).where(UserSession.token_hash == token_hash(raw)))
    now = utcnow()
    s = get_settings()
    if (
        sess is None
        or sess.revoked_at is not None
        or sess.expires_at <= now
        or sess.last_seen_at + timedelta(hours=s.session_idle_hours) <= now
    ):
        raise HTTPException(status_code=401, detail="Session expired")
    user = db.get(User, sess.user_id)
    if user is None or not user.is_active:
        raise HTTPException(status_code=401, detail="Not authenticated")
    if request.method in UNSAFE:
        header = request.headers.get("x-csrf-token", "")
        if not header or not consteq(header, sess.csrf_token):
            raise HTTPException(status_code=403, detail="CSRF check failed")
    if (now - sess.last_seen_at).total_seconds() > 60:
        sess.last_seen_at = now
        db.commit()
    return Auth(user=user, session=sess)


def org_ctx(auth: Auth = Depends(current_auth), db: Session = Depends(get_db)) -> OrgCtx:
    org_id = auth.session.active_organization_id
    member = None
    if org_id:
        member = db.scalar(
            select(OrganizationMember).where(OrganizationMember.organization_id == org_id, OrganizationMember.user_id == auth.user.id)
        )
    if member is None:
        # fall back to the user's first membership
        member = db.scalar(
            select(OrganizationMember).where(OrganizationMember.user_id == auth.user.id).order_by(OrganizationMember.created_at)
        )
        if member is None:
            raise HTTPException(status_code=409, detail="No organization. Complete onboarding first.")
        auth.session.active_organization_id = member.organization_id
        db.commit()
    org = db.get(Organization, member.organization_id)
    if org.is_suspended:
        raise HTTPException(status_code=403, detail="Organization is suspended")
    if org.require_2fa and auth.user.totp_enabled_at is None and auth.session.auth_method != "sso":
        # sessions from single sign-on rely on the identity provider's own second factor
        raise HTTPException(status_code=403, detail="Your organization requires two-factor authentication. Turn it on in Profile & security.")
    return OrgCtx(user=auth.user, session=auth.session, org=org, role=member.role)


def require(role: str):
    def dep(ctx: OrgCtx = Depends(org_ctx)) -> OrgCtx:
        if not ctx.at_least(role):
            raise HTTPException(status_code=403, detail=f"This action requires the {role} role or higher")
        return ctx

    return dep


def require_platform_admin(auth: Auth = Depends(current_auth)) -> Auth:
    if not auth.user.is_platform_admin:
        raise not_found()
    return auth


def get_server(db: Session, ctx: OrgCtx, server_id: uuid.UUID) -> Server:
    srv = db.scalar(select(Server).where(Server.id == server_id, Server.organization_id == ctx.org_id, Server.status != "deleted"))
    if srv is None:
        raise not_found("Server")
    return srv


# ---------------- agent auth ----------------
@dataclass
class AgentCtx:
    server: Server
    credential: AgentCredential


def parse_agent_token(value: str) -> tuple[uuid.UUID, str] | None:
    # format: cga_<credential uuid hex>_<secret>
    if not value.startswith("cga_"):
        return None
    try:
        cid, secret = value[4:].split("_", 1)
        return uuid.UUID(hex=cid), secret
    except ValueError:
        return None


def agent_ctx(request: Request, db: Session = Depends(get_db)) -> AgentCtx:
    authz = request.headers.get("authorization", "")
    parsed = parse_agent_token(authz[7:]) if authz.lower().startswith("bearer ") else None
    if parsed is None:
        raise HTTPException(status_code=401, detail="Invalid agent credential")
    cred = db.get(AgentCredential, parsed[0])
    if cred is None or cred.revoked_at is not None or not consteq(cred.secret_hash, token_hash(parsed[1])):
        raise HTTPException(status_code=401, detail="Invalid agent credential")
    server = db.get(Server, cred.server_id)
    if server is None or server.status in ("revoked", "deleted"):
        raise HTTPException(status_code=401, detail="Agent credential revoked")
    if server.status == "disabled":
        raise HTTPException(status_code=403, detail="Server monitoring is disabled")
    org = db.get(Organization, server.organization_id)
    if org.is_suspended:
        raise HTTPException(status_code=403, detail="Organization is suspended")
    now = utcnow()
    if cred.last_used_at is None or (now - cred.last_used_at).total_seconds() > 60:
        cred.last_used_at = now
    return AgentCtx(server=server, credential=cred)
