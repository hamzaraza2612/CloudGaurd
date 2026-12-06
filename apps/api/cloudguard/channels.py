"""Alert delivery to email, SMS (Twilio), Slack, Telegram, WhatsApp (Meta Cloud API) and signed webhooks."""

import hashlib
import hmac
import json
import logging
import uuid

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import emailer, netsafe
from .config import get_settings
from .crypto import decrypt_json
from .db import utcnow
from .models import Alert, AlertEvent, NotificationChannel, Organization, Server

log = logging.getLogger("cloudguard.channels")
SEV_RANK = {"info": 0, "warning": 1, "critical": 2}
KINDS = ("email", "sms", "slack", "telegram", "webhook", "whatsapp")
SECRET_FIELDS = {"slack": ("url",), "telegram": ("bot_token",), "webhook": ("url", "secret"), "whatsapp": ("access_token",), "sms": ("auth_token",)}
TIMEOUT = httpx.Timeout(8.0, connect=5.0)


class DeliveryError(Exception):
    pass


def public_config(kind: str, cfg: dict) -> dict:
    """Config with secrets masked, for display."""
    out = {}
    for k, v in cfg.items():
        if k in SECRET_FIELDS.get(kind, ()):
            v = str(v)
            out[k] = (v[:12] + "…" + v[-4:]) if len(v) > 20 else "••••"
        else:
            out[k] = v
    return out


def _text(event: str, a: dict) -> str:
    head = "RESOLVED" if event == "resolved" else a["severity"].upper()
    lines = [f"[CloudGuard {head}] {a['title']}"]
    if a.get("server"):
        lines.append(f"Server: {a['server']}")
    lines.append(f"Organization: {a['organization']}")
    lines.append(("Resolved at " if event == "resolved" else "Triggered at ") + a["at"])
    lines.append(a["url"])
    return "\n".join(lines)


def _post(url: str, *, check: bool = True, **kw) -> httpx.Response:
    if check:
        netsafe.check_url(url)
    try:
        r = httpx.post(url, timeout=TIMEOUT, follow_redirects=False, **kw)
    except httpx.HTTPError as exc:
        raise DeliveryError(f"{type(exc).__name__}: {exc}"[:300]) from exc
    if r.status_code >= 300:
        raise DeliveryError(f"HTTP {r.status_code}: {r.text[:200]}")
    return r


def split_list(v) -> list[str]:
    return [t.strip() for t in str(v or "").replace(";", ",").split(",") if t.strip()]


def send_email(to: list[str], subject: str, body: str) -> None:
    if not emailer.email_configured():
        raise DeliveryError("email is not configured on this server (set CG_SMTP_HOST and related settings)")
    failed = [addr for addr in to if not emailer.send(addr, subject, body)]
    if failed:
        raise DeliveryError(f"SMTP refused or failed for {len(failed)} of {len(to)} recipients")


def send_sms(cfg: dict, to: str, text: str) -> None:
    """Twilio Programmable Messaging. Other SMS gateways can be reached with a signed webhook channel."""
    sid = cfg["account_sid"]
    try:
        r = httpx.post(f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json", timeout=TIMEOUT, auth=(sid, cfg["auth_token"]),
                       data={"From": cfg["from_number"], "To": to, "Body": text[:600]})
    except httpx.HTTPError as exc:
        raise DeliveryError(f"{type(exc).__name__}: {exc}"[:300]) from exc
    if r.status_code >= 300:
        try:
            msg = r.json().get("message", "")
        except ValueError:
            msg = r.text[:200]
        raise DeliveryError(f"SMS provider answered HTTP {r.status_code}: {msg}"[:300])


