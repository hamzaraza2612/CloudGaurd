"""Two-factor authentication, required 2FA and OpenID Connect single sign-on."""
import uuid
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from cloudguard import mfa, sso
from tests.conftest import new_client, signup

PW = "correct horse battery"


def _enable_2fa(c):
    r = c.post("/api/v1/me/mfa/setup")
    assert r.status_code == 200, r.text
    secret = r.json()["secret"]
    assert r.json()["otpauth_url"].startswith("otpauth://totp/CloudGuard:")
    assert c.post("/api/v1/me/mfa/enable", json={"password": PW, "code": "000000"}).status_code == 400
    assert c.post("/api/v1/me/mfa/enable", json={"password": "wrong password!", "code": mfa.totp_now(secret)}).status_code == 400
    r = c.post("/api/v1/me/mfa/enable", json={"password": PW, "code": mfa.totp_now(secret)})
    assert r.status_code == 200, r.text
    codes = r.json()["recovery_codes"]
    assert len(codes) == 10
    return secret, codes


def test_totp_matches_rfc6238_vector():
    # RFC 6238 test secret "12345678901234567890", T=59 s -> 94287082 (8 digits); 6-digit tail is 287082
    import base64
    secret = base64.b32encode(b"12345678901234567890").decode()
    assert mfa.totp_now(secret, at=59) == "287082"
    assert mfa.verify_totp(secret, "287082", None, at=59) == 1
    assert mfa.verify_totp(secret, "287082", 1, at=59) is None  # replay of the same step


def test_login_needs_second_factor_and_recovery_codes_work():
    c = signup()
    secret, codes = _enable_2fa(c)
    assert c.get("/api/v1/me").json()["user"]["mfa_enabled"] is True
    b = new_client()
    r = b.post("/api/v1/auth/login", json={"email": c.email, "password": PW})
    assert r.status_code == 200 and r.json()["mfa_required"] is True
    assert "cg_session" not in r.cookies  # no session before the code
    ticket = r.json()["mfa_ticket"]
    assert b.post("/api/v1/auth/login/mfa", json={"mfa_ticket": ticket, "code": "123456"}).status_code == 401
    assert b.post("/api/v1/auth/login/mfa", json={"mfa_ticket": "forged", "code": mfa.totp_now(secret)}).status_code == 401
    # the code used to enable 2FA cannot be replayed; wait for the next step by trying the recovery path
    r = b.post("/api/v1/auth/login/mfa", json={"mfa_ticket": ticket, "code": codes[0].upper()})
    assert r.status_code == 200, r.text
    assert r.json()["auth_method"] == "mfa" and r.json()["user"]["recovery_codes_left"] == 9
    # a recovery code works once
    d = new_client()
    t2 = d.post("/api/v1/auth/login", json={"email": c.email, "password": PW}).json()["mfa_ticket"]
    assert d.post("/api/v1/auth/login/mfa", json={"mfa_ticket": t2, "code": codes[0]}).status_code == 401
    # turning it off needs the password and a valid code
    b.csrf = r.json()["csrf_token"]
    assert b.post("/api/v1/me/mfa/disable", json={"password": PW, "code": "999999"}).status_code == 400
    assert b.post("/api/v1/me/mfa/disable", json={"password": PW, "code": codes[1]}).status_code == 200
    r = new_client().post("/api/v1/auth/login", json={"email": c.email, "password": PW})
    assert "mfa_required" not in r.json()


def test_enabling_2fa_signs_out_other_sessions():
    c = signup()
    other = new_client()
    r = other.post("/api/v1/auth/login", json={"email": c.email, "password": PW})
    assert r.status_code == 200
    _enable_2fa(c)
    assert other.get("/api/v1/me").status_code == 401
    assert c.get("/api/v1/me").status_code == 200


def test_organization_can_require_2fa():
    owner = signup()
    # the admin turning it on must use 2FA first
    assert owner.put("/api/v1/organizations/current/security", json={"require_2fa": True}).status_code == 422
    _enable_2fa(owner)
    r = owner.put("/api/v1/organizations/current/security", json={"require_2fa": True})
    assert r.status_code == 200 and r.json()["require_2fa"] is True
    email = f"m{uuid.uuid4().hex[:6]}@example.com"
    inv = owner.post("/api/v1/organizations/current/invitations", json={"email": email, "role": "operator"}).json()
    m = new_client()
    token = inv["invite_link"].split("token=")[1] if "token=" in inv["invite_link"] else inv["invite_link"].rstrip("/").rsplit("/", 1)[1]
    r = m.post("/api/v1/auth/register", json={"email": email, "password": PW, "invitation_token": token})
    assert r.status_code == 201, r.text
    assert r.json()["mfa_setup_required"] is True
    m.csrf = r.json()["csrf_token"]
    r = m.get("/api/v1/servers")
    assert r.status_code == 403 and "two-factor" in r.json()["detail"]
    _enable_2fa(m)
    assert m.get("/api/v1/servers").status_code == 200
    members = owner.get("/api/v1/organizations/current/members").json()["members"]
    assert all(x["mfa_enabled"] for x in members)


