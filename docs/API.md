# API reference

Base path `/api/v1`. Browser clients use the session cookie plus the `x-csrf-token` header on POST/PUT/PATCH/DELETE. Agent endpoints use `Authorization: Bearer cga_...`. Errors are JSON `{"detail": ...}`; 401 unauthenticated, 403 role too low, 404 not found or other tenant, 402 subscription, 410 log outside retention, 422 validation, 429 rate limit.

| Method | Path | Module |
|---|---|---|
| GET | `/api/v1/cloudguard-agent.py` | agent |
| GET | `/api/v1/cloudguard-agent.service` | agent |
| GET | `/api/v1/install.sh` | agent |
| POST | `/api/v1/containers/snapshot` | agent |
| POST | `/api/v1/enroll` | agent |
| POST | `/api/v1/heartbeat` | agent |
| POST | `/api/v1/metrics` | agent |
| DELETE | `/api/v1/alert-rules/{rule_id}` | alerts |
| GET | `/api/v1/alert-rules` | alerts |
| GET | `/api/v1/alerts` | alerts |
| GET | `/api/v1/alerts/{alert_id}` | alerts |
| GET | `/api/v1/notifications` | alerts |
| PATCH | `/api/v1/alert-rules/{rule_id}` | alerts |
| POST | `/api/v1/alert-rules` | alerts |
| POST | `/api/v1/alerts/{alert_id}/acknowledge` | alerts |
| POST | `/api/v1/alerts/{alert_id}/resolve` | alerts |
| POST | `/api/v1/notifications/read-all` | alerts |
| GET | `/api/v1/invitations/{token}` | auth |
| GET | `/api/v1/me` | auth |
| PATCH | `/api/v1/me` | auth |
| POST | `/api/v1/auth/forgot-password` | auth |
| POST | `/api/v1/auth/login` | auth |
| POST | `/api/v1/auth/logout` | auth |
| POST | `/api/v1/auth/register` | auth |
| POST | `/api/v1/auth/resend-verification` | auth |
| POST | `/api/v1/auth/reset-password` | auth |
| POST | `/api/v1/auth/verify-email` | auth |
| POST | `/api/v1/invitations/{token}/accept` | auth |
| POST | `/api/v1/me/password` | auth |
| GET | `/api/v1/plans` | billing |
| GET | `/api/v1/subscription` | billing |
| GET | `/api/v1/usage` | billing |
| POST | `/api/v1/cancel` | billing |
| POST | `/api/v1/checkout` | billing |
| POST | `/api/v1/webhooks/{provider_name}` | billing |
| GET | `/api/v1/containers/{container_id}/logs` | logs |
| GET | `/api/v1/containers/{container_id}/logs/dates` | logs |
| GET | `/api/v1/containers/{container_id}/logs/download` | logs |
| POST | `/api/v1/agent/logs/complete-upload` | logs |
| POST | `/api/v1/agent/logs/upload-session` | logs |
| PUT | `/api/v1/agent/logs/upload/{upload_id}` | logs |
| DELETE | `/api/v1/organizations/current/invitations/{inv_id}` | orgs |
| DELETE | `/api/v1/organizations/current/members/{member_id}` | orgs |
| GET | `/api/v1/audit-logs` | orgs |
| GET | `/api/v1/organizations/current` | orgs |
| GET | `/api/v1/organizations/current/members` | orgs |
| PATCH | `/api/v1/organizations/current` | orgs |
| PATCH | `/api/v1/organizations/current/members/{member_id}` | orgs |
| POST | `/api/v1/organizations` | orgs |
| POST | `/api/v1/organizations/current/invitations` | orgs |
| POST | `/api/v1/organizations/current/transfer-ownership/{member_id}` | orgs |
| POST | `/api/v1/organizations/{org_id}/switch` | orgs |
| GET | `/api/v1/admin/jobs` | platform |
| GET | `/api/v1/admin/organizations` | platform |
| GET | `/api/v1/dashboard` | platform |
| GET | `/api/v1/health` | platform |
| GET | `/api/v1/ready` | platform |
| POST | `/api/v1/admin/organizations/{org_id}/plan/{plan_code}` | platform |
| POST | `/api/v1/admin/organizations/{org_id}/suspend` | platform |
| DELETE | `/api/v1/servers/{server_id}` | servers |
| GET | `/api/v1/containers/{container_id}` | servers |
| GET | `/api/v1/servers` | servers |
| GET | `/api/v1/servers/enrollment-tokens/{token_id}` | servers |
| GET | `/api/v1/servers/{server_id}` | servers |
| GET | `/api/v1/servers/{server_id}/containers` | servers |
| GET | `/api/v1/servers/{server_id}/metrics` | servers |
| PATCH | `/api/v1/servers/{server_id}` | servers |
| PATCH | `/api/v1/servers/{server_id}/log-collection` | servers |
| POST | `/api/v1/servers/enrollment-tokens` | servers |
| POST | `/api/v1/servers/{server_id}/revoke` | servers |

OpenAPI schema: `/api/openapi.json`; Swagger UI at `/api/docs` outside production.
