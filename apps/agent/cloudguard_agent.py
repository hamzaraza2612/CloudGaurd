#!/usr/bin/env python3
"""CloudGuard Linux agent (stdlib only).

Collects host metrics, Docker container inventory and container logs, and pushes them outbound over HTTPS.
It never accepts or executes commands from the control plane; server responses only carry configuration.

Usage:
  cloudguard-agent enroll --url https://cloudguard.example.com --token cge_xxx [--name NAME]
  cloudguard-agent run
  cloudguard-agent status
"""

from __future__ import annotations

import argparse
import collections
import gzip
import hashlib
import http.client
import json
import logging
import os
import platform
import random
import shutil
import socket
import ssl
import struct
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone

UTC = timezone.utc

VERSION = "0.2.0"
CONFIG_PATH = os.environ.get("CLOUDGUARD_CONFIG", "/etc/cloudguard/agent.json")
STATE_DIR = os.environ.get("CLOUDGUARD_STATE_DIR", "/var/lib/cloudguard-agent")
DOCKER_SOCK = os.environ.get("CLOUDGUARD_DOCKER_SOCK", "/var/run/docker.sock")
REAL_FS = {"ext2", "ext3", "ext4", "xfs", "btrfs", "zfs", "vfat", "f2fs", "jfs", "reiserfs", "ntfs", "exfat"}
SUPPORTED_DRIVERS = {"json-file", "local", "journald"}
MAX_LINE = 16 * 1024
READ_CAP_PER_CONTAINER = 4 * 1024 * 1024  # bytes per collection cycle (backpressure)
CHUNK_TARGET = 1024 * 1024  # uncompressed bytes per chunk
SPOOL_MAX_BYTES = 200 * 1024 * 1024
METRIC_QUEUE_MAX = 360
OVERLAP_SECONDS = 5

log = logging.getLogger("cloudguard-agent")


# ---------------------------------------------------------------- helpers
def utcnow() -> datetime:
    return datetime.now(UTC)


def atomic_write(path: str, data: bytes, mode: int = 0o600) -> None:
    tmp = f"{path}.tmp-{os.getpid()}"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def parse_ts(s: str) -> tuple[int, int] | None:
    """RFC3339Nano 'YYYY-MM-DDTHH:MM:SS[.fffffffff]Z' -> (unix seconds, nanoseconds)."""
    try:
        if not s.endswith("Z"):
            return None
        base, _, frac = s[:-1].partition(".")
        dt = datetime.strptime(base, "%Y-%m-%dT%H:%M:%S").replace(tzinfo=UTC)
        return int(dt.timestamp()), int((frac + "000000000")[:9]) if frac else 0
    except ValueError:
        return None


def ts_date(t: tuple[int, int]) -> str:
    return datetime.fromtimestamp(t[0], UTC).date().isoformat()


def ts_iso(t: tuple[int, int]) -> str:
    return datetime.fromtimestamp(t[0], UTC).strftime("%Y-%m-%dT%H:%M:%S") + f".{t[1]:09d}Z"


class Backoff:
    def __init__(self, base=2.0, cap=300.0):
        self.base, self.cap, self.n, self.until = base, cap, 0, 0.0

    def ready(self) -> bool:
        return time.monotonic() >= self.until

    def fail(self, minimum: float = 0) -> None:
        self.n += 1
        delay = min(self.cap, self.base * 2 ** min(self.n, 10)) * random.uniform(0.5, 1.5)
        self.until = time.monotonic() + max(delay, minimum)

    def ok(self) -> None:
        self.n, self.until = 0, 0.0


# ---------------------------------------------------------------- API client
class ApiError(Exception):
    def __init__(self, status: int, detail: str = ""):
        super().__init__(f"HTTP {status}: {detail}")
        self.status, self.detail = status, detail


class Api:
    def __init__(self, url: str, credential: str | None = None, ca_file: str | None = None):
        self.url = url.rstrip("/")
        self.credential = credential
        self.ctx = ssl.create_default_context(cafile=ca_file) if ca_file else ssl.create_default_context()
        if self.url.startswith("http://"):
            log.warning("API URL is not HTTPS; use only for local testing")

    def call(self, method: str, path: str, body=None, raw: bytes | None = None, timeout: float = 30) -> dict:
        headers = {"user-agent": f"cloudguard-agent/{VERSION}"}
        data = None
        if raw is not None:
            data, headers["content-type"] = raw, "application/gzip"
        elif body is not None:
            data, headers["content-type"] = json.dumps(body, default=str).encode(), "application/json"
        if self.credential:
            headers["authorization"] = f"Bearer {self.credential}"
        req = urllib.request.Request(self.url + path, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=self.ctx if self.url.startswith("https") else None) as r:
                out = r.read()
                return json.loads(out) if out else {}
        except urllib.error.HTTPError as e:
            try:
                detail = json.loads(e.read()).get("detail", "")
            except Exception:
                detail = ""
            raise ApiError(e.code, str(detail)[:300]) from None


