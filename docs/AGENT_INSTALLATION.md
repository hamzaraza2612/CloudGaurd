# Agent installation

In the web app: **Servers → Add server**, choose a name, copy the command (token is single-use, expires in 60 min):
```bash
curl -fsSL https://<domain>/api/v1/install.sh | sudo bash -s -- --url https://<domain> --token cge_...
```
Options: `--no-docker` (host metrics only), `--no-logs` (no container log collection), `--ca-file <pem>`
(private/self-signed CA), `--uninstall`.

What it does: creates system user `cloudguard-agent` (added to the `docker` group unless `--no-docker`),
installs `/opt/cloudguard/cloudguard_agent.py`, enrolls and writes `/etc/cloudguard/agent.json` (mode 600),
and starts the hardened `cloudguard-agent.service`.

Collected: CPU, memory, swap, load, disks, network rates every 30 s; heartbeat; container inventory with
state/restarts/health; container stdout/stderr logs, gzipped in chunks, spooled up to 200 MB on disk while the
platform is unreachable, with checkpoints so restarts neither lose nor duplicate lines.

Commands: `cloudguard-agent status`, `journalctl -u cloudguard-agent -f`. Revoking a server in the UI makes the
agent stop (HTTP 401 → exit code 3, systemd will not loop on it).

Requirements: Python 3.8+, systemd, Linux. Docker log collection uses the Docker socket and the json-file or
local logging driver.

## Databases and services
`cloudguard-agent service-add | service-remove | service-test` adds MySQL, PostgreSQL, Redis and Nginx health checks.
See [MONITORING.md](MONITORING.md#databases-and-services-agent).
