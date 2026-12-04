"""Phase 1: uptime monitors, notification channels, status page, local services, container events."""

import hashlib
import hmac
import json
import threading
import time
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from sqlalchemy import select, update

from cloudguard import alerting, netsafe, uptime
from cloudguard.config import get_settings
from cloudguard.db import utcnow
from cloudguard.models import Monitor, NotificationChannel
from conftest import agent_headers, enroll, new_client, signup, snapshot


class Target:
    """Tiny local HTTP server: GET returns `status` and `body`; POST bodies are recorded."""

    def __init__(self):
        self.status, self.body, self.posts = 200, b"hello healthy world", []
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                self.send_response(outer.status)
                self.end_headers()
                self.wfile.write(outer.body)

            def do_POST(self):
                n = int(self.headers.get("content-length", 0))
                outer.posts.append((self.path, dict(self.headers), self.rfile.read(n)))
                self.send_response(200)
                self.end_headers()

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()


@pytest.fixture
def target():
    t = Target()
    yield t
    t.srv.shutdown()


def _monitor(c, target, **kw):
    r = c.post("/api/v1/monitors", json={"name": "Shop", "target": target.url + "/health", "keyword": "healthy", "failure_threshold": 2, **kw})
    assert r.status_code == 201, r.text
    return r.json()


def test_http_monitor_up_down_alert_and_recovery(db, target):
    c = signup()
    m = _monitor(c, target)
    r = c.post(f"/api/v1/monitors/{m['id']}/check").json()
    assert r["ok"] and r["status_code"] == 200 and r["monitor"]["state"] == "up" and r["response_ms"] is not None

    target.body = b"maintenance page"  # keyword missing -> failure
    r = c.post(f"/api/v1/monitors/{m['id']}/check").json()
    assert not r["ok"] and "keyword" in r["error"] and r["monitor"]["state"] == "up"  # 1 failure < threshold 2
    target.status = 503
    r = c.post(f"/api/v1/monitors/{m['id']}/check").json()
    assert r["monitor"]["state"] == "down" and "503" in r["error"]

    alerting.evaluate(db)
    alerts = c.get("/api/v1/alerts").json()["items"]
    down = [a for a in alerts if a["metric"] == "monitor_down"]
    assert len(down) == 1 and down[0]["monitor_id"] == m["id"] and down[0]["severity"] == "critical"

    target.status, target.body = 200, b"healthy"
    c.post(f"/api/v1/monitors/{m['id']}/check")
    alerting.evaluate(db)
    assert not [a for a in c.get("/api/v1/alerts").json()["items"] if a["metric"] == "monitor_down"]
    hist = c.get(f"/api/v1/monitors/{m['id']}/checks?hours=1").json()
    assert sum(p["checks"] for p in hist["points"]) == 4 and len(hist["recent_failures"]) == 2
    assert c.get(f"/api/v1/monitors/{m['id']}").json()["uptime_24h"] == 50.0


def test_scheduler_runs_due_monitors(db, target):
    c = signup()
    m = _monitor(c, target)
    r = uptime.run_due(db)
    assert r["checked"] >= 1
    mon = db.get(Monitor, __import__("uuid").UUID(m["id"]))
    db.refresh(mon)
    assert mon.state == "up" and mon.next_check_at > utcnow()


def test_tcp_monitor_and_validation(target):
    c = signup()
    port = target.url.rsplit(":", 1)[1]
    r = c.post("/api/v1/monitors", json={"name": "port", "kind": "tcp", "target": f"127.0.0.1:{port}"})
    assert r.status_code == 201
    assert c.post(f"/api/v1/monitors/{r.json()['id']}/check").json()["ok"]
    assert c.post("/api/v1/monitors", json={"name": "bad", "kind": "tcp", "target": "nohost"}).status_code == 422
    assert c.post("/api/v1/monitors", json={"name": "bad", "target": "ftp://x"}).status_code == 422


def test_private_targets_blocked_when_not_allowed(target, monkeypatch):
    monkeypatch.setattr(get_settings(), "allow_private_targets", False)
    with pytest.raises(netsafe.UnsafeTarget):
        netsafe.check_url(target.url)
    with pytest.raises(netsafe.UnsafeTarget):
        netsafe.check_url("http://169.254.169.254/latest/meta-data")
    c = signup()
    m = _monitor(c, target)
    r = c.post(f"/api/v1/monitors/{m['id']}/check").json()
    assert not r["ok"] and "private" in r["error"]


def test_status_codes_spec():
    assert uptime.status_matches(204, "200-299") and uptime.status_matches(301, "2xx,3xx") and not uptime.status_matches(500, "200-399,404")


def test_monitor_tenant_isolation_and_roles(target):
    a, b = signup(), signup()
    m = _monitor(a, target)
    assert b.get(f"/api/v1/monitors/{m['id']}").status_code == 404
    assert b.delete(f"/api/v1/monitors/{m['id']}").status_code == 404
    assert b.get("/api/v1/monitors").json()["items"] == []


