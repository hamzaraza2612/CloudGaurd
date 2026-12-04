"use client";

import { useState } from "react";
import { Button, Card, ErrorBox, Field, Input, Notice, PageHeader, Spinner, Table } from "@/components/ui";
import { useSession } from "@/components/session";
import { api } from "@/lib/api";
import { dt } from "@/lib/format";
import { useApi } from "@/lib/hooks";

export default function Settings() {
  const { can, tz, reload: reloadMe } = useSession();
  const org = useApi<any>("/organizations/current");
  const audit = useApi<any>(can("admin") ? "/audit-logs?limit=50" : null);
  const [err, setErr] = useState<unknown>(null);
  const [ok, setOk] = useState<string | null>(null);
  if (org.loading) return <Spinner />;
  if (org.error) return <ErrorBox error={org.error} retry={org.reload} />;
  const o = org.data;
  const save = async (body: object, m: string) => { setErr(null); setOk(null); try { await api("/organizations/current", { method: "PATCH", body }); await org.reload(); await reloadMe(); setOk(m); } catch (e) { setErr(e); } };
  return (
    <>
      <PageHeader title="Organization settings" />
      <ErrorBox error={err} />{ok && <Notice>{ok}</Notice>}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <Card title="General">
          <form method="post" className="grid gap-3" onSubmit={(e) => { e.preventDefault(); save({ name: new FormData(e.currentTarget).get("name") }, "Saved."); }}>
            <Field label="Organization name"><Input id="org-name" name="name" defaultValue={o.name} disabled={!can("admin")} minLength={2} maxLength={120} required /></Field>
            {can("admin") && <div><Button type="submit">Save</Button></div>}
          </form>
          <p className="mt-3 text-xs text-zinc-500">Organization ID: <code>{o.id}</code></p>
        </Card>
        <Card title="Container logs">
          <p className="text-sm">Collection is <b>{o.log_collection_enabled ? "enabled" : "disabled"}</b> for all servers in this organization. Each server can also be switched off on its page.</p>
          <p className="mt-2 text-sm text-zinc-500">Retention is fixed at 7 UTC calendar days. Application logs can contain secrets or personal data; keep them out of your logs where you can.</p>
          {can("admin") && <Button className="mt-3" variant="secondary" onClick={() => save({ log_collection_enabled: !o.log_collection_enabled }, "Log collection updated.")}>{o.log_collection_enabled ? "Disable log collection" : "Enable log collection"}</Button>}
        </Card>
      </div>
      {can("admin") && (
        <Card className="mt-4" title="Audit log">
          {audit.loading ? <Spinner /> : audit.error ? <ErrorBox error={audit.error} /> : (
            <Table head={["When", "Action", "Actor", "Resource", "IP"]}>
              {audit.data.items.map((a: any) => <tr key={a.id}><td className="whitespace-nowrap text-zinc-500">{dt(a.created_at, tz)}</td><td className="font-mono text-xs">{a.action}</td><td>{a.actor || a.actor_type}</td><td className="text-xs">{a.resource_type ? `${a.resource_type} ${a.resource_id?.slice(0, 8) ?? ""}` : "—"}</td><td className="text-xs">{a.ip || "—"}</td></tr>)}
            </Table>
          )}
        </Card>
      )}
    </>
  );
}
