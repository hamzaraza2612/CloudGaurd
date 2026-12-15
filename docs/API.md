# API reference

Base path `/api/v1`. Browser clients use the session cookie plus the `x-csrf-token` header on POST/PUT/PATCH/DELETE. Agent endpoints use `Authorization: Bearer cga_...`. Errors are JSON `{"detail": ...}`; 401 unauthenticated, 403 role too low, 404 not found or other tenant, 402 subscription, 410 log outside retention, 422 validation, 429 rate limit.

**OpenTelemetry ingest:** `POST /v1/traces` (standard OTLP/HTTP path, also `/api/v1/otlp/v1/traces`), body `application/x-protobuf` or `application/json`, optional `content-encoding: gzip`, auth `Authorization: Bearer cgk_...` or `x-cloudguard-key: cgk_...`. Max 8 MB per request; spans older than the 7-day retention are reported back as `partial_success.rejected_spans`.

**OTLP metrics and logs:** `POST /v1/metrics` and `POST /v1/logs` (same auth and formats). Metrics land in `/api/v1/apm/metrics` and CGQL `Metric`; logs land in log search with their `trace_id`/`span_id`, and show on the trace page.

**OTLP/gRPC:** port 4317 (TLS terminated by nginx, `CG_OTLP_GRPC_PORT`), services `TraceService`, `MetricsService`, `LogsService`; send the ingest key as `authorization: Bearer cgk_...` metadata.

**Deployments:** `POST /v1/deployments` with the ingest key, JSON `{"service","version","revision"?,"description"?,"deployed_by"?}`. A new `service.version` on incoming spans is recorded automatically.

