"use client";

import { useState } from "react";
import { Wrench } from "lucide-react";
import { useSession } from "@/components/session";
import { Button, Card, Confirm, Empty, ErrorBox, Field, Input, Notice, PageHeader, Pill, Select, Spinner, Table } from "@/components/ui";
import { api } from "@/lib/api";
import { dt } from "@/lib/format";
import { useApi } from "@/lib/hooks";

const QUICK = [{ m: 30, l: "30 min" }, { m: 60, l: "1 hour" }, { m: 120, l: "2 hours" }, { m: 240, l: "4 hours" }, { m: 480, l: "8 hours" }];

export default function Maintenance() {
  const { can, tz } = useSession();
  const [all, setAll] = useState(false);
  const w = useApi<any>(`/maintenance-windows?include_ended=${all}`, 30000);
  const servers = useApi<any>("/servers");
  const monitors = useApi<any>("/monitors");
  const [when, setWhen] = useState<"now" | "later">("now");
  const [scope, setScope] = useState<"all" | "server" | "monitor" | "service">("all");
  const [err, setErr] = useState<unknown>(null);
  const [ok, setOk] = useState("");
  const [del, setDel] = useState<any>(null);
  const op = can("operator");
  const items: any[] = w.data?.items || [];
  const active = items.filter((x) => x.state === "active");
  return (
    <>
      <PageHeader title="Maintenance windows" subtitle="Planned work: alerts are still recorded, but nobody is notified or paged until the window ends." />
      <ErrorBox error={err} />{ok && <Notice>{ok}</Notice>}
      {active.length > 0 && (
        <div className="mb-4 flex items-start gap-3 rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 dark:border-amber-900/60 dark:bg-amber-950/30">
          <Wrench size={18} className="mt-0.5 text-amber-600" aria-hidden />
          <div className="text-sm"><div className="font-semibold">Maintenance in progress</div>
            {active.map((x) => <div key={x.id} className="text-zinc-700 dark:text-zinc-300">{x.name} · {x.scope} · until {dt(x.ends_at, tz, { dateStyle: "medium", timeStyle: "short" })}</div>)}</div>
        </div>
      )}
      {op && (
        <Card className="mb-4" title="Start or schedule a window">
          <form className="grid gap-3 md:grid-cols-3" onSubmit={async (e) => {
            e.preventDefault();
            const f = new FormData(e.currentTarget);
            const body: any = { name: f.get("name"), reason: f.get("reason") || null };
            if (scope === "server") body.server_id = f.get("server");
            if (scope === "monitor") body.monitor_id = f.get("monitor");
            if (scope === "service") body.service = String(f.get("service") || "").trim();
            if (when === "now") body.duration_minutes = Number(f.get("duration"));
            else { body.starts_at = new Date(String(f.get("start"))).toISOString(); body.ends_at = new Date(String(f.get("end"))).toISOString(); }
            setErr(null); setOk("");
            try { await api("/maintenance-windows", { method: "POST", body }); (e.target as HTMLFormElement).reset(); setOk("Maintenance window saved."); w.reload(); } catch (x) { setErr(x); }
          }}>
            <Field label="Name"><Input name="name" required maxLength={120} placeholder="Database upgrade" /></Field>
            <Field label="Covers">
              <Select value={scope} onChange={(e) => setScope(e.target.value as any)}>
                <option value="all">Everything</option><option value="server">One host</option><option value="monitor">One uptime check</option><option value="service">One APM service</option>
              </Select>
            </Field>
            {scope === "server" && <Field label="Host"><Select name="server" required>{(servers.data?.items || []).map((s: any) => <option key={s.id} value={s.id}>{s.name}</option>)}</Select></Field>}
            {scope === "monitor" && <Field label="Check"><Select name="monitor" required>{(monitors.data?.items || []).map((m: any) => <option key={m.id} value={m.id}>{m.name}</option>)}</Select></Field>}
            {scope === "service" && <Field label="Service"><Input name="service" required maxLength={120} placeholder="checkout-api" /></Field>}
            {scope === "all" && <div className="hidden md:block" />}
            <Field label="When"><Select value={when} onChange={(e) => setWhen(e.target.value as any)}><option value="now">Starting now</option><option value="later">Schedule for later</option></Select></Field>
            {when === "now" ? (
              <Field label="For"><Select name="duration" defaultValue="60">{QUICK.map((q) => <option key={q.m} value={q.m}>{q.l}</option>)}</Select></Field>
            ) : <>
              <Field label="Starts"><Input name="start" type="datetime-local" required /></Field>
              <Field label="Ends"><Input name="end" type="datetime-local" required /></Field>
            </>}
            <Field label="Reason (optional)"><Input name="reason" maxLength={500} placeholder="Kernel patching, reboot expected" /></Field>
            <div className="md:col-span-3"><Button type="submit">{when === "now" ? "Start maintenance" : "Schedule"}</Button></div>
          </form>
        </Card>
      )}
      <Card title="Windows" actions={<label className="flex items-center gap-2 text-xs text-zinc-500"><input type="checkbox" checked={all} onChange={(e) => setAll(e.target.checked)} className="h-3.5 w-3.5" />Show older</label>}>
        {w.loading ? <Spinner /> : w.error ? <ErrorBox error={w.error} retry={w.reload} /> : items.length === 0 ? (
          <Empty title="No maintenance planned">Start a window before patching or rebooting so the team is not paged for expected downtime.</Empty>
        ) : (
          <Table head={["Name", "Covers", "Starts", "Ends", "State", ""]}>
            {items.map((x) => (
              <tr key={x.id}>
                <td><div className="font-medium">{x.name}</div>{x.reason && <div className="text-xs text-zinc-500">{x.reason}</div>}</td>
                <td>{x.scope}</td>
                <td className="whitespace-nowrap">{dt(x.starts_at, tz, { dateStyle: "medium", timeStyle: "short" })}</td>
                <td className="whitespace-nowrap">{dt(x.ends_at, tz, { dateStyle: "medium", timeStyle: "short" })}</td>
                <td><Pill tone={x.state === "active" ? "amber" : x.state === "scheduled" ? "green" : "zinc"}>{x.state}</Pill></td>
                <td className="whitespace-nowrap text-right">{op && x.state !== "ended" && <>
                  {x.state === "active" && <Button variant="ghost" className="min-h-8" onClick={async () => { try { await api(`/maintenance-windows/${x.id}/end`, { method: "POST" }); w.reload(); } catch (e) { setErr(e); } }}>End now</Button>}
                  <Button variant="ghost" className="min-h-8" onClick={() => setDel(x)}>Delete</Button></>}</td>
              </tr>
            ))}
          </Table>
        )}
      </Card>
      <Confirm open={!!del} title={`Delete “${del?.name}”?`} body="Alerts are no longer muted by it." confirmLabel="Delete" onClose={() => setDel(null)}
        onConfirm={async () => { await api(`/maintenance-windows/${del.id}`, { method: "DELETE" }); w.reload(); }} />
    </>
  );
}
