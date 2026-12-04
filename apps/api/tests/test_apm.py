import gzip
import json
import os
import time

from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest, ExportTraceServiceResponse
from sqlalchemy import update

from cloudguard import alerting
from cloudguard.db import utcnow
from cloudguard.models import AlertRule
from tests.conftest import new_client, signup


def _key(c, name="prod"):
    r = c.post("/api/v1/ingest-keys", json={"name": name})
    assert r.status_code == 201, r.text
    assert r.json()["key"].startswith("cgk_")
    return r.json()["key"]


def _kv(k, v):
    if isinstance(v, bool):
        return {"key": k, "value": {"boolValue": v}}
    if isinstance(v, int):
        return {"key": k, "value": {"intValue": str(v)}}
    return {"key": k, "value": {"stringValue": v}}


def _span(trace, span, parent=None, name="GET /orders/{id}", kind=2, start=None, ms=50, status=200, error=False, exc=None, **attrs):
    start = start or time.time_ns() - 5_000_000_000
    a = dict(attrs)
    if kind == 2:
        a.setdefault("http.request.method", "GET")
        a.setdefault("http.route", "/orders/{id}")
        a["http.response.status_code"] = status
    s = {"traceId": trace, "spanId": span, "name": name, "kind": kind, "startTimeUnixNano": str(start), "endTimeUnixNano": str(start + int(ms * 1e6)),
         "attributes": [_kv(k, v) for k, v in a.items()], "status": {"code": 2 if error else 1}}
    if parent:
        s["parentSpanId"] = parent
    if exc:
        s["events"] = [{"name": "exception", "timeUnixNano": str(start + 1000), "attributes": [
            _kv("exception.type", exc[0]), _kv("exception.message", exc[1]), _kv("exception.stacktrace", "Traceback (most recent call last):\n  File app.py, line 3")]}]
    return s


def _payload(spans, service="checkout"):
    return {"resourceSpans": [{"resource": {"attributes": [_kv("service.name", service), _kv("deployment.environment", "prod")]},
                               "scopeSpans": [{"scope": {"name": "test"}, "spans": spans}]}]}


def _tid(i):
    return f"{i:032x}"


def _sid(i):
    return f"{i:016x}"


def test_otlp_json_and_protobuf_ingest_trace_and_service_views():
    c = signup()
    key = _key(c)
    a = new_client()
    spans = []
    for i in range(1, 31):
        err = i % 10 == 0
        spans.append(_span(_tid(i), _sid(i * 10), ms=40 + i, status=500 if err else 200, error=err,
                           exc=("psycopg.OperationalError", f"connection to server at 10.0.0.{i} failed") if err else None))
        spans.append(_span(_tid(i), _sid(i * 10 + 1), parent=_sid(i * 10), name="SELECT orders", kind=3, ms=20 + i,
                           **{"db.system": "postgresql", "db.query.text": "SELECT * FROM orders WHERE id = $1"}))
    r = a.post("/v1/traces", headers={"authorization": f"Bearer {key}", "content-type": "application/json"}, content=json.dumps(_payload(spans)))
    assert r.status_code == 200, r.text
    # protobuf + gzip through the /api path, with a downstream service sharing trace 1
    req = ExportTraceServiceRequest()
    from google.protobuf import json_format
    from cloudguard.apm import _hexfix
    json_format.ParseDict(_hexfix(_payload([_span(_tid(1), _sid(999), parent=_sid(10), name="POST /charge", ms=12)], service="payments")), req)
    r = a.post("/api/v1/otlp/v1/traces", headers={"x-cloudguard-key": key, "content-type": "application/x-protobuf", "content-encoding": "gzip"},
               content=gzip.compress(req.SerializeToString()))
    assert r.status_code == 200, r.text
    ExportTraceServiceResponse().ParseFromString(r.content)

    svcs = {s["service"]: s for s in c.get("/api/v1/apm/services").json()["items"]}
    assert set(svcs) == {"checkout", "payments"}
    ck = svcs["checkout"]
    assert ck["requests"] == 30 and ck["errors"] == 3 and ck["error_rate"] == 10.0 and ck["p95_ms"] > ck["p50_ms"] > 0 and ck["open_errors"] == 1

    d = c.get("/api/v1/apm/services/checkout").json()
    assert d["endpoints"][0]["endpoint"] == "GET /orders/{id}" and d["endpoints"][0]["requests"] == 30
    assert d["db_queries"][0]["calls"] == 30 and d["db_queries"][0]["system"] == "postgresql"
    assert sum(p["requests"] for p in d["series"]) == 30 and len(d["recent_traces"]) == 30
    assert d["errors"][0]["exc_type"] == "psycopg.OperationalError"

    t = c.get(f"/api/v1/apm/traces/{_tid(1)}").json()
    assert t["span_count"] == 3 and t["services"] == ["checkout", "payments"]
    assert [(s["name"], s["depth"]) for s in t["spans"]][0] == ("GET /orders/{id}", 0)
    assert {s["name"]: s["depth"] for s in t["spans"]} == {"GET /orders/{id}": 0, "SELECT orders": 1, "POST /charge": 1}
    assert t["spans"][0]["attributes"]["resource.deployment.environment"] == "prod"
    assert c.get("/api/v1/apm/traces", params={"error": "true"}).json()["items"][0]["error"] is True
    assert len(c.get("/api/v1/apm/traces", params={"min_ms": 65}).json()["items"]) == 6

    # errors inbox: messages differing only by numbers group together; resolve then regression reopens
    errs = c.get("/api/v1/apm/errors").json()["items"]
    assert len(errs) == 1 and errs[0]["count"] == 3 and errs[0]["route"] == "/orders/{id}"
    eid = errs[0]["id"]
    det = c.get(f"/api/v1/apm/errors/{eid}").json()
    assert det["stacktrace"].startswith("Traceback") and sum(h["count"] for h in det["hourly"]) == 3
    assert c.patch(f"/api/v1/apm/errors/{eid}", json={"status": "resolved"}).json()["status"] == "resolved"
    assert c.get("/api/v1/apm/errors").json()["items"] == []
    a.post("/v1/traces", headers={"authorization": f"Bearer {key}", "content-type": "application/json"},
           content=json.dumps(_payload([_span(_tid(77), _sid(77), status=500, error=True, exc=("psycopg.OperationalError", "connection to server at 10.9.9.9 failed"))])))
    e = c.get("/api/v1/apm/errors").json()["items"][0]
    assert e["id"] == eid and e["status"] == "open" and e["count"] == 4 and e["last_trace_id"] == _tid(77)

    # tenancy
    o = signup()
    assert o.get("/api/v1/apm/services").json()["items"] == []
    assert o.get(f"/api/v1/apm/traces/{_tid(1)}").status_code == 404
    assert o.get(f"/api/v1/apm/errors/{eid}").status_code == 404
    assert o.patch(f"/api/v1/apm/errors/{eid}", json={"status": "ignored"}).status_code == 404


