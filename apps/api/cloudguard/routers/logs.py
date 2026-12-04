import logging
import uuid
from datetime import date, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select, tuple_
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from .. import audit, billing, logindex, logstore, ratelimit
from ..config import get_settings
from ..db import get_db, utcnow
from ..deps import AgentCtx, OrgCtx, agent_ctx, org_ctx, require
from ..models import Container, ContainerDailyLogFile, LogChunk, LogLine, LogUploadSession, Organization, Server
from ..schemas import CompleteUploadIn, UploadSessionIn
from ..storage import StorageError, get_storage
from .servers import connection_state, get_container

router = APIRouter(prefix="/api/v1", tags=["logs"])
log = logging.getLogger("cloudguard.logs")
MAX_SCAN_CHUNKS = 64


def _gone() -> HTTPException:
    return HTTPException(status_code=410, detail="Logs for this date are outside the 7-day retention window and are no longer available")


def _check_date(d: date) -> None:
    if d > logstore.today_utc():
        raise HTTPException(status_code=400, detail="Date is in the future")
    if not logstore.is_retained(d):
        raise _gone()


# ------------------------------------------------------------------ agent side
@router.post("/agent/logs/upload-session", status_code=201)
def upload_session(body: UploadSessionIn, request: Request, ctx: AgentCtx = Depends(agent_ctx), db: Session = Depends(get_db)):
    s = get_settings()
    ratelimit.enforce(request, "agent-logs", s.rl_agent_per_minute, str(ctx.server.id))
    srv = ctx.server
    billing.require_usable(db, srv.organization_id)
    org = db.get(Organization, srv.organization_id)
    if not (org.log_collection_enabled and srv.log_collection_enabled):
        raise HTTPException(status_code=403, detail="Log collection is disabled for this server")
    c = db.scalar(select(Container).where(Container.server_id == srv.id, Container.docker_id == body.docker_id))
    if c is None:
        raise HTTPException(status_code=404, detail="Unknown container; send a container snapshot first")
    if not c.log_supported:
        raise HTTPException(status_code=422, detail="Unsupported log driver")
    _check_date(body.date)
    if body.compressed_size > s.log_chunk_max_compressed_bytes or body.uncompressed_size > s.log_chunk_max_uncompressed_bytes:
        raise HTTPException(status_code=413, detail="Chunk too large")
    day = db.scalar(select(ContainerDailyLogFile).where(ContainerDailyLogFile.container_id == c.id, ContainerDailyLogFile.log_date == body.date))
    if day is not None:
        if db.scalar(select(LogChunk.id).where(LogChunk.daily_file_id == day.id, LogChunk.client_chunk_id == body.chunk_id)):
            return {"status": "duplicate"}
        cap = s.log_container_daily_max_bytes
        _, plan = billing.effective(db, srv.organization_id)
        if plan and plan.log_quota_mb_per_day:
            cap = min(cap, plan.log_quota_mb_per_day * 1024 * 1024)
        if day.uncompressed_size + body.uncompressed_size > cap:
            day.truncated = True
            db.commit()
            raise HTTPException(status_code=429, detail="Daily log volume limit reached for this container; lines are being dropped")
    sess = LogUploadSession(
        organization_id=srv.organization_id, server_id=srv.id, container_id=c.id, log_date=body.date, client_chunk_id=body.chunk_id,
        compressed_size=body.compressed_size, uncompressed_size=body.uncompressed_size, line_count=body.line_count, sha256=body.sha256,
        first_ts=body.first_ts, last_ts=body.last_ts, truncated=body.truncated,
        expires_at=utcnow() + timedelta(minutes=s.log_upload_session_ttl_minutes),
    )
    db.add(sess)
    db.flush()
    sess.staged_key = logstore.staged_key(srv.organization_id, sess.id)
    db.commit()
    return {"status": "ready", "upload_id": str(sess.id), "upload_path": f"/api/v1/agent/logs/upload/{sess.id}", "expires_at": sess.expires_at}


