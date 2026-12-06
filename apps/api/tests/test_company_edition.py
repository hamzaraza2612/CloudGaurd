"""Company edition: one organization, no plans or billing, invite-only after the first account."""
import uuid

import pytest
from sqlalchemy import update

from cloudguard.config import get_settings
from cloudguard.models import Plan
from cloudguard.routers import auth as auth_router
from tests.conftest import enroll, new_client, signup


@pytest.fixture
def company(monkeypatch):
    monkeypatch.setattr(get_settings(), "edition", "company")
    yield


def test_first_account_sets_up_the_install(company, monkeypatch):
    c = new_client()
    monkeypatch.setattr(auth_router, "_user_count", lambda db: 0)
    assert c.get("/api/v1/setup").json() == {"edition": "company", "needs_setup": True}
    r = c.post("/api/v1/auth/register", json={"email": f"o{uuid.uuid4().hex[:6]}@corp.example", "password": "correct horse battery", "name": "Owner"})
    assert r.status_code == 422  # company name needed on the first run
    r = c.post("/api/v1/auth/register", json={"email": f"o{uuid.uuid4().hex[:6]}@corp.example", "password": "correct horse battery",
                                              "name": "Owner", "organization_name": "Corp"})
    assert r.status_code == 201, r.text
    me = r.json()
    assert me["edition"] == "company" and me["user"]["is_platform_admin"] and me["user"]["email_verified"]
    assert me["active_organization"]["role"] == "owner"


def test_signup_closed_without_invitation_and_invites_work(company):
    owner = new_client()
    get_settings().edition = "saas"
    owner = signup(c=owner)  # an existing install
    get_settings().edition = "company"
    assert owner.get("/api/v1/setup").json() == {"edition": "company", "needs_setup": False}
    r = new_client().post("/api/v1/auth/register", json={"email": "x@corp.example", "password": "correct horse battery", "organization_name": "Other"})
    assert r.status_code == 403 and "invitation" in r.json()["detail"]
    assert owner.post("/api/v1/organizations", json={"name": "Second"}).status_code == 403
    email = f"m{uuid.uuid4().hex[:6]}@corp.example"
    inv = owner.post("/api/v1/organizations/current/invitations", json={"email": email, "role": "operator"}).json()
    r = new_client().post("/api/v1/auth/register", json={"email": email, "password": "correct horse battery", "invitation_token": inv["invite_link"].rsplit("/", 1)[1]})
    assert r.status_code == 201 and r.json()["active_organization"]["role"] == "operator"


def test_no_billing_and_no_plan_limits(company, db):
    get_settings().edition = "saas"
    c = signup()
    get_settings().edition = "company"
    assert c.get("/api/v1/billing/subscription").status_code == 404
    db.execute(update(Plan).where(Plan.code == "trial").values(max_servers=1))
    db.commit()
    try:
        enroll(c, "a")
        enroll(c, "b")  # beyond the plan: allowed in a company install
        assert c.post("/api/v1/servers/enrollment-tokens", json={}).status_code == 201
    finally:
        db.execute(update(Plan).where(Plan.code == "trial").values(max_servers=5))
        db.commit()
