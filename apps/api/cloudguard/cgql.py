"""CGQL: a small query language for dashboards, modelled on NRQL.

    SELECT count(*), avg(duration), percentile(duration, 95) FROM Transaction
      WHERE service = 'checkout' AND error = true
      FACET route SINCE 6 hours AGO TIMESERIES

Every query is scoped to the caller's organization; fields map to a fixed allow-list of columns, values are bound
parameters, and the time range is capped, so a query can only read what the UI already shows.
"""

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from sqlalchemy import Float, and_, cast, func, select
from sqlalchemy.orm import Session

from .db import utcnow
from .models import AppMetricPoint, Container, LogLine, Monitor, MonitorCheck, RumEvent, Server, ServerMetric, Span


class QueryError(ValueError):
    pass


SOURCES = {
    "transaction": {
        "table": Span, "ts": Span.start_ts, "org": Span.organization_id, "extra": (Span.is_root.is_(True),),
        "fields": {"service": Span.service, "name": Span.name, "duration": Span.duration_ms, "error": Span.error, "method": Span.http_method,
                   "route": Span.http_route, "status": Span.http_status, "host": Span.host_name, "version": Span.service_version},
    },
    "span": {
        "table": Span, "ts": Span.start_ts, "org": Span.organization_id, "extra": (),
        "fields": {"service": Span.service, "name": Span.name, "duration": Span.duration_ms, "error": Span.error, "category": Span.category,
                   "peer": Span.peer, "db": Span.db_system, "statement": Span.db_statement, "kind": Span.kind, "host": Span.host_name},
    },
    "log": {
        "table": LogLine, "ts": LogLine.ts, "org": LogLine.organization_id, "extra": (),
        "fields": {"level": LogLine.level, "message": LogLine.message, "service": LogLine.service, "trace_id": LogLine.trace_id,
                   "source": Container.name, "server": Server.name},
        "joins": {"source": (Container, Container.id == LogLine.container_id), "server": (Server, Server.id == LogLine.server_id)},
    },
    "hostsample": {
        "table": ServerMetric, "ts": ServerMetric.ts, "org": ServerMetric.organization_id, "extra": (),
        "fields": {"cpu": ServerMetric.cpu_percent, "memory": ServerMetric.mem_percent, "disk": ServerMetric.disk_percent_max, "swap": ServerMetric.swap_percent,
                   "load1": ServerMetric.load1, "net_rx": ServerMetric.net_rx_rate, "net_tx": ServerMetric.net_tx_rate, "processes": ServerMetric.procs_total,
                   "server": Server.name},
        "joins": {"server": (Server, Server.id == ServerMetric.server_id)},
    },
    "metric": {
        "table": AppMetricPoint, "ts": AppMetricPoint.ts, "org": AppMetricPoint.organization_id, "extra": (),
        "fields": {"name": AppMetricPoint.name, "service": AppMetricPoint.service, "value": AppMetricPoint.value, "unit": AppMetricPoint.unit},
    },
    "pageview": {
        "table": RumEvent, "ts": RumEvent.ts, "org": RumEvent.organization_id, "extra": (),
        "fields": {"app": RumEvent.app, "page": RumEvent.page, "kind": RumEvent.kind, "name": RumEvent.name, "value": RumEvent.value,
                   "browser": RumEvent.browser, "device": RumEvent.device, "message": RumEvent.message},
    },
    "check": {
        "table": MonitorCheck, "ts": MonitorCheck.ts, "org": Monitor.organization_id, "extra": (),
        "fields": {"ok": MonitorCheck.ok, "response_ms": MonitorCheck.response_ms, "status": MonitorCheck.status_code, "monitor": Monitor.name},
        "joins": {"*": (Monitor, Monitor.id == MonitorCheck.monitor_id)},
    },
}
AGGS = ("count", "avg", "min", "max", "sum", "percentile", "uniquecount", "latest", "rate")
MAX_SINCE = timedelta(days=30)
TOKEN = re.compile(r"\s*(?:(?P<str>'(?:[^'\\]|\\.)*')|(?P<num>-?\d+(?:\.\d+)?)|(?P<op>!=|>=|<=|=|>|<|\(|\)|,|\*)|(?P<word>[A-Za-z_][A-Za-z0-9_.]*))", re.S)


