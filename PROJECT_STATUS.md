# CloudGuard — Project Status

_Last updated: 2026-12-04_

## Done
- API (FastAPI, SQLAlchemy 2, Alembic): auth, orgs/roles/invitations, servers & enrollment, agent ingest, metrics, Docker inventory, container logs (daily UTC partitions, 7-day retention), alerts, billing adapter (manual + Stripe), audit log, background jobs.
- Linux agent (stdlib Python, systemd unit, install.sh).
- Tests: API 39 passed, agent 9 passed. Real end-to-end check with Docker: 334/334 lines per stream across an agent restart, 0 duplicates, 0 missing.

## In progress
- Next.js web app.

## Next
- Docker Compose + Nginx deployment, docs, CI.
