import uuid
from datetime import timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from pydantic import Field

from .. import audit, incidents, oncall, ratelimit
from ..db import get_db, utcnow
from ..deps import OrgCtx, get_server, not_found, org_ctx, require
from ..models import Alert, AlertEvent, AlertRule, EscalationPolicy, IncidentAnalysis, Notification, Server, Slo, User
from ..schemas import PERCENT_METRICS, THRESHOLD_METRICS, AlertRuleIn, AlertRulePatch, Strict

router = APIRouter(prefix="/api/v1", tags=["alerts"])


def alert_out(a: Alert, server_name: str | None = None, users: dict | None = None) -> dict:
    users = users or {}
    return {
        "id": str(a.id), "rule_id": str(a.rule_id) if a.rule_id else None, "server_id": str(a.server_id) if a.server_id else None,
        "server_name": server_name, "container_id": str(a.container_id) if a.container_id else None, "metric": a.metric, "severity": a.severity,
        "monitor_id": str(a.monitor_id) if a.monitor_id else None, "service": a.service,
        "state": a.state, "title": a.title, "value": a.value, "threshold": a.threshold, "triggered_at": a.triggered_at,
        "acknowledged_at": a.acknowledged_at, "acknowledged_by": users.get(a.acknowledged_by), "resolved_at": a.resolved_at,
        "resolved_by": users.get(a.resolved_by), "resolve_reason": a.resolve_reason,
        "snoozed_until": a.snoozed_until, "suppressed": a.suppressed, "next_escalation_at": a.next_escalation_at,
        "escalation_policy_id": str(a.escalation_policy_id) if a.escalation_policy_id else None,
    }


def _users(db: Session, ids) -> dict:
    ids = {i for i in ids if i}
    return {u.id: (u.name or u.email) for u in db.scalars(select(User).where(User.id.in_(ids)))} if ids else {}


@router.get("/alerts")
def list_alerts(
    state: Literal["open", "triggered", "acknowledged", "resolved", "all"] = "open",
    server_id: uuid.UUID | None = None,
    limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0, le=100000),
    ctx: OrgCtx = Depends(org_ctx), db: Session = Depends(get_db),
):
    q = select(Alert, Server.name).outerjoin(Server, Server.id == Alert.server_id).where(Alert.organization_id == ctx.org_id)
    if state == "open":
        q = q.where(Alert.state != "resolved")
    elif state != "all":
        q = q.where(Alert.state == state)
    if server_id:
        q = q.where(Alert.server_id == server_id)
    rows = db.execute(q.order_by(Alert.triggered_at.desc()).limit(limit).offset(offset)).all()
    users = _users(db, [a.acknowledged_by for a, _ in rows] + [a.resolved_by for a, _ in rows])
    open_count = db.scalar(select(func.count()).select_from(Alert).where(Alert.organization_id == ctx.org_id, Alert.state != "resolved"))
    return {"items": [alert_out(a, n, users) for a, n in rows], "open_count": open_count}


def _get_alert(db: Session, ctx: OrgCtx, alert_id: uuid.UUID, lock: bool = False) -> Alert:
    q = select(Alert).where(Alert.id == alert_id, Alert.organization_id == ctx.org_id)
    a = db.scalar(q.with_for_update() if lock else q)
    if a is None:
        raise not_found("Alert")
    return a


@router.get("/alerts/{alert_id}")
def get_alert(alert_id: uuid.UUID, ctx: OrgCtx = Depends(org_ctx), db: Session = Depends(get_db)):
    a = _get_alert(db, ctx, alert_id)
    events = db.scalars(select(AlertEvent).where(AlertEvent.alert_id == a.id).order_by(AlertEvent.id)).all()
    users = _users(db, [a.acknowledged_by, a.resolved_by] + [e.actor_user_id for e in events])
    srv = db.get(Server, a.server_id) if a.server_id else None
    return {**alert_out(a, srv.name if srv else None, users),
            "events": [{"event": e.event, "actor": users.get(e.actor_user_id), "data": e.data, "created_at": e.created_at} for e in events]}


@router.get("/alerts/{alert_id}/explain")
def explain(alert_id: uuid.UUID, request: Request, ctx: OrgCtx = Depends(org_ctx), db: Session = Depends(get_db)):
    ratelimit.enforce(request, "explain", 60, str(ctx.org_id))
    a = _get_alert(db, ctx, alert_id)
    report = incidents.explain(db, a)
    last = db.scalar(select(IncidentAnalysis).where(IncidentAnalysis.alert_id == a.id, IncidentAnalysis.organization_id == ctx.org_id)
                     .order_by(IncidentAnalysis.created_at.desc()).limit(1))
    report["ai"] = {"available": incidents.ai_available(),
                    "latest": {"text": last.text, "model": last.model, "created_at": last.created_at} if last else None}
    return report


