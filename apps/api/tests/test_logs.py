import gzip
import uuid
from datetime import timedelta

from sqlalchemy import select, update

from cloudguard import jobs, logstore
from cloudguard.models import ContainerDailyLogFile, LogChunk
from cloudguard.storage import LocalStorage, get_storage, set_storage
from tests.conftest import agent_headers, enroll, make_chunk, new_client, signup, snapshot, upload

DID = "d" * 64


def _line(ts: str, msg: str, stream="stdout") -> str:
    return f"{ts} {stream} {msg}"


def setup_container(c, docker_id=DID, driver="json-file"):
    sid, cred = enroll(c)
    snapshot(cred, [{"docker_id": docker_id, "name": "/api", "image": "acme/api", "state": "running", "log_driver": driver}])
    cid = c.get(f"/api/v1/servers/{sid}/containers").json()["items"][0]["id"]
    return sid, cred, cid


def test_logs_upload_read_and_daily_partitions(owner):
    sid, cred, cid = setup_container(owner)
    today = logstore.today_utc()
    yday = today - timedelta(days=1)
    assert upload(cred, DID, yday, [_line(f"{yday}T23:59:59.000000001Z", "before midnight")]).json()["status"] == "completed"
    assert upload(cred, DID, today, [_line(f"{today}T00:00:00.5Z", "after midnight"), _line(f"{today}T00:00:01Z", "second", "stderr")]).json()["status"] == "completed"
    dates = owner.get(f"/api/v1/containers/{cid}/logs/dates").json()
    avail = {d["date"]: d for d in dates["dates"] if d["available"]}
    assert set(avail) == {str(today), str(yday)} and dates["retention_days"] == 7 and len(dates["dates"]) == 7
    r = owner.get(f"/api/v1/containers/{cid}/logs", params={"date": str(today)}).json()
    assert [l["message"] for l in r["lines"]] == ["after midnight", "second"]
    assert r["lines"][1]["stream"] == "stderr"
    r = owner.get(f"/api/v1/containers/{cid}/logs", params={"date": str(yday)}).json()
    assert [l["message"] for l in r["lines"]] == ["before midnight"]
    # separate objects per UTC day
    keys = {f.object_key for f in __import__("cloudguard.db", fromlist=["x"]).session_factory()().scalars(select(ContainerDailyLogFile))}
    assert any(k.endswith(f"{today}.log.gz") for k in keys) and any(k.endswith(f"{yday}.log.gz") for k in keys)


def test_upload_idempotent_and_validated(owner):
    sid, cred, cid = setup_container(owner)
    today = logstore.today_utc()
    chunk = uuid.uuid4().hex
    lines = [_line(f"{today}T10:00:00Z", "x")]
    assert upload(cred, DID, today, lines, chunk).json()["status"] == "completed"
    r = upload(cred, DID, today, lines, chunk)
    assert r.json()["status"] == "duplicate"
    assert owner.get(f"/api/v1/containers/{cid}/logs", params={"date": str(today)}).json()["total_lines"] == 1
    a = new_client()
    gz, meta = make_chunk(["hello"])
    base = {"docker_id": DID, "date": str(today), "chunk_id": uuid.uuid4().hex, **meta}
    # checksum mismatch
    up = a.post("/api/v1/agent/logs/upload-session", headers=agent_headers(cred), json=base).json()
    assert a.put(up["upload_path"], headers=agent_headers(cred), content=gz[:10] + bytes([gz[10] ^ 0xFF]) + gz[11:]).status_code == 400
    # future date, expired date, unknown container, arbitrary path fields rejected
    assert a.post("/api/v1/agent/logs/upload-session", headers=agent_headers(cred), json={**base, "date": str(today + timedelta(days=1))}).status_code == 400
    assert a.post("/api/v1/agent/logs/upload-session", headers=agent_headers(cred), json={**base, "date": str(today - timedelta(days=7))}).status_code == 410
    assert a.post("/api/v1/agent/logs/upload-session", headers=agent_headers(cred), json={**base, "docker_id": "e" * 64}).status_code == 404
    assert a.post("/api/v1/agent/logs/upload-session", headers=agent_headers(cred), json={**base, "object_key": "../../etc/passwd"}).status_code == 422
    # declared size lies (zip bomb style)
    big = gzip.compress(b"A" * 100000)
    import hashlib

    up = a.post("/api/v1/agent/logs/upload-session", headers=agent_headers(cred), json={**base, "chunk_id": uuid.uuid4().hex, "compressed_size": len(big), "uncompressed_size": 10, "line_count": 1, "sha256": hashlib.sha256(big).hexdigest()}).json()
    assert a.put(up["upload_path"], headers=agent_headers(cred), content=big).status_code == 400
    # another server's credential cannot use this upload session
    _, cred2 = enroll(owner, "other")
    up = a.post("/api/v1/agent/logs/upload-session", headers=agent_headers(cred), json={**base, "chunk_id": uuid.uuid4().hex}).json()
    assert a.put(up["upload_path"], headers=agent_headers(cred2), content=gz).status_code == 404