def test_webhook_channel_signed_delivery_and_secret_storage(db, target):
    c = signup()
    r = c.post("/api/v1/notification-channels", json={"name": "ops hook", "kind": "webhook", "config": {"url": target.url + "/hook"}, "min_severity": "warning"})
    assert r.status_code == 201, r.text
    ch, secret = r.json(), r.json()["signing_secret"]
    assert "secret" in ch["config"] and secret not in json.dumps(ch["config"])  # masked
    raw = db.scalar(select(NotificationChannel.config_encrypted).where(NotificationChannel.organization_id == __import__("uuid").UUID(c.org_id)))
    assert target.url not in raw and secret not in raw  # encrypted at rest
    assert c.post(f"/api/v1/notification-channels/{ch['id']}/test").status_code == 200
    path, headers, body = target.posts[-1]
    assert path == "/hook" and headers["x-cloudguard-event"] == "test"
    assert headers["x-cloudguard-signature"] == "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()

    # a real alert is delivered once, then its resolution
    m = _monitor(c, target, failure_threshold=1)
    target.status = 500
    c.post(f"/api/v1/monitors/{m['id']}/check")
    n = len(target.posts)
    alerting.evaluate(db)
    assert len(target.posts) == n + 1 and json.loads(target.posts[-1][2])["event"] == "triggered"
    alerting.evaluate(db)
    assert len(target.posts) == n + 1  # no duplicate while open
    target.status = 200
    c.post(f"/api/v1/monitors/{m['id']}/check")
    alerting.evaluate(db)
    last = json.loads(target.posts[-1][2])
    assert last["event"] == "resolved" and last["alert"]["state"] == "resolved"
    events = c.get(f"/api/v1/alerts/{last['alert']['id']}").json()
    assert events


def test_slack_channel_and_severity_filter(db, target):
    c = signup()
    r = c.post("/api/v1/notification-channels", json={"name": "slack", "kind": "slack", "config": {"url": target.url + "/slack"}, "min_severity": "critical", "notify_resolved": False})
    assert r.status_code == 201
    assert c.post(f"/api/v1/notification-channels/{r.json()['id']}/test").status_code == 200
    assert "CloudGuard" in json.loads(target.posts[-1][2])["text"]
    # warning-level TLS alerts are below this channel's minimum -> not sent
    m = _monitor(c, target)
    db.execute(update(Monitor).where(Monitor.id == __import__("uuid").UUID(m["id"])).values(ssl_expires_at=utcnow() + timedelta(days=3)))
    db.commit()
    n = len(target.posts)
    alerting.evaluate(db)
    ssl = [a for a in c.get("/api/v1/alerts").json()["items"] if a["metric"] == "ssl_expiry"]
    assert len(ssl) == 1 and "expires in 3 days" in ssl[0]["title"] and ssl[0]["severity"] == "warning"
    assert len(target.posts) == n


def test_channel_validation_and_failed_delivery(target):
    c = signup()
    assert c.post("/api/v1/notification-channels", json={"name": "x", "kind": "telegram", "config": {"bot_token": "nope", "chat_id": "1"}}).status_code == 422
    assert c.post("/api/v1/notification-channels", json={"name": "x", "kind": "whatsapp", "config": {"access_token": "t", "phone_number_id": "123456", "to": "abc"}}).status_code == 422
    assert c.post("/api/v1/notification-channels", json={"name": "x", "kind": "slack", "config": {"url": "https://x", "evil": "1"}}).status_code == 422
    r = c.post("/api/v1/notification-channels", json={"name": "dead", "kind": "webhook", "config": {"url": "http://127.0.0.1:9/nope"}})
    t = c.post(f"/api/v1/notification-channels/{r.json()['id']}/test")
    assert t.status_code == 400 and "Delivery failed" in t.json()["detail"]
    assert c.get("/api/v1/notification-channels").json()["items"][0]["last_error"]


def test_viewer_cannot_manage_channels():
    owner = signup()
    email = f"v{time.time_ns()}@example.com"
    inv = owner.post("/api/v1/organizations/current/invitations", json={"email": email, "role": "viewer"}).json()
    v = new_client()
    token = inv["invite_link"].rsplit("/", 1)[-1]
    r = v.post("/api/v1/auth/register", json={"email": email, "password": "correct horse battery", "invitation_token": token})
    v.csrf = r.json()["csrf_token"]
    assert v.get("/api/v1/notification-channels").status_code == 403
    assert v.post("/api/v1/monitors", json={"name": "x", "target": "https://example.com"}).status_code == 403


