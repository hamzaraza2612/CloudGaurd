"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";
import { ApmRuntime } from "@/components/ApmRuntime";
import { BarList, TimeChart } from "@/components/Chart";
import { LiveBadge, useTimeRange } from "@/components/prefs";
import { Button, Card, ErrorBox, Input, PageHeader, Pill, Spinner, Stat, Table } from "@/components/ui";
import { useSession } from "@/components/session";
import { api } from "@/lib/api";
import { ago, dt } from "@/lib/format";
import { useApi, useLiveStream } from "@/lib/hooks";
import { decodeParam, ms } from "@/lib/apm";

const LAYERS: [string, string, string][] = [["app", "Application code", "#4f8cff"], ["db", "Database", "#c084fc"], ["cache", "Cache", "#2dd4bf"], ["external", "External calls", "#f5b25b"], ["messaging", "Messaging", "#f472b6"]];

function TraceRow({ t, tz }: { t: any; tz: string }) {
  return (
    <tr>
      <td><Link className="font-mono text-xs text-brand hover:underline" href={`/traces/${t.trace_id}`}>{t.http_method ? `${t.http_method} ${t.http_route || t.name}` : t.name}</Link></td>
      <td className="tabular-nums">{ms(t.duration_ms)}</td>
      <td>{t.error ? <Pill tone="red">{t.http_status || "error"}</Pill> : <Pill tone="green">{t.http_status || "ok"}</Pill>}</td>
      <td className="whitespace-nowrap text-zinc-500" title={dt(t.start, tz)}>{ago(t.start)}</td>
    </tr>
  );
}

function apdexTone(v: number | null | undefined) {
  if (v == null) return undefined;
  return v >= 0.94 ? "green" : v >= 0.7 ? "amber" : "red";
}

function ApdexSetting({ service, t, onSaved }: { service: string; t: number; onSaved: () => void }) {
  const [v, setV] = useState(String(t));
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  return (
    <form className="flex flex-wrap items-center gap-2 text-sm" onSubmit={async (e) => {
      e.preventDefault();
      setBusy(true); setErr("");
      try { await api(`/apm/services/${encodeURIComponent(service)}/settings`, { method: "PATCH", body: { apdex_t_ms: Number(v) } }); onSaved(); }
      catch (x: any) { setErr(x?.message || "Could not save"); } finally { setBusy(false); }
    }}>
      <label htmlFor="apdex-t" className="text-zinc-500">Apdex target T (ms)</label>
      <Input id="apdex-t" type="number" min={1} max={60000} value={v} onChange={(e) => setV(e.target.value)} className="!w-28" />
      <Button variant="secondary" className="min-h-9" disabled={busy}>Save</Button>
      {err && <span className="text-red-600">{err}</span>}
    </form>
  );
}

