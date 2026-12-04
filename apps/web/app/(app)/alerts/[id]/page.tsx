"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";
import { Explainer } from "@/components/Explainer";
import { Button, Card, ErrorBox, PageHeader, Spinner, Status } from "@/components/ui";
import { useSession } from "@/components/session";
import { api } from "@/lib/api";
import { dt } from "@/lib/format";
import { useApi } from "@/lib/hooks";

export default function AlertDetail() {
  const { id } = useParams<{ id: string }>();
  const { can, tz } = useSession();
  const { data: a, error, loading, reload } = useApi<any>(`/alerts/${id}`, 20000);
  const [err, setErr] = useState<unknown>(null);
  if (loading) return <Spinner />;
  if (error) return <ErrorBox error={error} retry={reload} />;
  const act = async (x: string) => { try { await api(`/alerts/${id}/${x}`, { method: "POST" }); reload(); } catch (e) { setErr(e); } };
  return (
    <>
      <PageHeader crumbs={[{ href: "/alerts", label: "Alerts" }, { label: a.title }]} title={a.title}
        actions={<>{can("operator") && a.state === "triggered" && <Button onClick={() => act("acknowledge")}>Acknowledge</Button>}{can("operator") && a.state !== "resolved" && <Button variant="secondary" onClick={() => act("resolve")}>Resolve</Button>}</>} />
      <ErrorBox error={err} />
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <Card title="Details">
          <dl className="grid grid-cols-[max-content_minmax(0,1fr)] gap-x-4 gap-y-1.5 text-sm">
            <dt className="text-zinc-500">State</dt><dd><Status value={a.state} /></dd>
            <dt className="text-zinc-500">Severity</dt><dd><Status value={a.severity} /></dd>
            <dt className="text-zinc-500">Server</dt><dd>{a.server_id ? <Link className="text-brand hover:underline" href={`/servers/${a.server_id}`}>{a.server_name}</Link> : "—"}</dd>
            {a.monitor_id && <><dt className="text-zinc-500">Monitor</dt><dd><Link className="text-brand hover:underline" href={`/uptime/${a.monitor_id}`}>Open monitor</Link></dd></>}
            {a.service && <><dt className="text-zinc-500">Service</dt><dd><Link className="text-brand hover:underline" href={`/apm/${encodeURIComponent(a.service)}`}>{a.service}</Link></dd></>}
            <dt className="text-zinc-500">Value / threshold</dt><dd>{a.value ?? "—"} / {a.threshold ?? "—"}</dd>
            <dt className="text-zinc-500">Triggered</dt><dd>{dt(a.triggered_at, tz)}</dd>
            <dt className="text-zinc-500">Acknowledged</dt><dd>{a.acknowledged_at ? `${dt(a.acknowledged_at, tz)} by ${a.acknowledged_by}` : "—"}</dd>
            <dt className="text-zinc-500">Resolved</dt><dd>{a.resolved_at ? `${dt(a.resolved_at, tz)} ${a.resolve_reason === "auto" ? "(condition cleared)" : `by ${a.resolved_by}`}` : "—"}</dd>
          </dl>
        </Card>
        <Card title="History">
          <ol className="grid gap-2 text-sm">
            {a.events.map((e: any, i: number) => <li key={i}><span className="font-medium capitalize">{e.event}</span>{e.actor ? ` by ${e.actor}` : ""}<span className="block text-xs text-zinc-500">{dt(e.created_at, tz)}</span></li>)}
          </ol>
        </Card>
      </div>
      <div className="mt-4"><Explainer alertId={id} tz={tz} canRunAi={can("operator")} /></div>
    </>
  );
}
