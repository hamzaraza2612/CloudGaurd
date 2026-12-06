"""On-call rotations, maintenance windows and alert escalation.

An escalation policy is a list of steps. Each step waits `delay_minutes` after the previous one and then pages its
targets: people, whoever is on call in a schedule, or an alert channel. It stops as soon as someone acknowledges or
the alert resolves, pauses while the alert is snoozed or in a maintenance window, and can repeat the whole list.
"""

import logging
import uuid
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import channels, emailer
from .config import get_settings
from .crypto import decrypt_json
from .db import utcnow
from .models import Alert, AlertEvent, AlertRule, EscalationPolicy, MaintenanceWindow, Notification, NotificationChannel, OnCallSchedule, OrganizationMember, User

log = logging.getLogger("cloudguard.oncall")
SEV_RANK = {"info": 0, "warning": 1, "critical": 2}
MAX_STEPS = 10


# ------------------------------------------------------------------ schedules
def _tz(name: str):
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return timezone.utc


def shift_length(s: OnCallSchedule) -> timedelta:
    return timedelta(days=1 if s.rotation == "daily" else 7)


def first_handoff(s: OnCallSchedule) -> datetime:
    """The first handoff at or after the anchor date, in the schedule's time zone."""
    hh, mm = (int(x) for x in s.handoff_time.split(":"))
    d: date = s.anchor_date
    if s.rotation == "weekly":
        d = d + timedelta(days=(s.handoff_weekday - d.weekday()) % 7)
    return datetime(d.year, d.month, d.day, hh, mm, tzinfo=_tz(s.timezone))


