import gzip
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import cloudguard_agent as ag  # noqa: E402


class FakeDocker:
    def __init__(self):
        self.lines = []  # (ts_str, stream, msg) in file order

    def logs(self, docker_id, since, tty, cap):
        read = 0
        for ts, stream, msg in self.lines:
            t = ag.parse_ts(ts)
            if t < since:
                continue
            payload = f"{ts} {msg}".encode()
            read += len(payload)
            if read > cap:
                return
            yield stream, payload


def _collector(tmp_path, docker):
    return ag.LogCollector(docker, str(tmp_path))


def _spooled(col):
    out = []
    for base in col.pending():
        meta = json.load(open(os.path.join(col.spool, base + ".json")))
        data = gzip.decompress(open(os.path.join(col.spool, base + ".gz"), "rb").read()).decode()
        out.append((meta, data.splitlines()))
    return out


C = [{"docker_id": "a" * 64, "log_driver": "json-file"}]


def test_parse_ts():
    assert ag.parse_ts("2026-01-02T03:04:05.123456789Z") == (1767323045, 123456789)
    assert ag.parse_ts("2026-01-02T03:04:05Z") == (1767323045, 0)
    assert ag.parse_ts("garbage") is None
    assert ag.ts_iso((1767323045, 5)) == "2026-01-02T03:04:05.000000005Z"


def test_incremental_no_duplicates_and_out_of_order(tmp_path, monkeypatch):
    d = FakeDocker()
    now = ag.utcnow().strftime("%Y-%m-%dT%H:%M:%S")
    d.lines = [(f"{now}.000000002Z", "stdout", "b"), (f"{now}.000000001Z", "stderr", "a")]  # out of order
    col = _collector(tmp_path, d)
    assert col.collect(C, 7) == 2
    # second pass with one new line: only the new line is collected
    d.lines.append((f"{now}.000000003Z", "stdout", "c"))
    assert col.collect(C, 7) == 1
    # a late line with an earlier timestamp inside the overlap window is still captured
    d.lines.append((f"{now}.000000000Z", "stderr", "late"))
    assert col.collect(C, 7) == 1
    msgs = [ln.split(" ", 2)[2] for _, lines in _spooled(col) for ln in lines]
    assert sorted(msgs) == ["a", "b", "c", "late"]


def test_restart_resumes_from_checkpoint(tmp_path):
    d = FakeDocker()
    now = ag.utcnow().strftime("%Y-%m-%dT%H:%M:%S")
    d.lines = [(f"{now}.{i:09d}Z", "stdout", f"m{i}") for i in range(10)]
    _collector(tmp_path, d).collect(C, 7)
    d.lines += [(f"{now}.{i:09d}Z", "stdout", f"m{i}") for i in range(10, 15)]
    col2 = _collector(tmp_path, d)  # new process, same state dir
    assert col2.collect(C, 7) == 5


def test_midnight_rollover_splits_partitions(tmp_path):
    d = FakeDocker()
    today = ag.utcnow().date()
    y = today.fromordinal(today.toordinal() - 1)
    d.lines = [(f"{y}T23:59:59.999999999Z", "stdout", "late"), (f"{today}T00:00:00.000000001Z", "stdout", "early")]
    col = _collector(tmp_path, d)
    col.collect(C, 7)
    by_date = {m["date"]: lines for m, lines in _spooled(col)}
    assert set(by_date) == {str(y), str(today)}
    assert by_date[str(today)][0].endswith("early")


def test_unsupported_driver_skipped_and_old_logs_ignored(tmp_path):
    d = FakeDocker()
    d.lines = [("2000-01-01T00:00:00Z", "stdout", "ancient")]
    col = _collector(tmp_path, d)
    assert col.collect([{"docker_id": "b" * 64, "log_driver": "syslog"}], 7) == 0
    assert col.collect(C, 7) == 0


