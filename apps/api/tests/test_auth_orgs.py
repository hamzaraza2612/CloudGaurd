import re

from cloudguard import emailer
from tests.conftest import new_client, signup


def test_register_login_me_logout():
    c = signup(email="alice@example.com")
    r = c.get("/api/v1/me")
    assert r.status_code == 200 and r.json()["user"]["email"] == "alice@example.com"
    assert r.json()["active_organization"]["role"] == "owner"
    assert c.post("/api/v1/auth/logout").status_code == 200
    assert c.get("/api/v1/me").status_code == 401

    c2 = new_client()
    assert c2.post("/api/v1/auth/login", json={"email": "alice@example.com", "password": "wrong password!"}).status_code == 401
    r = c2.post("/api/v1/auth/login", json={"email": "ALICE@example.com", "password": "correct horse battery"})
    assert r.status_code == 200
    assert "cg_session" in c2.cookies


def test_session_cookie_is_httponly():
    c = new_client()
    r = c.post("/api/v1/auth/register", json={"email": "cookie@example.com", "password": "correct horse battery", "organization_name": "XY"})
    cookies = r.headers.get_list("set-cookie")
    sess = [h for h in cookies if h.startswith("cg_session=")][0]
    assert "HttpOnly" in sess and "SameSite=lax" in sess


def test_password_is_hashed(db):
    from sqlalchemy import select

    from cloudguard.models import User

    signup(email="hash@example.com")
    u = db.scalar(select(User).where(User.email == "hash@example.com"))
    assert u.password_hash.startswith("$argon2id$")


def test_duplicate_and_weak_password():
    signup(email="dup@example.com")
    c = new_client()
    assert c.post("/api/v1/auth/register", json={"email": "dup@example.com", "password": "correct horse battery"}).status_code == 400
    assert c.post("/api/v1/auth/register", json={"email": "weak@example.com", "password": "short"}).status_code == 422


def test_csrf_required_for_unsafe_methods():
    c = signup()
    csrf, c.csrf = c.csrf, ""
    assert c.patch("/api/v1/organizations/current", json={"name": "New"}).status_code == 403
    c.csrf = csrf
    assert c.patch("/api/v1/organizations/current", json={"name": "New"}).status_code == 200


def test_login_rate_limited():
    signup(email="rl@example.com")
    c = new_client()
    codes = [c.post("/api/v1/auth/login", json={"email": "rl@example.com", "password": "bad password!!"}).status_code for _ in range(12)]
    assert 429 in codes


def test_password_reset_single_use():
    signup(email="reset@example.com")
    c = new_client()
    assert c.post("/api/v1/auth/forgot-password", json={"email": "reset@example.com"}).status_code == 200
    assert c.post("/api/v1/auth/forgot-password", json={"email": "nobody@example.com"}).status_code == 200
    body = [m for m in emailer.OUTBOX if m["To"] == "reset@example.com" and "Reset" in m["Subject"]][-1].get_content()
    token = re.search(r"token=([\w\-]+)", body).group(1)
    assert c.post("/api/v1/auth/reset-password", json={"token": token, "password": "a brand new password"}).status_code == 200
    assert c.post("/api/v1/auth/reset-password", json={"token": token, "password": "another new password"}).status_code == 400
    assert c.post("/api/v1/auth/login", json={"email": "reset@example.com", "password": "a brand new password"}).status_code == 200


def test_email_verification():
    c = signup(email="verify@example.com")
    body = [m for m in emailer.OUTBOX if m["To"] == "verify@example.com"][-1].get_content()
    token = re.search(r"token=([\w\-]+)", body).group(1)
    assert c.post("/api/v1/auth/verify-email", json={"token": token}).status_code == 200
    assert c.get("/api/v1/me").json()["user"]["email_verified"] is True


def test_invitation_flow_and_roles():
    owner = signup()
    r = owner.post("/api/v1/organizations/current/invitations", json={"email": "op@example.com", "role": "operator"})
    assert r.status_code == 201
    token = r.json()["invite_link"].rsplit("/", 1)[1]
    info = new_client().get(f"/api/v1/invitations/{token}").json()
    assert info["role"] == "operator" and info["has_account"] is False
    op = new_client()
    r = op.post("/api/v1/auth/register", json={"email": "op@example.com", "password": "correct horse battery", "invitation_token": token})
    assert r.status_code == 201
    op.csrf = r.json()["csrf_token"]
    assert r.json()["active_organization"]["role"] == "operator"
    # operator cannot manage members or org
    assert op.patch("/api/v1/organizations/current", json={"name": "Hacked"}).status_code == 403
    assert op.post("/api/v1/organizations/current/invitations", json={"email": "x@example.com", "role": "viewer"}).status_code == 403
    # invitation token is single-use
    assert new_client().get(f"/api/v1/invitations/{token}").status_code == 404
    members = owner.get("/api/v1/organizations/current/members").json()["members"]
    opm = [m for m in members if m["email"] == "op@example.com"][0]
    owner_m = [m for m in members if m["role"] == "owner"][0]
    assert owner.patch(f"/api/v1/organizations/current/members/{opm['id']}", json={"role": "viewer"}).json()["role"] == "viewer"
    assert owner.patch(f"/api/v1/organizations/current/members/{opm['id']}", json={"role": "owner"}).status_code == 403
    assert op.delete(f"/api/v1/organizations/current/members/{owner_m['id']}").status_code == 403
    assert owner.delete(f"/api/v1/organizations/current/members/{opm['id']}").status_code == 200


def test_ownership_transfer():
    owner = signup()
    r = owner.post("/api/v1/organizations/current/invitations", json={"email": "adm@example.com", "role": "admin"})
    token = r.json()["invite_link"].rsplit("/", 1)[1]
    adm = new_client()
    r = adm.post("/api/v1/auth/register", json={"email": "adm@example.com", "password": "correct horse battery", "invitation_token": token})
    adm.csrf = r.json()["csrf_token"]
    m = [m for m in owner.get("/api/v1/organizations/current/members").json()["members"] if m["email"] == "adm@example.com"][0]
    assert adm.post(f"/api/v1/organizations/current/transfer-ownership/{m['id']}").status_code == 403
    assert owner.post(f"/api/v1/organizations/current/transfer-ownership/{m['id']}").status_code == 200
    assert adm.get("/api/v1/organizations/current").json()["role"] == "owner"


def test_audit_log_records_actions():
    c = signup()
    c.patch("/api/v1/organizations/current", json={"name": "Renamed Co"})
    actions = [i["action"] for i in c.get("/api/v1/audit-logs").json()["items"]]
    assert "organization.updated" in actions and "organization.created" in actions


def test_user_without_org_gets_409():
    c = new_client()
    r = c.post("/api/v1/auth/register", json={"email": "noorg@example.com", "password": "correct horse battery"})
    c.csrf = r.json()["csrf_token"]
    assert c.get("/api/v1/servers").status_code == 409
    assert c.post("/api/v1/organizations", json={"name": "Later Org"}).status_code == 201
    assert c.get("/api/v1/servers").status_code == 200
