"""Email/SMS channels, maintenance windows, on-call schedules and escalation."""
import uuid
from datetime import UTC, date, datetime, timedelta

import httpx
import pytest
from sqlalchemy import select, update

from cloudguard import alerting, channels, emailer, oncall
from cloudguard.models import Alert, OnCallSchedule, Server
from tests.conftest import agent_headers, enroll, new_client, signup

PW = "correct horse battery"
SID = "AC" + "a" * 32


class FakeTwilio:
    def __init__(self):
        self.sent = []

    def post(self, url, auth=None, data=None, **kw):
        assert url == f"https://api.twilio.com/2010-04-01/Accounts/{SID}/Messages.json" and auth == (SID, "tok")
        self.sent.append(data)
        return httpx.Response(201, json={"sid": "SM1"})


@pytest.fixture
def twilio(monkeypatch):
    t = FakeTwilio()
    monkeypatch.setattr(channels.httpx, "post", t.post)
    return t


def _member(owner, role="operator", phone=None):
    email = f"m{uuid.uuid4().hex[:6]}@example.com"
    link = owner.post("/api/v1/organizations/current/invitations", json={"email": email, "role": role}).json()["invite_link"]
    token = link.split("token=")[1] if "token=" in link else link.rstrip("/").rsplit("/", 1)[1]
    c = new_client()
    r = c.post("/api/v1/auth/register", json={"email": email, "password": PW, "name": "Member", "invitation_token": token})
    assert r.status_code == 201, r.text
    c.csrf, c.email = r.json()["csrf_token"], email
    c.user_id = r.json()["user"]["id"]
    if phone:
        assert c.patch("/api/v1/me", json={"phone": phone}).json()["user"]["phone"] == phone
    return c


def _offline_alert(db, owner):
    sid, cred = enroll(owner, name=f"web-{uuid.uuid4().hex[:4]}")
    new_client().post("/api/v1/agent/heartbeat", headers=agent_headers(cred), json={"hostname": "h", "agent_version": "0.3"})
    db.execute(update(Server).where(Server.id == sid).values(last_seen_at=datetime.now(UTC) - timedelta(hours=1)))
    db.commit()
    alerting.evaluate(db)
    items = [a for a in owner.get("/api/v1/alerts").json()["items"] if a["metric"] == "server_offline" and a["server_id"] == sid]
    assert len(items) == 1
    return sid, items[0]


def test_email_and_sms_channels(twilio):
    c = signup()
    assert c.post("/api/v1/notification-channels", json={"name": "mail", "kind": "email", "config": {"to": "not-an-email"}}).status_code == 422
    r = c.post("/api/v1/notification-channels", json={"name": "mail", "kind": "email", "config": {"to": "ops@example.com; noc@example.com"}})
    assert r.status_code == 201, r.text
    emailer.OUTBOX.clear()
    assert c.post(f"/api/v1/notification-channels/{r.json()['id']}/test").status_code == 200
    assert sorted(m["To"] for m in emailer.OUTBOX) == ["noc@example.com", "ops@example.com"]
    assert emailer.OUTBOX[0]["Subject"].startswith("[CloudGuard")
    bad = {"account_sid": "nope", "auth_token": "tok", "from_number": "+15550001111", "to": "+923001234567"}
    assert c.post("/api/v1/notification-channels", json={"name": "sms", "kind": "sms", "config": bad}).status_code == 422
    r = c.post("/api/v1/notification-channels", json={"name": "sms", "kind": "sms", "config": {**bad, "account_sid": SID}})
    assert r.status_code == 201, r.text
    assert r.json()["config"]["auth_token"] != "tok"  # masked
    assert c.post(f"/api/v1/notification-channels/{r.json()['id']}/test").status_code == 200
    assert twilio.sent[-1]["To"] == "+923001234567" and twilio.sent[-1]["From"] == "+15550001111"


def test_maintenance_window_suppresses_notifications(db):
    owner = signup()
    owner.post("/api/v1/notification-channels", json={"name": "mail", "kind": "email", "config": {"to": "ops@example.com"}, "min_severity": "info"})
    r = owner.post("/api/v1/maintenance-windows", json={"name": "Kernel upgrade", "duration_minutes": 60, "reason": "patching"})
    assert r.status_code == 201 and r.json()["state"] == "active" and r.json()["scope"] == "Everything"
    wid = r.json()["id"]
    emailer.OUTBOX.clear()
    _, a = _offline_alert(db, owner)
    assert a["suppressed"] is True
    assert not any(m["To"] == "ops@example.com" for m in emailer.OUTBOX)  # channel stayed quiet
    events = [e["event"] for e in owner.get(f"/api/v1/alerts/{a['id']}").json()["events"]]
    assert events == ["triggered", "suppressed"]
    # viewers cannot create windows; ending works and is listed as ended
    viewer = _member(owner, role="viewer")
    assert viewer.post("/api/v1/maintenance-windows", json={"name": "x", "duration_minutes": 30}).status_code == 403
    assert owner.post(f"/api/v1/maintenance-windows/{wid}/end").json()["state"] == "ended"
    assert owner.post("/api/v1/maintenance-windows", json={"name": "past", "ends_at": "2020-01-01T00:00:00+00:00"}).status_code == 422