def test_backpressure_cap_and_long_lines(tmp_path, monkeypatch):
    monkeypatch.setattr(ag, "READ_CAP_PER_CONTAINER", 2000)
    d = FakeDocker()
    now = ag.utcnow().strftime("%Y-%m-%dT%H:%M:%S")
    d.lines = [(f"{now}.{i:09d}Z", "stdout", "x" * 100) for i in range(100)]
    col = _collector(tmp_path, d)
    first = col.collect(C, 7)
    assert 0 < first < 100
    total = first
    for _ in range(20):
        total += col.collect(C, 7)
    assert total == 100
    monkeypatch.setattr(ag, "MAX_LINE", 10)
    d.lines.append((f"{now}.999999999Z", "stdout", "y" * 50))
    col.collect(C, 7)
    assert any("[truncated by cloudguard]" in ln for _, lines in _spooled(col) for ln in lines)


class FakeApi:
    def __init__(self, fail_status=None):
        self.calls, self.fail = [], fail_status

    def call(self, method, path, body=None, raw=None, timeout=30):
        self.calls.append(path)
        if self.fail:
            raise ag.ApiError(self.fail, "x")
        if path.endswith("upload-session"):
            return {"status": "ready", "upload_id": "u1", "upload_path": "/api/v1/agent/logs/upload/u1"}
        return {"status": "completed"}


def test_upload_flow_and_discard_rules(tmp_path):
    d = FakeDocker()
    now = ag.utcnow().strftime("%Y-%m-%dT%H:%M:%S")
    d.lines = [(f"{now}.000000001Z", "stdout", "hi")]
    col = _collector(tmp_path, d)
    col.collect(C, 7)
    api = FakeApi()
    assert col.upload(api, lambda: None) == 1 and col.pending() == []
    assert api.calls[-1].endswith("complete-upload")
    # network failure keeps the chunk for retry
    d.lines.append((f"{now}.000000002Z", "stdout", "again"))
    col.collect(C, 7)
    try:
        col.upload(FakeApi(503), lambda: None)
    except ag.ApiError:
        pass
    assert len(col.pending()) == 1
    # expired date is discarded, not retried forever
    col.upload(FakeApi(410), lambda: None)
    assert col.pending() == []


def test_backoff_grows_and_resets():
    b = ag.Backoff(base=1, cap=10)
    assert b.ready()
    b.fail()
    assert not b.ready()
    b.ok()
    assert b.ready()


def test_metrics_sample_shape():
    m = ag.Metrics()
    m.cpu()
    s = m.sample()
    assert {"ts", "mem_total", "load1", "uptime_seconds", "disks", "interfaces"} <= set(s)
    assert 0 <= s["mem_percent"] <= 100


def test_rate_limited_chunk_is_kept_for_retry(tmp_path):
    d = FakeDocker()
    now = ag.utcnow().strftime("%Y-%m-%dT%H:%M:%S")
    d.lines = [(f"{now}.000000001Z", "stdout", "hi")]
    col = _collector(tmp_path, d)
    col.collect(C, 7)

    class Limited(FakeApi):
        def call(self, method, path, body=None, raw=None, timeout=30):
            raise ag.ApiError(429, "Too many requests. Please wait and try again.")

    try:
        col.upload(Limited(), lambda: None)
    except ag.ApiError:
        pass
    assert len(col.pending()) == 1  # request rate limit: retried later
    col.upload(FakeApi(429), lambda: None)
    assert col.pending() == []  # daily volume limit: dropped


def test_log_interval_scales_with_containers():
    a = ag.Agent.__new__(ag.Agent)
    a.containers = [{"state": "running"}] * 20
    assert a.log_interval() == 10
    a.containers = [{"state": "running"}] * 150
    assert a.log_interval() == 30
    a.containers = [{"state": "running"}] * 1000
    assert a.log_interval() == 60


