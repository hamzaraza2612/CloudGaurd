"use client";

import Link from "next/link";
import { ReactNode, useEffect, useMemo, useRef, useState } from "react";
import { Check, ChevronDown, ChevronRight, Maximize2, RefreshCw, X } from "lucide-react";
import { PALETTE, TimeChart, fmtValue, type Series, type Unit } from "@/components/Chart";
import { useTimeRange } from "@/components/prefs";
import { useSession } from "@/components/session";
import { Spark, heat } from "@/components/Spark";
import { ErrorBox, PageHeader, Spinner, cx } from "@/components/ui";
import { ago, bytes, duration } from "@/lib/format";
import { useApi } from "@/lib/hooks";

type Pt = { t: string; v: number | null };
type Host = { id: string; name: string; os: string | null; connection: string; last_seen_at: string | null; latest: any };
type Data = {
  bucket_seconds: number; now: string; all_hosts: { id: string; name: string }[]; hosts: Host[]; series: Record<string, Record<string, Pt[]>>;
  containers: { id: string; name: string; host: string | null; cpu_rank: number | null; mem_rank: number | null; cpu: Pt[]; mem: Pt[] }[];
  stats: { hosts: number; online: number; containers_running: number; open_alerts: number };
};

const REFRESH: [string, number][] = [["Auto", -1], ["Off", 0], ["5s", 5000], ["10s", 10000], ["30s", 30000], ["1m", 60000], ["5m", 300000]];

/* ------------------------------------------------------------------ building blocks */

function Panel({ title, info, children, onExpand, className }: { title: string; info?: string; children: ReactNode; onExpand?: () => void; className?: string }) {
  return (
    <section className={cx("group min-w-0 rounded-lg border border-zinc-200/80 bg-white dark:border-zinc-800 dark:bg-zinc-900/70", className)}>
      <header className="flex h-9 items-center justify-between gap-2 px-3">
        <h3 className="truncate text-[13px] font-medium text-zinc-700 dark:text-zinc-200" title={info}>{title}</h3>
        {onExpand && (
          <button type="button" onClick={onExpand} aria-label={`View ${title} full screen`}
            className="rounded p-1 text-zinc-400 opacity-0 transition hover:bg-zinc-100 hover:text-ink focus:opacity-100 group-hover:opacity-100 dark:hover:bg-zinc-800 dark:hover:text-zinc-100">
            <Maximize2 size={14} aria-hidden />
          </button>
        )}
      </header>
      <div className="px-3 pb-3">{children}</div>
    </section>
  );
}

function Row({ id, title, children, extra }: { id: string; title: string; children: ReactNode; extra?: ReactNode }) {
  const key = `cg-infra-row-${id}`;
  const [open, setOpen] = useState(true);
  useEffect(() => { try { setOpen(localStorage.getItem(key) !== "0"); } catch { /* ignore */ } }, [key]);
  const toggle = () => { setOpen(!open); try { localStorage.setItem(key, open ? "0" : "1"); } catch { /* ignore */ } };
  return (
    <div className="mt-5">
      <button type="button" onClick={toggle} aria-expanded={open}
        className="mb-2 flex w-full items-center gap-1.5 border-b border-zinc-200 pb-1.5 text-left text-sm font-semibold text-zinc-700 dark:border-zinc-800 dark:text-zinc-200">
        {open ? <ChevronDown size={16} aria-hidden /> : <ChevronRight size={16} aria-hidden />}{title}
        {extra && <span className="ml-2 text-xs font-normal text-zinc-500">{extra}</span>}
      </button>
      {open && children}
    </div>
  );
}

