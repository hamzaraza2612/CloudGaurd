"use client";

import { useEffect, useRef, useState } from "react";
import { bytes } from "@/lib/format";

export type Series = { name: string; color?: string; points: { t: string; v: number | null }[] };
export type Marker = { t: string; label: string };
export type Unit = "%" | "ms" | "B/s" | "B" | "rpm" | "" | "s";

export const PALETTE = ["#4f8cff", "#22c27a", "#f5b25b", "#c084fc", "#ff7a80", "#2dd4bf", "#a3e635", "#f472b6"];

export function fmtValue(v: number | null | undefined, unit: Unit, compact = false): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  if (unit === "%") return `${v >= 10 || (compact && v >= 1) ? Math.round(v) : v.toFixed(1)}%`;
  if (unit === "ms") return v >= 1000 ? `${(v / 1000).toFixed(v >= 10000 ? 0 : 1)} s` : `${v >= 100 || compact ? Math.round(v) : v.toFixed(1)} ms`;
  if (unit === "B/s") return `${bytes(v, compact ? 0 : 1)}/s`;
  if (unit === "B") return bytes(v, compact ? 0 : 1);
  if (unit === "rpm") return `${v >= 100 || (compact && v >= 10) ? Math.round(v) : v.toFixed(1)} rpm`;
  if (unit === "s") return `${v.toFixed(2)} s`;
  const a = Math.abs(v);
  if (a >= 1e6) return `${(v / 1e6).toFixed(1)}M`;
  if (a >= 1e4) return `${(v / 1e3).toFixed(compact ? 0 : 1)}k`;
  return Number.isInteger(v) ? String(v) : v.toFixed(a < 10 ? 2 : 1);
}

