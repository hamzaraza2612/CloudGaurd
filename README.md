# CloudGuard

Self-hostable, multi-tenant monitoring for Linux servers, Docker containers and applications:
server health metrics, container inventory and events, **container log collection with strict 7-day retention** and
cross-container log search, uptime and TLS checks with a public status page, MySQL/PostgreSQL/Redis/Nginx health,
OpenTelemetry APM (traces, slow queries, errors inbox), an **incident explainer** (rules plus optional AI summary),
alerts to email, Slack, Telegram, WhatsApp and webhooks, team roles, and subscription plans.

See [docs/MONITORING.md](docs/MONITORING.md) and [docs/APM.md](docs/APM.md) for the monitoring, APM and explainer features.
Running it for your own company only (no subscription, invitation-only)? See [docs/COMPANY_EDITION.md](docs/COMPANY_EDITION.md).

| Component | Tech | Path |
|---|---|---|
| API + jobs | Python 3.13, FastAPI, SQLAlchemy, Alembic, Celery | `apps/api` |
| Web app | Next.js 15, React 19, Tailwind | `apps/web` |
| Agent | Python 3.8+ stdlib only, systemd | `apps/agent` |
| Edge | nginx (TLS, rate limits) | `infra/nginx` |
| Data | PostgreSQL 16, Redis 7, local volume or S3 for logs | `docker-compose.yml` |

## Quick start (internal company use)

On an Ubuntu 22.04/24.04 server with ports 80/443 open and a DNS name pointing at it:

```bash
git clone <this repo> cloudguard && cd cloudguard
sudo scripts/install-server.sh monitor.yourcompany.com you@yourcompany.com
docker compose exec api python -m cloudguard.cli create-user you@yourcompany.com "Your Company" --platform-admin
docker compose exec api python -m cloudguard.cli list-orgs          # copy the org id
docker compose exec api python -m cloudguard.cli set-plan <org-id> enterprise
```

Open `https://monitor.yourcompany.com`, sign in, go to **Servers → Add server**, and run the
one-line install command it shows on each server you want to monitor.

Docs: [Installation](docs/INSTALLATION.md) · [Deployment](docs/DEPLOYMENT.md) ·
[Agent](docs/AGENT_INSTALLATION.md) · [Architecture](docs/ARCHITECTURE.md) · [API](docs/API.md) ·
[Security](docs/SECURITY.md) · [2FA/SSO](docs/SSO_2FA.md) · [Backup/Restore](docs/BACKUP_RESTORE.md) ·
[Troubleshooting](docs/TROUBLESHOOTING.md) · [Decisions](DECISIONS.md) · [Status](PROJECT_STATUS.md)

## Development

```bash
python3 -m venv .venv && . .venv/bin/activate && pip install -r apps/api/requirements-dev.txt
# needs PostgreSQL; tests create/drop schema in CG_DATABASE_URL
CG_ENV=test CG_DATABASE_URL=postgresql+psycopg://cg:cg@localhost/cg_test (cd apps/api && pytest)
python -m pytest apps/agent/tests
cd apps/web && npm ci && npm run lint && npm run typecheck && npm test && npm run build
```
