import hashlib
import hmac
import json
import time
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update

from cloudguard import alerting
from cloudguard.config import get_settings
from cloudguard.models import Alert, Server, Subscription
from tests.conftest import agent_headers, enroll, new_client, signup, snapshot


def test_cross_tenant_isolation_all_resources():
    a = signup("Org A")
    b = signup("Org B")
    sid, cred = enroll(a)
    snapshot(cred, [{"docker_id": "1" * 64, "name": "x", "state": "running", "log_driver": "json-file"}])
    cid = a.get(f"/api/v1/servers/{sid}/containers").json()["items"][0]["id"]
    rule = a.get("/api/v1/alert-rules").json()["items"][0]["id"]
    for path in (f"/servers/{sid}", f"/servers/{sid}/metrics", f"/servers/{sid}/containers", f"/containers/{cid}"):
        assert b.get("/api/v1" + path).status_code == 404, path
    assert b.get(f"/api/v1/servers/{uuid.uuid4()}").status_code == 404  # same response for guessed ids
    assert b.patch(f"/api/v1/servers/{sid}", json={"name": "pwn"}).status_code == 404
    assert b.post(f"/api/v1/servers/{sid}/revoke").status_code == 404
    assert b.delete(f"/api/v1/servers/{sid}").status_code == 404
    assert b.patch(f"/api/v1/alert-rules/{rule}", json={"enabled": False}).status_code == 404
    assert b.delete(f"/api/v1/alert-rules/{rule}").status_code == 404
    assert sid not in str(b.get("/api/v1/servers").json())
    members_b = b.get("/api/v1/organizations/current/members").json()["members"]
    assert all(m["email"] != a.email for m in members_b)
    # switching to an org you don't belong to fails
    assert b.post(f"/api/v1/organizations/{a.org_id}/switch").status_code == 404
    assert b.get("/api/v1/billing/subscription").json()["plan"]["code"] == "trial"
    a_members = a.get("/api/v1/organizations/current/members").json()["members"]
    assert b.delete(f"/api/v1/organizations/current/members/{a_members[0]['id']}").status_code == 404
    # alert from org A invisible to org B
    alert_rule = a.post("/api/v1/alert-rules", json={"name": "cpu", "metric": "cpu_percent", "threshold": 1, "duration_seconds": 0}).json()
    assert b.get("/api/v1/alerts").json()["items"] == []
    _ = alert_rule


def test_viewer_is_read_only():
    owner = signup()
    inv = owner.post("/api/v1/organizations/current/invitations", json={"email": f"v{uuid.uuid4().hex[:6]}@example.com", "role": "viewer"}).json()
    v = new_client()
    r = v.post("/api/v1/auth/register", json={"email": inv["email"], "password": "correct horse battery", "invitation_token": inv["invite_link"].rsplit("/", 1)[1]})
    v.csrf = r.json()["csrf_token"]
    sid, _ = enroll(owner)
    assert v.get(f"/api/v1/servers/{sid}").status_code == 200
    assert v.patch(f"/api/v1/servers/{sid}", json={"name": "x"}).status_code == 403
    assert v.post("/api/v1/servers/enrollment-tokens", json={}).status_code == 403
    assert v.post("/api/v1/alert-rules", json={"name": "r", "metric": "server_offline"}).status_code == 403
    assert v.post("/api/v1/billing/checkout", json={"plan_code": "starter"}).status_code == 403


def _metric(ts, cpu):
    return {"ts": ts.isoformat(), "cpu_percent": cpu, "mem_percent": 10, "disks": [{"mount": "/", "total": 1, "used": 0, "percent": 5}]}