/** Grafana-style gauge: a 240° arc coloured by threshold. */
function Gauge({ value, label, unit = "%", warn = 70, crit = 90, href }: { value: number | null | undefined; label: string; unit?: Unit; warn?: number; crit?: number; href?: string }) {
  const v = value == null ? null : Math.max(0, Math.min(100, value));
  const r = 38, cx0 = 50, cy0 = 50, start = 150, sweep = 240;
  const pt = (deg: number) => [cx0 + r * Math.cos((deg * Math.PI) / 180), cy0 + r * Math.sin((deg * Math.PI) / 180)];
  const arc = (a0: number, a1: number) => { const [x0, y0] = pt(a0), [x1, y1] = pt(a1); return `M${x0} ${y0} A${r} ${r} 0 ${a1 - a0 > 180 ? 1 : 0} 1 ${x1} ${y1}`; };
  const color = v == null ? "#71717a" : v >= crit ? "#ef4444" : v >= warn ? "#f59e0b" : "#22c27a";
  const body = (
    <div className="flex flex-col items-center">
      <svg viewBox="0 0 100 82" className="w-full max-w-[140px]" role="img" aria-label={`${label}: ${fmtValue(value, unit)}`}>
        <path d={arc(start, start + sweep)} fill="none" strokeWidth={9} strokeLinecap="round" className="stroke-zinc-200 dark:stroke-zinc-800" />
        {/* threshold ticks */}
        {[warn, crit].map((t) => { const [x, y] = pt(start + (sweep * t) / 100); return <circle key={t} cx={x} cy={y} r={1.6} fill={t === crit ? "#ef4444" : "#f59e0b"} />; })}
        {v != null && v > 0 && <path d={arc(start, start + (sweep * Math.max(v, 0.5)) / 100)} fill="none" stroke={color} strokeWidth={9} strokeLinecap="round" />}
        <text x={50} y={54} textAnchor="middle" className="fill-ink text-[17px] font-semibold dark:fill-zinc-100" style={{ fontVariantNumeric: "tabular-nums" }}>{fmtValue(value, unit, true)}</text>
      </svg>
      <span className="-mt-2 max-w-full truncate text-xs text-zinc-500" title={label}>{label}</span>
    </div>
  );
  return href ? <Link href={href} className="block rounded-md hover:bg-zinc-50 dark:hover:bg-zinc-800/60">{body}</Link> : body;
}

function StatPanel({ title, value, sub, color = "#4f8cff", spark, tone }: { title: string; value: string; sub?: string; color?: string; spark?: (number | null)[]; tone?: "good" | "warn" | "bad" }) {
  const c = tone === "bad" ? "text-red-600 dark:text-red-400" : tone === "warn" ? "text-amber-600 dark:text-amber-400" : tone === "good" ? "text-emerald-600 dark:text-emerald-400" : "text-ink dark:text-zinc-100";
  return (
    <Panel title={title}>
      <div className="flex items-end justify-between gap-2">
        <div className="min-w-0">
          <div className={cx("truncate text-3xl font-semibold tabular-nums", c)}>{value}</div>
          {sub && <div className="truncate text-xs text-zinc-500">{sub}</div>}
        </div>
        {spark && <Spark values={spark} color={color} width={90} height={34} />}
      </div>
    </Panel>
  );
}

function Bar({ v, unit = "%" }: { v: number | null | undefined; unit?: Unit }) {
  return (
    <div className="flex items-center gap-2">
      <span className="h-2 w-20 overflow-hidden rounded-full bg-zinc-100 dark:bg-zinc-800" aria-hidden>
        <span className="block h-full rounded-full" style={{ width: `${Math.max(0, Math.min(100, v ?? 0))}%`, background: heat(v) }} />
      </span>
      <span className="w-12 tabular-nums">{fmtValue(v, unit, true)}</span>
    </div>
  );
}

function stats(points: Pt[]) {
  const vs = points.map((p) => p.v).filter((v): v is number => v != null);
  if (!vs.length) return { last: null, min: null, max: null, avg: null };
  return { last: vs[vs.length - 1], min: Math.min(...vs), max: Math.max(...vs), avg: vs.reduce((a, b) => a + b, 0) / vs.length };
}

