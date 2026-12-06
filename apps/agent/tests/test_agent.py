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