def test_window_scoped_to_one_host(db):
    owner = signup()
    other_sid, _ = enroll(owner, name="db-1")
    owner.post("/api/v1/maintenance-windows", json={"name": "db only", "server_id": other_sid, "duration_minutes": 30})
    _, a = _offline_alert(db, owner)
    assert a["suppressed"] is False  # a different host is not covered


def test_rotation_and_overrides():
    s = OnCallSchedule(name="ops", timezone="Asia/Karachi", rotation="daily", handoff_time="09:00", handoff_weekday=0,
                       anchor_date=date(2026, 12, 1), participants=["a", "b", "c"], overrides=[])
    at = lambda h: datetime(2026, 12, 1, 4, 0, tzinfo=UTC) + timedelta(hours=h)  # 04:00 UTC = 09:00 Karachi
    assert oncall.on_call(s, at(1)) == "a"
    assert oncall.on_call(s, at(24 + 1)) == "b"
    assert oncall.on_call(s, at(48 + 1)) == "c"
    assert oncall.on_call(s, at(72 + 1)) == "a"
    assert oncall.on_call(s, at(-1)) == "c"  # before the first handoff the last person holds the pager
    s.overrides = [{"user_id": "z", "starts_at": at(0).isoformat(), "ends_at": at(5).isoformat()}]
    assert oncall.on_call(s, at(2)) == "z" and oncall.on_call(s, at(6)) == "a"
    w = OnCallSchedule(name="w", timezone="UTC", rotation="weekly", handoff_time="10:00", handoff_weekday=0,
                       anchor_date=date(2026, 12, 2), participants=["a", "b"], overrides=[])  # Wednesday anchor -> Monday 7 Dec
    assert oncall.first_handoff(w) == datetime(2026, 12, 7, 10, 0, tzinfo=UTC)
    assert oncall.on_call(w, datetime(2026, 12, 14, 9, 0, tzinfo=UTC)) == "a" and oncall.on_call(w, datetime(2026, 12, 14, 11, 0, tzinfo=UTC)) == "b"
    up = oncall.shifts(w, datetime(2026, 12, 8, tzinfo=UTC), 3)
    assert [x["user_id"] for x in up] == ["a", "b", "a"] and up[1]["starts_at"] == datetime(2026, 12, 14, 10, 0, tzinfo=UTC)


def test_escalation_pages_in_order_until_acknowledged(db, twilio):
    owner = signup()
    oncaller = _member(owner, phone="+923001112233")
    owner.post("/api/v1/notification-channels", json={"name": "sms", "kind": "sms", "min_severity": "critical",
                                                      "config": {"account_sid": SID, "auth_token": "tok", "from_number": "+15550001111", "to": "+15550002222"}})
    owner_id = owner.get("/api/v1/me").json()["user"]["id"]
    r = owner.post("/api/v1/oncall/schedules", json={"name": "Primary", "rotation": "weekly", "participants": [oncaller.user_id], "timezone": "Asia/Karachi"})
    assert r.status_code == 201, r.text
    sched = r.json()
    assert sched["on_call_now"]["id"] == oncaller.user_id and len(sched["upcoming"]) == 6
    assert owner.get("/api/v1/oncall/now").json()["items"][0]["user"]["id"] == oncaller.user_id
    bad = {"name": "p", "steps": [{"targets": [{"type": "user", "id": str(uuid.uuid4())}]}]}
    assert owner.post("/api/v1/oncall/policies", json=bad).status_code == 422
    r = owner.post("/api/v1/oncall/policies", json={"name": "Default", "is_default": True, "min_severity": "critical", "repeat": 0, "steps": [
        {"delay_minutes": 0, "targets": [{"type": "schedule", "id": sched["id"]}]},
        {"delay_minutes": 10, "targets": [{"type": "user", "id": owner_id}]},
    ]})
    assert r.status_code == 201, r.text
    assert r.json()["steps"][0]["targets"][0]["name"] == "Primary"
    twilio.sent.clear()
    emailer.OUTBOX.clear()
    _, a = _offline_alert(db, owner)
    assert a["next_escalation_at"] is not None
    sms_before = len(twilio.sent)  # the SMS alert channel itself fires once on trigger
    assert oncall.run(db)["steps"] == 1
    # step 1: the person on call is texted and emailed
    assert twilio.sent[-1]["To"] == "+923001112233" and len(twilio.sent) == sms_before + 1
    assert any(m["To"] == oncaller.email for m in emailer.OUTBOX)
    assert oncall.run(db)["steps"] == 0  # step 2 waits 10 minutes
    db.execute(update(Alert).where(Alert.id == uuid.UUID(a["id"])).values(next_escalation_at=datetime.now(UTC) - timedelta(seconds=1)))
    db.commit()
    emailer.OUTBOX.clear()
    assert oncall.run(db)["steps"] == 1
    assert any(m["To"] == owner.email and "Escalation step 2" in m.get_content() for m in emailer.OUTBOX)
    al = db.scalar(select(Alert).where(Alert.id == uuid.UUID(a["id"])))
    db.refresh(al)
    assert al.next_escalation_at is None  # no repeat: done
    ev = owner.get(f"/api/v1/alerts/{a['id']}").json()["events"]
    esc = [e for e in ev if e["event"] == "escalated"]
    assert [e["data"]["step"] for e in esc] == [1, 2] and "sms" in esc[0]["data"]["paged"][0]
    # bell notification for the paged person
    assert any("Paged" in n["title"] for n in oncaller.get("/api/v1/notifications").json()["items"])


