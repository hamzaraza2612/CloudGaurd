"use client";

import Link from "next/link";
import { useState } from "react";
import { LiveBadge, useTimeRange } from "@/components/prefs";
import { Card, Empty, ErrorBox, LinkButton, PageHeader, Spinner } from "@/components/ui";
import { useApi, useLiveStream } from "@/lib/hooks";
import { ms } from "@/lib/apm";

type Node = { id: string; type: string; error_rate?: number; throughput_rpm?: number; p95_ms?: number; apdex?: number | null };
type Edge = { source: string; target: string; type: string; calls: number; avg_ms: number; errors: number };

const TYPE_COLOR: Record<string, string> = { service: "#4f8cff", db: "#c084fc", cache: "#2dd4bf", external: "#f5b25b", messaging: "#f472b6" };
const TYPE_LABEL: Record<string, string> = { service: "Service", db: "Database", cache: "Cache", external: "External host", messaging: "Messaging" };

/** Columns: entry services first, then what they call, with databases and external hosts in the last column. */
function layout(nodes: Node[], edges: Edge[]) {
  const svc = nodes.filter((n) => n.type === "service");
  const incoming = new Map<string, number>();
  edges.filter((e) => e.type === "service").forEach((e) => incoming.set(e.target, (incoming.get(e.target) || 0) + 1));
  const depth = new Map<string, number>();
  const queue = svc.filter((n) => !incoming.get(n.id)).map((n) => n.id);
  queue.forEach((id) => depth.set(id, 0));
  for (let i = 0; i < queue.length; i++) {
    const id = queue[i];
    for (const e of edges) {
      if (e.type === "service" && e.source === id && !depth.has(e.target)) {
        depth.set(e.target, depth.get(id)! + 1);
        queue.push(e.target);
      }
    }
  }
  svc.forEach((n) => { if (!depth.has(n.id)) depth.set(n.id, 0); }); // cycles
  const maxSvc = Math.max(0, ...Array.from(depth.values()));
  nodes.filter((n) => n.type !== "service").forEach((n) => depth.set(n.id, maxSvc + 1));
  const cols: string[][] = [];
  nodes.forEach((n) => { const d = depth.get(n.id)!; (cols[d] ||= []).push(n.id); });
  const W = 230, H = 74, GX = 90, GY = 18;
  const pos = new Map<string, { x: number; y: number }>();
  cols.forEach((c, i) => c.sort().forEach((id, j) => pos.set(id, { x: 20 + i * (W + GX), y: 20 + j * (H + GY) })));
  const width = 40 + cols.length * (W + GX) - GX;
  const height = 40 + Math.max(1, ...cols.map((c) => c?.length || 0)) * (H + GY) - GY;
  return { pos, width, height, W, H };
}