/** Host picker, like a Grafana multi-value variable. */
function HostPicker({ all, value, onChange }: { all: { id: string; name: string }[]; value: string[]; onChange: (v: string[]) => void }) {
  const [open, setOpen] = useState(false);
  const [q, setQ] = useState("");
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const off = (e: MouseEvent) => { if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", off);
    return () => document.removeEventListener("mousedown", off);
  }, []);
  const label = value.length === 0 ? "All" : value.length === 1 ? all.find((h) => h.id === value[0])?.name || "1 host" : `${value.length} hosts`;
  const toggle = (id: string) => onChange(value.includes(id) ? value.filter((x) => x !== id) : [...value, id]);
  const shown = all.filter((h) => h.name.toLowerCase().includes(q.toLowerCase()));
  return (
    <div ref={ref} className="relative flex items-stretch text-sm">
      <span className="flex items-center rounded-l-md border border-r-0 border-zinc-300 bg-zinc-50 px-2.5 text-xs font-medium text-zinc-600 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-300">Host</span>
      <button type="button" onClick={() => setOpen(!open)} aria-haspopup="listbox" aria-expanded={open}
        className="flex min-h-9 min-w-36 items-center justify-between gap-2 rounded-r-md border border-zinc-300 bg-white px-2.5 dark:border-zinc-700 dark:bg-zinc-950">
        <span className="truncate">{label}</span><ChevronDown size={14} aria-hidden />
      </button>
      {open && (
        <div className="absolute left-0 top-full z-30 mt-1 w-64 rounded-md border border-zinc-200 bg-white p-1 shadow-lg dark:border-zinc-700 dark:bg-zinc-900" role="listbox" aria-multiselectable>
          <input autoFocus value={q} onChange={(e) => setQ(e.target.value)} placeholder="Filter hosts" aria-label="Filter hosts"
            className="mb-1 w-full rounded border border-zinc-200 bg-transparent px-2 py-1 text-sm dark:border-zinc-700" />
          <button type="button" onClick={() => onChange([])} className="flex w-full items-center gap-2 rounded px-2 py-1.5 text-left hover:bg-zinc-100 dark:hover:bg-zinc-800">
            <span className="flex h-4 w-4 items-center justify-center rounded border border-zinc-300 dark:border-zinc-600">{value.length === 0 && <Check size={12} />}</span>All
          </button>
          <div className="max-h-64 overflow-auto">
            {shown.map((h) => (
              <button key={h.id} type="button" role="option" aria-selected={value.includes(h.id)} onClick={() => toggle(h.id)}
                className="flex w-full items-center gap-2 rounded px-2 py-1.5 text-left hover:bg-zinc-100 dark:hover:bg-zinc-800">
                <span className="flex h-4 w-4 items-center justify-center rounded border border-zinc-300 dark:border-zinc-600">{value.includes(h.id) && <Check size={12} />}</span>
                <span className="truncate">{h.name}</span>
              </button>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

/* ------------------------------------------------------------------ page */

type PanelDef = { key: string; title: string; unit: Unit; series: Series[]; info?: string; max?: number; stacked?: boolean };

export default function InfraDashboard() {
  const { tz } = useSession();
  const { minutes, poll } = useTimeRange();
  const [hosts, setHosts] = useState<string[]>([]);
  const [refresh, setRefresh] = useState(-1);
  const [full, setFull] = useState<PanelDef | null>(null);
  useEffect(() => {
    try {
      const h = JSON.parse(localStorage.getItem("cg-infra-hosts") || "[]");
      if (Array.isArray(h)) setHosts(h);
      const r = Number(localStorage.getItem("cg-infra-refresh"));
      if (REFRESH.some(([, ms]) => ms === r)) setRefresh(r);
    } catch { /* ignore */ }
  }, []);
  const pickHosts = (v: string[]) => { setHosts(v); try { localStorage.setItem("cg-infra-hosts", JSON.stringify(v)); } catch { /* ignore */ } };
  const pickRefresh = (v: number) => { setRefresh(v); try { localStorage.setItem("cg-infra-refresh", String(v)); } catch { /* ignore */ } };
  const every = refresh === -1 ? poll : refresh;
  const q = useApi<Data>(`/infra/dashboard?minutes=${minutes}${hosts.length ? `&servers=${hosts.join(",")}` : ""}`, every);
  useEffect(() => {
    const esc = (e: KeyboardEvent) => e.key === "Escape" && setFull(null);
    window.addEventListener("keydown", esc);
    return () => window.removeEventListener("keydown", esc);
  }, []);

  const d = q.data;
  const color = useMemo(() => {
    const m = new Map<string, string>();
    (d?.all_hosts || []).forEach((h, i) => m.set(h.id, PALETTE[i % PALETTE.length]));
    return m;
  }, [d?.all_hosts]);
  if (q.loading && !d) return <Spinner />;
  if (q.error && !d) return <ErrorBox error={q.error} retry={q.reload} />;
  if (!d) return null;

  const end = new Date(d.now).getTime();
  const domain: [number, number] = [end - minutes * 60000, end];
  const per = (key: string): Series[] => d.hosts.map((h) => ({ name: h.name, color: color.get(h.id), points: d.series[key]?.[h.id] || [] }));
  const fleetAvg = (key: string) => {
    const byT = new Map<string, number[]>();
    Object.values(d.series[key] || {}).forEach((pts) => pts.forEach((p) => p.v != null && byT.set(p.t, [...(byT.get(p.t) || []), p.v])));
    return [...byT.entries()].sort(([a], [b]) => a.localeCompare(b)).map(([, vs]) => vs.reduce((a, b) => a + b, 0) / vs.length);
  };
  const latest = (k: string) => d.hosts.map((h) => h.latest?.[k]).filter((v): v is number => v != null);
  const avg = (xs: number[]) => (xs.length ? xs.reduce((a, b) => a + b, 0) / xs.length : null);
  const cpuNow = avg(latest("cpu")), memNow = avg(latest("mem")), diskMax = latest("disk").length ? Math.max(...latest("disk")) : null;
  const tone = (v: number | null, w = 70, c = 90) => (v == null ? undefined : v >= c ? "bad" : v >= w ? "warn" : "good") as "good" | "warn" | "bad" | undefined;
  const topCpu = d.containers.filter((c) => c.cpu_rank != null).sort((a, b) => a.cpu_rank! - b.cpu_rank!);
  const topMem = d.containers.filter((c) => c.mem_rank != null).sort((a, b) => a.mem_rank! - b.mem_rank!);
  const cName = (c: Data["containers"][number]) => (d.hosts.length > 1 && c.host ? `${c.name} (${c.host})` : c.name);

  const chart = (p: PanelDef, cls = "") => (
    <Panel key={p.key} title={p.title} info={p.info} onExpand={() => setFull(p)} className={cls}>
      <TimeChart series={p.series} unit={p.unit} tz={tz} height={190} bucketSeconds={d.bucket_seconds} max={p.max} stacked={p.stacked} domain={domain} />
    </Panel>
  );
  const P = (key: string, title: string, unit: Unit, info?: string, max?: number): PanelDef => ({ key, title, unit, info, max, series: per(key) });

  return (
    <>
      <PageHeader title="Infrastructure dashboard" subtitle="Every host and its busiest containers on one screen. Hover a chart for values; click a legend entry to hide a host."
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <HostPicker all={d.all_hosts} value={hosts.filter((h) => d.all_hosts.some((x) => x.id === h))} onChange={pickHosts} />
            <div className="flex items-stretch text-sm">
              <button type="button" onClick={q.reload} aria-label="Refresh now" title="Refresh now"
                className="flex min-h-9 items-center rounded-l-md border border-r-0 border-zinc-300 bg-white px-2.5 hover:bg-zinc-50 dark:border-zinc-700 dark:bg-zinc-950 dark:hover:bg-zinc-900">
                <RefreshCw size={14} aria-hidden />
              </button>
              <label className="sr-only" htmlFor="infra-refresh">Auto refresh</label>
              <select id="infra-refresh" value={refresh} onChange={(e) => pickRefresh(Number(e.target.value))}
                className="min-h-9 rounded-r-md border border-zinc-300 bg-white px-2 text-sm dark:border-zinc-700 dark:bg-zinc-950">
                {REFRESH.map(([l, ms]) => <option key={l} value={ms}>{l === "Auto" ? "Auto refresh" : l === "Off" ? "Refresh off" : `Every ${l}`}</option>)}
              </select>
            </div>
            {q.updatedAt && <span className="text-xs text-zinc-500">Updated {ago(new Date(q.updatedAt).toISOString())}</span>}
          </div>
        } />

      {d.all_hosts.length === 0 ? (
        <p className="rounded-lg border border-dashed border-zinc-300 p-10 text-center text-sm text-zinc-500 dark:border-zinc-700">
          No hosts yet. <Link className="text-brand hover:underline" href="/servers">Install the agent</Link> on a server to fill this dashboard.
        </p>
      ) : (
        <>
          <Row id="overview" title="Overview">
            <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
              <StatPanel title="Hosts online" value={`${d.stats.online}/${d.stats.hosts}`} tone={d.stats.online < d.stats.hosts ? "bad" : "good"}
                sub={d.stats.online < d.stats.hosts ? `${d.stats.hosts - d.stats.online} not reporting` : "all reporting"} />
              <StatPanel title="CPU (average)" value={fmtValue(cpuNow, "%")} tone={tone(cpuNow)} spark={fleetAvg("cpu")} color="#4f8cff" />
              <StatPanel title="Memory (average)" value={fmtValue(memNow, "%")} tone={tone(memNow, 80, 92)} spark={fleetAvg("mem")} color="#c084fc" />
              <StatPanel title="Fullest disk" value={fmtValue(diskMax, "%")} tone={tone(diskMax, 80, 90)} spark={fleetAvg("disk")} color="#f5b25b" />
              <StatPanel title="Containers running" value={String(d.stats.containers_running)} sub={topCpu.length ? `${topCpu.length} busiest shown below` : undefined} />
              <StatPanel title="Open alerts" value={String(d.stats.open_alerts)} tone={d.stats.open_alerts ? "bad" : "good"} sub={d.stats.open_alerts ? "see Alerts" : "nothing firing"} />
            </div>
            <div className="mt-3 grid grid-cols-1 gap-3 xl:grid-cols-3">
              {([["cpu", "CPU", 70, 90], ["mem", "Memory", 80, 92], ["disk", "Disk (fullest mount)", 80, 90]] as const).map(([k, t, w, c]) => (
                <Panel key={k} title={`${t} now`}>
                  <div className="grid grid-cols-3 gap-2 sm:grid-cols-4">
                    {d.hosts.map((h) => <Gauge key={h.id} value={h.latest?.[k]} label={h.name} warn={w} crit={c} href={`/servers/${h.id}`} />)}
                  </div>
                </Panel>
              ))}
            </div>
          </Row>

          <Row id="cpu" title="CPU and load">
            <div className="grid grid-cols-1 gap-3 xl:grid-cols-3">
              {chart(P("cpu", "CPU usage", "%", "Busy time across all cores", 100))}
              {chart(P("iowait", "CPU waiting on disk (iowait)", "%", "High iowait means the disk is the bottleneck"))}
              {chart(P("load1", "Load average (1 min)", "", "Runnable processes; compare with the number of cores"))}
            </div>
          </Row>

          <Row id="mem" title="Memory">
            <div className="grid grid-cols-1 gap-3 xl:grid-cols-3">
              {chart(P("mem", "Memory used", "%", undefined, 100))}
              {chart(P("mem_used", "Memory used (bytes)", "B"))}
              {chart(P("swap", "Swap used", "%"))}
            </div>
          </Row>

          <Row id="disk" title="Disk">
            <div className="grid grid-cols-1 gap-3 lg:grid-cols-2 xl:grid-cols-4">
              {chart(P("disk", "Disk space used (fullest mount)", "%", undefined, 100))}
              {chart(P("disk_read", "Disk read", "B/s"))}
              {chart(P("disk_write", "Disk write", "B/s"))}
              {chart(P("disk_util", "Disk busy", "%", "Share of time the busiest disk was handling requests", 100))}
            </div>
          </Row>

          <Row id="net" title="Network">
            <div className="grid grid-cols-1 gap-3 lg:grid-cols-2 xl:grid-cols-4">
              {chart(P("net_rx", "Network in", "B/s"))}
              {chart(P("net_tx", "Network out", "B/s"))}
              {chart(P("tcp", "TCP connections (established)", ""))}
              {chart(P("procs", "Processes", ""))}
            </div>
          </Row>

          <Row id="containers" title="Containers" extra={`busiest ${Math.max(topCpu.length, topMem.length)} in this range`}>
            {d.containers.length === 0 ? <p className="text-sm text-zinc-500">No container stats in this range.</p> : (
              <div className="grid grid-cols-1 gap-3 xl:grid-cols-2">
                {chart({ key: "c-cpu", title: "Container CPU (top by average)", unit: "%", series: topCpu.map((c) => ({ name: cName(c), points: c.cpu })) })}
                {chart({ key: "c-mem", title: "Container memory (top by average)", unit: "B", series: topMem.map((c) => ({ name: cName(c), points: c.mem })) })}
              </div>
            )}
          </Row>

          <Row id="hosts" title="Hosts">
            <Panel title="All hosts">
              <div className="overflow-x-auto">
                <table className="w-full text-sm">
                  <thead className="text-left text-xs uppercase tracking-wide text-zinc-500">
                    <tr>{["Host", "Status", "CPU", "Memory", "Disk", "Load 1m", "In", "Out", "Uptime"].map((h) => <th key={h} className="px-2 py-2 font-medium">{h}</th>)}</tr>
                  </thead>
                  <tbody>
                    {d.hosts.map((h) => (
                      <tr key={h.id} className="border-t border-zinc-100 dark:border-zinc-800">
                        <td className="px-2 py-2"><Link className="flex items-center gap-2 font-medium text-brand hover:underline" href={`/servers/${h.id}`}>
                          <span className="h-2.5 w-2.5 rounded-sm" style={{ background: color.get(h.id) }} aria-hidden />{h.name}</Link>
                          {h.os && <span className="ml-4.5 block text-xs text-zinc-500">{h.os}</span>}</td>
                        <td className="px-2 py-2"><span className={cx("rounded px-1.5 py-0.5 text-xs font-medium", h.connection === "online" ? "bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-300" : "bg-red-100 text-red-800 dark:bg-red-950 dark:text-red-300")}>{h.connection}</span></td>
                        <td className="px-2 py-2"><Bar v={h.latest?.cpu} /></td>
                        <td className="px-2 py-2"><Bar v={h.latest?.mem} /><span className="text-xs text-zinc-500">{h.latest?.mem_total ? `${bytes(h.latest.mem_used)} of ${bytes(h.latest.mem_total)}` : ""}</span></td>
                        <td className="px-2 py-2"><Bar v={h.latest?.disk} /></td>
                        <td className="px-2 py-2 tabular-nums">{h.latest?.load1 != null ? h.latest.load1.toFixed(2) : "—"}{h.latest?.cores ? <span className="text-xs text-zinc-500"> / {h.latest.cores} cores</span> : null}</td>
                        <td className="px-2 py-2 tabular-nums">{fmtValue(h.latest?.net_rx, "B/s")}</td>
                        <td className="px-2 py-2 tabular-nums">{fmtValue(h.latest?.net_tx, "B/s")}</td>
                        <td className="px-2 py-2 whitespace-nowrap text-zinc-500">{h.latest?.uptime ? duration(h.latest.uptime) : "—"}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </Panel>
          </Row>
        </>
      )}

      {full && (
        <div className="fixed inset-0 z-50 flex flex-col bg-white p-4 dark:bg-zinc-950 md:p-6" role="dialog" aria-modal aria-label={full.title}>
          <div className="mb-3 flex items-center justify-between">
            <h2 className="text-lg font-semibold">{full.title}</h2>
            <button type="button" onClick={() => setFull(null)} aria-label="Close" className="rounded p-2 hover:bg-zinc-100 dark:hover:bg-zinc-800"><X size={18} aria-hidden /></button>
          </div>
          <TimeChart series={full.series} unit={full.unit} tz={tz} height={Math.max(260, typeof window !== "undefined" ? window.innerHeight - 340 : 420)} bucketSeconds={d.bucket_seconds} max={full.max} legend={false} domain={domain} />
          <div className="mt-4 overflow-auto">
            <table className="w-full text-sm">
              <thead className="text-left text-xs uppercase tracking-wide text-zinc-500"><tr>{["Series", "Last", "Min", "Avg", "Max"].map((h) => <th key={h} className="px-2 py-1.5 font-medium">{h}</th>)}</tr></thead>
              <tbody>
                {full.series.map((s, i) => {
                  const st = stats(s.points);
                  return (
                    <tr key={s.name} className="border-t border-zinc-100 tabular-nums dark:border-zinc-800">
                      <td className="px-2 py-1.5"><span className="mr-2 inline-block h-2.5 w-2.5 rounded-sm" style={{ background: s.color || PALETTE[i % PALETTE.length] }} />{s.name}</td>
                      <td className="px-2 py-1.5">{fmtValue(st.last, full.unit)}</td><td className="px-2 py-1.5">{fmtValue(st.min, full.unit)}</td>
                      <td className="px-2 py-1.5">{fmtValue(st.avg, full.unit)}</td><td className="px-2 py-1.5 font-medium">{fmtValue(st.max, full.unit)}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </>
  );
}
