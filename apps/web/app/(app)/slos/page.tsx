"use client";

import { useState } from "react";
import { useSession } from "@/components/session";
import { Button, Card, Confirm, Empty, ErrorBox, Field, Input, PageHeader, Pill, Select, Spinner, cx } from "@/components/ui";
import { api } from "@/lib/api";
import { useApi } from "@/lib/hooks";

const KINDS: Record<string, string> = { apm_availability: "Requests succeed (APM)", apm_latency: "Requests are fast enough (APM)", monitor_uptime: "Uptime check passes" };
const STATUS: Record<string, ["green" | "amber" | "red" | "zinc", string]> = { healthy: ["green", "Healthy"], at_risk: ["amber", "At risk"], breached: ["red", "Breached"], no_data: ["zinc", "No data"] };

type Form = { name: string; kind: string; service: string; monitor_id: string; latency_ms: string; target: string; window_days: string };
const empty: Form = { name: "", kind: "apm_availability", service: "", monitor_id: "", latency_ms: "500", target: "99.9", window_days: "30" };

function Budget({ v }: { v: number | null }) {
  const p = Math.max(0, Math.min(100, v ?? 0));
  return (
    <div className="h-2 w-full overflow-hidden rounded-full bg-zinc-200 dark:bg-zinc-800" role="meter" aria-valuenow={p} aria-valuemin={0} aria-valuemax={100} aria-label="Error budget remaining">
      <div className={cx("h-full rounded-full", p < 10 ? "bg-red-500" : p < 25 ? "bg-amber-500" : "bg-brand")} style={{ width: `${p}%` }} />
    </div>
  );
}

function Daily({ id, target }: { id: string; target: number }) {
  const d = useApi<any>(`/slos/${id}`);
  if (d.loading) return <Spinner />;
  if (d.error) return <ErrorBox error={d.error} />;
  const days = d.data.daily || [];
  if (!days.length) return <p className="text-sm text-zinc-500">No data in the window yet.</p>;
  return (
    <div>
      <div className="flex h-20 items-end gap-px">
        {days.map((x: any) => (
          <div key={x.day} className={cx("flex-1 rounded-t-sm", x.sli == null ? "bg-zinc-200 dark:bg-zinc-800" : x.sli >= target ? "bg-brand" : "bg-red-500")}
            style={{ height: x.sli == null ? "6%" : `${Math.max(6, 100 - (100 - x.sli) * 20)}%` }} title={`${x.day}: ${x.sli == null ? "no data" : `${x.sli}%`} (${x.total} events)`} />
        ))}
      </div>
      <p className="mt-1 text-xs text-zinc-500">One bar per day; red days missed the {target}% target.</p>
    </div>
  );
}

