"use client";

import Link from "next/link";
import { useState } from "react";
import { Activity, AlertTriangle, ArrowRight, Boxes, CheckCircle2, Cpu, Globe, MemoryStick, Network, Radar, Rocket, Server, Target, XCircle } from "lucide-react";
import { fmtValue, TimeChart } from "@/components/Chart";
import { GettingStarted } from "@/components/GettingStarted";
import { useTimeRange } from "@/components/prefs";
import { useSession } from "@/components/session";
import { heat, Spark } from "@/components/Spark";
import { Card, cx, Empty, ErrorBox, LinkButton, Spinner } from "@/components/ui";
import { ago, bytes, duration, pct } from "@/lib/format";
import { useApi } from "@/lib/hooks";

type Ov = any;

function Kpi({ icon: Icon, label, value, sub, spark, sparkMax, color, href, tone }: {
  icon: any; label: string; value: string; sub?: string; spark?: (number | null)[]; sparkMax?: number; color?: string; href?: string; tone?: "red" | "amber" | "green";
}) {
  const body = (
    <>
      <div className="flex items-center justify-between">
        <span className="flex items-center gap-1.5 text-xs font-medium text-zinc-500"><Icon size={14} aria-hidden />{label}</span>
        {href && <ArrowRight size={14} className="text-zinc-400 opacity-0 transition group-hover:opacity-100" aria-hidden />}
      </div>
      <div className="mt-2 flex items-end justify-between gap-2">
        <div className="min-w-0">
          <div className={cx("truncate text-[26px] font-semibold leading-none tabular-nums", tone === "red" && "text-red-600 dark:text-red-400", tone === "amber" && "text-amber-600 dark:text-amber-400", tone === "green" && "text-brand dark:text-brand-bright")}>{value}</div>
          {sub && <div className="mt-1.5 truncate text-xs text-zinc-500">{sub}</div>}
        </div>
        {spark && <span className="hidden shrink-0 sm:block"><Spark values={spark} color={color} max={sparkMax} width={80} height={30} /></span>}
      </div>
    </>
  );
  const cls = "group block min-w-0 rounded-xl border border-zinc-200/80 bg-white p-4 shadow-[0_1px_2px_rgba(16,24,40,0.04)] dark:border-zinc-800 dark:bg-zinc-900/70 dark:shadow-none";
  return href ? <Link href={href} className={cx(cls, "transition hover:border-zinc-300 dark:hover:border-zinc-700")}>{body}</Link> : <div className={cls}>{body}</div>;
}

function HealthBanner({ s }: { s: any }) {
  const bad = s.alerts_critical > 0 || s.offline > 0;
  const warn = !bad && (s.alerts_open > 0 || s.containers_problem > 0);
  const parts = [
    s.alerts_critical ? `${s.alerts_critical} critical alert${s.alerts_critical > 1 ? "s" : ""}` : null,
    s.alerts_open - s.alerts_critical > 0 ? `${s.alerts_open - s.alerts_critical} warning${s.alerts_open - s.alerts_critical > 1 ? "s" : ""}` : null,
    s.offline ? `${s.offline} host${s.offline > 1 ? "s" : ""} offline` : null,
    s.containers_problem ? `${s.containers_problem} container${s.containers_problem > 1 ? "s" : ""} need attention` : null,
  ].filter(Boolean);
  const Icon = bad ? XCircle : warn ? AlertTriangle : CheckCircle2;
  return (
    <div className={cx("flex flex-wrap items-center gap-3 rounded-xl border px-4 py-3",
      bad ? "border-red-200 bg-red-50 dark:border-red-900/60 dark:bg-red-950/40" : warn ? "border-amber-200 bg-amber-50 dark:border-amber-900/60 dark:bg-amber-950/30" : "border-emerald-200 bg-emerald-50 dark:border-emerald-900/50 dark:bg-emerald-950/30")}>
      <Icon size={20} className={bad ? "text-red-600 dark:text-red-400" : warn ? "text-amber-600 dark:text-amber-400" : "text-brand dark:text-brand-bright"} aria-hidden />
      <div className="min-w-0 flex-1">
        <div className="text-sm font-semibold">{bad ? "Action needed" : warn ? "Degraded" : "All systems operational"}</div>
        <div className="text-xs text-zinc-600 dark:text-zinc-400">{parts.length ? parts.join(" · ") : `${s.online} of ${s.hosts} hosts online · ${s.containers_by_state?.running || 0} containers running · no open alerts`}</div>
      </div>
      {(bad || warn) && <Link href={s.alerts_open ? "/alerts" : "/containers?state=problem"} className="text-sm font-medium text-brand hover:underline">Investigate →</Link>}
    </div>
  );
}