def _agent_session(db: Session, ctx: AgentCtx, upload_id: uuid.UUID, lock: bool = False) -> LogUploadSession:
    q = select(LogUploadSession).where(LogUploadSession.id == upload_id, LogUploadSession.server_id == ctx.server.id)
    sess = db.scalar(q.with_for_update() if lock else q)
    if sess is None:
        raise HTTPException(status_code=404, detail="Upload session not found")
    if sess.status != "completed" and sess.expires_at <= utcnow():
        raise HTTPException(status_code=410, detail="Upload session expired")
    return sess


@router.put("/agent/logs/upload/{upload_id}")
async def upload_chunk(upload_id: uuid.UUID, request: Request, ctx: AgentCtx = Depends(agent_ctx), db: Session = Depends(get_db)):
    sess = _agent_session(db, ctx, upload_id, lock=True)
    if sess.status not in ("pending", "uploaded"):
        raise HTTPException(status_code=409, detail="Upload already completed")
    limit = sess.compressed_size
    data = bytearray()
    async for part in request.stream():
        data += part
        if len(data) > limit:
            raise HTTPException(status_code=413, detail="Body larger than declared size")
    data = bytes(data)
    if len(data) != sess.compressed_size or logstore.sha256(data) != sess.sha256:
        sess.status = "failed"
        db.commit()
        raise HTTPException(status_code=400, detail="Size or checksum mismatch")
    try:
        raw = logstore.decompress_bounded(data, sess.uncompressed_size)
    except (ValueError, OSError) as e:
        sess.status = "failed"
        db.commit()
        raise HTTPException(status_code=400, detail="Invalid gzip payload") from e
    lines = raw.count(b"\n") + (0 if raw.endswith(b"\n") or not raw else 1)
    if len(raw) != sess.uncompressed_size or lines != sess.line_count:
        sess.status = "failed"
        db.commit()
        raise HTTPException(status_code=400, detail="Declared sizes do not match payload")
    get_storage().put(sess.staged_key, data)
    sess.status = "uploaded"
    db.commit()
    return {"status": "uploaded"}


@router.post("/agent/logs/complete-upload")
def complete_upload(body: CompleteUploadIn, ctx: AgentCtx = Depends(agent_ctx), db: Session = Depends(get_db)):
    sess = _agent_session(db, ctx, body.upload_id, lock=True)
    if sess.status == "completed":
        return {"status": "completed"}
    if sess.status != "uploaded":
        raise HTTPException(status_code=409, detail="Chunk has not been uploaded")
    storage = get_storage()
    if not logstore.is_retained(sess.log_date):
        storage.delete(sess.staged_key)
        sess.status = "failed"
        db.commit()
        raise _gone()
    key = logstore.day_key(sess.organization_id, sess.server_id, sess.container_id, sess.log_date)
    db.execute(
        insert(ContainerDailyLogFile)
        .values(
            id=uuid.uuid4(), organization_id=sess.organization_id, server_id=sess.server_id, container_id=sess.container_id, log_date=sess.log_date,
            object_key=key, expires_at=logstore.expiry_for(sess.log_date), compressed_size=0, uncompressed_size=0, line_count=0, chunk_count=0,
            truncated=False, status="active", delete_attempts=0, created_at=utcnow(), updated_at=utcnow(),
        )
        .on_conflict_do_nothing(index_elements=["container_id", "log_date"])
    )
    day = db.scalar(select(ContainerDailyLogFile).where(ContainerDailyLogFile.container_id == sess.container_id, ContainerDailyLogFile.log_date == sess.log_date).with_for_update())
    if db.scalar(select(LogChunk.id).where(LogChunk.daily_file_id == day.id, LogChunk.client_chunk_id == sess.client_chunk_id)):
        storage.delete(sess.staged_key)
        sess.status = "completed"
        db.commit()
        return {"status": "duplicate"}
    seq = day.chunk_count + 1
    ck = logstore.chunk_key(key, seq)
    storage.move(sess.staged_key, ck)
    db.add(LogChunk(
        daily_file_id=day.id, seq=seq, client_chunk_id=sess.client_chunk_id, object_key=ck, compressed_size=sess.compressed_size,
        uncompressed_size=sess.uncompressed_size, line_count=sess.line_count, first_ts=sess.first_ts, last_ts=sess.last_ts, sha256=sess.sha256, truncated=sess.truncated,
    ))
    day.chunk_count = seq
    day.compressed_size += sess.compressed_size
    day.uncompressed_size += sess.uncompressed_size
    day.line_count += sess.line_count
    day.truncated = day.truncated or sess.truncated
    day.checksum = logstore.sha256(((day.checksum or "") + sess.sha256).encode())
    if sess.first_ts and (day.first_ts is None or sess.first_ts < day.first_ts):
        day.first_ts = sess.first_ts
    if sess.last_ts and (day.last_ts is None or sess.last_ts > day.last_ts):
        day.last_ts = sess.last_ts
    day.updated_at = utcnow()
    try:
        logindex.index_chunk(db, org_id=sess.organization_id, server_id=sess.server_id, container_id=sess.container_id, data=storage.get(ck),
                             fallback_ts=sess.first_ts or day.first_ts or utcnow(), limit=get_settings().log_chunk_max_uncompressed_bytes)
    except ValueError:
        log.warning("log chunk could not be indexed for search", extra={"chunk": ck})
    sess.status = "completed"
    db.commit()
    return {"status": "completed", "seq": seq}


