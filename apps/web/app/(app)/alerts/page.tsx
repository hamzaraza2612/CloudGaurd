"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import { Button, Card, Empty, ErrorBox, LinkButton, PageHeader, Select, Spinner, Status, Table } from "@/components/ui";
import { useSession } from "@/components/session";
import { api } from "@/lib/api";
import { dt } from "@/lib/format";
import { useApi } from "@/lib/hooks";

function Alerts() {
  const { can, tz } = useSession();
  const serverId = useSearchParams().get("server_id");
  const [state, setState] = useState("open");
  const { data, error, loading, reload } = useApi<any>(`/alerts?state=${state}${serverId ? `&server_id=${serverId}` : ""}&limit=100`, 20000);
  const [err, setErr] = useState<unknown>(null);
  const act = async (id: string, a: string) => { try { await api(`/alerts/${id}/${a}`, { method: "POST" }); reload(); } catch (e) { setErr(e); } };
  return (
    <>
      <PageHeader title="Alerts" actions={<LinkButton href="/alerts/rules" variant="secondary">Alert rules</LinkButton>} />
      <div className="mb-3 flex items-end gap-2">
        <label className="grid gap-1 text-sm"><span className="font-medium">Show</span>
          <Select id="alert-state" value={state} onChange={(e) => setState(e.target.value)}>
            <option value="open">Open</option><option value="triggered">Triggered</option><option value="acknowledged">Acknowledged</option><option value="resolved">Resolved</option><option value="all">All</option>
          </Select>
        </label>
        {serverId && <Link className="mb-2 text-sm text-brand" href="/alerts">Clear server filter</Link>}
      </div>
      <ErrorBox error={err} />
      {loading ? <Spinner /> : error ? <ErrorBox error={error} retry={reload} /> : data.items.length === 0 ? (
        <Empty title={state === "open" ? "No open alerts" : "No alerts"}>Alerts are created when a rule&apos;s condition stays true for its configured duration.</Empty>
      ) : (
        <Card>
          <Table head={["Severity", "Alert", "Server", "Triggered", "State", ""]}>
            {data.items.map((a: any) => (
              <tr key={a.id}>
                <td><Status value={a.severity} /></td>
                <td><Link className="font-medium hover:underline" href={`/alerts/${a.id}`}>{a.title}</Link></td>
                <td>{a.server_id ? <Link className="hover:underline" href={`/servers/${a.server_id}`}>{a.server_name}</Link> : "—"}</td>
                <td className="whitespace-nowrap text-zinc-500">{dt(a.triggered_at, tz)}</td>
                <td><Status value={a.state} />{a.acknowledged_by && <div className="text-xs text-zinc-500">by {a.acknowledged_by}</div>}</td>
                <td className="whitespace-nowrap">{can("operator") && a.state === "triggered" && <Button variant="secondary" onClick={() => act(a.id, "acknowledge")}>Acknowledge</Button>} {can("operator") && a.state !== "resolved" && <Button variant="ghost" onClick={() => act(a.id, "resolve")}>Resolve</Button>}</td>
              </tr>
            ))}
          </Table>
        </Card>
      )}
    </>
  );
}

export default function Page() {
  return <Suspense><Alerts /></Suspense>;
}
