"use client";

import Link from "next/link";
import { Card, Empty, ErrorBox, LinkButton, Meter, PageHeader, Spinner, Stat, Status, Table } from "@/components/ui";
import { useSession } from "@/components/session";
import { ago, dt, pct } from "@/lib/format";
import { useApi } from "@/lib/hooks";

const ACTION_LABELS: Record<string, string> = {
  "server.enrolled": "Server enrolled", "server.revoked": "Server agent revoked", "server.deleted": "Server deleted", "alert.acknowledged": "Alert acknowledged",
  "alert.resolved": "Alert resolved", "logs.downloaded": "Logs downloaded", "member.invited": "Member invited", "member.joined": "Member joined",
  "member.role_changed": "Member role changed", "server.enrollment_token_created": "Install token created", "auth.logout": "Sign-out", "auth.login": "Sign-in", "organization.created": "Organization created", "logs.collection_changed": "Log collection changed",
};

function Tile({ href, title, value, sub, tone }: { href: string; title: string; value: string; sub: string; tone?: "red" | "amber" | "green" }) {
  const c = tone === "red" ? "text-red-600 dark:text-red-400" : tone === "amber" ? "text-amber-600" : tone === "green" ? "text-brand dark:text-brand-bright" : "";
  return (
    <Link href={href} className="block min-w-0 rounded-xl border border-zinc-200 bg-white p-4 hover:border-brand dark:border-zinc-800 dark:bg-zinc-900">
      <div className="text-xs font-medium text-zinc-500">{title}</div>
      <div className={`mt-1 truncate text-xl font-bold tabular-nums ${c}`}>{value}</div>
      <div className="mt-0.5 truncate text-xs text-zinc-500">{sub}</div>
    </Link>
  );
}

/** One row across every signal: applications, websites, SLOs and uptime checks. */
function Signals() {
  const apm = useApi<any>("/apm/services?minutes=60", 30000);
  const rum = useApi<any>("/rum/apps?minutes=1440", 60000);
  const slo = useApi<any>("/slos", 60000);
  const mon = useApi<any>("/monitors", 30000);
  const svcs: any[] = apm.data?.items || [];
  const worst = svcs.reduce((w: any, x: any) => (!w || x.error_rate > w.error_rate ? x : w), null);
  const apdexes = svcs.map((x) => x.apdex).filter((v) => v != null);
  const minApdex = apdexes.length ? Math.min(...apdexes) : null;
  const apps: any[] = rum.data?.items || [];
  const views = apps.reduce((a, x) => a + x.page_views, 0);
  const jsErr = apps.reduce((a, x) => a + x.errors, 0);
  const slos: any[] = slo.data?.items || [];
  const breached = slos.filter((x) => x.status === "breached").length, risk = slos.filter((x) => x.status === "at_risk").length;
  const mons: any[] = mon.data?.items || [];
  const down = mons.filter((m) => m.state === "down").length;
  return (
    <div className="mb-5 grid grid-cols-2 gap-3 lg:grid-cols-4">
      <Tile href="/apm" title="Applications (1h)" value={svcs.length ? `${svcs.length} service${svcs.length > 1 ? "s" : ""}` : "Not connected"}
        sub={worst ? `apdex ${minApdex != null ? minApdex.toFixed(2) : "—"} · worst errors ${worst.error_rate}% (${worst.service})` : "Connect an app with OpenTelemetry"}
        tone={worst && worst.error_rate >= 5 ? "red" : worst && worst.error_rate >= 1 ? "amber" : svcs.length ? "green" : undefined} />
      <Tile href="/browser" title="Browser (24h)" value={apps.length ? `${views.toLocaleString()} view${views === 1 ? "" : "s"}` : "Not connected"} sub={apps.length ? `${apps.length} site${apps.length > 1 ? "s" : ""} · ${jsErr} JS errors` : "Add the browser script"} tone={jsErr ? "amber" : undefined} />
      <Tile href="/slos" title="SLOs" value={slos.length ? (breached ? `${breached} breached` : risk ? `${risk} at risk` : "All healthy") : "None yet"} sub={slos.length ? `${slos.length} objective${slos.length > 1 ? "s" : ""}` : "Set a reliability target"}
        tone={breached ? "red" : risk ? "amber" : slos.length ? "green" : undefined} />
      <Tile href="/uptime" title="Uptime checks" value={mons.length ? (down ? `${down} down` : "All up") : "None yet"} sub={mons.length ? `${mons.length} monitor${mons.length > 1 ? "s" : ""}` : "Watch a URL or port"} tone={down ? "red" : mons.length ? "green" : undefined} />
    </div>
  );
}

