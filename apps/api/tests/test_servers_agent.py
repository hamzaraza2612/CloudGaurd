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
    assert srv["agent_cpu_percent"] is None
    a.post("/api/v1/agent/heartbeat", headers=agent_headers(cred), json={"hostname": "h1", "agent_version": "0.4.0", "agent_cpu_percent": 0.8, "agent_rss_bytes": 31 << 20})
    srv = owner.get(f"/api/v1/servers/{sid}").json()
    assert srv["agent_cpu_percent"] == 0.8 and srv["agent_rss_bytes"] == 31 << 20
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


def test_agent_v03_deep_metrics_processes_and_container_stats(owner):
    sid, cred = enroll(owner)
    a = new_client()
    now = datetime.now(UTC)
    s = {**_sample(now), "cpu_breakdown": {"user": 6.0, "system": 3.0, "iowait": 1.0, "steal": 0.0, "idle": 90.0},
         "cores": [12.0, 8.0], "swap_total": 1000, "swap_used": 100, "mem_cached": 300, "mem_buffers": 20,
         "disk_io": [{"name": "sda", "read_bps": 1000.0, "write_bps": 2000.0, "util": 12.5}], "tcp": {"established": 7, "listen": 3}, "procs_total": 120,
         "processes": [{"pid": 1, "name": "nginx", "cmd": "nginx -g daemon off;", "user": "root", "cpu": 4.5, "rss": 1024}]}
    s["disks"][0]["inodes_percent"] = 3.0
    s["interfaces"][0].update(rx_rate=10.0, tx_rate=5.0, rx_errors=0)
    assert a.post("/api/v1/agent/metrics", headers=agent_headers(cred), json={"samples": [s]}).json()["accepted"] == 1
    p = owner.get(f"/api/v1/servers/{sid}/metrics?range=1h").json()["points"][-1]
    assert p["cpu_user"] == 6.0 and p["disk_write_bps"] == 2000.0 and p["disk_util"] == 12.5 and p["tcp_established"] == 7.0
    latest = owner.get(f"/api/v1/servers/{sid}").json()["latest"]
    assert latest["cores"] == [12.0, 8.0] and latest["procs_total"] == 120
    procs = owner.get(f"/api/v1/servers/{sid}/processes").json()
    assert procs["total"] == 120 and procs["items"][0]["name"] == "nginx"
    # container stats map to known containers only
    c1 = {"docker_id": "a" * 64, "name": "/web", "image": "nginx", "state": "running", "log_driver": "json-file"}
    r = a.post("/api/v1/agent/containers/snapshot", headers=agent_headers(cred), json={"docker_available": True, "containers": [c1], "stats": [
        {"docker_id": "a" * 64, "cpu_percent": 33.0, "mem_used": 500, "mem_limit": 1000, "pids": 4},
        {"docker_id": "f" * 64, "cpu_percent": 1.0}]})
    assert r.status_code < 300
    st = owner.get(f"/api/v1/servers/{sid}/container-stats").json()["items"]
    assert len(st) == 1 and st[0]["name"] == "web" and st[0]["cpu_percent"] == 33.0
    series = owner.get(f"/api/v1/containers/{st[0]['container_id']}/stats?range=1h").json()["points"]
    assert series and series[-1]["cpu_percent"] == 33.0
    # windows platform recorded from heartbeat host info
    hb = a.post("/api/v1/agent/heartbeat", headers=agent_headers(cred), json={"hostname": "win", "agent_version": "0.3.0", "platform": "windows"})
    assert hb.status_code < 300
    assert owner.get(f"/api/v1/servers/{sid}").json()["platform"] == "windows"


def test_windows_agent_protocol_event_logs_and_services(owner):
    sid, cred = enroll(owner)
    a = new_client()
    h = agent_headers(cred)
    assert "Register-ScheduledTask" in a.get("/api/v1/agent/install.ps1").text
    assert "CgHttp" in a.get("/api/v1/agent/cloudguard-agent.ps1").text
    now = datetime.now(UTC)
    lines = [{"ts": now.isoformat(), "level": "error", "message": "[Service Control Manager] EventID 7031: The W3SVC service terminated unexpectedly."},
             {"ts": now.isoformat(), "message": "[App] warning: disk almost full trace_id=4bf92f3577b34da6a3ce929d0e0e4736"}]
    r = a.post("/api/v1/agent/logs/lines", headers=h, json={"source": "eventlog:System", "lines": lines})
    assert r.status_code == 200 and r.json()["accepted"] == 2
    found = owner.get("/api/v1/logs/search?q=W3SVC").json()["items"]
    assert found and found[0]["container"] == "eventlog:System" and found[0]["level"] == "error"
    assert owner.get("/api/v1/logs/search?trace_id=4bf92f3577b34da6a3ce929d0e0e4736").json()["items"][0]["level"] == "warn"
    # a docker snapshot must not mark the event log source as removed
    snapshot(cred, [])
    srcs = owner.get(f"/api/v1/servers/{sid}/containers").json()["items"]
    assert [c["name"] for c in srcs] == ["eventlog:System"]
    svc = [{"kind": "windows_service", "name": "auto-start services", "ok": False, "error": "Stopped: Spooler", "data": {"stopped": 1}},
           {"kind": "iis", "name": "W3SVC", "ok": True, "data": {"current_connections": 4, "state": "Running"}},
           {"kind": "mssql", "name": "MSSQLSERVER", "ok": True, "data": {"user_connections": 12}}]
    assert a.post("/api/v1/agent/services", headers=h, json={"services": svc}).status_code == 200
    kinds = {i["kind"]: i for i in owner.get(f"/api/v1/servers/{sid}/services").json()["items"]}
    assert kinds["windows_service"]["ok"] is False and kinds["mssql"]["data"]["user_connections"] == 12
    lin = [{"kind": "mongodb", "name": "mongo", "ok": True, "data": {"connections": 3, "role": "standalone"}},
           {"kind": "rabbitmq", "name": "rabbit", "ok": False, "error": "URLError: connection refused"}]
    assert a.post("/api/v1/agent/services", headers=h, json={"services": lin}).status_code == 200
    every = owner.get("/api/v1/services").json()["items"]
    assert {i["kind"] for i in every} == {"windows_service", "iis", "mssql", "mongodb", "rabbitmq"}
    rb = next(i for i in every if i["kind"] == "rabbitmq")
    assert rb["ok"] is False and rb["server_id"] == sid and rb["server"] and "refused" in rb["last_error"]
    assert new_client().get("/api/v1/services").status_code in (401, 403)


