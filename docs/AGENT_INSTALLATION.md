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
