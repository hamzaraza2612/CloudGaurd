"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useRef, useState } from "react";
import { useTimeRange } from "@/components/prefs";
import { useSession } from "@/components/session";
import { Button, Card, ErrorBox, Input, PageHeader, Pill, Select, Spinner, Stat, Table, cx } from "@/components/ui";
import { ago, dt } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import { ms } from "@/lib/apm";

type T = {
  trace_id: string; name: string; service: string; start: string; duration_ms: number; error: boolean;
  http_method?: string | null; http_route?: string | null; http_status?: number | null; span_count: number; service_count: number; error_spans: number;
};

const label = (t: T) => (t.http_method ? `${t.http_method} ${t.http_route || ""}`.trim() : t.name);

/** Every trace as a dot: time across, duration up (log scale), errors in red. Click a dot to open the trace. */
function Scatter({ items, minutes, tz }: { items: T[]; minutes: number; tz: string }) {
  const ref = useRef<HTMLDivElement>(null);
  const [w, setW] = useState(800);
  const [hover, setHover] = useState<T | null>(null);
  const router = useRouter();
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const ro = new ResizeObserver(() => setW(el.clientWidth));
    ro.observe(el);
    setW(el.clientWidth);
    return () => ro.disconnect();
  }, []);
  const H = 230, L = 58, R = 12, T0 = 10, B = 28;
  const now = Date.now(), from = now - minutes * 60000;
  const durs = items.map((i) => Math.max(i.duration_ms, 0.1));
  const lo = Math.log10(Math.min(1, ...durs)), hi = Math.log10(Math.max(10, ...durs) * 1.5);
  const x = (t: number) => L + ((t - from) / (now - from)) * (w - L - R);
  const y = (d: number) => T0 + (1 - (Math.log10(Math.max(d, 0.1)) - lo) / (hi - lo)) * (H - T0 - B);
  const yTicks = [0, 1, 2, 3, 4, 5].map((p) => 10 ** p).filter((v) => Math.log10(v) >= lo && Math.log10(v) <= hi);
  const fmt = (t: number) => new Intl.DateTimeFormat(undefined, { hour: "2-digit", minute: "2-digit", timeZone: tz, ...(minutes > 2160 ? { day: "numeric", month: "short" } : {}) }).format(new Date(t));
  const nX = Math.max(2, Math.min(6, Math.floor((w - L - R) / 110)));
  const xTicks: number[] = Array.from({ length: nX }, (_v, i) => from + ((now - from) * i) / (nX - 1));
  return (
    <div ref={ref} className="relative" style={{ height: H }}>
      <svg width={w} height={H} role="img" aria-label="Trace durations over time">
        {yTicks.map((v) => (
          <g key={v}>
            <line x1={L} x2={w - R} y1={y(v)} y2={y(v)} className="stroke-zinc-200 dark:stroke-zinc-800" />
            <text x={L - 6} y={y(v) + 4} textAnchor="end" className="fill-zinc-500 text-[11px]">{ms(v)}</text>
          </g>
        ))}
        {xTicks.map((t, i) => <text key={i} x={x(t)} y={H - 6} textAnchor={i === 0 ? "start" : i === xTicks.length - 1 ? "end" : "middle"} className="fill-zinc-500 text-[11px]">{fmt(t)}</text>)}
        {items.map((t) => {
          const cx_ = x(new Date(t.start).getTime());
          if (cx_ < L - 2) return null;
          return (
            <circle key={t.trace_id} cx={cx_} cy={y(t.duration_ms)} r={hover?.trace_id === t.trace_id ? 6 : 4}
              className={cx("cursor-pointer transition-[r]", t.error ? "fill-red-500" : "fill-sky-500")} fillOpacity={0.75}
              onMouseEnter={() => setHover(t)} onMouseLeave={() => setHover(null)} onClick={() => router.push(`/traces/${t.trace_id}`)} />
          );
        })}
      </svg>
      {hover && (
        <div className="pointer-events-none absolute right-2 top-0 z-10 max-w-xs rounded-md border border-zinc-200 bg-white px-2 py-1 text-xs shadow dark:border-zinc-700 dark:bg-zinc-900">
          <div className="truncate font-mono font-medium">{label(hover)}</div>
          <div className="text-zinc-500">{hover.service} · {ms(hover.duration_ms)} · {hover.span_count} spans · {dt(hover.start, tz)}</div>
        </div>
      )}
    </div>
  );
}

