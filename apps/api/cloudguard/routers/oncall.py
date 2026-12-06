"""Maintenance windows, on-call schedules and escalation policies."""

import uuid
from datetime import date, datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import Field, field_validator
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from .. import audit, oncall
from ..db import get_db, utcnow
from ..deps import OrgCtx, get_server, not_found, org_ctx, require
from ..models import Alert, EscalationPolicy, MaintenanceWindow, Monitor, NotificationChannel, OnCallSchedule, OrganizationMember, Server, User
from ..schemas import Strict

router = APIRouter(prefix="/api/v1", tags=["on-call"])


def _members(db: Session, org_id) -> dict[str, User]:
    rows = db.execute(select(User).join(OrganizationMember, OrganizationMember.user_id == User.id).where(OrganizationMember.organization_id == org_id)).scalars()
    return {str(u.id): u for u in rows}


def _person(users: dict, uid: str | None) -> dict | None:
    u = users.get(str(uid)) if uid else None
    return {"id": str(u.id), "name": u.name or u.email, "email": u.email, "has_phone": bool(u.phone)} if u else None


# ------------------------------------------------------------------ maintenance windows
class WindowIn(Strict):
    name: str = Field(min_length=1, max_length=120)
    reason: str | None = Field(default=None, max_length=500)
    server_id: uuid.UUID | None = None
    monitor_id: uuid.UUID | None = None
    service: str | None = Field(default=None, max_length=120)
    starts_at: datetime | None = None  # default: now
    ends_at: datetime | None = None
    duration_minutes: int | None = Field(default=None, ge=5, le=30 * 24 * 60)  # alternative to ends_at


def window_out(w: MaintenanceWindow, names: dict, now: datetime) -> dict:
    state = "active" if w.starts_at <= now < w.ends_at else "scheduled" if w.starts_at > now else "ended"
    return {"id": str(w.id), "name": w.name, "reason": w.reason, "server_id": str(w.server_id) if w.server_id else None,
            "monitor_id": str(w.monitor_id) if w.monitor_id else None, "service": w.service, "scope": names.get(w.id) or "Everything",
            "starts_at": w.starts_at, "ends_at": w.ends_at, "state": state, "created_at": w.created_at}


def _scope_names(db: Session, rows: list[MaintenanceWindow]) -> dict:
    srv = {s.id: s.name for s in db.scalars(select(Server).where(Server.id.in_([w.server_id for w in rows if w.server_id])))}
    mon = {m.id: m.name for m in db.scalars(select(Monitor).where(Monitor.id.in_([w.monitor_id for w in rows if w.monitor_id])))}
    out = {}
    for w in rows:
        parts = [f"host {srv.get(w.server_id, '?')}" if w.server_id else None, f"check {mon.get(w.monitor_id, '?')}" if w.monitor_id else None,
                 f"service {w.service}" if w.service else None]
        out[w.id] = ", ".join(p for p in parts if p)
    return out


@router.get("/maintenance-windows")
def list_windows(include_ended: bool = False, ctx: OrgCtx = Depends(org_ctx), db: Session = Depends(get_db)):
    now = utcnow()
    q = select(MaintenanceWindow).where(MaintenanceWindow.organization_id == ctx.org_id)
    if not include_ended:
        q = q.where(MaintenanceWindow.ends_at > now - timedelta(days=1))
    rows = db.scalars(q.order_by(MaintenanceWindow.starts_at.desc()).limit(200)).all()
    names = _scope_names(db, rows)
    return {"items": [window_out(w, names, now) for w in rows]}


@router.post("/maintenance-windows", status_code=201)
def create_window(body: WindowIn, request: Request, ctx: OrgCtx = Depends(require("operator")), db: Session = Depends(get_db)):
    now = utcnow()
    start = body.starts_at or now
    if start.tzinfo is None:
        raise HTTPException(status_code=422, detail="Times need a time zone (ISO 8601 with offset)")
    end = body.ends_at or (start + timedelta(minutes=body.duration_minutes or 60))
    if end <= start or end <= now:
        raise HTTPException(status_code=422, detail="The window must end after it starts and in the future")
    if end - start > timedelta(days=30):
        raise HTTPException(status_code=422, detail="A window can last at most 30 days")
    if body.server_id:
        get_server(db, ctx, body.server_id)
    if body.monitor_id and db.scalar(select(Monitor.id).where(Monitor.id == body.monitor_id, Monitor.organization_id == ctx.org_id)) is None:
        raise not_found("Monitor")
    w = MaintenanceWindow(organization_id=ctx.org_id, name=body.name, reason=body.reason, server_id=body.server_id, monitor_id=body.monitor_id,
                          service=body.service or None, starts_at=start, ends_at=end, created_by=ctx.user.id)
    db.add(w)
    db.flush()
    audit.record(db, "maintenance.created", request=request, org_id=ctx.org_id, actor_id=ctx.user.id, resource_type="maintenance", resource_id=w.id,
                 meta={"ends_at": end.isoformat()})
    db.commit()
    return window_out(w, _scope_names(db, [w]), now)


