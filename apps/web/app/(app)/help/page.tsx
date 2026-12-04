import { Card, PageHeader } from "@/components/ui";

const pre = "overflow-x-auto rounded-lg bg-ink p-3 font-mono text-sm text-emerald-200";

export default function Help() {
  return (
    <>
      <PageHeader title="Help and installation" />
      <div className="grid max-w-4xl gap-4 text-sm leading-relaxed">
        <Card title="Install the agent on Linux">
          <ol className="list-decimal space-y-1 pl-5">
            <li>Go to <b>Servers → Add server</b> and generate an install command. The token is single-use and expires.</li>
            <li>Run it on the Linux host as root. It creates a <code>cloudguard-agent</code> system user, installs the agent to <code>/opt/cloudguard-agent</code>, writes <code>/etc/cloudguard/agent.json</code> (mode 640) and starts the systemd service.</li>
            <li>The server appears as online within a minute.</li>
          </ol>
          <p className="mt-2">Requirements: systemd, curl, Python 3.8 or newer, outbound HTTPS (port 443) to this CloudGuard address. No inbound ports are needed.</p>
          <p className="mt-2">Check the agent:</p>
          <pre className={pre}>{"systemctl status cloudguard-agent\njournalctl -u cloudguard-agent -f\nsudo -u cloudguard-agent python3 /opt/cloudguard-agent/cloudguard_agent.py status"}</pre>
        </Card>
        <Card title="Windows servers">
          <ol className="list-decimal space-y-1 pl-5">
            <li>Go to <b>Servers → Add server</b>, pick the <b>Windows</b> tab and copy the PowerShell command.</li>
            <li>Run it in PowerShell <b>as Administrator</b>. It installs to <code>C:\Program Files\CloudGuard</code>, keeps its credential in <code>C:\ProgramData\CloudGuard</code> (readable only by SYSTEM and Administrators) and registers the scheduled task <code>CloudGuard Agent</code>, which runs as SYSTEM at boot.</li>
            <li>It reports CPU (user/privileged), per-core load, memory and page file, every volume, disk and network throughput, TCP connections, the busiest processes, Windows services that should be running, IIS sites and SQL Server, and Error/Critical entries from the System and Application event logs.</li>
          </ol>
          <pre className={`${pre} mt-2`}>{"Get-ScheduledTask -TaskName 'CloudGuard Agent'\n& 'C:\\Program Files\\CloudGuard\\cloudguard-agent.ps1' status\n# uninstall\n& ([scriptblock]::Create((irm https://YOUR-CLOUDGUARD/api/v1/agent/install.ps1))) -Uninstall"}</pre>
          <p className="mt-2">If CloudGuard uses a self-signed certificate, import it into <i>Trusted Root Certification Authorities</i> on the Windows host first.</p>
        </Card>
        <Card title="Kubernetes">
          <p>Pick the <b>Kubernetes</b> tab under <b>Servers → Add server</b> and run the <code>kubectl apply</code> command. It creates the <code>cloudguard</code> namespace, a service account with read-only access to nodes, pods and metrics, and one agent pod. The cluster shows as one server: nodes under Services, pods under Containers, with CPU and memory when metrics-server is installed.</p>
          <pre className={`${pre} mt-2`}>{"kubectl -n cloudguard logs deploy/cloudguard-agent\nkubectl delete namespace cloudguard   # uninstall"}</pre>
        </Card>
        <Card title="Applications (APM), browser and queries">
          <ul className="list-disc space-y-1 pl-5">
            <li><b>APM</b>: any language with an OpenTelemetry SDK (Python, Node.js, Java, .NET, Go, PHP, Ruby, and more). Create an ingest key under <b>APM → Connect an app</b>; send traces, metrics and logs over OTLP/HTTP to this address, or gRPC on port 4317.</li>
            <li><b>Deployments</b>: a new <code>service.version</code> is recorded automatically, or POST to <code>/v1/deployments</code> from CI.</li>
            <li><b>Browser</b>: add the one-line script from <b>Browser</b>. It needs HTTPS with a trusted certificate.</li>
            <li><b>Query</b>: CGQL, e.g. <code>SELECT percentile(duration, 95) FROM Transaction FACET service TIMESERIES</code>. Save results to <b>Dashboards</b>.</li>
            <li><b>SLOs and anomaly alerts</b>: set a target on <b>SLOs</b>, then add an <i>SLO burn</i> or <i>anomaly</i> rule under <b>Alerts → Rules</b>.</li>
          </ul>
        </Card>
        <Card title="Uninstall (Linux)">
          <pre className={pre}>{"curl -fsSL https://YOUR-CLOUDGUARD/api/v1/agent/install.sh | sudo bash -s -- --uninstall"}</pre>
          <p className="mt-2">Then revoke or delete the server in CloudGuard so its credential can never be used again.</p>
        </Card>
        <Card title="Docker and container logs">
          <p>The installer adds the agent user to the <code>docker</code> group so it can read container inventory and logs through the Docker API. Docker group membership is equivalent to root on that host; the agent only performs read requests. Install with <code>--no-docker</code> to skip Docker entirely, or <code>--no-logs</code> to collect inventory without logs.</p>
          <p className="mt-2">Supported logging drivers: <code>json-file</code> (Docker default), <code>local</code> and <code>journald</code>. Containers using other drivers (for example syslog or fluentd) are marked unsupported. To switch a container to the default driver, recreate it with <code>--log-driver json-file</code> or set it in <code>/etc/docker/daemon.json</code>.</p>
          <p className="mt-2">Logs are uploaded about every 10 seconds, stored as one compressed file per container per UTC day and kept for 7 UTC calendar days. If the network drops, the agent keeps up to 200 MB of logs on disk and resumes without duplicates.</p>
        </Card>
        <Card title="Roles">
          <ul className="list-disc space-y-1 pl-5">
            <li><b>Owner</b> — everything, including billing and transferring ownership.</li>
            <li><b>Admin</b> — servers, enrollment, alert rules, members and settings.</li>
            <li><b>Operator</b> — view everything, download logs, acknowledge and resolve alerts.</li>
            <li><b>Viewer</b> — read-only.</li>
          </ul>
        </Card>
        <Card title="Troubleshooting">
          <ul className="list-disc space-y-1 pl-5">
            <li><b>Server stays “waiting”</b>: check outbound HTTPS from the host and <code>journalctl -u cloudguard-agent</code>.</li>
            <li><b>“Agent credential rejected”</b>: the server was revoked or deleted. Uninstall, then enroll again with a new token.</li>
            <li><b>Docker shows as unavailable</b>: make sure Docker is running and restart the agent after the installer added it to the docker group.</li>
            <li><b>No logs for a container</b>: check its logging driver on the Containers page and that log collection is enabled for the server.</li>
          </ul>
        </Card>
      </div>
    </>
  );
}
