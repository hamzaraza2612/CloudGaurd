# Architecture

```
agents ──HTTPS──▶ nginx ──▶ api (FastAPI) ──▶ PostgreSQL
browser ─HTTPS──▶   │  └──▶ web (Next.js)      ├──▶ Redis (rate limits, Celery broker)
                    │                           └──▶ log store (volume or S3)
                 scheduler ─▶ Redis ─▶ worker (retention, alerts, reconcile)
```

**Tenancy.** Every tenant row carries `organization_id`; every query is scoped through `org_ctx`. Access to another
org's resource returns 404. Roles: viewer < operator < admin < owner (`require(role)`).

**Auth.** Argon2id passwords; server-side sessions (`cg_session` HttpOnly cookie) with CSRF double-submit
(`cg_csrf` cookie + `x-csrf-token` header). Agents use `cga_<id>_<secret>` bearer credentials stored as SHA-256.

**Metrics.** Agents post samples every 30 s; charts aggregate with `date_bin`. Raw metrics are pruned by
`metric_retention`.

**Logs.** Agent reads Docker logs since a checkpoint (`max_ts` + 5 s overlap, de-duplicated), gzips chunks, and uploads via
`upload-session → PUT → complete-upload` (idempotent `chunk_id`, size + SHA-256 + bounded-decompression checks).
Objects: `logs/{org}/{server}/{container}/{YYYY-MM-DD}/{seq}.log.gz`. **Retention:** only today + 6 previous UTC
dates are readable; anything older returns 410 and the hourly `log_retention` job deletes it (failed deletes retried).

**Alerts.** `alert_eval` runs every minute over rules (server offline, CPU/mem/disk thresholds, container
stopped/restarting/unhealthy). Partial unique index on `dedupe_key` prevents duplicate open alerts; alerts
auto-resolve; in-app notifications plus email with cooldown. Default rules are created per org.

**Billing.** Plans in DB (trial, starter, growth, agency, enterprise). `manual` provider (admin sets plan) or
`stripe` (Checkout + HMAC-verified idempotent webhooks). Non-usable subscriptions get 402 on enroll/metrics/logs.

**Audit.** Security-relevant actions are written to `audit_logs`, visible in Settings.
