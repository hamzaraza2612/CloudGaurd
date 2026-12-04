"use client";

import { useEffect, useRef, useState } from "react";
import { bytes } from "@/lib/format";

type Point = { ts: string; v: number | null };

/** Minimal SVG line chart. Gaps (null values or missing buckets) are drawn as breaks, not interpolated. */
export function LineChart({ points, max, unit = "%", threshold, tz, bucketSeconds, height = 200 }: {
  points: Point[]; max?: number; unit?: string; threshold?: number; tz?: string; bucketSeconds: number; height?: number;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const [w, setW] = useState(600);
  const [hover, setHover] = useState<number | null>(null);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const ro = new ResizeObserver(() => setW(el.clientWidth));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const H = height, L = 56, R = 8, T = 10, B = 22;
  const vals = points.map((p) => p.v).filter((v): v is number => v !== null);
  if (points.length === 0 || vals.length === 0) {
    return <div ref={ref} className="flex items-center justify-center rounded-lg bg-zinc-50 text-sm text-zinc-500 dark:bg-zinc-950" style={{ height: H }}>No data in this range</div>;
  }
  const t0 = new Date(points[0].ts).getTime(), t1 = new Date(points[points.length - 1].ts).getTime();
  const top = max ?? Math.max(1, ...vals) * 1.15;
  const x = (t: number) => L + (t1 === t0 ? 0.5 : (t - t0) / (t1 - t0)) * (w - L - R);
  const y = (v: number) => T + (1 - v / top) * (H - T - B);
  let d = "";
  let prev: number | null = null;
  for (const p of points) {
    const t = new Date(p.ts).getTime();
    if (p.v === null) { prev = null; continue; }
    const gap = prev !== null && t - prev > bucketSeconds * 1000 * 2.5;
    d += `${d === "" || prev === null || gap ? "M" : "L"}${x(t).toFixed(1)} ${y(p.v).toFixed(1)} `;
    prev = t;
  }
  const fmt = (t: number) => new Intl.DateTimeFormat(undefined, { hour: "2-digit", minute: "2-digit", timeZone: tz, ...(t1 - t0 > 86400000 * 1.5 ? { day: "numeric", month: "short" } : {}) }).format(new Date(t));
  const ticks = w < 520 ? [t0, t1] : [t0, t0 + (t1 - t0) / 3, t0 + (2 * (t1 - t0)) / 3, t1];
  const hp = hover !== null ? points[hover] : null;
  const fy = (v: number) => (unit === "%" ? `${Math.round(v)}%` : unit === "B/s" ? `${bytes(v, 0)}/s` : v.toFixed(top < 10 ? 1 : 0));

  return (
    <div ref={ref} className="relative" style={{ height: H }}>
      <svg width={w} height={H} role="img" aria-label="Metric chart" onMouseLeave={() => setHover(null)} onMouseMove={(e) => {
        const r = (e.currentTarget as SVGElement).getBoundingClientRect();
        const t = t0 + ((e.clientX - r.left - L) / (w - L - R)) * (t1 - t0);
        let best = 0;
        points.forEach((p, i) => { if (Math.abs(new Date(p.ts).getTime() - t) < Math.abs(new Date(points[best].ts).getTime() - t)) best = i; });
        setHover(best);
      }}>
        {[0, 0.5, 1].map((f) => (
          <g key={f}>
            <line x1={L} x2={w - R} y1={y(top * f)} y2={y(top * f)} className="stroke-zinc-200 dark:stroke-zinc-800" />
            <text x={L - 6} y={y(top * f) + 4} textAnchor="end" className="fill-zinc-500 text-[11px]">{fy(top * f)}</text>
          </g>
        ))}
        {threshold !== undefined && threshold <= top && <line x1={L} x2={w - R} y1={y(threshold)} y2={y(threshold)} stroke="#dc2626" strokeDasharray="4 4" />}
        <path d={d} fill="none" stroke="#00a862" strokeWidth={2} strokeLinejoin="round" />
        {ticks.map((t, i) => <text key={i} x={x(t)} y={H - 6} textAnchor={i === 0 ? "start" : i === ticks.length - 1 ? "end" : "middle"} className="fill-zinc-500 text-[11px]">{fmt(t)}</text>)}
        {hp && hp.v !== null && <circle cx={x(new Date(hp.ts).getTime())} cy={y(hp.v)} r={4} fill="#00a862" />}
      </svg>
      {hp && (
        <div className="pointer-events-none absolute right-2 top-0 rounded-md bg-ink px-2 py-1 text-xs text-white">
          {fmt(new Date(hp.ts).getTime())}: {hp.v === null ? "no data" : unit === "B/s" ? `${bytes(hp.v)}/s` : `${hp.v.toFixed(unit === "%" ? 1 : 2)}${unit === "%" ? "%" : ""}`}
        </div>
      )}
    </div>
  );
}