# ---------------------------------------------------------------- Docker (unix socket)
class UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, path: str, timeout: float = 30):
        super().__init__("localhost", timeout=timeout)
        self.path = path

    def connect(self):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(self.timeout)
        s.connect(self.path)
        self.sock = s


class Docker:
    def __init__(self, sock: str = DOCKER_SOCK):
        self.sock = sock

    def _req(self, path: str, timeout: float = 15):
        c = UnixHTTPConnection(self.sock, timeout)
        c.request("GET", path, headers={"host": "docker"})
        r = c.getresponse()
        return c, r

    def get(self, path: str):
        c, r = self._req(path)
        try:
            body = r.read()
            if r.status >= 400:
                raise RuntimeError(f"docker API {r.status}")
            return json.loads(body)
        finally:
            c.close()

    def available(self) -> tuple[bool, str | None, str | None]:
        if not os.path.exists(self.sock):
            return False, None, "Docker socket not found"
        try:
            v = self.get("/version")
            return True, v.get("Version"), None
        except PermissionError:
            return False, None, "Permission denied on Docker socket (agent user must be in the docker group)"
        except Exception as e:
            return False, None, f"Docker unavailable: {type(e).__name__}"

    def containers(self) -> list[dict]:
        out = []
        for c in self.get("/containers/json?all=1"):
            try:
                ins = self.get(f"/containers/{c['Id']}/json")
            except Exception:
                continue
            st = ins.get("State", {})
            tdef = lambda v: None if not v or v.startswith("0001-") else v  # noqa: E731
            out.append({
                "docker_id": c["Id"], "name": (ins.get("Name") or c["Names"][0]).lstrip("/"), "image": c.get("Image"),
                "state": st.get("Status", c.get("State", "unknown")), "status": c.get("Status"), "created_at": tdef(ins.get("Created")),
                "started_at": tdef(st.get("StartedAt")), "finished_at": tdef(st.get("FinishedAt")), "restart_count": ins.get("RestartCount"),
                "exit_code": st.get("ExitCode"), "log_driver": (ins.get("HostConfig") or {}).get("LogConfig", {}).get("Type"),
                "labels": dict(list(((ins.get("Config") or {}).get("Labels") or {}).items())[:50]),
                "_tty": bool((ins.get("Config") or {}).get("Tty")),
            })
        return out

    def logs(self, docker_id: str, since: tuple[int, int], tty: bool, cap: int):
        """Yields (stream, raw_line_bytes) incrementally, reading at most `cap` bytes."""
        q = urllib.parse.urlencode({"stdout": 1, "stderr": 1, "timestamps": 1, "follow": 0, "since": f"{since[0]}.{since[1]:09d}"})
        c, r = self._req(f"/containers/{docker_id}/logs?{q}", timeout=30)
        try:
            if r.status >= 400:
                raise RuntimeError(f"docker logs API {r.status}")
            read = 0
            if tty:
                buf = b""
                while read < cap:
                    part = r.read(65536)
                    if not part:
                        break
                    read += len(part)
                    buf += part
                    *lines, buf = buf.split(b"\n")
                    for ln in lines:
                        yield "stdout", ln
                if buf and read < cap:
                    yield "stdout", buf
                return
            while read < cap:
                hdr = r.read(8)
                if len(hdr) < 8:
                    break
                stype, size = hdr[0], struct.unpack(">I", hdr[4:8])[0]
                payload = r.read(size)
                read += 8 + size
                yield ("stderr" if stype == 2 else "stdout"), payload.rstrip(b"\n")
        finally:
            c.close()


