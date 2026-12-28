# CloudGuard — Project Status

_Last updated: 2026-12-05 — v0.3: Windows and Kubernetes agents, deeper Linux agent, full APM (Apdex, map, deployments, metrics/logs, gRPC), query language, dashboards, SLOs, anomaly alerts, browser monitoring, multi-step checks, dark/light redesign._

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

## Added in 0.3
- **Agents**: Linux 0.3 (CPU breakdown, per-core, disk I/O, inodes, TCP, processes, container stats); Windows PowerShell
  agent with install script; Kubernetes cluster agent with read-only RBAC manifest.
- **APM**: Apdex, layer breakdown, externals, instances, service map, deployments, OTLP metrics + logs, gRPC receiver
  (`otlp-grpc` service, nginx 4317), logs in context.
- **Explore**: CGQL query API and explorer, dashboards, SLOs; anomaly and SLO-burn alert rules.
- **Browser (RUM)**: `rum.js`, public `cgb_` keys with origin allow-list, Core Web Vitals pages.
- **Uptime**: multi-step API checks with extracted variables; monitor and channel edit forms.
- **Web**: dark/light theme, global time picker, grouped nav, pages: service map, query, dashboards, SLOs, browser,
  add-server tabs for Linux/Windows/Kubernetes, setup snippets for every language.

## Added in 0.4
- **Company edition** (`CG_EDITION=company`): no billing/plans/limits, invitation-only, first-run owner setup, one organization.
- **Overview** rebuilt on `/api/v1/overview` (health banner, KPIs with trends, fleet charts, host table + map, Docker top
  containers, problem containers, alerts, events); **Containers** fleet page; Ctrl+K search; account menu; Inter + icons.

## Added in 0.5
- 2FA (TOTP + recovery codes, org-wide requirement), OIDC single sign-on, email and SMS (Twilio) channels, maintenance
  windows and snooze, on-call schedules and escalation policies. Docs: docs/SSO_2FA.md, docs/MONITORING.md.

## Added in 0.6
- Agent 0.4: kept-alive HTTPS, faster log parsing, adaptive log interval, rate-limit-safe uploads, self-reported
  overhead on the host page; load-tested to 150 containers / 1,500 log lines/s (5.9 % of a core, 34 MB, no loss).
- Getting-started checklist on the overview (`GET /api/v1/onboarding`).
- 0.6.1: Grafana-style infrastructure dashboard (`/infra`); runtime charts (CPU, memory, GC, threads, exceptions) and an all-metrics picker on the APM service page;
  counters charted as rates per process instance; sparse charts readable; Traces page with scatter and filters;
  Live (server-sent events, 0.8 s from export to screen)/5m/10m ranges; services list with sparklines and quiet services kept.
- 0.6.3: agent 0.4.2 heartbeat on its own thread (slow Docker log reads no longer make a host offline), bounded log
  reading, daily-limit containers skipped until the next day. Agent 0.4.3: heartbeat retries within 15 s; offline
  threshold follows the collection interval.
- 0.6.2: agent checks for MongoDB, SQL Server (Linux, sqlcmd) and RabbitMQ; `--container` for databases in Docker;
  Databases & services page across all hosts (`GET /api/v1/services`).

## Branches
- `main`: the product (SaaS edition and everything shared). New features land here first.
- `techbey`: the company's own deployment. The production server tracks this branch; company-only changes go here,
  and `main` is merged into it to take new features.

## Test results
- 0.6.3: API 96 passed (offline threshold follows the interval); agent 21 passed (daily limit stops reads, slow container skipped and stuck backlog skipped, read budget resumes
  where it stopped, heartbeat thread keeps beating); the new agent ran against the local stack and its heartbeats arrived.
