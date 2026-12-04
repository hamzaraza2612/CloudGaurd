# API reference

Base path `/api/v1`. Browser clients use the session cookie plus the `x-csrf-token` header on POST/PUT/PATCH/DELETE. Agent endpoints use `Authorization: Bearer cga_...`. Errors are JSON `{"detail": ...}`; 401 unauthenticated, 403 role too low, 404 not found or other tenant, 402 subscription, 410 log outside retention, 422 validation, 429 rate limit.

**OpenTelemetry ingest:** `POST /v1/traces` (standard OTLP/HTTP path, also `/api/v1/otlp/v1/traces`), body `application/x-protobuf` or `application/json`, optional `content-encoding: gzip`, auth `Authorization: Bearer cgk_...` or `x-cloudguard-key: cgk_...`. Max 8 MB per request; spans older than the 7-day retention are reported back as `partial_success.rejected_spans`.

**Public:** `GET /api/v1/public/status/{slug}` needs no login and never returns monitor targets.

| Method | Path | Module |
|---|---|---|
| GET | `/api/v1/agent/cloudguard-agent.py` | agent |
| GET | `/api/v1/agent/cloudguard-agent.service` | agent |
| POST | `/api/v1/agent/containers/snapshot` | agent |
| POST | `/api/v1/agent/enroll` | agent |
| POST | `/api/v1/agent/heartbeat` | agent |
| GET | `/api/v1/agent/install.sh` | agent |
| POST | `/api/v1/agent/metrics` | agent |
| POST | `/api/v1/agent/services` | agent |
| GET | `/api/v1/alert-rules` | alerts |
| POST | `/api/v1/alert-rules` | alerts |
| DELETE | `/api/v1/alert-rules/{rule_id}` | alerts |
| PATCH | `/api/v1/alert-rules/{rule_id}` | alerts |
| GET | `/api/v1/alerts` | alerts |
| GET | `/api/v1/alerts/{alert_id}` | alerts |
| POST | `/api/v1/alerts/{alert_id}/acknowledge` | alerts |
| GET | `/api/v1/alerts/{alert_id}/explain` | alerts |
| POST | `/api/v1/alerts/{alert_id}/explain/ai` | alerts |
| POST | `/api/v1/alerts/{alert_id}/resolve` | alerts |
| GET | `/api/v1/notifications` | alerts |
| POST | `/api/v1/notifications/read-all` | alerts |
| GET | `/api/v1/apm/errors` | apm |
| GET | `/api/v1/apm/errors/{error_id}` | apm |
| PATCH | `/api/v1/apm/errors/{error_id}` | apm |
| GET | `/api/v1/apm/services` | apm |
| GET | `/api/v1/apm/services/{service}` | apm |
| GET | `/api/v1/apm/traces` | apm |
| GET | `/api/v1/apm/traces/{trace_id}` | apm |
| GET | `/api/v1/ingest-keys` | apm |
| POST | `/api/v1/ingest-keys` | apm |
| DELETE | `/api/v1/ingest-keys/{key_id}` | apm |
| POST | `/api/v1/otlp/v1/traces` | apm |
| POST | `/api/v1/auth/forgot-password` | auth |
| POST | `/api/v1/auth/login` | auth |
| POST | `/api/v1/auth/logout` | auth |
| POST | `/api/v1/auth/register` | auth |
| POST | `/api/v1/auth/resend-verification` | auth |
| POST | `/api/v1/auth/reset-password` | auth |
| POST | `/api/v1/auth/verify-email` | auth |
| GET | `/api/v1/invitations/{token}` | auth |
| POST | `/api/v1/invitations/{token}/accept` | auth |
| GET | `/api/v1/me` | auth |
| PATCH | `/api/v1/me` | auth |
| POST | `/api/v1/me/password` | auth |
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
| GET | `/api/v1/monitors` | monitoring |
| POST | `/api/v1/monitors` | monitoring |
| DELETE | `/api/v1/monitors/{monitor_id}` | monitoring |
| GET | `/api/v1/monitors/{monitor_id}` | monitoring |
| PATCH | `/api/v1/monitors/{monitor_id}` | monitoring |
| POST | `/api/v1/monitors/{monitor_id}/check` | monitoring |
| GET | `/api/v1/monitors/{monitor_id}/checks` | monitoring |
| GET | `/api/v1/notification-channels` | monitoring |
| POST | `/api/v1/notification-channels` | monitoring |
| DELETE | `/api/v1/notification-channels/{channel_id}` | monitoring |
| PATCH | `/api/v1/notification-channels/{channel_id}` | monitoring |
| POST | `/api/v1/notification-channels/{channel_id}/test` | monitoring |
| GET | `/api/v1/public/status/{slug}` | monitoring |
| GET | `/api/v1/status-page` | monitoring |
| PUT | `/api/v1/status-page` | monitoring |
| GET | `/api/v1/audit-logs` | organizations |
| POST | `/api/v1/organizations` | organizations |
| GET | `/api/v1/organizations/current` | organizations |
| PATCH | `/api/v1/organizations/current` | organizations |
| POST | `/api/v1/organizations/current/invitations` | organizations |
| DELETE | `/api/v1/organizations/current/invitations/{inv_id}` | organizations |
| GET | `/api/v1/organizations/current/members` | organizations |
| DELETE | `/api/v1/organizations/current/members/{member_id}` | organizations |
| PATCH | `/api/v1/organizations/current/members/{member_id}` | organizations |
| POST | `/api/v1/organizations/current/transfer-ownership/{member_id}` | organizations |
| POST | `/api/v1/organizations/{org_id}/switch` | organizations |
| GET | `/api/v1/admin/jobs` | platform |
| GET | `/api/v1/admin/organizations` | platform |
| POST | `/api/v1/admin/organizations/{org_id}/plan/{plan_code}` | platform |
| POST | `/api/v1/admin/organizations/{org_id}/suspend` | platform |
| GET | `/api/v1/dashboard` | platform |
| GET | `/api/v1/health` | platform |
| GET | `/api/v1/internal/metrics` | platform |
| GET | `/api/v1/ready` | platform |
| GET | `/api/v1/containers/{container_id}` | servers |
| GET | `/api/v1/servers` | servers |
| POST | `/api/v1/servers/enrollment-tokens` | servers |
| GET | `/api/v1/servers/enrollment-tokens/{token_id}` | servers |
| DELETE | `/api/v1/servers/{server_id}` | servers |
| GET | `/api/v1/servers/{server_id}` | servers |
| PATCH | `/api/v1/servers/{server_id}` | servers |
| GET | `/api/v1/servers/{server_id}/containers` | servers |
| GET | `/api/v1/servers/{server_id}/events` | servers |
| PATCH | `/api/v1/servers/{server_id}/log-collection` | servers |
| GET | `/api/v1/servers/{server_id}/metrics` | servers |
| POST | `/api/v1/servers/{server_id}/revoke` | servers |
| GET | `/api/v1/servers/{server_id}/services` | servers |
| GET | `/api/v1/services/{instance_id}/samples` | servers |

OpenAPI schema: `/api/openapi.json`; Swagger UI at `/api/docs` outside production.