export default function Dashboard() {
  const { can, tz } = useSession();
  const d = useApi<any>("/dashboard", 15000);
  const s = useApi<any>("/servers", 15000);
  if (d.loading) return <Spinner />;
  if (d.error) return <ErrorBox error={d.error} retry={d.reload} />;
  const x = d.data;
  const servers = s.data?.items || [];
  return (
    <>
      <PageHeader title="Overview" subtitle={d.updatedAt ? `Updated ${ago(new Date(d.updatedAt).toISOString())}` : undefined} actions={can("admin") && <LinkButton href="/servers/new">+ Add server</LinkButton>} />
      <Signals />
      {x.servers.total === 0 ? (
        <Empty title="Add your first server" action={can("admin") ? <LinkButton href="/servers/new">Add a server</LinkButton> : undefined}>
          Install the CloudGuard agent on a Linux or Windows server, or a Kubernetes cluster, with one command. Metrics, Docker containers and their logs appear here within a minute.
          {!can("admin") && <p className="mt-2">Ask an admin of your organization to add a server.</p>}
        </Empty>
      ) : (
        <>
          <div className="mb-5 grid grid-cols-2 gap-3 lg:grid-cols-4">
            <Stat label="Servers" value={x.servers.total} sub={`${x.servers.docker_enabled} with Docker`} />
            <Stat label="Online" value={x.servers.online} tone="green" sub={`${x.servers.offline} offline${x.servers.pending ? `, ${x.servers.pending} waiting` : ""}`} />
            <Stat label="Containers" value={x.containers.total} sub={`${x.containers.by_state.running || 0} running`} />
            <Stat label="Open alerts" value={x.alerts.open} tone={x.alerts.open ? "red" : undefined} sub={x.alerts.by_severity.critical ? `${x.alerts.by_severity.critical} critical` : "none critical"} />
          </div>
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
            <Card title="Server health">
              <Table head={["Server", "Status", "CPU", "Memory", "Disk", "Last seen"]}>
                {servers.map((v: any) => (
                  <tr key={v.id}>
                    <td><Link className="font-medium hover:underline" href={`/servers/${v.id}`}>{v.name}</Link></td>
                    <td><Status value={v.connection} /></td>
                    <td className="w-24"><Meter value={v.connection === "online" ? v.latest?.cpu_percent : null} /></td>
                    <td className="w-24"><Meter value={v.connection === "online" ? v.latest?.mem_percent : null} /></td>
                    <td className="tabular-nums">{pct(v.latest?.disk_percent_max)}</td>
                    <td className="whitespace-nowrap text-zinc-500">{ago(v.last_seen_at)}</td>
                  </tr>
                ))}
              </Table>
            </Card>
            <div className="grid content-start gap-4">
              <Card title="Recent activity">
                <ul className="divide-y divide-zinc-100 text-sm dark:divide-zinc-800">
                  {x.recent_activity.length === 0 && <li className="py-2 text-zinc-500">No activity yet.</li>}
                  {x.recent_activity.map((a: any, i: number) => (
                    <li key={i} className="py-2">{ACTION_LABELS[a.action] || a.action}<span className="block text-xs text-zinc-500">{dt(a.created_at, tz)}</span></li>
                  ))}
                </ul>
              </Card>
              {x.subscription && (
                <Card title="Subscription" actions={<Link className="text-sm text-brand hover:underline" href="/billing">Manage</Link>}>
                  <p className="text-sm">{x.subscription.plan} · <Status value={x.subscription.status} /></p>
                  <p className="mt-1 text-sm text-zinc-500">{x.subscription.servers} of {x.subscription.max_servers ?? "unlimited"} servers used{x.subscription.trial_ends_at && x.subscription.status === "trialing" ? ` · trial ends ${dt(x.subscription.trial_ends_at, tz, { timeStyle: undefined })}` : ""}</p>
                </Card>
              )}
            </div>
          </div>
        </>
      )}
    </>
  );
}
