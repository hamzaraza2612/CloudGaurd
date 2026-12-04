"use client";

import { useState } from "react";
import { Button, Card, Confirm, ErrorBox, Field, Input, PageHeader, Select, Spinner, Table } from "@/components/ui";
import { useSession } from "@/components/session";
import { api } from "@/lib/api";
import { useApi } from "@/lib/hooks";

const METRICS: Record<string, string> = {
  server_offline: "Server offline", cpu_percent: "CPU above %", mem_percent: "Memory above %", disk_percent: "Disk usage above %",
  container_unhealthy: "Container stopped with error / restarting", monitor_down: "Website or endpoint down", ssl_expiry: "TLS certificate expiring",
  service_down: "Database / cache / web server down", apm_error_rate: "App error rate above %", apm_p95_ms: "App p95 latency above ms",
};
const UNIT: Record<string, string> = { cpu_percent: "%", mem_percent: "%", disk_percent: "%", apm_error_rate: "%", apm_p95_ms: " ms" };
const SERVER_SCOPED = ["server_offline", "cpu_percent", "mem_percent", "disk_percent", "container_unhealthy", "service_down"];

export default function Rules() {
  const { can } = useSession();
  const rules = useApi<any>("/alert-rules");
  const servers = useApi<any>("/servers");
  const [metric, setMetric] = useState("cpu_percent");
  const [err, setErr] = useState<unknown>(null);
  const [del, setDel] = useState<any>(null);
  const admin = can("admin");
  const name = (id: string | null) => (id ? servers.data?.items.find((s: any) => s.id === id)?.name || "server" : "All servers");
  const needsThreshold = metric in UNIT;
  const apm = metric.startsWith("apm_");
  return (
    <>
      <PageHeader crumbs={[{ href: "/alerts", label: "Alerts" }, { label: "Rules" }]} title="Alert rules" subtitle="Rules are evaluated every minute. A repeated condition updates the open alert instead of creating a new one." />
      <ErrorBox error={err} />
      {rules.loading ? <Spinner /> : rules.error ? <ErrorBox error={rules.error} retry={rules.reload} /> : (
        <Card className="mb-4">
          <Table head={["Name", "Condition", "For", "Severity", "Scope", "Email", "Enabled", ""]}>
            {rules.data.items.map((r: any) => (
              <tr key={r.id}>
                <td className="font-medium">{r.name}</td>
                <td>{METRICS[r.metric] || r.metric}{r.threshold != null && (UNIT[r.metric] || r.metric === "ssl_expiry") ? ` ${r.threshold}${UNIT[r.metric] || " days"}` : ""}</td>
                <td className="whitespace-nowrap">{r.duration_seconds ? `${Math.round(r.duration_seconds / 60)} min` : "immediately"}</td>
                <td className="capitalize">{r.severity}</td>
                <td>{r.service ? `Service ${r.service}` : SERVER_SCOPED.includes(r.metric) ? name(r.server_id) : r.metric.startsWith("apm_") ? "All services" : "All monitors"}</td>
                <td>{r.notify_email ? "Yes" : "No"}</td>
                <td><input type="checkbox" aria-label="Enabled" disabled={!admin} checked={r.enabled} onChange={async (e) => { try { await api(`/alert-rules/${r.id}`, { method: "PATCH", body: { enabled: e.target.checked } }); rules.reload(); } catch (x) { setErr(x); } }} className="h-4 w-4" /></td>
                <td>{admin && <Button variant="ghost" onClick={() => setDel(r)}>Delete</Button>}</td>
              </tr>
            ))}
          </Table>
        </Card>
      )}
      {admin && (
        <Card title="New rule">
          <form className="grid gap-3 md:grid-cols-3" onSubmit={async (e) => {
            e.preventDefault();
            const f = new FormData(e.currentTarget);
            setErr(null);
            try {
              await api("/alert-rules", { method: "POST", body: {
                name: f.get("name"), metric, threshold: needsThreshold ? Number(f.get("threshold")) : null, duration_seconds: Number(f.get("minutes")) * 60,
                severity: f.get("severity"), server_id: SERVER_SCOPED.includes(metric) ? f.get("server") || null : null,
                service: apm ? String(f.get("service") || "").trim() || null : null, notify_email: f.get("email") === "on",
              } });
              (e.target as HTMLFormElement).reset();
              rules.reload();
            } catch (x) { setErr(x); }
          }}>
            <Field label="Name"><Input id="rule-name" name="name" required maxLength={120} /></Field>
            <Field label="Condition"><Select id="rule-metric" value={metric} onChange={(e) => setMetric(e.target.value)}>{Object.entries(METRICS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</Select></Field>
            {needsThreshold && <Field label={`Threshold (${UNIT[metric].trim()})`}><Input key={metric} id="rule-threshold" name="threshold" type="number" min={metric === "apm_p95_ms" ? 1 : 0.1} max={metric === "apm_p95_ms" ? 600000 : 100} step="any" defaultValue={metric === "apm_p95_ms" ? 1000 : metric === "apm_error_rate" ? 5 : 85} required /></Field>}
            <Field label="For at least (minutes)" hint={metric === "server_offline" ? "Added to the offline detection time." : undefined}><Input id="rule-minutes" name="minutes" type="number" min={0} max={1440} defaultValue={5} required /></Field>
            <Field label="Severity"><Select id="rule-sev" name="severity" defaultValue="warning"><option value="info">Info</option><option value="warning">Warning</option><option value="critical">Critical</option></Select></Field>
            {SERVER_SCOPED.includes(metric) && <Field label="Server"><Select id="rule-server" name="server" defaultValue=""><option value="">All servers</option>{servers.data?.items.map((s: any) => <option key={s.id} value={s.id}>{s.name}</option>)}</Select></Field>}
            {apm && <Field label="Service (optional)" hint="Empty means every service."><Input name="service" maxLength={120} placeholder="checkout-api" /></Field>}
            <label className="flex items-center gap-2 text-sm"><input type="checkbox" name="email" defaultChecked className="h-4 w-4" /> Email verified members (when email is configured)</label>
            <div className="md:col-span-3"><Button type="submit">Create rule</Button></div>
          </form>
        </Card>
      )}
      <Confirm open={!!del} title="Delete alert rule?" body={`"${del?.name}" will stop being evaluated. Existing alerts stay in history.`} confirmLabel="Delete" onClose={() => setDel(null)} onConfirm={async () => { await api(`/alert-rules/${del.id}`, { method: "DELETE" }); rules.reload(); }} />
    </>
  );
}