def _get_window(db: Session, ctx: OrgCtx, wid: uuid.UUID) -> MaintenanceWindow:
    w = db.scalar(select(MaintenanceWindow).where(MaintenanceWindow.id == wid, MaintenanceWindow.organization_id == ctx.org_id))
    if w is None:
        raise not_found("Maintenance window")
    return w


@router.post("/maintenance-windows/{wid}/end")
def end_window(wid: uuid.UUID, request: Request, ctx: OrgCtx = Depends(require("operator")), db: Session = Depends(get_db)):
    w = _get_window(db, ctx, wid)
    now = utcnow()
    if w.ends_at > now:
        w.ends_at = max(now, w.starts_at)
        # alerts deferred to the old end time page now if they are still open
        db.execute(update(Alert).where(Alert.organization_id == ctx.org_id, Alert.next_escalation_at > now, Alert.state == "triggered").values(next_escalation_at=now))
    audit.record(db, "maintenance.ended", request=request, org_id=ctx.org_id, actor_id=ctx.user.id, resource_type="maintenance", resource_id=w.id)
    db.commit()
    return window_out(w, _scope_names(db, [w]), now)


@router.delete("/maintenance-windows/{wid}")
def delete_window(wid: uuid.UUID, request: Request, ctx: OrgCtx = Depends(require("operator")), db: Session = Depends(get_db)):
    w = _get_window(db, ctx, wid)
    db.delete(w)
    audit.record(db, "maintenance.deleted", request=request, org_id=ctx.org_id, actor_id=ctx.user.id, resource_type="maintenance", resource_id=w.id)
    db.commit()
    return {"ok": True}


# ------------------------------------------------------------------ schedules
class OverrideIn(Strict):
    user_id: uuid.UUID
    starts_at: datetime
    ends_at: datetime