def test_api_reuses_one_connection_and_survives_server_close():
    import http.server
    import threading

    seen = []

    class H(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_POST(self):
            n = int(self.headers.get("content-length", 0))
            body = json.loads(self.rfile.read(n) or b"{}")
            seen.append((self.client_address[1], self.path, self.headers.get("authorization")))
            status = 422 if body.get("bad") else 200
            out = json.dumps({"detail": "nope"} if status == 422 else {"ok": True}).encode()
            self.send_response(status)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)
            if self.path == "/bye":
                self.close_connection = True  # server ends the keep-alive connection after this response

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        os.environ["NO_PROXY"] = os.environ["no_proxy"] = "127.0.0.1,localhost"
        api = ag.Api(f"http://127.0.0.1:{srv.server_address[1]}", "cga_x")
        for _ in range(5):
            assert api.call("POST", "/api/v1/agent/heartbeat", {"a": 1}) == {"ok": True}
        assert api.connections == 1 and len({p for p, _, _ in seen}) == 1
        assert seen[0][1] == "/api/v1/agent/heartbeat" and seen[0][2] == "Bearer cga_x"
        try:
            api.call("POST", "/x", {"bad": True})
            raise AssertionError("expected ApiError")
        except ag.ApiError as e:
            assert e.status == 422 and e.detail == "nope"
        api.call("POST", "/bye", {})  # server closes the connection without telling the client first
        import time as _t
        _t.sleep(0.2)
        assert api.call("POST", "/y", {}) == {"ok": True}
        assert api.connections == 2
    finally:
        srv.shutdown()


class _Proc:
    def __init__(self, out, code=0, err=""):
        self.stdout, self.returncode, self.stderr = out, code, err


def test_mongodb_check_keeps_password_off_argv(monkeypatch, tmp_path):
    pw = tmp_path / "pw"
    pw.write_text("s3cret\n")
    seen = {}

    def run(args, **kw):
        seen["args"] = args
        seen["js"] = open(args[-1]).read()
        return _Proc('{"connections": 7, "ops_total": 100, "role": "standalone", "version": "7.0.5", "resident_mb": 120}\n')

    monkeypatch.setattr(ag.shutil, "which", lambda x: "/usr/bin/mongosh")
    monkeypatch.setattr(ag.subprocess, "run", run)
    svc = {"kind": "mongodb", "name": "m", "user": "cg", "password_file": str(pw), "host": "10.0.0.5"}
    s = ag.Services([svc])
    first = s.sample()[0]
    assert first["ok"] and first["data"]["connections"] == 7 and first["data"]["role"] == "standalone"
    assert "s3cret" not in " ".join(seen["args"]) and "s3cret" in seen["js"] and "10.0.0.5:27017" in seen["js"]


def test_mssql_check_parses_sqlcmd_row(monkeypatch, tmp_path):
    pw = tmp_path / "pw"
    pw.write_text("Pa55")
    seen = {}

    def run(args, **kw):
        seen["args"], seen["env"] = args, kw["env"]
        return _Proc("12|5000|0|0|3000|99.50|2|1|0|1048576|3600|16.0.4135.4\n")

    monkeypatch.setattr(ag.shutil, "which", lambda x: "/usr/bin/sqlcmd")
    monkeypatch.setattr(ag.subprocess, "run", run)
    d = ag.check_mssql({"kind": "mssql", "user": "cg", "password_file": str(pw), "port": 1433})
    assert d["user_connections"] == 12 and d["buffer_cache_hit_percent"] == 99.5 and d["version"] == "16.0.4135.4"
    assert "Pa55" not in " ".join(seen["args"]) and seen["env"]["SQLCMDPASSWORD"] == "Pa55" and "-C" in seen["args"]


def test_rabbitmq_check_reads_management_api(monkeypatch):
    data = {
        "/api/overview": {"rabbitmq_version": "3.13.1", "queue_totals": {"messages_ready": 40, "messages_unacknowledged": 2},
                          "message_stats": {"publish_details": {"rate": 5.5}}, "object_totals": {"consumers": 3, "connections": 4, "channels": 4}},
        "/api/queues": [{"name": "orders", "messages": 40, "consumers": 0}, {"name": "mail", "messages": 0, "consumers": 1}],
        "/api/nodes": [{"name": "rabbit@a", "mem_alarm": False, "disk_free_alarm": False, "mem_used": 1000, "running": True}],
    }

    class R:
        def __init__(self, body):
            self.body = body

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, n):
            return json.dumps(self.body).encode()

    def urlopen(req, timeout):
        assert req.headers["Authorization"].startswith("Basic ")
        return R(data[req.full_url.split("15672")[1].split("?")[0]])

    monkeypatch.setattr(ag.urllib.request, "urlopen", urlopen)
    d = ag.check_rabbitmq({"kind": "rabbitmq", "user": "cg"})
    assert d["messages_ready"] == 40 and d["queues"] == 2 and d["queues_without_consumers"] == 1 and d["biggest_queue"] == "orders"
    assert d["alarms"] == 0 and d["version"] == "3.13.1"


