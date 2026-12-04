"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { Button, Card, Empty, ErrorBox, Field, Input, PageHeader, Pill, Select, Spinner, cx } from "@/components/ui";
import { useSession } from "@/components/session";
import { api } from "@/lib/api";
import { cleanLog, dt } from "@/lib/format";
import { useApi } from "@/lib/hooks";

const RANGES: [string, number][] = [["15 min", 0.25], ["1 hour", 1], ["6 hours", 6], ["24 hours", 24], ["3 days", 72], ["7 days", 168]];
const LEVEL_TONE: Record<string, "red" | "amber" | "zinc" | "green"> = { error: "red", warn: "amber", info: "zinc", debug: "zinc" };

export default function LogSearch() {
  const { tz } = useSession();
  const servers = useApi<any>("/servers");
  const [form, setForm] = useState({ q: "", level: "", server_id: "", service: "", trace_id: "", hours: 24 });
  const [query, setQuery] = useState(form);
  const [items, setItems] = useState<any[]>([]);
  const [facets, setFacets] = useState<any>(null);
  const [cursor, setCursor] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState<unknown>(null);

  const run = useCallback(async (q: typeof form, before?: string) => {
    setLoading(true); setErr(null);
    const p = new URLSearchParams({ limit: "200", from: new Date(Date.now() - q.hours * 3600000).toISOString() });
    if (q.q.trim()) p.set("q", q.q.trim());
    if (q.level) p.set("level", q.level);
    if (q.server_id) p.set("server_id", q.server_id);
    if (q.service.trim()) p.set("service", q.service.trim());
    if (q.trace_id.trim()) p.set("trace_id", q.trace_id.trim().toLowerCase());
    if (before) p.set("before", before); else p.set("facets", "true");
    try {
      const r = await api<any>(`/logs/search?${p}`);
      setItems((prev) => (before ? [...prev, ...r.items] : r.items));
      if (!before) setFacets(r.facets);
      setCursor(r.next_cursor);
    } catch (e) { setErr(e); } finally { setLoading(false); }
  }, []);

  useEffect(() => { run(query); }, [query, run]);

  return (
    <>
      <PageHeader title="Log search" subtitle="Search container logs, Windows event logs and application logs (OTLP) at once, across the 7-day retention window." />
      <Card className="mb-4">
        <form className="grid gap-3 md:grid-cols-[minmax(0,2fr)_repeat(3,minmax(0,1fr))_auto] md:items-end" onSubmit={(e) => { e.preventDefault(); setQuery({ ...form }); }}>
          <Field label="Contains"><Input id="log-q" value={form.q} maxLength={200} onChange={(e) => setForm({ ...form, q: e.target.value })} placeholder="connection refused, order 1234, timeout…" /></Field>
          <Field label="Level"><Select value={form.level} onChange={(e) => setForm({ ...form, level: e.target.value })}><option value="">Any</option><option value="error">Error</option><option value="warn">Warning</option><option value="info">Info</option><option value="debug">Debug</option></Select></Field>
          <Field label="Server"><Select value={form.server_id} onChange={(e) => setForm({ ...form, server_id: e.target.value })}><option value="">All servers</option>{servers.data?.items.map((s: any) => <option key={s.id} value={s.id}>{s.name}</option>)}</Select></Field>
          <Field label="Time range"><Select value={form.hours} onChange={(e) => setForm({ ...form, hours: Number(e.target.value) })}>{RANGES.map(([l, h]) => <option key={l} value={h}>Last {l}</option>)}</Select></Field>
          <Button type="submit">Search</Button>
          <Field label="Service (APM)"><Input value={form.service} maxLength={200} onChange={(e) => setForm({ ...form, service: e.target.value })} placeholder="checkout-api" /></Field>
          <Field label="Trace id"><Input value={form.trace_id} maxLength={32} onChange={(e) => setForm({ ...form, trace_id: e.target.value })} placeholder="32 hex characters" /></Field>
        </form>
        {facets && (
          <div className="mt-3 flex flex-wrap gap-2 text-sm">
            {Object.entries(facets.levels).map(([k, v]) => <button key={k} onClick={() => { const f = { ...form, level: k === "none" ? "" : k }; setForm(f); setQuery(f); }}><Pill tone={LEVEL_TONE[k] || "zinc"}>{k}: {String(v)}</Pill></button>)}
            {facets.containers.slice(0, 6).map((c: any, i: number) => c.id ? <Link key={i} href={`/containers/${c.id}/logs`}><Pill>{c.server}/{c.name}: {c.count}</Pill></Link> : <button key={i} onClick={() => { const f = { ...form, service: c.name || "" }; setForm(f); setQuery(f); }}><Pill>{c.name}: {c.count}</Pill></button>)}
          </div>
        )}
      </Card>
      <ErrorBox error={err} retry={() => run(query)} />
      {items.length === 0 && !loading ? (
        <Empty title="No matching log lines">Try a wider time range or fewer words. Logs appear here a minute or two after containers write them.</Empty>
      ) : (
        <Card>
          <div className="overflow-x-auto font-mono text-xs leading-5">
            {items.map((l) => (
              <div key={l.id} className={cx("flex gap-3 border-b border-zinc-100 py-1 dark:border-zinc-800", l.level === "error" && "bg-red-50/60 dark:bg-red-950/30")}>
                <span className="shrink-0 whitespace-nowrap text-zinc-500">{dt(l.ts, tz, { dateStyle: "short", timeStyle: "medium" })}</span>
                {l.container_id ? <Link className="shrink-0 whitespace-nowrap text-brand hover:underline" href={`/containers/${l.container_id}/logs`}>{l.server}/{l.container}</Link>
                  : <span className="shrink-0 whitespace-nowrap text-zinc-500">{l.service || "app"}</span>}
                <span className={cx("w-10 shrink-0 uppercase", l.level === "error" ? "text-red-600" : l.level === "warn" ? "text-amber-600" : "text-zinc-400")}>{l.level || ""}</span>
                <span className="min-w-0 flex-1 whitespace-pre-wrap break-all">{cleanLog(l.message)}</span>
                {l.trace_id && <Link className="shrink-0 text-brand hover:underline" href={`/traces/${l.trace_id}`} title={l.trace_id}>trace</Link>}
              </div>
            ))}
          </div>
          {loading && <Spinner />}
          {cursor && !loading && <Button variant="secondary" className="mt-3" onClick={() => run(query, cursor)}>Load older lines</Button>}
        </Card>
      )}
    </>
  );
}