class FakeIdp:
    """Stands in for an OpenID provider: discovery, token and userinfo."""

    def __init__(self, email, verified=True):
        self.email, self.verified, self.codes = email, verified, {}
        self.base = "https://idp.example.test"

    def get(self, url, **kw):
        if url.endswith("/.well-known/openid-configuration"):
            return httpx.Response(200, json={"authorization_endpoint": self.base + "/authorize", "token_endpoint": self.base + "/token",
                                             "userinfo_endpoint": self.base + "/userinfo"})
        if url.endswith("/userinfo"):
            assert kw["headers"]["authorization"] == "Bearer at-123"
            return httpx.Response(200, json={"email": self.email, "email_verified": self.verified, "name": "Sso User"})
        return httpx.Response(404)

    def post(self, url, data=None, **kw):
        assert url.endswith("/token") and data["code"] == "good-code" and data["client_secret"] == "s3cret" and data["code_verifier"]
        return httpx.Response(200, json={"access_token": "at-123", "token_type": "Bearer"})


@pytest.fixture
def idp(monkeypatch):
    fake = FakeIdp("placeholder@corp.example")
    monkeypatch.setattr(sso.httpx, "get", fake.get)
    monkeypatch.setattr(sso.httpx, "post", fake.post)
    monkeypatch.setattr(sso.netsafe, "check_url", lambda u: None)
    return fake


def _setup_sso(owner, domain, **extra):
    r = owner.put("/api/v1/organizations/current/security", json={"sso": {"issuer": "https://idp.example.test", "client_id": "cg", "client_secret": "s3cret",
                                                                            "allowed_domains": domain, "default_role": "operator", "auto_provision": True, **extra}})
    assert r.status_code == 200, r.text
    r = owner.put("/api/v1/organizations/current/security", json={"sso_enabled": True})
    assert r.status_code == 200, r.text
    assert r.json()["sso"]["has_secret"] and "client_secret" not in r.json()["sso"]


def _sso_login(c, email, code="good-code"):
    r = c.get("/api/v1/auth/sso/start", params={"email": email}, follow_redirects=False)
    assert r.status_code == 303, r.text
    loc = urlparse(r.headers["location"])
    q = parse_qs(loc.query)
    assert loc.netloc == "idp.example.test" and q["code_challenge_method"] == ["S256"] and q["client_id"] == ["cg"]
    return c.get("/api/v1/auth/sso/callback", params={"code": code, "state": q["state"][0]}, follow_redirects=False)


def test_sso_login_provisions_member_and_enforcement(idp):
    domain = f"d{uuid.uuid4().hex[:6]}.example"
    owner = signup(email=f"boss@{domain}")
    _setup_sso(owner, domain)
    assert new_client().get("/api/v1/setup").json()["sso"] in ("email", "button")
    idp.email = f"new.person@{domain}"
    c = new_client()
    r = _sso_login(c, idp.email)
    assert r.status_code == 303 and r.headers["location"] == "/dashboard", r.headers.get("location")
    me = c.get("/api/v1/me").json()
    assert me["user"]["email"] == idp.email and me["active_organization"]["role"] == "operator" and me["auth_method"] == "sso"
    # a wrong state is refused
    r = c.get("/api/v1/auth/sso/callback", params={"code": "good-code", "state": "nope"}, follow_redirects=False)
    assert "sso_error" in r.headers["location"]
    # another domain is refused by the allow-list
    idp.email = "intruder@evil.example"
    r = _sso_login(new_client(), f"x@{domain}")
    assert "sso_error" in r.headers["location"] and "domain" in r.headers["location"]
    # unverified email is refused
    idp.email, idp.verified = f"u2@{domain}", False
    assert "sso_error" in _sso_login(new_client(), idp.email).headers["location"]
    # enforce: password sign-in closes for everyone but owners
    assert owner.put("/api/v1/organizations/current/security", json={"sso_enforced": True}).json()["sso_enforced"] is True
    owner.post("/api/v1/organizations/current/invitations", json={"email": f"pw@{domain}", "role": "viewer"})
    r = new_client().post("/api/v1/auth/login", json={"email": owner.email, "password": PW})
    assert r.status_code == 200  # owner keeps break-glass access


def test_sso_without_auto_provision_needs_invitation(idp):
    domain = f"d{uuid.uuid4().hex[:6]}.example"
    owner = signup(email=f"boss@{domain}")
    _setup_sso(owner, domain, auto_provision=False)
    idp.email = f"stranger@{domain}"
    r = _sso_login(new_client(), idp.email)
    assert "sso_error" in r.headers["location"] and "invite" in r.headers["location"]