@router.post("/alerts/{alert_id}/explain/ai")
def explain_ai(alert_id: uuid.UUID, request: Request, ctx: OrgCtx = Depends(require("operator")), db: Session = Depends(get_db)):
    if not incidents.ai_available():
        raise HTTPException(status_code=400, detail="AI summaries are not configured. Set CG_ANTHROPIC_API_KEY on the server.")
    ratelimit.enforce(request, "explain-ai", 10, str(ctx.org_id))
    a = _get_alert(db, ctx, alert_id)
    report = incidents.explain(db, a)
    report.pop("ai", None)
    try:
        text, model = incidents.ai_explain(report)
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    rec = IncidentAnalysis(organization_id=ctx.org_id, alert_id=a.id, kind="ai", model=model, text=text)
    db.add(rec)
    audit.record(db, "alert.ai_explained", request=request, org_id=ctx.org_id, actor_id=ctx.user.id, resource_type="alert", resource_id=a.id)
    db.commit()
    return {"text": text, "model": model, "created_at": rec.created_at}


@router.post("/alerts/{alert_id}/acknowledge")
def acknowledge(alert_id: uuid.UUID, request: Request, ctx: OrgCtx = Depends(require("operator")), db: Session = Depends(get_db)):
    a = _get_alert(db, ctx, alert_id, lock=True)
    if a.state != "triggered":
        raise HTTPException(status_code=409, detail=f"Alert is already {a.state}")
    a.state, a.acknowledged_at, a.acknowledged_by = "acknowledged", utcnow(), ctx.user.id
    oncall.stop(a)
    db.add(AlertEvent(organization_id=ctx.org_id, alert_id=a.id, event="acknowledged", actor_user_id=ctx.user.id))
    audit.record(db, "alert.acknowledged", request=request, org_id=ctx.org_id, actor_id=ctx.user.id, resource_type="alert", resource_id=a.id)
    db.commit()
    return alert_out(a, users=_users(db, [a.acknowledged_by]))


@router.post("/alerts/{alert_id}/resolve")
def resolve(alert_id: uuid.UUID, request: Request, ctx: OrgCtx = Depends(require("operator")), db: Session = Depends(get_db)):
    a = _get_alert(db, ctx, alert_id, lock=True)
    if a.state == "resolved":
        raise HTTPException(status_code=409, detail="Alert is already resolved")
    a.state, a.resolved_at, a.resolved_by, a.resolve_reason = "resolved", utcnow(), ctx.user.id, "manual"
    oncall.stop(a)
    db.add(AlertEvent(organization_id=ctx.org_id, alert_id=a.id, event="resolved", actor_user_id=ctx.user.id))
    audit.record(db, "alert.resolved", request=request, org_id=ctx.org_id, actor_id=ctx.user.id, resource_type="alert", resource_id=a.id)
    db.commit()
    return alert_out(a, users=_users(db, [a.acknowledged_by, a.resolved_by]))


class SnoozeIn(Strict):
    minutes: int = Field(ge=0, le=7 * 24 * 60)  # 0 = wake up now


@router.post("/alerts/{alert_id}/snooze")
def snooze(alert_id: uuid.UUID, body: SnoozeIn, request: Request, ctx: OrgCtx = Depends(require("operator")), db: Session = Depends(get_db)):
    """Pause paging for this alert without acknowledging it."""
    a = _get_alert(db, ctx, alert_id, lock=True)
    if a.state == "resolved":
        raise HTTPException(status_code=409, detail="Alert is already resolved")
    now = utcnow()
    a.snoozed_until = now + timedelta(minutes=body.minutes) if body.minutes else None
    if a.next_escalation_at and a.snoozed_until and a.next_escalation_at < a.snoozed_until:
        a.next_escalation_at = a.snoozed_until
    db.add(AlertEvent(organization_id=ctx.org_id, alert_id=a.id, event="snoozed" if body.minutes else "unsnoozed", actor_user_id=ctx.user.id,
                      data={"minutes": body.minutes} if body.minutes else None))
    audit.record(db, "alert.snoozed", request=request, org_id=ctx.org_id, actor_id=ctx.user.id, resource_type="alert", resource_id=a.id, meta={"minutes": body.minutes})
    db.commit()
    return alert_out(a, users=_users(db, [a.acknowledged_by, a.resolved_by]))


def _check_policy(db: Session, ctx: OrgCtx, policy_id) -> None:
    if policy_id and db.scalar(select(EscalationPolicy.id).where(EscalationPolicy.id == policy_id, EscalationPolicy.organization_id == ctx.org_id)) is None:
        raise HTTPException(status_code=422, detail="Unknown escalation policy")


def rule_out(r: AlertRule) -> dict:
    return {"id": str(r.id), "name": r.name, "metric": r.metric, "threshold": r.threshold, "duration_seconds": r.duration_seconds, "severity": r.severity,
            "server_id": str(r.server_id) if r.server_id else None, "service": r.service, "params": r.params, "enabled": r.enabled, "notify_email": r.notify_email,
            "escalation_policy_id": str(r.escalation_policy_id) if r.escalation_policy_id else None, "created_at": r.created_at}


