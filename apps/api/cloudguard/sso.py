"""OpenID Connect single sign-on (Google Workspace, Microsoft Entra ID, Okta, Keycloak, Authentik, Auth0...).

Authorization-code flow with PKCE. The user's identity comes from the provider's userinfo endpoint, called
server-to-server over TLS with the access token the provider just issued, so no JWT signature handling is needed.
"""

import base64
import hashlib
import json
import secrets

import httpx
from cryptography.fernet import InvalidToken

from . import netsafe
from .crypto import _fernet, decrypt_json

TIMEOUT = httpx.Timeout(10.0, connect=5.0)
STATE_TTL = 600
ROLES = ("viewer", "operator", "admin")


class SsoError(Exception):
    pass


def config(org) -> dict | None:
    if not org.sso_config_encrypted:
        return None
    try:
        return decrypt_json(org.sso_config_encrypted)
    except ValueError:
        return None


def _get(url: str, **kw) -> dict:
    netsafe.check_url(url)
    try:
        r = httpx.get(url, timeout=TIMEOUT, follow_redirects=False, **kw)
    except httpx.HTTPError as exc:
        raise SsoError(f"could not reach the identity provider ({type(exc).__name__})") from exc
    if r.status_code != 200:
        raise SsoError(f"identity provider answered HTTP {r.status_code}")
    try:
        return r.json()
    except ValueError as exc:
        raise SsoError("identity provider sent an invalid response") from exc


def discover(issuer: str) -> dict:
    doc = _get(issuer.rstrip("/") + "/.well-known/openid-configuration")
    for k in ("authorization_endpoint", "token_endpoint", "userinfo_endpoint"):
        if not str(doc.get(k, "")).startswith("https://") and not netsafe_private_ok(doc.get(k, "")):
            raise SsoError(f"discovery document has no usable {k}")
    return doc


def netsafe_private_ok(url: str) -> bool:
    # plain http is only acceptable where private targets are allowed (tests, lab installs)
    from .config import get_settings

    return bool(url) and str(url).startswith("http://") and get_settings().allow_private_targets


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def start(org_id: str, cfg: dict, redirect_uri: str, login_hint: str | None = None) -> tuple[str, str]:
    """Return (provider URL to redirect to, sealed state for the cookie)."""
    doc = discover(cfg["issuer"])
    verifier = _b64(secrets.token_bytes(32))
    state = _b64(secrets.token_bytes(16))
    params = {
        "response_type": "code", "client_id": cfg["client_id"], "redirect_uri": redirect_uri, "scope": "openid email profile",
        "state": state, "nonce": _b64(secrets.token_bytes(16)), "code_challenge": _b64(hashlib.sha256(verifier.encode()).digest()),
        "code_challenge_method": "S256",
    }
    if login_hint:
        params["login_hint"] = login_hint
    url = str(httpx.URL(doc["authorization_endpoint"], params=params))
    sealed = _fernet().encrypt(json.dumps({"org": org_id, "state": state, "verifier": verifier}).encode()).decode()
    return url, sealed


def unseal(sealed: str) -> dict | None:
    try:
        return json.loads(_fernet().decrypt(sealed.encode(), ttl=STATE_TTL))
    except (InvalidToken, ValueError):
        return None


def finish(cfg: dict, code: str, verifier: str, redirect_uri: str) -> dict:
    """Exchange the code and return {email, name} of a verified user."""
    doc = discover(cfg["issuer"])
    netsafe.check_url(doc["token_endpoint"])
    try:
        r = httpx.post(doc["token_endpoint"], timeout=TIMEOUT, follow_redirects=False, data={
            "grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri, "client_id": cfg["client_id"],
            "client_secret": cfg.get("client_secret", ""), "code_verifier": verifier,
        }, headers={"accept": "application/json"})
    except httpx.HTTPError as exc:
        raise SsoError(f"token exchange failed ({type(exc).__name__})") from exc
    if r.status_code != 200:
        raise SsoError(f"token exchange refused (HTTP {r.status_code})")
    token = (r.json() or {}).get("access_token")
    if not token:
        raise SsoError("identity provider returned no access token")
    info = _get(doc["userinfo_endpoint"], headers={"authorization": f"Bearer {token}"})
    email = str(info.get("email") or info.get("preferred_username") or "").strip().lower()
    if "@" not in email:
        raise SsoError("identity provider did not share an email address (add the email scope)")
    if info.get("email_verified") is False:
        raise SsoError("your email address is not verified at the identity provider")
    domains = [d.strip().lower().lstrip("@") for d in str(cfg.get("allowed_domains") or "").split(",") if d.strip()]
    if domains and email.rsplit("@", 1)[1] not in domains:
        raise SsoError("this email domain is not allowed to sign in here")
    return {"email": email, "name": str(info.get("name") or info.get("given_name") or "")[:120]}