const METRICS = [{ k: "cpu", label: "CPU" }, { k: "mem", label: "Memory" }, { k: "disk", label: "Disk" }] as const;

function HostMap({ hosts }: { hosts: any[] }) {
  const [m, setM] = useState<"cpu" | "mem" | "disk">("cpu");
  return (
    <Card title="Host map" actions={
      <div className="flex gap-0.5 rounded-lg bg-zinc-100 p-0.5 text-xs dark:bg-zinc-800">
        {METRICS.map((x) => <button key={x.k} onClick={() => setM(x.k)} aria-pressed={m === x.k} className={cx("rounded-md px-2 py-1 font-medium", m === x.k ? "bg-white shadow-sm dark:bg-zinc-700" : "text-zinc-500")}>{x.label}</button>)}
      </div>}>
      <div className="flex flex-wrap gap-1.5">
        {hosts.map((h) => {
          const v = h.state === "online" ? h[m] : null;
          return (
            <Link key={h.id} href={`/servers/${h.id}`} title={`${h.name} · ${h.state} · ${METRICS.find((x) => x.k === m)!.label} ${pct(v)}`}
              className="group relative flex h-14 w-[86px] flex-col justify-between overflow-hidden rounded-lg p-1.5 text-white ring-offset-2 transition hover:ring-2 hover:ring-brand dark:ring-offset-zinc-900"
              style={{ background: h.state === "online" ? heat(v) : h.state === "offline" ? "#7f1d1d" : "#3f4756" }}>
              <span className="truncate text-[11px] font-medium leading-tight opacity-95">{h.name}</span>
              <span className="text-sm font-semibold tabular-nums">{h.state === "online" ? pct(v) : h.state}</span>
            </Link>
          );
        })}
      </div>
      <div className="mt-3 flex flex-wrap gap-3 text-[11px] text-zinc-500">
        {[["<50%", "#22c27a"], ["50–75%", "#eab308"], ["75–90%", "#f97316"], ["≥90%", "#ef4444"], ["offline", "#7f1d1d"]].map(([l, c]) => (
          <span key={l} className="flex items-center gap-1"><span className="h-2 w-2 rounded-sm" style={{ background: c }} />{l}</span>
        ))}
      </div>
    </Card>
  );
}

function UsageBar({ v }: { v: number | null }) {
  return (
    <div className="flex items-center gap-2">
      <div className="h-1.5 w-16 overflow-hidden rounded-full bg-zinc-100 dark:bg-zinc-800">{v != null && <div className="h-full rounded-full" style={{ width: `${Math.min(100, v)}%`, background: heat(v) }} />}</div>
      <span className="w-10 text-right text-xs tabular-nums">{pct(v)}</span>
    </div>
  );
}

