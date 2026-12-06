"use client";

import { useState } from "react";
import { Button, Card, Confirm, Empty, ErrorBox, Notice, PageHeader, Spinner, Stat, Status, Table, cx } from "@/components/ui";
import { useSession } from "@/components/session";
import { api } from "@/lib/api";
import { dt } from "@/lib/format";
import { useApi } from "@/lib/hooks";

const money = (c: number | null, cur: string) => (c == null ? "Contact us" : new Intl.NumberFormat(undefined, { style: "currency", currency: cur }).format(c / 100));

export default function Billing() {
  const { can, tz, me } = useSession();
  const company = me?.edition === "company";
  const sub = useApi<any>(company ? null : "/billing/subscription");
  const usage = useApi<any>(company ? null : "/billing/usage");
  const plans = useApi<any>(company ? null : "/billing/plans");
  const [err, setErr] = useState<unknown>(null);
  const [cancel, setCancel] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  if (company) return <Empty title="No subscription needed">This is your company&apos;s own CloudGuard: there are no plans or limits.</Empty>;
  if (sub.loading || usage.loading || plans.loading) return <Spinner />;
  if (sub.error) return <ErrorBox error={sub.error} retry={sub.reload} />;
  const s = sub.data, u = usage.data;
  const owner = can("owner");
  const ret = typeof window !== "undefined" ? new URLSearchParams(window.location.search).get("checkout") : null;
  return (
    <>
      <PageHeader title="Subscription" />
      {ret === "success" && <Notice>Thanks. Your plan changes as soon as the payment provider confirms the payment, usually within a minute. Refresh to see it.</Notice>}
      {!s.usable && <Notice tone="amber">Your subscription is {s.status}. Monitoring data and new servers are paused until a plan is active.</Notice>}
      <ErrorBox error={err} />
      {msg && <Notice>{msg}</Notice>}
      <div className="mb-5 grid grid-cols-2 gap-3 lg:grid-cols-4">
        <Stat label="Plan" value={s.plan.name} sub={<Status value={s.status} />} />
        <Stat label="Servers" value={`${u.servers} / ${u.max_servers ?? "∞"}`} />
        <Stat label="Members" value={`${u.members} / ${u.max_members ?? "∞"}`} />
        <Stat label={s.status === "trialing" ? "Trial ends" : "Renews"} value={<span className="text-lg">{dt(s.status === "trialing" ? s.trial_ends_at : s.current_period_end, tz, { timeStyle: undefined })}</span>} sub={s.cancel_at_period_end ? "Cancels at period end" : undefined} />
      </div>
      <Card className="mb-4" title="Plans">
        {plans.data.provider === "manual" && <Notice tone="amber">Online payment is not configured on this installation. The platform administrator changes plans with <code>cloudguard set-plan</code>.</Notice>}
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
          {plans.data.items.map((p: any) => (
            <div key={p.code} className={cx("rounded-xl border p-4", p.code === s.plan.code ? "border-brand ring-1 ring-brand" : "border-zinc-200 dark:border-zinc-800")}>
              <h3 className="font-semibold">{p.name}</h3>
              <p className="mt-1 text-lg font-bold">{p.is_trial ? "Free" : money(p.price_cents, p.currency)}{p.price_cents != null && !p.is_trial && <span className="text-sm font-normal text-zinc-500"> / {p.interval}</span>}</p>
              <ul className="mt-2 text-sm text-zinc-600 dark:text-zinc-400">
                <li>{p.max_servers ?? "Unlimited"} servers</li><li>{p.max_members ?? "Unlimited"} members</li>
                <li>{p.log_quota_mb_per_day ? `${Math.round(p.log_quota_mb_per_day / 1024)} GB logs / container / day` : "Custom log volume"}</li><li>7-day log retention</li>
              </ul>
              {owner && !p.is_trial && p.code !== s.plan.code && (
                <Button className="mt-3 w-full" variant="secondary" disabled={!p.purchasable} onClick={async () => {
                  setErr(null);
                  try { const r = await api("/billing/checkout", { method: "POST", body: { plan_code: p.code } }); window.location.href = r.checkout_url; } catch (e) { setErr(e); }
                }}>{p.purchasable ? "Choose" : "Contact sales"}</Button>
              )}
              {p.code === s.plan.code && <p className="mt-3 text-sm font-semibold text-brand">Current plan</p>}
            </div>
          ))}
        </div>
        {!owner && <p className="mt-3 text-sm text-zinc-500">Only the organization owner can change the plan.</p>}
      </Card>
      {owner && (
        <Card title="Invoices" actions={s.provider === "stripe" && s.status === "active" && !s.cancel_at_period_end && <Button variant="secondary" onClick={() => setCancel(true)}>Cancel subscription</Button>}>
          {(s.invoices || []).length === 0 ? <p className="text-sm text-zinc-500">No invoices yet.</p> : (
            <Table head={["Date", "Amount", "Status", ""]}>
              {s.invoices.map((i: any) => <tr key={i.id}><td>{dt(i.issued_at, tz, { timeStyle: undefined })}</td><td>{money(i.amount_cents, i.currency)}</td><td className="capitalize">{i.status}</td><td>{i.url && <a className="text-brand hover:underline" href={i.url} rel="noopener noreferrer" target="_blank">View</a>}</td></tr>)}
            </Table>
          )}
        </Card>
      )}
      <Confirm open={cancel} title="Cancel subscription?" body="Your plan stays active until the end of the current period, then the organization loses paid access." confirmLabel="Cancel subscription" onClose={() => setCancel(false)} onConfirm={async () => { const r = await api("/billing/cancel", { method: "POST" }); setMsg(r.message); sub.reload(); }} />
    </>
  );
}
