# Changelog

## 0.6.3 — 2026-12-28
- **Agent 0.4.2: hosts no longer go offline when Docker is slow.** Heartbeat and host metrics now run on their own
  thread and connection. Before, one cycle of slow container log reads (30 s timeout each) could hold the heartbeat
  back for more than 90 s and the host showed offline.
- Log reading is bounded: 20 s per cycle (the next cycle continues with the containers left out), 10 s read timeout,
  a container whose read timed out is skipped for 5 minutes, and a backlog Docker cannot serve in time is skipped
  instead of retried forever.
- A container over its daily log limit is not read again until the next UTC day, and its spooled chunks for that day
  are dropped instead of uploaded one by one.
- Agent 0.4.3: a failed heartbeat is retried within 15 s; before, a few network errors in a row backed it off for up
  to several minutes and the host showed offline.
- A host counts as offline after 90 s or three collection intervals, whichever is longer, so a host collecting every
  60 s or more no longer flaps offline over one late heartbeat.
- `CG_LOG_CONTAINER_DAILY_MAX_BYTES` can be set in `.env`. Docs: troubleshooting for offline hosts, log timeouts and
  Docker log rotation.

## 0.6.2 — 2026-12-15
- **Database monitoring for MongoDB, SQL Server on Linux and RabbitMQ** in the Linux agent, next to PostgreSQL, MySQL,
  Redis and Nginx: connections, operations per second, blocked sessions, deadlocks, cache hit, queue depth, queues
  without consumers, memory and disk alarms. Passwords never reach the command line.
- `service-add --container <name>`: checks a database that runs in Docker on the same host through the container's
  current IP, so no port has to be published.
- **Databases & services page** (sidebar, Infrastructure): every check on every host with health, key numbers and a
  filter by kind. API: `GET /api/v1/services`.
- Docs: dev (databases in containers on one VM) and production (databases on their own VMs) setups, read-only
  monitoring users and client tools per database.

## 0.6.1 — 2026-12-11
- **Infrastructure dashboard** (`/infra`, Grafana style): host picker (all or any set of hosts), auto-refresh interval,
  collapsible rows (Overview, CPU and load, Memory, Disk, Network, Containers, Hosts), stat panels with trends,
  per-host CPU, memory and disk gauges with warning and critical thresholds, one line per host in every chart over the
  whole selected range, the busiest containers by CPU and memory, a host table, and any panel full screen with
  last/min/avg/max per series. API: `GET /api/v1/infra/dashboard?minutes=&servers=`.
- **Runtime charts on the APM service page**, built from the OTLP metrics the app already sends: CPU, memory (RSS and GC
  committed), GC heap by generation, GC collections per minute, time paused in GC, allocation rate, threads and thread
  pool queue, exceptions per minute, lock contentions, active requests. Works for .NET (old and new metric names), JVM,
  Python, Node and Go; charts only appear for metrics the service sends.
- **All metrics** picker on the service page charts any metric the service sends.
- Counters (`process.cpu.time`, GC collections…) are now stored as counters and charted as a rate; each process instance
  is kept apart so two pods of one service do not mix their totals.
- Charts with little data: a single point now shows as a dot, the time axis is at least four buckets wide and time
  labels no longer overlap.
- API: `GET /api/v1/apm/services/{service}/runtime`, `GET /api/v1/apm/services/{service}/metric`.
- **Traces page** in the sidebar: filters (service, errors, slower than, endpoint or trace ID), duration-over-time
  scatter (click a dot to open the trace), list with span and service counts, newest or slowest first. Only the first
  span of each trace is listed, also when every service exports its own spans; a service filter finds traces it joined.
- **Live**, 5m and 10m ranges (10-second buckets). Live is pushed from the server (server-sent events,
  `GET /api/v1/apm/live`): APM, Traces and the service map refresh within about a second of new spans arriving.
  The time picker only shows on pages that chart over time.
- APM services list: throughput and response-time sparklines, health dot, and services quiet in the chosen range stay
  listed (greyed, with when they were last seen) instead of "No requests".
- Quiet minutes are 0 in throughput charts, not gaps.
- Trace page: when no log line carries the trace id, it shows what the trace's services logged a few seconds around
  the request (OTLP logs of the service and the output of the container named like it, e.g. `CMSPortal`), marked as
  "at the same time". Title shows the path (`GET /`), "1 span".

## 0.6.0 — 2026-12-06
- **Lighter agent (0.4)**: keeps one HTTPS connection open (was a TLS handshake for every request), faster log
  timestamp parsing, log reading spaced out on hosts with many containers. Under 60 containers at 600 log lines/s its
  CPU went from 9.5 % to 4.4 % of one core; 150 containers at 1,500 lines/s: 5.9 %, 34 MB, no lines lost.