class ScheduleIn(Strict):
    name: str = Field(min_length=1, max_length=120)
    timezone: str = Field(default="UTC", max_length=64)
    rotation: Literal["daily", "weekly"] = "weekly"
    handoff_time: str = Field(default="09:00", pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")
    handoff_weekday: int = Field(default=0, ge=0, le=6)
    anchor_date: date | None = None
    participants: list[uuid.UUID] = Field(default_factory=list, max_length=50)
    overrides: list[OverrideIn] = Field(default_factory=list, max_length=100)

    @field_validator("timezone")
    @classmethod
    def _tz(cls, v: str) -> str:
        try:
            ZoneInfo(v)
        except (ZoneInfoNotFoundError, ValueError) as e:
            raise ValueError("unknown time zone") from e
        return v


def schedule_out(s: OnCallSchedule, users: dict, now: datetime) -> dict:
    return {
        "id": str(s.id), "name": s.name, "timezone": s.timezone, "rotation": s.rotation, "handoff_time": s.handoff_time,
        "handoff_weekday": s.handoff_weekday, "anchor_date": s.anchor_date,
        "participants": [_person(users, p) or {"id": p, "name": "(removed member)", "email": "", "has_phone": False} for p in s.participants or []],
        "overrides": [{**o, "user": _person(users, o.get("user_id"))} for o in s.overrides or [] if datetime.fromisoformat(o["ends_at"]) > now],
        "on_call_now": _person(users, oncall.on_call(s, now)),
        "upcoming": [{**x, "user": _person(users, x["user_id"])} for x in oncall.shifts(s, now, 6)],
    }


def _apply_schedule(db: Session, ctx: OrgCtx, s: OnCallSchedule, body: ScheduleIn) -> None:
    members = _members(db, ctx.org_id)
    people = [str(p) for p in body.participants]
    for p in people + [str(o.user_id) for o in body.overrides]:
        if p not in members:
            raise HTTPException(status_code=422, detail="Every person must be a member of this organization")
    for o in body.overrides:
        if o.starts_at.tzinfo is None or o.ends_at <= o.starts_at:
            raise HTTPException(status_code=422, detail="Override times need a time zone and must end after they start")
    s.name, s.timezone, s.rotation, s.handoff_time, s.handoff_weekday = body.name, body.timezone, body.rotation, body.handoff_time, body.handoff_weekday
    s.anchor_date = body.anchor_date or s.anchor_date or utcnow().date()
    s.participants = people
    s.overrides = [{"user_id": str(o.user_id), "starts_at": o.starts_at.isoformat(), "ends_at": o.ends_at.isoformat()} for o in body.overrides]


@router.get("/oncall/schedules")
def list_schedules(ctx: OrgCtx = Depends(org_ctx), db: Session = Depends(get_db)):
    users, now = _members(db, ctx.org_id), utcnow()
    rows = db.scalars(select(OnCallSchedule).where(OnCallSchedule.organization_id == ctx.org_id).order_by(OnCallSchedule.name)).all()
    return {"items": [schedule_out(s, users, now) for s in rows]}


@router.post("/oncall/schedules", status_code=201)
def create_schedule(body: ScheduleIn, request: Request, ctx: OrgCtx = Depends(require("admin")), db: Session = Depends(get_db)):
    s = OnCallSchedule(organization_id=ctx.org_id)
    _apply_schedule(db, ctx, s, body)
    db.add(s)
    db.flush()
    audit.record(db, "oncall.schedule_created", request=request, org_id=ctx.org_id, actor_id=ctx.user.id, resource_type="schedule", resource_id=s.id)
    db.commit()
    return schedule_out(s, _members(db, ctx.org_id), utcnow())


def _get_schedule(db: Session, ctx: OrgCtx, sid: uuid.UUID) -> OnCallSchedule:
    s = db.scalar(select(OnCallSchedule).where(OnCallSchedule.id == sid, OnCallSchedule.organization_id == ctx.org_id))
    if s is None:
        raise not_found("Schedule")
    return s


@router.put("/oncall/schedules/{sid}")
def update_schedule(sid: uuid.UUID, body: ScheduleIn, request: Request, ctx: OrgCtx = Depends(require("admin")), db: Session = Depends(get_db)):
    s = _get_schedule(db, ctx, sid)
    _apply_schedule(db, ctx, s, body)
    audit.record(db, "oncall.schedule_updated", request=request, org_id=ctx.org_id, actor_id=ctx.user.id, resource_type="schedule", resource_id=s.id)
    db.commit()
    return schedule_out(s, _members(db, ctx.org_id), utcnow())


@router.delete("/oncall/schedules/{sid}")
def delete_schedule(sid: uuid.UUID, request: Request, ctx: OrgCtx = Depends(require("admin")), db: Session = Depends(get_db)):
    s = _get_schedule(db, ctx, sid)
    db.delete(s)
    audit.record(db, "oncall.schedule_deleted", request=request, org_id=ctx.org_id, actor_id=ctx.user.id, resource_type="schedule", resource_id=s.id)
    db.commit()
    return {"ok": True}


@router.get("/oncall/now")
def who_is_on_call(ctx: OrgCtx = Depends(org_ctx), db: Session = Depends(get_db)):
    users, now = _members(db, ctx.org_id), utcnow()
    rows = db.scalars(select(OnCallSchedule).where(OnCallSchedule.organization_id == ctx.org_id).order_by(OnCallSchedule.name)).all()
    return {"items": [{"schedule_id": str(s.id), "schedule": s.name, "user": _person(users, oncall.on_call(s, now))} for s in rows]}


# ------------------------------------------------------------------ escalation policies
class TargetIn(Strict):
    type: Literal["user", "schedule", "channel"]
    id: uuid.UUID


class StepIn(Strict):
    delay_minutes: int = Field(default=0, ge=0, le=24 * 60)
    targets: list[TargetIn] = Field(min_length=1, max_length=20)


class PolicyIn(Strict):
    name: str = Field(min_length=1, max_length=120)
    steps: list[StepIn] = Field(min_length=1, max_length=oncall.MAX_STEPS)
    repeat: int = Field(default=0, ge=0, le=10)
    min_severity: Literal["info", "warning", "critical"] = "critical"
    is_default: bool = False


def policy_out(p: EscalationPolicy, names: dict) -> dict:
    return {"id": str(p.id), "name": p.name, "repeat": p.repeat, "min_severity": p.min_severity, "is_default": p.is_default, "created_at": p.created_at,
            "steps": [{"delay_minutes": st.get("delay_minutes", 0),
                       "targets": [{**t, "name": names.get((t["type"], t["id"]), "(deleted)")} for t in st.get("targets", [])]} for st in p.steps]}


def _target_names(db: Session, org_id) -> dict:
    names = {("user", k): (u.name or u.email) for k, u in _members(db, org_id).items()}
    names |= {("schedule", str(s.id)): s.name for s in db.scalars(select(OnCallSchedule).where(OnCallSchedule.organization_id == org_id))}
    names |= {("channel", str(c.id)): c.name for c in db.scalars(select(NotificationChannel).where(NotificationChannel.organization_id == org_id))}
    return names


def _apply_policy(db: Session, ctx: OrgCtx, p: EscalationPolicy, body: PolicyIn) -> None:
    names = _target_names(db, ctx.org_id)
    for st in body.steps:
        for t in st.targets:
            if (t.type, str(t.id)) not in names:
                raise HTTPException(status_code=422, detail=f"Unknown {t.type} in step targets")
    p.name, p.repeat, p.min_severity = body.name, body.repeat, body.min_severity
    p.steps = [{"delay_minutes": st.delay_minutes, "targets": [{"type": t.type, "id": str(t.id)} for t in st.targets]} for st in body.steps]
    if body.is_default:
        db.execute(update(EscalationPolicy).where(EscalationPolicy.organization_id == ctx.org_id, EscalationPolicy.id != p.id).values(is_default=False))
    p.is_default = body.is_default


@router.get("/oncall/policies")
def list_policies(ctx: OrgCtx = Depends(org_ctx), db: Session = Depends(get_db)):
    names = _target_names(db, ctx.org_id)
    rows = db.scalars(select(EscalationPolicy).where(EscalationPolicy.organization_id == ctx.org_id).order_by(EscalationPolicy.name)).all()
    return {"items": [policy_out(p, names) for p in rows]}


@router.post("/oncall/policies", status_code=201)
def create_policy(body: PolicyIn, request: Request, ctx: OrgCtx = Depends(require("admin")), db: Session = Depends(get_db)):
    p = EscalationPolicy(id=uuid.uuid4(), organization_id=ctx.org_id)
    _apply_policy(db, ctx, p, body)
    db.add(p)
    db.flush()
    audit.record(db, "oncall.policy_created", request=request, org_id=ctx.org_id, actor_id=ctx.user.id, resource_type="escalation_policy", resource_id=p.id)
    db.commit()
    return policy_out(p, _target_names(db, ctx.org_id))


def _get_policy(db: Session, ctx: OrgCtx, pid: uuid.UUID) -> EscalationPolicy:
    p = db.scalar(select(EscalationPolicy).where(EscalationPolicy.id == pid, EscalationPolicy.organization_id == ctx.org_id))
    if p is None:
        raise not_found("Escalation policy")
    return p


@router.put("/oncall/policies/{pid}")
def update_policy(pid: uuid.UUID, body: PolicyIn, request: Request, ctx: OrgCtx = Depends(require("admin")), db: Session = Depends(get_db)):
    p = _get_policy(db, ctx, pid)
    _apply_policy(db, ctx, p, body)
    audit.record(db, "oncall.policy_updated", request=request, org_id=ctx.org_id, actor_id=ctx.user.id, resource_type="escalation_policy", resource_id=p.id)
    db.commit()
    return policy_out(p, _target_names(db, ctx.org_id))


@router.delete("/oncall/policies/{pid}")
def delete_policy(pid: uuid.UUID, request: Request, ctx: OrgCtx = Depends(require("admin")), db: Session = Depends(get_db)):
    p = _get_policy(db, ctx, pid)
    db.execute(update(Alert).where(Alert.escalation_policy_id == p.id).values(next_escalation_at=None))
    db.delete(p)
    audit.record(db, "oncall.policy_deleted", request=request, org_id=ctx.org_id, actor_id=ctx.user.id, resource_type="escalation_policy", resource_id=p.id)
    db.commit()
    return {"ok": True}
