"""Dashboards + CGQL, SLOs and burn alerts, anomaly alerts, browser RUM."""

import json
import time
from datetime import timedelta

from sqlalchemy import insert

from cloudguard import alerting
from cloudguard.db import utcnow
from cloudguard.models import ServerMetric, Span
from tests.conftest import enroll, new_client, signup


def _spans(db, org_id, service, n, ms=100, error_every=0, minutes_ago=5, start=None):
    now = utcnow()
    rows = []
    for i in range(n):
        rows.append({"organization_id": org_id, "trace_id": f"{(hash((service, i, minutes_ago)) & (2**128 - 1)):032x}", "span_id": f"{i + 1:016x}",
                     "service": service, "name": "GET /x", "kind": 2, "is_root": True, "category": "web",
                     "start_ts": (start or now - timedelta(minutes=minutes_ago)) + timedelta(seconds=i % 60), "duration_ms": ms,
                     "error": bool(error_every and i % error_every == 0), "http_route": "/x" if i % 2 else "/y", "http_status": 200})
    db.execute(insert(Span), rows)
    db.commit()


def _org_id(db, c):
    import uuid

    return uuid.UUID(c.get("/api/v1/me").json()["active_organization"]["id"])


def test_cgql_query_and_dashboards(owner, db):
    org = _org_id(db, owner)
    _spans(db, org, "shop", 40, ms=120, error_every=4)
    r = owner.post("/api/v1/query", json={"query": "SELECT count(*), percentile(duration, 95), avg(duration) FROM Transaction WHERE service = 'shop'"})
    assert r.status_code == 200, r.text
    row = r.json()["rows"][0]
    assert row["count(*)"] == 40 and row["avg(duration)"] == 120
    r = owner.post("/api/v1/query", json={"query": "SELECT count(*) AS 'errors' FROM Transaction WHERE error = true FACET route"}).json()
    assert sum(x["errors"] for x in r["rows"]) == 10 and r["facet"] == "route"
    r = owner.post("/api/v1/query", json={"query": "SELECT rate(*) FROM Transaction TIMESERIES SINCE 30 minutes ago"}).json()
    assert r["series"][0]["points"]
    bad = owner.post("/api/v1/query", json={"query": "SELECT avg(password) FROM Transaction"})
    assert bad.status_code == 422 and "no field" in bad.json()["detail"]
    assert owner.post("/api/v1/query", json={"query": "SELECT count(*) FROM Transaction WHERE service = 'x'; DROP TABLE spans"}).status_code == 422
    # another org sees nothing
    other = signup(org="Other")
    assert other.post("/api/v1/query", json={"query": "SELECT count(*) FROM Transaction"}).json()["rows"][0]["count(*)"] == 0
    assert owner.get("/api/v1/query/schema").json()["sources"]
    assert owner.post("/api/v1/query", json={"query": "SELECT count(*) FROM Transaction WHERE service > 5"}).status_code == 422

    w = [{"id": "a", "title": "Requests", "query": "SELECT count(*) FROM Transaction TIMESERIES", "viz": "line", "w": 6}]
    d = owner.post("/api/v1/dashboards", json={"name": "Ops", "widgets": w})
    assert d.status_code == 201, d.text
    did = d.json()["id"]
    assert owner.post("/api/v1/dashboards", json={"name": "x", "widgets": [{**w[0], "query": "SELECT nope"}]}).status_code == 422
    w.append({"id": "b", "title": "CPU", "query": "SELECT avg(cpu) FROM HostSample FACET server", "viz": "bar"})
    assert len(owner.patch(f"/api/v1/dashboards/{did}", json={"widgets": w}).json()["widgets"]) == 2
    assert other.get(f"/api/v1/dashboards/{did}").status_code == 404
    assert owner.delete(f"/api/v1/dashboards/{did}").json()["ok"]


def test_slo_error_budget_and_burn_alert(owner, db):
    org = _org_id(db, owner)
    _spans(db, org, "api", 200, ms=50, error_every=10)  # 90% good
    r = owner.post("/api/v1/slos", json={"name": "API availability", "kind": "apm_availability", "service": "api", "target": 99.0, "window_days": 7})
    assert r.status_code == 201, r.text
    slo = r.json()
    assert slo["sli"] == 90.0 and slo["status"] == "breached" and slo["error_budget_remaining"] < 0 and slo["burn_rate_1h"] == 10.0
    lat = owner.post("/api/v1/slos", json={"name": "fast", "kind": "apm_latency", "service": "api", "latency_ms": 100, "target": 95}).json()
    assert lat["sli"] == 90.0
    assert owner.post("/api/v1/slos", json={"name": "x", "kind": "apm_latency", "service": "api", "target": 95}).status_code == 422
    rule = owner.post("/api/v1/alert-rules", json={"name": "burn", "metric": "slo_burn", "threshold": 5, "params": {"slo_id": slo["id"]}})
    assert rule.status_code == 201, rule.text
    assert owner.post("/api/v1/alert-rules", json={"name": "burn", "metric": "slo_burn", "params": {}}).status_code == 422
    alerting.evaluate(db)
    titles = [a["title"] for a in owner.get("/api/v1/alerts").json()["items"]]
    assert any("API availability" in t and "10x" in t for t in titles)


