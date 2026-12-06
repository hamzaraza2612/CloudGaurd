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
  anomaly: "Unusual behaviour (anomaly, learned baseline)", slo_burn: "SLO error budget burning too fast",
};
const BASES: Record<string, string> = { cpu_percent: "Server CPU", mem_percent: "Server memory", apm_p95_ms: "App p95 latency", apm_error_rate: "App error rate", apm_throughput: "App throughput (drop or spike)" };
const UNIT: Record<string, string> = { cpu_percent: "%", mem_percent: "%", disk_percent: "%", apm_error_rate: "%", apm_p95_ms: " ms", slo_burn: "x" };
const SERVER_SCOPED = ["server_offline", "cpu_percent", "mem_percent", "disk_percent", "container_unhealthy", "service_down"];

export default function Rules() {
  const { can } = useSession();
  const rules = useApi<any>("/alert-rules");
  const servers = useApi<any>("/servers");
  const slos = useApi<any>(can("admin") ? "/slos" : null);
  const policies = useApi<any>("/oncall/policies");
  const pols: any[] = policies.data?.items || [];
  const defPol = pols.find((p) => p.is_default);
  const [base, setBase] = useState("cpu_percent");
  const [metric, setMetric] = useState("cpu_percent");
  const [err, setErr] = useState<unknown>(null);
  const [del, setDel] = useState<any>(null);
  const admin = can("admin");
  const name = (id: string | null) => (id ? servers.data?.items.find((s: any) => s.id === id)?.name || "server" : "All servers");
  const needsThreshold = metric in UNIT;
  const apm = metric.startsWith("apm_") || (metric === "anomaly" && base.startsWith("apm_"));
  const serverScoped = SERVER_SCOPED.includes(metric) || (metric === "anomaly" && !base.startsWith("apm_"));
  const describe = (r: any) => r.metric === "anomaly" ? `Anomaly in ${BASES[r.params?.base_metric] || r.params?.base_metric} (${r.params?.sensitivity || "medium"})`
    : r.metric === "slo_burn" ? `SLO "${slos.data?.items?.find((x: any) => x.id === r.params?.slo_id)?.name || "SLO"}" burns > ${r.threshold ?? 14.4}x`
    : `${METRICS[r.metric] || r.metric}${r.threshold != null && (UNIT[r.metric] || r.metric === "ssl_expiry") ? ` ${r.threshold}${UNIT[r.metric] || " days"}` : ""}`;
  return (
    <>
      <PageHeader crumbs={[{ href: "/alerts", label: "Alerts" }, { label: "Rules" }]} title="Alert rules" subtitle="Rules are evaluated every minute. A repeated condition updates the open alert instead of creating a new one." />
      <ErrorBox error={err} />
      {rules.loading ? <Spinner /> : rules.error ? <ErrorBox error={rules.error} retry={rules.reload} /> : (
        <Card className="mb-4">
          <Table head={["Name", "Condition", "For", "Severity", "Scope", "Email", "Paging", "Enabled", ""]}>
            {rules.data.items.map((r: any) => (
              <tr key={r.id}>
                <td className="font-medium">{r.name}</td>
                <td>{describe(r)}</td>
                <td className="whitespace-nowrap">{r.duration_seconds ? `${Math.round(r.duration_seconds / 60)} min` : "immediately"}</td>
                <td className="capitalize">{r.severity}</td>
                <td>{r.service ? `Service ${r.service}` : r.metric === "slo_burn" ? "SLO" : SERVER_SCOPED.includes(r.metric) || (r.metric === "anomaly" && !String(r.params?.base_metric).startsWith("apm_")) ? name(r.server_id) : r.metric.startsWith("apm_") || r.metric === "anomaly" ? "All services" : "All monitors"}</td>
                <td>{r.notify_email ? "Yes" : "No"}</td>
                <td>{admin && pols.length ? (
                  <Select aria-label="Escalation policy" className="!min-h-8 !w-auto py-0 text-xs" value={r.escalation_policy_id || ""} onChange={async (e) => {
                    try { await api(`/alert-rules/${r.id}`, { method: "PATCH", body: { escalation_policy_id: e.target.value || null } }); rules.reload(); } catch (x) { setErr(x); }
                  }}>
                    <option value="">{defPol ? `Default (${defPol.name})` : "No paging"}</option>
                    {pols.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
                  </Select>
                ) : <span className="text-xs text-zinc-500">{pols.find((p) => p.id === r.escalation_policy_id)?.name || (defPol ? "Default" : "—")}</span>}</td>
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
                severity: f.get("severity"), server_id: serverScoped ? f.get("server") || null : null,
                params: metric === "anomaly" ? { base_metric: base, sensitivity: f.get("sensitivity") } : metric === "slo_burn" ? { slo_id: f.get("slo") } : null,
                service: apm ? String(f.get("service") || "").trim() || null : null, notify_email: f.get("email") === "on",
                escalation_policy_id: f.get("policy") || null,
              } });
              (e.target as HTMLFormElement).reset();
              rules.reload();
            } catch (x) { setErr(x); }
          }}>
            <Field label="Name"><Input id="rule-name" name="name" required maxLength={120} /></Field>
            <Field label="Condition"><Select id="rule-metric" value={metric} onChange={(e) => setMetric(e.target.value)}>{Object.entries(METRICS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</Select></Field>
            {needsThreshold && <Field label={metric === "slo_burn" ? "Burn rate above (x)" : `Threshold (${UNIT[metric].trim()})`} hint={metric === "slo_burn" ? "14.4x spends 2% of a 30-day budget in one hour; checked over 1 hour and 5 minutes." : undefined}><Input key={metric} id="rule-threshold" name="threshold" type="number" min={metric === "apm_p95_ms" ? 1 : 0.1} max={metric === "apm_p95_ms" ? 600000 : metric === "slo_burn" ? 1000 : 100} step="any" defaultValue={metric === "apm_p95_ms" ? 1000 : metric === "apm_error_rate" ? 5 : metric === "slo_burn" ? 14.4 : 85} required /></Field>}
            {metric === "anomaly" && <Field label="Watch"><Select value={base} onChange={(e) => setBase(e.target.value)}>{Object.entries(BASES).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</Select></Field>}
            {metric === "anomaly" && <Field label="Sensitivity" hint="Compared with the same hour over the last 7 days."><Select name="sensitivity" defaultValue="medium"><option value="low">Low (fewer alerts)</option><option value="medium">Medium</option><option value="high">High (more alerts)</option></Select></Field>}
            {metric === "slo_burn" && <Field label="SLO" hint={slos.data?.items?.length ? undefined : "Create an SLO first on the SLOs page."}><Select name="slo" required defaultValue="">{[<option key="" value="">Choose…</option>, ...(slos.data?.items || []).map((x: any) => <option key={x.id} value={x.id}>{x.name}</option>)]}</Select></Field>}
            <Field label="For at least (minutes)" hint={metric === "server_offline" ? "Added to the offline detection time." : undefined}><Input id="rule-minutes" name="minutes" type="number" min={0} max={1440} defaultValue={5} required /></Field>
            <Field label="Severity"><Select id="rule-sev" name="severity" defaultValue="warning"><option value="info">Info</option><option value="warning">Warning</option><option value="critical">Critical</option></Select></Field>
            {serverScoped && <Field label="Server"><Select id="rule-server" name="server" defaultValue=""><option value="">All servers</option>{servers.data?.items.map((s: any) => <option key={s.id} value={s.id}>{s.name}</option>)}</Select></Field>}
            {apm && <Field label="Service (optional)" hint="Empty means every service."><Input name="service" maxLength={120} placeholder="checkout-api" /></Field>}
            <Field label="Page people with" hint="Escalation policies are set up on the On-call page.">
              <Select name="policy" defaultValue=""><option value="">{defPol ? `Default policy (${defPol.name})` : "No paging"}</option>{pols.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</Select>
            </Field>
            <label className="flex items-center gap-2 text-sm"><input type="checkbox" name="email" defaultChecked className="h-4 w-4" /> Email verified members (when email is configured)</label>
            <div className="md:col-span-3"><Button type="submit">Create rule</Button></div>
          </form>
        </Card>
      )}
      <Confirm open={!!del} title="Delete alert rule?" body={`"${del?.name}" will stop being evaluated. Existing alerts stay in history.`} confirmLabel="Delete" onClose={() => setDel(null)} onConfirm={async () => { await api(`/alert-rules/${del.id}`, { method: "DELETE" }); rules.reload(); }} />
    </>
  );
}