**Browser (RUM):** `GET /api/v1/rum.js` (script), `POST /api/v1/rum/collect?key=cgb_...` (public browser key; only accepts RUM events, checks the key's allowed origins, CORS). Browser keys are created with `POST /api/v1/ingest-keys {"name","kind":"browser","allowed_origins":[...]}` and are refused by every other ingest endpoint.

**Query (CGQL):** `POST /api/v1/query {"query": "SELECT count(*) FROM Transaction FACET service TIMESERIES SINCE 6 hours ago"}`. Sources: Transaction, Span, Log, HostSample, Metric, PageView, Check; functions: count, avg, min, max, sum, percentile, uniquecount, latest, rate; clauses WHERE (=, !=, <, >, IN, LIKE, IS NULL, AND), FACET, SINCE, TIMESERIES, LIMIT. 15 s statement timeout, organization-scoped. `GET /api/v1/query/schema` lists fields.

**Agents:** Linux `GET /api/v1/agent/install.sh`; Windows `GET /api/v1/agent/install.ps1` and `/api/v1/agent/cloudguard-agent.ps1`; Kubernetes `GET /api/v1/agent/kubernetes.yaml?cluster=name`. Agent 0.3 sends CPU breakdown, per-core, swap, cached/buffers, disk I/O, inodes, interface errors, TCP states, top processes and per-container stats; Windows also sends event log lines to `POST /api/v1/agent/logs/lines`.

**Public:** `GET /api/v1/public/status/{slug}` needs no login and never returns monitor targets.

| Method | Path | Module |
|---|---|---|
| GET | `/api/v1/agent/cloudguard-agent.ps1` | agent |
| GET | `/api/v1/agent/cloudguard-agent.py` | agent |
| GET | `/api/v1/agent/cloudguard-agent.service` | agent |
| POST | `/api/v1/agent/containers/snapshot` | agent |
| POST | `/api/v1/agent/enroll` | agent |
| POST | `/api/v1/agent/heartbeat` | agent |
| GET | `/api/v1/agent/install.ps1` | agent |
| GET | `/api/v1/agent/install.sh` | agent |
| GET | `/api/v1/agent/kubernetes.yaml` | agent |
| POST | `/api/v1/agent/logs/lines` | agent |
| POST | `/api/v1/agent/metrics` | agent |
| POST | `/api/v1/agent/services` | agent |
| GET | `/api/v1/alert-rules` | alerts |
| POST | `/api/v1/alert-rules` | alerts |
| PATCH | `/api/v1/alert-rules/{rule_id}` | alerts |
| DELETE | `/api/v1/alert-rules/{rule_id}` | alerts |
| GET | `/api/v1/alerts` | alerts |
| GET | `/api/v1/alerts/{alert_id}` | alerts |
| POST | `/api/v1/alerts/{alert_id}/acknowledge` | alerts |
| GET | `/api/v1/alerts/{alert_id}/explain` | alerts |
| POST | `/api/v1/alerts/{alert_id}/explain/ai` | alerts |
| POST | `/api/v1/alerts/{alert_id}/resolve` | alerts |
| POST | `/api/v1/alerts/{alert_id}/snooze` | alerts |
| GET | `/api/v1/notifications` | alerts |
| POST | `/api/v1/notifications/read-all` | alerts |
| GET | `/api/v1/apm/deployments` | apm |
| POST | `/api/v1/apm/deployments` | apm |
| GET | `/api/v1/apm/errors` | apm |
| GET | `/api/v1/apm/errors/{error_id}` | apm |
| PATCH | `/api/v1/apm/errors/{error_id}` | apm |
| GET | `/api/v1/apm/map` | apm |
| GET | `/api/v1/apm/metrics` | apm |
| GET | `/api/v1/apm/services/{service}/runtime` | apm (runtime charts + metric names) |
| GET | `/api/v1/apm/services/{service}/metric?name=&split=` | apm (one metric; counters as a rate per second) |
| GET | `/api/v1/apm/services` | apm |
| GET | `/api/v1/apm/services/{service}` | apm |
| PATCH | `/api/v1/apm/services/{service}/settings` | apm |
| GET | `/api/v1/infra/dashboard?minutes=&servers=id,id` | infrastructure dashboard: hosts, a series per host per panel, busiest containers |
| GET | `/api/v1/services` | every database and service check on every host (kind, host, health, last numbers) |
| GET | `/api/v1/apm/live?service=` | apm (server-sent events: `spans` within about a second of new spans) |
| GET | `/api/v1/apm/traces?service=&error=&min_ms=&q=&sort=recent&limit=` | apm (trace roots with span/service counts; `sort` recent or slowest; `minutes` 5, 10, 15, 60 … 10080) |
| GET | `/api/v1/apm/traces/{trace_id}` | apm |
| GET | `/api/v1/ingest-keys` | apm |
| POST | `/api/v1/ingest-keys` | apm |
| DELETE | `/api/v1/ingest-keys/{key_id}` | apm |
| POST | `/api/v1/otlp/v1/deployments` | apm |
| POST | `/api/v1/otlp/v1/logs` | apm |
| POST | `/api/v1/otlp/v1/metrics` | apm |
| POST | `/api/v1/otlp/v1/traces` | apm |
| POST | `/api/v1/auth/forgot-password` | auth |
| POST | `/api/v1/auth/login` | auth |
| POST | `/api/v1/auth/login/mfa` | auth |
| POST | `/api/v1/auth/logout` | auth |
| POST | `/api/v1/auth/register` | auth |
| POST | `/api/v1/auth/resend-verification` | auth |
| POST | `/api/v1/auth/reset-password` | auth |
| GET | `/api/v1/auth/sso/callback` | auth |
| GET | `/api/v1/auth/sso/start` | auth |
| POST | `/api/v1/auth/verify-email` | auth |
| GET | `/api/v1/invitations/{token}` | auth |
| POST | `/api/v1/invitations/{token}/accept` | auth |
| GET | `/api/v1/me` | auth |
| PATCH | `/api/v1/me` | auth |
| POST | `/api/v1/me/mfa/disable` | auth |
| POST | `/api/v1/me/mfa/enable` | auth |
| POST | `/api/v1/me/mfa/recovery-codes` | auth |
| POST | `/api/v1/me/mfa/setup` | auth |
| POST | `/api/v1/me/password` | auth |
| GET | `/api/v1/setup` | auth |
| POST | `/api/v1/billing/cancel` | billing |
| POST | `/api/v1/billing/checkout` | billing |
| GET | `/api/v1/billing/plans` | billing |
| GET | `/api/v1/billing/subscription` | billing |
| GET | `/api/v1/billing/usage` | billing |
| POST | `/api/v1/billing/webhooks/{provider_name}` | billing |
| POST | `/api/v1/agent/logs/complete-upload` | logs |
| POST | `/api/v1/agent/logs/upload-session` | logs |
| PUT | `/api/v1/agent/logs/upload/{upload_id}` | logs |
| GET | `/api/v1/containers/{container_id}/logs` | logs |
| GET | `/api/v1/containers/{container_id}/logs/dates` | logs |
| GET | `/api/v1/containers/{container_id}/logs/download` | logs |
| GET | `/api/v1/logs/search` | logs |
| GET | `/api/v1/internal/metrics` | main |
| GET | `/api/v1/monitors` | monitoring |
| POST | `/api/v1/monitors` | monitoring |
| GET | `/api/v1/monitors/{monitor_id}` | monitoring |
| PATCH | `/api/v1/monitors/{monitor_id}` | monitoring |
| DELETE | `/api/v1/monitors/{monitor_id}` | monitoring |
| POST | `/api/v1/monitors/{monitor_id}/check` | monitoring |
| GET | `/api/v1/monitors/{monitor_id}/checks` | monitoring |
| GET | `/api/v1/notification-channels` | monitoring |
| POST | `/api/v1/notification-channels` | monitoring |
| PATCH | `/api/v1/notification-channels/{channel_id}` | monitoring |
| DELETE | `/api/v1/notification-channels/{channel_id}` | monitoring |
| POST | `/api/v1/notification-channels/{channel_id}/test` | monitoring |
| GET | `/api/v1/public/status/{slug}` | monitoring |
| GET | `/api/v1/status-page` | monitoring |
| PUT | `/api/v1/status-page` | monitoring |
| GET | `/api/v1/dashboards` | observe |
| POST | `/api/v1/dashboards` | observe |
| GET | `/api/v1/dashboards/{dash_id}` | observe |
| PATCH | `/api/v1/dashboards/{dash_id}` | observe |
| DELETE | `/api/v1/dashboards/{dash_id}` | observe |
| POST | `/api/v1/query` | observe |
| GET | `/api/v1/query/schema` | observe |
| GET | `/api/v1/rum.js` | observe |
| GET | `/api/v1/rum/apps` | observe |
| GET | `/api/v1/rum/apps/{app}` | observe |
| POST | `/api/v1/rum/collect` | observe |
| GET | `/api/v1/slos` | observe |
| POST | `/api/v1/slos` | observe |
| GET | `/api/v1/slos/{slo_id}` | observe |
| PUT | `/api/v1/slos/{slo_id}` | observe |
| DELETE | `/api/v1/slos/{slo_id}` | observe |
| GET | `/api/v1/maintenance-windows` | oncall |
| POST | `/api/v1/maintenance-windows` | oncall |
| DELETE | `/api/v1/maintenance-windows/{wid}` | oncall |
| POST | `/api/v1/maintenance-windows/{wid}/end` | oncall |
| GET | `/api/v1/oncall/now` | oncall |
| GET | `/api/v1/oncall/policies` | oncall |
| POST | `/api/v1/oncall/policies` | oncall |
| PUT | `/api/v1/oncall/policies/{pid}` | oncall |
| DELETE | `/api/v1/oncall/policies/{pid}` | oncall |
| GET | `/api/v1/oncall/schedules` | oncall |
| POST | `/api/v1/oncall/schedules` | oncall |
| PUT | `/api/v1/oncall/schedules/{sid}` | oncall |
| DELETE | `/api/v1/oncall/schedules/{sid}` | oncall |
| GET | `/api/v1/audit-logs` | orgs |
| POST | `/api/v1/organizations` | orgs |
| GET | `/api/v1/organizations/current` | orgs |
| PATCH | `/api/v1/organizations/current` | orgs |
| POST | `/api/v1/organizations/current/invitations` | orgs |
| DELETE | `/api/v1/organizations/current/invitations/{inv_id}` | orgs |
| GET | `/api/v1/organizations/current/members` | orgs |
| PATCH | `/api/v1/organizations/current/members/{member_id}` | orgs |
| DELETE | `/api/v1/organizations/current/members/{member_id}` | orgs |
| GET | `/api/v1/organizations/current/security` | orgs |
| PUT | `/api/v1/organizations/current/security` | orgs |
| POST | `/api/v1/organizations/current/transfer-ownership/{member_id}` | orgs |
| POST | `/api/v1/organizations/{org_id}/switch` | orgs |
| GET | `/api/v1/containers` | overview |
| GET | `/api/v1/onboarding` | overview |
| GET | `/api/v1/overview` | overview |
| GET | `/api/v1/admin/jobs` | platform |
| GET | `/api/v1/admin/organizations` | platform |
| POST | `/api/v1/admin/organizations/{org_id}/plan/{plan_code}` | platform |
| POST | `/api/v1/admin/organizations/{org_id}/suspend` | platform |
| GET | `/api/v1/dashboard` | platform |
| GET | `/api/v1/health` | platform |
| GET | `/api/v1/ready` | platform |
| GET | `/api/v1/containers/{container_id}` | servers |
| GET | `/api/v1/containers/{container_id}/stats` | servers |
| GET | `/api/v1/servers` | servers |
| POST | `/api/v1/servers/enrollment-tokens` | servers |
| GET | `/api/v1/servers/enrollment-tokens/{token_id}` | servers |
| GET | `/api/v1/servers/{server_id}` | servers |
| PATCH | `/api/v1/servers/{server_id}` | servers |
| DELETE | `/api/v1/servers/{server_id}` | servers |
| GET | `/api/v1/servers/{server_id}/container-stats` | servers |
| GET | `/api/v1/servers/{server_id}/containers` | servers |
| GET | `/api/v1/servers/{server_id}/events` | servers |
| PATCH | `/api/v1/servers/{server_id}/log-collection` | servers |
| GET | `/api/v1/servers/{server_id}/metrics` | servers |
| GET | `/api/v1/servers/{server_id}/processes` | servers |
| POST | `/api/v1/servers/{server_id}/revoke` | servers |
| GET | `/api/v1/servers/{server_id}/services` | servers |
| GET | `/api/v1/services/{instance_id}/samples` | servers |

OpenAPI schema: `/api/openapi.json`; Swagger UI at `/api/docs` outside production.
