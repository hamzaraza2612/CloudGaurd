from datetime import datetime, timezone

from tests.conftest import agent_headers, enroll, new_client, signup, snapshot


def test_overview_and_fleet_containers(owner):
    sid, cred = enroll(owner)
    now = datetime.now(timezone.utc).isoformat()
    r = new_client().post("/api/v1/agent/metrics", headers=agent_headers(cred), json={"samples": [{"ts": now, "cpu_percent": 42.0, "mem_percent": 61.0, "disk_percent_max": 70.0}]})
    assert r.status_code in (200, 202), r.text
    snapshot(cred, [{"docker_id": "a" * 64, "name": "web", "image": "nginx:1", "state": "running"},
                    {"docker_id": "b" * 64, "name": "worker", "image": "app:2", "state": "exited", "exit_code": 137}])
    o = owner.get("/api/v1/overview?minutes=60")
    assert o.status_code == 200, o.text
    d = o.json()
    assert d["summary"]["hosts"] == 1 and d["summary"]["containers"] == 2 and d["summary"]["containers_problem"] == 1
    assert d["hosts"][0]["cpu"] == 42.0 and d["hosts"][0]["containers_running"] == 1
    assert d["problem_containers"][0]["name"] == "worker"
    c = owner.get("/api/v1/containers").json()
    assert {x["name"] for x in c["items"]} == {"web", "worker"}
    assert [x["name"] for x in owner.get("/api/v1/containers?state=problem").json()["items"]] == ["worker"]
    assert [x["name"] for x in owner.get("/api/v1/containers?q=NGINX").json()["items"]] == ["web"]
    # another organization sees nothing of this
    other = signup()
    assert other.get("/api/v1/overview").json()["summary"]["containers"] == 0
    assert other.get("/api/v1/containers").json()["items"] == []