@dataclass
class Select:
    agg: str
    field: str | None
    arg: float | None = None
    alias: str = ""


@dataclass
class Query:
    source: str
    selects: list[Select]
    where: list[tuple[str, str, object]] = field(default_factory=list)
    facet: str | None = None
    since: timedelta = timedelta(hours=1)
    timeseries: bool = False
    limit: int = 10


def _tokens(text: str) -> list[tuple[str, str]]:
    out, pos = [], 0
    text = text.strip().rstrip(";")
    while pos < len(text):
        m = TOKEN.match(text, pos)
        if not m or m.end() == pos:
            raise QueryError(f"Unexpected text near '{text[pos:pos + 15]}'")
        kind = m.lastgroup
        out.append((kind, m.group(kind)))
        pos = m.end()
    return out


def parse(text: str) -> Query:
    if len(text) > 2000:
        raise QueryError("Query is too long")
    toks = _tokens(text)
    i = 0

    def peek(n=0):
        return toks[i + n] if i + n < len(toks) else (None, None)

    def word(expected=None):
        nonlocal i
        k, v = peek()
        if k != "word" or (expected and v.lower() != expected):
            raise QueryError(f"Expected {expected.upper() if expected else 'a name'} near '{v or 'end of query'}'")
        i += 1
        return v

    def op(expected):
        nonlocal i
        k, v = peek()
        if k != "op" or v != expected:
            raise QueryError(f"Expected '{expected}' near '{v or 'end of query'}'")
        i += 1

    def _value():
        nonlocal i
        k, v = peek()
        if k == "str":
            out = v[1:-1].replace("\\'", "'")
        elif k == "num":
            out = float(v) if "." in v else int(v)
        elif k == "word" and v.lower() in ("true", "false"):
            out = v.lower() == "true"
        else:
            raise QueryError(f"Expected a value near '{v or 'end of query'}'")
        i += 1
        return out

    word("select")
    selects = []
    while True:
        fn = word().lower()
        if fn not in AGGS:
            raise QueryError(f"Unknown function '{fn}'. Use one of: {', '.join(AGGS)}")
        op("(")
        k, v = peek()
        fld, arg = None, None
        if k == "op" and v == "*":
            i += 1
        else:
            fld = word().lower()
            if fn == "percentile":
                op(",")
                k, v = peek()
                if k != "num":
                    raise QueryError("percentile(field, N) needs a number")
                arg = float(v)
                i += 1
                if not 0 < arg < 100:
                    raise QueryError("percentile must be between 0 and 100")
        op(")")
        if fn not in ("count", "rate") and fld is None:
            raise QueryError(f"{fn}() needs a field")
        label = f"{fn}({fld or '*'}{', ' + format(arg, 'g') if arg is not None else ''})"
        if peek()[0] == "word" and peek()[1].lower() == "as":
            i += 1
            k, v = peek()
            label = v.strip("'") if k == "str" else word()
            i += 1 if k == "str" else 0
        selects.append(Select(fn, fld, arg, label[:60]))
        if peek() == ("op", ","):
            i += 1
            continue
        break
    if len(selects) > 6:
        raise QueryError("At most 6 values per query")
    word("from")
    source = word().lower()
    if source not in SOURCES:
        raise QueryError(f"Unknown source '{source}'. Use one of: {', '.join(s.title() for s in SOURCES)}")
    q = Query(source, selects)
    fields = SOURCES[source]["fields"]
    for s in selects:
        if s.field and s.field not in fields:
            raise QueryError(f"{source.title()} has no field '{s.field}'. Fields: {', '.join(fields)}")
    while i < len(toks):
        kw = word().lower()
        if kw == "where":
            while True:
                f = word().lower()
                if f not in fields:
                    raise QueryError(f"{source.title()} has no field '{f}'")
                k, v = peek()
                if k == "word" and v.lower() in ("like", "in", "is"):
                    oper = v.lower()
                    i += 1
                    if oper == "is":
                        neg = peek()[0] == "word" and peek()[1].lower() == "not"
                        i += 1 if neg else 0
                        word("null")
                        q.where.append((f, "is not" if neg else "is", None))
                    elif oper == "in":
                        op("(")
                        vals = []
                        while True:
                            vals.append(_value())
                            if peek() == ("op", ","):
                                i += 1
                                continue
                            break
                        op(")")
                        q.where.append((f, "in", vals[:50]))
                    else:
                        q.where.append((f, "like", _value()))
                elif k == "op" and v in ("=", "!=", ">", ">=", "<", "<="):
                    i += 1
                    q.where.append((f, v, _value()))
                else:
                    raise QueryError(f"Expected a comparison after '{f}'")
                if peek()[0] == "word" and peek()[1].lower() == "and":
                    i += 1
                    continue
                break
        elif kw == "facet":
            f = word().lower()
            if f not in fields:
                raise QueryError(f"{source.title()} has no field '{f}'")
            q.facet = f
        elif kw == "since":
            k, v = peek()
            if k != "num":
                raise QueryError("SINCE needs a number, e.g. SINCE 3 hours ago")
            i += 1
            n = float(v)
            unit = word().lower().rstrip("s")
            mult = {"minute": 60, "hour": 3600, "day": 86400, "week": 604800}.get(unit)
            if mult is None:
                raise QueryError("SINCE unit must be minutes, hours, days or weeks")
            if peek()[0] == "word" and peek()[1].lower() == "ago":
                i += 1
            q.since = min(timedelta(seconds=n * mult), MAX_SINCE)
            if q.since.total_seconds() < 60:
                raise QueryError("SINCE must be at least one minute")
        elif kw == "timeseries":
            q.timeseries = True
            if peek()[0] == "word" and peek()[1].lower() == "auto":
                i += 1
        elif kw == "limit":
            k, v = peek()
            if k != "num":
                raise QueryError("LIMIT needs a number")
            i += 1
            q.limit = max(1, min(int(float(v)), 100))
        else:
            raise QueryError(f"Unexpected '{kw}'. Expected WHERE, FACET, SINCE, TIMESERIES or LIMIT")
    return q