def rotation_user(s: OnCallSchedule, at: datetime) -> str | None:
    people = [p for p in (s.participants or []) if p]
    if not people:
        return None
    start = first_handoff(s)
    local = at.astimezone(start.tzinfo)
    if local < start:
        return people[-1]  # before the first handoff the last person still holds the pager
    # count shifts in local wall-clock time so a DST change does not shift the handoff hour
    naive_start, naive_now = start.replace(tzinfo=None), local.replace(tzinfo=None)
    n = int((naive_now - naive_start) // shift_length(s))
    return people[n % len(people)]


def on_call(s: OnCallSchedule, at: datetime | None = None) -> str | None:
    at = at or utcnow()
    for o in s.overrides or []:
        try:
            if datetime.fromisoformat(o["starts_at"]) <= at < datetime.fromisoformat(o["ends_at"]):
                return o["user_id"]
        except (KeyError, ValueError, TypeError):
            continue
    return rotation_user(s, at)


def shifts(s: OnCallSchedule, start: datetime, count: int = 8) -> list[dict]:
    """Upcoming shifts (rotation only, overrides are listed separately)."""
    people = [p for p in (s.participants or []) if p]
    if not people:
        return []
    first = first_handoff(s)
    length = shift_length(s)
    naive_first = first.replace(tzinfo=None)
    local = max(start.astimezone(first.tzinfo), first)
    n = int((local.replace(tzinfo=None) - naive_first) // length)
    out = []
    for i in range(n, n + count):
        a = (naive_first + i * length).replace(tzinfo=first.tzinfo)
        b = (naive_first + (i + 1) * length).replace(tzinfo=first.tzinfo)
        out.append({"user_id": people[i % len(people)], "starts_at": a.astimezone(timezone.utc), "ends_at": b.astimezone(timezone.utc)})
    return out


# ------------------------------------------------------------------ maintenance
def active_window(db: Session, a: Alert, at: datetime | None = None) -> MaintenanceWindow | None:
    at = at or utcnow()
    q = select(MaintenanceWindow).where(MaintenanceWindow.organization_id == a.organization_id, MaintenanceWindow.starts_at <= at, MaintenanceWindow.ends_at > at)
    for w in db.scalars(q.order_by(MaintenanceWindow.ends_at.desc())):
        everything = w.server_id is None and w.monitor_id is None and not w.service
        if everything or (w.server_id and w.server_id == a.server_id) or (w.monitor_id and w.monitor_id == a.monitor_id) or (w.service and w.service == a.service):
            return w
    return None


# ------------------------------------------------------------------ escalation
def policy_for(db: Session, a: Alert, rule: AlertRule | None) -> EscalationPolicy | None:
    p = None
    if rule is not None and rule.escalation_policy_id:
        p = db.scalar(select(EscalationPolicy).where(EscalationPolicy.id == rule.escalation_policy_id, EscalationPolicy.organization_id == a.organization_id))
    if p is None:
        p = db.scalar(select(EscalationPolicy).where(EscalationPolicy.organization_id == a.organization_id, EscalationPolicy.is_default.is_(True)).limit(1))
    if p is None or not p.steps or SEV_RANK.get(a.severity, 0) < SEV_RANK.get(p.min_severity, 2):
        return None
    return p


def start(db: Session, a: Alert, rule: AlertRule | None) -> None:
    p = policy_for(db, a, rule)
    if p is None:
        return
    a.escalation_policy_id, a.escalation_step, a.escalation_round = p.id, 0, 0
    a.next_escalation_at = a.triggered_at + timedelta(minutes=int(p.steps[0].get("delay_minutes", 0)))


def stop(a: Alert) -> None:
    a.next_escalation_at = None


def _page_text(a: Alert, step: int, rnd: int) -> tuple[str, str, str]:
    url = f"{get_settings().public_url.rstrip('/')}/alerts/{a.id}"
    subject = f"[CloudGuard {a.severity.upper()}] {a.title}"
    body = (f"{a.title}\n\nSeverity: {a.severity}\nTriggered: {a.triggered_at:%Y-%m-%d %H:%M UTC}\n"
            f"Escalation step {step + 1}" + (f", round {rnd + 1}" if rnd else "") + f"\n\nAcknowledge to stop paging: {url}")
    sms = f"CloudGuard {a.severity.upper()}: {a.title[:120]} - ack: {url}"
    return subject, body, sms


def _sms_account(db: Session, org_id) -> dict | None:
    """People are texted through the first enabled SMS channel's provider account."""
    ch = db.scalar(select(NotificationChannel).where(NotificationChannel.organization_id == org_id, NotificationChannel.kind == "sms",
                                                     NotificationChannel.enabled.is_(True)).order_by(NotificationChannel.created_at).limit(1))
    if ch is None:
        return None
    try:
        return decrypt_json(ch.config_encrypted)
    except ValueError:
        return None


def resolve_targets(db: Session, org_id, targets: list[dict], at: datetime) -> tuple[list[User], list[NotificationChannel], list[str]]:
    """People (deduplicated, members only), channels, and notes about targets that could not be paged."""
    members = {str(m.user_id) for m in db.scalars(select(OrganizationMember).where(OrganizationMember.organization_id == org_id))}
    user_ids, chans, notes = [], [], []
    for t in targets:
        kind, tid = t.get("type"), str(t.get("id") or "")
        if kind == "user":
            user_ids.append(tid)
        elif kind == "schedule":
            s = db.scalar(select(OnCallSchedule).where(OnCallSchedule.id == _uuid(tid), OnCallSchedule.organization_id == org_id))
            who = on_call(s, at) if s else None
            if who:
                user_ids.append(who)
            else:
                notes.append(f"schedule {s.name if s else tid} has nobody on call")
        elif kind == "channel":
            ch = db.scalar(select(NotificationChannel).where(NotificationChannel.id == _uuid(tid), NotificationChannel.organization_id == org_id))
            if ch and ch.enabled:
                chans.append(ch)
    seen, users = set(), []
    for uid in user_ids:
        if uid in seen or uid not in members:
            continue
        seen.add(uid)
        u = db.get(User, _uuid(uid))
        if u and u.is_active:
            users.append(u)
    return users, chans, notes


def _uuid(v):
    try:
        return uuid.UUID(str(v))
    except ValueError:
        return None


def page(db: Session, a: Alert, step: int, rnd: int, targets: list[dict]) -> dict:
    now = utcnow()
    users, chans, notes = resolve_targets(db, a.organization_id, targets, now)
    subject, body, sms_text = _page_text(a, step, rnd)
    sms_cfg = _sms_account(db, a.organization_id)
    sent, failed = [], list(notes)
    for u in users:
        who = u.name or u.email
        db.add(Notification(organization_id=a.organization_id, user_id=u.id, alert_id=a.id, title=f"Paged: {a.title}"[:255]))
        how = ["app"]
        if emailer.email_configured() and emailer.send(u.email, subject, body):
            how.append("email")
        if u.phone and sms_cfg:
            try:
                channels.send_sms(sms_cfg, u.phone, sms_text)
                how.append("sms")
            except (channels.DeliveryError, KeyError) as exc:
                failed.append(f"SMS to {who}: {str(exc)[:120]}")
        sent.append(f"{who} ({', '.join(how)})")
    payload = channels.alert_payload(db, a)
    for ch in chans:
        try:
            channels.send(ch.kind, decrypt_json(ch.config_encrypted), "triggered", payload)
            ch.last_sent_at, ch.last_error = now, None
            sent.append(f"channel {ch.name}")
        except (channels.DeliveryError, ValueError, KeyError) as exc:
            ch.last_error, ch.last_error_at = str(exc)[:500], now
            failed.append(f"channel {ch.name}: {str(exc)[:120]}")
    db.add(AlertEvent(organization_id=a.organization_id, alert_id=a.id, event="escalated",
                      data={"step": step + 1, "round": rnd + 1, "paged": sent, "failed": failed}))
    return {"paged": len(sent), "failed": len(failed)}


def run(db: Session) -> dict:
    """Run every escalation step that is due. Safe to run concurrently: rows are locked and skipped if busy."""
    now = utcnow()
    done = {"steps": 0, "paged": 0, "deferred": 0}
    due = db.scalars(select(Alert).where(Alert.next_escalation_at.is_not(None), Alert.next_escalation_at <= now)
                     .order_by(Alert.next_escalation_at).limit(200).with_for_update(skip_locked=True)).all()
    for a in due:
        if a.state != "triggered":
            stop(a)
            continue
        if a.snoozed_until and a.snoozed_until > now:
            a.next_escalation_at = a.snoozed_until
            done["deferred"] += 1
            continue
        w = active_window(db, a, now)
        if w is not None:
            a.next_escalation_at = w.ends_at  # page when the window ends if the problem is still there
            done["deferred"] += 1
            continue
        p = db.get(EscalationPolicy, a.escalation_policy_id) if a.escalation_policy_id else None
        if p is None or not p.steps:
            stop(a)
            continue
        steps = p.steps[:MAX_STEPS]
        step = min(a.escalation_step, len(steps) - 1)
        r = page(db, a, step, a.escalation_round, steps[step].get("targets") or [])
        done["steps"] += 1
        done["paged"] += r["paged"]
        nxt, rnd = step + 1, a.escalation_round
        if nxt >= len(steps):
            if rnd >= p.repeat:
                a.escalation_step, a.next_escalation_at = nxt, None
                continue
            nxt, rnd = 0, rnd + 1
        a.escalation_step, a.escalation_round = nxt, rnd
        # the first step of a repeated round waits as long as a normal step would, at least 5 minutes
        delay = int(steps[nxt].get("delay_minutes", 0)) if nxt else max(5, int(steps[0].get("delay_minutes", 0)))
        a.next_escalation_at = now + timedelta(minutes=delay)
    db.commit()
    return done

