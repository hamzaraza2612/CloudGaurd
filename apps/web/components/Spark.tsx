"use client";

/** Tiny inline trend line for KPI tiles and table rows. Gaps (null) break the line. */
export function Spark({ values, color = "#22c27a", width = 96, height = 28, max, fill = true }: {
  values: (number | null | undefined)[]; color?: string; width?: number; height?: number; max?: number; fill?: boolean;
}) {
  const nums = values.filter((v): v is number => v != null && !Number.isNaN(v));
  if (nums.length < 2) return <svg width={width} height={height} aria-hidden><line x1={0} x2={width} y1={height - 1} y2={height - 1} stroke="currentColor" className="text-zinc-200 dark:text-zinc-800" strokeDasharray="2 3" /></svg>;
  const hi = max ?? Math.max(...nums), lo = max != null ? 0 : Math.min(...nums);
  const span = hi - lo || 1;
  const step = width / Math.max(1, values.length - 1);
  const y = (v: number) => height - 2 - ((v - lo) / span) * (height - 4);
  const segs: string[] = [];
  let cur = "";
  values.forEach((v, i) => {
    if (v == null || Number.isNaN(v)) { if (cur) segs.push(cur); cur = ""; return; }
    cur += `${cur ? "L" : "M"}${(i * step).toFixed(1)} ${y(v).toFixed(1)}`;
  });
  if (cur) segs.push(cur);
  const id = `sg${color.replace("#", "")}`;
  return (
    <svg width={width} height={height} aria-hidden className="overflow-visible">
      <defs><linearGradient id={id} x1="0" x2="0" y1="0" y2="1"><stop offset="0" stopColor={color} stopOpacity="0.25" /><stop offset="1" stopColor={color} stopOpacity="0" /></linearGradient></defs>
      {fill && segs.map((d, i) => {
        const xs = d.match(/[ML]([\d.]+)/g)!.map((m) => m.slice(1));
        return <path key={`f${i}`} d={`${d}L${xs[xs.length - 1]} ${height}L${xs[0]} ${height}Z`} fill={`url(#${id})`} />;
      })}
      {segs.map((d, i) => <path key={i} d={d} fill="none" stroke={color} strokeWidth={1.5} strokeLinejoin="round" strokeLinecap="round" />)}
    </svg>
  );
}

/** Colour for a utilisation percentage: green, amber, orange, red; grey when unknown. */
export function heat(v: number | null | undefined): string {
  if (v == null) return "#475467";
  if (v >= 90) return "#ef4444";
  if (v >= 75) return "#f97316";
  if (v >= 50) return "#eab308";
  return "#22c27a";
}