# ------------------------------------------------------------------ user side
def _active_day(db: Session, c: Container, d: date) -> ContainerDailyLogFile | None:
    _check_date(d)
    day = db.scalar(select(ContainerDailyLogFile).where(ContainerDailyLogFile.container_id == c.id, ContainerDailyLogFile.log_date == d))
    if day is not None and (day.expires_at <= utcnow() or day.status != "active"):
        raise _gone()
    return day


@router.get("/containers/{container_id}/logs/dates")
def log_dates(container_id: uuid.UUID, ctx: OrgCtx = Depends(org_ctx), db: Session = Depends(get_db)):
    c, srv = get_container(db, ctx, container_id)
    dates = logstore.retained_dates()
    files = {
        f.log_date: f
        for f in db.scalars(
            select(ContainerDailyLogFile).where(
                ContainerDailyLogFile.container_id == c.id, ContainerDailyLogFile.log_date.in_(dates),
                ContainerDailyLogFile.expires_at > utcnow(), ContainerDailyLogFile.status == "active",
            )
        )
    }
    return {
        "retention_days": get_settings().log_retention_days,
        "today_utc": logstore.today_utc(),
        "collection_enabled": bool(ctx.org.log_collection_enabled and srv.log_collection_enabled),
        "log_supported": c.log_supported,
        "log_driver": c.log_driver,
        "server_connection": connection_state(srv),
        "container_state": "removed" if c.removed_at else c.state,
        "dates": [
            {
                "date": d, "available": d in files,
                **({"line_count": files[d].line_count, "compressed_size": files[d].compressed_size, "uncompressed_size": files[d].uncompressed_size,
                    "first_ts": files[d].first_ts, "last_ts": files[d].last_ts, "truncated": files[d].truncated, "expires_at": files[d].expires_at} if d in files else {}),
            }
            for d in dates
        ],
    }


def _parse_cursor(cursor: str | None) -> tuple[int, int]:
    if not cursor:
        return 1, 0
    try:
        a, b = cursor.split(".", 1)
        seq, line = int(a), int(b)
        if seq < 1 or line < 0:
            raise ValueError
        return seq, line
    except ValueError as e:
        raise HTTPException(status_code=400, detail="Invalid cursor") from e


