# Installation

## Requirements
- Linux host (Ubuntu 22.04/24.04 tested), 2 vCPU / 4 GB RAM minimum, 40 GB+ disk (log store grows with
  container log volume × 7 days).
- Docker Engine 24+ with the Compose plugin.
- A DNS name for the platform and inbound TCP 80 and 443.

## Automated
`sudo scripts/install-server.sh <domain> <admin-email>` installs Docker if missing, creates `.env` with
random secrets, obtains a Let's Encrypt certificate (falls back to self-signed), and starts the stack.

## Manual
```bash
cp .env.example .env && chmod 600 .env      # set CG_DOMAIN, CG_PUBLIC_URL, CG_SECRET_KEY, POSTGRES_PASSWORD
openssl rand -hex 32                        # use for CG_SECRET_KEY and POSTGRES_PASSWORD
scripts/gen-selfsigned-cert.sh <domain>     # or put real certs in infra/nginx/certs/{fullchain,privkey}.pem
docker compose up -d --build
```
The `migrate` service runs `alembic upgrade head` before the API starts; plans are seeded by migration.

## First admin and plan
```bash
docker compose exec api python -m cloudguard.cli create-user admin@company.com "Company" --platform-admin
docker compose exec api python -m cloudguard.cli list-orgs
docker compose exec api python -m cloudguard.cli set-plan <org-id> enterprise
```
Without SMTP configured, invitation links are shown in the UI to copy, and password resets are done with
`cloudguard.cli reset-password <email>`.

## Other CLI commands
`make-platform-admin`, `reset-password`, `plans-sync <file.json>` (set prices/limits and Stripe price ids),
`run-job <log_retention|token_cleanup|metric_retention|subscription_reconcile|alert_eval|stale_status> [--dry-run]`.