export default function ServiceDetail() {
  const p = useParams<{ service: string }>();
  const service = decodeParam(p.service);
  const { tz, can } = useSession();
  const { minutes, poll, live } = useTimeRange();
  const s = useApi<any>(`/apm/services/${encodeURIComponent(service)}?minutes=${minutes}`, poll);
  const stream = useLiveStream(live, s.reload, service);
  const [tab, setTab] = useState<"recent" | "slowest">("recent");
  if (s.loading && !s.data) return <Spinner />;
  if (s.error) return <ErrorBox error={s.error} retry={s.reload} />;
  const d = s.data;
  const sum = d.summary;
  const b = d.bucket_seconds;
  const markers = (d.deployments || []).map((x: any) => ({ t: x.ts, label: `Deployed ${x.version || ""} ${x.description || ""}`.trim() }));
  const ser = (k: string, name: string, color?: string) => ({ name, color, points: d.series.map((x: any) => ({ t: x.t, v: x[k] })) });
  const rpm = d.series.map((x: any) => ({ t: x.t, v: x.requests != null ? x.requests / (b / 60) : null }));
  const errPct = d.series.map((x: any) => ({ t: x.t, v: x.requests ? (100 * x.errors) / x.requests : null }));
  return (
    <>
      <PageHeader crumbs={[{ href: "/apm", label: "APM" }, { label: service }]} title={service}
        subtitle={<span className="flex flex-wrap gap-2">{d.language && <Pill>{d.language}</Pill>}{d.version && <Pill>v{d.version}</Pill>}{d.environment && <Pill>{d.environment}</Pill>}</span>}
        actions={<div className="flex items-center gap-4 text-sm">{live && <LiveBadge {...stream} />}<Link className="text-brand hover:underline" href={`/traces?service=${encodeURIComponent(service)}`}>All traces</Link><Link className="text-brand hover:underline" href="/apm/map">Service map</Link></div>} />
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-6">
        <Stat label="Apdex" value={sum.apdex != null ? sum.apdex.toFixed(2) : "—"} tone={apdexTone(sum.apdex) as any} sub={`T = ${d.settings.apdex_t_ms} ms`} />
        <Stat label="Throughput" value={`${sum.throughput_rpm} rpm`} sub={`${sum.requests.toLocaleString()} requests`} />
        <Stat label="Error rate" value={`${sum.error_rate}%`} tone={sum.error_rate >= 5 ? "red" : sum.error_rate >= 1 ? "amber" : "green"} sub={`${sum.errors} failed`} />
        <Stat label="p50" value={ms(sum.p50_ms)} />
        <Stat label="p95" value={ms(sum.p95_ms)} />
        <Stat label="Average" value={ms(sum.avg_ms)} />
      </div>
      <div className="mt-4 grid grid-cols-1 gap-4 xl:grid-cols-2">
        <Card title="Time per request by layer (ms)">
          <TimeChart stacked unit="ms" tz={tz} bucketSeconds={b} markers={markers}
            series={LAYERS.filter(([k]) => k === "app" || d.breakdown.some((x: any) => x[k] > 0)).map(([k, n, c]) => ({ name: n, color: c, points: d.breakdown.map((x: any) => ({ t: x.t, v: x[k] })) }))} />
        </Card>
        <Card title="Response time (ms)"><TimeChart unit="ms" tz={tz} bucketSeconds={b} markers={markers} series={[ser("p50_ms", "p50", "#22c27a"), ser("p95_ms", "p95", "#4f8cff")]} /></Card>
        <Card title="Throughput (requests per minute)"><TimeChart unit="rpm" tz={tz} bucketSeconds={b} markers={markers} series={[{ name: "rpm", color: "#4f8cff", points: rpm }]} /></Card>
        <Card title="Error rate %"><TimeChart unit="%" tz={tz} bucketSeconds={b} markers={markers} series={[{ name: "errors", color: "#ff7a80", points: errPct }]} /></Card>
        <Card title="Apdex">
          <TimeChart max={1} tz={tz} bucketSeconds={b} markers={markers} series={[ser("apdex", "apdex", "#22c27a")]} />
          {can("admin") && <div className="mt-3"><ApdexSetting service={service} t={d.settings.apdex_t_ms} onSaved={s.reload} /></div>}
        </Card>
        <Card title="Deployments">
          {d.deployments.length === 0 ? <p className="text-sm text-zinc-500">No deployments in this range. A new <code>service.version</code> is recorded automatically, or send one from CI (see Connect an app).</p> : (
            <ul className="grid gap-2 text-sm">
              {[...d.deployments].reverse().map((x: any) => (
                <li key={x.id} className="flex flex-wrap items-baseline gap-2"><span className="h-2 w-2 rounded-full bg-[#c084fc]" aria-hidden />
                  <span className="font-medium">{x.version || "deploy"}</span>{x.description && <span>{x.description}</span>}
                  {x.revision && <code className="text-xs text-zinc-500">{x.revision.slice(0, 12)}</code>}<span className="text-zinc-500" title={dt(x.ts, tz)}>{ago(x.ts)}</span></li>
              ))}
            </ul>
          )}
        </Card>
      </div>
      <Card className="mt-4" title="Transactions" actions={<span className="text-xs text-zinc-500">Sorted by total time spent</span>}>
        <Table head={["Endpoint", "Requests", "Error rate", "p50", "p95"]}>
          {d.endpoints.map((e: any) => (
            <tr key={e.endpoint}>
              <td className="font-mono text-xs">{e.endpoint}</td><td className="tabular-nums">{e.requests}</td>
              <td><Pill tone={e.error_rate >= 5 ? "red" : e.error_rate >= 1 ? "amber" : "green"}>{e.error_rate}%</Pill></td>
              <td className="tabular-nums">{ms(e.p50_ms)}</td><td className="tabular-nums">{ms(e.p95_ms)}</td>
            </tr>
          ))}
        </Table>
      </Card>
      <div className="mt-4 grid grid-cols-1 gap-4 xl:grid-cols-2">
        <Card title="Databases and external services">
          {d.externals.length === 0 ? <p className="text-sm text-zinc-500">No outgoing calls recorded in this range.</p> : (
            <Table head={["Peer", "Type", "Calls/min", "Avg", "p95", "Errors"]}>
              {d.externals.map((x: any) => (
                <tr key={`${x.category}${x.peer}`}><td className="max-w-[16rem] truncate font-mono text-xs" title={x.peer}>{x.peer}</td><td>{x.category}</td>
                  <td className="tabular-nums">{x.throughput_rpm}</td><td className="tabular-nums">{ms(x.avg_ms)}</td><td className="tabular-nums">{ms(x.p95_ms)}</td>
                  <td className={x.errors ? "text-red-600" : ""}>{x.errors}</td></tr>
              ))}
            </Table>
          )}
        </Card>
        <Card title="Instances">
          {d.instances.length === 0 ? <p className="text-sm text-zinc-500">No host.name attribute on spans.</p> : (
            <BarList items={d.instances.map((x: any) => ({ label: x.host, sub: x.version ? `v${x.version} · ${ago(x.last_seen)}` : ago(x.last_seen), value: x.requests }))} />
          )}
        </Card>
        <Card title="Database queries" actions={<span className="text-xs text-zinc-500">By total time</span>}>
          {d.db_queries.length === 0 ? <p className="text-sm text-zinc-500">No database spans in this range.</p> : (
            <Table head={["Query", "Calls", "Avg", "p95"]}>
              {d.db_queries.map((q: any, i: number) => (
                <tr key={i}><td className="max-w-[340px]"><span className="text-xs text-zinc-500">{q.system}</span><pre className="whitespace-pre-wrap break-all font-mono text-xs">{q.statement}</pre></td>
                  <td className="tabular-nums">{q.calls}</td><td className="tabular-nums">{ms(q.avg_ms)}</td><td className="tabular-nums">{ms(q.p95_ms)}</td></tr>
              ))}
            </Table>
          )}
        </Card>
        <Card title="Open errors" actions={<Link className="text-sm text-brand hover:underline" href={`/errors?service=${encodeURIComponent(service)}`}>All errors</Link>}>
          {d.errors.length === 0 ? <p className="text-sm text-zinc-500">No open errors.</p> : (
            <ul className="grid gap-2">
              {d.errors.map((e: any) => (
                <li key={e.id}><Link href={`/errors/${e.id}`} className="block rounded-lg border border-zinc-200 p-2 hover:bg-zinc-50 dark:border-zinc-800 dark:hover:bg-zinc-800">
                  <span className="font-mono text-sm font-semibold text-red-600">{e.exc_type}</span> <span className="text-xs text-zinc-500">×{e.count} · {ago(e.last_seen_at)}</span>
                  <span className="block truncate text-sm">{e.message}</span></Link></li>
              ))}
            </ul>
          )}
        </Card>
      </div>
      <ApmRuntime service={service} minutes={minutes} tz={tz} language={d.language} />
      <Card className="mt-4" title="Traces" actions={<div className="flex gap-1"><Button variant={tab === "recent" ? "primary" : "ghost"} className="min-h-8 px-2" onClick={() => setTab("recent")}>Recent</Button><Button variant={tab === "slowest" ? "primary" : "ghost"} className="min-h-8 px-2" onClick={() => setTab("slowest")}>Slowest</Button></div>}>
        <Table head={["Request", "Duration", "Status", "When"]}>
          {(tab === "recent" ? d.recent_traces : d.slowest_traces).map((t: any, i: number) => <TraceRow key={i} t={t} tz={tz} />)}
        </Table>
      </Card>
    </>
  );
}
