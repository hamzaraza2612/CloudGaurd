"use client";

import { useParams } from "next/navigation";
import { Fragment, useState } from "react";
import { Card, ErrorBox, PageHeader, Pill, Spinner, cx } from "@/components/ui";
import { LogLines } from "@/components/LogLines";
import { useSession } from "@/components/session";
import { dt } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import { ms } from "@/lib/apm";

const COLORS = ["bg-emerald-500", "bg-sky-500", "bg-violet-500", "bg-amber-500", "bg-pink-500", "bg-teal-500"];
const KIND = ["unspecified", "internal", "server", "client", "producer", "consumer"];

export default function Trace() {
  const { id } = useParams<{ id: string }>();
  const { tz } = useSession();
  const t = useApi<any>(`/apm/traces/${id}`);
  const [sel, setSel] = useState<string | null>(null);
  if (t.loading) return <Spinner />;
  if (t.error) return <ErrorBox error={t.error} retry={t.reload} />;
  const d = t.data;
  const color = (svc: string) => COLORS[d.services.indexOf(svc) % COLORS.length];
  const span = d.spans.find((s: any) => s.span_id === sel) || null;
  const total = Math.max(d.duration_ms, 0.001);
  const root = d.spans[0];
  return (
    <>
      <PageHeader crumbs={[{ href: "/traces", label: "Traces" }, ...(root ? [{ href: `/apm/${encodeURIComponent(root.service)}`, label: root.service }] : []), { label: "Trace" }]}
        title={root ? (root.http_method && root.http_route && !root.name.includes(" ") ? `${root.http_method} ${root.http_route}` : root.name) : "Trace"} subtitle={<span className="font-mono">{d.trace_id}</span>} />
      <div className="mb-4 flex flex-wrap items-center gap-2 text-sm">
        <Pill>{ms(d.duration_ms)}</Pill><Pill>{d.span_count} {d.span_count === 1 ? "span" : "spans"}</Pill>{d.error ? <Pill tone="red">Has errors</Pill> : <Pill tone="green">OK</Pill>}
        <span className="text-zinc-500">{dt(d.start, tz)}</span>
        {d.services.map((s: string) => <span key={s} className="flex items-center gap-1"><span className={cx("h-2.5 w-2.5 rounded-sm", color(s))} />{s}</span>)}
      </div>
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-[minmax(0,1fr)_380px]">
        <Card title="Waterfall">
          <div className="grid gap-0.5">
            {d.spans.map((s: any) => (
              <button key={s.span_id} onClick={() => setSel(s.span_id)} className={cx("grid grid-cols-[minmax(0,40%)_minmax(0,1fr)] items-center gap-2 rounded px-1 py-1 text-left text-xs hover:bg-zinc-50 dark:hover:bg-zinc-800", sel === s.span_id && "bg-brand-mist dark:bg-emerald-950")}>
                <span className="truncate" style={{ paddingLeft: Math.min(s.depth, 12) * 12 }} title={s.name}>
                  {s.error && <span className="mr-1 text-red-600">●</span>}<span className="font-medium">{s.name}</span> <span className="text-zinc-500">{s.service}</span>
                </span>
                <span className="relative h-4">
                  <span className={cx("absolute top-0.5 h-3 rounded-sm", s.error ? "bg-red-500" : color(s.service))}
                    style={{ left: `${(s.offset_ms / total) * 100}%`, width: `max(2px, ${(s.duration_ms / total) * 100}%)` }} />
                  <span className="absolute right-0 top-0 text-[10px] text-zinc-500">{ms(s.duration_ms)}</span>
                </span>
              </button>
            ))}
          </div>
        </Card>
        <Card title="Span details" className="min-w-0 overflow-hidden">
          {!span ? <p className="text-sm text-zinc-500">Select a span to see its attributes, SQL and exceptions.</p> : (
            <div className="grid min-w-0 gap-3 text-sm">
              <div><div className="font-semibold">{span.name}</div><div className="text-xs text-zinc-500">{span.service} · {KIND[span.kind] || span.kind} · starts at +{ms(span.offset_ms)} · {ms(span.duration_ms)}</div></div>
              {span.status_message && <div className="rounded bg-red-50 p-2 text-red-800 dark:bg-red-950 dark:text-red-200">{span.status_message}</div>}
              {span.db_statement && <pre className="overflow-x-auto whitespace-pre-wrap break-all rounded bg-zinc-100 p-2 font-mono text-xs dark:bg-zinc-800">{span.db_statement}</pre>}
              {(span.events || []).filter((e: any) => e.name === "exception").map((e: any, i: number) => (
                <div key={i} className="min-w-0 overflow-hidden rounded border border-red-200 p-2 dark:border-red-900">
                  <div className="break-words font-mono text-xs font-semibold text-red-600">{String(e.attributes?.["exception.type"] || "Exception")}: {String(e.attributes?.["exception.message"] || "")}</div>
                  {e.attributes?.["exception.stacktrace"] && <pre className="mt-1 max-h-64 overflow-auto whitespace-pre font-mono text-[11px]">{String(e.attributes["exception.stacktrace"])}</pre>}
                </div>
              ))}
              <dl className="grid grid-cols-[max-content_minmax(0,1fr)] gap-x-3 gap-y-1 text-xs">
                {Object.entries(span.attributes || {}).map(([k, v]) => <Fragment key={k}><dt className="text-zinc-500">{k}</dt><dd className="break-all font-mono">{typeof v === "object" ? JSON.stringify(v) : String(v)}</dd></Fragment>)}
              </dl>
            </div>
          )}
        </Card>
      </div>
      {d.logs?.length || !d.nearby_logs?.length ? (
        <Card className="mt-4" title={`Logs in this trace${d.logs?.length ? ` (${d.logs.length})` : ""}`}><LogLines logs={d.logs || []} tz={tz} onSpan={setSel} /></Card>
      ) : (
        <Card className="mt-4" title={`Logs at the same time (${d.nearby_logs.length})`}>
          <p className="mb-2 text-sm text-zinc-500">
            No log line carries this trace&apos;s ID, so these are the lines {d.services.join(", ")} wrote a few seconds around the request
            (its container output and OTLP logs). They may belong to other requests running at the same moment.
          </p>
          <LogLines logs={d.nearby_logs} tz={tz} />
        </Card>
      )}
    </>
  );
}