/** Time series chart: lines, or stacked areas (`stacked`). Gaps are breaks, never interpolated. */
export function TimeChart({ series, unit = "", height = 200, stacked = false, max, markers = [], threshold, tz, bucketSeconds = 60, legend = true, domain }: {
  series: Series[]; unit?: Unit; height?: number; stacked?: boolean; max?: number; markers?: Marker[]; threshold?: number; tz?: string; bucketSeconds?: number; legend?: boolean;
  /** fixed time axis [from, to] in ms, e.g. the whole selected range */ domain?: [number, number];
}) {
  const ref = useRef<HTMLDivElement>(null);
  const [w, setW] = useState(600);
  const [hover, setHover] = useState<number | null>(null);
  const [hidden, setHidden] = useState<Set<string>>(new Set());
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const ro = new ResizeObserver(() => setW(el.clientWidth));
    ro.observe(el);
    setW(el.clientWidth);
    return () => ro.disconnect();
  }, []);
  const shown = series.map((s, i) => ({ ...s, color: s.color || PALETTE[i % PALETTE.length] })).filter((s) => !hidden.has(s.name));
  const times = Array.from(new Set(series.flatMap((s) => s.points.map((p) => p.t)))).sort();
  const H = height, L = 58, R = 10, T = 10, B = 22;
  const lookup = shown.map((s) => new Map(s.points.map((p) => [p.t, p.v])));
  const stackTop = times.map((t) => shown.reduce((acc, _s, i) => acc + (lookup[i].get(t) ?? 0), 0));
  const allVals = stacked ? stackTop : shown.flatMap((s) => s.points.map((p) => p.v).filter((v): v is number => v !== null));
  const empty = times.length === 0 || allVals.length === 0;
  const peak = Math.max(unit === "%" ? 10 : 1e-9, ...allVals, threshold ?? 0);
  // percentages never need headroom above 100
  const top = max ?? (unit === "%" && peak <= 100 ? Math.min(100, peak * 1.15) : peak * 1.15);
  const t1 = domain ? domain[1] : empty ? 1 : new Date(times[times.length - 1]).getTime();
  // with only a few buckets of data, keep a sensible axis (at least four buckets wide) and put the data on the right
  const t0 = domain ? domain[0] : empty ? 0 : Math.min(new Date(times[0]).getTime(), t1 - bucketSeconds * 1000 * 4);
  const x = (t: number) => L + (t1 === t0 ? 0.5 : (t - t0) / (t1 - t0)) * (w - L - R);
  const y = (v: number) => T + (1 - Math.min(v, top) / top) * (H - T - B);
  const fmtT = (t: number) => new Intl.DateTimeFormat(undefined, { hour: "2-digit", minute: "2-digit", timeZone: tz, ...(t1 - t0 > 86400000 * 1.5 ? { day: "numeric", month: "short" } : {}) }).format(new Date(t));

  const paths: { d: string; fill?: string; color: string; name: string; dots: [number, number][] }[] = [];
  if (!empty) {
    if (stacked) {
      const base = times.map(() => 0);
      shown.forEach((s, i) => {
        const upper = times.map((t, k) => base[k] + (lookup[i].get(t) ?? 0));
        const line = times.map((t, k) => `${k ? "L" : "M"}${x(new Date(t).getTime()).toFixed(1)} ${y(upper[k]).toFixed(1)}`).join(" ");
        const back = times.map((t, k) => `L${x(new Date(times[times.length - 1 - k]).getTime()).toFixed(1)} ${y(base[times.length - 1 - k]).toFixed(1)}`).join(" ");
        paths.push({ d: line, fill: `${line} ${back} Z`, color: s.color!, name: s.name, dots: times.length < 3 ? times.map((t, k) => [x(new Date(t).getTime()), y(upper[k])]) : [] });
        upper.forEach((u, k) => (base[k] = u));
      });
    } else {
      shown.forEach((s) => {
        let d = "", prev: number | null = null;
        const pts: { t: number; v: number; start: boolean }[] = [];
        for (const p of s.points) {
          const t = new Date(p.t).getTime();
          if (p.v === null) { prev = null; continue; }
          const gap = prev !== null && t - prev > bucketSeconds * 1000 * 2.5;
          const start = d === "" || prev === null || gap;
          d += `${start ? "M" : "L"}${x(t).toFixed(1)} ${y(p.v).toFixed(1)} `;
          pts.push({ t, v: p.v, start });
          prev = t;
        }
        // a point with no neighbour draws no line, so show it as a dot (and show every point while there are few)
        const dots = pts.filter((p, i) => pts.length <= 12 || (p.start && (i === pts.length - 1 || pts[i + 1].start))).map((p) => [x(p.t), y(p.v)] as [number, number]);
        paths.push({ d, color: s.color!, name: s.name, dots });
      });
    }
  }
  // as many time labels as fit (about 90 px each), never two with the same text
  const nTicks = Math.max(2, Math.min(5, Math.floor((w - L - R) / 90)));
  const ticks: number[] = [];
  for (let i = 0; i < nTicks; i++) {
    const t = t0 + ((t1 - t0) * i) / (nTicks - 1);
    if (!ticks.length || fmtT(t) !== fmtT(ticks[ticks.length - 1])) ticks.push(t);
  }
  const ht = hover !== null ? times[hover] : null;

  return (
    <div className="min-w-0">
      <div ref={ref} className="relative" style={{ height: H }}>
        {empty ? (
          <div className="flex h-full items-center justify-center rounded-lg bg-zinc-50 text-sm text-zinc-500 dark:bg-zinc-950">No data in this range</div>
        ) : (
          <svg width={w} height={H} role="img" aria-label={`Chart: ${series.map((s) => s.name).join(", ")}`} onMouseLeave={() => setHover(null)} onMouseMove={(e) => {
            const r = (e.currentTarget as SVGElement).getBoundingClientRect();
            const t = t0 + ((e.clientX - r.left - L) / (w - L - R)) * (t1 - t0);
            let best = 0;
            times.forEach((tt, i) => { if (Math.abs(new Date(tt).getTime() - t) < Math.abs(new Date(times[best]).getTime() - t)) best = i; });
            setHover(best);
          }}>
            {[0, 0.5, 1].map((f) => (
              <g key={f}>
                <line x1={L} x2={w - R} y1={y(top * f)} y2={y(top * f)} className="stroke-zinc-200 dark:stroke-zinc-800" />
                <text x={L - 6} y={y(top * f) + 4} textAnchor="end" className="fill-zinc-500 text-[11px]">{fmtValue(top * f, unit, true)}</text>
              </g>
            ))}
            {threshold !== undefined && <line x1={L} x2={w - R} y1={y(threshold)} y2={y(threshold)} stroke="#ef4444" strokeDasharray="4 4" />}
            {markers.filter((m) => { const t = new Date(m.t).getTime(); return t >= t0 && t <= t1; }).map((m, i) => (
              <g key={i}>
                <line x1={x(new Date(m.t).getTime())} x2={x(new Date(m.t).getTime())} y1={T} y2={H - B} stroke="#c084fc" strokeDasharray="3 3" />
                <title>{m.label}</title>
                <circle cx={x(new Date(m.t).getTime())} cy={T + 3} r={4} fill="#c084fc" />
              </g>
            ))}
            {paths.map((p) => (
              <g key={p.name}>
                {p.fill && <path d={p.fill} fill={p.color} fillOpacity={0.22} />}
                <path d={p.d} fill="none" stroke={p.color} strokeWidth={2} strokeLinejoin="round" />
                {p.dots.map(([cx, cy], i) => <circle key={i} cx={cx} cy={cy} r={3} fill={p.color} />)}
              </g>
            ))}
            {ticks.map((t, i) => <text key={i} x={x(t)} y={H - 6} textAnchor={i === 0 ? "start" : i === ticks.length - 1 ? "end" : "middle"} className="fill-zinc-500 text-[11px]">{fmtT(t)}</text>)}
            {ht && <line x1={x(new Date(ht).getTime())} x2={x(new Date(ht).getTime())} y1={T} y2={H - B} className="stroke-zinc-400" />}
          </svg>
        )}
        {ht && (
          <div className="pointer-events-none absolute right-2 top-0 z-10 rounded-md border border-zinc-200 bg-white px-2 py-1 text-xs shadow dark:border-zinc-700 dark:bg-zinc-900">
            <div className="font-medium">{fmtT(new Date(ht).getTime())}</div>
            {shown.map((s, i) => <div key={s.name} className="flex items-center gap-1.5"><span className="h-2 w-2 rounded-full" style={{ background: s.color }} />{s.name}: {fmtValue(lookup[i].get(ht) ?? null, unit)}</div>)}
          </div>
        )}
      </div>
      {legend && series.length > 1 && (
        <div className="mt-2 flex flex-wrap gap-x-3 gap-y-1 text-xs">
          {series.map((s, i) => (
            <button key={s.name} type="button" onClick={() => setHidden((h) => { const n = new Set(h); if (n.has(s.name)) n.delete(s.name); else n.add(s.name); return n; })}
              className={hidden.has(s.name) ? "text-zinc-400 line-through" : "text-zinc-600"} aria-pressed={!hidden.has(s.name)}>
              <span className="mr-1 inline-block h-2 w-2 rounded-full" style={{ background: s.color || PALETTE[i % PALETTE.length] }} />{s.name}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

/** Horizontal bars for top-N lists (value relative to the largest). */
export function BarList({ items, unit = "" }: { items: { label: string; value: number | null; href?: string; sub?: string }[]; unit?: Unit }) {
  const maxV = Math.max(1e-9, ...items.map((i) => i.value ?? 0));
  if (!items.length) return <p className="text-sm text-zinc-500">No data in this range.</p>;
  return (
    <ul className="grid gap-1.5">
      {items.map((i) => (
        <li key={i.label} className="relative overflow-hidden rounded-md px-2 py-1.5 text-sm">
          <span className="absolute inset-y-0 left-0 rounded-md bg-chart-1/15" style={{ width: `${((i.value ?? 0) / maxV) * 100}%` }} aria-hidden />
          <span className="relative flex justify-between gap-3">
            <span className="min-w-0 truncate">{i.href ? <a className="hover:underline" href={i.href}>{i.label}</a> : i.label}{i.sub && <span className="ml-2 text-xs text-zinc-500">{i.sub}</span>}</span>
            <span className="shrink-0 tabular-nums font-medium">{fmtValue(i.value, unit)}</span>
          </span>
        </li>
      ))}
    </ul>
  );
}

export function Stat({ label, value, sub, tone }: { label: string; value: string; sub?: string; tone?: "good" | "warn" | "bad" }) {
  const c = tone === "bad" ? "text-red-600 dark:text-red-400" : tone === "warn" ? "text-amber-600 dark:text-amber-400" : tone === "good" ? "text-brand dark:text-brand-bright" : "";
  return (
    <div className="min-w-0 rounded-xl border border-zinc-200/80 bg-white p-4 shadow-[0_1px_2px_rgba(16,24,40,0.04)] dark:border-zinc-800 dark:bg-zinc-900/70 dark:shadow-none">
      <div className="text-xs font-medium text-zinc-500">{label}</div>
      <div className={`mt-1 truncate text-2xl font-semibold tabular-nums ${c}`}>{value}</div>
      {sub && <div className="mt-0.5 truncate text-xs text-zinc-500">{sub}</div>}
    </div>
  );
}
