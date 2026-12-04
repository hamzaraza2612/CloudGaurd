"""Searchable index of collected log lines (kept for the same 7 UTC days as the log files)."""

import re
from datetime import datetime, timezone

from sqlalchemy import insert
from sqlalchemy.orm import Session

from . import logstore
from .models import LogLine

MAX_MESSAGE = 2000
ERROR_RE = re.compile(r"\b(FATAL|PANIC|CRIT|CRITICAL|EMERG|ALERT|ERROR|ERR|SEVERE|EXCEPTION|Traceback|Unhandled|Uncaught)\b|\"level\"\s*:\s*\"(error|fatal|critical)\"", re.I)
WARN_RE = re.compile(r"\b(WARN|WARNING)\b|\"level\"\s*:\s*\"warn(ing)?\"", re.I)
DEBUG_RE = re.compile(r"\b(DEBUG|TRACE)\b|\"level\"\s*:\s*\"(debug|trace)\"", re.I)
INFO_RE = re.compile(r"\b(INFO|NOTICE)\b|\"level\"\s*:\s*\"info\"", re.I)


def detect_level(message: str) -> str | None:
    head = message[:300]
    if ERROR_RE.search(head):
        return "error"
    if WARN_RE.search(head):
        return "warn"
    if DEBUG_RE.search(head):
        return "debug"
    if INFO_RE.search(head):
        return "info"
    return None


def parse_ts(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        s = s.replace("Z", "+00:00")
        if "." in s:  # trim nanoseconds to microseconds
            head, rest = s.split(".", 1)
            frac = "".join(ch for ch in rest if ch.isdigit())
            tz = rest[len(frac):]
            s = f"{head}.{frac[:6]}{tz}"
        d = datetime.fromisoformat(s)
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def index_chunk(db: Session, *, org_id, server_id, container_id, data: bytes, fallback_ts: datetime, limit: int) -> int:
    raw = logstore.decompress_bounded(data, limit).decode("utf-8", errors="replace")
    rows = []
    last = fallback_ts
    for line in raw.split("\n"):
        if not line:
            continue
        p = logstore.parse_line(line)
        ts = parse_ts(p["ts"]) or last
        last = ts
        msg = p["message"][:MAX_MESSAGE].replace("\x00", "")
        rows.append({"organization_id": org_id, "server_id": server_id, "container_id": container_id, "ts": ts,
                     "stream": p["stream"] or "stdout", "level": detect_level(msg), "message": msg})
    for i in range(0, len(rows), 2000):
        db.execute(insert(LogLine), rows[i:i + 2000])
    return len(rows)