export default function Slos() {
  const { can } = useSession();
  const s = useApi<any>("/slos", 60000);
  const services = useApi<any>("/apm/services?minutes=10080");
  const monitors = useApi<any>("/monitors");
  const [f, setF] = useState<Form | null>(null);
  const [editId, setEditId] = useState<string | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [del, setDel] = useState<string | null>(null);
  const [err, setErr] = useState<unknown>(null);
  const save = async () => {
    if (!f) return;
    setErr(null);
    const body: any = { name: f.name, kind: f.kind, target: Number(f.target), window_days: Number(f.window_days) };
    if (f.kind.startsWith("apm_")) body.service = f.service;
    if (f.kind === "apm_latency") body.latency_ms = Number(f.latency_ms);
    if (f.kind === "monitor_uptime") body.monitor_id = f.monitor_id;
    try {
      await api(editId ? `/slos/${editId}` : "/slos", { method: editId ? "PUT" : "POST", body });
      setF(null); setEditId(null); s.reload();
    } catch (e) { setErr(e); }
  };
  return (
    <>
      <PageHeader title="Service level objectives" subtitle="A target for how reliable something must be, and how much error budget is left. Add an SLO burn alert rule to be told when it burns too fast."
        actions={can("admin") && !f && <Button onClick={() => { setF(empty); setEditId(null); }}>New SLO</Button>} />
      <ErrorBox error={err} />
      {f && (
        <Card className="mb-4" title={editId ? "Edit SLO" : "New SLO"}>
          <form className="grid gap-3 md:grid-cols-3" onSubmit={(e) => { e.preventDefault(); save(); }}>
            <Field label="Name"><Input required maxLength={120} value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} placeholder="Checkout availability" /></Field>
            <Field label="What is measured"><Select value={f.kind} onChange={(e) => setF({ ...f, kind: e.target.value })}>{Object.entries(KINDS).map(([k, l]) => <option key={k} value={k}>{l}</option>)}</Select></Field>
            {f.kind.startsWith("apm_") ? (
              <Field label="Service"><Select required value={f.service} onChange={(e) => setF({ ...f, service: e.target.value })}><option value="">Choose…</option>{services.data?.items?.map((x: any) => <option key={x.service}>{x.service}</option>)}</Select></Field>
            ) : (
              <Field label="Monitor"><Select required value={f.monitor_id} onChange={(e) => setF({ ...f, monitor_id: e.target.value })}><option value="">Choose…</option>{monitors.data?.items?.map((x: any) => <option key={x.id} value={x.id}>{x.name}</option>)}</Select></Field>
            )}
            {f.kind === "apm_latency" && <Field label="Fast means under (ms)"><Input type="number" min={1} required value={f.latency_ms} onChange={(e) => setF({ ...f, latency_ms: e.target.value })} /></Field>}
            <Field label="Target %" hint="e.g. 99.9 allows 43 minutes of failure per 30 days"><Input type="number" step="0.01" min={50.01} max={99.999} required value={f.target} onChange={(e) => setF({ ...f, target: e.target.value })} /></Field>
            <Field label="Window (days)"><Input type="number" min={1} max={90} required value={f.window_days} onChange={(e) => setF({ ...f, window_days: e.target.value })} /></Field>
            <div className="flex gap-2 md:col-span-3"><Button type="submit">Save</Button><Button type="button" variant="ghost" onClick={() => { setF(null); setEditId(null); }}>Cancel</Button></div>
          </form>
        </Card>
      )}
      {s.loading ? <Spinner /> : s.error ? <ErrorBox error={s.error} retry={s.reload} /> : s.data.items.length === 0 ? (
        <Empty title="No SLOs yet">For example: 99.9% of checkout requests succeed over 30 days, or 95% are faster than 500 ms.</Empty>
      ) : (
        <div className="grid gap-3">
          {s.data.items.map((x: any) => {
            const [tone, label] = STATUS[x.status] || STATUS.no_data;
            return (
              <Card key={x.id}>
                <div className="grid gap-4 md:grid-cols-[minmax(0,2fr)_repeat(3,minmax(0,1fr))] md:items-center">
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2"><span className="font-semibold">{x.name}</span><Pill tone={tone}>{label}</Pill></div>
                    <div className="text-xs text-zinc-500">{KINDS[x.kind]}{x.service ? ` · ${x.service}` : ""}{x.latency_ms ? ` · under ${x.latency_ms} ms` : ""} · {x.window_days} days</div>
                  </div>
                  <div><div className="text-xs text-zinc-500">Current / target</div><div className={cx("text-xl font-bold tabular-nums", x.sli != null && x.sli < x.target && "text-red-600")}>{x.sli != null ? `${x.sli}%` : "—"}</div><div className="text-xs text-zinc-500">target {x.target}%</div></div>
                  <div><div className="text-xs text-zinc-500">Error budget left</div><div className={cx("text-xl font-bold tabular-nums", x.error_budget_remaining != null && x.error_budget_remaining <= 0 && "text-red-600")}>{x.error_budget_remaining == null ? "—" : x.error_budget_remaining <= 0 ? "Exhausted" : `${x.error_budget_remaining}%`}</div>{x.error_budget_remaining != null && x.error_budget_remaining < 0 && <div className="text-xs text-zinc-500">{Math.round(100 - x.error_budget_remaining)}% of the budget used</div>}<Budget v={x.error_budget_remaining} /></div>
                  <div><div className="text-xs text-zinc-500">Burn rate 1h / 6h</div><div className={cx("text-xl font-bold tabular-nums", (x.burn_rate_1h ?? 0) >= 14.4 && "text-red-600")}>{x.burn_rate_1h ?? "—"} / {x.burn_rate_6h ?? "—"}</div><div className="text-xs text-zinc-500">{x.bad} bad of {x.total}</div></div>
                </div>
                <div className="mt-3 flex flex-wrap gap-3 text-sm">
                  <button type="button" className="text-brand hover:underline" onClick={() => setOpen(open === x.id ? null : x.id)}>{open === x.id ? "Hide history" : "Daily history"}</button>
                  {can("admin") && <button type="button" className="text-brand hover:underline" onClick={() => { setEditId(x.id); setF({ name: x.name, kind: x.kind, service: x.service || "", monitor_id: x.monitor_id || "", latency_ms: String(x.latency_ms || 500), target: String(x.target), window_days: String(x.window_days) }); window.scrollTo({ top: 0 }); }}>Edit</button>}
                  {can("admin") && <button type="button" className="text-red-600 hover:underline" onClick={() => setDel(x.id)}>Delete</button>}
                </div>
                {open === x.id && <div className="mt-3"><Daily id={x.id} target={x.target} /></div>}
              </Card>
            );
          })}
        </div>
      )}
      <Confirm open={!!del} title="Delete this SLO?" body="Alert rules that watch its burn rate will stop firing." confirmLabel="Delete" onClose={() => setDel(null)}
        onConfirm={async () => { await api(`/slos/${del}`, { method: "DELETE" }); setDel(null); s.reload(); }} />
    </>
  );
}