export default function ServiceMap() {
  const { minutes, poll, live } = useTimeRange();
  const m = useApi<{ nodes: Node[]; edges: Edge[] }>(`/apm/map?minutes=${minutes}`, poll);
  const stream = useLiveStream(live, m.reload);
  const [focus, setFocus] = useState<string | null>(null);
  if (m.loading && !m.data) return <Spinner />;
  if (m.error) return <ErrorBox error={m.error} retry={m.reload} />;
  const { nodes, edges } = m.data!;
  if (!nodes.length) {
    return (<><PageHeader crumbs={[{ href: "/apm", label: "APM" }, { label: "Service map" }]} title="Service map" />
      <Empty title="Nothing to draw yet" action={<LinkButton href="/apm/setup">Connect an app</LinkButton>}>The map is built from traces: which services call each other, and the databases, caches and external hosts they use.</Empty></>);
  }
  const { pos, width, height, W, H } = layout(nodes, edges);
  const related = (id: string) => !focus || id === focus || edges.some((e) => (e.source === focus && e.target === id) || (e.target === focus && e.source === id));
  return (
    <>
      <PageHeader crumbs={[{ href: "/apm", label: "APM" }, { label: "Service map" }]} title="Service map"
        subtitle="Built from traces in the selected time range. Click a box to highlight its connections." actions={live ? <LiveBadge {...stream} /> : undefined} />
      <Card>
        <div className="mb-3 flex flex-wrap gap-3 text-xs">
          {Object.entries(TYPE_LABEL).map(([k, l]) => <span key={k} className="flex items-center gap-1.5"><span className="h-2.5 w-2.5 rounded-sm" style={{ background: TYPE_COLOR[k] }} />{l}</span>)}
          <span className="flex items-center gap-1.5"><span className="h-0.5 w-4 bg-red-500" />edge with errors</span>
        </div>
        <div className="overflow-auto">
          <svg width={width} height={height} role="img" aria-label="Service map">
            <defs><marker id="arr" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0 0L10 5L0 10z" className="fill-zinc-400" /></marker></defs>
            {edges.map((e, i) => {
              const a = pos.get(e.source), b = pos.get(e.target);
              if (!a || !b) return null;
              const x1 = a.x + W, y1 = a.y + H / 2, x2 = b.x, y2 = b.y + H / 2;
              const back = x2 <= x1;
              const d = back ? `M${a.x + W / 2} ${a.y + H} C ${a.x + W / 2} ${a.y + H + 40}, ${b.x + W / 2} ${b.y + H + 40}, ${b.x + W / 2} ${b.y + H}` : `M${x1} ${y1} C ${x1 + 45} ${y1}, ${x2 - 45} ${y2}, ${x2} ${y2}`;
              const on = !focus || e.source === focus || e.target === focus;
              return (
                <g key={i} opacity={on ? 1 : 0.15}>
                  <path d={d} fill="none" stroke={e.errors ? "#ef4444" : "currentColor"} className={e.errors ? "" : "text-zinc-400"} strokeWidth={Math.min(5, 1 + Math.log10(e.calls + 1))} markerEnd="url(#arr)" />
                  <title>{`${e.source} → ${e.target}: ${e.calls} calls, avg ${ms(e.avg_ms)}${e.errors ? `, ${e.errors} errors` : ""}`}</title>
                  {!back && <text x={(x1 + x2) / 2} y={(y1 + y2) / 2 - 6} textAnchor="middle" className="fill-zinc-500 text-[10px]">{ms(e.avg_ms)}</text>}
                </g>
              );
            })}
            {nodes.map((n) => {
              const p = pos.get(n.id)!;
              const svc = n.type === "service";
              const bad = (n.error_rate ?? 0) >= 5;
              return (
                <g key={n.id} transform={`translate(${p.x} ${p.y})`} opacity={related(n.id) ? 1 : 0.25} className="cursor-pointer" onClick={() => setFocus(focus === n.id ? null : n.id)}>
                  <rect width={W} height={H} rx={10} className="fill-white stroke-zinc-200 dark:fill-zinc-900 dark:stroke-zinc-700" strokeWidth={focus === n.id ? 2 : 1} />
                  <rect width={5} height={H} rx={2} fill={TYPE_COLOR[n.type] || "#888"} />
                  <text x={16} y={24} className="fill-current text-[13px] font-semibold">{n.id.length > 26 ? `${n.id.slice(0, 25)}…` : n.id}</text>
                  <title>{n.id}</title>
                  {svc && n.throughput_rpm != null ? (
                    <>
                      <text x={16} y={44} className="fill-zinc-500 text-[11px]">{n.throughput_rpm} rpm · p95 {ms(n.p95_ms)}</text>
                      <text x={16} y={61} className={bad ? "fill-red-600 text-[11px]" : "fill-zinc-500 text-[11px]"}>errors {n.error_rate}%{n.apdex != null ? ` · apdex ${n.apdex.toFixed(2)}` : ""}</text>
                    </>
                  ) : <text x={16} y={46} className="fill-zinc-500 text-[11px]">{TYPE_LABEL[n.type] || n.type}</text>}
                </g>
              );
            })}
          </svg>
        </div>
      </Card>
      <Card className="mt-4" title="Connections">
        <ul className="grid gap-1 text-sm">
          {edges.filter((e) => !focus || e.source === focus || e.target === focus).map((e, i) => (
            <li key={i} className="flex flex-wrap gap-2">
              {nodes.find((n) => n.id === e.source)?.type === "service" ? <Link className="text-brand hover:underline" href={`/apm/${encodeURIComponent(e.source)}`}>{e.source}</Link> : e.source}
              <span className="text-zinc-500">→</span>
              {e.type === "service" ? <Link className="text-brand hover:underline" href={`/apm/${encodeURIComponent(e.target)}`}>{e.target}</Link> : <span className="font-mono text-xs">{e.target}</span>}
              <span className="text-zinc-500">{e.calls} calls · avg {ms(e.avg_ms)}</span>{e.errors > 0 && <span className="text-red-600">{e.errors} errors</span>}
            </li>
          ))}
        </ul>
      </Card>
    </>
  );
}
