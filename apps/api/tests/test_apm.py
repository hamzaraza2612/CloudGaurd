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


def _res_payload(spans, service, version, lang):
    return {"resourceSpans": [{"resource": {"attributes": [_kv("service.name", service), _kv("service.version", version), _kv("host.name", f"{service}-1"),
                                                           _kv("telemetry.sdk.language", lang), _kv("telemetry.sdk.name", "opentelemetry")]},
                               "scopeSpans": [{"scope": {"name": "t"}, "spans": spans}]}]}


def test_apm_v03_multi_language_apdex_layers_map_deployments_metrics_logs(owner):
    key = _key(owner)
    a = new_client()
    h = {"authorization": f"Bearer {key}", "content-type": "application/json"}
    t0 = time.time_ns() - 60_000_000_000
    # a .NET frontend calls a Go backend, which queries Postgres and Redis and calls an external payment API
    fe = [_span(_tid(1), _sid(1), name="GET /checkout", ms=400, start=t0, **{"http.route": "/checkout"}),
          _span(_tid(1), _sid(2), parent=_sid(1), name="HTTP POST", kind=3, ms=300, start=t0 + 10_000_000, **{"server.address": "backend", "http.request.method": "POST"})]
    be = [_span(_tid(1), _sid(3), parent=_sid(2), name="POST /pay", ms=280, start=t0 + 12_000_000, **{"http.route": "/pay"}),
          _span(_tid(1), _sid(4), parent=_sid(3), name="SELECT", kind=3, ms=40, start=t0 + 15_000_000, **{"db.system": "postgresql", "db.namespace": "shop",
                                                                                                          "db.query.text": "SELECT 1"}),
          _span(_tid(1), _sid(5), parent=_sid(3), name="GET", kind=3, ms=5, start=t0 + 60_000_000, **{"db.system": "redis"}),
          _span(_tid(1), _sid(6), parent=_sid(3), name="POST", kind=3, ms=150, start=t0 + 70_000_000, **{"url.full": "https://api.stripe.com/v1/charges",
                                                                                                         "http.request.method": "POST"})]
    for spans, svc, ver, lang in ((fe, "frontend", "1.0.0", "dotnet"), (be, "backend", "2.0.0", "go")):
        assert a.post("/v1/traces", headers=h, content=json.dumps(_res_payload(spans, svc, ver, lang))).status_code == 200
    items = {i["service"]: i for i in owner.get("/api/v1/apm/services?minutes=60").json()["items"]}
    assert items["frontend"]["language"] == "dotnet" and items["backend"]["language"] == "go"
    assert items["frontend"]["apdex"] == 1.0  # 400ms <= T=500
    owner.patch("/api/v1/apm/services/frontend/settings", json={"apdex_t_ms": 100})
    assert owner.get("/api/v1/apm/services?minutes=60").json()["items"][1]["apdex"] == 0.5  # 400ms is tolerating at T=100
    d = owner.get("/api/v1/apm/services/backend?minutes=60").json()
    assert d["summary"]["apdex"] == 1.0 and d["version"] == "2.0.0"
    layers = d["breakdown"][-1]
    assert layers["db"] == 40 and layers["cache"] == 5 and layers["external"] == 150 and layers["app"] == 85
    peers = {(e["category"], e["peer"]) for e in d["externals"]}
    assert ("external", "api.stripe.com") in peers and ("db", "postgresql:shop") in peers and ("cache", "redis") in peers
    m = owner.get("/api/v1/apm/map?minutes=60").json()
    pairs = {(e["source"], e["target"], e["type"]) for e in m["edges"]}
    assert ("frontend", "backend", "service") in pairs and ("backend", "api.stripe.com", "external") in pairs
    assert ("frontend", "backend", "external") not in pairs  # drawn once, as a service edge
    # new version in traces -> automatic deployment marker, once
    be2 = [_span(_tid(2), _sid(7), name="POST /pay", ms=20, **{"http.route": "/pay"})]
    for _ in range(2):
        a.post("/v1/traces", headers=h, content=json.dumps(_res_payload(be2, "backend", "2.1.0", "go")))
    deps = owner.get("/api/v1/apm/deployments?service=backend").json()["items"]
    assert [(x["version"], x["source"]) for x in deps] == [("2.1.0", "auto")]
    r = a.post("/v1/deployments", headers=h, content=json.dumps({"service": "frontend", "version": "1.1.0", "revision": "abc123", "deployed_by": "ci"}))
    assert r.status_code == 201 and r.json()["source"] == "api"
    assert a.post("/v1/deployments", headers={"content-type": "application/json"}, content="{}").status_code in (401, 422)
    # OTLP metrics and logs (logs in context)
    now = time.time_ns()
    metrics = {"resourceMetrics": [{"resource": {"attributes": [_kv("service.name", "backend")]}, "scopeMetrics": [{"metrics": [
        {"name": "queue.depth", "unit": "1", "gauge": {"dataPoints": [{"timeUnixNano": str(now), "asInt": "7"}]}},
        {"name": "http.server.request.duration", "unit": "s", "histogram": {"dataPoints": [{"timeUnixNano": str(now), "count": "4", "sum": 2.0}]}}]}]}]}
    r = a.post("/v1/metrics", headers=h, content=json.dumps(metrics))
    assert r.status_code == 200, r.text
    names = {i["name"]: i for i in owner.get("/api/v1/apm/metrics?service=backend").json()["items"]}
    assert names["queue.depth"]["kind"] == "gauge" and names["http.server.request.duration"]["kind"] == "histogram"
    pts = owner.get("/api/v1/apm/metrics?service=backend&name=http.server.request.duration").json()["points"]
    assert pts[-1]["value"] == 0.5
    logs = {"resourceLogs": [{"resource": {"attributes": [_kv("service.name", "backend")]}, "scopeLogs": [{"logRecords": [
        {"timeUnixNano": str(t0 + 20_000_000), "severityNumber": 17, "severityText": "ERROR", "body": {"stringValue": "card declined"},
         "traceId": _tid(1), "spanId": _sid(3)}]}]}]}
    assert a.post("/v1/logs", headers=h, content=json.dumps(logs)).status_code == 200
    tr = owner.get(f"/api/v1/apm/traces/{_tid(1)}").json()
    assert tr["logs"] and tr["logs"][0]["message"] == "card declined" and tr["logs"][0]["level"] == "error"
    assert len(tr["services"]) == 2
    found = owner.get("/api/v1/logs/search?q=card&service=backend").json()["items"]
    assert found and found[0]["trace_id"] == _tid(1) and found[0]["server"] is None