# ---------------------------------------------------------------- metrics
class Metrics:
    def __init__(self):
        self.prev_cpu = None
        self.prev_net = None

    @staticmethod
    def _read(path: str) -> str:
        with open(path) as f:
            return f.read()

    def cpu(self) -> float | None:
        vals = [int(x) for x in self._read("/proc/stat").splitlines()[0].split()[1:]]
        idle, total = vals[3] + (vals[4] if len(vals) > 4 else 0), sum(vals[:8])
        prev, self.prev_cpu = self.prev_cpu, (idle, total)
        if prev is None or total == prev[1]:
            return None
        return round(100.0 * (1 - (idle - prev[0]) / (total - prev[1])), 2)

    def mem(self) -> dict:
        info = {}
        for ln in self._read("/proc/meminfo").splitlines():
            k, v = ln.split(":", 1)
            info[k] = int(v.split()[0]) * 1024
        total, avail = info.get("MemTotal", 0), info.get("MemAvailable", info.get("MemFree", 0))
        st, sf = info.get("SwapTotal", 0), info.get("SwapFree", 0)
        return {"mem_total": total, "mem_available": avail, "mem_used": total - avail, "mem_percent": round(100 * (total - avail) / total, 2) if total else None,
                "swap_percent": round(100 * (st - sf) / st, 2) if st else 0.0}

    def disks(self) -> list[dict]:
        out, seen = [], set()
        root = os.environ.get("CLOUDGUARD_HOST_ROOT", "")
        for ln in self._read("/proc/mounts").splitlines():
            dev, mnt, fstype = ln.split()[:3]
            if fstype not in REAL_FS or dev in seen or mnt.startswith(("/snap", "/var/lib/docker")):
                continue
            seen.add(dev)
            try:
                st = os.statvfs(root + mnt if root else mnt)
            except OSError:
                continue
            total = st.f_blocks * st.f_frsize
            used = total - st.f_bfree * st.f_frsize
            avail_total = used + st.f_bavail * st.f_frsize
            if total:
                out.append({"mount": mnt, "fstype": fstype, "total": total, "used": used, "percent": round(100 * used / avail_total, 2) if avail_total else 0})
        return out[:64]

    def net(self) -> tuple[list[dict], float | None, float | None]:
        ifaces = []
        for ln in self._read("/proc/net/dev").splitlines()[2:]:
            name, rest = ln.split(":", 1)
            name, f = name.strip(), rest.split()
            if name.startswith(("veth", "br-")):
                continue
            try:
                up = self._read(f"/sys/class/net/{name}/operstate").strip() in ("up", "unknown")
            except OSError:
                up = True
            ifaces.append({"name": name[:64], "up": up, "rx_bytes": int(f[0]), "tx_bytes": int(f[8])})
        now = time.monotonic()
        rx = sum(i["rx_bytes"] for i in ifaces if i["name"] != "lo")
        tx = sum(i["tx_bytes"] for i in ifaces if i["name"] != "lo")
        prev, self.prev_net = self.prev_net, (now, rx, tx)
        if prev is None or now <= prev[0] or rx < prev[1] or tx < prev[2]:
            return ifaces[:64], None, None
        dt = now - prev[0]
        return ifaces[:64], round((rx - prev[1]) / dt, 1), round((tx - prev[2]) / dt, 1)

    def sample(self) -> dict:
        load = os.getloadavg()
        ifaces, rx, tx = self.net()
        return {"ts": utcnow().isoformat(), "cpu_percent": self.cpu(), **self.mem(), "load1": round(load[0], 2), "load5": round(load[1], 2),
                "load15": round(load[2], 2), "uptime_seconds": int(float(self._read("/proc/uptime").split()[0])), "disks": self.disks(),
                "interfaces": ifaces, "net_rx_rate": rx, "net_tx_rate": tx}