def test_container_option_resolves_container_ip(monkeypatch):
    class D:
        def get(self, path):
            assert path == "/containers/postgres/json"
            return {"NetworkSettings": {"Networks": {"app_default": {"IPAddress": "172.18.0.4"}}}}

    monkeypatch.setattr(ag, "Docker", D)
    assert ag._host({"container": "/postgres"}) == "172.18.0.4"
    assert ag._host({"host": "db.internal"}) == "db.internal"


def test_daily_quota_stops_reading_that_container_until_tomorrow(tmp_path):
    d = FakeDocker()
    now = ag.utcnow().strftime("%Y-%m-%dT%H:%M:%S")
    d.lines = [(f"{now}.000000001Z", "stdout", "hi")]
    col = _collector(tmp_path, d)
    col.collect(C, 7)

    class OverQuota(FakeApi):
        def call(self, method, path, body=None, raw=None, timeout=30):
            raise ag.ApiError(429, "Daily log volume limit reached for this container; lines are being dropped")

    col.upload(OverQuota(), lambda: None)
    assert col.pending() == [] and col.over_quota
    reads = []
    d.logs = lambda *a: reads.append(a) or iter(())
    assert col.collect(C, 7) == 0 and reads == []  # not read again today


def test_slow_container_is_skipped_and_stuck_backlog_moves_on(tmp_path, monkeypatch):
    calls = []

    class Slow:
        def logs(self, did, since, tty, cap):
            calls.append(since)
            raise TimeoutError()
            yield  # pragma: no cover

    col = _collector(tmp_path, Slow())
    col.collect(C, 7)
    assert len(calls) == 1
    col.collect(C, 7)
    assert len(calls) == 1  # skipped while marked slow
    for _ in range(2):
        col.slow_until.clear()
        col.collect(C, 7)
    # third timed-out read without progress: the checkpoint jumps to now instead of retrying the same backlog forever
    assert col.ckpt[C[0]["docker_id"]]["ts"][0] >= int(ag.time.time()) - ag.OVERLAP_SECONDS - 2


def test_log_cycle_budget_resumes_where_it_stopped(tmp_path, monkeypatch):
    seen = []

    class Rec:
        def logs(self, did, since, tty, cap):
            seen.append(did)
            return iter(())

    cs = [{"docker_id": str(i) * 64, "log_driver": "json-file"} for i in range(4)]
    col = _collector(tmp_path, Rec())
    clock = iter([0, 0, 0, 100, 100, 100, 100, 100, 100, 100] + [200] * 50)
    monkeypatch.setattr(ag.time, "monotonic", lambda: next(clock))
    col.collect(cs, 7)
    assert seen and len(seen) < 4
    first = len(seen)
    monkeypatch.setattr(ag.time, "monotonic", lambda: 0)
    col.collect(cs, 7)
    assert seen[first] == cs[first]["docker_id"]  # the next cycle starts with the first container left out


def test_heartbeat_runs_while_main_loop_is_busy(monkeypatch):
    a = ag.Agent.__new__(ag.Agent)
    beats = []
    a.fatal, a.interval = None, 1
    a.queue = ag.collections.deque()
    a.bo = {k: ag.Backoff() for k in ("hb", "metrics")}
    a.last_ok = None

    class M:
        def sample(self):
            return {}
    a.metrics = M()
    a.heartbeat = lambda: beats.append(1) or (setattr(a, "fatal", 0) if len(beats) >= 2 else None)
    a.send_metrics = lambda: None
    monkeypatch.setattr(ag.time, "sleep", lambda s: None)
    t = ag.threading.Thread(target=a._pulse, daemon=True)
    t.start()
    t.join(5)
    assert len(beats) >= 2 and not t.is_alive()


def test_heartbeat_backoff_stays_short():
    b = ag.Backoff(base=2.0, cap=15.0)
    for _ in range(20):
        b.fail()
    assert b.until - ag.time.monotonic() <= 15 * 1.5 + 0.1
