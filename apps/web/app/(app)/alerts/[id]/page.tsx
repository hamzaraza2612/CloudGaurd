"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";
import { Explainer } from "@/components/Explainer";
import { BellOff, Wrench } from "lucide-react";
import { Button, Card, ErrorBox, Notice, PageHeader, Select, Spinner, Status } from "@/components/ui";
import { useSession } from "@/components/session";
import { api } from "@/lib/api";
import { dt } from "@/lib/format";

function untilText(iso: string): string {
  const m = Math.round((new Date(iso).getTime() - Date.now()) / 60000);
  return m <= 0 ? "is going out now" : m < 60 ? `in ${m} min` : `in ${Math.round(m / 60)} h`;
}

const EVENT_LABEL: Record<string, string> = {
  triggered: "Triggered", acknowledged: "Acknowledged", resolved: "Resolved", notified: "Sent to channel", notify_failed: "Channel delivery failed",
  escalated: "Paged", suppressed: "Muted by maintenance window", snoozed: "Snoozed", unsnoozed: "Snooze cancelled",
};

function eventDetail(e: any): string {
  const d = e.data || {};
  if (e.event === "escalated") return `Step ${d.step}${d.round > 1 ? `, round ${d.round}` : ""}: ${(d.paged || []).join(", ") || "nobody reachable"}${d.failed?.length ? ` · failed: ${d.failed.join("; ")}` : ""}`;
  if (e.event === "notified") return `${d.channel} (${d.kind})${d.for === "resolved" ? " · resolved" : ""}`;
  if (e.event === "notify_failed") return `${d.channel}: ${d.error}`;
  if (e.event === "suppressed") return `${d.maintenance}`;
  if (e.event === "snoozed") return `for ${d.minutes} min`;
  if (e.event === "resolved" && d.reason) return d.reason;
  return "";
}
import { useApi } from "@/lib/hooks";

export default function AlertDetail() {
  const { id } = useParams<{ id: string }>();
  const { can, tz } = useSession();
  const { data: a, error, loading, reload } = useApi<any>(`/alerts/${id}`, 20000);
  const [err, setErr] = useState<unknown>(null);
  if (loading) return <Spinner />;
  if (error) return <ErrorBox error={error} retry={reload} />;
  const act = async (x: string, body?: object) => { try { await api(`/alerts/${id}/${x}`, { method: "POST", body }); reload(); } catch (e) { setErr(e); } };
  const snoozed = a.snoozed_until && new Date(a.snoozed_until).getTime() > Date.now();
  return (
    <>
      <PageHeader crumbs={[{ href: "/alerts", label: "Alerts" }, { label: a.title }]} title={a.title}
        actions={<>
          {can("operator") && a.state === "triggered" && <Button onClick={() => act("acknowledge")}>Acknowledge</Button>}
          {can("operator") && a.state !== "resolved" && (snoozed ? <Button variant="secondary" onClick={() => act("snooze", { minutes: 0 })}>Cancel snooze</Button> : (
            <Select aria-label="Snooze" className="!min-h-10 !w-auto text-sm" value="" onChange={(e) => e.target.value && act("snooze", { minutes: Number(e.target.value) })}>
              <option value="">Snooze…</option><option value="30">30 minutes</option><option value="60">1 hour</option><option value="240">4 hours</option><option value="1440">24 hours</option>
            </Select>))}
          {can("operator") && a.state !== "resolved" && <Button variant="secondary" onClick={() => act("resolve")}>Resolve</Button>}
        </>} />
      <ErrorBox error={err} />
      {a.suppressed && <Notice tone="amber"><Wrench size={14} className="mr-1 inline" aria-hidden />Raised during a maintenance window, so nobody was notified or paged.</Notice>}
      {snoozed && a.state !== "resolved" && <Notice tone="amber"><BellOff size={14} className="mr-1 inline" aria-hidden />Snoozed until {dt(a.snoozed_until, tz)}. Paging resumes then if it is still open.</Notice>}
      {a.state === "triggered" && a.next_escalation_at && !snoozed && <Notice>Next page {untilText(a.next_escalation_at)} unless someone acknowledges.</Notice>}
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
            {a.events.map((e: any, i: number) => (
              <li key={i}><span className="font-medium">{EVENT_LABEL[e.event] || e.event}</span>{e.actor ? ` by ${e.actor}` : ""}
                {eventDetail(e) && <span className="block text-xs text-zinc-600 dark:text-zinc-400">{eventDetail(e)}</span>}
                <span className="block text-xs text-zinc-500">{dt(e.created_at, tz)}</span></li>
            ))}
          </ol>
        </Card>
      </div>
      <div className="mt-4"><Explainer alertId={id} tz={tz} canRunAi={can("operator")} /></div>
    </>
  );
}