def send(kind: str, cfg: dict, event: str, payload: dict) -> None:
    text = _text(event, payload)
    if kind == "email":
        send_email(split_list(cfg["to"]), text.split("\n", 1)[0], text + "\n\nYou receive this because this address is on a CloudGuard alert channel.")
    elif kind == "sms":
        for to in split_list(cfg["to"]):
            send_sms(cfg, to, text)
    elif kind == "slack":
        # Slack, Mattermost and Google Chat incoming webhooks accept {"text": ...}
        _post(cfg["url"], json={"text": text})
    elif kind == "telegram":
        _post(f"https://api.telegram.org/bot{cfg['bot_token']}/sendMessage", check=False, json={"chat_id": cfg["chat_id"], "text": text, "disable_web_page_preview": True})
    elif kind == "whatsapp":
        ver = cfg.get("api_version") or "v21.0"
        url = f"https://graph.facebook.com/{ver}/{cfg['phone_number_id']}/messages"
        headers = {"Authorization": f"Bearer {cfg['access_token']}"}
        for to in [t.strip() for t in str(cfg["to"]).split(",") if t.strip()]:
            if cfg.get("template"):
                # Business-initiated messages outside the 24h window must use an approved template with one {{1}} body variable.
                body = {"messaging_product": "whatsapp", "to": to, "type": "template", "template": {
                    "name": cfg["template"], "language": {"code": cfg.get("language") or "en_US"},
                    "components": [{"type": "body", "parameters": [{"type": "text", "text": text.replace("\n", " · ")[:1000]}]}]}}
            else:
                body = {"messaging_product": "whatsapp", "to": to, "type": "text", "text": {"body": text, "preview_url": False}}
            _post(url, check=False, json=body, headers=headers)
    elif kind == "webhook":
        body = json.dumps({"event": event, "alert": payload}, default=str, separators=(",", ":")).encode()
        sig = hmac.new(str(cfg.get("secret", "")).encode(), body, hashlib.sha256).hexdigest()
        _post(cfg["url"], content=body, headers={"content-type": "application/json", "x-cloudguard-event": event, "x-cloudguard-signature": f"sha256={sig}"})
    else:
        raise DeliveryError(f"unknown channel type {kind}")


def alert_payload(db: Session, a: Alert) -> dict:
    org = db.get(Organization, a.organization_id)
    srv = db.get(Server, a.server_id) if a.server_id else None
    at = a.resolved_at if a.state == "resolved" and a.resolved_at else a.triggered_at
    return {
        "id": str(a.id), "title": a.title, "severity": a.severity, "state": a.state, "metric": a.metric, "value": a.value,
        "threshold": a.threshold, "server": srv.name if srv else None, "service": a.service, "organization": org.name if org else "",
        "at": f"{at:%Y-%m-%d %H:%M UTC}", "url": f"{get_settings().public_url.rstrip('/')}/alerts/{a.id}",
    }


def queue(db: Session, alert: Alert, event: str) -> None:
    db.info.setdefault("cg_deliveries", []).append((alert.id, event))


def flush(db: Session) -> int:
    """Deliver queued alert events. Call after the alert rows are committed."""
    items = db.info.pop("cg_deliveries", [])
    sent = 0
    for alert_id, event in items:
        a = db.get(Alert, alert_id)
        if a is None:
            continue
        payload = alert_payload(db, a)
        chans = db.scalars(select(NotificationChannel).where(NotificationChannel.organization_id == a.organization_id, NotificationChannel.enabled.is_(True))).all()
        for ch in chans:
            if SEV_RANK.get(a.severity, 0) < SEV_RANK.get(ch.min_severity, 1) or (event == "resolved" and not ch.notify_resolved):
                continue
            try:
                send(ch.kind, decrypt_json(ch.config_encrypted), event, payload)
                ch.last_sent_at, ch.last_error = utcnow(), None
                db.add(AlertEvent(organization_id=a.organization_id, alert_id=a.id, event="notified", data={"channel": ch.name, "kind": ch.kind, "for": event}))
                sent += 1
            except (DeliveryError, netsafe.UnsafeTarget, ValueError, KeyError) as exc:
                ch.last_error, ch.last_error_at = str(exc)[:500], utcnow()
                db.add(AlertEvent(organization_id=a.organization_id, alert_id=a.id, event="notify_failed", data={"channel": ch.name, "error": str(exc)[:300]}))
                log.warning("channel delivery failed", extra={"channel": str(ch.id), "kind": ch.kind})
        db.commit()
    return sent


def test_payload(org_name: str) -> dict:
    return {"id": str(uuid.uuid4()), "title": "Test notification from CloudGuard", "severity": "info", "state": "triggered", "metric": "test",
            "value": None, "threshold": None, "server": None, "service": None, "organization": org_name, "at": f"{utcnow():%Y-%m-%d %H:%M UTC}",
            "url": get_settings().public_url.rstrip("/") + "/alerts"}