def test_otlp_grpc_receiver(owner):
    import grpc
    from opentelemetry.proto.collector.trace.v1 import trace_service_pb2_grpc

    from cloudguard.otlp_grpc import build_server

    key = _key(owner)
    server, port = build_server("127.0.0.1:0")
    server.start()
    try:
        from google.protobuf import json_format

        from cloudguard.apm import _hexfix

        req = ExportTraceServiceRequest()
        json_format.ParseDict(_hexfix(_payload([_span(_tid(77), _sid(77), name="GET /grpc", **{"http.route": "/grpc"})], service="dotnet-api")), req)
        with grpc.insecure_channel(f"127.0.0.1:{port}") as ch:
            stub = trace_service_pb2_grpc.TraceServiceStub(ch)
            stub.Export(req, metadata=[("authorization", f"Bearer {key}")], timeout=10)
            try:
                stub.Export(req, metadata=[("authorization", "Bearer cgk_wrong")], timeout=10)
                raise AssertionError("expected UNAUTHENTICATED")
            except grpc.RpcError as e:
                assert e.code() == grpc.StatusCode.UNAUTHENTICATED
    finally:
        server.stop(0)
    assert owner.get(f"/api/v1/apm/traces/{_tid(77)}").json()["services"] == ["dotnet-api"]


