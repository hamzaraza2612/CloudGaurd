"use client";

import { useState } from "react";
import { Button, Card, ErrorBox, PageHeader, Select, Spinner, Table } from "@/components/ui";
import { useSession } from "@/components/session";
import { api } from "@/lib/api";
import { dt } from "@/lib/format";
import { useApi } from "@/lib/hooks";

export default function Admin() {
  const { me, tz } = useSession();
  const orgs = useApi<any>(me?.user.is_platform_admin ? "/admin/organizations" : null);
  const jobs = useApi<any>(me?.user.is_platform_admin ? "/admin/jobs" : null);
  const plans = useApi<any>("/billing/plans");
  const [err, setErr] = useState<unknown>(null);
  if (!me?.user.is_platform_admin) return <ErrorBox error="Not found" />;
  const act = async (fn: () => Promise<any>) => { setErr(null); try { await fn(); orgs.reload(); } catch (e) { setErr(e); } };
  return (
    <>
      <PageHeader title="Platform admin" subtitle="Every action on this page is recorded in the audit log." />
      <ErrorBox error={err} />
      <Card className="mb-4" title="Organizations">
        {orgs.loading ? <Spinner /> : orgs.error ? <ErrorBox error={orgs.error} /> : (
          <Table head={["Name", "Created", "Servers", "Plan", "Status", ""]}>
            {orgs.data.items.map((o: any) => (
              <tr key={o.id}>
                <td className="font-medium">{o.name}<div className="font-mono text-xs text-zinc-500">{o.id}</div></td>
                <td className="whitespace-nowrap">{dt(o.created_at, tz, { timeStyle: undefined })}</td>
                <td>{o.servers}</td>
                <td><Select aria-label="Plan" value={o.plan || ""} onChange={(e) => act(() => api(`/admin/organizations/${o.id}/plan/${e.target.value}`, { method: "POST" }))} className="max-w-40">{plans.data?.items.map((p: any) => <option key={p.code} value={p.code}>{p.name}</option>)}</Select></td>
                <td>{o.suspended ? "suspended" : o.status}</td>
                <td><Button variant="ghost" onClick={() => act(() => api(`/admin/organizations/${o.id}/suspend?suspended=${!o.suspended}`, { method: "POST" }))}>{o.suspended ? "Unsuspend" : "Suspend"}</Button></td>
              </tr>
            ))}
          </Table>
        )}
      </Card>
      <Card title="Background jobs (last 48 hours)">
        {jobs.loading ? <Spinner /> : (
          <Table head={["Job", "Status", "Started", "Details"]}>
            {(jobs.data?.items || []).slice(0, 50).map((j: any, i: number) => <tr key={i}><td className="font-mono text-xs">{j.name}</td><td className={j.status === "failed" ? "text-red-600" : ""}>{j.status}</td><td className="whitespace-nowrap">{dt(j.started_at, tz)}</td><td className="max-w-md truncate font-mono text-xs">{JSON.stringify(j.details || j.error)}</td></tr>)}
          </Table>
        )}
      </Card>
    </>
  );
}