def test_public_status_page(db, target):
    c = signup()
    m = _monitor(c, target)
    _monitor(c, target, name="Hidden", public=False)
    c.post(f"/api/v1/monitors/{m['id']}/check")
    slug = "acme-" + c.org_id[:6]
    r = c.put("/api/v1/status-page", json={"slug": slug, "title": "Acme status", "enabled": True})
    assert r.status_code == 200 and r.json()["page"]["url"].endswith("/status/" + slug)
    other = signup()
    assert other.put("/api/v1/status-page", json={"slug": slug, "title": "steal"}).status_code == 409
    p = new_client().get(f"/api/v1/public/status/{slug}")  # anonymous
    assert p.status_code == 200
    d = p.json()
    assert d["title"] == "Acme status" and d["status"] == "operational"
    assert [x["name"] for x in d["monitors"]] == ["Shop"] and len(d["monitors"][0]["days"]) == 30
    assert "target" not in json.dumps(d["monitors"]) and target.url not in json.dumps(d)  # internal URLs are never published
    c.put("/api/v1/status-page", json={"slug": slug, "title": "Acme status", "enabled": False})
    assert new_client().get(f"/api/v1/public/status/{slug}").status_code == 404


def test_services_ingest_and_down_alert(db):
    c = signup()
    sid, cred = enroll(c)
    a = new_client()
    body = {"services": [{"kind": "redis", "name": "cache", "ok": True, "data": {"connected_clients": 3, "ops_per_sec": 120, "version": "7.4"}},
                         {"kind": "mysql", "name": "shop-db", "ok": False, "error": "Can't connect to MySQL server"}]}
    assert a.post("/api/v1/agent/services", headers=agent_headers(cred), json=body).status_code == 200
    items = c.get(f"/api/v1/servers/{sid}/services").json()["items"]
    assert {(i["kind"], i["ok"]) for i in items} == {("redis", True), ("mysql", False)}
    redis = next(i for i in items if i["kind"] == "redis")
    pts = c.get(f"/api/v1/services/{redis['id']}/samples?hours=1").json()["points"]
    assert pts[0]["ops_per_sec"] == 120 and "version" not in pts[0]
    alerting.evaluate(db)
    titles = [x["title"] for x in c.get("/api/v1/alerts").json()["items"]]
    assert any("mysql 'shop-db' is down" in t for t in titles)
    # recovery
    a.post("/api/v1/agent/services", headers=agent_headers(cred), json={"services": [{"kind": "mysql", "name": "shop-db", "ok": True, "data": {"connections": 1}}]})
    alerting.evaluate(db)
    assert not any("shop-db" in x["title"] for x in c.get("/api/v1/alerts").json()["items"])
    # other tenants cannot read it
    assert signup().get(f"/api/v1/services/{redis['id']}/samples").status_code == 404
    bad = a.post("/api/v1/agent/services", headers=agent_headers(cred), json={"services": [{"kind": "oracle", "name": "x", "ok": True}]})
    assert bad.status_code == 422


def test_container_events_recorded():
    c = signup()
    sid, cred = enroll(c)
    did = "a" * 64
    snapshot(cred, [{"docker_id": did, "name": "api", "state": "running", "restart_count": 0, "log_driver": "json-file"}])
    snapshot(cred, [{"docker_id": did, "name": "api", "state": "exited", "exit_code": 137, "restart_count": 0, "log_driver": "json-file"}])
    snapshot(cred, [{"docker_id": did, "name": "api", "state": "running", "restart_count": 1, "log_driver": "json-file"}])
    snapshot(cred, [])
    ev = [e["event"] for e in c.get(f"/api/v1/servers/{sid}/events").json()["items"]]
    assert sorted(ev) == ["removed", "restarted", "started", "stopped"]


def test_multistep_monitor_extracts_and_chains(target):
    c = signup()
    target.body = b'{"token": "abc123", "items": [{"id": 7}]}'
    steps = [
        {"name": "login", "method": "POST", "url": target.url + "/login", "body": '{"u":"x"}', "expect_status": "200"},
        {"name": "list", "url": target.url + "/items", "expect_text": "items", "extract": {"tok": "json:token", "first": "json:items.0.id"}},
        {"name": "detail", "url": target.url + "/items/{{first}}?t={{tok}}", "headers": {"authorization": "Bearer {{tok}}"}},
    ]
    r = c.post("/api/v1/monitors", json={"name": "Checkout flow", "kind": "multistep", "target": "flow", "steps": steps})
    assert r.status_code == 201, r.text
    m = r.json()
    assert m["target"] == target.url + "/login" and len(m["steps"]) == 3
    res = c.post(f"/api/v1/monitors/{m['id']}/check").json()
    assert res["ok"], res
    assert target.posts and target.posts[0][0] == "/login"
    # failing step names itself
    bad = [*steps[:2], {"name": "detail", "url": target.url + "/x", "expect_text": "nope"}]
    assert c.patch(f"/api/v1/monitors/{m['id']}", json={"steps": bad}).status_code == 200
    res = c.post(f"/api/v1/monitors/{m['id']}/check").json()
    assert not res["ok"] and res["error"].startswith("detail:")
    # variables are not allowed in the host
    r = c.post("/api/v1/monitors", json={"name": "x", "kind": "multistep", "target": "x", "steps": [{"url": "https://{{h}}/a"}]})
    assert r.status_code == 422