def _join_needed(src: dict, names: set[str]):
    joins = src.get("joins", {})
    out = []
    if "*" in joins:
        out.append(joins["*"])
    for n in names:
        if n in joins and joins[n] not in out:
            out.append(joins[n])
    return out


def _agg(src: dict, s: Select, minutes: float):
    col = src["fields"].get(s.field) if s.field else None
    if s.agg == "count":
        return func.count(col) if col is not None else func.count()
    if s.agg == "rate":
        return func.count() / max(minutes, 1.0)
    if s.agg == "uniquecount":
        return func.count(func.distinct(col))
    if s.agg == "percentile":
        return func.percentile_cont(s.arg / 100.0).within_group(cast(col, Float))
    if s.agg == "latest":
        return func.max(col)  # fine for gauges; the UI uses it for "current" tiles
    numeric = cast(col, Float)
    return {"avg": func.avg, "min": func.min, "max": func.max, "sum": func.sum}[s.agg](numeric)


def _cond(col, oper, val):
    if oper == "is":
        return col.is_(None)
    if oper == "is not":
        return col.is_not(None)
    if oper == "in":
        return col.in_(val)
    if oper == "like":
        return col.ilike(str(val))
    if isinstance(val, bool) or val is None:
        if oper not in ("=", "!="):
            raise QueryError("true/false can only be compared with = or !=")
        return col.is_(val) if oper == "=" else col.is_not(val)
    if oper == "=":
        return col == val
    if oper == "!=":
        return col != val
    if oper == ">":
        return col > val
    if oper == ">=":
        return col >= val
    if oper == "<":
        return col < val
    return col <= val


