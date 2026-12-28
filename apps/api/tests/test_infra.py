from datetime import UTC, datetime, timedelta

from tests.conftest import agent_headers, enroll, new_client, signup
from tests.test_servers_agent import _sample


def test_infra_dashboard_all_hosts_filter_containers_and_isolation(owner):
    a = new_client()
    now = datetime.now(UTC)
    sid1, cred1 = enroll(owner, "web-1")
    sid2, cred2 = enroll(owner, "db-1")
    for cred, cpu in ((cred1, 20.0), (cred2, 70.0)):
        samples = [{**_sample(now - timedelta(minutes=i), cpu=cpu), "disk_io": [{"name": "sda", "read_bps": 100.0, "write_bps": 300.0, "util": 5.0}],
                    "tcp": {"established": 4}, "procs_total": 90} for i in range(6)]
        assert a.post("/api/v1/agent/metrics", headers=agent_headers(cred), json={"samples": samples}).json()["accepted"] == 6
        a.post("/api/v1/agent/heartbeat", headers=agent_headers(cred), json={"hostname": "h", "agent_version": "0.4.0"})
    c = {"docker_id": "b" * 64, "name": "/CMSPortal", "image": "dotnet", "state": "running", "log_driver": "json-file"}
    assert a.post("/api/v1/agent/containers/snapshot", headers=agent_headers(cred1), json={"docker_available": True, "containers": [c],
                  "stats": [{"docker_id": "b" * 64, "cpu_percent": 12.0, "mem_used": 300 << 20, "mem_limit": 1 << 30}]}).status_code < 300

    d = owner.get("/api/v1/infra/dashboard?minutes=60").json()
    assert {h["name"] for h in d["hosts"]} == {"web-1", "db-1"} and d["stats"]["hosts"] == 2 and d["stats"]["online"] == 2
    assert d["stats"]["containers_running"] == 1
    cpu = d["series"]["cpu"]
    assert cpu[sid1][-1]["v"] == 20.0 and cpu[sid2][-1]["v"] == 70.0
    assert d["series"]["disk_write"][sid1][-1]["v"] == 300.0 and d["series"]["tcp"][sid2][-1]["v"] == 4.0
    assert d["hosts"][0]["latest"]["cpu"] in (20.0, 70.0)
    assert d["containers"][0]["name"] == "CMSPortal" and d["containers"][0]["host"] == "web-1" and d["containers"][0]["cpu"][-1]["v"] == 12.0

    only = owner.get(f"/api/v1/infra/dashboard?minutes=15&servers={sid2},not-a-uuid").json()
    assert [h["name"] for h in only["hosts"]] == ["db-1"] and list(only["series"]["cpu"]) == [sid2] and only["containers"] == []
    assert len(only["all_hosts"]) == 2

    other = signup("Other")
    o = other.get(f"/api/v1/infra/dashboard?minutes=60&servers={sid1}").json()
    assert o["hosts"] == [] and o["all_hosts"] == [] and o["series"]["cpu"] == {}
    assert owner.get("/api/v1/infra/dashboard?minutes=2").status_code == 422


def test_offline_threshold_follows_the_collection_interval():
    from datetime import timedelta

    from cloudguard.db import utcnow
    from cloudguard.models import Server
    from cloudguard.routers.servers import connection_state

    srv = Server(status="active", collect_interval=30, last_seen_at=utcnow() - timedelta(seconds=80))
    assert connection_state(srv) == "online"
    srv.last_seen_at = utcnow() - timedelta(seconds=120)
    assert connection_state(srv) == "offline"
    srv.collect_interval = 60  # one late heartbeat at a 60 s interval is not offline
    assert connection_state(srv) == "online"
    srv.last_seen_at = utcnow() - timedelta(seconds=200)
    assert connection_state(srv) == "offline"
