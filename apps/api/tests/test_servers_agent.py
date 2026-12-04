from datetime import UTC, datetime, timedelta

from cloudguard.db import utcnow
from tests.conftest import agent_headers, enroll, new_client, signup, snapshot


def test_enrollment_token_single_use_and_expiry(owner, db):
    r = owner.post("/api/v1/servers/enrollment-tokens", json={"server_name": "a"})
    tok = r.json()["token"]
    assert "install_command" in r.json() and tok in r.json()["install_command"]
    a = new_client()
    body = {"token": tok, "hostname": "h", "agent_version": "0.1.0"}
    assert a.post("/api/v1/agent/enroll", json=body).status_code == 201
    assert a.post("/api/v1/agent/enroll", json=body).status_code == 401  # replay
    # expired token
    from sqlalchemy import update

    from cloudguard.models import EnrollmentToken

    r = owner.post("/api/v1/servers/enrollment-tokens", json={})
    tok2 = r.json()["token"]
    db.execute(update(EnrollmentToken).where(EnrollmentToken.id == r.json()["id"]).values(expires_at=utcnow() - timedelta(seconds=1)))
    db.commit()
    assert a.post("/api/v1/agent/enroll", json={**body, "token": tok2}).status_code == 401
    assert a.post("/api/v1/agent/enroll", json={**body, "token": "cge_doesnotexist000"}).status_code == 401


def test_heartbeat_and_status(owner):
    sid, cred = enroll(owner)
    srv = owner.get(f"/api/v1/servers/{sid}").json()
    assert srv["connection"] == "pending"
    a = new_client()
    r = a.post("/api/v1/agent/heartbeat", headers=agent_headers(cred), json={"hostname": "h1", "agent_version": "0.1.1", "queue_size": 0, "docker_available": True})
    assert r.status_code == 200
    cfg = r.json()["config"]
    assert cfg["log_collection_enabled"] is True and "interval_seconds" in cfg and "command" not in cfg
    srv = owner.get(f"/api/v1/servers/{sid}").json()
    assert srv["connection"] == "online" and srv["agent_version"] == "0.1.1"
    assert a.post("/api/v1/agent/heartbeat", headers=agent_headers("cga_bad_creds"), json={"hostname": "h", "agent_version": "x"}).status_code == 401


def test_revoke_and_disable(owner):
    sid, cred = enroll(owner)
    a = new_client()
    hb = {"hostname": "h", "agent_version": "0.1.0"}
    assert owner.patch(f"/api/v1/servers/{sid}", json={"status": "disabled"}).status_code == 200
    assert a.post("/api/v1/agent/heartbeat", headers=agent_headers(cred), json=hb).status_code == 403
    owner.patch(f"/api/v1/servers/{sid}", json={"status": "active"})
    assert a.post("/api/v1/agent/heartbeat", headers=agent_headers(cred), json=hb).status_code == 200
    assert owner.post(f"/api/v1/servers/{sid}/revoke").status_code == 200
    assert a.post("/api/v1/agent/heartbeat", headers=agent_headers(cred), json=hb).status_code == 401
    assert owner.patch(f"/api/v1/servers/{sid}", json={"status": "active"}).status_code == 400
    assert owner.delete(f"/api/v1/servers/{sid}").status_code == 200
    assert owner.get(f"/api/v1/servers/{sid}").status_code == 404


def _sample(ts, cpu=10.0):
    return {"ts": ts.isoformat(), "cpu_percent": cpu, "mem_total": 8 << 30, "mem_used": 2 << 30, "mem_available": 6 << 30, "mem_percent": 25.0,
            "load1": 0.5, "load5": 0.4, "load15": 0.3, "uptime_seconds": 3600,
            "disks": [{"mount": "/", "fstype": "ext4", "total": 100, "used": 40, "percent": 40.0}],
            "interfaces": [{"name": "eth0", "up": True, "rx_bytes": 1000, "tx_bytes": 500}, {"name": "lo", "up": True, "rx_bytes": 9, "tx_bytes": 9}]}


def test_metrics_ingest_validation_and_query(owner):
    sid, cred = enroll(owner)
    a = new_client()
    now = datetime.now(UTC)
    samples = [_sample(now - timedelta(minutes=i)) for i in range(5)]
    r = a.post("/api/v1/agent/metrics", headers=agent_headers(cred), json={"samples": samples})
    assert r.json() == {"accepted": 5, "rejected": 0}
    # duplicate timestamps are ignored, future samples rejected
    r = a.post("/api/v1/agent/metrics", headers=agent_headers(cred), json={"samples": samples[:1] + [_sample(now + timedelta(hours=1))]})
    assert r.json()["rejected"] == 1
    assert a.post("/api/v1/agent/metrics", headers=agent_headers(cred), json={"samples": [{**_sample(now), "cpu_percent": 150}]}).status_code == 422
    m = owner.get(f"/api/v1/servers/{sid}/metrics?range=1h").json()
    assert len(m["points"]) >= 1 and m["points"][-1]["cpu_percent"] == 10.0
    srv = owner.get(f"/api/v1/servers/{sid}").json()
    assert srv["latest"]["disk_percent_max"] == 40.0


def test_container_discovery_state_changes(owner):
    sid, cred = enroll(owner)
    c1 = {"docker_id": "a" * 64, "name": "/web", "image": "nginx", "state": "running", "log_driver": "json-file", "restart_count": 0}
    c2 = {"docker_id": "b" * 64, "name": "/db", "image": "pg", "state": "running", "log_driver": "syslog"}
    snapshot(cred, [c1, c2])
    items = owner.get(f"/api/v1/servers/{sid}/containers").json()["items"]
    assert {i["name"] for i in items} == {"web", "db"}
    assert [i for i in items if i["name"] == "db"][0]["log_supported"] is False
    # web stopped, db removed, new container recreated with same name -> distinct identity
    c3 = {**c1, "docker_id": "c" * 64}
    snapshot(cred, [{**c1, "state": "exited", "exit_code": 1}, c3])
    items = owner.get(f"/api/v1/servers/{sid}/containers?include_removed=true").json()["items"]
    states = {(i["docker_id"][0], i["state"]) for i in items}
    assert ("a", "exited") in states and ("b", "removed") in states and ("c", "running") in states
    assert len([i for i in items if i["name"] == "web"]) == 2


def test_server_limit_enforced(db):
    from sqlalchemy import update

    from cloudguard.models import Plan

    c = signup()
    db.execute(update(Plan).where(Plan.code == "trial").values(max_servers=1))
    db.commit()
    try:
        enroll(c)
        r = c.post("/api/v1/servers/enrollment-tokens", json={})
        assert r.status_code == 402 and "Upgrade" in r.json()["detail"]
    finally:
        db.execute(update(Plan).where(Plan.code == "trial").values(max_servers=5))
        db.commit()
