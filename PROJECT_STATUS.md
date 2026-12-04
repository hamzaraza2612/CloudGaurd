# CloudGuard — Project Status

_Last updated: 2026-12-04 — v0.2: MVP plus uptime/status page, alert channels, service monitoring, incident explainer, log search and OpenTelemetry APM._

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

## Added in 0.2 (three phases)
- **Phase 1**: HTTP/TCP uptime monitors with TLS expiry, SSRF guard (`CG_ALLOW_PRIVATE_TARGETS`), public status page,
  alert channels (Slack, Telegram, WhatsApp Cloud API, signed webhook; secrets encrypted), MySQL/PostgreSQL/Redis/Nginx
  health from the agent (0.2.0, `service-add`), container lifecycle events.
- **Phase 2**: incident explainer on every alert (timeline, ranked causes with evidence, fixes; correlates metrics, container
  events, grouped error logs, services, uptime, APM and related alerts) plus optional AI summary via the Claude API;
  cross-container log search with trigram index, facets and cursor paging, purged with the 7-day retention.
- **Phase 3**: OTLP/HTTP trace receiver (protobuf/JSON, gzip, ingest keys), APM services/endpoints/latency/slow queries,
  trace waterfall across services, errors inbox with grouping and regression reopen, APM error-rate and p95 alert rules.
- **Web**: Uptime, Status page, Alert channels, Log search, APM, Service, Trace, Errors, Connect-an-app, explainer panel,
  server services/events. Docs: docs/MONITORING.md, docs/APM.md.

## Test results
- API 0.2: 61 passed (adds uptime, channels, status page, services, events, log search, explainer, AI call shape, OTLP ingest, APM, errors, APM alerts).
- Real stack 0.2: real OTel Python SDK → nginx /v1/traces (protobuf+gzip) → APM; agent checks on real MySQL 8.4, PostgreSQL 16, Redis 7, Nginx; Redis stopped + container SIGKILL → alerts delivered to a signed webhook, explainer links the Redis outage and the exit 137; 17 UI screens, no console errors, 390 px OK.
- API 0.1: 39 passed (auth, orgs, tenancy isolation, agent, metrics, logs incl. retention/410/checksum/idempotency, alerts, billing/402, Stripe webhook).
- Agent: 9 passed. Web: lint, typecheck, unit tests (4), production build OK.
- Real end to end (local Docker): 334/334 log lines per stream across agent restart, 0 duplicates, 0 missing.
- Browser E2E (Playwright): signup → add server → dashboard → server → containers → logs → search → rules → billing, desktop + 390 px, no console errors.
- **Full production stack** via nginx/TLS: register, enrollment token, real agent enroll with custom CA, metrics,
  container inventory, logs and download, 8-day-old date → 410, retention job dry-run, worker/scheduler jobs running,
  backup → restore with data intact.

## Known limitations (post-MVP)
- Live tail is polling: new lines appear after ~10–15 s (agent upload interval + 3 s UI poll).
- Log de-duplication window assumes < ~20k lines per container in 6 s.
- No MFA/SSO, no Kubernetes, no non-Docker log sources, no SMS channel.
- APM is traces only (no OTLP metrics/logs yet); spans are stored in Postgres, fine for tens of millions of spans/week; move to ClickHouse beyond that.
- Uptime checks run from one location (the CloudGuard server); no multi-region confirmation yet.
- WhatsApp needs a Meta Business account and an approved template for business-initiated messages.
- The AI summary was tested with a mocked client; set CG_ANTHROPIC_API_KEY and try it on a real alert before relying on it.
- Stripe flow is unit-tested with signed webhooks; verify against a live Stripe account before charging customers.
- Single-host deployment; for HA use managed Postgres/Redis and S3 log storage.