def bucket_seconds(since: timedelta) -> int:
    target = since.total_seconds() / 60
    for b in (60, 300, 600, 1800, 3600, 3 * 3600, 6 * 3600, 86400):
        if b >= target:
            return b
    return 86400


def run(db: Session, org_id, text: str, now: datetime | None = None) -> dict:
    q = parse(text)
    now = now or utcnow()
    src = SOURCES[q.source]
    start = now - q.since
    minutes = q.since.total_seconds() / 60
    fields = src["fields"]
    used = {s.field for s in q.selects if s.field} | {w[0] for w in q.where} | ({q.facet} if q.facet else set())
    cols = [_agg(src, s, minutes).label(f"v{n}") for n, s in enumerate(q.selects)]
    base = select()
    conds = [src["org"] == org_id, src["ts"] >= start, src["ts"] <= now, *src["extra"]]
    for f, oper, val in q.where:
        conds.append(_cond(fields[f], oper, val))
    group = []
    lead = []
    if q.timeseries:
        b = bucket_seconds(q.since)
        if q.timeseries and any(s.agg == "rate" for s in q.selects):
            cols = [(_agg(src, s, b / 60) if s.agg == "rate" else _agg(src, s, minutes)).label(f"v{n}") for n, s in enumerate(q.selects)]
        tcol = func.date_bin(timedelta(seconds=b), src["ts"], datetime(2000, 1, 1, tzinfo=timezone.utc)).label("bucket_ts")
        lead.append(tcol)
        group.append(tcol)
    if q.facet:
        fcol = fields[q.facet].label("facet")
        lead.append(fcol)
        group.append(fcol)
    stmt = base.add_columns(*lead, *cols).select_from(src["table"])
    for tbl, on in _join_needed(src, used):
        stmt = stmt.join(tbl, on, isouter=tbl is not Monitor)
    stmt = stmt.where(and_(*conds))
    if q.facet:
        # keep the top facets by the first value over the whole range
        top_stmt = select(fields[q.facet].label("facet"), _agg(src, q.selects[0], minutes).label("v")).select_from(src["table"])
        for tbl, on in _join_needed(src, used):
            top_stmt = top_stmt.join(tbl, on, isouter=tbl is not Monitor)
        top_stmt = top_stmt.where(and_(*conds)).group_by(fields[q.facet]).order_by(func.coalesce(_agg(src, q.selects[0], minutes), 0).desc()).limit(q.limit)
        top = [r.facet for r in db.execute(top_stmt)]
        stmt = stmt.where(fields[q.facet].in_(top) if top else fields[q.facet].is_(None))
    if group:
        stmt = stmt.group_by(*group).order_by(*group)
    rows = db.execute(stmt.limit(5000)).all()
    names = [s.alias for s in q.selects]

    def num(v):
        if v is None:
            return None
        return round(float(v), 4) if not isinstance(v, bool) else v

    out = {"source": q.source, "since": start, "until": now, "columns": names, "facet": q.facet, "timeseries": q.timeseries}
    if q.timeseries:
        out["bucket_seconds"] = bucket_seconds(q.since)
        series: dict = {}
        for r in rows:
            key = str(r.facet) if q.facet else None
            series.setdefault(key, []).append({"t": r.bucket_ts, **{names[n]: num(getattr(r, f"v{n}")) for n in range(len(names))}})
        out["series"] = [{"facet": k, "points": v} for k, v in series.items()]
    elif q.facet:
        out["rows"] = [{"facet": r.facet, **{names[n]: num(getattr(r, f"v{n}")) for n in range(len(names))}} for r in rows]
        out["rows"].sort(key=lambda x: -(x[names[0]] or 0))
    else:
        r = rows[0] if rows else None
        out["rows"] = [{names[n]: num(getattr(r, f"v{n}")) if r else None for n in range(len(names))}]
    return out