function HostTable({ hosts }: { hosts: any[] }) {
  return (
    <Card title="Hosts" actions={<Link href="/servers" className="text-xs font-medium text-brand hover:underline">All hosts →</Link>}>
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead><tr className="text-left text-[11px] font-semibold uppercase tracking-wide text-zinc-500">
            <th className="pb-2 pr-2">Host</th><th className="pb-2 pr-2">CPU trend</th><th className="pb-2 pr-2">CPU</th><th className="pb-2 pr-2">Memory</th><th className="pb-2 pr-2">Disk</th><th className="pb-2 pr-2">Load</th><th className="pb-2 pr-2">Containers</th><th className="pb-2">Up</th>
          </tr></thead>
          <tbody className="divide-y divide-zinc-100 dark:divide-zinc-800">
            {hosts.map((h) => {
              const on = h.state === "online";
              return (
                <tr key={h.id}>
                  <td className="py-2 pr-2">
                    <Link href={`/servers/${h.id}`} className="flex items-center gap-2 whitespace-nowrap font-medium hover:underline">
                      <span className={cx("h-2 w-2 shrink-0 rounded-full", on ? "bg-brand" : h.state === "offline" ? "bg-red-500" : "bg-zinc-400")} />{h.name}
                    </Link>
                    <div className="whitespace-nowrap pl-4 text-xs text-zinc-500">{h.os || h.platform || "—"}</div>
                  </td>
                  <td className="py-2 pr-2"><Spark values={(h.spark || []).map((p: any) => p.cpu)} color="#4f8cff" max={100} width={90} height={24} /></td>
                  <td className="py-2 pr-2"><UsageBar v={on ? h.cpu : null} /></td>
                  <td className="py-2 pr-2"><UsageBar v={on ? h.mem : null} /></td>
                  <td className="py-2 pr-2"><UsageBar v={h.disk} /></td>
                  <td className="py-2 pr-2 tabular-nums">{on && h.load1 != null ? h.load1.toFixed(2) : "—"}</td>
                  <td className="py-2 pr-2 tabular-nums">{h.containers_total ? <Link href={`/containers?server_id=${h.id}`} className="hover:underline">{h.containers_running}<span className="text-zinc-500">/{h.containers_total}</span></Link> : <span className="text-zinc-500">—</span>}</td>
                  <td className="whitespace-nowrap py-2 text-xs text-zinc-500">{on ? duration(h.uptime_seconds) : ago(h.last_seen_at)}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </Card>
  );
}

function TopContainers({ title, items, kind }: { title: string; items: any[]; kind: "cpu" | "mem" }) {
  const maxV = Math.max(1e-9, ...items.map((i) => (kind === "cpu" ? i.cpu_percent : i.mem_used) || 0));
  return (
    <Card title={<span className="flex items-center gap-1.5">{kind === "cpu" ? <Cpu size={14} aria-hidden /> : <MemoryStick size={14} aria-hidden />}{title}</span>}
      actions={<Link href="/containers" className="text-xs font-medium text-brand hover:underline">All →</Link>}>
      {items.length === 0 ? <p className="py-6 text-center text-sm text-zinc-500">No container stats yet. Docker hosts report every 30 seconds.</p> : (
        <ul className="grid gap-1">
          {items.map((c) => {
            const v = kind === "cpu" ? c.cpu_percent : c.mem_used;
            return (
              <li key={c.id}>
                <Link href={`/containers/${c.id}`} className="relative block overflow-hidden rounded-md px-2 py-1.5 hover:bg-zinc-50 dark:hover:bg-zinc-800/60">
                  <span aria-hidden className="absolute inset-y-1 left-0 rounded-r" style={{ width: `${((v || 0) / maxV) * 100}%`, background: kind === "cpu" ? "rgba(79,140,255,0.14)" : "rgba(192,132,252,0.14)" }} />
                  <span className="relative flex items-center justify-between gap-2 text-sm">
                    <span className="min-w-0 truncate"><span className="font-medium">{c.name}</span><span className="ml-1.5 text-xs text-zinc-500">{c.server}</span></span>
                    <span className="shrink-0 tabular-nums font-medium">{kind === "cpu" ? fmtValue(c.cpu_percent, "%") : <>{bytes(c.mem_used)}{c.mem_percent != null && <span className="ml-1 text-xs font-normal text-zinc-500">{pct(c.mem_percent)}</span>}</>}</span>
                  </span>
                </Link>
              </li>
            );
          })}
        </ul>
      )}
    </Card>
  );
}

const SEV: Record<string, string> = { critical: "bg-red-500", warning: "bg-amber-500", info: "bg-sky-500", ok: "bg-brand" };

function Events({ events }: { events: any[] }) {
  const Icon: Record<string, any> = { container: Boxes, alert: AlertTriangle, resolved: CheckCircle2, deploy: Rocket };
  return (
    <Card title="Events (24h)">
      {events.length === 0 ? <p className="py-6 text-center text-sm text-zinc-500">Quiet. No container restarts, alerts or deployments in the last 24 hours.</p> : (
        <ol className="thin-scroll relative grid max-h-[420px] gap-0.5 overflow-y-auto before:absolute before:bottom-2 before:left-[11px] before:top-2 before:w-px before:bg-zinc-200 dark:before:bg-zinc-800">
          {events.map((e, i) => {
            const I = Icon[e.kind] || Activity;
            return (
              <li key={i}>
                <Link href={e.href} className="relative flex gap-3 rounded-md py-1.5 pr-2 hover:bg-zinc-50 dark:hover:bg-zinc-800/50">
                  <span className="relative z-10 flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-white ring-1 ring-zinc-200 dark:bg-zinc-900 dark:ring-zinc-700">
                    <I size={12} className={e.severity === "critical" ? "text-red-500" : e.severity === "warning" ? "text-amber-500" : e.severity === "ok" ? "text-brand" : "text-sky-500"} aria-hidden />
                  </span>
                  <span className="min-w-0 flex-1 text-sm">
                    <span className="block truncate">{e.text}</span>
                    <span className="text-xs text-zinc-500">{ago(e.ts)}{e.server ? ` · ${e.server}` : ""}</span>
                  </span>
                </Link>
              </li>
            );
          })}
        </ol>
      )}
    </Card>
  );
}

function Alerts({ alerts }: { alerts: any[] }) {
  return (
    <Card title="Open alerts" actions={<Link href="/alerts" className="text-xs font-medium text-brand hover:underline">All alerts →</Link>}>
      {alerts.length === 0 ? (
        <div className="flex flex-col items-center gap-1 py-6 text-sm text-zinc-500"><CheckCircle2 size={22} className="text-brand" aria-hidden />No open alerts</div>
      ) : (
        <ul className="divide-y divide-zinc-100 dark:divide-zinc-800">
          {alerts.map((a) => (
            <li key={a.id}>
              <Link href={`/alerts/${a.id}`} className="flex items-center gap-3 py-2 hover:opacity-80">
                <span className={cx("h-8 w-1 shrink-0 rounded-full", SEV[a.severity] || "bg-zinc-400")} />
                <span className="min-w-0 flex-1"><span className="block truncate text-sm font-medium">{a.title}</span><span className="text-xs text-zinc-500">{a.severity} · {a.state}{a.server ? ` · ${a.server}` : ""}</span></span>
                <span className="shrink-0 text-xs text-zinc-500">{ago(a.triggered_at)}</span>
              </Link>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

function ProblemContainers({ items }: { items: any[] }) {
  if (!items.length) return null;
  return (
    <Card title={<span className="flex items-center gap-1.5 text-red-600 dark:text-red-400"><AlertTriangle size={14} aria-hidden />Containers needing attention</span>}
      actions={<Link href="/containers?state=problem" className="text-xs font-medium text-brand hover:underline">View all →</Link>}>
      <ul className="grid gap-2 sm:grid-cols-2 xl:grid-cols-3">
        {items.map((c) => (
          <li key={c.id}>
            <Link href={`/containers/${c.id}`} className="block rounded-lg border border-red-200 bg-red-50/60 px-3 py-2 hover:border-red-300 dark:border-red-900/50 dark:bg-red-950/30">
              <div className="truncate text-sm font-medium">{c.name}</div>
              <div className="truncate text-xs text-zinc-600 dark:text-zinc-400">{c.server} · {c.state}{c.exit_code != null ? ` (exit ${c.exit_code}${c.exit_code === 137 ? ", killed / OOM" : ""})` : ""}{c.restart_count ? ` · ${c.restart_count} restarts` : ""}</div>
            </Link>
          </li>
        ))}
      </ul>
    </Card>
  );
}

/** Applications, websites, SLOs and uptime: connected ones show health, the rest a quiet set-up link. */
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
  const tiles = [
    { on: svcs.length > 0, href: "/apm", setup: "/apm/setup", icon: Activity, label: "APM", cta: "Connect an application",
      value: `${svcs.length} service${svcs.length === 1 ? "" : "s"}`, sub: worst ? `apdex ${minApdex != null ? minApdex.toFixed(2) : "—"} · max errors ${worst.error_rate}%` : "",
      tone: worst && worst.error_rate >= 5 ? "red" : worst && worst.error_rate >= 1 ? "amber" : "green" },
    { on: apps.length > 0, href: "/browser", setup: "/browser", icon: Globe, label: "Browser (24h)", cta: "Add the browser script",
      value: `${views.toLocaleString()} views`, sub: `${apps.length} site${apps.length === 1 ? "" : "s"} · ${jsErr} JS errors`, tone: jsErr ? "amber" : "green" },
    { on: slos.length > 0, href: "/slos", setup: "/slos", icon: Target, label: "SLOs", cta: "Set a reliability target",
      value: breached ? `${breached} breached` : risk ? `${risk} at risk` : "All met", sub: `${slos.length} objective${slos.length === 1 ? "" : "s"}`, tone: breached ? "red" : risk ? "amber" : "green" },
    { on: mons.length > 0, href: "/uptime", setup: "/uptime", icon: Radar, label: "Uptime", cta: "Watch a URL or port",
      value: down ? `${down} down` : "All up", sub: `${mons.length} check${mons.length === 1 ? "" : "s"}`, tone: down ? "red" : "green" },
  ] as const;
  return (
    <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
      {tiles.map((t) => t.on ? (
        <Kpi key={t.label} icon={t.icon} label={t.label} value={t.value} sub={t.sub} href={t.href} tone={t.tone as any} />
      ) : (
        <Link key={t.label} href={t.setup} className="group flex min-w-0 items-center gap-3 rounded-xl border border-dashed border-zinc-300 px-4 py-3 text-sm text-zinc-500 transition hover:border-brand hover:text-ink dark:border-zinc-700 dark:hover:text-zinc-100">
          <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-zinc-100 dark:bg-zinc-800"><t.icon size={16} aria-hidden /></span>
          <span className="min-w-0"><span className="block text-xs font-medium">{t.label}</span><span className="block truncate font-medium text-zinc-700 group-hover:text-brand dark:text-zinc-300">{t.cta} →</span></span>
        </Link>
      ))}
    </div>
  );
}

export default function Overview() {
  const { can, tz } = useSession();
  const { minutes } = useTimeRange();
  const d = useApi<Ov>(`/overview?minutes=${minutes}`, 30000);
  if (d.loading && !d.data) return <Spinner />;
  if (d.error && !d.data) return <ErrorBox error={d.error} retry={d.reload} />;
  const x = d.data;
  const s = x.summary;
  const fleet: any[] = x.fleet || [];
  const last = (k: string) => { for (let i = fleet.length - 1; i >= 0; i--) if (fleet[i][k] != null) return fleet[i][k]; return null; };
  const rx = last("rx"), tx = last("tx");
  return (
    <>
      <div className="mb-5 flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-[22px] font-semibold tracking-tight">Overview</h1>
          <p className="mt-0.5 text-sm text-zinc-500">Infrastructure, containers and applications at a glance{d.updatedAt ? ` · updated ${ago(new Date(d.updatedAt).toISOString())}` : ""}</p>
        </div>
        {can("admin") && <LinkButton href="/servers/new">+ Add host</LinkButton>}
      </div>
      <GettingStarted />
      {s.hosts === 0 ? (
        <>
          <Empty title="Add your first host" action={can("admin") ? <LinkButton href="/servers/new">Add a host</LinkButton> : undefined}>
            Install the CloudGuard agent on a Linux or Windows server, or a Kubernetes cluster, with one command. Metrics, Docker containers and their logs appear here within a minute.
            {!can("admin") && <p className="mt-2">Ask an admin to add a host.</p>}
          </Empty>
          <div className="mt-5"><Signals /></div>
        </>
      ) : (
        <div className="grid gap-4">
          <HealthBanner s={s} />
          <div className="-mt-1 grid grid-cols-1 gap-3 min-[420px]:grid-cols-2 lg:grid-cols-3 2xl:grid-cols-6">
            <Kpi icon={Server} label="Hosts online" value={`${s.online}/${s.hosts}`} sub={s.offline ? `${s.offline} offline` : s.pending ? `${s.pending} waiting for agent` : "all reporting"} href="/servers" tone={s.offline ? "red" : "green"} />
            <Kpi icon={Cpu} label="Fleet CPU" value={pct(last("cpu"))} sub="average across hosts" spark={fleet.map((f) => f.cpu)} sparkMax={100} color="#4f8cff" />
            <Kpi icon={MemoryStick} label="Fleet memory" value={pct(last("mem"))} sub="average across hosts" spark={fleet.map((f) => f.mem)} sparkMax={100} color="#c084fc" />
            <Kpi icon={Boxes} label="Containers" value={`${s.containers_by_state?.running || 0}/${s.containers}`} href="/containers"
              sub={s.containers_problem ? `${s.containers_problem} need attention` : `${fmtValue(s.container_cpu, "%")} CPU · ${bytes(s.container_mem)}`} tone={s.containers_problem ? "amber" : undefined} />
            <Kpi icon={Network} label="Network in / out" value={rx == null ? "—" : `${fmtValue(rx, "B/s", true)}`} sub={tx == null ? "" : `out ${fmtValue(tx, "B/s")}`} spark={fleet.map((f) => f.rx)} color="#2dd4bf" />
            <Kpi icon={AlertTriangle} label="Open alerts" value={String(s.alerts_open)} sub={s.alerts_critical ? `${s.alerts_critical} critical` : "none critical"} href="/alerts" tone={s.alerts_critical ? "red" : s.alerts_open ? "amber" : "green"} />
          </div>
          <div className="grid gap-4 xl:grid-cols-2">
            <Card title="Fleet CPU & memory">
              <TimeChart unit="%" max={100} tz={tz} height={200} bucketSeconds={x.bucket_seconds}
                series={[{ name: "CPU", color: "#4f8cff", points: fleet.map((f) => ({ t: f.t, v: f.cpu })) }, { name: "Memory", color: "#c084fc", points: fleet.map((f) => ({ t: f.t, v: f.mem })) }]} />
            </Card>
            <Card title="Fleet network">
              <TimeChart unit="B/s" tz={tz} height={200} bucketSeconds={x.bucket_seconds}
                series={[{ name: "In", color: "#2dd4bf", points: fleet.map((f) => ({ t: f.t, v: f.rx })) }, { name: "Out", color: "#f5b25b", points: fleet.map((f) => ({ t: f.t, v: f.tx })) }]} />
            </Card>
          </div>
          <ProblemContainers items={x.problem_containers} />
          <HostTable hosts={x.hosts} />
          <div>
            <h2 className="mb-2 flex items-center gap-2 text-sm font-semibold"><Boxes size={16} className="text-zinc-500" aria-hidden />Docker containers</h2>
            <div className="grid gap-4 lg:grid-cols-2">
              <TopContainers title="Top by CPU" items={x.top_cpu} kind="cpu" />
              <TopContainers title="Top by memory" items={x.top_mem} kind="mem" />
            </div>
          </div>
          <div className="grid gap-4 lg:grid-cols-2 xl:grid-cols-3">
            <HostMap hosts={x.hosts} />
            <Alerts alerts={x.alerts} />
            <Events events={x.events} />
          </div>
          <div>
            <h2 className="mb-2 flex items-center gap-2 text-sm font-semibold"><Activity size={16} className="text-zinc-500" aria-hidden />Applications & experience</h2>
            <Signals />
          </div>
        </div>
      )}
    </>
  );
}