def host_info() -> dict:
    osr = {}
    for p in ("/etc/os-release", "/usr/lib/os-release"):
        try:
            for ln in open(p):
                if "=" in ln:
                    k, v = ln.rstrip().split("=", 1)
                    osr[k] = v.strip('"')
            break
        except OSError:
            continue
    ips = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("192.0.2.1", 9))  # no packet is sent for UDP connect
        ips.append(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    return {"hostname": socket.gethostname()[:255], "os_name": osr.get("NAME", platform.system()), "os_version": osr.get("VERSION_ID", ""),
            "kernel": platform.release()[:120], "arch": platform.machine(), "agent_version": VERSION, "ip_addresses": ips}


# ---------------------------------------------------------------- log collection
class LogCollector:
    """Incremental Docker log reader with durable checkpoints and an on-disk bounded spool."""

    def __init__(self, docker: Docker, state_dir: str):
        self.docker = docker
        self.spool = os.path.join(state_dir, "spool")
        self.ckpt_path = os.path.join(state_dir, "checkpoints.json")
        os.makedirs(self.spool, mode=0o700, exist_ok=True)
        try:
            self.ckpt = json.load(open(self.ckpt_path))
        except (OSError, ValueError):
            self.ckpt = {}
        self.dropped = False

    def _save_ckpt(self) -> None:
        atomic_write(self.ckpt_path, json.dumps(self.ckpt).encode())

    def _spool_size(self) -> int:
        return sum(os.path.getsize(os.path.join(self.spool, f)) for f in os.listdir(self.spool))

    def _enforce_spool_cap(self) -> None:
        files = sorted((f for f in os.listdir(self.spool) if f.endswith(".gz")), key=lambda f: os.path.getmtime(os.path.join(self.spool, f)))
        while files and self._spool_size() > SPOOL_MAX_BYTES:
            f = files.pop(0)
            for ext in (".gz", ".json"):
                try:
                    os.unlink(os.path.join(self.spool, f[:-3] + ext))
                except OSError:
                    pass
            self.dropped = True
            log.warning("log spool full; dropped oldest chunk")

    def _write_chunk(self, docker_id: str, day: str, lines: list[str], first, last) -> None:
        raw = ("\n".join(lines) + "\n").encode()
        gz = gzip.compress(raw, 6)
        cid = uuid.uuid4().hex
        base = os.path.join(self.spool, f"{int(time.time() * 1000):015d}_{docker_id[:16]}_{day}_{cid}")
        meta = {"docker_id": docker_id, "date": day, "chunk_id": cid, "compressed_size": len(gz), "uncompressed_size": len(raw), "line_count": len(lines),
                "sha256": hashlib.sha256(gz).hexdigest(), "first_ts": ts_iso(first), "last_ts": ts_iso(last), "truncated": self.dropped}
        atomic_write(base + ".gz", gz)
        atomic_write(base + ".json", json.dumps(meta).encode())  # .json written last marks the chunk complete
        self.dropped = False

    def collect(self, containers: list[dict], retention_days: int) -> int:
        total = 0
        horizon = utcnow().replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=retention_days - 1)
        live = {c["docker_id"] for c in containers}
        for did in list(self.ckpt):
            if did not in live:
                del self.ckpt[did]
        for c in containers:
            if (c.get("log_driver") or "json-file") not in SUPPORTED_DRIVERS:
                continue
            did = c["docker_id"]
            ck = self.ckpt.get(did) or {"ts": [int(horizon.timestamp()), 0], "recent": []}
            max_ts = tuple(ck["ts"])
            # Re-read an overlap window: stdout/stderr lines can be written slightly out of timestamp order.
            since = (max(max_ts[0] - OVERLAP_SECONDS, int(horizon.timestamp())), max_ts[1])
            recent = {(r[0], r[1], r[2]) for r in ck.get("recent", [])}
            groups: dict[str, list] = collections.OrderedDict()  # day -> [lines, first, last, size]
            new_bytes = 0
            try:
                # cap on new bytes per cycle (backpressure); the raw read cap also covers the re-read overlap
                for stream, payload in self.docker.logs(did, since, c.get("_tty", False), READ_CAP_PER_CONTAINER * 8):
                    if new_bytes >= READ_CAP_PER_CONTAINER:
                        break
                    text = payload.decode("utf-8", errors="replace")
                    tss, _, msg = text.partition(" ")
                    t = parse_ts(tss)
                    if t is None:
                        continue
                    key = (t[0], t[1], hashlib.sha1(payload).hexdigest()[:16])
                    if key in recent:
                        continue  # already collected
                    recent.add(key)
                    new_bytes += len(payload)
                    if t > max_ts:
                        max_ts = t
                    if len(msg) > MAX_LINE:
                        msg = msg[:MAX_LINE] + " [truncated by cloudguard]"
                    msg = msg.replace("\r", "")
                    day = ts_date(t)
                    g = groups.setdefault(day, [[], t, t, 0])
                    line = f"{ts_iso(t)} {stream} {msg}"
                    g[0].append(line)
                    g[1], g[2] = min(g[1], t), max(g[2], t)
                    g[3] += len(line) + 1
                    total += 1
                    if g[3] >= CHUNK_TARGET:
                        self._write_chunk(did, day, g[0], g[1], g[2])
                        del groups[day]
            except Exception as e:
                log.warning("log read failed", extra={"container": did[:12], "error": type(e).__name__})
            for day, (lines, first, last, _) in groups.items():
                if lines:
                    self._write_chunk(did, day, lines, first, last)
            keep = sorted(k for k in recent if k[0] >= max_ts[0] - OVERLAP_SECONDS - 1)[-20000:]
            self.ckpt[did] = {"ts": list(max_ts), "recent": [list(k) for k in keep]}
            self._save_ckpt()  # checkpoint only after chunks are durably spooled
        self._enforce_spool_cap()
        return total

    def pending(self) -> list[str]:
        return sorted(f[:-5] for f in os.listdir(self.spool) if f.endswith(".json"))

    def upload(self, api: Api, on_unknown_container) -> int:
        sent = 0
        for base in self.pending()[:200]:
            path = os.path.join(self.spool, base)
            try:
                meta = json.load(open(path + ".json"))
                data = open(path + ".gz", "rb").read()
            except (OSError, ValueError):
                self._drop(path)
                continue
            try:
                r = api.call("POST", "/api/v1/agent/logs/upload-session", meta)
                if r.get("status") == "ready":
                    api.call("PUT", r["upload_path"], raw=data, timeout=120)
                    api.call("POST", "/api/v1/agent/logs/complete-upload", {"upload_id": r["upload_id"]})
                self._drop(path)
                sent += 1
            except ApiError as e:
                if e.status in (403, 410, 413, 422, 429, 400):
                    # disabled, expired, too large, unsupported, over quota or invalid: never retry this chunk
                    log.info("log chunk discarded", extra={"status": e.status, "detail": e.detail})
                    self._drop(path)
                    continue
                if e.status == 404:
                    on_unknown_container()
                raise
        return sent

    def _drop(self, path: str) -> None:
        for ext in (".json", ".gz"):
            try:
                os.unlink(path + ext)
            except OSError:
                pass


