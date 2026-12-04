# Changelog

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
