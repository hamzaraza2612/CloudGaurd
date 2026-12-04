from datetime import timedelta
from unittest import mock

from sqlalchemy import func, select, update

from cloudguard import alerting, incidents, jobs, logstore
from cloudguard.db import utcnow
from cloudguard.models import Alert, Container, LogLine
from tests.conftest import agent_headers, enroll, new_client, signup, snapshot, upload

DID = "e" * 64


def _setup(c, name="api"):
    sid, cred = enroll(c)
    snapshot(cred, [{"docker_id": DID, "name": name, "image": "acme/api", "state": "running", "log_driver": "json-file"}])
    cid = c.get(f"/api/v1/servers/{sid}/containers").json()["items"][0]["id"]
    return sid, cred, cid


def _ts(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def test_log_search_index_filters_facets_cursor_and_tenancy(db):
    c = signup()
    sid, cred, cid = _setup(c)
    now = utcnow()
    lines = [f"{_ts(now - timedelta(minutes=10 - i))} stdout GET /health 200 req={i}" for i in range(5)]
    lines += [f"{_ts(now - timedelta(minutes=4))} stderr ERROR could not connect to db: Connection refused",
              f"{_ts(now - timedelta(minutes=3))} stderr WARN slow query 2300ms",
              f"{_ts(now - timedelta(minutes=2))} stdout 100%_done literal"]
    assert upload(cred, DID, logstore.today_utc(), lines).json()["status"] == "completed"

    r = c.get("/api/v1/logs/search", params={"q": "connection REFUSED", "facets": "true"}).json()
    assert len(r["items"]) == 1 and r["items"][0]["level"] == "error" and r["items"][0]["container"] == "api"
    assert r["facets"]["levels"] == {"error": 1}
    assert c.get("/api/v1/logs/search", params={"level": "warn"}).json()["items"][0]["message"].startswith("WARN slow query")
    # LIKE wildcards are literal
    assert len(c.get("/api/v1/logs/search", params={"q": "100%_"}).json()["items"]) == 1
    assert c.get("/api/v1/logs/search", params={"q": "%"}).json()["items"][0]["message"] == "100%_done literal"
    # cursor paging returns every line once, newest first
    seen, cur = [], None
    while True:
        p = {"limit": 3, **({"before": cur} if cur else {})}
        r = c.get("/api/v1/logs/search", params=p).json()
        seen += [i["id"] for i in r["items"]]
        cur = r["next_cursor"]
        if not cur:
            break
    assert len(seen) == 8 and len(set(seen)) == 8
    assert c.get("/api/v1/logs/search", params={"before": "garbage"}).status_code == 422
    assert len(c.get("/api/v1/logs/search", params={"container_id": cid}).json()["items"]) == 8
    # another org sees nothing
    other = signup()
    assert other.get("/api/v1/logs/search", params={"q": "refused"}).json()["items"] == []
    assert other.get("/api/v1/logs/search", params={"container_id": cid}).json()["items"] == []


def test_log_index_purged_with_retention(db):
    c = signup()
    sid, cred, cid = _setup(c)
    old = utcnow() - timedelta(days=9)
    upload(cred, DID, logstore.today_utc(), [f"{_ts(utcnow())} stdout fresh line"])
    cont = db.scalar(select(Container).where(Container.id == cid))
    db.add(LogLine(organization_id=cont.organization_id, server_id=cont.server_id, container_id=cont.id, ts=old, stream="stdout", level="info", message="ancient"))
    db.commit()
    assert jobs.log_retention(db, dry_run=True)["would_delete_index_lines"] >= 1
    r = jobs.log_retention(db)
    assert r["index_lines_deleted"] >= 1
    assert db.scalar(select(func.count()).select_from(LogLine).where(LogLine.message == "ancient")) == 0
    assert db.scalar(select(func.count()).select_from(LogLine).where(LogLine.container_id == cont.id, LogLine.message == "fresh line")) == 1


def _container_alert(c, db, cred):
    # container exits with 137 -> container_stopped alert
    snapshot(cred, [{"docker_id": DID, "name": "api", "image": "acme/api", "state": "exited", "exit_code": 137, "log_driver": "json-file"}])
    alerting.evaluate(db)
    items = c.get("/api/v1/alerts").json()["items"]
    assert items, "expected an alert"
    return items[0]["id"]


def test_explainer_finds_oom_and_db_errors(db):
    c = signup()
    sid, cred, cid = _setup(c)
    now = utcnow()
    lines = [f"{_ts(now - timedelta(seconds=60 - i))} stderr ERROR psycopg.OperationalError: connection to server at \"10.0.0.{i}\" failed: Connection refused" for i in range(12)]
    lines += [f"{_ts(now - timedelta(seconds=5))} stderr FATAL: JavaScript heap out of memory"]
    upload(cred, DID, logstore.today_utc(), lines)
    aid = _container_alert(c, db, cred)
    r = c.get(f"/api/v1/alerts/{aid}/explain")
    assert r.status_code == 200, r.text
    rep = r.json()
    ids = [x["id"] for x in rep["likely_causes"]]
    assert "memory" in ids and "dependency_down" in ids
    mem = next(x for x in rep["likely_causes"] if x["id"] == "memory")
    assert any("137" in e for e in mem["evidence"]) and mem["suggested_fixes"]
    # repeated errors with different IPs group into one pattern
    pat = [p for p in rep["top_log_patterns"] if "Connection refused" in p["example"]]
    assert len(pat) == 1 and pat[0]["count"] == 12
    kinds = {t["kind"] for t in rep["timeline"]}
    assert {"alert", "container", "log"} <= kinds
    assert rep["ai"] == {"available": False, "latest": None}
    assert rep["summary"].startswith("Most likely cause")
    # tenancy + AI not configured
    assert signup().get(f"/api/v1/alerts/{aid}/explain").status_code == 404
    assert c.post(f"/api/v1/alerts/{aid}/explain/ai").status_code == 400


def test_ai_summary_stored_and_errors_mapped(db, monkeypatch):
    c = signup()
    sid, cred, cid = _setup(c)
    aid = _container_alert(c, db, cred)
    monkeypatch.setattr(incidents, "ai_available", lambda: True)
    seen = {}

    def fake(report):
        seen["report"] = report
        return "What happened: the api container was killed.", "claude-opus-5-5"

    monkeypatch.setattr(incidents, "ai_explain", fake)
    r = c.post(f"/api/v1/alerts/{aid}/explain/ai")
    assert r.status_code == 200, r.text
    assert r.json()["text"].startswith("What happened") and seen["report"]["alert_id"] == aid
    latest = c.get(f"/api/v1/alerts/{aid}/explain").json()["ai"]["latest"]
    assert latest["model"] == "claude-opus-5-5"

    monkeypatch.setattr(incidents, "ai_explain", mock.Mock(side_effect=RuntimeError("The AI service is rate limiting requests. Try again in a minute.")))
    r = c.post(f"/api/v1/alerts/{aid}/explain/ai")
    assert r.status_code == 502 and "rate limiting" in r.json()["detail"]


def test_ai_explain_uses_sdk_safely(monkeypatch):
    """ai_explain calls the SDK with fallbacks and treats refusals as errors."""
    import anthropic

    calls = {}

    class Block:
        type = "text"
        text = "Summary text"

    class Resp:
        stop_reason = "end_turn"
        content = [Block()]
        model = "claude-opus-5-5"

    class Msgs:
        def create(self, **kw):
            calls.update(kw)
            return Resp()

    class Fake:
        def __init__(self, **kw):
            calls["client"] = kw
            self.beta = type("B", (), {"messages": Msgs()})()

    monkeypatch.setattr(anthropic, "Anthropic", Fake)
    monkeypatch.setattr(incidents.get_settings(), "anthropic_api_key", "sk-test")
    text, model = incidents.ai_explain({"summary": "x"})
    assert text == "Summary text" and model == "claude-opus-5-5"
    assert calls["client"]["api_key"] == "sk-test" and calls["fallbacks"] == "default"
    assert calls["betas"] == ["server-side-fallback-2026-07-01"] and calls["output_config"] == {"effort": "medium"}
    assert "untrusted" in calls["system"]
    Resp.stop_reason = "refusal"
    try:
        incidents.ai_explain({"summary": "x"})
        assert False
    except RuntimeError as e:
        assert "declined" in str(e)


def test_explainer_links_service_outage_and_ignores_other_container_noise(db):
    c = signup()
    sid, cred, cid = _setup(c)
    other = "f" * 64
    snapshot(cred, [{"docker_id": DID, "name": "api", "state": "running", "log_driver": "json-file"},
                    {"docker_id": other, "name": "sidecar", "state": "running", "log_driver": "json-file"}])
    snapshot(cred, [{"docker_id": DID, "name": "api", "state": "running", "log_driver": "json-file"}])  # sidecar removed: noise
    aid = _container_alert(c, db, cred)
    org = db.scalar(select(Alert.organization_id).where(Alert.id == aid))
    db.add(Alert(organization_id=org, rule_id=None, dedupe_key="x:redis", metric="service_down", severity="critical",
                 title="redis 'cache' is down on db-1", state="triggered", triggered_at=utcnow()))
    db.commit()
    rep = c.get(f"/api/v1/alerts/{aid}/explain").json()
    dep = next(x for x in rep["likely_causes"] if x["id"] == "dependency_down")
    assert any("redis 'cache' is down" in e for e in dep["evidence"])
    assert not any("sidecar removed" in t["text"] for t in rep["timeline"])
    assert rep["likely_causes"][0]["id"] in ("memory", "dependency_down")