# ---------------------------------------------------------------- main loop
# ---------------------------------------------------------------- local services (mysql, postgres, redis, nginx)
SERVICE_TIMEOUT = 8
MYSQL_VARS = ("Threads_connected", "Threads_running", "Questions", "Slow_queries", "Aborted_connects", "Uptime", "Innodb_buffer_pool_reads",
              "Innodb_buffer_pool_read_requests", "Max_used_connections", "Bytes_received", "Bytes_sent")
PG_SQL = (
    "select json_build_object("
    "'connections', (select count(*) from pg_stat_activity),"
    "'active', (select count(*) from pg_stat_activity where state = 'active'),"
    "'max_connections', current_setting('max_connections')::int,"
    "'xact_commit', (select sum(xact_commit) from pg_stat_database),"
    "'xact_rollback', (select sum(xact_rollback) from pg_stat_database),"
    "'blks_hit', (select sum(blks_hit) from pg_stat_database),"
    "'blks_read', (select sum(blks_read) from pg_stat_database),"
    "'deadlocks', (select sum(deadlocks) from pg_stat_database),"
    "'db_size_bytes', (select sum(pg_database_size(datname)) from pg_database where datallowconn),"
    "'longest_query_seconds', (select coalesce(max(extract(epoch from now() - query_start)), 0) from pg_stat_activity where state = 'active' and pid <> pg_backend_pid()),"
    "'is_replica', pg_is_in_recovery(),"
    "'version', current_setting('server_version'))"
)


def _secret(svc: dict) -> str | None:
    if svc.get("password_file"):
        with open(svc["password_file"]) as f:
            return f.read().strip()
    return svc.get("password")


