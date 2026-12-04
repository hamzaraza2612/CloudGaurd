"use client";

import { useParams, useRouter } from "next/navigation";
import { useState } from "react";
import { LineChart } from "@/components/LineChart";
import { Button, Card, Confirm, ErrorBox, Notice, PageHeader, Spinner, Stat, Status, Table } from "@/components/ui";
import { MonitorForm } from "@/components/MonitorForm";
import { useSession } from "@/components/session";
import { api } from "@/lib/api";
import { ago, dt } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import { STATE_TONE, uptimeLabel } from "@/lib/uptime";

const RANGES: [string, number][] = [["6h", 6], ["24h", 24], ["7d", 168], ["30d", 720]];

export default function MonitorDetail() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const { can, tz } = useSession();
  const [hours, setHours] = useState(24);
  const mon = useApi<any>(`/monitors/${id}`, 20000);
  const checks = useApi<any>(`/monitors/${id}/checks?hours=${hours}`, 60000);
  const [err, setErr] = useState<unknown>(null);
  const [msg, setMsg] = useState("");
  const [del, setDel] = useState(false);
  const [editing, setEditing] = useState(false);
  if (mon.loading) return <Spinner />;
  if (mon.error) return <ErrorBox error={mon.error} retry={mon.reload} />;
  const m = mon.data;
  const act = async (fn: () => Promise<any>) => { setErr(null); setMsg(""); try { await fn(); mon.reload(); checks.reload(); } catch (e) { setErr(e); } };
  const sslDays = m.ssl_expires_at ? Math.floor((new Date(m.ssl_expires_at).getTime() - Date.now()) / 86400000) : null;

  return (
    <>
      <PageHeader crumbs={[{ href: "/uptime", label: "Uptime" }, { label: m.name }]} title={m.name} subtitle={<span className="font-mono">{m.kind === "http" ? `${m.method} ${m.target}` : m.kind === "multistep" ? `${m.steps?.length || 0}-step API check, starting ${m.target}` : `TCP ${m.target}`}</span>}
        actions={can("operator") && <>
          <Button variant="secondary" onClick={() => act(async () => { const r = await api(`/monitors/${id}/check`, { method: "POST" }); setMsg(r.ok ? `Check passed in ${Math.round(r.response_ms)} ms.` : `Check failed: ${r.error}`); })}>Check now</Button>
          {can("admin") && <Button variant="secondary" onClick={() => setEditing(!editing)}>{editing ? "Close editor" : "Edit"}</Button>}
          {can("admin") && <Button variant="secondary" onClick={() => act(() => api(`/monitors/${id}`, { method: "PATCH", body: { enabled: !m.enabled } }))}>{m.enabled ? "Pause" : "Resume"}</Button>}
          {can("admin") && <Button variant="danger" onClick={() => setDel(true)}>Delete</Button>}
        </>} />
      <ErrorBox error={err} />
      {editing && (
        <Card className="mb-4" title="Edit monitor">
          <MonitorForm initial={m} submitLabel="Save changes" onSubmit={async (body) => {
            setErr(null);
            try { await api(`/monitors/${id}`, { method: "PATCH", body }); setEditing(false); mon.reload(); } catch (x) { setErr(x); }
          }} />
        </Card>
      )}
      {msg && <Notice tone={msg.startsWith("Check passed") ? "green" : "amber"}>{msg}</Notice>}
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-5">
        <Stat label="State" value={<Status value={STATE_TONE[m.state] || m.state} label={m.state} />} sub={m.state_changed_at ? `since ${ago(m.state_changed_at)}` : undefined} />
        <Stat label="Response time" value={m.last_response_ms != null ? `${Math.round(m.last_response_ms)} ms` : "—"} sub={m.last_status_code ? `HTTP ${m.last_status_code}` : undefined} />
        <Stat label="Uptime 24h" value={uptimeLabel(m.uptime_24h)} tone={m.uptime_24h != null && m.uptime_24h < 99 ? "amber" : "green"} />
        <Stat label="Uptime 30d" value={uptimeLabel(m.uptime_30d)} />
        <Stat label="TLS certificate" value={sslDays === null ? "—" : sslDays < 0 ? "Expired" : `${sslDays} days`} tone={sslDays !== null && sslDays <= m.ssl_expiry_days ? "red" : undefined} sub={m.ssl_issuer || undefined} />
      </div>
      {m.last_error && m.state === "down" && <Notice tone="amber">Last error: {m.last_error}</Notice>}
      <Card className="mt-4" title="Response time (ms)" actions={
        <div className="flex gap-1" role="group" aria-label="Range">{RANGES.map(([l, h]) => <Button key={l} variant={h === hours ? "primary" : "ghost"} className="min-h-8 px-2" onClick={() => setHours(h)}>{l}</Button>)}</div>}>
        {checks.loading ? <Spinner /> : checks.error ? <ErrorBox error={checks.error} /> : (
          <>
            <LineChart unit="ms" tz={tz} bucketSeconds={checks.data.bucket_seconds} points={checks.data.points.map((p: any) => ({ ts: p.ts, v: p.response_ms }))} />
            <div className="mt-3 flex h-6 gap-px overflow-hidden rounded" aria-label="Availability per bucket">
              {checks.data.points.map((p: any, i: number) => (
                <div key={i} title={`${dt(p.ts, tz)}: ${p.ok}/${p.checks} checks passed`} className={p.ok === p.checks ? "flex-1 bg-brand" : p.ok === 0 ? "flex-1 bg-red-500" : "flex-1 bg-amber-500"} />
              ))}
            </div>
          </>
        )}
      </Card>
      <div className="mt-4 grid grid-cols-1 gap-4 lg:grid-cols-2">
        <Card title="Recent failures">
          {(checks.data?.recent_failures || []).length === 0 ? <p className="text-sm text-zinc-500">No failed checks recorded.</p> : (
            <Table head={["Time", "Status", "Error"]}>
              {checks.data.recent_failures.map((f: any, i: number) => <tr key={i}><td className="whitespace-nowrap">{dt(f.ts, tz)}</td><td>{f.status_code ?? "—"}</td><td className="break-all">{f.error}</td></tr>)}
            </Table>
          )}
        </Card>
        <Card title="Settings">
          <dl className="grid grid-cols-[max-content_minmax(0,1fr)] gap-x-4 gap-y-1.5 text-sm">
            <dt className="text-zinc-500">Interval</dt><dd>every {m.interval_seconds}s, timeout {m.timeout_seconds}s</dd>
            <dt className="text-zinc-500">Down after</dt><dd>{m.failure_threshold} failed checks in a row</dd>
            {m.kind === "http" && <><dt className="text-zinc-500">Expected status</dt><dd>{m.expected_status}</dd></>}
            {m.kind === "multistep" && <><dt className="text-zinc-500">Steps</dt><dd><ol className="list-decimal pl-4">{(m.steps || []).map((st: any, i: number) => <li key={i} className="break-all font-mono text-xs">{st.method} {st.url}</li>)}</ol></dd></>}
            {m.keyword && <><dt className="text-zinc-500">Must contain</dt><dd className="break-all">{m.keyword}</dd></>}
            <dt className="text-zinc-500">TLS warning</dt><dd>{m.ssl_expiry_days} days before expiry</dd>
            <dt className="text-zinc-500">Status page</dt><dd>{m.public ? "Shown" : "Hidden"}</dd>
            <dt className="text-zinc-500">Created</dt><dd>{dt(m.created_at, tz)}</dd>
          </dl>
        </Card>
      </div>
      <Confirm open={del} title={`Delete ${m.name}?`} body="Its check history is deleted. Alerts already raised stay in history." confirmLabel="Delete monitor" onClose={() => setDel(false)} onConfirm={async () => { await api(`/monitors/${id}`, { method: "DELETE" }); router.replace("/uptime"); }} />
    </>
  );
}