- The agent no longer drops a log chunk when the server rate-limits it; it keeps it and retries.
- The agent reports its own CPU and memory; the host page shows them. systemd unit runs it with `Nice=10`.
- **Get set up** checklist on the overview: agent, alert channel, uptime check, team, on-call, APM, 2FA, with what is
  done and a link to each step. It disappears when everything is done or when dismissed.
- Migration 0006.

## 0.5.0 — 2026-12-06
- **Two-factor authentication** (TOTP, any authenticator app) with QR setup, 10 one-time recovery codes, replay
  protection, and an organization switch to **require 2FA** for everyone.
- **Single sign-on (OpenID Connect)**: Google, Microsoft Entra ID, Okta, Keycloak…; allowed email domains, optional
  account creation on first sign-in, and "only SSO" with owner break-glass. See docs/SSO_2FA.md.
- New alert channels: **Email** (SMTP) and **SMS** (Twilio).
- **Maintenance windows**: everything, one host, one check or one APM service; alerts are recorded but nobody is notified.
  **Snooze** on a single alert.
- **On-call schedules** (daily/weekly rotation, time zones, overrides) and **escalation policies** (steps with delays,
  people/schedules/channels, repeat, minimum severity, default or per rule). People are paged in-app, by email and SMS.
- Profile & security page (mobile number for SMS), 2FA column on Team, migration 0005.

## 0.4.0 — 2026-12-06
- **Company edition** (`CG_EDITION=company`, default in Docker Compose): single company, no plans or billing, invitation-only
  sign-up, first-run setup creates the owner. See docs/COMPANY_EDITION.md.
- New **Overview**: health banner, KPI tiles with trends, fleet CPU/memory/network charts, hosts table with CPU trend,
  host map coloured by CPU/memory/disk, **Docker top containers by CPU and memory**, containers needing attention,
  open alerts and a readable events timeline (OOM kills, restarts, deployments) instead of raw audit actions.
- New **Containers** page: every container on every host with live CPU, memory, network, disk I/O and restarts; filters and sorting.
- New API: `GET /api/v1/overview`, `GET /api/v1/containers`, `GET /api/v1/setup`.
- UI: Inter font, icon navigation with a quiet active state and thin scrollbar, **Ctrl/⌘+K search** (pages, hosts,
  services, containers), account menu, refined cards, tables and time picker.
- Docs: WhatsApp access-token guide (docs/MONITORING.md).

## 0.3.0 — 2026-12-05
- Agent 0.3 (Linux): CPU by type and per core, cached/buffers, swap, disk I/O and inodes, interface errors/drops, TCP states,
  top processes (secrets stripped on the host), per-container CPU/memory/network/block I/O.
- **Windows agent** (PowerShell 5.1/7, SYSTEM scheduled task): host metrics, services, IIS, SQL Server, event log errors.
- **Kubernetes** agent: one read-only pod per cluster; nodes and pods with metrics-server data.
- APM: Apdex with per-service target, time by layer, externals, instances, service map, deployment markers
  (automatic from `service.version` or `POST /v1/deployments`), OTLP **metrics** and **logs**, OTLP over **gRPC** (4317),
  logs in context on traces and errors.
- Query language (CGQL), custom dashboards, SLOs with error budget and burn rate, anomaly and SLO-burn alert rules.
- Browser monitoring (RUM): Core Web Vitals, page loads, JS errors, public browser keys with origin allow-list.
- Multi-step API checks with variables; edit monitors and alert channels.
- Web redesign: dark and light theme, global time range, grouped navigation, new pages for every signal.

## 0.2.0 — 2026-12-04
- Uptime monitors (HTTP/TCP, keyword, TLS expiry), public status page, SSRF protection.
- Alert channels: Slack, Telegram, WhatsApp (Meta Cloud API), signed webhooks.
- Agent 0.2.0: MySQL, PostgreSQL, Redis, Nginx health checks (`service-add/remove/test`); container lifecycle events.
- Incident explainer with optional AI summary; cross-container log search.
- OpenTelemetry APM: OTLP/HTTP ingest, ingest keys, services, endpoints, slow queries, trace waterfall, errors inbox, APM alerts.
- Migration 0003 (pg_trgm, new tables, default rules for existing organizations).

## 0.1.0 — 2026-12-04
First complete MVP: API, Linux agent, web app, Docker Compose deployment with nginx/TLS, background jobs,
7-day container log retention, alerts, team roles, subscription plans, backup/restore, documentation and tests.
