"use client";

import { useEffect, useState } from "react";
import { QueryResult, QueryViz, Viz } from "@/components/QueryViz";
import { useSession } from "@/components/session";
import { Button, Card, ErrorBox, Field, Input, PageHeader, Select, Spinner } from "@/components/ui";
import { api } from "@/lib/api";
import { useApi } from "@/lib/hooks";

const VIZ: Viz[] = ["line", "area", "bar", "pie", "number", "table"];

export default function QueryExplorer() {
  const { tz, can } = useSession();
  const schema = useApi<any>("/query/schema");
  const dashes = useApi<any>(can("operator") ? "/dashboards" : null);
  const [q, setQ] = useState("SELECT count(*), percentile(duration, 95) FROM Transaction FACET service TIMESERIES SINCE 1 hour ago");
  const [res, setRes] = useState<QueryResult | null>(null);
  const [viz, setViz] = useState<Viz | "">("");
  const [err, setErr] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const [save, setSave] = useState({ dash: "", title: "" });
  const [saved, setSaved] = useState("");

  useEffect(() => {
    const p = new URLSearchParams(window.location.search).get("q");
    if (p) setQ(p);
  }, []);

  const run = async (text = q) => {
    setBusy(true); setErr(null); setSaved("");
    try { setRes(await api<QueryResult>("/query", { method: "POST", body: { query: text } })); } catch (e) { setErr(e); setRes(null); } finally { setBusy(false); }
  };

  const addToDashboard = async () => {
    setErr(null);
    try {
      const d = await api<any>(`/dashboards/${save.dash}`);
      const widgets = [...d.widgets];
      const y = widgets.reduce((m: number, w: any) => Math.max(m, w.y + w.h), 0);
      widgets.push({ id: `w${Date.now().toString(36)}`, title: save.title || "Untitled", query: q, viz: viz || (res?.timeseries ? "line" : res?.facet ? "bar" : "number"), x: 0, y, w: 6, h: 4 });
      await api(`/dashboards/${save.dash}`, { method: "PATCH", body: { widgets } });
      setSaved(d.name);
    } catch (e) { setErr(e); }
  };

  return (
    <>
      <PageHeader title="Query your data" subtitle="CGQL is a small SQL-like language over everything CloudGuard stores: traces, logs, host metrics, app metrics, page views and checks." />
      <Card>
        <form onSubmit={(e) => { e.preventDefault(); run(); }} className="grid gap-3">
          <label htmlFor="cgql" className="sr-only">Query</label>
          <textarea id="cgql" value={q} onChange={(e) => setQ(e.target.value)} rows={3} maxLength={2000} spellCheck={false}
            onKeyDown={(e) => { if ((e.metaKey || e.ctrlKey) && e.key === "Enter") { e.preventDefault(); run(); } }}
            className="w-full rounded-lg border border-zinc-300 bg-white p-3 font-mono text-sm focus:border-brand focus:outline-none focus:ring-2 focus:ring-brand/30 dark:border-zinc-700 dark:bg-zinc-950" />
          <div className="flex flex-wrap items-center gap-2">
            <Button type="submit" disabled={busy}>{busy ? "Running…" : "Run query"}</Button>
            <span className="text-xs text-zinc-500">Ctrl/⌘ + Enter</span>
            <div className="ml-auto flex items-center gap-2 text-sm"><label htmlFor="viz" className="text-zinc-500">Chart</label>
              <Select id="viz" value={viz} onChange={(e) => setViz(e.target.value as Viz | "")} className="!w-32"><option value="">Auto</option>{VIZ.map((v) => <option key={v}>{v}</option>)}</Select></div>
          </div>
        </form>
      </Card>
      <ErrorBox error={err} />
      {busy && !res && <Spinner />}
      {res && (
        <Card className="mt-4" title={`Result${res.timeseries ? " (time series)" : ""}`}>
          <QueryViz result={res} viz={viz || undefined} tz={tz} height={300} />
          {can("operator") && dashes.data?.items?.length > 0 && (
            <div className="mt-4 flex flex-wrap items-end gap-2 border-t border-zinc-200 pt-3 dark:border-zinc-800">
              <Field label="Widget title"><Input value={save.title} maxLength={120} onChange={(e) => setSave({ ...save, title: e.target.value })} placeholder="Requests by service" /></Field>
              <Field label="Dashboard"><Select value={save.dash} onChange={(e) => setSave({ ...save, dash: e.target.value })}><option value="">Choose…</option>{dashes.data.items.map((d: any) => <option key={d.id} value={d.id}>{d.name}</option>)}</Select></Field>
              <Button variant="secondary" disabled={!save.dash} onClick={addToDashboard}>Add to dashboard</Button>
              {saved && <span className="text-sm text-brand">Added to {saved}.</span>}
            </div>
          )}
        </Card>
      )}
      <div className="mt-4 grid grid-cols-1 gap-4 xl:grid-cols-2">
        <Card title="Examples">
          <ul className="grid gap-2">
            {(schema.data?.examples || []).map((x: string) => (
              <li key={x}><button type="button" className="w-full rounded-md bg-zinc-50 p-2 text-left font-mono text-xs hover:bg-zinc-100 dark:bg-zinc-950 dark:hover:bg-zinc-800" onClick={() => { setQ(x); run(x); }}>{x}</button></li>
            ))}
          </ul>
        </Card>
        <Card title="Syntax">
          <pre className="whitespace-pre-wrap font-mono text-xs leading-5 text-zinc-600">{`SELECT agg(field) [AS name], ...  FROM Source
  [WHERE field = 'x' AND n > 5 AND f IN ('a','b') AND f LIKE '%x%' AND f IS NULL]
  [FACET field] [SINCE 3 hours ago] [TIMESERIES [5 minutes]] [LIMIT 10]`}</pre>
          <p className="mt-2 text-xs text-zinc-500">Functions: {(schema.data?.functions || []).join(", ")}</p>
          <dl className="mt-3 grid gap-2 text-xs">
            {(schema.data?.sources || []).map((s: any) => (
              <div key={s.name}><dt className="font-semibold">{s.name}</dt><dd className="font-mono text-zinc-500">{s.fields.join(", ")}</dd></div>
            ))}
          </dl>
        </Card>
      </div>
    </>
  );
}
