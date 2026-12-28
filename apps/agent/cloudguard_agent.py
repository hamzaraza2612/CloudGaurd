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
import base64
import collections
import gzip
import hashlib
import http.client
import json
import logging
import os
import platform
import random
import re
import shutil
import socket
import ssl
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone

UTC = timezone.utc

VERSION = "0.4.3"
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
LOG_CYCLE_BUDGET = 20.0  # seconds of log reading per cycle; the rest waits for the next cycle
LOG_READ_TIMEOUT = 10  # seconds without data from Docker before a container's read is given up
LOG_SLOW_SKIP = 300  # seconds a container is skipped after its read timed out
LOG_STUCK_AFTER = 3  # timed-out reads with no progress before the backlog is skipped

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


_TS_RE = re.compile(r"(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.(\d{1,9}))?Z")
_DAY_EPOCH: dict[tuple[int, int, int], int] = {}


def parse_ts(s: str) -> tuple[int, int] | None:
    """RFC3339Nano 'YYYY-MM-DDTHH:MM:SS[.fffffffff]Z' -> (unix seconds, nanoseconds). Hot path: one call per log line."""
    m = _TS_RE.fullmatch(s)
    if m is None:
        return None
    y, mo, d, hh, mi, ss, frac = m.groups()
    key = (int(y), int(mo), int(d))
    base = _DAY_EPOCH.get(key)
    if base is None:
        try:
            base = int(datetime(*key, tzinfo=UTC).timestamp())
        except ValueError:
            return None
        if len(_DAY_EPOCH) > 64:
            _DAY_EPOCH.clear()
        _DAY_EPOCH[key] = base
    h, mi_, sec = int(hh), int(mi), int(ss)
    if h > 23 or mi_ > 59 or sec > 60:
        return None
    return base + h * 3600 + mi_ * 60 + sec, int((frac + "00000000")[:9]) if frac else 0


_SEC_CACHE: dict[int, tuple[str, str]] = {}


def _sec(t0: int) -> tuple[str, str]:
    """(date, 'YYYY-MM-DDTHH:MM:SS') for a unix second, cached: log lines arrive many per second."""
    v = _SEC_CACHE.get(t0)
    if v is None:
        dt = datetime.fromtimestamp(t0, UTC)
        v = (dt.date().isoformat(), dt.strftime("%Y-%m-%dT%H:%M:%S"))
        if len(_SEC_CACHE) > 4096:
            _SEC_CACHE.clear()
        _SEC_CACHE[t0] = v
    return v


def ts_date(t: tuple[int, int]) -> str:
    return _sec(t[0])[0]


def ts_iso(t: tuple[int, int]) -> str:
    return f"{_sec(t[0])[1]}.{t[1]:09d}Z"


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
    """HTTPS client that keeps one connection open between calls (no TLS handshake per request).

    Honours HTTPS_PROXY/HTTP_PROXY/NO_PROXY like urllib: HTTPS goes through the proxy with CONNECT.
    """

    def __init__(self, url: str, credential: str | None = None, ca_file: str | None = None):
        self.url = url.rstrip("/")
        self.credential = credential
        self.ctx = ssl.create_default_context(cafile=ca_file) if ca_file else ssl.create_default_context()
        u = urllib.parse.urlsplit(self.url)
        self.https = u.scheme == "https"
        self.host, self.port, self.prefix = u.hostname or "", u.port or (443 if self.https else 80), u.path.rstrip("/")
        self.proxy = None
        proxy = urllib.request.getproxies().get(u.scheme)
        if proxy and not urllib.request.proxy_bypass(self.host):
            self.proxy = urllib.parse.urlsplit(proxy if "://" in proxy else f"http://{proxy}")
        self.conn: http.client.HTTPConnection | None = None
        self.requests = self.connections = 0
        if not self.https:
            log.warning("API URL is not HTTPS; use only for local testing")

    def _connect(self, timeout: float) -> http.client.HTTPConnection:
        if self.proxy is not None and self.https:
            p = self.proxy
            c: http.client.HTTPConnection = http.client.HTTPSConnection(p.hostname, p.port or 80, timeout=timeout, context=self.ctx)
            hdrs = {}
            if p.username:
                cred = f"{urllib.parse.unquote(p.username)}:{urllib.parse.unquote(p.password or '')}"
                hdrs["Proxy-Authorization"] = "Basic " + base64.b64encode(cred.encode()).decode()
            c.set_tunnel(self.host, self.port, headers=hdrs)
        elif self.proxy is not None:
            c = http.client.HTTPConnection(self.proxy.hostname, self.proxy.port or 80, timeout=timeout)
        elif self.https:
            c = http.client.HTTPSConnection(self.host, self.port, timeout=timeout, context=self.ctx)
        else:
            c = http.client.HTTPConnection(self.host, self.port, timeout=timeout)
        self.connections += 1
        return c

    def close(self) -> None:
        if self.conn is not None:
            self.conn.close()
            self.conn = None

    def call(self, method: str, path: str, body=None, raw: bytes | None = None, timeout: float = 30) -> dict:
        headers = {"user-agent": f"cloudguard-agent/{VERSION}", "host": self.host if self.port in (80, 443) else f"{self.host}:{self.port}"}
        data = None
        if raw is not None:
            data, headers["content-type"] = raw, "application/gzip"
        elif body is not None:
            data, headers["content-type"] = json.dumps(body, default=str).encode(), "application/json"
        if self.credential:
            headers["authorization"] = f"Bearer {self.credential}"
        target = self.prefix + path
        if self.proxy is not None and not self.https:
            target = self.url + path  # plain HTTP through a proxy uses the absolute URL
        for attempt in (0, 1):
            reused = self.conn is not None
            if self.conn is None:
                self.conn = self._connect(timeout)
            self.conn.timeout = timeout
            if self.conn.sock is not None:
                self.conn.sock.settimeout(timeout)
            try:
                self.conn.request(method, target, body=data, headers=headers)
                r = self.conn.getresponse()
                out = r.read()
            except (http.client.HTTPException, OSError) as e:
                self.close()
                if reused and attempt == 0 and not isinstance(e, TimeoutError):
                    continue  # the server closed an idle keep-alive connection: retry once on a new one
                raise
            except BaseException:
                self.close()
                raise
            self.requests += 1
            if r.will_close:
                self.close()
            if r.status >= 400:
                try:
                    detail = json.loads(out).get("detail", "")
                except Exception:
                    detail = ""
                raise ApiError(r.status, str(detail)[:300])
            return json.loads(out) if out else {}
        raise OSError("unreachable")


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

    def stats(self, docker_id: str) -> dict:
        return self.get(f"/containers/{docker_id}/stats?stream=false&one-shot=true")

    def logs(self, docker_id: str, since: tuple[int, int], tty: bool, cap: int):
        """Yields (stream, raw_line_bytes) incrementally, reading at most `cap` bytes."""
        q = urllib.parse.urlencode({"stdout": 1, "stderr": 1, "timestamps": 1, "follow": 0, "since": f"{since[0]}.{since[1]:09d}"})
        c, r = self._req(f"/containers/{docker_id}/logs?{q}", timeout=LOG_READ_TIMEOUT)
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


