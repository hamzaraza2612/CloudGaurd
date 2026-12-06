"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useMemo, useState } from "react";
import { Search } from "lucide-react";
import { fmtValue } from "@/components/Chart";
import { heat } from "@/components/Spark";
import { Card, cx, Empty, ErrorBox, Input, PageHeader, Select, Spinner, Status } from "@/components/ui";
import { ago, bytes, pct } from "@/lib/format";
import { useApi } from "@/lib/hooks";

type C = {
  id: string; name: string; image: string | null; state: string; status: string | null; kind: string; namespace: string | null; server: string; server_id: string;
  restart_count: number | null; exit_code: number | null; started_at: string | null; cpu_percent: number | null; mem_used: number | null; mem_limit: number | null;
  mem_percent: number | null; net_rx_rate: number | null; net_tx_rate: number | null; blk_read_rate: number | null; blk_write_rate: number | null; pids: number | null;
};
type SortKey = "name" | "server" | "cpu_percent" | "mem_used" | "net_rx_rate" | "restart_count";

const STATES = [{ v: "", l: "All states" }, { v: "running", l: "Running" }, { v: "problem", l: "Needs attention" }, { v: "exited", l: "Exited" }, { v: "paused", l: "Paused" }];

function Bar({ v, label }: { v: number | null; label: string }) {
  return (
    <div className="flex min-w-[110px] items-center gap-2">
      <div className="h-1.5 w-12 overflow-hidden rounded-full bg-zinc-100 dark:bg-zinc-800">{v != null && <div className="h-full rounded-full" style={{ width: `${Math.min(100, v)}%`, background: heat(v) }} />}</div>
      <span className="text-xs tabular-nums">{label}</span>
    </div>
  );
}