def test_unsupported_driver_and_disabled_collection(owner):
    sid, cred, cid = setup_container(owner, driver="syslog")
    today = logstore.today_utc()
    assert upload(cred, DID, today, ["x"]).status_code == 422
    info = owner.get(f"/api/v1/containers/{cid}/logs/dates").json()
    assert info["log_supported"] is False and info["log_driver"] == "syslog"
    sid2, cred2, cid2 = setup_container(owner, docker_id="f" * 64)
    owner.patch(f"/api/v1/servers/{sid2}/log-collection", json={"enabled": False})
    assert upload(cred2, "f" * 64, today, ["x"]).status_code == 403
    assert owner.get(f"/api/v1/containers/{cid2}/logs/dates").json()["collection_enabled"] is False


def test_pagination_cursor_tail_and_search(owner):
    sid, cred, cid = setup_container(owner)
    today = logstore.today_utc()
    for chunk in range(3):
        upload(cred, DID, today, [_line(f"{today}T01:00:{chunk:02d}.{i:06d}Z", f"c{chunk} line {i}") for i in range(50)])
    seen, cursor = [], None
    while True:
        r = owner.get(f"/api/v1/containers/{cid}/logs", params={"date": str(today), "limit": 40, **({"cursor": cursor} if cursor else {})}).json()
        seen += [l["message"] for l in r["lines"]]
        cursor = r["next_cursor"]
        if not r["has_more"]:
            break
    assert len(seen) == 150 and len(set(seen)) == 150 and seen[0] == "c0 line 0" and seen[-1] == "c2 line 49"
    t = owner.get(f"/api/v1/containers/{cid}/logs", params={"date": str(today), "tail": True, "limit": 10}).json()
    assert [l["message"] for l in t["lines"]][-1] == "c2 line 49" and len(t["lines"]) == 10
    # live polling: new chunk appears after tail cursor
    upload(cred, DID, today, [_line(f"{today}T02:00:00Z", "fresh")])
    r = owner.get(f"/api/v1/containers/{cid}/logs", params={"date": str(today), "cursor": t["next_cursor"]}).json()
    assert [l["message"] for l in r["lines"]] == ["fresh"]
    s = owner.get(f"/api/v1/containers/{cid}/logs", params={"date": str(today), "q": "LINE 7"}).json()
    assert {l["message"] for l in s["lines"]} == {"c0 line 7", "c1 line 7", "c2 line 7"}
    assert owner.get(f"/api/v1/containers/{cid}/logs", params={"date": str(today), "cursor": "abc"}).status_code == 400
    assert owner.get(f"/api/v1/containers/{cid}/logs", params={"date": str(today), "limit": 5000}).status_code == 422


def test_html_in_logs_is_returned_as_plain_text(owner):
    sid, cred, cid = setup_container(owner)
    today = logstore.today_utc()
    evil = '<script>alert("x")</script>\x1b[31mred\x1b[0m'
    upload(cred, DID, today, [_line(f"{today}T03:00:00Z", evil)])
    r = owner.get(f"/api/v1/containers/{cid}/logs", params={"date": str(today)})
    assert r.headers["content-type"].startswith("application/json")
    assert r.json()["lines"][0]["message"] == evil  # untouched data; the UI renders it as text and strips ANSI


def test_download_and_audit(owner):
    sid, cred, cid = setup_container(owner)
    today = logstore.today_utc()
    upload(cred, DID, today, [_line(f"{today}T04:00:00Z", "one")])
    upload(cred, DID, today, [_line(f"{today}T04:00:01Z", "two")])
    r = owner.get(f"/api/v1/containers/{cid}/logs/download", params={"date": str(today)})
    assert r.status_code == 200 and r.headers["content-type"] == "application/gzip"
    assert gzip.decompress(r.content).decode().splitlines() == [_line(f"{today}T04:00:00Z", "one"), _line(f"{today}T04:00:01Z", "two")]
    actions = [i for i in owner.get("/api/v1/audit-logs").json()["items"] if i["action"] == "logs.downloaded"]
    assert actions and "one" not in str(actions)