def test_runtime_charts_from_dotnet_metrics(owner):
    key = _key(owner)
    a = new_client()
    h = {"x-cloudguard-key": key, "content-type": "application/json"}
    now = time.time_ns()
    t1, t2 = now - 120_000_000_000, now - 60_000_000_000  # two exports a minute apart

    def export(t, cpu, gen0, gen2, rss, inst="pod-a"):
        res = {"attributes": [_kv("service.name", "cmsportal"), _kv("service.instance.id", inst)]}
        counter = lambda pts: {"isMonotonic": True, "aggregationTemporality": 2, "dataPoints": pts}
        return {"resourceMetrics": [{"resource": res, "scopeMetrics": [{"metrics": [
            {"name": "process.cpu.time", "unit": "s", "sum": counter([{"timeUnixNano": str(t), "asDouble": cpu}])},
            {"name": "process.runtime.dotnet.gc.collections.count", "unit": "{collections}", "sum": counter([
                {"timeUnixNano": str(t), "asInt": str(gen0), "attributes": [_kv("generation", "gen0")]},
                {"timeUnixNano": str(t), "asInt": str(gen2), "attributes": [_kv("generation", "gen2")]}])},
            {"name": "process.memory.usage", "unit": "By", "sum": {"isMonotonic": False, "aggregationTemporality": 2,
                                                                  "dataPoints": [{"timeUnixNano": str(t), "asInt": str(rss)}]}},
            {"name": "custom.orders", "unit": "1", "gauge": {"dataPoints": [{"timeUnixNano": str(t), "asInt": "3"}]}}]}]}]}

    for body in (export(t1, 10.0, 100, 5, 200_000_000), export(t2, 40.0, 160, 5, 300_000_000)):
        assert a.post("/v1/metrics", headers=h, content=json.dumps(body)).status_code == 200
    # a second process of the same service restarts its counters independently
    assert a.post("/v1/metrics", headers=h, content=json.dumps(export(t1, 500.0, 900, 9, 100_000_000, "pod-b"))).status_code == 200
    assert a.post("/v1/metrics", headers=h, content=json.dumps(export(t2, 530.0, 960, 9, 100_000_000, "pod-b"))).status_code == 200
    kinds = {i["name"]: i["kind"] for i in owner.get("/api/v1/apm/metrics?service=cmsportal").json()["items"]}
    assert kinds["process.cpu.time"] == "counter" and kinds["process.memory.usage"] == "sum"

    r = owner.get("/api/v1/apm/services/cmsportal/runtime?minutes=15").json()
    charts = {c["key"]: c for c in r["charts"]}
    cpu = charts["cpu"]["series"][0]["points"]
    assert cpu[-1]["v"] == 100.0  # (30 s + 30 s of CPU) / 60 s, as % of one core
    gc = {s["name"]: s["points"][-1]["v"] for s in charts["gc"]["series"]}
    assert gc == {"gen0": 120.0, "gen2": 0.0}  # per minute, both pods
    mem = charts["memory"]["series"][0]
    assert mem["name"] == "Process memory (RSS)" and mem["points"][-1]["v"] == 400_000_000
    other = {m["name"]: m for m in r["metrics"]}
    assert other["custom.orders"]["charted"] is False and other["process.cpu.time"]["charted"] is True
    one = owner.get("/api/v1/apm/services/cmsportal/metric?name=process.runtime.dotnet.gc.collections.count&split=generation&minutes=15").json()
    assert [s["name"] for s in one["series"]] == ["gen0", "gen2"] and one["series"][0]["points"][-1]["v"] == 2.0
    assert owner.get("/api/v1/apm/services/cmsportal/runtime?minutes=7").status_code == 422


def test_short_windows_idle_services_and_trace_list(owner):
    key = _key(owner)
    a = new_client()
    h = {"x-cloudguard-key": key, "content-type": "application/json"}
    now = time.time_ns()
    # "web" calls "api" which queries the database: one trace, three spans, two services, recent
    web = [_span(_tid(901), _sid(1), start=now - 30_000_000_000, ms=80)]
    api_ = [_span(_tid(901), _sid(2), parent=_sid(1), start=now - 29_990_000_000, ms=60),
            _span(_tid(901), _sid(3), parent=_sid(2), name="SELECT orders", kind=3, start=now - 29_980_000_000, ms=40, error=True,
                  **{"db.system": "postgresql", "db.query.text": "select * from orders"})]
    assert a.post("/v1/traces", headers=h, content=json.dumps(_payload(web, "web"))).status_code == 200
    assert a.post("/v1/traces", headers=h, content=json.dumps(_payload(api_, "api"))).status_code == 200
    # "batch" was last seen 30 minutes ago
    old = [_span(_tid(902), _sid(9), start=now - 30 * 60 * 1_000_000_000, ms=5)]
    assert a.post("/v1/traces", headers=h, content=json.dumps(_payload(old, "batch"))).status_code == 200

    for m in (5, 10):
        r = owner.get(f"/api/v1/apm/services?minutes={m}")
        assert r.status_code == 200, r.text
        items = {i["service"]: i for i in r.json()["items"]}
        assert items["web"]["active"] is True and items["web"]["requests"] == 1 and len(items["web"]["spark"]["rpm"]) >= 12
        assert items["batch"]["active"] is False and items["batch"]["requests"] == 0 and items["batch"]["last_seen"]
    d = owner.get("/api/v1/apm/services/web?minutes=5").json()
    assert d["bucket_seconds"] == 10
    tr = owner.get("/api/v1/apm/traces?minutes=10").json()["items"]
    t = next(i for i in tr if i["trace_id"] == _tid(901))
    assert (t["span_count"], t["service_count"], t["error_spans"]) == (3, 2, 1)
    assert [i["trace_id"] for i in owner.get("/api/v1/apm/traces?minutes=60&sort=slowest").json()["items"]][0] == _tid(901)
    assert owner.get("/api/v1/apm/traces?minutes=60&sort=bogus").status_code == 422
    assert owner.get("/api/v1/overview?minutes=5").status_code == 200
    # only the trace's first span is listed, also when each service exports its own spans; a service filter finds traces it joined
    assert sum(1 for i in tr if i["trace_id"] == _tid(901)) == 1 and t["service"] == "web"
    via_api = owner.get("/api/v1/apm/traces?minutes=10&service=api").json()["items"]
    assert [i["trace_id"] for i in via_api] == [_tid(901)]
    series = owner.get("/api/v1/apm/services/web?minutes=15").json()["series"]
    assert len(series) >= 60 and sum(x["requests"] for x in series) == 1 and series[0]["requests"] == 0