function Containers() {
  const sp = useSearchParams();
  const router = useRouter();
  const [state, setState] = useState(sp.get("state") || "");
  const [serverId, setServerId] = useState(sp.get("server_id") || "");
  const [q, setQ] = useState("");
  const [sort, setSort] = useState<{ k: SortKey; desc: boolean }>({ k: "cpu_percent", desc: true });
  useEffect(() => {
    const p = new URLSearchParams();
    if (state) p.set("state", state);
    if (serverId) p.set("server_id", serverId);
    router.replace(`/containers${p.toString() ? `?${p}` : ""}`, { scroll: false });
  }, [state, serverId, router]);
  const qs = new URLSearchParams();
  if (state) qs.set("state", state);
  if (serverId) qs.set("server_id", serverId);
  const d = useApi<{ items: C[] }>(`/containers?${qs}`, 30000);
  const servers = useApi<any>("/servers");
  const rows = useMemo(() => {
    const t = q.trim().toLowerCase();
    const list = (d.data?.items || []).filter((c) => !t || c.name.toLowerCase().includes(t) || (c.image || "").toLowerCase().includes(t) || c.server.toLowerCase().includes(t));
    const dir = sort.desc ? -1 : 1;
    return [...list].sort((a, b) => {
      const x = a[sort.k], y = b[sort.k];
      if (x == null && y == null) return 0;
      if (x == null) return 1;
      if (y == null) return -1;
      return (typeof x === "string" ? x.localeCompare(String(y)) : (x as number) - (y as number)) * dir;
    });
  }, [d.data, q, sort]);
  const all = d.data?.items || [];
  const running = all.filter((c) => c.state === "running");
  const totCpu = running.reduce((a, c) => a + (c.cpu_percent || 0), 0);
  const totMem = running.reduce((a, c) => a + (c.mem_used || 0), 0);
  const problems = all.filter((c) => ["restarting", "dead"].includes(c.state) || (c.state === "exited" && c.exit_code !== 0 && c.exit_code != null)).length;
  const Th = ({ k, children, right }: { k: SortKey; children: string; right?: boolean }) => (
    <th className={cx("whitespace-nowrap px-2 pb-2", right && "text-right")}>
      <button onClick={() => setSort((s) => ({ k, desc: s.k === k ? !s.desc : k !== "name" && k !== "server" }))} className="inline-flex items-center gap-1 uppercase hover:text-ink dark:hover:text-zinc-200">
        {children}{sort.k === k && <span aria-hidden>{sort.desc ? "↓" : "↑"}</span>}
      </button>
    </th>
  );
  return (
    <>
      <PageHeader title="Containers" subtitle="Every Docker and Kubernetes container across your hosts, with live resource usage." />
      <div className="mb-4 grid grid-cols-2 gap-3 lg:grid-cols-4">
        {[
          ["Running", `${running.length}`, `of ${all.length} containers`],
          ["CPU (sum)", fmtValue(totCpu, "%"), "of one core = 100%"],
          ["Memory (sum)", bytes(totMem), "resident, running only"],
          ["Need attention", String(problems), "restarting, dead or failed exit"],
        ].map(([l, v, s], i) => (
          <div key={l} className="rounded-xl border border-zinc-200/80 bg-white p-4 dark:border-zinc-800 dark:bg-zinc-900/70">
            <div className="text-xs font-medium text-zinc-500">{l}</div>
            <div className={cx("mt-1 text-2xl font-semibold tabular-nums", i === 3 && problems > 0 && "text-red-600 dark:text-red-400")}>{v}</div>
            <div className="mt-0.5 text-xs text-zinc-500">{s}</div>
          </div>
        ))}
      </div>
      <Card>
        <div className="mb-3 flex flex-wrap items-center gap-2">
          <div className="relative min-w-[220px] flex-1">
            <Search size={15} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-zinc-500" aria-hidden />
            <Input aria-label="Filter containers" placeholder="Filter by name, image or host…" value={q} onChange={(e) => setQ(e.target.value)} className="min-h-9 pl-9 text-sm" />
          </div>
          <div className="w-44"><Select aria-label="State" value={state} onChange={(e) => setState(e.target.value)} className="min-h-9 text-sm">{STATES.map((s) => <option key={s.v} value={s.v}>{s.l}</option>)}</Select></div>
          <div className="w-48"><Select aria-label="Host" value={serverId} onChange={(e) => setServerId(e.target.value)} className="min-h-9 text-sm">
            <option value="">All hosts</option>
            {(servers.data?.items || []).map((s: any) => <option key={s.id} value={s.id}>{s.name}</option>)}
          </Select></div>
        </div>
        {d.loading && !d.data ? <Spinner /> : d.error ? <ErrorBox error={d.error} retry={d.reload} /> : rows.length === 0 ? (
          <Empty title={all.length ? "No containers match" : "No containers yet"}>{all.length ? "Try another filter." : "Hosts with Docker or Kubernetes list their containers here within a minute of the agent starting."}</Empty>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead><tr className="text-left text-[11px] font-semibold uppercase tracking-wide text-zinc-500">
                <Th k="name">Container</Th><Th k="server">Host</Th><th className="px-2 pb-2">State</th><Th k="cpu_percent">CPU</Th><Th k="mem_used">Memory</Th>
                <Th k="net_rx_rate" right>Net in / out</Th><th className="px-2 pb-2 text-right">Disk r / w</th><Th k="restart_count" right>Restarts</Th>
              </tr></thead>
              <tbody className="divide-y divide-zinc-100 dark:divide-zinc-800">
                {rows.map((c) => {
                  const on = c.state === "running";
                  return (
                    <tr key={c.id} className="hover:bg-zinc-50/60 dark:hover:bg-zinc-800/30">
                      <td className="max-w-[280px] px-2 py-2">
                        <Link href={`/containers/${c.id}`} className="block truncate font-medium hover:underline">{c.name}</Link>
                        <div className="truncate text-xs text-zinc-500">{c.namespace ? `${c.namespace} · ` : ""}{c.image || "—"}</div>
                      </td>
                      <td className="whitespace-nowrap px-2 py-2"><Link href={`/servers/${c.server_id}`} className="hover:underline">{c.server}</Link></td>
                      <td className="whitespace-nowrap px-2 py-2">
                        <Status value={c.state} />
                        <div className="text-xs text-zinc-500">{c.state === "exited" && c.exit_code != null ? `exit ${c.exit_code}${c.exit_code === 137 ? " (killed/OOM)" : ""}` : c.started_at && on ? `up ${ago(c.started_at).replace(" ago", "")}` : ""}</div>
                      </td>
                      <td className="px-2 py-2"><Bar v={on ? Math.min(100, c.cpu_percent ?? 0) : null} label={on ? fmtValue(c.cpu_percent, "%") : "—"} /></td>
                      <td className="px-2 py-2"><Bar v={on ? c.mem_percent : null} label={on ? `${bytes(c.mem_used)}${c.mem_percent != null ? ` · ${pct(c.mem_percent)}` : ""}` : "—"} /></td>
                      <td className="whitespace-nowrap px-2 py-2 text-right text-xs tabular-nums">{on && c.net_rx_rate != null ? `${fmtValue(c.net_rx_rate, "B/s", true)} / ${fmtValue(c.net_tx_rate, "B/s", true)}` : "—"}</td>
                      <td className="whitespace-nowrap px-2 py-2 text-right text-xs tabular-nums">{on && c.blk_read_rate != null ? `${fmtValue(c.blk_read_rate, "B/s", true)} / ${fmtValue(c.blk_write_rate, "B/s", true)}` : "—"}</td>
                      <td className={cx("px-2 py-2 text-right tabular-nums", (c.restart_count || 0) > 0 && "font-semibold text-amber-600 dark:text-amber-400")}>{c.restart_count ?? 0}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </>
  );
}

export default function ContainersPage() {
  return <Suspense><Containers /></Suspense>;
}
