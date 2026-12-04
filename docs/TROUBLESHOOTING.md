# Troubleshooting

| Symptom | Check |
|---|---|
| Site returns 502 | `docker compose ps`; `docker compose logs api web nginx`. |
| `worker`/`scheduler` restarting | `docker compose logs worker` — usually Redis/DB connectivity or env vars. |
| Server shows offline | On the host: `systemctl status cloudguard-agent`, `journalctl -u cloudguard-agent -n 100`; outbound 443 to the platform; clock in sync. |
| Agent exits with code 3 | Server was revoked or credential invalid — re-enroll with a new token. |
| Enrollment returns 402 | Subscription not active or server limit reached — Subscription page or `set-plan`. |
| No container logs | Agent installed with `--no-logs`/`--no-docker`, agent user not in `docker` group, or container uses a logging driver other than json-file/local. |
| Logs for a date return 410 | Expected: only the last 7 UTC days are kept. |
| Agent TLS error with self-signed cert | Install with `--ca-file /path/fullchain.pem`. |
| Emails not sent | Set `CG_SMTP_*`; check `docker compose logs worker api`. |
| Background job status | `/admin` page, or `docker compose exec api python -m cloudguard.cli run-job <name> --dry-run`. |