class ContainerStats:
    """Per-container CPU %, memory, network and block I/O rates from the Docker stats API."""

    def __init__(self, docker: "Docker"):
        self.docker = docker
        self.prev: dict[str, tuple[float, dict]] = {}

    @staticmethod
    def raw(st: dict) -> dict:
        cpu = st.get("cpu_stats") or {}
        mem = st.get("memory_stats") or {}
        mstats = mem.get("stats") or {}
        cache = mstats.get("inactive_file", mstats.get("total_inactive_file", mstats.get("cache", 0))) or 0
        nets = st.get("networks") or {}
        blk = (st.get("blkio_stats") or {}).get("io_service_bytes_recursive") or []
        ncpu = cpu.get("online_cpus") or len((cpu.get("cpu_usage") or {}).get("percpu_usage") or []) or 1
        return {
            "cpu_total": (cpu.get("cpu_usage") or {}).get("total_usage", 0), "system": cpu.get("system_cpu_usage", 0), "ncpu": ncpu,
            "mem_used": max(0, (mem.get("usage") or 0) - cache), "mem_limit": mem.get("limit") or 0,
            "rx": sum(n.get("rx_bytes", 0) for n in nets.values()), "tx": sum(n.get("tx_bytes", 0) for n in nets.values()),
            "blk_r": sum(b.get("value", 0) for b in blk if str(b.get("op", "")).lower() == "read"),
            "blk_w": sum(b.get("value", 0) for b in blk if str(b.get("op", "")).lower() == "write"),
            "pids": (st.get("pids_stats") or {}).get("current"),
        }

    def sample(self, containers: list[dict], limit: int = 100) -> list[dict]:
        out, now, alive = [], time.monotonic(), set()
        for c in [c for c in containers if c.get("state") == "running"][:limit]:
            did = c["docker_id"]
            alive.add(did)
            try:
                r = self.raw(self.docker.stats(did))
            except Exception:
                continue
            item = {"docker_id": did, "ts": utcnow().isoformat(), "mem_used": r["mem_used"], "mem_limit": r["mem_limit"], "pids": r["pids"]}
            p = self.prev.get(did)
            if p and now > p[0]:
                dt, q = now - p[0], p[1]
                dsys, dcpu = r["system"] - q["system"], r["cpu_total"] - q["cpu_total"]
                if dsys > 0 and dcpu >= 0:
                    item["cpu_percent"] = round(100.0 * dcpu / dsys * r["ncpu"], 2)
                for k, name in (("rx", "net_rx_rate"), ("tx", "net_tx_rate"), ("blk_r", "blk_read_rate"), ("blk_w", "blk_write_rate")):
                    if r[k] >= q[k]:
                        item[name] = round((r[k] - q[k]) / dt, 1)
            self.prev[did] = (now, r)
            out.append(item)
        for did in list(self.prev):
            if did not in alive:
                self.prev.pop(did, None)
        return out


# ---------------------------------------------------------------- metrics
CPU_FIELDS = ("user", "nice", "system", "idle", "iowait", "irq", "softirq", "steal")
SENSITIVE_ARG = ("pass", "secret", "token", "key", "auth", "credential", "pwd")
CLK_TCK = os.sysconf("SC_CLK_TCK") if hasattr(os, "sysconf") else 100
PAGE = os.sysconf("SC_PAGE_SIZE") if hasattr(os, "sysconf") else 4096


def _cpu_pct(cur: list[int], prev: list[int] | None) -> dict | None:
    if prev is None:
        return None
    d = [max(0, a - b) for a, b in zip(cur, prev)]
    total = sum(d[:8])
    if total <= 0:
        return None
    return {f: round(100.0 * d[i] / total, 2) for i, f in enumerate(CPU_FIELDS) if i < len(d)}


def redact_cmdline(args: list[str]) -> str:
    """Executable plus a few arguments; values of anything that looks like a secret are removed."""
    out, hide_next = [], False
    for a in args[:12]:
        low = a.lower()
        if hide_next:
            out.append("***")
            hide_next = False
            continue
        if any(k in low for k in SENSITIVE_ARG):
            if "=" in a:
                out.append(a.split("=", 1)[0] + "=***")
            else:
                out.append(a)
                hide_next = a.startswith("-")
            continue
        if "://" in a and "@" in a:  # credentials in URLs
            a = a.split("://", 1)[0] + "://***@" + a.rsplit("@", 1)[1]
        out.append(a)
    return " ".join(out)[:300]


