"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";
import { LineChart } from "@/components/LineChart";
import { Button, Card, ErrorBox, PageHeader, Pill, Spinner, Stat, Table } from "@/components/ui";
import { useSession } from "@/components/session";
import { ago, dt } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import { decodeParam, ms, WINDOWS } from "@/lib/apm";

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

export default function ServiceDetail() {
  const p = useParams<{ service: string }>();
  const service = decodeParam(p.service);
  const { tz } = useSession();
  const [minutes, setMinutes] = useState(60);
  const s = useApi<any>(`/apm/services/${encodeURIComponent(service)}?minutes=${minutes}`, 30000);
  const [tab, setTab] = useState<"recent" | "slowest">("recent");
  if (s.loading) return <Spinner />;
  if (s.error) return <ErrorBox error={s.error} retry={s.reload} />;
  const d = s.data;
  const sum = d.summary;
  return (
    <>
      <PageHeader crumbs={[{ href: "/apm", label: "APM" }, { label: service }]} title={service}
        actions={<div className="flex gap-1" role="group" aria-label="Time window">{WINDOWS.map(([l, m]) => <Button key={l} variant={m === minutes ? "primary" : "ghost"} className="min-h-8 px-2" onClick={() => setMinutes(m)}>{l}</Button>)}</div>} />
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-5">
        <Stat label="Requests" value={sum.requests.toLocaleString()} sub={`${sum.throughput_rpm}/min`} />
        <Stat label="Error rate" value={`${sum.error_rate}%`} tone={sum.error_rate >= 5 ? "red" : sum.error_rate >= 1 ? "amber" : "green"} sub={`${sum.errors} failed`} />
        <Stat label="p50 latency" value={ms(sum.p50_ms)} />
        <Stat label="p95 latency" value={ms(sum.p95_ms)} />
        <Stat label="Average" value={ms(sum.avg_ms)} />
      </div>
      <div className="mt-4 grid grid-cols-1 gap-4 lg:grid-cols-2">
        <Card title="p95 latency (ms)"><LineChart unit="ms" tz={tz} height={180} bucketSeconds={d.bucket_seconds} points={d.series.map((x: any) => ({ ts: x.t, v: x.p95_ms }))} /></Card>
        <Card title="Requests per bucket"><LineChart unit="" tz={tz} height={180} bucketSeconds={d.bucket_seconds} points={d.series.map((x: any) => ({ ts: x.t, v: x.requests }))} /></Card>
      </div>
      <Card className="mt-4" title="Endpoints" actions={<span className="text-xs text-zinc-500">Sorted by total time spent</span>}>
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
      <div className="mt-4 grid grid-cols-1 gap-4 lg:grid-cols-2">
        <Card title="Database queries" actions={<span className="text-xs text-zinc-500">By total time</span>}>
          {d.db_queries.length === 0 ? <p className="text-sm text-zinc-500">No database spans in this window.</p> : (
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
      <Card className="mt-4" title="Traces" actions={<div className="flex gap-1"><Button variant={tab === "recent" ? "primary" : "ghost"} className="min-h-8 px-2" onClick={() => setTab("recent")}>Recent</Button><Button variant={tab === "slowest" ? "primary" : "ghost"} className="min-h-8 px-2" onClick={() => setTab("slowest")}>Slowest</Button></div>}>
        <Table head={["Request", "Duration", "Status", "When"]}>
          {(tab === "recent" ? d.recent_traces : d.slowest_traces).map((t: any, i: number) => <TraceRow key={i} t={t} tz={tz} />)}
        </Table>
      </Card>
    </>
  );
}