def test_ack_and_snooze_stop_paging(db, twilio):
    owner = signup()
    owner_id = owner.get("/api/v1/me").json()["user"]["id"]
    owner.post("/api/v1/oncall/policies", json={"name": "D", "is_default": True, "repeat": 2, "steps": [
        {"delay_minutes": 5, "targets": [{"type": "user", "id": owner_id}]}]})
    _, a = _offline_alert(db, owner)
    aid = uuid.UUID(a["id"])
    r = owner.post(f"/api/v1/alerts/{a['id']}/snooze", json={"minutes": 30})
    assert r.status_code == 200 and r.json()["snoozed_until"]
    db.execute(update(Alert).where(Alert.id == aid).values(next_escalation_at=datetime.now(UTC) - timedelta(seconds=1)))
    db.commit()
    assert oncall.run(db)["deferred"] == 1  # snoozed: pushed to the snooze end
    owner.post(f"/api/v1/alerts/{a['id']}/snooze", json={"minutes": 0})
    db.execute(update(Alert).where(Alert.id == aid).values(next_escalation_at=datetime.now(UTC) - timedelta(seconds=1)))
    db.commit()
    assert oncall.run(db)["steps"] == 1
    al = db.get(Alert, aid)
    db.refresh(al)
    assert al.next_escalation_at is not None and al.escalation_round == 1  # repeats
    assert owner.post(f"/api/v1/alerts/{a['id']}/acknowledge").status_code == 200
    db.refresh(al)
    assert al.next_escalation_at is None


def test_warning_alerts_do_not_page_a_critical_policy(db):
    owner = signup()
    owner_id = owner.get("/api/v1/me").json()["user"]["id"]
    pol = owner.post("/api/v1/oncall/policies", json={"name": "crit", "min_severity": "critical", "steps": [
        {"targets": [{"type": "user", "id": owner_id}]}]}).json()
    rule = owner.post("/api/v1/alert-rules", json={"name": "off", "metric": "server_offline", "severity": "warning", "duration_seconds": 0,
                                                   "escalation_policy_id": pol["id"]}).json()
    assert rule["escalation_policy_id"] == pol["id"]
    _offline_alert_any = [a for a in owner.get("/api/v1/alerts").json()["items"]]
    assert _offline_alert_any == []
    sid, cred = enroll(owner)
    new_client().post("/api/v1/agent/heartbeat", headers=agent_headers(cred), json={"hostname": "h", "agent_version": "0.3"})
    db.execute(update(Server).where(Server.id == sid).values(last_seen_at=datetime.now(UTC) - timedelta(hours=1)))
    db.commit()
    alerting.evaluate(db)
    warn = [a for a in owner.get("/api/v1/alerts").json()["items"] if a["rule_id"] == rule["id"]]
    assert len(warn) == 1 and warn[0]["next_escalation_at"] is None


def test_oncall_tenancy():
    a, b = signup("Org A"), signup("Org B")
    aid = a.get("/api/v1/me").json()["user"]["id"]
    s = a.post("/api/v1/oncall/schedules", json={"name": "S", "participants": [aid]}).json()
    p = a.post("/api/v1/oncall/policies", json={"name": "P", "steps": [{"targets": [{"type": "schedule", "id": s["id"]}]}]}).json()
    w = a.post("/api/v1/maintenance-windows", json={"name": "W", "duration_minutes": 30}).json()
    assert b.get("/api/v1/oncall/schedules").json()["items"] == []
    assert b.put(f"/api/v1/oncall/schedules/{s['id']}", json={"name": "x"}).status_code == 404
    assert b.delete(f"/api/v1/oncall/policies/{p['id']}").status_code == 404
    assert b.post(f"/api/v1/maintenance-windows/{w['id']}/end").status_code == 404
    # B cannot put A's people or schedules into its own policy
    assert b.post("/api/v1/oncall/policies", json={"name": "x", "steps": [{"targets": [{"type": "schedule", "id": s["id"]}]}]}).status_code == 422
    assert b.post("/api/v1/oncall/schedules", json={"name": "x", "participants": [aid]}).status_code == 422
