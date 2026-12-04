"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import { Button, Card, Empty, ErrorBox, LinkButton, PageHeader, Spinner, Table } from "@/components/ui";
import { useSession } from "@/components/session";
import { ago, dt } from "@/lib/format";
import { useApi } from "@/lib/hooks";

function Inbox() {
  const { tz } = useSession();
  const sp = useSearchParams();
  const service = sp.get("service") || "";
  const [status, setStatus] = useState("open");
  const e = useApi<any>(`/apm/errors?status=${status}${service ? `&service=${encodeURIComponent(service)}` : ""}`, 30000);
  return (
    <>
      <PageHeader title="Errors inbox" subtitle={service ? `Exceptions from ${service}` : "Exceptions from your apps, grouped so the same bug shows once. A resolved error that happens again is reopened."}
        actions={service ? <LinkButton variant="secondary" href="/errors">All services</LinkButton> : undefined} />
      <div className="mb-3 flex gap-1" role="group" aria-label="Status">
        {["open", "resolved", "ignored", "all"].map((s) => <Button key={s} variant={s === status ? "primary" : "ghost"} className="min-h-8 px-3 capitalize" onClick={() => setStatus(s)}>{s}</Button>)}
      </div>
      {e.loading ? <Spinner /> : e.error ? <ErrorBox error={e.error} retry={e.reload} /> : e.data.items.length === 0 ? (
        <Empty title={status === "open" ? "No open errors" : "Nothing here"}>{status === "open" ? "Exceptions recorded on your app's traces show up here." : undefined}</Empty>
      ) : (
        <Card>
          <Table head={["Error", "Service", "Route", "Events", "Last seen", "First seen"]}>
            {e.data.items.map((x: any) => (
              <tr key={x.id}>
                <td className="max-w-[420px]"><Link href={`/errors/${x.id}`} className="hover:underline"><span className="font-mono text-sm font-semibold text-red-600">{x.exc_type}</span><span className="block truncate text-sm">{x.message || "(no message)"}</span></Link></td>
                <td>{x.service}</td>
                <td className="font-mono text-xs">{x.route || "—"}</td>
                <td className="tabular-nums">{x.count.toLocaleString()}</td>
                <td className="whitespace-nowrap" title={dt(x.last_seen_at, tz)}>{ago(x.last_seen_at)}</td>
                <td className="whitespace-nowrap text-zinc-500" title={dt(x.first_seen_at, tz)}>{ago(x.first_seen_at)}</td>
              </tr>
            ))}
          </Table>
        </Card>
      )}
    </>
  );
}

export default function Errors() {
  return <Suspense fallback={<Spinner />}><Inbox /></Suspense>;
}
