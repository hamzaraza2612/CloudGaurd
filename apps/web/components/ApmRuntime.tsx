"use client";

import { useState } from "react";
import { TimeChart, type Unit } from "@/components/Chart";
import { Card, Select } from "@/components/ui";
import { useApi } from "@/lib/hooks";

/** OTLP units to chart units (anything unknown is shown as a plain number). */
function chartUnit(u: string | null | undefined): Unit {
  if (u === "By") return "B";
  if (u === "s") return "s";
  if (u === "ms") return "ms";
  if (u === "By/s") return "B/s";
  return "";
}

function MetricExplorer({ service, minutes, tz, metrics }: { service: string; minutes: number; tz: string; metrics: any[] }) {
  const [name, setName] = useState<string>("");
  const m = metrics.find((x) => x.name === name);
  const q = useApi<any>(name ? `/apm/services/${encodeURIComponent(service)}/metric?name=${encodeURIComponent(name)}&minutes=${minutes}` : null, 60000);
  return (
    <Card className="mt-4" title="All metrics" actions={<span className="text-xs text-zinc-500">{metrics.length} received from this service</span>}>
      <label htmlFor="metric-pick" className="sr-only">Metric</label>
      <Select id="metric-pick" value={name} onChange={(e) => setName(e.target.value)} className="!w-auto max-w-full">
        <option value="">Choose a metric to chart…</option>
        {metrics.map((x) => <option key={x.name} value={x.name}>{x.name}{x.unit ? ` (${x.unit})` : ""}</option>)}
      </Select>
      {name && (
        <div className="mt-3">
          <TimeChart tz={tz} unit={chartUnit(m?.unit)} bucketSeconds={q.data?.bucket_seconds || 60} series={q.data?.series || []} />
          {m?.kind === "counter" || m?.kind === "delta" ? <p className="mt-1 text-xs text-zinc-500">A counter: shown as a rate per second.</p> : null}
        </div>
      )}
    </Card>
  );
}

export function ApmRuntime({ service, minutes, tz, language }: { service: string; minutes: number; tz: string; language?: string | null }) {
  const r = useApi<any>(`/apm/services/${encodeURIComponent(service)}/runtime?minutes=${minutes}`, 60000);
  if (!r.data) return null;
  const { charts, metrics, bucket_seconds: b } = r.data;
  if (!charts.length && !metrics.length) {
    return (
      <Card className="mt-4" title="Runtime">
        <p className="text-sm text-zinc-500">
          No metrics from this service yet. CPU, memory, garbage collection, threads and exceptions appear here once the app sends OTLP metrics
          to the same endpoint as its traces{language === "dotnet" ? <> (.NET auto-instrumentation does this by default; check that <code>OTEL_METRICS_EXPORTER</code> is not set to <code>none</code>)</> : <> (set <code>OTEL_METRICS_EXPORTER=otlp</code>)</>}.
        </p>
      </Card>
    );
  }
  return (
    <>
      {charts.length > 0 && (
        <>
          <h2 className="mb-2 mt-6 text-sm font-semibold text-zinc-600 dark:text-zinc-300">Runtime</h2>
          <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
            {charts.map((c: any) => (
              <Card key={c.key} title={c.title}>
                <TimeChart unit={c.unit as Unit} tz={tz} bucketSeconds={b} stacked={c.key === "heap"} series={c.series} />
              </Card>
            ))}
          </div>
        </>
      )}
      {metrics.length > 0 && <MetricExplorer service={service} minutes={minutes} tz={tz} metrics={metrics} />}
    </>
  );
}