class Metrics:
    def __init__(self, processes: bool = True):
        self.prev_cpu = None
        self.prev_cores: list | None = None
        self.prev_net = None
        self.prev_ifaces: dict = {}
        self.prev_io: tuple[float, dict] | None = None
        self.prev_procs: tuple[float, dict] | None = None
        self.processes_enabled = processes
        self._users: dict[int, str] = {}

    @staticmethod
    def _read(path: str) -> str:
        with open(path) as f:
            return f.read()

    def _cpu_lines(self) -> tuple[list[int], list[list[int]]]:
        total, cores = [], []
        for ln in self._read("/proc/stat").splitlines():
            if ln.startswith("cpu "):
                total = [int(x) for x in ln.split()[1:9]]
            elif ln.startswith("cpu") and ln[3:4].isdigit():
                cores.append([int(x) for x in ln.split()[1:9]])
        return total, cores

    def cpu(self) -> float | None:
        b = self.cpu_breakdown()
        return None if b is None else round(100.0 - b.get("idle", 0) - b.get("iowait", 0), 2)

    def cpu_breakdown(self) -> dict | None:
        total, cores = self._cpu_lines()
        prev, self.prev_cpu = self.prev_cpu, total
        prev_cores, self.prev_cores = self.prev_cores, cores
        self._last_cores = []
        if prev_cores and len(prev_cores) == len(cores):
            for c, p in zip(cores, prev_cores):
                b = _cpu_pct(c, p)
                self._last_cores.append(None if b is None else round(100.0 - b["idle"] - b.get("iowait", 0), 1))
        return _cpu_pct(total, prev)

    def mem(self) -> dict:
        info = {}
        for ln in self._read("/proc/meminfo").splitlines():
            k, v = ln.split(":", 1)
            info[k] = int(v.split()[0]) * 1024
        total, avail = info.get("MemTotal", 0), info.get("MemAvailable", info.get("MemFree", 0))
        st, sf = info.get("SwapTotal", 0), info.get("SwapFree", 0)
        return {"mem_total": total, "mem_available": avail, "mem_used": total - avail, "mem_percent": round(100 * (total - avail) / total, 2) if total else None,
                "swap_percent": round(100 * (st - sf) / st, 2) if st else 0.0, "swap_total": st, "swap_used": st - sf,
                "mem_cached": info.get("Cached", 0) + info.get("SReclaimable", 0), "mem_buffers": info.get("Buffers", 0)}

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
            inodes = round(100 * (st.f_files - st.f_ffree) / st.f_files, 2) if st.f_files else None
            if total:
                out.append({"mount": mnt, "device": dev[:64], "fstype": fstype, "total": total, "used": used,
                            "percent": round(100 * used / avail_total, 2) if avail_total else 0, "inodes_percent": inodes})
        return out[:64]

    def disk_io(self) -> list[dict]:
        """Per physical disk read/write throughput, IOPS and busy % from /proc/diskstats."""
        try:
            physical = set(os.listdir("/sys/block"))
        except OSError:
            physical = set()
        now, cur = time.monotonic(), {}
        for ln in self._read("/proc/diskstats").splitlines():
            f = ln.split()
            if len(f) < 14:
                continue
            name = f[2]
            if (physical and name not in physical) or name.startswith(("loop", "ram", "zram", "sr", "fd")):
                continue
            # reads completed, sectors read, writes completed, sectors written, ms doing io
            cur[name] = (int(f[3]), int(f[5]), int(f[7]), int(f[9]), int(f[12]))
        prev, self.prev_io = self.prev_io, (now, cur)
        if prev is None or now <= prev[0]:
            return []
        dt, out = now - prev[0], []
        for name, c in cur.items():
            p = prev[1].get(name)
            if not p or any(a < b for a, b in zip(c, p)):
                continue
            out.append({"name": name[:32], "read_bps": round((c[1] - p[1]) * 512 / dt, 1), "write_bps": round((c[3] - p[3]) * 512 / dt, 1),
                        "read_iops": round((c[0] - p[0]) / dt, 2), "write_iops": round((c[2] - p[2]) / dt, 2),
                        "util": round(min(100.0, (c[4] - p[4]) / (dt * 10)), 1)})
        return out[:32]

    def net(self) -> tuple[list[dict], float | None, float | None]:
        ifaces, now = [], time.monotonic()
        for ln in self._read("/proc/net/dev").splitlines()[2:]:
            name, rest = ln.split(":", 1)
            name, f = name.strip(), rest.split()
            if name.startswith(("veth", "br-")):
                continue
            try:
                up = self._read(f"/sys/class/net/{name}/operstate").strip() in ("up", "unknown")
            except OSError:
                up = True
            i = {"name": name[:64], "up": up, "rx_bytes": int(f[0]), "tx_bytes": int(f[8]), "rx_errors": int(f[2]), "tx_errors": int(f[10]),
                 "rx_drops": int(f[3]), "tx_drops": int(f[11])}
            p = self.prev_ifaces.get(name)
            if p and now > p[0] and i["rx_bytes"] >= p[1] and i["tx_bytes"] >= p[2]:
                i["rx_rate"] = round((i["rx_bytes"] - p[1]) / (now - p[0]), 1)
                i["tx_rate"] = round((i["tx_bytes"] - p[2]) / (now - p[0]), 1)
            self.prev_ifaces[name] = (now, i["rx_bytes"], i["tx_bytes"])
            ifaces.append(i)
        rx = sum(i["rx_bytes"] for i in ifaces if i["name"] != "lo")
        tx = sum(i["tx_bytes"] for i in ifaces if i["name"] != "lo")
        prev, self.prev_net = self.prev_net, (now, rx, tx)
        if prev is None or now <= prev[0] or rx < prev[1] or tx < prev[2]:
            return ifaces[:64], None, None
        dt = now - prev[0]
        return ifaces[:64], round((rx - prev[1]) / dt, 1), round((tx - prev[2]) / dt, 1)

    def tcp(self) -> dict:
        states = {"01": "established", "06": "time_wait", "0A": "listen", "08": "close_wait", "02": "syn_sent", "03": "syn_recv"}
        out = {v: 0 for v in states.values()}
        for path in ("/proc/net/tcp", "/proc/net/tcp6"):
            try:
                for ln in self._read(path).splitlines()[1:]:
                    st = ln.split()[3] if len(ln.split()) > 3 else ""
                    if st in states:
                        out[states[st]] += 1
            except OSError:
                continue
        return out

    def _user(self, uid: int) -> str:
        if uid not in self._users:
            try:
                import pwd
                self._users[uid] = pwd.getpwuid(uid).pw_name[:32]
            except Exception:
                self._users[uid] = str(uid)
        return self._users[uid]

    def processes(self, top: int = 15) -> tuple[int, list[dict]]:
        """Process count and the busiest processes by CPU and memory. Command lines are redacted."""
        now, cur, info = time.monotonic(), {}, {}
        ncpu = os.cpu_count() or 1
        for pid in os.listdir("/proc"):
            if not pid.isdigit():
                continue
            try:
                stat = self._read(f"/proc/{pid}/stat")
                comm = stat[stat.index("(") + 1: stat.rindex(")")]
                f = stat[stat.rindex(")") + 2:].split()
                ticks = int(f[11]) + int(f[12])
                rss = int(f[21]) * PAGE
                cur[pid] = ticks
                info[pid] = (comm, rss, f[0])
            except (OSError, ValueError, IndexError):
                continue
        prev, self.prev_procs = self.prev_procs, (now, cur)
        if not self.processes_enabled:
            return len(cur), []
        rows = []
        for pid, ticks in cur.items():
            cpu = None
            if prev and now > prev[0] and pid in prev[1]:
                cpu = round(100.0 * (ticks - prev[1][pid]) / CLK_TCK / (now - prev[0]), 1)
            rows.append((pid, cpu or 0.0, info[pid][1]))
        pick = sorted(rows, key=lambda r: -r[1])[:top]
        ids = {r[0] for r in pick}
        pick += [r for r in sorted(rows, key=lambda r: -r[2]) if r[0] not in ids][: max(0, top // 2)]
        out = []
        for pid, cpu, rss in pick:
            try:
                args = self._read(f"/proc/{pid}/cmdline").split("\0")
                uid = os.stat(f"/proc/{pid}").st_uid
            except OSError:
                args, uid = [], -1
            out.append({"pid": int(pid), "name": info[pid][0][:64], "cmd": redact_cmdline([a for a in args if a]) or info[pid][0][:64],
                        "user": self._user(uid) if uid >= 0 else "", "cpu": min(cpu, 100.0 * ncpu), "rss": rss, "state": info[pid][2]})
        return len(cur), out

    def sample(self) -> dict:
        load = os.getloadavg()
        ifaces, rx, tx = self.net()
        breakdown = self.cpu_breakdown()
        cpu = None if breakdown is None else round(100.0 - breakdown.get("idle", 0) - breakdown.get("iowait", 0), 2)
        try:
            io = self.disk_io()
        except OSError:
            io = []
        nprocs, procs = self.processes()
        return {"ts": utcnow().isoformat(), "cpu_percent": max(0.0, min(100.0, cpu)) if cpu is not None else None, "cpu_breakdown": breakdown,
                "cores": self._last_cores, **self.mem(), "load1": round(load[0], 2), "load5": round(load[1], 2),
                "load15": round(load[2], 2), "uptime_seconds": int(float(self._read("/proc/uptime").split()[0])), "disks": self.disks(),
                "interfaces": ifaces, "net_rx_rate": rx, "net_tx_rate": tx, "disk_io": io, "tcp": self.tcp(), "procs_total": nprocs,
                "processes": procs}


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
            "kernel": platform.release()[:120], "arch": platform.machine(), "agent_version": VERSION, "platform": "linux", "ip_addresses": ips}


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
        self.over_quota: set[tuple[str, str]] = set()  # (docker_id, day) the server refused as over the daily limit
        self.slow_until: dict[str, float] = {}  # docker_id -> monotonic time its next read may start
        self.stuck: dict[str, int] = {}  # docker_id -> timed-out reads in a row that made no progress
        self.cursor = 0  # where the next cycle starts, so a budget cut does not starve the same containers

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
        today = utcnow().strftime("%Y-%m-%d")
        self.over_quota = {k for k in self.over_quota if k[1] >= today}
        started = time.monotonic()
        n = len(containers)
        order = [containers[(self.cursor + i) % n] for i in range(n)] if n else []
        for i, c in enumerate(order):
            if time.monotonic() - started > LOG_CYCLE_BUDGET:
                self.cursor = (self.cursor + i) % n  # out of time: the next cycle starts here
                break
            if (c.get("log_driver") or "json-file") not in SUPPORTED_DRIVERS:
                continue
            did = c["docker_id"]
            if self.slow_until.get(did, 0) > time.monotonic():
                continue
            if (did, today) in self.over_quota:
                # the server drops the rest of today's lines anyway: skip reading them and start again from now
                self.ckpt[did] = {"ts": [int(time.time()), 0], "recent": []}
                continue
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
                    day, hms = _sec(t[0])
                    g = groups.setdefault(day, [[], t, t, 0])
                    line = f"{hms}.{t[1]:09d}Z {stream} {msg}"
                    g[0].append(line)
                    g[1], g[2] = min(g[1], t), max(g[2], t)
                    g[3] += len(line) + 1
                    total += 1
                    if g[3] >= CHUNK_TARGET:
                        self._write_chunk(did, day, g[0], g[1], g[2])
                        del groups[day]
            except Exception as e:
                log.warning("log read failed", extra={"container": did[:12], "error": type(e).__name__})
                if isinstance(e, (TimeoutError, socket.timeout)):
                    self.slow_until[did] = time.monotonic() + LOG_SLOW_SKIP
                    progressed = tuple(max_ts) > tuple(ck["ts"])
                    self.stuck[did] = 0 if progressed else self.stuck.get(did, 0) + 1
                    if self.stuck[did] >= LOG_STUCK_AFTER:
                        # Docker cannot reach our checkpoint in time (very large log file): skip the backlog
                        max_ts = (int(time.time()) - OVERLAP_SECONDS, 0)
                        self.stuck[did] = 0
                        self.dropped = True
                        log.warning("log backlog skipped", extra={"container": did[:12], "detail": "Docker log file too large to read in time; set log rotation"})
            else:
                self.stuck.pop(did, None)
            for day, (lines, first, last, _) in groups.items():
                if lines:
                    self._write_chunk(did, day, lines, first, last)
            keep = sorted(k for k in recent if k[0] >= max_ts[0] - OVERLAP_SECONDS - 1)[-20000:]
            self.ckpt[did] = {"ts": list(max_ts), "recent": [list(k) for k in keep]}
            self._save_ckpt()  # checkpoint only after chunks are durably spooled
        else:
            self.cursor = 0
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
                if e.status == 429 and e.detail.startswith("Too many requests"):
                    raise  # request rate limit, not the daily quota: keep the chunk and retry after backoff
                if e.status == 429 and "Daily log volume" in e.detail:
                    self.over_quota.add((meta.get("docker_id", ""), meta.get("date", "")))
                    self._drop_container_day(meta.get("docker_id", ""), meta.get("date", ""))
                    log.info("log chunk discarded", extra={"status": e.status, "detail": e.detail})
                    self._drop(path)
                    continue
                if e.status in (403, 410, 413, 422, 429, 400):
                    # disabled, expired, too large, unsupported, over quota or invalid: never retry this chunk
                    log.info("log chunk discarded", extra={"status": e.status, "detail": e.detail})
                    self._drop(path)
                    continue
                if e.status == 404:
                    on_unknown_container()
                raise
        return sent

    def _drop_container_day(self, docker_id: str, day: str) -> None:
        """Remove the other spooled chunks of a container day the server refuses, instead of sending each one."""
        for base in self.pending():
            if f"_{docker_id[:16]}_{day}_" in base:
                self._drop(os.path.join(self.spool, base))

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
    host, port = _host(svc), int(svc.get("port", 6379))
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
        args = [exe, f"--defaults-extra-file={cnf.name}", "-h", _host(svc), "-P", str(svc.get("port", 3306)), "-N", "-B", "-e", sql]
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
    dsn = svc.get("dsn") or f"host={_host(svc)} port={svc.get('port', 5432)} dbname={svc.get('dbname', 'postgres')} user={svc.get('user', 'cloudguard')}"
    p = subprocess.run([exe, dsn, "-X", "-A", "-t", "-c", PG_SQL], capture_output=True, text=True, timeout=SERVICE_TIMEOUT + 2, env=env)
    if p.returncode != 0:
        raise ValueError(p.stderr.strip().splitlines()[-1][:300] if p.stderr.strip() else f"psql exited {p.returncode}")
    d = json.loads(p.stdout.strip())
    hit, read = float(d.get("blks_hit") or 0), float(d.get("blks_read") or 0)
    d["cache_hit_percent"] = round(100 * hit / (hit + read), 2) if hit + read else None
    return {k: (v if isinstance(v, bool) or k == "version" else _num(v)) for k, v in d.items()}



def _host(svc: dict, default: str = "127.0.0.1") -> str:
    """The address to check: a container's current IP when --container is set (databases running in Docker without a
    published port), else --host."""
    name = svc.get("container")
    if not name:
        return svc.get("host", default)
    info = Docker().get(f"/containers/{urllib.parse.quote(name.lstrip('/'))}/json")
    for net in (info.get("NetworkSettings", {}).get("Networks") or {}).values():
        if net.get("IPAddress"):
            return net["IPAddress"]
    raise ValueError(f"container {name} has no IP address (is it running, or on the host network? then use --host 127.0.0.1)")


MONGO_JS = """
const uri = %s;
const conn = connect(uri);
const st = conn.adminCommand({serverStatus: 1, repl: 1, metrics: 0, locks: 0});
const hello = conn.adminCommand({hello: 1});
const op = st.opcounters || {};
const wt = (st.wiredTiger || {}).cache || {};
print(JSON.stringify({
  connections: st.connections ? st.connections.current : null,
  connections_available: st.connections ? st.connections.available : null,
  ops_total: (op.insert || 0) + (op.query || 0) + (op.update || 0) + (op.delete || 0) + (op.getmore || 0) + (op.command || 0),
  inserts: op.insert || 0, queries: op.query || 0, updates: op.update || 0, deletes: op.delete || 0,
  resident_mb: st.mem ? st.mem.resident : null,
  cache_used_bytes: wt["bytes currently in the cache"] || null,
  cache_max_bytes: wt["maximum bytes configured"] || null,
  net_in_bytes: st.network ? Number(st.network.bytesIn) : null,
  net_out_bytes: st.network ? Number(st.network.bytesOut) : null,
  queued_readers: st.globalLock && st.globalLock.currentQueue ? st.globalLock.currentQueue.readers : null,
  queued_writers: st.globalLock && st.globalLock.currentQueue ? st.globalLock.currentQueue.writers : null,
  role: hello.setName ? (hello.isWritablePrimary ? "primary" : (hello.secondary ? "secondary" : "other")) : "standalone",
  uptime_seconds: st.uptime, version: st.version
}));
"""


def check_mongodb(svc: dict) -> dict:
    exe = shutil.which("mongosh")
    if not exe:
        raise ValueError("mongosh not installed (https://www.mongodb.com/docs/mongodb-shell/install/)")
    if svc.get("dsn"):
        uri = svc["dsn"]
    else:
        auth = ""
        if svc.get("user"):
            auth = urllib.parse.quote(svc["user"], safe="") + ":" + urllib.parse.quote(_secret(svc) or "", safe="") + "@"
        uri = f"mongodb://{auth}{_host(svc)}:{svc.get('port', 27017)}/?authSource={urllib.parse.quote(svc.get('dbname', 'admin'))}" \
              f"&directConnection=true&serverSelectionTimeoutMS={SERVICE_TIMEOUT * 1000}"
    # the connection string (with its password) goes in a private script file, never on the command line
    with tempfile.NamedTemporaryFile("w", prefix="cg-mongo-", suffix=".js", delete=True) as js:
        os.chmod(js.name, 0o600)
        js.write(MONGO_JS % json.dumps(uri))
        js.flush()
        p = subprocess.run([exe, "--nodb", "--quiet", "--norc", js.name], capture_output=True, text=True, timeout=SERVICE_TIMEOUT + 10)
    if p.returncode != 0:
        msg = (p.stderr.strip() or p.stdout.strip()).splitlines()
        raise ValueError(msg[-1][:300] if msg else f"mongosh exited {p.returncode}")
    d = json.loads(p.stdout.strip().splitlines()[-1])
    return {k: (v if k in ("role", "version") else _num(v)) for k, v in d.items()}


MSSQL_SQL = (
    "SET NOCOUNT ON; SELECT "
    "(SELECT cntr_value FROM sys.dm_os_performance_counters WHERE counter_name='User Connections' AND object_name LIKE '%General Statistics%'),"
    "(SELECT cntr_value FROM sys.dm_os_performance_counters WHERE counter_name='Batch Requests/sec' AND object_name LIKE '%SQL Statistics%'),"
    "(SELECT cntr_value FROM sys.dm_os_performance_counters WHERE counter_name='Processes blocked' AND object_name LIKE '%General Statistics%'),"
    "(SELECT cntr_value FROM sys.dm_os_performance_counters WHERE counter_name='Number of Deadlocks/sec' AND instance_name='_Total'),"
    "(SELECT TOP 1 cntr_value FROM sys.dm_os_performance_counters WHERE counter_name='Page life expectancy' AND object_name LIKE '%Buffer Manager%'),"
    "(SELECT CAST(100.0 * a.cntr_value / NULLIF(b.cntr_value, 0) AS decimal(6,2)) FROM sys.dm_os_performance_counters a "
    " JOIN sys.dm_os_performance_counters b ON b.object_name = a.object_name AND b.counter_name = 'Buffer cache hit ratio base' "
    " WHERE a.counter_name = 'Buffer cache hit ratio'),"
    "(SELECT COUNT(*) FROM sys.dm_exec_requests WHERE session_id > 50),"
    "(SELECT ISNULL(MAX(DATEDIFF(second, start_time, GETDATE())), 0) FROM sys.dm_exec_requests WHERE session_id > 50 AND session_id <> @@SPID),"
    "(SELECT COUNT(*) FROM sys.databases WHERE state_desc <> 'ONLINE'),"
    "(SELECT CAST(SUM(size) AS bigint) * 8192 FROM sys.master_files),"
    "(SELECT DATEDIFF(second, sqlserver_start_time, GETDATE()) FROM sys.dm_os_sys_info),"
    "CAST(SERVERPROPERTY('ProductVersion') AS nvarchar(32))"
)
MSSQL_COLS = ("user_connections", "batch_requests", "processes_blocked", "deadlocks", "page_life_expectancy", "buffer_cache_hit_percent",
              "active_requests", "longest_request_seconds", "databases_not_online", "data_size_bytes", "uptime_seconds", "version")


def check_mssql(svc: dict) -> dict:
    exe = shutil.which("sqlcmd") or next((x for x in ("/opt/mssql-tools18/bin/sqlcmd", "/opt/mssql-tools/bin/sqlcmd") if os.path.exists(x)), None)
    if not exe:
        raise ValueError("sqlcmd not installed (apt install mssql-tools18, see docs/MONITORING.md)")
    env = {**os.environ, "SQLCMDPASSWORD": _secret(svc) or ""}  # the password never appears on the command line
    server = f"{_host(svc)},{svc.get('port', 1433)}"
    args = [exe, "-S", server, "-U", svc.get("user", "cloudguard"), "-l", str(SERVICE_TIMEOUT), "-h", "-1", "-W", "-s", "|", "-b", "-Q", MSSQL_SQL]
    if svc.get("trust_cert", True):
        args.insert(1, "-C")  # local and container SQL Servers use a self-signed certificate
    p = subprocess.run(args, capture_output=True, text=True, timeout=SERVICE_TIMEOUT + 10, env=env)
    if p.returncode != 0:
        msg = (p.stderr.strip() or p.stdout.strip()).splitlines()
        raise ValueError(msg[-1][:300] if msg else f"sqlcmd exited {p.returncode}")
    row = next((ln for ln in p.stdout.splitlines() if ln.count("|") == len(MSSQL_COLS) - 1), None)
    if row is None:
        raise ValueError("unexpected sqlcmd output")
    vals = [None if v in ("", "NULL") else v for v in row.split("|")]
    return {k: (v if k == "version" else _num(v)) for k, v in zip(MSSQL_COLS, vals)}


def check_rabbitmq(svc: dict) -> dict:
    base = (svc.get("url") or f"http://{_host(svc)}:{svc.get('port', 15672)}").rstrip("/")
    token = base64.b64encode(f"{svc.get('user', 'guest')}:{_secret(svc) or ''}".encode()).decode()

    def get(path):
        req = urllib.request.Request(base + path, headers={"authorization": f"Basic {token}"})
        with urllib.request.urlopen(req, timeout=SERVICE_TIMEOUT) as r:
            return json.loads(r.read(4 << 20))

    ov = get("/api/overview")
    qt, ms = ov.get("queue_totals") or {}, ov.get("message_stats") or {}
    ot = ov.get("object_totals") or {}
    queues = get("/api/queues?columns=name,messages,messages_unacknowledged,consumers")
    nodes = get("/api/nodes?columns=name,mem_alarm,disk_free_alarm,mem_used,fd_used,running")
    biggest = max(queues, key=lambda q: q.get("messages") or 0, default=None)
    return {"messages_ready": _num(qt.get("messages_ready")), "messages_unacked": _num(qt.get("messages_unacknowledged")),
            "publish_per_sec": _num((ms.get("publish_details") or {}).get("rate")), "deliver_per_sec": _num((ms.get("deliver_get_details") or {}).get("rate")),
            "queues": len(queues), "queues_without_consumers": sum(1 for q in queues if not q.get("consumers") and q.get("messages")),
            "consumers": _num(ot.get("consumers")), "connections": _num(ot.get("connections")), "channels": _num(ot.get("channels")),
            "biggest_queue": biggest["name"][:120] if biggest and biggest.get("messages") else None,
            "biggest_queue_messages": _num(biggest.get("messages")) if biggest else None,
            "alarms": sum(1 for n in nodes if n.get("mem_alarm") or n.get("disk_free_alarm")), "nodes_down": sum(1 for n in nodes if n.get("running") is False),
            "mem_used_bytes": _num(sum(n.get("mem_used") or 0 for n in nodes)), "version": ov.get("rabbitmq_version")}


CHECKS = {"redis": check_redis, "nginx": check_nginx, "mysql": check_mysql, "postgres": check_postgres, "mongodb": check_mongodb,
          "mssql": check_mssql, "rabbitmq": check_rabbitmq}
RATES = {"mongodb": {"ops_total": "ops_per_sec"}, "mssql": {"batch_requests": "batch_requests_per_sec", "deadlocks": "deadlocks_per_sec"},
         "nginx": {"requests": "requests_per_sec"}, "mysql": {"questions": "queries_per_sec", "slow_queries": "slow_queries_per_min"},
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
        self.metrics = Metrics(processes=cfg.get("processes", True))
        self.docker = Docker(cfg.get("docker_socket", DOCKER_SOCK))
        self.docker_enabled = cfg.get("docker", True)
        self.queue: collections.deque = collections.deque(maxlen=METRIC_QUEUE_MAX)
        self.interval = int(cfg.get("interval_seconds", 30))
        self.logs_enabled = cfg.get("logs", True)
        self.server_logs_enabled = True
        self.retention = 7
        self.collector = LogCollector(self.docker, cfg.get("state_dir", STATE_DIR)) if self.docker_enabled else None
        self.containers: list[dict] = []
        self.cstats = ContainerStats(self.docker)
        self.docker_state = (False, None, "Docker monitoring disabled")
        self.services = Services(cfg.get("services", []))
        self.bo = {k: Backoff() for k in ("snap", "logs", "svc")}
        # the heartbeat retries within seconds after a network blip: a long backoff here is what makes a host look offline
        self.bo.update({k: Backoff(base=2.0, cap=15.0) for k in ("hb", "metrics")})
        self.due = {"sample": 0.0, "hb": 0.0, "snap": 0.0, "logs": 5.0, "svc": 3.0}
        self.last_ok: str | None = None
        self.fatal: int | None = None
        self.hb_api = Api(cfg["api_url"], cfg["credential"], cfg.get("ca_file"))  # own connection: used by the heartbeat thread
        self._usage_prev: tuple[float, float] | None = None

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
                self.fatal = 3
                if threading.current_thread() is threading.main_thread():
                    sys.exit(3)
                return
            self.bo[name].fail(minimum=300 if e.status in (402, 403) else 0)
            log.warning("api call failed", extra={"task": name, "status": e.status, "detail": e.detail})
        except (OSError, urllib.error.URLError, http.client.HTTPException, ValueError) as e:
            self.bo[name].fail()
            log.warning("network error", extra={"task": name, "error": type(e).__name__})

    def own_usage(self) -> dict:
        """The agent's own CPU (% of one core since the last heartbeat) and memory, shown on the host page."""
        t, wall = os.times(), time.monotonic()
        cpu = t.user + t.system
        out: dict = {}
        if self._usage_prev is not None and wall > self._usage_prev[1]:
            out["agent_cpu_percent"] = round(100.0 * (cpu - self._usage_prev[0]) / (wall - self._usage_prev[1]), 2)
        self._usage_prev = (cpu, wall)
        try:
            with open("/proc/self/status") as f:
                for ln in f:
                    if ln.startswith("VmRSS:"):
                        out["agent_rss_bytes"] = int(ln.split()[1]) * 1024
                        break
        except OSError:
            pass
        return out

    def heartbeat(self) -> None:
        ok, ver, err = self.docker_state
        r = self.hb_api.call("POST", "/api/v1/agent/heartbeat", {**host_info(), "queue_size": len(self.queue), "docker_available": ok, "docker_version": ver,
                                                             "docker_error": err, **self.own_usage()})
        self._apply_config(r.get("config", {}))

    def send_metrics(self) -> None:
        while self.queue:
            batch = list(self.queue)[:100]
            self.hb_api.call("POST", "/api/v1/agent/metrics", {"samples": batch})
            for _ in batch:
                self.queue.popleft()

    def snapshot(self) -> None:
        if self.docker_enabled:
            self.docker_state = self.docker.available()
            self.containers = self.docker.containers() if self.docker_state[0] else []
        stats = self.cstats.sample(self.containers) if self.docker_state[0] else []
        body = {"docker_available": self.docker_state[0], "docker_version": self.docker_state[1], "docker_error": self.docker_state[2],
                "containers": [{k: v for k, v in c.items() if not k.startswith("_")} for c in self.containers], "stats": stats}
        self.api.call("POST", "/api/v1/agent/containers/snapshot", body)

    def send_services(self) -> None:
        if self.services.configs:
            self.api.call("POST", "/api/v1/agent/services", {"services": self.services.sample()})

    def logs(self) -> None:
        if not (self.collector and self.logs_enabled and self.server_logs_enabled and self.docker_state[0]):
            return
        self.collector.collect(self.containers, self.retention)
        self.collector.upload(self.api, lambda: self.due.__setitem__("snap", 0))

    def _pulse(self) -> None:
        nxt = 0.0
        while self.fatal is None:
            if time.monotonic() >= nxt:
                nxt = time.monotonic() + self.interval
                try:
                    self.queue.append(self.metrics.sample())
                except OSError as e:
                    log.warning("metric collection failed", extra={"error": type(e).__name__})
                self._guard("hb", self.heartbeat)
                self._guard("metrics", self.send_metrics)
            time.sleep(1)

    def log_interval(self) -> float:
        """10 s normally; on hosts with many containers read less often so each upload carries more lines
        (about one chunk per container per cycle, kept under ~300 uploads a minute)."""
        n = sum(1 for c in self.containers if c.get("state") == "running")
        return float(min(60, max(10, n / 5)))

    def run(self) -> None:
        log.info("agent started", extra={"version": VERSION, "api": self.cfg["api_url"]})
        self.metrics.cpu_breakdown()
        self.metrics.net()
        try:
            self.metrics.disk_io()
            self.metrics.processes()
        except OSError:
            pass
        # Heartbeat and host metrics run on their own thread and connection, so slow Docker log reads, container
        # stats or database checks can never hold them back long enough for the host to look offline.
        threading.Thread(target=self._pulse, name="heartbeat", daemon=True).start()
        start = time.monotonic()
        while True:
            if self.fatal is not None:
                sys.exit(self.fatal)
            now = time.monotonic() - start
            if now >= self.due["snap"]:
                self._guard("snap", self.snapshot)
                self.due["snap"] = now + max(30, self.interval)
            if now >= self.due["svc"]:
                self._guard("svc", self.send_services)
                self.due["svc"] = now + max(30, self.interval)
            if now >= self.due["logs"]:
                self._guard("logs", self.logs)
                self.due["logs"] = now + self.log_interval()
            time.sleep(1)


# ---------------------------------------------------------------- Kubernetes (cluster mode)

SA_DIR = "/var/run/secrets/kubernetes.io/serviceaccount"
CRED_SECRET = "cloudguard-agent-credential"


def parse_quantity(q) -> float:
    """Kubernetes quantity -> number (CPU in cores, memory in bytes)."""
    if q is None:
        return 0.0
    q = str(q)
    units = {"n": 1e-9, "u": 1e-6, "m": 1e-3, "k": 1e3, "M": 1e6, "G": 1e9, "T": 1e12, "Ki": 1024, "Mi": 1024**2, "Gi": 1024**3, "Ti": 1024**4}
    for u in sorted(units, key=len, reverse=True):
        if q.endswith(u):
            try:
                return float(q[: -len(u)]) * units[u]
            except ValueError:
                return 0.0
    try:
        return float(q)
    except ValueError:
        return 0.0


class Kube:
    """Read-only client for the in-cluster API (service account token + cluster CA)."""

    def __init__(self):
        host, port = os.environ.get("KUBERNETES_SERVICE_HOST"), os.environ.get("KUBERNETES_SERVICE_PORT", "443")
        if not host:
            raise SystemExit("Not running inside Kubernetes (KUBERNETES_SERVICE_HOST is not set)")
        self.base = f"https://{host}:{port}"
        self.ctx = ssl.create_default_context(cafile=os.path.join(SA_DIR, "ca.crt"))
        with open(os.path.join(SA_DIR, "namespace")) as f:
            self.namespace = f.read().strip()

    def _token(self) -> str:
        with open(os.path.join(SA_DIR, "token")) as f:  # re-read: projected tokens rotate
            return f.read().strip()

    def req(self, method: str, path: str, body=None, ctype="application/json"):
        data = json.dumps(body).encode() if body is not None else None
        r = urllib.request.Request(self.base + path, data=data, method=method,
                                   headers={"authorization": f"Bearer {self._token()}", "accept": "application/json", "content-type": ctype})
        with urllib.request.urlopen(r, timeout=20, context=self.ctx) as resp:
            return json.loads(resp.read() or b"{}")

    def get(self, path: str):
        return self.req("GET", path)


class KubeAgent:
    """Reports a whole cluster as one CloudGuard server: nodes (as services), pods (as containers) and their usage from metrics-server."""

    def __init__(self, cfg: dict, kube: Kube):
        self.cfg, self.kube = cfg, kube
        self.api = Api(cfg["api_url"], cfg["credential"], cfg.get("ca_file"))
        self.interval = int(cfg.get("interval_seconds") or 30)
        self.cluster = cfg.get("cluster_name") or "kubernetes"

    def host(self) -> dict:
        ver = {}
        try:
            ver = self.kube.get("/version")
        except Exception:
            pass
        return {"hostname": self.cluster[:255], "os_name": "Kubernetes", "os_version": str(ver.get("gitVersion", ""))[:120], "kernel": None,
                "arch": str(ver.get("platform", ""))[:32] or None, "agent_version": VERSION, "platform": "kubernetes", "ip_addresses": []}

    def metrics_api(self, path: str) -> list:
        try:
            return self.kube.get(f"/apis/metrics.k8s.io/v1beta1/{path}").get("items", [])
        except Exception:
            return []  # metrics-server not installed: inventory still works

    def collect(self) -> tuple[dict, list[dict], list[dict], list[dict]]:
        now = utcnow().isoformat()
        nodes = self.kube.get("/api/v1/nodes").get("items", [])
        pods = self.kube.get("/api/v1/pods?limit=2000").get("items", [])
        nm = {n["metadata"]["name"]: n for n in self.metrics_api("nodes")}
        pm = {(p["metadata"]["namespace"], p["metadata"]["name"]): p for p in self.metrics_api("pods")}
        cap_cpu = cap_mem = use_cpu = use_mem = 0.0
        services, per_node_pods = [], {}
        for p in pods:
            per_node_pods[p.get("spec", {}).get("nodeName")] = per_node_pods.get(p.get("spec", {}).get("nodeName"), 0) + 1
        for n in nodes:
            name = n["metadata"]["name"]
            alloc = n.get("status", {}).get("allocatable", {})
            cpu_c, mem_c = parse_quantity(alloc.get("cpu")), parse_quantity(alloc.get("memory"))
            usage = nm.get(name, {}).get("usage", {})
            cpu_u, mem_u = parse_quantity(usage.get("cpu")), parse_quantity(usage.get("memory"))
            cap_cpu, cap_mem, use_cpu, use_mem = cap_cpu + cpu_c, cap_mem + mem_c, use_cpu + cpu_u, use_mem + mem_u
            ready = any(c.get("type") == "Ready" and c.get("status") == "True" for c in n.get("status", {}).get("conditions", []))
            pressure = [c["type"] for c in n.get("status", {}).get("conditions", []) if c.get("type", "").endswith("Pressure") and c.get("status") == "True"]
            data = {"cpu_cores": round(cpu_c, 2), "memory_bytes": int(mem_c), "pods": per_node_pods.get(name, 0),
                    "kubelet": n.get("status", {}).get("nodeInfo", {}).get("kubeletVersion"), "unschedulable": bool(n.get("spec", {}).get("unschedulable"))}
            if usage:
                data["cpu_percent"] = round(100 * cpu_u / cpu_c, 1) if cpu_c else None
                data["mem_percent"] = round(100 * mem_u / mem_c, 1) if mem_c else None
            services.append({"kind": "k8s_node", "name": name[:120], "ts": now, "ok": ready and not pressure,
                             "error": None if ready and not pressure else ("NotReady" if not ready else ", ".join(pressure)), "data": data})
        sample = {"ts": now, "procs_total": len(pods)}
        if nm and cap_cpu:
            sample.update(cpu_percent=round(min(100.0, 100 * use_cpu / cap_cpu), 1), mem_total=int(cap_mem), mem_used=int(use_mem),
                          mem_available=int(max(0, cap_mem - use_mem)), mem_percent=round(min(100.0, 100 * use_mem / cap_mem), 1) if cap_mem else None)
        containers, stats = [], []
        for p in pods[:1000]:
            md, spec, st = p.get("metadata", {}), p.get("spec", {}), p.get("status", {})
            cs = st.get("containerStatuses") or []
            restarts = sum(c.get("restartCount", 0) for c in cs)
            waiting = [c["state"]["waiting"].get("reason", "") for c in cs if c.get("state", {}).get("waiting")]
            terminated = [c["state"]["terminated"] for c in cs if c.get("state", {}).get("terminated")]
            phase = st.get("phase", "Unknown")
            state = {"Running": "running", "Pending": "created", "Succeeded": "exited", "Failed": "dead"}.get(phase, "unknown")
            if any(w in ("CrashLoopBackOff", "Error", "ImagePullBackOff", "ErrImagePull", "CreateContainerConfigError") for w in waiting):
                state = "restarting"
            uid = md.get("uid", "").replace("-", "")
            if not re.fullmatch(r"[a-f0-9]{12,64}", uid):
                continue
            images = [c.get("image", "") for c in spec.get("containers", [])]
            containers.append({
                "docker_id": uid, "kind": "pod", "namespace": md.get("namespace"), "name": md.get("name", "")[:255], "image": ", ".join(images)[:500],
                "state": state, "status": (f"{phase} " + " ".join(waiting)).strip()[:255], "created_at": md.get("creationTimestamp"),
                "started_at": st.get("startTime"), "restart_count": restarts, "exit_code": terminated[-1].get("exitCode") if terminated else None,
                "log_driver": "kubernetes", "labels": {k: str(v)[:200] for k, v in list((md.get("labels") or {}).items())[:30]},
            })
            usage = pm.get((md.get("namespace"), md.get("name")))
            if usage:
                cpu = sum(parse_quantity(c.get("usage", {}).get("cpu")) for c in usage.get("containers", []))
                mem = sum(parse_quantity(c.get("usage", {}).get("memory")) for c in usage.get("containers", []))
                lim = sum(parse_quantity((c.get("resources", {}).get("limits") or {}).get("memory")) for c in spec.get("containers", []))
                stats.append({"docker_id": uid, "ts": now, "cpu_percent": round(cpu * 100, 2), "mem_used": int(mem), "mem_limit": int(lim) or None})
        return sample, services[:50], containers, stats

    def run(self) -> None:
        log.info("kubernetes cluster agent started", extra={"version": VERSION, "api": self.cfg["api_url"]})
        while True:
            t0 = time.monotonic()
            try:
                r = self.api.call("POST", "/api/v1/agent/heartbeat", {**self.host(), "queue_size": 0, "docker_available": True, "docker_version": "kubernetes"})
                self.interval = int(r.get("config", {}).get("interval_seconds") or self.interval)
                sample, services, containers, stats = self.collect()
                self.api.call("POST", "/api/v1/agent/metrics", {"samples": [sample]})
                if services:
                    self.api.call("POST", "/api/v1/agent/services", {"services": services})
                self.api.call("POST", "/api/v1/agent/containers/snapshot",
                              {"docker_available": True, "docker_version": "kubernetes", "containers": containers, "stats": stats})
            except ApiError as e:
                log.warning("api call failed", extra={"error": str(e)})
                if e.status == 401:
                    raise SystemExit("credential rejected: the server was revoked or deleted in CloudGuard")
            except (OSError, ValueError, KeyError) as e:
                log.warning("collection failed", extra={"error": f"{type(e).__name__}: {e}"[:300]})
            time.sleep(max(5.0, self.interval - (time.monotonic() - t0)))


def cmd_kubernetes(args) -> None:
    """Cluster mode: enroll once, keep the credential in a Secret (so restarts and reschedules keep the same server), then report."""
    kube = Kube()
    url = os.environ.get("CLOUDGUARD_URL") or args.url
    ca = os.environ.get("CLOUDGUARD_CA_FILE") or args.ca_file
    if ca and not os.path.exists(ca):
        ca = None
    if not url:
        raise SystemExit("CLOUDGUARD_URL is required")
    path = f"/api/v1/namespaces/{kube.namespace}/secrets/{CRED_SECRET}"
    sec = kube.get(path)
    cred = base64.b64decode((sec.get("data") or {}).get("credential", "")).decode() if (sec.get("data") or {}).get("credential") else ""
    if not cred:
        token = os.environ.get("CLOUDGUARD_TOKEN", "")
        if not token.startswith("cge_"):
            raise SystemExit("No stored credential and CLOUDGUARD_TOKEN is not an enrollment token (cge_...)")
        agent = KubeAgent({"api_url": url, "credential": None, "ca_file": ca, "cluster_name": os.environ.get("CLOUDGUARD_CLUSTER_NAME")}, kube)
        try:
            r = Api(url, None, ca).call("POST", "/api/v1/agent/enroll", {**agent.host(), "token": token})
        except ApiError as e:
            raise SystemExit(f"Enrollment failed: {e.detail or e.status}")
        cred = r["credential"]
        kube.req("PATCH", path, {"data": {"credential": base64.b64encode(cred.encode()).decode()}}, ctype="application/merge-patch+json")
        log.info("enrolled cluster", extra={"server_id": r["server_id"]})
    KubeAgent({"api_url": url, "credential": cred, "ca_file": ca, "cluster_name": os.environ.get("CLOUDGUARD_CLUSTER_NAME")}, kube).run()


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
           "docker": not args.no_docker, "logs": not args.no_logs, "processes": not args.no_processes, "state_dir": STATE_DIR}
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
    for k in ("host", "port", "user", "password_file", "url", "dbname", "dsn", "socket", "container"):
        v = getattr(args, k, None)
        if v:
            svc[k] = int(v) if k == "port" else v
    if getattr(args, "no_trust_cert", False):
        svc["trust_cert"] = False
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
    e.add_argument("--no-processes", action="store_true", help="do not report top processes")
    sp.add_parser("run")
    sp.add_parser("status")
    a = sp.add_parser("service-add", help="add a database or service check: " + ", ".join(sorted(CHECKS)))
    a.add_argument("kind", choices=sorted(CHECKS))
    a.add_argument("--name")
    for opt in ("--host", "--port", "--user", "--password-file", "--url", "--dbname", "--dsn", "--socket"):
        a.add_argument(opt)
    a.add_argument("--container", help="check a database running in this Docker container (uses its current IP)")
    a.add_argument("--no-trust-cert", action="store_true", help="mssql: verify the server certificate")
    a.add_argument("--force", action="store_true")
    r = sp.add_parser("service-remove")
    r.add_argument("name")
    sp.add_parser("service-test")
    sp.add_parser("version")
    k = sp.add_parser("kubernetes", help="cluster mode, run inside Kubernetes (see kubernetes.yaml)")
    k.add_argument("--url")
    k.add_argument("--ca-file")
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
    elif args.cmd == "kubernetes":
        cmd_kubernetes(args)
    else:
        print(VERSION)


if __name__ == "__main__":
    main()