def test_alert_trigger_dedupe_ack_resolve(db):
    owner = signup()
    sid, cred = enroll(owner)
    db.execute(update(Server).where(Server.id == sid).values(collect_interval=30))
    db.commit()
    rule = owner.post("/api/v1/alert-rules", json={"name": "Hot CPU", "metric": "cpu_percent", "threshold": 80, "duration_seconds": 120, "severity": "critical"}).json()
    a = new_client()
    now = datetime.now(UTC)
    a.post("/api/v1/agent/heartbeat", headers=agent_headers(cred), json={"hostname": "h", "agent_version": "0.1"})
    # only one high sample: not enough duration -> no alert
    a.post("/api/v1/agent/metrics", headers=agent_headers(cred), json={"samples": [_metric(now, 95)]})
    alerting.evaluate(db)
    assert owner.get("/api/v1/alerts").json()["open_count"] == 0
    a.post("/api/v1/agent/metrics", headers=agent_headers(cred), json={"samples": [_metric(now - timedelta(seconds=s), 95) for s in (30, 60, 90, 110)]})
    alerting.evaluate(db)
    alerting.evaluate(db)  # dedupe
    items = [i for i in owner.get("/api/v1/alerts").json()["items"] if i["rule_id"] == rule["id"]]
    assert len(items) == 1 and items[0]["state"] == "triggered" and items[0]["severity"] == "critical"
    aid = items[0]["id"]
    assert owner.get("/api/v1/notifications").json()["unread"] >= 1
    assert owner.post(f"/api/v1/alerts/{aid}/acknowledge").json()["state"] == "acknowledged"
    assert owner.post(f"/api/v1/alerts/{aid}/acknowledge").status_code == 409
    assert owner.post(f"/api/v1/alerts/{aid}/resolve").json()["state"] == "resolved"
    events = [e["event"] for e in owner.get(f"/api/v1/alerts/{aid}").json()["events"]]
    assert events == ["triggered", "acknowledged", "resolved"]
    assert {"alert.acknowledged", "alert.resolved"} <= {i["action"] for i in owner.get("/api/v1/audit-logs").json()["items"]}


def test_alert_auto_resolves_and_offline(db):
    owner = signup()
    sid, cred = enroll(owner)
    a = new_client()
    now = datetime.now(UTC)
    a.post("/api/v1/agent/heartbeat", headers=agent_headers(cred), json={"hostname": "h", "agent_version": "0.1"})
    owner.post("/api/v1/alert-rules", json={"name": "cpu", "metric": "cpu_percent", "threshold": 50, "duration_seconds": 0})
    a.post("/api/v1/agent/metrics", headers=agent_headers(cred), json={"samples": [_metric(now - timedelta(seconds=s), 90) for s in (0, 30)]})
    alerting.evaluate(db)
    assert any(i["metric"] == "cpu_percent" for i in owner.get("/api/v1/alerts").json()["items"])
    db.execute(Alert.__table__.delete().where(Alert.metric == "never"))
    from cloudguard.models import ServerMetric

    db.execute(ServerMetric.__table__.delete().where(ServerMetric.server_id == sid))
    db.commit()
    a.post("/api/v1/agent/metrics", headers=agent_headers(cred), json={"samples": [_metric(now - timedelta(seconds=s), 10) for s in (1, 31)]})
    alerting.evaluate(db)
    assert not any(i["metric"] == "cpu_percent" for i in owner.get("/api/v1/alerts").json()["items"])
    # offline: last seen long ago
    db.execute(update(Server).where(Server.id == sid).values(last_seen_at=datetime.now(UTC) - timedelta(hours=1)))
    db.commit()
    alerting.evaluate(db)
    offline = [i for i in owner.get("/api/v1/alerts").json()["items"] if i["metric"] == "server_offline"]
    assert len(offline) == 1 and owner.get(f"/api/v1/servers/{sid}").json()["connection"] == "offline"