def _num(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        try:
            return float(v)
        except (TypeError, ValueError):
            return v


def check_redis(svc: dict) -> dict:
    host, port = svc.get("host", "127.0.0.1"), int(svc.get("port", 6379))
    with socket.create_connection((host, port), timeout=SERVICE_TIMEOUT) as sk:
        f = sk.makefile("rb")

        def cmd(*args):
            sk.sendall(b"*%d\r\n" % len(args) + b"".join(b"$%d\r\n%s\r\n" % (len(a.encode()), a.encode()) for a in args))
            line = f.readline()
            if line[:1] == b"-":
                raise ValueError(line[1:].decode(errors="replace").strip())
            if line[:1] == b"$":
                n = int(line[1:])
                return f.read(n + 2)[:-2].decode(errors="replace") if n >= 0 else ""
            return line[1:].decode(errors="replace").strip()

        pw = _secret(svc)
        if pw:
            cmd("AUTH", *( [svc["user"], pw] if svc.get("user") else [pw] ))
        info = {}
        for ln in cmd("INFO").splitlines():
            if ":" in ln and not ln.startswith("#"):
                k, v = ln.split(":", 1)
                info[k] = v
    hits, misses = int(info.get("keyspace_hits", 0)), int(info.get("keyspace_misses", 0))
    keys = 0
    for k, v in info.items():
        if k.startswith("db") and "keys=" in v:
            keys += int(v.split("keys=")[1].split(",")[0])
    return {"connected_clients": _num(info.get("connected_clients")), "used_memory_bytes": _num(info.get("used_memory")),
            "maxmemory_bytes": _num(info.get("maxmemory")), "mem_fragmentation_ratio": _num(info.get("mem_fragmentation_ratio")),
            "ops_per_sec": _num(info.get("instantaneous_ops_per_sec")), "hit_rate_percent": round(100 * hits / (hits + misses), 2) if hits + misses else None,
            "evicted_keys": _num(info.get("evicted_keys")), "rejected_connections": _num(info.get("rejected_connections")), "keys": keys,
            "role": info.get("role"), "uptime_seconds": _num(info.get("uptime_in_seconds")), "version": info.get("redis_version")}


def check_nginx(svc: dict) -> dict:
    url = svc.get("url", "http://127.0.0.1/nginx_status")
    with urllib.request.urlopen(url, timeout=SERVICE_TIMEOUT) as r:
        text = r.read(65536).decode(errors="replace")
    lines = text.split("\n")
    active = int(lines[0].split(":")[1])
    accepts, handled, requests = (int(x) for x in lines[2].split())
    parts = lines[3].split()
    return {"active_connections": active, "accepts": accepts, "handled": handled, "requests": requests,
            "reading": int(parts[1]), "writing": int(parts[3]), "waiting": int(parts[5]), "dropped": accepts - handled}


def check_mysql(svc: dict) -> dict:
    exe = shutil.which("mysql") or shutil.which("mariadb")
    if not exe:
        raise ValueError("mysql client not installed (apt install default-mysql-client)")
    with tempfile.NamedTemporaryFile("w", prefix="cg-my-", suffix=".cnf", delete=True) as cnf:
        os.chmod(cnf.name, 0o600)
        cnf.write("[client]\n")
        cnf.write(f"user={svc.get('user', 'cloudguard')}\n")
        pw = _secret(svc)
        if pw:
            cnf.write(f"password={pw}\n")
        cnf.flush()
        sql = ("SHOW GLOBAL STATUS WHERE Variable_name IN (%s); SHOW GLOBAL VARIABLES WHERE Variable_name IN ('max_connections','version')"
               % ",".join("'%s'" % v for v in MYSQL_VARS))
        args = [exe, f"--defaults-extra-file={cnf.name}", "-h", svc.get("host", "127.0.0.1"), "-P", str(svc.get("port", 3306)), "-N", "-B", "-e", sql]
        if svc.get("socket"):
            args[3:7] = ["-S", svc["socket"]]
        p = subprocess.run(args, capture_output=True, text=True, timeout=SERVICE_TIMEOUT)
    if p.returncode != 0:
        raise ValueError(p.stderr.strip().splitlines()[-1][:300] if p.stderr.strip() else f"mysql exited {p.returncode}")
    v = dict(ln.split("\t", 1) for ln in p.stdout.splitlines() if "\t" in ln)
    reads, req = int(v.get("Innodb_buffer_pool_reads", 0)), int(v.get("Innodb_buffer_pool_read_requests", 0))
    return {"connections": _num(v.get("Threads_connected")), "running_threads": _num(v.get("Threads_running")), "max_connections": _num(v.get("max_connections")),
            "questions": _num(v.get("Questions")), "slow_queries": _num(v.get("Slow_queries")), "aborted_connects": _num(v.get("Aborted_connects")),
            "buffer_pool_hit_percent": round(100 * (1 - reads / req), 2) if req else None, "uptime_seconds": _num(v.get("Uptime")), "version": v.get("version")}


def check_postgres(svc: dict) -> dict:
    exe = shutil.which("psql")
    if not exe:
        raise ValueError("psql client not installed (apt install postgresql-client)")
    env = {**os.environ, "PGCONNECT_TIMEOUT": str(SERVICE_TIMEOUT)}
    pw = _secret(svc)
    if pw:
        env["PGPASSWORD"] = pw
    dsn = svc.get("dsn") or f"host={svc.get('host', '127.0.0.1')} port={svc.get('port', 5432)} dbname={svc.get('dbname', 'postgres')} user={svc.get('user', 'cloudguard')}"
    p = subprocess.run([exe, dsn, "-X", "-A", "-t", "-c", PG_SQL], capture_output=True, text=True, timeout=SERVICE_TIMEOUT + 2, env=env)
    if p.returncode != 0:
        raise ValueError(p.stderr.strip().splitlines()[-1][:300] if p.stderr.strip() else f"psql exited {p.returncode}")
    d = json.loads(p.stdout.strip())
    hit, read = float(d.get("blks_hit") or 0), float(d.get("blks_read") or 0)
    d["cache_hit_percent"] = round(100 * hit / (hit + read), 2) if hit + read else None
    return {k: (v if isinstance(v, bool) or k == "version" else _num(v)) for k, v in d.items()}


CHECKS = {"redis": check_redis, "nginx": check_nginx, "mysql": check_mysql, "postgres": check_postgres}
RATES = {"nginx": {"requests": "requests_per_sec"}, "mysql": {"questions": "queries_per_sec", "slow_queries": "slow_queries_per_min"},
         "postgres": {"xact_commit": "commits_per_sec", "xact_rollback": "rollbacks_per_sec", "deadlocks": "deadlocks_per_min"}}


class Services:
    def __init__(self, configs: list[dict]):
        self.configs = [c for c in configs if c.get("kind") in CHECKS]
        self.prev: dict[tuple, tuple[float, dict]] = {}

    def sample(self) -> list[dict]:
        out = []
        for svc in self.configs:
            name = str(svc.get("name") or svc["kind"])[:120]
            item = {"kind": svc["kind"], "name": name, "ts": utcnow().isoformat(), "ok": True, "error": None, "data": None}
            try:
                data = CHECKS[svc["kind"]](svc)
                now = time.monotonic()
                key = (svc["kind"], name)
                prev = self.prev.get(key)
                for counter, rate in RATES.get(svc["kind"], {}).items():
                    if prev and isinstance(data.get(counter), (int, float)) and isinstance(prev[1].get(counter), (int, float)):
                        dt = now - prev[0]
                        delta = data[counter] - prev[1][counter]
                        if dt > 0 and delta >= 0:
                            data[rate] = round(delta / dt * (60 if rate.endswith("_per_min") else 1), 3)
                self.prev[key] = (now, dict(data))
                item["data"] = {k: v for k, v in data.items() if v is None or isinstance(v, (int, float, str, bool))}
            except Exception as e:  # report every failure as "down" with the reason
                item["ok"], item["error"] = False, f"{type(e).__name__}: {e}"[:500]
            out.append(item)
        return out


class Agent:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.api = Api(cfg["api_url"], cfg["credential"], cfg.get("ca_file"))
        self.metrics = Metrics()
        self.docker = Docker(cfg.get("docker_socket", DOCKER_SOCK))
        self.docker_enabled = cfg.get("docker", True)
        self.queue: collections.deque = collections.deque(maxlen=METRIC_QUEUE_MAX)
        self.interval = int(cfg.get("interval_seconds", 30))
        self.logs_enabled = cfg.get("logs", True)
        self.server_logs_enabled = True
        self.retention = 7
        self.collector = LogCollector(self.docker, cfg.get("state_dir", STATE_DIR)) if self.docker_enabled else None
        self.containers: list[dict] = []
        self.docker_state = (False, None, "Docker monitoring disabled")
        self.services = Services(cfg.get("services", []))
        self.bo = {k: Backoff() for k in ("hb", "metrics", "snap", "logs", "svc")}
        self.due = {"sample": 0.0, "hb": 0.0, "snap": 0.0, "logs": 5.0, "svc": 3.0}
        self.last_ok: str | None = None

    def _apply_config(self, conf: dict) -> None:
        self.interval = max(10, min(300, int(conf.get("interval_seconds", self.interval))))
        self.server_logs_enabled = bool(conf.get("log_collection_enabled", True))
        self.retention = int(conf.get("log_retention_days", 7))

    def _guard(self, name: str, fn) -> None:
        if not self.bo[name].ready():
            return
        try:
            fn()
            self.bo[name].ok()
            self.last_ok = utcnow().isoformat()
        except ApiError as e:
            if e.status == 401:
                log.error("agent credential rejected (revoked or deleted server); stopping")
                sys.exit(3)
            self.bo[name].fail(minimum=300 if e.status in (402, 403) else 0)
            log.warning("api call failed", extra={"task": name, "status": e.status, "detail": e.detail})
        except (OSError, urllib.error.URLError, http.client.HTTPException, ValueError) as e:
            self.bo[name].fail()
            log.warning("network error", extra={"task": name, "error": type(e).__name__})

    def heartbeat(self) -> None:
        ok, ver, err = self.docker_state
        r = self.api.call("POST", "/api/v1/agent/heartbeat", {**host_info(), "queue_size": len(self.queue), "docker_available": ok, "docker_version": ver, "docker_error": err})
        self._apply_config(r.get("config", {}))

    def send_metrics(self) -> None:
        while self.queue:
            batch = list(self.queue)[:100]
            self.api.call("POST", "/api/v1/agent/metrics", {"samples": batch})
            for _ in batch:
                self.queue.popleft()

    def snapshot(self) -> None:
        if self.docker_enabled:
            self.docker_state = self.docker.available()
            self.containers = self.docker.containers() if self.docker_state[0] else []
        body = {"docker_available": self.docker_state[0], "docker_version": self.docker_state[1], "docker_error": self.docker_state[2],
                "containers": [{k: v for k, v in c.items() if not k.startswith("_")} for c in self.containers]}
        self.api.call("POST", "/api/v1/agent/containers/snapshot", body)

    def send_services(self) -> None:
        if self.services.configs:
            self.api.call("POST", "/api/v1/agent/services", {"services": self.services.sample()})

    def logs(self) -> None:
        if not (self.collector and self.logs_enabled and self.server_logs_enabled and self.docker_state[0]):
            return
        self.collector.collect(self.containers, self.retention)
        self.collector.upload(self.api, lambda: self.due.__setitem__("snap", 0))

    def run(self) -> None:
        log.info("agent started", extra={"version": VERSION, "api": self.cfg["api_url"]})
        self.metrics.cpu()
        self.metrics.net()
        start = time.monotonic()
        while True:
            now = time.monotonic() - start
            if now >= self.due["sample"]:
                try:
                    self.queue.append(self.metrics.sample())
                except OSError as e:
                    log.warning("metric collection failed", extra={"error": type(e).__name__})
                self.due["sample"] = now + self.interval
                self._guard("hb", self.heartbeat)
                self._guard("metrics", self.send_metrics)
            if now >= self.due["snap"]:
                self._guard("snap", self.snapshot)
                self.due["snap"] = now + max(30, self.interval)
            if now >= self.due["svc"]:
                self._guard("svc", self.send_services)
                self.due["svc"] = now + max(30, self.interval)
            if now >= self.due["logs"]:
                self._guard("logs", self.logs)
                self.due["logs"] = now + 10
            time.sleep(1)


def load_config() -> dict:
    with open(CONFIG_PATH) as f:
        return json.load(f)


def cmd_enroll(args) -> None:
    info = host_info()
    api = Api(args.url, None, args.ca_file)
    try:
        r = api.call("POST", "/api/v1/agent/enroll", {**info, "token": args.token})
    except ApiError as e:
        sys.exit(f"Enrollment failed: {e.detail or e.status}")
    cfg = {"api_url": args.url.rstrip("/"), "server_id": r["server_id"], "credential": r["credential"], "interval_seconds": r["config"]["interval_seconds"],
           "docker": not args.no_docker, "logs": not args.no_logs, "state_dir": STATE_DIR}
    if args.ca_file:
        cfg["ca_file"] = args.ca_file
    os.makedirs(os.path.dirname(CONFIG_PATH), mode=0o750, exist_ok=True)
    atomic_write(CONFIG_PATH, json.dumps(cfg, indent=2).encode(), 0o600)
    print(f"Enrolled as server {r['server_id']}. Config written to {CONFIG_PATH}")


def cmd_status(_args) -> None:
    cfg = load_config()
    spool = os.path.join(cfg.get("state_dir", STATE_DIR), "spool")
    pending = len([f for f in os.listdir(spool) if f.endswith(".json")]) if os.path.isdir(spool) else 0
    ok, ver, err = Docker(cfg.get("docker_socket", DOCKER_SOCK)).available()
    print(json.dumps({"version": VERSION, "api_url": cfg["api_url"], "server_id": cfg["server_id"], "docker_available": ok, "docker_version": ver,
                      "docker_error": err, "pending_log_chunks": pending}, indent=2))


def cmd_service_add(args) -> None:
    cfg = load_config()
    svc = {"kind": args.kind, "name": args.name or args.kind}
    for k in ("host", "port", "user", "password_file", "url", "dbname", "dsn", "socket"):
        v = getattr(args, k, None)
        if v:
            svc[k] = int(v) if k == "port" else v
    result = Services([svc]).sample()[0]
    print(json.dumps(result, indent=2))
    if not result["ok"] and not args.force:
        sys.exit("check failed; fix the settings or pass --force to save anyway")
    cfg["services"] = [x for x in cfg.get("services", []) if not (x.get("kind") == svc["kind"] and (x.get("name") or x["kind"]) == svc["name"])] + [svc]
    atomic_write(CONFIG_PATH, json.dumps(cfg, indent=2).encode())
    print(f"saved {svc['kind']} '{svc['name']}'. Restart the agent: systemctl restart cloudguard-agent")


def cmd_service_remove(args) -> None:
    cfg = load_config()
    before = len(cfg.get("services", []))
    cfg["services"] = [x for x in cfg.get("services", []) if (x.get("name") or x.get("kind")) != args.name]
    atomic_write(CONFIG_PATH, json.dumps(cfg, indent=2).encode())
    print(f"removed {before - len(cfg['services'])} service(s)")


def cmd_service_test(_args) -> None:
    print(json.dumps(Services(load_config().get("services", [])).sample(), indent=2))


class JsonLog(logging.Formatter):
    def format(self, r):
        d = {"ts": utcnow().isoformat(), "level": r.levelname, "msg": r.getMessage()}
        for k in ("task", "status", "detail", "error", "container", "version", "api"):
            if hasattr(r, k):
                d[k] = getattr(r, k)
        return json.dumps(d)


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="cloudguard-agent")
    sp = ap.add_subparsers(dest="cmd", required=True)
    e = sp.add_parser("enroll")
    e.add_argument("--url", required=True)
    e.add_argument("--token", required=True)
    e.add_argument("--ca-file")
    e.add_argument("--no-docker", action="store_true")
    e.add_argument("--no-logs", action="store_true")
    sp.add_parser("run")
    sp.add_parser("status")
    a = sp.add_parser("service-add", help="add a local mysql/postgres/redis/nginx check")
    a.add_argument("kind", choices=sorted(CHECKS))
    a.add_argument("--name")
    for opt in ("--host", "--port", "--user", "--password-file", "--url", "--dbname", "--dsn", "--socket"):
        a.add_argument(opt)
    a.add_argument("--force", action="store_true")
    r = sp.add_parser("service-remove")
    r.add_argument("name")
    sp.add_parser("service-test")
    sp.add_parser("version")
    args = ap.parse_args(argv)
    h = logging.StreamHandler(sys.stdout)
    h.setFormatter(JsonLog())
    logging.basicConfig(level=logging.INFO, handlers=[h])
    if args.cmd == "enroll":
        cmd_enroll(args)
    elif args.cmd == "run":
        os.makedirs(STATE_DIR, mode=0o700, exist_ok=True)
        Agent(load_config()).run()
    elif args.cmd == "status":
        cmd_status(args)
    elif args.cmd == "service-add":
        cmd_service_add(args)
    elif args.cmd == "service-remove":
        cmd_service_remove(args)
    elif args.cmd == "service-test":
        cmd_service_test(args)
    else:
        print(VERSION)


if __name__ == "__main__":
    main()
