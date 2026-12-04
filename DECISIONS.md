# Decisions

1. **Monorepo, Python API + Next.js web** — one language for API/agent/jobs; Next.js for a fast app UI.
2. **Server-side sessions + CSRF header** instead of JWT — instant revocation, no tokens in JS.
3. **Agent in stdlib Python** — no dependency installs on customer hosts; Python 3.8+ is on all target distros.
4. **Logs as gzip chunks in object storage, indexed in Postgres** — cheap, simple retention by date prefix; no Elasticsearch for MVP.
5. **Retention enforced twice** — API refuses dates outside today+6 (410) even before the purge job runs.
6. **UTC day partitions** — retention boundaries are unambiguous across time zones.
7. **Checkpoint = last timestamp + 5 s overlap with de-dupe** — Docker interleaves stdout/stderr out of order; overlap avoids loss, de-dupe avoids repeats.
8. **Celery + Redis for jobs** — job runs recorded in `background_job_records` so admins see failures.
9. **Manual billing provider by default** — internal use works without Stripe; no fake "paid" states.
10. **Cross-tenant = 404** — no existence leak.
