"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { useSession } from "@/components/session";
import { Button, Card, Empty, ErrorBox, Field, Input, PageHeader, Spinner, Table } from "@/components/ui";
import { api } from "@/lib/api";
import { ago } from "@/lib/format";
import { useApi } from "@/lib/hooks";

const STARTERS: Record<string, { name: string; description: string; widgets: any[] }> = {
  apm: { name: "Application overview", description: "Throughput, latency and errors for every service", widgets: [
    { id: "rpm", title: "Requests by service", query: "SELECT count(*) FROM Transaction FACET service TIMESERIES", viz: "area", x: 0, y: 0, w: 6, h: 4 },
    { id: "p95", title: "p95 latency by service", query: "SELECT percentile(duration, 95) FROM Transaction FACET service TIMESERIES", viz: "line", x: 6, y: 0, w: 6, h: 4 },
    { id: "err", title: "Errors by service", query: "SELECT count(*) FROM Transaction WHERE error = true FACET service", viz: "bar", x: 0, y: 4, w: 6, h: 4 },
    { id: "slow", title: "Slowest endpoints", query: "SELECT avg(duration), count(*) FROM Transaction FACET name LIMIT 10", viz: "table", x: 6, y: 4, w: 6, h: 4 },
  ] },
  infra: { name: "Infrastructure overview", description: "CPU, memory and disk across servers", widgets: [
    { id: "cpu", title: "CPU by server", query: "SELECT avg(cpu) FROM HostSample FACET server TIMESERIES", viz: "line", x: 0, y: 0, w: 6, h: 4 },
    { id: "mem", title: "Memory by server", query: "SELECT avg(memory) FROM HostSample FACET server TIMESERIES", viz: "line", x: 6, y: 0, w: 6, h: 4 },
    { id: "disk", title: "Fullest disk by server", query: "SELECT max(disk) FROM HostSample FACET server", viz: "bar", x: 0, y: 4, w: 6, h: 4 },
    { id: "logs", title: "Error log lines by source", query: "SELECT count(*) FROM Log WHERE level = 'error' FACET source", viz: "pie", x: 6, y: 4, w: 6, h: 4 },
  ] },
};

export default function Dashboards() {
  const { can } = useSession();
  const router = useRouter();
  const d = useApi<any>("/dashboards");
  const [name, setName] = useState("");
  const [err, setErr] = useState<unknown>(null);
  const create = async (body: any) => {
    setErr(null);
    try { const r = await api<any>("/dashboards", { method: "POST", body }); router.push(`/dashboards/${r.id}`); } catch (e) { setErr(e); }
  };
  return (
    <>
      <PageHeader title="Dashboards" subtitle="Your own charts built from CGQL queries. Every widget follows the global time range unless its query sets SINCE." />
      <ErrorBox error={err} />
      {can("operator") && (
        <Card className="mb-4" title="New dashboard">
          <form className="flex flex-wrap items-end gap-2" onSubmit={(e) => { e.preventDefault(); if (name.trim()) create({ name: name.trim(), widgets: [] }); }}>
            <Field label="Name"><Input value={name} maxLength={120} onChange={(e) => setName(e.target.value)} placeholder="Checkout team" /></Field>
            <Button type="submit" disabled={!name.trim()}>Create empty</Button>
            <span className="px-2 text-sm text-zinc-500">or start from</span>
            {Object.entries(STARTERS).map(([k, s]) => <Button key={k} type="button" variant="secondary" onClick={() => create(s)}>{s.name}</Button>)}
          </form>
        </Card>
      )}
      {d.loading ? <Spinner /> : d.error ? <ErrorBox error={d.error} retry={d.reload} /> : d.data.items.length === 0 ? (
        <Empty title="No dashboards yet">Create one above, or open Query, run a query and add it to a dashboard.</Empty>
      ) : (
        <Card>
          <Table head={["Name", "Widgets", "Updated"]}>
            {d.data.items.map((x: any) => (
              <tr key={x.id}><td><Link className="font-medium text-brand hover:underline" href={`/dashboards/${x.id}`}>{x.name}</Link>{x.description && <div className="text-xs text-zinc-500">{x.description}</div>}</td>
                <td className="tabular-nums">{x.widget_count}</td><td className="text-zinc-500">{ago(x.updated_at || x.created_at)}</td></tr>
            ))}
          </Table>
        </Card>
      )}
    </>
  );
}