def test_container_crash_alert(db):
    owner = signup()
    sid, cred = enroll(owner)
    new_client().post("/api/v1/agent/heartbeat", headers=agent_headers(cred), json={"hostname": "h", "agent_version": "0.1"})
    snapshot(cred, [{"docker_id": "9" * 64, "name": "worker", "state": "restarting", "restart_count": 5, "log_driver": "json-file"}])
    alerting.evaluate(db)
    assert any("worker" in i["title"] for i in owner.get("/api/v1/alerts").json()["items"])
    # container removed from the host -> its alert auto-resolves
    snapshot(cred, [])
    alerting.evaluate(db)
    items = owner.get("/api/v1/alerts").json()["items"]
    assert all(i["state"] == "resolved" for i in items if "worker" in i["title"])


def test_trial_expiry_blocks_ingest_and_enrollment(db):
    owner = signup()
    sid, cred = enroll(owner)
    db.execute(update(Subscription).where(Subscription.organization_id == owner.org_id).values(trial_ends_at=datetime.now(UTC) - timedelta(minutes=1)))
    db.commit()
    sub = owner.get("/api/v1/billing/subscription").json()
    assert sub["status"] == "expired" and sub["usable"] is False
    assert owner.post("/api/v1/servers/enrollment-tokens", json={}).status_code == 402
    r = new_client().post("/api/v1/agent/metrics", headers=agent_headers(cred), json={"samples": [_metric(datetime.now(UTC), 1)]})
    assert r.status_code == 402


def test_checkout_manual_provider_does_not_fake_success():
    owner = signup()
    r = owner.post("/api/v1/billing/checkout", json={"plan_code": "starter"})
    assert r.status_code == 400
    assert owner.get("/api/v1/billing/subscription").json()["status"] == "trialing"


def _signed(payload: dict, secret: str, t: int | None = None):
    body = json.dumps(payload).encode()
    t = t or int(time.time())
    sig = hmac.new(secret.encode(), f"{t}.".encode() + body, hashlib.sha256).hexdigest()
    return body, {"stripe-signature": f"t={t},v1={sig}", "content-type": "application/json"}


def test_stripe_webhook_signature_and_idempotency(monkeypatch, db):
    s = get_settings()
    monkeypatch.setattr(s, "stripe_webhook_secret", "whsec_test")
    owner = signup()
    event = {"id": f"evt_{uuid.uuid4().hex}", "type": "customer.subscription.updated", "data": {"object": {
        "id": f"sub_{uuid.uuid4().hex[:10]}", "customer": "cus_1", "status": "active", "current_period_end": int(time.time()) + 86400 * 30,
        "metadata": {"organization_id": owner.org_id, "plan_code": "growth"}}}}
    c = new_client()
    body, h = _signed(event, "wrong")
    assert c.post("/api/v1/billing/webhooks/stripe", content=body, headers=h).status_code == 400
    body, h = _signed(event, "whsec_test", t=int(time.time()) - 3600)
    assert c.post("/api/v1/billing/webhooks/stripe", content=body, headers=h).status_code == 400  # replay window
    body, h = _signed(event, "whsec_test")
    assert c.post("/api/v1/billing/webhooks/stripe", content=body, headers=h).json()["status"] == "processed"
    assert c.post("/api/v1/billing/webhooks/stripe", content=body, headers=h).json()["status"] == "processed"  # idempotent
    sub = owner.get("/api/v1/billing/subscription").json()
    assert sub["status"] == "active" and sub["plan"]["code"] == "growth"
    from cloudguard.models import BillingEvent

    assert len(db.scalars(select(BillingEvent).where(BillingEvent.event_id == event["id"])).all()) == 1


def test_health_ready():
    c = new_client()
    assert c.get("/api/v1/health").json() == {"status": "ok"}
    assert c.get("/api/v1/ready").status_code == 200
    assert c.get("/api/v1/nope").status_code == 404


def test_dashboard_empty_state():
    c = signup()
    d = c.get("/api/v1/dashboard").json()
    assert d["servers"]["total"] == 0 and d["containers"]["total"] == 0 and d["subscription"]["plan"] == "Trial"