def test_live_stream_announces_new_spans(owner, monkeypatch):
    from cloudguard.routers import apm as apm_router

    key = _key(owner)
    a = new_client()
    h = {"x-cloudguard-key": key, "content-type": "application/json"}
    assert a.post("/v1/traces", headers=h, content=json.dumps(_payload([_span(_tid(950), _sid(1))], "live-svc"))).status_code == 200
    # start from "no spans seen" and end the stream quickly
    monkeypatch.setattr(apm_router, "_top_span_id", lambda: 0)
    monkeypatch.setattr(apm_router, "LIVE_TICK", 0.05)
    monkeypatch.setattr(apm_router, "LIVE_MAX", 0.3)
    with owner.stream("GET", "/api/v1/apm/live?service=live-svc") as r:
        assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
        assert r.headers["x-accel-buffering"] == "no"
        body = "".join(r.iter_text())
    assert "event: ready" in body and "event: spans" in body
    data = json.loads(body.split("event: spans\ndata: ")[1].split("\n")[0])
    assert data == {"count": 1, "services": ["live-svc"]}
    # other organizations' spans never show up
    other = signup("Other org")
    with other.stream("GET", "/api/v1/apm/live") as r:
        assert "event: spans" not in "".join(r.iter_text())
    assert new_client().get("/api/v1/apm/live").status_code == 401


def test_trace_page_shows_nearby_logs_without_trace_id(owner):
    import uuid as _uuid
    from datetime import datetime, timezone

    from cloudguard.db import session_factory
    from cloudguard.models import Container, LogLine
    from tests.conftest import enroll

    key = _key(owner)
    a = new_client()
    h = {"x-cloudguard-key": key, "content-type": "application/json"}
    t0 = time.time_ns() - 10_000_000_000
    assert a.post("/v1/traces", headers=h, content=json.dumps(_payload([_span(_tid(960), _sid(1), start=t0, ms=20)], "cmsportal"))).status_code == 200
    # an OTLP log of the service without a trace id, and the stdout of a container named like it
    logs = {"resourceLogs": [{"resource": {"attributes": [_kv("service.name", "cmsportal")]}, "scopeLogs": [{"logRecords": [
        {"timeUnixNano": str(t0 + 5_000_000), "severityNumber": 9, "body": {"stringValue": "rendering home page"}}]}]}]}
    assert a.post("/v1/logs", headers=h, content=json.dumps(logs)).status_code == 200
    sid, _ = enroll(owner, "dev-techbey")
    with session_factory()() as db:
        from cloudguard.models import Server
        srv = db.get(Server, _uuid.UUID(sid))
        c = Container(organization_id=srv.organization_id, server_id=srv.id, docker_id="d" * 64, name="CMSPortal", state="running")
        other = Container(organization_id=srv.organization_id, server_id=srv.id, docker_id="e" * 64, name="redis", state="running")
        db.add_all([c, other])
        db.flush()
        at = datetime.fromtimestamp(t0 / 1e9, timezone.utc)
        db.add_all([LogLine(organization_id=srv.organization_id, server_id=srv.id, container_id=c.id, ts=at, stream="stdout", message="GET / 200"),
                    LogLine(organization_id=srv.organization_id, server_id=srv.id, container_id=other.id, ts=at, stream="stdout", message="redis noise")])
        db.commit()
    tr = owner.get(f"/api/v1/apm/traces/{_tid(960)}").json()
    assert tr["logs"] == []
    got = {(l["service"], l["message"]) for l in tr["nearby_logs"]}
    assert got == {("cmsportal", "rendering home page"), ("CMSPortal", "GET / 200")}
