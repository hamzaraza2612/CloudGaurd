"use client";

import { BarList, fmtValue, PALETTE, TimeChart, Unit } from "./Chart";
import { Table } from "./ui";

export type QueryResult = {
  columns: string[]; facet: string | null; timeseries: boolean; bucket_seconds?: number;
  series?: { facet: string | null; points: Record<string, any>[] }[];
  rows?: Record<string, any>[];
};
export type Viz = "line" | "area" | "bar" | "number" | "table" | "pie";

/** Guess a display unit from the column alias, e.g. avg(duration) -> ms, avg(cpu) -> %. */
export function guessUnit(col: string, unit?: string | null): Unit {
  if (unit && ["%", "ms", "B/s", "B", "rpm", "", "s"].includes(unit)) return unit as Unit;
  const c = col.toLowerCase();
  if (/duration|_ms|latency|response|lcp|inp|fcp|ttfb/.test(c)) return "ms";
  if (/cpu|memory|mem_|disk|percent|swap/.test(c)) return "%";
  if (/rate\(|_bps|_rate/.test(c)) return "";
  return "";
}

function Pie({ rows, col, unit }: { rows: Record<string, any>[]; col: string; unit: Unit }) {
  const total = rows.reduce((a, r) => a + (Number(r[col]) || 0), 0) || 1;
  let acc = 0;
  const R = 70, C = 80;
  const arcs = rows.slice(0, 8).map((r, i) => {
    const v = Number(r[col]) || 0;
    const a0 = (acc / total) * Math.PI * 2, a1 = ((acc + v) / total) * Math.PI * 2;
    acc += v;
    const large = a1 - a0 > Math.PI ? 1 : 0;
    const p = (a: number) => `${C + R * Math.sin(a)} ${C - R * Math.cos(a)}`;
    const d = v >= total ? `M${C} ${C - R} A${R} ${R} 0 1 1 ${C - 0.01} ${C - R} Z` : `M${C} ${C} L${p(a0)} A${R} ${R} 0 ${large} 1 ${p(a1)} Z`;
    return { d, color: PALETTE[i % PALETTE.length], label: String(r.facet ?? "—"), v };
  });
  return (
    <div className="flex flex-wrap items-center gap-4">
      <svg width={160} height={160} role="img" aria-label="Pie chart">{arcs.map((a, i) => <path key={i} d={a.d} fill={a.color} className="stroke-white dark:stroke-zinc-900" strokeWidth={1.5}><title>{`${a.label}: ${fmtValue(a.v, unit)}`}</title></path>)}</svg>
      <ul className="grid gap-1 text-xs">{arcs.map((a, i) => <li key={i} className="flex items-center gap-1.5"><span className="h-2 w-2 rounded-full" style={{ background: a.color }} />{a.label}<span className="text-zinc-500">{fmtValue(a.v, unit)} · {Math.round((a.v / total) * 100)}%</span></li>)}</ul>
    </div>
  );
}

export function QueryViz({ result, viz, tz, unit, height = 220 }: { result: QueryResult; viz?: Viz; tz: string; unit?: string | null; height?: number }) {
  const cols = result.columns;
  const u = guessUnit(cols[0] || "", unit);
  const kind: Viz = viz || (result.timeseries ? "line" : result.facet ? "bar" : "number");
  if (result.timeseries && result.series) {
    if (kind === "table" || kind === "number" || kind === "pie" || kind === "bar") {
      // a non-chart view of a TIMESERIES query shows the latest bucket
      const last = result.series.map((s) => ({ facet: s.facet, ...(s.points[s.points.length - 1] || {}) }));
      return <QueryViz result={{ ...result, timeseries: false, rows: last, facet: result.facet }} viz={kind} tz={tz} unit={unit} height={height} />;
    }
    const series = result.facet
      ? result.series.map((s) => ({ name: s.facet ?? "(none)", points: s.points.map((p) => ({ t: p.t, v: p[cols[0]] ?? null })) }))
      : cols.map((c) => ({ name: c, points: (result.series![0]?.points || []).map((p) => ({ t: p.t, v: p[c] ?? null })) }));
    return <TimeChart series={series} unit={u} tz={tz} height={height} stacked={kind === "area"} bucketSeconds={result.bucket_seconds} />;
  }
  const rows = result.rows || [];
  if (!rows.length || (result.facet && rows.every((r) => r.facet == null && cols.every((c) => r[c] == null || r[c] === 0)))) {
    return <div className="flex h-24 items-center justify-center rounded-lg bg-zinc-50 text-sm text-zinc-500 dark:bg-zinc-950">No data in this range</div>;
  }
  if (kind === "number" && !result.facet) {
    return (
      <div className="flex flex-wrap gap-6">
        {cols.map((c) => <div key={c}><div className="text-3xl font-bold tabular-nums">{fmtValue(rows[0]?.[c], guessUnit(c, unit))}</div><div className="text-xs text-zinc-500">{c}</div></div>)}
      </div>
    );
  }
  if (kind === "pie" && result.facet) return <Pie rows={rows} col={cols[0]} unit={u} />;
  if ((kind === "bar" || kind === "number" || kind === "line" || kind === "area") && result.facet) {
    return <BarList unit={u} items={rows.slice(0, 20).map((r) => ({ label: String(r.facet ?? "(none)"), value: r[cols[0]], sub: cols.slice(1).map((c) => `${c} ${fmtValue(r[c], guessUnit(c, unit))}`).join(" · ") || undefined }))} />;
  }
  return (
    <Table head={[...(result.facet ? [result.facet] : []), ...cols]}>
      {rows.map((r, i) => (
        <tr key={i}>{result.facet && <td>{String(r.facet ?? "(none)")}</td>}{cols.map((c) => <td key={c} className="tabular-nums">{typeof r[c] === "number" ? fmtValue(r[c], guessUnit(c, unit)) : String(r[c] ?? "—")}</td>)}</tr>
      ))}
    </Table>
  );
}
