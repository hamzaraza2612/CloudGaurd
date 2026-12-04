# CloudGuard — Project Status

_Last updated: 2026-12-04 — MVP complete, ready for internal deployment._

## Done
- **API** (FastAPI, SQLAlchemy 2, Alembic): auth (register, login, logout, verify email, forgot/reset), orgs, roles, invitations, ownership transfer,
  servers and enrollment, agent ingest (heartbeat, metrics, container snapshot, log upload), metric charts, Docker inventory,
  container logs (daily UTC partitions, search, download, **7-day retention with 410 + hourly purge**), alerts and rules and
  notifications and email, billing (manual + Stripe), audit log, platform admin, background jobs (Celery), CLI.
- **Agent**: stdlib Python, hardened systemd unit, `install.sh` (enroll, uninstall, custom CA), disk spool, checkpoints.
- **Web**: landing, auth pages, onboarding, dashboard, servers, server detail with charts, containers, live log viewer,
  alerts/rules, team, subscription, settings + audit, profile, help, platform admin. Responsive down to 390 px.
- **Deployment**: Docker Compose (nginx TLS, web, api, worker, scheduler, migrate, postgres, redis), install-server.sh
  (Docker + Let's Encrypt), backup.sh / restore.sh, CI workflow.
- **Docs**: README, docs/{INSTALLATION, DEPLOYMENT, AGENT_INSTALLATION, ARCHITECTURE, API, SECURITY, BACKUP_RESTORE, TROUBLESHOOTING}.md, DECISIONS.md, CHANGELOG.md.

## Test results
- API: 39 passed (auth, orgs, tenancy isolation, agent, metrics, logs incl. retention/410/checksum/idempotency, alerts, billing/402, Stripe webhook).
- Agent: 9 passed. Web: lint, typecheck, unit tests (4), production build OK.
- Real end to end (local Docker): 334/334 log lines per stream across agent restart, 0 duplicates, 0 missing.
- Browser E2E (Playwright): signup → add server → dashboard → server → containers → logs → search → rules → billing, desktop + 390 px, no console errors.
- **Full production stack** via nginx/TLS: register, enrollment token, real agent enroll with custom CA, metrics,
  container inventory, logs and download, 8-day-old date → 410, retention job dry-run, worker/scheduler jobs running,
  backup → restore with data intact.

## Known limitations (post-MVP)
- Live tail is polling: new lines appear after ~10–15 s (agent upload interval + 3 s UI poll).
- Log de-duplication window assumes < ~20k lines per container in 6 s.
- No MFA/SSO, no Kubernetes, no non-Docker log sources, no SMS/Slack channels yet.
- Stripe flow is unit-tested with signed webhooks; verify against a live Stripe account before charging customers.
- Single-host deployment; for HA use managed Postgres/Redis and S3 log storage.