def test_anomaly_alert_uses_hour_of_day_baseline(owner, db):
    sid, _ = enroll(owner)
    org = _org_id(db, owner)
    now = utcnow()
    rows = []
    for day in range(1, 7):  # same hour on previous days: ~20% CPU
        for m in range(0, 50, 5):
            rows.append({"organization_id": org, "server_id": sid, "ts": now - timedelta(days=day, minutes=m), "cpu_percent": 20.0 + (m % 3), "mem_percent": 40.0})
    for m in range(0, 10):  # now: 85%
        rows.append({"organization_id": org, "server_id": sid, "ts": now - timedelta(minutes=m), "cpu_percent": 85.0, "mem_percent": 40.0})
    db.execute(insert(ServerMetric), rows)
    db.commit()
    r = owner.post("/api/v1/alert-rules", json={"name": "cpu anomaly", "metric": "anomaly", "duration_seconds": 600,
                                                 "params": {"base_metric": "cpu_percent", "sensitivity": "medium"}})
    assert r.status_code == 201, r.text
    assert owner.post("/api/v1/alert-rules", json={"name": "x", "metric": "anomaly"}).status_code == 422
    alerting.evaluate(db)
    alerts = [a for a in owner.get("/api/v1/alerts").json()["items"] if a["metric"] == "anomaly"]
    assert len(alerts) == 1 and "unusually high" in alerts[0]["title"] and "(usually 2" in alerts[0]["title"]


def test_browser_rum_key_collect_and_summary(owner):
    k = owner.post("/api/v1/ingest-keys", json={"name": "site", "kind": "browser", "allowed_origins": ["https://shop.example.com"]})
    assert k.status_code == 201, k.text
    key = k.json()["key"]
    assert key.startswith("cgb_") and k.json()["allowed_origins"] == ["https://shop.example.com"]
    a = new_client()
    assert "PerformanceObserver" in a.get("/api/v1/rum.js").text
    body = {"app": "shop", "session": "s1", "events": [
        {"kind": "pageview", "page": "/cart?email=a@b.c"}, {"kind": "vital", "name": "LCP", "value": 2100, "page": "/cart"},
        {"kind": "vital", "name": "CLS", "value": 0.31, "page": "/cart"}, {"kind": "error", "name": "TypeError", "message": "x is undefined", "page": "/cart"},
        {"kind": "vital", "name": "EVIL", "value": 1}]}
    hdr = {"origin": "https://shop.example.com", "content-type": "text/plain", "user-agent": "Mozilla/5.0 (iPhone) Mobile Safari/604.1"}
    r = a.post(f"/api/v1/rum/collect?key={key}", content=json.dumps(body), headers=hdr)
    assert r.status_code == 204 and r.headers["access-control-allow-origin"] == "https://shop.example.com"
    assert a.post(f"/api/v1/rum/collect?key={key}", content=json.dumps(body), headers={**hdr, "origin": "https://evil.test"}).status_code == 403
    # a browser key cannot send traces
    assert a.post("/v1/traces", headers={"authorization": f"Bearer {key}", "content-type": "application/json"}, content="{}").status_code == 401
    apps = owner.get("/api/v1/rum/apps").json()["items"]
    assert apps[0]["app"] == "shop" and apps[0]["page_views"] == 1 and apps[0]["errors"] == 1
    s = owner.get("/api/v1/rum/apps/shop").json()
    assert s["vitals"]["LCP"]["rating"] == "good" and s["vitals"]["CLS"]["rating"] == "poor"
    assert s["pages"][0]["page"] == "/cart"  # query string dropped
    assert s["devices"][0]["device"] == "mobile" and s["errors"][0]["type"] == "TypeError"
    q = owner.post("/api/v1/query", json={"query": "SELECT percentile(value, 75) FROM PageView WHERE kind = 'vital' AND name = 'LCP' FACET page"}).json()
    assert q["rows"][0]["facet"] == "/cart"