@router.get("/containers/{container_id}/logs")
def read_logs(
    container_id: uuid.UUID,
    date: date = Query(...),
    cursor: str | None = Query(None, max_length=40),
    limit: int = Query(200, ge=1, le=1000),
    q: str | None = Query(None, max_length=200),
    tail: bool = False,
    ctx: OrgCtx = Depends(org_ctx),
    db: Session = Depends(get_db),
):
    c, _ = get_container(db, ctx, container_id)
    day = _active_day(db, c, date)
    empty = {"date": date, "lines": [], "next_cursor": cursor or "1.0", "has_more": False, "truncated": False, "total_lines": 0}
    if day is None:
        return empty
    chunks = db.scalars(select(LogChunk).where(LogChunk.daily_file_id == day.id).order_by(LogChunk.seq)).all()
    if not chunks:
        return {**empty, "truncated": day.truncated}
    storage = get_storage()
    needle = q.lower() if q else None
    out: list[dict] = []
    partial = False

    def load(ch: LogChunk) -> list[str]:
        nonlocal partial
        try:
            return logstore.iter_chunk_lines(storage.get(ch.object_key))
        except (StorageError, OSError):
            partial = True
            return []

    if tail and not cursor and not needle:
        # last `limit` lines, then a cursor positioned at the end for live polling
        buf: list[dict] = []
        for ch in reversed(chunks[-MAX_SCAN_CHUNKS:]):
            lines = load(ch)
            buf = [{"cursor": f"{ch.seq}.{i}", **logstore.parse_line(ln)} for i, ln in enumerate(lines)] + buf
            if len(buf) >= limit:
                break
        out = buf[-limit:]
        last = chunks[-1]
        return {"date": date, "lines": out, "next_cursor": f"{last.seq + 1}.0", "has_more": False, "truncated": day.truncated, "partial": partial, "total_lines": day.line_count}

    seq, line = _parse_cursor(cursor)
    next_cursor = f"{seq}.{line}"
    scanned = 0
    has_more = False
    for ch in chunks:
        if ch.seq < seq:
            continue
        if scanned >= MAX_SCAN_CHUNKS:
            has_more = True
            break
        scanned += 1
        start = line if ch.seq == seq else 0
        lines = load(ch)
        i = start
        while i < len(lines):
            ln = lines[i]
            i += 1
            if needle and needle not in ln.lower():
                continue
            out.append({"cursor": f"{ch.seq}.{i - 1}", **logstore.parse_line(ln)})
            if len(out) >= limit:
                break
        if len(out) >= limit:
            next_cursor = f"{ch.seq}.{i}" if i < len(lines) else f"{ch.seq + 1}.0"
            has_more = i < len(lines) or ch.seq < chunks[-1].seq
            break
        next_cursor = f"{ch.seq + 1}.0"
    return {"date": date, "lines": out, "next_cursor": next_cursor, "has_more": has_more, "truncated": day.truncated, "partial": partial, "total_lines": day.line_count}


@router.get("/containers/{container_id}/logs/download")
def download_logs(container_id: uuid.UUID, request: Request, date: date = Query(...), ctx: OrgCtx = Depends(require("operator")), db: Session = Depends(get_db)):
    c, srv = get_container(db, ctx, container_id)
    day = _active_day(db, c, date)
    if day is None or day.chunk_count == 0:
        raise HTTPException(status_code=404, detail="No logs for this date")
    keys = list(db.scalars(select(LogChunk.object_key).where(LogChunk.daily_file_id == day.id).order_by(LogChunk.seq)))
    audit.record(db, "logs.downloaded", request=request, org_id=ctx.org_id, actor_id=ctx.user.id, resource_type="container", resource_id=c.id,
                 meta={"date": date.isoformat(), "server_id": str(srv.id), "bytes": day.compressed_size})
    db.commit()
    storage = get_storage()

    def gen():
        # Concatenated gzip members form one valid .gz stream.
        for k in keys:
            try:
                yield storage.get(k)
            except StorageError:
                continue

    safe = "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in c.name)[:80] or "container"
    return StreamingResponse(gen(), media_type="application/gzip", headers={
        "Content-Disposition": f'attachment; filename="{safe}-{date.isoformat()}.log.gz"', "Cache-Control": "no-store",
    })