- 0.6.2: API 95 passed (org-wide services list, MongoDB and RabbitMQ kinds, auth required), agent 16 passed (MongoDB
  password kept off argv, sqlcmd row parsing with the password in the environment, RabbitMQ management API, container IP
  lookup); container IP lookup also checked against a real Docker container; Databases page checked in the browser,
  390 px without horizontal scroll, no console errors. MongoDB, RabbitMQ and SQL Server were not run live here (image
  registry rate limit); the checks are tested against recorded output shapes.
- 0.6.1: API 95 passed (infra dashboard with host filter, container ranking and org isolation; adds the live stream, org isolation included; nearby logs on the trace page) (adds .NET runtime charts with two pods and counter rates; 5/10-minute windows, quiet services,
  trace roots across separately exported services, service filter, zero-filled series), agent 12 passed, web lint and
  typecheck OK; service page, Traces (1h and Live), APM list and the infra dashboard (light, dark, full-screen panel) checked in the browser with .NET-shaped data, 390 px
  without horizontal scroll, no console errors.
- 0.6: API 90 passed, agent 12 passed (keep-alive and reconnect, rate-limit retry, log interval), web lint, typecheck,
  unit tests, production build OK; load test as above; checklist and agent overhead checked in the browser
  (desktop + 390 px, no console errors, dismiss works).
- 0.5: API 89 passed (adds 2FA/recovery codes/session revocation, org 2FA requirement, SSO with a fake IdP incl. domain
  and unverified-email checks and enforcement, email/SMS channels, maintenance suppression, rotation and overrides,
  escalation order with SMS, ack/snooze, severity gate, tenancy); web lint, typecheck, unit tests, production build OK;
  real stack: migration 0005, 2FA enable via QR + sign-in with a recovery code, settings/on-call/maintenance/alert
  snooze/rules paging/team pages, no console errors, 390 px OK. SSO was tested against a simulated provider only.
- 0.4: API 75 passed (adds company edition 3, overview/containers 1 with tenancy isolation); web lint, typecheck,
  unit tests, production build OK; real stack in company mode: `/` → sign-in, `/signup` invitation-only, billing 404,
  overview and containers with live agent data, dark/light, 390 px without horizontal scroll, no console errors.
- 0.3: API 71 passed, agent 9 passed, web lint + typecheck + 4 unit tests + production build OK.
- Real stack 0.3 (Docker, nginx/TLS): OTLP traces/logs/metrics over HTTP and gRPC (bad key → UNAUTHENTICATED),
  deployment marker, service map, trace logs, log search by trace id, CGQL, dashboard, SLO, SLO-burn and anomaly rules,
  multi-step check, RUM collect (wrong origin → 403, browser key on /v1/traces → 401); real Linux agent 0.3 enrolled and
  sent CPU breakdown, disk I/O, 144 processes and 11 container stats; 20 pages in dark and light, no console errors, 390 px OK.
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
- SSO is OIDC only (no SAML/SCIM); SMS only through Twilio; no voice calls or mobile push app. Log sources: Docker containers, Windows event logs and OTLP logs (no plain log files yet).
- Spans, logs and metrics are stored in Postgres, fine for tens of millions of spans/week; move to ClickHouse beyond that.
- Uptime checks run from one location (the CloudGuard server); no multi-region confirmation yet.
- WhatsApp needs a Meta Business account and an approved template for business-initiated messages.
- The AI summary was tested with a mocked client; set CG_ANTHROPIC_API_KEY and try it on a real alert before relying on it.
- Stripe flow is unit-tested with signed webhooks; verify against a live Stripe account before charging customers.
- Single-host deployment; for HA use managed Postgres/Redis and S3 log storage.
- The Windows agent has not been run on a real Windows host yet (PowerShell was not available in the build environment);
  its API side is tested. Try it on one server first.
- The Kubernetes agent was tested against a mocked Kubernetes API, not a live cluster.
- No continuous profiling and no native mobile SDK; mobile apps can send OpenTelemetry traces.
- Browser monitoring needs CloudGuard behind a trusted HTTPS certificate (a domain); self-signed certificates are refused by browsers.