@router.get("/alert-rules")
def list_rules(ctx: OrgCtx = Depends(org_ctx), db: Session = Depends(get_db)):
    return {"items": [rule_out(r) for r in db.scalars(select(AlertRule).where(AlertRule.organization_id == ctx.org_id).order_by(AlertRule.created_at))]}


@router.post("/alert-rules", status_code=201)
def create_rule(body: AlertRuleIn, request: Request, ctx: OrgCtx = Depends(require("admin")), db: Session = Depends(get_db)):
    _check_threshold(body.metric, body.threshold)
    _check_params(db, ctx, body.metric, body.params)
    if body.server_id:
        get_server(db, ctx, body.server_id)
    _check_policy(db, ctx, body.escalation_policy_id)
    count = db.scalar(select(func.count()).select_from(AlertRule).where(AlertRule.organization_id == ctx.org_id))
    if count >= 200:
        raise HTTPException(status_code=400, detail="Too many alert rules")
    r = AlertRule(organization_id=ctx.org_id, created_by=ctx.user.id, **body.model_dump(mode="json"))
    db.add(r)
    db.flush()
    audit.record(db, "alert_rule.created", request=request, org_id=ctx.org_id, actor_id=ctx.user.id, resource_type="alert_rule", resource_id=r.id, meta={"metric": r.metric})
    db.commit()
    return rule_out(r)


def _check_threshold(metric: str, threshold) -> None:
    if metric in THRESHOLD_METRICS and threshold is None:
        raise HTTPException(status_code=422, detail="Threshold is required for this metric")
    if metric in PERCENT_METRICS and threshold is not None and threshold > 100:
        raise HTTPException(status_code=422, detail="Threshold must be a percentage between 0 and 100")


def _check_params(db: Session, ctx: OrgCtx, metric: str, params) -> None:
    if metric == "anomaly" and (params is None or params.base_metric is None):
        raise HTTPException(status_code=422, detail="Anomaly rules need params.base_metric")
    if metric == "slo_burn":
        if params is None or params.slo_id is None or db.scalar(select(Slo.id).where(Slo.id == params.slo_id, Slo.organization_id == ctx.org_id)) is None:
            raise HTTPException(status_code=422, detail="SLO burn rules need params.slo_id of an existing SLO")


def _get_rule(db: Session, ctx: OrgCtx, rule_id: uuid.UUID) -> AlertRule:
    r = db.scalar(select(AlertRule).where(AlertRule.id == rule_id, AlertRule.organization_id == ctx.org_id))
    if r is None:
        raise not_found("Alert rule")
    return r


@router.patch("/alert-rules/{rule_id}")
def patch_rule(rule_id: uuid.UUID, body: AlertRulePatch, request: Request, ctx: OrgCtx = Depends(require("admin")), db: Session = Depends(get_db)):
    r = _get_rule(db, ctx, rule_id)
    if "params" in body.model_fields_set:
        _check_params(db, ctx, r.metric, body.params)
    changes = body.model_dump(exclude_unset=True, mode="json")
    if changes.get("escalation_policy_id"):
        _check_policy(db, ctx, changes["escalation_policy_id"])
    if "threshold" in changes:
        _check_threshold(r.metric, changes["threshold"])
    for k, v in changes.items():
        setattr(r, k, v)
    audit.record(db, "alert_rule.updated", request=request, org_id=ctx.org_id, actor_id=ctx.user.id, resource_type="alert_rule", resource_id=r.id, meta=changes)
    db.commit()
    return rule_out(r)


@router.delete("/alert-rules/{rule_id}")
def delete_rule(rule_id: uuid.UUID, request: Request, ctx: OrgCtx = Depends(require("admin")), db: Session = Depends(get_db)):
    r = _get_rule(db, ctx, rule_id)
    db.delete(r)
    audit.record(db, "alert_rule.deleted", request=request, org_id=ctx.org_id, actor_id=ctx.user.id, resource_type="alert_rule", resource_id=r.id)
    db.commit()
    return {"ok": True}


@router.get("/notifications")
def notifications(ctx: OrgCtx = Depends(org_ctx), db: Session = Depends(get_db)):
    base = select(Notification).where(Notification.organization_id == ctx.org_id, Notification.user_id == ctx.user.id)
    rows = db.scalars(base.order_by(Notification.created_at.desc()).limit(30)).all()
    unread = db.scalar(select(func.count()).select_from(Notification).where(Notification.organization_id == ctx.org_id, Notification.user_id == ctx.user.id, Notification.read_at.is_(None)))
    return {"unread": unread, "items": [{"id": str(n.id), "title": n.title, "alert_id": str(n.alert_id) if n.alert_id else None, "created_at": n.created_at, "read": n.read_at is not None} for n in rows]}


@router.post("/notifications/read-all")
def read_all(ctx: OrgCtx = Depends(org_ctx), db: Session = Depends(get_db)):
    db.execute(update(Notification).where(Notification.organization_id == ctx.org_id, Notification.user_id == ctx.user.id, Notification.read_at.is_(None)).values(read_at=utcnow()))
    db.commit()
    return {"ok": True}