def test_otlp_auth_limits_and_validation():
    c = signup()
    key = _key(c)
    a = new_client()
    body = json.dumps(_payload([_span(_tid(5), _sid(5))]))
    assert a.post("/v1/traces", content=body, headers={"content-type": "application/json"}).status_code == 401
    assert a.post("/v1/traces", content=body, headers={"content-type": "application/json", "authorization": "Bearer cgk_wrong"}).status_code == 401
    h = {"content-type": "application/json", "authorization": f"Bearer {key}"}
    assert a.post("/v1/traces", content=b"{not json", headers=h).status_code == 400
    assert a.post("/v1/traces", content=json.dumps(_payload([{**_span(_tid(5), _sid(5)), "traceId": "zz"}])), headers=h).status_code == 400
    assert a.post("/v1/traces", content=b"x", headers={**h, "content-type": "text/plain"}).status_code == 415
    # gzip bomb is refused
    from cloudguard.config import get_settings
    bomb = gzip.compress(b"\0" * (get_settings().otlp_max_body_bytes * 5))
    assert a.post("/v1/traces", content=bomb, headers={**h, "content-encoding": "gzip"}).status_code == 413
    # old spans rejected as partial success
    old = _span(_tid(6), _sid(6), start=time.time_ns() - 30 * 86400 * 10**9)
    r = a.post("/v1/traces", content=json.dumps(_payload([old, _span(_tid(7), _sid(7))])), headers=h)
    assert r.status_code == 200 and r.json()["partialSuccess"]["rejectedSpans"] == "1"
    # revoked keys stop working; viewer cannot manage keys
    kid = c.get("/api/v1/ingest-keys").json()["items"][0]["id"]
    assert c.delete(f"/api/v1/ingest-keys/{kid}").status_code == 200
    assert a.post("/v1/traces", content=body, headers=h).status_code == 401
    assert c.get("/api/v1/ingest-keys").json()["items"][0]["revoked"] is True
    assert signup().delete(f"/api/v1/ingest-keys/{kid}").status_code == 404


def test_apm_alerts(db):
    c = signup()
    key = _key(c)
    a = new_client()
    spans = [_span(_tid(100 + i), _sid(100 + i), status=500 if i < 10 else 200, error=i < 10, ms=30) for i in range(25)]
    a.post("/v1/traces", headers={"authorization": f"Bearer {key}", "content-type": "application/json"}, content=json.dumps(_payload(spans)))
    r = c.post("/api/v1/alert-rules", json={"name": "Checkout errors", "metric": "apm_error_rate", "threshold": 5, "duration_seconds": 300, "severity": "critical", "service": "checkout"})
    assert r.status_code == 201, r.text
    alerting.evaluate(db)
    al = [x for x in c.get("/api/v1/alerts").json()["items"] if x["service"] == "checkout"]
    assert al and "checkout" in al[0]["title"]
    ex = c.get(f"/api/v1/alerts/{al[0]['id']}/explain").json()
    assert ex["likely_causes"][0]["id"] == "app_errors"