function Traces() {
  const sp = useSearchParams();
  const router = useRouter();
  const { tz } = useSession();
  const { minutes, poll, live } = useTimeRange();
  const [service, setService] = useState(sp.get("service") || "");
  const [status, setStatus] = useState<"" | "error" | "ok">((sp.get("status") as any) || "");
  const [minMs, setMinMs] = useState(sp.get("min_ms") || "");
  const [text, setText] = useState(sp.get("q") || "");
  const [q, setQ] = useState(sp.get("q") || "");
  const [sort, setSort] = useState<"recent" | "slowest">("recent");
  const [shown, setShown] = useState(50);
  const services = useApi<any>(`/apm/services?minutes=10080`);
  const params = new URLSearchParams({ minutes: String(minutes), limit: "500", sort });
  if (service) params.set("service", service);
  if (status) params.set("error", status === "error" ? "true" : "false");
  if (minMs) params.set("min_ms", minMs);
  if (q) params.set("q", q);
  const r = useApi<{ items: T[] }>(`/apm/traces?${params}`, poll);
  useEffect(() => {
    const u = new URLSearchParams();
    if (service) u.set("service", service);
    if (status) u.set("status", status);
    if (minMs) u.set("min_ms", minMs);
    if (q) u.set("q", q);
    router.replace(`/traces${u.toString() ? `?${u}` : ""}`, { scroll: false });
  }, [service, status, minMs, q, router]);

  const items = r.data?.items || [];
  const sorted = [...items].sort((a, b) => (sort === "slowest" ? b.duration_ms - a.duration_ms : +new Date(b.start) - +new Date(a.start)));
  const errors = items.filter((i) => i.error).length;
  const p95 = items.length ? [...items].map((i) => i.duration_ms).sort((a, b) => a - b)[Math.min(items.length - 1, Math.floor(items.length * 0.95))] : null;
  const multi = items.filter((i) => i.service_count > 1).length;

  return (
    <>
      <PageHeader title="Traces" subtitle="Every request your instrumented apps handled, with the full path through services, databases and external calls."
        actions={live ? <span className="flex items-center gap-2 text-sm text-red-600"><span className="h-2 w-2 animate-pulse rounded-full bg-red-500" />Live · refreshing every 10 s</span> : undefined} />
      <Card>
        <form className="flex flex-wrap items-end gap-3" onSubmit={(e) => { e.preventDefault(); setQ(text.trim()); }}>
          <label className="grid gap-1 text-xs font-medium text-zinc-500">Service
            <Select value={service} onChange={(e) => setService(e.target.value)} className="!w-auto min-w-40">
              <option value="">All services</option>
              {(services.data?.items || []).map((s: any) => <option key={s.service} value={s.service}>{s.service}</option>)}
            </Select>
          </label>
          <label className="grid gap-1 text-xs font-medium text-zinc-500">Status
            <Select value={status} onChange={(e) => setStatus(e.target.value as any)} className="!w-auto">
              <option value="">Any</option><option value="error">Errors only</option><option value="ok">Successful</option>
            </Select>
          </label>
          <label className="grid gap-1 text-xs font-medium text-zinc-500">Slower than
            <Select value={minMs} onChange={(e) => setMinMs(e.target.value)} className="!w-auto">
              <option value="">Any duration</option><option value="100">100 ms</option><option value="500">500 ms</option><option value="1000">1 s</option><option value="3000">3 s</option><option value="10000">10 s</option>
            </Select>
          </label>
          <label className="grid flex-1 gap-1 text-xs font-medium text-zinc-500">Endpoint, name or trace ID
            <Input value={text} onChange={(e) => setText(e.target.value)} placeholder="e.g. /api/orders or a 32-character trace ID" className="min-w-56" />
          </label>
          <Button className="min-h-10">Search</Button>
          {(service || status || minMs || q) && <Button type="button" variant="ghost" className="min-h-10" onClick={() => { setService(""); setStatus(""); setMinMs(""); setText(""); setQ(""); }}>Clear</Button>}
        </form>
      </Card>
      {r.loading && !r.data ? <Spinner /> : r.error ? <ErrorBox error={r.error} retry={r.reload} /> : (
        <>
          <div className="mt-4 grid grid-cols-2 gap-3 lg:grid-cols-4">
            <Stat label="Traces" value={items.length >= 500 ? "500+" : String(items.length)} sub={`in the last ${minutes >= 60 ? `${minutes / 60} h` : `${minutes} min`}`} />
            <Stat label="With errors" value={String(errors)} tone={errors ? "red" : "green"} sub={items.length ? `${Math.round((100 * errors) / items.length)}%` : undefined} />
            <Stat label="p95 duration" value={ms(p95)} />
            <Stat label="Across services" value={String(multi)} sub="traces that touch more than one service" />
          </div>
          <Card className="mt-4" title="Duration over time" actions={<span className="flex items-center gap-3 text-xs text-zinc-500"><span className="flex items-center gap-1"><span className="h-2 w-2 rounded-full bg-sky-500" />OK</span><span className="flex items-center gap-1"><span className="h-2 w-2 rounded-full bg-red-500" />Error</span>Click a dot to open it</span>}>
            {items.length === 0 ? (
              <p className="py-10 text-center text-sm text-zinc-500">No traces match in this time range. Try a longer range, or send some requests to your app.</p>
            ) : <Scatter items={items} minutes={minutes} tz={tz} />}
          </Card>
          <Card className="mt-4" title="Trace list" actions={
            <div className="flex gap-1">
              <Button variant={sort === "recent" ? "primary" : "ghost"} className="min-h-8 px-2" onClick={() => setSort("recent")}>Newest</Button>
              <Button variant={sort === "slowest" ? "primary" : "ghost"} className="min-h-8 px-2" onClick={() => setSort("slowest")}>Slowest</Button>
            </div>}>
            {sorted.length === 0 ? <p className="text-sm text-zinc-500">Nothing to show.</p> : (
              <Table head={["Root entry", "Service", "Duration", "Spans", "Status", "Started"]}>
                {sorted.slice(0, shown).map((t) => (
                  <tr key={t.trace_id} className="cursor-pointer" onClick={() => router.push(`/traces/${t.trace_id}`)}>
                    <td className="max-w-[28rem]"><Link className="block truncate font-mono text-xs text-brand hover:underline" href={`/traces/${t.trace_id}`} title={label(t)}>{label(t)}</Link></td>
                    <td className="whitespace-nowrap">{t.service}{t.service_count > 1 && <span className="ml-1 text-xs text-zinc-500">+{t.service_count - 1}</span>}</td>
                    <td className="tabular-nums">
                      <div className="flex items-center gap-2">
                        <span className="w-16">{ms(t.duration_ms)}</span>
                        <span className="hidden h-1.5 w-24 overflow-hidden rounded-full bg-zinc-100 sm:block dark:bg-zinc-800" aria-hidden>
                          <span className={cx("block h-full rounded-full", t.error ? "bg-red-500" : "bg-sky-500")} style={{ width: `${Math.max(3, (100 * t.duration_ms) / Math.max(...sorted.map((i) => i.duration_ms), 0.001))}%` }} />
                        </span>
                      </div>
                    </td>
                    <td className="tabular-nums">{t.span_count}{t.error_spans > 0 && <span className="ml-1 text-xs text-red-600">({t.error_spans} failed)</span>}</td>
                    <td>{t.error ? <Pill tone="red">{t.http_status || "error"}</Pill> : <Pill tone="green">{t.http_status || "ok"}</Pill>}</td>
                    <td className="whitespace-nowrap text-zinc-500" title={dt(t.start, tz)}>{ago(t.start)}</td>
                  </tr>
                ))}
              </Table>
            )}
            {sorted.length > shown && (
              <div className="mt-3 flex items-center justify-between text-sm text-zinc-500">
                <span>Showing {shown} of {sorted.length}</span>
                <Button variant="secondary" className="min-h-9" onClick={() => setShown((n) => n + 50)}>Show 50 more</Button>
              </div>
            )}
          </Card>
        </>
      )}
    </>
  );
}

export default function TracesPage() {
  return <Suspense fallback={<Spinner />}><Traces /></Suspense>;
}