@router.get("/logs/search")
def search_logs(
    request: Request,
    q: str = Query("", max_length=200),
    level: str | None = Query(None, pattern="^(error|warn|info|debug)$"),
    server_id: uuid.UUID | None = None,
    container_id: uuid.UUID | None = None,
    trace_id: str | None = Query(None, pattern="^[0-9a-f]{32}$"),
    service: str | None = Query(None, max_length=120),
    start: datetime | None = Query(None, alias="from"),
    end: datetime | None = Query(None, alias="to"),
    before: str | None = Query(None, max_length=80, description="cursor from the previous page"),
    limit: int = Query(100, ge=1, le=500),
    facets: bool = False,
    ctx: OrgCtx = Depends(org_ctx),
    db: Session = Depends(get_db),
):
    """Search every container's logs in the retention window (case-insensitive substring match)."""
    ratelimit.enforce(request, "log-search", 60, str(ctx.user.id))
    now = utcnow()
    oldest = datetime.combine(min(logstore.retained_dates(now)), datetime.min.time(), tzinfo=now.tzinfo)
    start = max(start or now - timedelta(hours=24), oldest)
    end = min(end or now, now + timedelta(minutes=5))
    cond = [LogLine.organization_id == ctx.org_id, LogLine.ts >= start, LogLine.ts <= end]
    if q.strip():
        esc = q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        cond.append(LogLine.message.ilike(f"%{esc}%", escape="\\"))
    if level:
        cond.append(LogLine.level == level)
    if server_id:
        cond.append(LogLine.server_id == server_id)
    if container_id:
        cond.append(LogLine.container_id == container_id)
    if trace_id:
        cond.append(LogLine.trace_id == trace_id)
    if service:
        cond.append(LogLine.service == service)
    page = list(cond)
    if before:
        try:
            bts, bid = before.rsplit("_", 1)
            page.append(tuple_(LogLine.ts, LogLine.id) < tuple_(datetime.fromisoformat(bts), int(bid)))
        except ValueError:
            raise HTTPException(status_code=422, detail="Invalid cursor")
    rows = db.execute(
        select(LogLine, Container.name, Server.name).outerjoin(Container, Container.id == LogLine.container_id).outerjoin(Server, Server.id == LogLine.server_id)
        .where(*page).order_by(LogLine.ts.desc(), LogLine.id.desc()).limit(limit + 1)
    ).all()
    more = len(rows) > limit
    rows = rows[:limit]
    out = {
        "from": start, "to": end,
        "items": [{"id": r.LogLine.id, "ts": r.LogLine.ts, "stream": r.LogLine.stream, "level": r.LogLine.level, "message": r.LogLine.message,
                   "container_id": r.LogLine.container_id and str(r.LogLine.container_id), "container": r[1] or r.LogLine.service,
                   "server_id": r.LogLine.server_id and str(r.LogLine.server_id), "server": r[2], "service": r.LogLine.service,
                   "trace_id": r.LogLine.trace_id, "span_id": r.LogLine.span_id} for r in rows],
        "next_cursor": f"{rows[-1].LogLine.ts.isoformat()}_{rows[-1].LogLine.id}" if more and rows else None,
    }
    if facets:
        lv = db.execute(select(LogLine.level, func.count()).where(*cond).group_by(LogLine.level)).all()
        top = db.execute(
            select(Container.id, func.coalesce(Container.name, LogLine.service), Server.name, func.count()).select_from(LogLine)
            .outerjoin(Container, Container.id == LogLine.container_id).outerjoin(Server, Server.id == LogLine.server_id)
            .where(*cond).group_by(Container.id, func.coalesce(Container.name, LogLine.service), Server.name).order_by(func.count().desc()).limit(10)
        ).all()
        out["facets"] = {"levels": {(k or "none"): v for k, v in lv}, "containers": [{"id": i and str(i), "name": n, "server": sn, "count": c} for i, n, sn, c in top]}
    return out