def test_seven_day_boundary_and_expired_access(owner, db):
    sid, cred, cid = setup_container(owner)
    today = logstore.today_utc()
    oldest = today - timedelta(days=6)
    assert upload(cred, DID, oldest, [_line(f"{oldest}T05:00:00Z", "oldest kept")]).json()["status"] == "completed"
    assert owner.get(f"/api/v1/containers/{cid}/logs", params={"date": str(oldest)}).status_code == 200
    eighth = today - timedelta(days=7)
    for path in ("logs", "logs/download"):
        assert owner.get(f"/api/v1/containers/{cid}/{path}", params={"date": str(eighth)}).status_code == 410
    # simulate the clock moving past expiry before cleanup has run: API must refuse immediately
    db.execute(update(ContainerDailyLogFile).where(ContainerDailyLogFile.container_id == cid).values(expires_at=logstore.utcnow() - timedelta(seconds=1)))
    db.commit()
    assert owner.get(f"/api/v1/containers/{cid}/logs", params={"date": str(oldest)}).status_code == 410
    assert owner.get(f"/api/v1/containers/{cid}/logs/download", params={"date": str(oldest)}).status_code == 410
    assert str(oldest) not in [d["date"] for d in owner.get(f"/api/v1/containers/{cid}/logs/dates").json()["dates"] if d["available"]]


def test_expiry_is_utc_midnight():
    from datetime import UTC, date, datetime

    assert logstore.expiry_for(date(2026, 1, 1)) == datetime(2026, 1, 8, tzinfo=UTC)
    now = datetime(2026, 1, 8, 0, 0, 1, tzinfo=UTC)
    assert not logstore.is_retained(date(2026, 1, 1), now) and logstore.is_retained(date(2026, 1, 2), now)
    late = datetime(2026, 1, 7, 23, 59, 59, tzinfo=UTC)
    assert logstore.is_retained(date(2026, 1, 1), late)


class FlakyStorage(LocalStorage):
    fail = True

    def delete_prefix(self, prefix):
        if self.fail:
            raise OSError("storage unavailable")
        return super().delete_prefix(prefix)


def test_cleanup_deletes_and_retries_on_failure(owner, db):
    sid, cred, cid = setup_container(owner)
    today = logstore.today_utc()
    upload(cred, DID, today, [_line(f"{today}T06:00:00Z", "doomed")])
    f = db.scalar(select(ContainerDailyLogFile).where(ContainerDailyLogFile.container_id == cid))
    chunk_key = db.scalar(select(LogChunk.object_key).where(LogChunk.daily_file_id == f.id))
    db.execute(update(ContainerDailyLogFile).where(ContainerDailyLogFile.id == f.id).values(expires_at=logstore.utcnow() - timedelta(seconds=1)))
    db.commit()
    real = get_storage()
    flaky = FlakyStorage(real.base)
    set_storage(flaky)
    try:
        res = jobs.log_retention(db)
        assert res["failed"] >= 1
        db.expire_all()
        f2 = db.get(ContainerDailyLogFile, f.id)
        assert f2.status == "delete_failed" and f2.delete_attempts == 1
        assert owner.get(f"/api/v1/containers/{cid}/logs", params={"date": str(today)}).status_code == 410
        flaky.fail = False
        res = jobs.log_retention(db)
        db.expire_all()
        assert db.get(ContainerDailyLogFile, f.id) is None
        assert not (real.base / chunk_key).exists()
    finally:
        set_storage(real)
    assert jobs.log_retention(db, dry_run=True)["dry_run"] is True


def test_cross_tenant_log_access_denied(owner):
    sid, cred, cid = setup_container(owner)
    today = logstore.today_utc()
    upload(cred, DID, today, [_line(f"{today}T07:00:00Z", "secret")])
    other = signup("Other Org")
    for path in ("", "/logs/dates", "/logs", "/logs/download"):
        r = other.get(f"/api/v1/containers/{cid}{path}", params={"date": str(today)})
        assert r.status_code == 404, path
    # other org's agent cannot upload into our container
    _, other_cred = enroll(other)
    assert upload(other_cred, DID, today, ["x"]).status_code == 404


def test_daily_volume_cap(owner, monkeypatch):
    from cloudguard.config import get_settings

    sid, cred, cid = setup_container(owner)
    today = logstore.today_utc()
    upload(cred, DID, today, ["a" * 100])
    monkeypatch.setattr(get_settings(), "log_container_daily_max_bytes", 150)
    r = upload(cred, DID, today, ["b" * 100])
    assert r.status_code == 429
    assert [d for d in owner.get(f"/api/v1/containers/{cid}/logs/dates").json()["dates"] if d["available"]][0]["truncated"] is True
