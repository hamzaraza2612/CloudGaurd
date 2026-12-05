# Changelog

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
