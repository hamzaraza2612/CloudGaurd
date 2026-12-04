"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";
import { Button, Card, ErrorBox, PageHeader, Spinner, Stat, Status } from "@/components/ui";
import { LogLines } from "@/components/LogLines";
import { useSession } from "@/components/session";
import { api } from "@/lib/api";
import { ago, dt } from "@/lib/format";
import { useApi } from "@/lib/hooks";

export default function ErrorDetail() {
  const { id } = useParams<{ id: string }>();
  const { can, tz } = useSession();
  const e = useApi<any>(`/apm/errors/${id}`);
  const [err, setErr] = useState<unknown>(null);
  if (e.loading) return <Spinner />;
  if (e.error) return <ErrorBox error={e.error} retry={e.reload} />;
  const x = e.data;
  const set = async (status: string) => { setErr(null); try { await api(`/apm/errors/${id}`, { method: "PATCH", body: { status } }); e.reload(); } catch (y) { setErr(y); } };
  const maxH = Math.max(1, ...x.hourly.map((h: any) => h.count));
  return (
    <>
      <PageHeader crumbs={[{ href: "/errors", label: "Errors" }, { label: x.exc_type }]} title={<span className="font-mono">{x.exc_type}</span>} subtitle={x.message}
        actions={can("operator") && <>
          {x.status !== "resolved" && <Button onClick={() => set("resolved")}>Mark resolved</Button>}
          {x.status !== "ignored" && <Button variant="secondary" onClick={() => set("ignored")}>Ignore</Button>}
          {x.status !== "open" && <Button variant="secondary" onClick={() => set("open")}>Reopen</Button>}
        </>} />
      <ErrorBox error={err} />
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <Stat label="Status" value={<Status value={x.status === "open" ? "critical" : x.status === "resolved" ? "resolved" : "disabled"} label={x.status} />} />
        <Stat label="Events" value={x.count.toLocaleString()} />
        <Stat label="Last seen" value={ago(x.last_seen_at)} sub={dt(x.last_seen_at, tz)} />
        <Stat label="First seen" value={ago(x.first_seen_at)} sub={dt(x.first_seen_at, tz)} />
      </div>
      <Card className="mt-4" title="Occurrences, last 7 days (hourly)">
        {x.hourly.length === 0 ? <p className="text-sm text-zinc-500">No occurrences in the last 7 days.</p> : (
          <div className="flex h-24 items-end gap-px">
            {x.hourly.map((h: any) => <div key={h.t} title={`${dt(h.t, tz)}: ${h.count}`} className="flex-1 rounded-t-sm bg-red-500" style={{ height: `${Math.max(4, (h.count / maxH) * 100)}%` }} />)}
          </div>
        )}
      </Card>
      <div className="mt-4 grid grid-cols-1 gap-4 lg:grid-cols-[minmax(0,1fr)_300px]">
        <Card title="Stack trace">
          {x.stacktrace ? <pre className="max-h-[480px] overflow-auto whitespace-pre font-mono text-xs leading-5">{x.stacktrace}</pre> : <p className="text-sm text-zinc-500">The app did not send a stack trace.</p>}
        </Card>
        <Card title="Context">
          <dl className="grid gap-2 text-sm">
            <div><dt className="text-zinc-500">Service</dt><dd><Link className="text-brand hover:underline" href={`/apm/${encodeURIComponent(x.service)}`}>{x.service}</Link></dd></div>
            <div><dt className="text-zinc-500">Route</dt><dd className="font-mono text-xs">{x.route || "—"}</dd></div>
            <div><dt className="text-zinc-500">Latest trace</dt><dd>{x.last_trace_id ? <Link className="font-mono text-xs text-brand hover:underline" href={`/traces/${x.last_trace_id}`}>{x.last_trace_id}</Link> : "—"}</dd></div>
            {x.resolved_at && <div><dt className="text-zinc-500">Resolved</dt><dd>{dt(x.resolved_at, tz)}</dd></div>}
          </dl>
        </Card>
      </div>
      <Card className="mt-4" title="Logs from the latest trace"><LogLines logs={x.logs || []} tz={tz} /></Card>
    </>
  );
}
