"""Operator CLI: python -m cloudguard.cli <command> ...

Commands:
  create-user EMAIL ORG_NAME [--platform-admin]   create an owner account + organization (prompts for password)
  make-platform-admin EMAIL                        grant platform-admin
  reset-password EMAIL                             set a new password (prompts), revokes sessions
  set-plan ORG_ID PLAN_CODE                        manually activate a plan (internal/offline billing)
  plans-sync FILE.json                             upsert plan catalogue (names, prices, limits, provider price ids)
  run-job NAME [--dry-run]                         run a background job once (log_retention supports --dry-run)
  list-orgs
"""

import argparse
import getpass
import json
import sys

from sqlalchemy import select, update

from . import audit, billing
from .db import session_factory, utcnow
from .jobs import JOBS, log_retention, run_job
from .models import Organization, Plan, User, UserSession
from .security import hash_password


def _pw() -> str:
    p1 = getpass.getpass("Password (min 10 chars): ")
    if len(p1) < 10 or p1 != getpass.getpass("Repeat: "):
        sys.exit("Passwords must match and be at least 10 characters")
    return p1


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="cloudguard")
    sp = ap.add_subparsers(dest="cmd", required=True)
    a = sp.add_parser("create-user"); a.add_argument("email"); a.add_argument("org_name"); a.add_argument("--platform-admin", action="store_true")
    a = sp.add_parser("make-platform-admin"); a.add_argument("email")
    a = sp.add_parser("reset-password"); a.add_argument("email")
    a = sp.add_parser("set-plan"); a.add_argument("org_id"); a.add_argument("plan_code")
    a = sp.add_parser("plans-sync"); a.add_argument("file")
    a = sp.add_parser("run-job"); a.add_argument("name", choices=sorted(JOBS)); a.add_argument("--dry-run", action="store_true")
    sp.add_parser("list-orgs")
    args = ap.parse_args(argv)
    db = session_factory()()

    if args.cmd == "create-user":
        from .routers.orgs import create_org

        email = args.email.lower()
        if db.scalar(select(User).where(User.email == email)):
            sys.exit("User already exists")
        u = User(email=email, name="", password_hash=hash_password(_pw()), email_verified_at=utcnow(), is_platform_admin=args.platform_admin)
        db.add(u)
        db.flush()
        org = create_org(db, None, u, args.org_name)
        audit.record(db, "user.created_by_cli", org_id=org.id, actor_type="system", resource_type="user", resource_id=u.id)
        db.commit()
        print(f"created user {email} and organization {org.id}")
    elif args.cmd == "make-platform-admin":
        u = db.scalar(select(User).where(User.email == args.email.lower())) or sys.exit("No such user")
        u.is_platform_admin = True
        audit.record(db, "user.platform_admin_granted", actor_type="system", resource_type="user", resource_id=u.id)
        db.commit()
        print("ok")
    elif args.cmd == "reset-password":
        u = db.scalar(select(User).where(User.email == args.email.lower())) or sys.exit("No such user")
        u.password_hash = hash_password(_pw())
        db.execute(update(UserSession).where(UserSession.user_id == u.id).values(revoked_at=utcnow()))
        audit.record(db, "auth.password_reset_by_cli", actor_type="system", resource_type="user", resource_id=u.id)
        db.commit()
        print("ok")
    elif args.cmd == "set-plan":
        org = db.get(Organization, args.org_id) or sys.exit("No such organization")
        if db.get(Plan, args.plan_code) is None:
            sys.exit("No such plan")
        sub = billing.ensure_subscription(db, org)
        sub.plan_code, sub.status, sub.provider, sub.updated_at = args.plan_code, "active", "manual", utcnow()
        audit.record(db, "billing.plan_set_by_cli", org_id=org.id, actor_type="system", meta={"plan": args.plan_code})
        db.commit()
        print("ok")
    elif args.cmd == "plans-sync":
        allowed = {c.name for c in Plan.__table__.columns}
        for item in json.load(open(args.file)):
            p = db.get(Plan, item["code"]) or Plan(code=item["code"], name=item["code"])
            for k, v in item.items():
                if k in allowed:
                    setattr(p, k, v)
            db.merge(p)
        db.commit()
        print("ok")
    elif args.cmd == "run-job":
        if args.name == "log_retention" and args.dry_run:
            print(json.dumps(log_retention(db, dry_run=True), indent=2, default=str))
        else:
            print(json.dumps(run_job(args.name, JOBS[args.name]), indent=2, default=str))
    elif args.cmd == "list-orgs":
        for o in db.scalars(select(Organization).order_by(Organization.created_at)):
            sub, plan = billing.effective(db, o.id)
            print(f"{o.id}  {o.name:30}  {plan.code:10}  {sub.status}")
        db.commit()


if __name__ == "__main__":
    main()