def test_kubernetes_cluster_agent_payloads(owner):
    import importlib.util

    from cloudguard.routers.agent import AGENT_DIR

    sid, cred = enroll(owner)
    a = new_client()
    h = agent_headers(cred)
    spec = importlib.util.spec_from_file_location("cg_agent", AGENT_DIR / "cloudguard_agent.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    class FakeKube:
        namespace = "cloudguard"

        def get(self, path):
            if path == "/version":
                return {"gitVersion": "v1.30.2"}
            if path == "/api/v1/nodes":
                return {"items": [{"metadata": {"name": "n1"}, "spec": {}, "status": {"allocatable": {"cpu": "2", "memory": "4Gi"},
                                                                                    "conditions": [{"type": "Ready", "status": "False"}]}}]}
            if path.startswith("/api/v1/pods"):
                return {"items": [{"metadata": {"name": "api-7d9", "namespace": "prod", "uid": "11111111-2222-3333-4444-555555555555"},
                                   "spec": {"nodeName": "n1", "containers": [{"image": "api:1"}]},
                                   "status": {"phase": "Running", "containerStatuses": [{"restartCount": 5, "state": {"waiting": {"reason": "CrashLoopBackOff"}}}]}}]}
            if path.endswith("/pods"):
                return {"items": [{"metadata": {"name": "api-7d9", "namespace": "prod"}, "containers": [{"usage": {"cpu": "100m", "memory": "64Mi"}}]}]}
            return {"items": [{"metadata": {"name": "n1"}, "usage": {"cpu": "1", "memory": "1Gi"}}]}

    k = mod.KubeAgent({"api_url": "https://x", "credential": cred, "cluster_name": "prod-cluster"}, FakeKube())
    sample, services, containers, stats = k.collect()
    assert a.post("/api/v1/agent/heartbeat", headers=h, json={**k.host(), "queue_size": 0}).status_code == 200
    assert a.post("/api/v1/agent/metrics", headers=h, json={"samples": [sample]}).json()["accepted"] == 1
    assert a.post("/api/v1/agent/services", headers=h, json={"services": services}).status_code == 200
    r = a.post("/api/v1/agent/containers/snapshot", headers=h, json={"docker_available": True, "docker_version": "kubernetes", "containers": containers, "stats": stats})
    assert r.status_code == 200, r.text
    srv = owner.get(f"/api/v1/servers/{sid}").json()
    assert srv["platform"] == "kubernetes" and srv["latest"]["cpu_percent"] == 50.0
    node = owner.get(f"/api/v1/servers/{sid}/services").json()["items"][0]
    assert node["kind"] == "k8s_node" and node["ok"] is False and node["last_error"] == "NotReady"
    pod = owner.get(f"/api/v1/servers/{sid}/containers").json()["items"][0]
    assert pod["name"] == "api-7d9" and pod["state"] == "restarting" and pod["restart_count"] == 5
    assert owner.get(f"/api/v1/servers/{sid}/container-stats").json()["items"][0]["cpu_percent"] == 10.0
    y = a.get("/api/v1/agent/kubernetes.yaml?cluster=prod-cluster").text
    assert "CLOUDGUARD_URL_HERE" not in y and "prod-cluster" in y and "CLOUDGUARD_TOKEN_HERE" in y and "nodes/proxy" in y  # only in the comment


def test_onboarding_checklist_tracks_setup(owner):
    r = owner.get("/api/v1/onboarding").json()
    assert r["total"] == 7 and r["done"] == 0 and r["steps"][0]["id"] == "host"
    sid, cred = enroll(owner)
    new_client().post("/api/v1/agent/heartbeat", headers=agent_headers(cred), json={"hostname": "h", "agent_version": "0.4.0"})
    assert owner.post("/api/v1/organizations/current/invitations", json={"email": "mate@example.com", "role": "viewer"}).status_code == 201
    steps = {s["id"]: s["done"] for s in owner.get("/api/v1/onboarding").json()["steps"]}
    assert steps["host"] and steps["team"] and not steps["uptime"] and not steps["mfa"]
