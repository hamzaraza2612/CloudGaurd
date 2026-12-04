"""Uptime checks run by the platform: HTTP(S) with keyword and TLS-expiry, and TCP connect."""

import socket
import ssl
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

import httpx
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from . import netsafe
from .db import utcnow
from .models import Monitor, MonitorCheck

MAX_BODY = 1024 * 1024
USER_AGENT = "CloudGuard-Uptime/1.0"


@dataclass
class Result:
    ok: bool
    status_code: int | None = None
    response_ms: float | None = None
    error: str | None = None
    ssl_expires_at: datetime | None = None
    ssl_issuer: str | None = None


def status_matches(code: int, spec: str) -> bool:
    for part in spec.replace(" ", "").split(","):
        if not part:
            continue
        if "-" in part:
            lo, hi = part.split("-", 1)
            if int(lo) <= code <= int(hi):
                return True
        elif part.endswith("xx") and part[0].isdigit():
            if code // 100 == int(part[0]):
                return True
        elif part.isdigit() and int(part) == code:
            return True
    return False


def tls_certificate(host: str, port: int, timeout: float) -> tuple[datetime | None, str | None]:
    """Expiry and issuer of the certificate the host presents (verification happens in the HTTP request)."""
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    with socket.create_connection((host, port), timeout=timeout) as sock, ctx.wrap_socket(sock, server_hostname=host) as tls:
        der = tls.getpeercert(binary_form=True)
    if not der:
        return None, None
    from cryptography import x509

    cert = x509.load_der_x509_certificate(der)
    issuer = ", ".join(a.value for a in cert.issuer if a.oid._name in ("organizationName", "commonName"))[:255]
    return cert.not_valid_after_utc, issuer or None


def check_http(m: Monitor) -> Result:
    u = urlsplit(m.target)
    try:
        netsafe.check_url(m.target)
    except netsafe.UnsafeTarget as exc:
        return Result(False, error=str(exc))
    res = Result(False)
    t0 = time.perf_counter()
    try:
        with httpx.Client(timeout=m.timeout_seconds, follow_redirects=True, max_redirects=5, headers={"user-agent": USER_AGENT}) as c:
            with c.stream(m.method, m.target) as r:
                body = b""
                if m.keyword and m.method != "HEAD":
                    for chunk in r.iter_bytes():
                        body += chunk
                        if len(body) >= MAX_BODY:
                            break
                res.response_ms = round((time.perf_counter() - t0) * 1000, 1)
                res.status_code = r.status_code
                if not status_matches(r.status_code, m.expected_status):
                    res.error = f"unexpected status {r.status_code}"
                elif m.keyword and m.keyword.encode() not in body:
                    res.error = f"keyword '{m.keyword[:40]}' not found"
                else:
                    res.ok = True
    except httpx.TimeoutException:
        res.error = f"timed out after {m.timeout_seconds}s"
    except httpx.ConnectError as exc:
        msg = str(exc)
        res.error = ("TLS error: " + msg[:200]) if "CERTIFICATE" in msg.upper() or "SSL" in msg.upper() else ("connection failed: " + msg[:200])
    except httpx.HTTPError as exc:
        res.error = f"{type(exc).__name__}: {str(exc)[:200]}"
    if u.scheme == "https" and u.hostname:
        try:
            res.ssl_expires_at, res.ssl_issuer = tls_certificate(u.hostname, u.port or 443, m.timeout_seconds)
        except (OSError, ssl.SSLError, ValueError):
            pass
    return res


def check_tcp(m: Monitor) -> Result:
    host, _, port = m.target.rpartition(":")
    host = host.strip("[]")
    try:
        netsafe.check_host(host, int(port))
    except (netsafe.UnsafeTarget, ValueError) as exc:
        return Result(False, error=str(exc))
    t0 = time.perf_counter()
    try:
        with socket.create_connection((host, int(port)), timeout=m.timeout_seconds):
            return Result(True, response_ms=round((time.perf_counter() - t0) * 1000, 1))
    except OSError as exc:
        return Result(False, error=f"connection failed: {exc}"[:300])


def run_check(m: Monitor) -> Result:
    return check_tcp(m) if m.kind == "tcp" else check_http(m)


def apply(db: Session, m: Monitor, r: Result) -> bool:
    """Store a result and update the monitor state. Returns True if the up/down state changed."""
    now = utcnow()
    db.add(MonitorCheck(monitor_id=m.id, ts=now, ok=r.ok, status_code=r.status_code, response_ms=r.response_ms, error=r.error))
    m.last_checked_at, m.next_check_at = now, now + timedelta(seconds=m.interval_seconds)
    m.last_status_code, m.last_response_ms, m.last_error = r.status_code, r.response_ms, r.error
    if r.ssl_expires_at:
        m.ssl_expires_at, m.ssl_issuer = r.ssl_expires_at, r.ssl_issuer
    before = m.state
    if r.ok:
        m.consecutive_failures = 0
        m.state = "up"
    else:
        m.consecutive_failures += 1
        if m.consecutive_failures >= m.failure_threshold:
            m.state = "down"
    if m.state != before:
        m.state_changed_at = now
    return m.state != before


def run_due(db: Session, limit: int = 200) -> dict:
    now = utcnow()
    due = db.scalars(
        select(Monitor).where(Monitor.enabled.is_(True), or_(Monitor.next_check_at.is_(None), Monitor.next_check_at <= now)).order_by(Monitor.next_check_at.nulls_first()).limit(limit)
    ).all()
    if not due:
        return {"checked": 0, "changed": 0}
    with ThreadPoolExecutor(max_workers=min(16, len(due))) as ex:
        results = list(ex.map(run_check, due))
    changed = sum(apply(db, m, r) for m, r in zip(due, results))
    db.commit()
    return {"checked": len(due), "changed": changed}


def uptime_percent(db: Session, monitor_id, since: datetime) -> float | None:
    from sqlalchemy import func

    total, good = db.execute(
        select(func.count(), func.count().filter(MonitorCheck.ok.is_(True))).where(MonitorCheck.monitor_id == monitor_id, MonitorCheck.ts >= since)
    ).one()
    return round(100.0 * good / total, 3) if total else None


UTC = timezone.utc
