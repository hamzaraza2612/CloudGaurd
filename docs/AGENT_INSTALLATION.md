# Agent installation

Three agents, one enrollment token flow: **Linux** (Python, systemd), **Windows** (PowerShell, scheduled task) and **Kubernetes** (one pod per cluster). In **Servers → Add server**, pick the tab for the platform.

## Linux

In the web app: **Servers → Add server**, choose a name, copy the command (token is single-use, expires in 60 min):
```bash
curl -fsSL https://<domain>/api/v1/agent/install.sh | sudo bash -s -- --url https://<domain> --token cge_...
```
Options: `--no-docker` (host metrics only), `--no-logs` (no container log collection), `--ca-file <pem>`
(private/self-signed CA), `--uninstall`.

What it does: creates system user `cloudguard-agent` (added to the `docker` group unless `--no-docker`),
installs `/opt/cloudguard/cloudguard_agent.py`, enrolls and writes `/etc/cloudguard/agent.json` (mode 600),
and starts the hardened `cloudguard-agent.service`.

Collected (agent 0.3): CPU by type (user, system, iowait, steal) and per core, memory with cached/buffers, swap, load,
every filesystem with inodes, disk I/O (read/write bytes, IOPS, busy %), interface rates/errors/drops, TCP connection
states, the 15 busiest processes (`--no-processes` to turn off; arguments that look like secrets are removed on the
host), per-container CPU/memory/network/block I/O, every 30 s; heartbeat; container inventory with
state/restarts/health; container stdout/stderr logs, gzipped in chunks, spooled up to 200 MB on disk while the
platform is unreachable, with checkpoints so restarts neither lose nor duplicate lines.

Commands: `cloudguard-agent status`, `journalctl -u cloudguard-agent -f`. Revoking a server in the UI makes the
agent stop (HTTP 401 → exit code 3, systemd will not loop on it).

### How heavy is the agent?
Measured with agent 0.4 on a 4-core VM, 5 minutes per run, every container writing 10 log lines a second:

| Load | Agent CPU (of one core) | Agent memory |
|---|---|---|
| Idle host, 20 containers | ~0.4 % | 32 MB |
| 60 containers, 600 log lines/s | 4.4 % (agent 0.3: 9.5 %) | 32 MB |
| 150 containers, 1,500 log lines/s | 5.9 % | 34 MB |

No line was lost or duplicated in these runs (each container numbered its lines; the stored logs had no gaps), and
the agent was restarted three times during them. The host page shows the agent's own CPU and memory next to its
version. systemd also caps it (`CPUQuota=25%`, `MemoryMax=256M`, `Nice=10`), so it gives way to your applications
on a busy host.

What makes it light: one kept-alive HTTPS connection instead of a TLS handshake per request, a fast timestamp
parser, and on hosts with many containers logs are read less often (every `containers ÷ 5` seconds, 10–60 s) so each
upload carries more lines. If the server answers "too many requests" the chunk is kept on disk and retried.

### Host keeps going offline, or "log read failed: TimeoutError"
Since agent 0.4.2 the heartbeat and host metrics run on their own thread and connection, so slow Docker log reads can
no longer make a host look offline. Update the agent (below) first. What the log lines mean:

- Check what the host says first:
  ```bash
  sudo journalctl -u cloudguard-agent --since "2 hours ago" | grep -E '"task": "(hb|metrics)"|agent started|oom|Killed'
  ```
  `"task": "hb"` lines are failed heartbeats (with the HTTP status or network error), `agent started` more than once
  means the agent restarted, and `oom` / `Killed` means it hit its memory limit (`MemoryMax=256M` in the unit).
- A host counts as offline after 90 s without a heartbeat, or three collection intervals if that is longer. Since
  0.4.3 a failed heartbeat is retried within 15 s instead of backing off for minutes.
- `log read failed ... TimeoutError`: Docker took more than 10 s to answer for that container's logs, usually because its
  log file is very large (no rotation). The agent skips that container for 5 minutes; after 3 timed-out reads with no
  progress it skips the backlog and continues from now (`log backlog skipped`). Fix it at the source with log rotation
  in `/etc/docker/daemon.json`, then `sudo systemctl restart docker` (applies to containers created afterwards):
  ```json
  { "log-driver": "json-file", "log-opts": { "max-size": "50m", "max-file": "3" } }
  ```
  or per service in compose: `logging: { driver: json-file, options: { max-size: "50m", max-file: "3" } }`.
- `log chunk discarded ... Daily log volume limit reached`: that container wrote more than the daily limit (512 MB a
  container a day by default). The agent stops reading it until the next UTC day. Lower the app's log level, or raise
  the limit on the CloudGuard server in `.env` with `CG_LOG_CONTAINER_DAILY_MAX_BYTES=1073741824` (1 GB) and
  `docker compose up -d`.

### Updating the agent
After updating the CloudGuard server, update each host's agent (keeps its enrollment):
```bash
sudo curl -fsSL https://<domain>/api/v1/agent/cloudguard-agent.py -o /opt/cloudguard-agent/cloudguard_agent.py
```
```bash
sudo curl -fsSL https://<domain>/api/v1/agent/cloudguard-agent.service -o /etc/systemd/system/cloudguard-agent.service
```
```bash
sudo systemctl daemon-reload && sudo systemctl restart cloudguard-agent
```
Add `--cacert <pem>` to curl if you use a private CA.

Requirements: Python 3.8+, systemd, Linux. Docker log collection uses the Docker socket and the json-file or
local logging driver.

## Databases and services
`cloudguard-agent service-add | service-remove | service-test` adds MySQL, PostgreSQL, Redis and Nginx health checks.
See [MONITORING.md](MONITORING.md#databases-and-services-agent).

## Windows
Windows Server 2016+ or Windows 10+, PowerShell 5.1 or 7, run **as Administrator**:
```powershell
& ([scriptblock]::Create((irm https://<domain>/api/v1/agent/install.ps1))) -Url https://<domain> -Token cge_...
```
Installs `C:\Program Files\CloudGuard\cloudguard-agent.ps1`, keeps the credential in `C:\ProgramData\CloudGuard`
(ACL: SYSTEM and Administrators only) and registers the scheduled task **CloudGuard Agent** (SYSTEM, at startup,
restarts on failure). Uninstall with `-Uninstall`.

Collected every 30 s: CPU (user/privileged) and per core, memory, page file, volumes, disk and network throughput,
TCP connections, top processes, automatic services that are not running, IIS sites and SQL Server instances, and
Error/Critical events from the System and Application logs (searchable in Log search as `eventlog:System`).

With a self-signed certificate, import it into *Trusted Root Certification Authorities* first:
`Import-Certificate -FilePath cert.pem -CertStoreLocation Cert:\LocalMachine\Root`.

> The Windows agent is covered by API tests for everything it sends, but it has not yet been run on a real Windows
> host in CI. Try it on one server first.

## Kubernetes
```bash
curl -fsSL https://<domain>/api/v1/agent/kubernetes.yaml | sed 's/CLOUDGUARD_TOKEN_HERE/cge_.../' | kubectl apply -f -
```
Creates namespace `cloudguard`, a service account with a **read-only** ClusterRole (nodes, pods, namespaces,
metrics.k8s.io) and one Deployment. On first start the pod enrolls and stores its credential in the Secret
`cloudguard-agent-credential`. The cluster shows as one server: nodes as services (`k8s_node`), pods as containers with
namespace, restarts and phase; CPU and memory need metrics-server. Remove: `kubectl delete namespace cloudguard`.
