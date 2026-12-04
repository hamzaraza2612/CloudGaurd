"""Container log partitions: daily UTC files made of gzip chunks, strict retention window."""

import gzip
import hashlib
import uuid
import zlib
from datetime import UTC, date, datetime, time, timedelta

from .config import get_settings
from .db import utcnow


def today_utc() -> date:
    return utcnow().date()


def retained_dates(now: datetime | None = None) -> list[date]:
    """Current UTC date plus the previous (N-1) UTC dates, newest first."""
    d = (now or utcnow()).astimezone(UTC).date()
    return [d - timedelta(days=i) for i in range(get_settings().log_retention_days)]


def is_retained(d: date, now: datetime | None = None) -> bool:
    return d in retained_dates(now)


def expiry_for(d: date) -> datetime:
    """A partition for date D stops being accessible at 00:00 UTC of D + retention days."""
    return datetime.combine(d + timedelta(days=get_settings().log_retention_days), time(0, tzinfo=UTC))


def day_key(org_id: uuid.UUID, server_id: uuid.UUID, container_id: uuid.UUID, d: date) -> str:
    # Container rows have their own UUIDs (Docker IDs are kept in metadata), so recreated containers never merge.
    return f"logs/{org_id}/{server_id}/{container_id}/{d.isoformat()}.log.gz"


def chunk_key(day: str, seq: int) -> str:
    return f"{day[:-7]}/{seq:08d}.log.gz"


def staged_key(org_id: uuid.UUID, upload_id: uuid.UUID) -> str:
    return f"staging/{org_id}/{upload_id}.gz"


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def decompress_bounded(data: bytes, limit: int) -> bytes:
    """Decompress gzip with a hard output limit (zip-bomb protection)."""
    d = zlib.decompressobj(16 + zlib.MAX_WBITS)
    out = d.decompress(data, limit + 1)
    if len(out) > limit or d.unconsumed_tail:
        raise ValueError("decompressed size exceeds limit")
    out += d.flush()
    if len(out) > limit:
        raise ValueError("decompressed size exceeds limit")
    if not d.eof:
        raise ValueError("truncated gzip stream")
    return out


def parse_line(raw: str) -> dict:
    """Stored line format: '<RFC3339Nano ts> <stream> <message>'."""
    parts = raw.split(" ", 2)
    if len(parts) == 3 and parts[1] in ("stdout", "stderr"):
        return {"ts": parts[0], "stream": parts[1], "message": parts[2]}
    return {"ts": None, "stream": None, "message": raw}


def iter_chunk_lines(data: bytes) -> list[str]:
    text = gzip.decompress(data).decode("utf-8", errors="replace")
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return lines
