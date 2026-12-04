"use client";

import { useParams, useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { useTimeRange } from "@/components/prefs";
import { QueryResult, QueryViz, Viz } from "@/components/QueryViz";
import { useSession } from "@/components/session";
import { Button, Card, Confirm, ErrorBox, Field, Input, PageHeader, Select, Spinner, cx } from "@/components/ui";
import { api } from "@/lib/api";
import { useApi } from "@/lib/hooks";

type W = { id: string; title: string; query: string; viz: Viz; x: number; y: number; w: number; h: number; unit?: string | null };

const SPAN: Record<number, string> = { 3: "xl:col-span-3", 4: "xl:col-span-4", 6: "xl:col-span-6", 8: "xl:col-span-8", 12: "xl:col-span-12" };

/** Queries without SINCE follow the global time picker. */
function withRange(q: string, minutes: number) {
  return /\bsince\b/i.test(q) ? q : `${q} SINCE ${minutes} minutes ago`;
}

function WidgetView({ w, minutes, tz, version }: { w: W; minutes: number; tz: string; version: number }) {
  const [res, setRes] = useState<QueryResult | null>(null);
  const [err, setErr] = useState<string>("");
  useEffect(() => {
    let alive = true;
    const load = () => api<QueryResult>("/query", { method: "POST", body: { query: withRange(w.query, minutes) } })
      .then((r) => { if (alive) { setRes(r); setErr(""); } }).catch((e) => alive && setErr(e?.message || "Query failed"));
    load();
    const t = setInterval(() => document.visibilityState === "visible" && load(), 60000);
    return () => { alive = false; clearInterval(t); };
  }, [w.query, minutes, version]);
  if (err) return <p className="text-sm text-red-600">{err}</p>;
  if (!res) return <Spinner />;
  return <QueryViz result={res} viz={w.viz} tz={tz} unit={w.unit} height={Math.max(120, w.h * 52 - 70)} />;
}

const blank = (): W => ({ id: `w${Date.now().toString(36)}`, title: "", query: "SELECT count(*) FROM Transaction TIMESERIES", viz: "line", x: 0, y: 0, w: 6, h: 4 });

export default function DashboardPage() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const { tz, can } = useSession();
  const { minutes } = useTimeRange();
  const d = useApi<any>(`/dashboards/${id}`);
  const [edit, setEdit] = useState<W | null>(null);
  const [err, setErr] = useState<unknown>(null);
  const [del, setDel] = useState(false);
  const [version, setVersion] = useState(0);
  if (d.loading) return <Spinner />;
  if (d.error) return <ErrorBox error={d.error} retry={d.reload} />;
  const widgets: W[] = [...d.data.widgets].sort((a: W, b: W) => a.y - b.y || a.x - b.x);
  const saveWidgets = async (ws: W[]) => {
    setErr(null);
    // keep a simple reading order: y increases with position
    const laid = ws.map((w, i) => ({ ...w, x: 0, y: i * 4 }));
    try { await api(`/dashboards/${id}`, { method: "PATCH", body: { widgets: laid } }); await d.reload(); return true; } catch (e) { setErr(e); return false; }
  };
  const move = (i: number, dir: -1 | 1) => {
    const ws = [...widgets];
    const j = i + dir;
    if (j < 0 || j >= ws.length) return;
    [ws[i], ws[j]] = [ws[j], ws[i]];
    saveWidgets(ws);
  };
  const editor = can("operator");
  return (
    <>
      <PageHeader crumbs={[{ href: "/dashboards", label: "Dashboards" }, { label: d.data.name }]} title={d.data.name} subtitle={d.data.description}
        actions={<>
          <Button variant="ghost" onClick={() => setVersion((v) => v + 1)}>Refresh</Button>
          {editor && <Button onClick={() => setEdit(blank())}>Add widget</Button>}
          {editor && <Button variant="danger" onClick={() => setDel(true)}>Delete</Button>}
        </>} />
      <ErrorBox error={err} />
      {edit && (
        <Card className="mb-4" title={widgets.some((w) => w.id === edit.id) ? "Edit widget" : "New widget"}>
          <form className="grid gap-3" onSubmit={async (e) => {
            e.preventDefault();
            const exists = widgets.some((w) => w.id === edit.id);
            const ws = exists ? widgets.map((w) => (w.id === edit.id ? edit : w)) : [...widgets, edit];
            if (await saveWidgets(ws)) setEdit(null);
          }}>
            <Field label="Title"><Input required value={edit.title} maxLength={120} onChange={(e) => setEdit({ ...edit, title: e.target.value })} /></Field>
            <Field label="CGQL query" hint="Leave out SINCE to follow the time picker. Try queries on the Query page first.">
              <textarea required value={edit.query} rows={3} maxLength={2000} spellCheck={false} onChange={(e) => setEdit({ ...edit, query: e.target.value })}
                className="w-full rounded-lg border border-zinc-300 bg-white p-3 font-mono text-sm dark:border-zinc-700 dark:bg-zinc-950" />
            </Field>
            <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
              <Field label="Chart"><Select value={edit.viz} onChange={(e) => setEdit({ ...edit, viz: e.target.value as Viz })}>{["line", "area", "bar", "pie", "number", "table"].map((v) => <option key={v}>{v}</option>)}</Select></Field>
              <Field label="Width"><Select value={edit.w} onChange={(e) => setEdit({ ...edit, w: Number(e.target.value) })}><option value={3}>Quarter</option><option value={4}>Third</option><option value={6}>Half</option><option value={8}>Two thirds</option><option value={12}>Full</option></Select></Field>
              <Field label="Height"><Select value={edit.h} onChange={(e) => setEdit({ ...edit, h: Number(e.target.value) })}>{[2, 3, 4, 6, 8].map((h) => <option key={h} value={h}>{h}</option>)}</Select></Field>
              <Field label="Unit"><Select value={edit.unit || ""} onChange={(e) => setEdit({ ...edit, unit: e.target.value || null })}><option value="">Auto</option><option value="ms">ms</option><option value="%">%</option><option value="B">bytes</option><option value="B/s">bytes/s</option></Select></Field>
            </div>
            <div className="flex gap-2"><Button type="submit">Save widget</Button><Button type="button" variant="ghost" onClick={() => setEdit(null)}>Cancel</Button></div>
          </form>
        </Card>
      )}
      {widgets.length === 0 ? <Card><p className="text-sm text-zinc-500">This dashboard is empty. {editor ? "Add a widget to start." : ""}</p></Card> : (
        <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
          {widgets.map((w, i) => (
            <Card key={w.id} className={cx("min-w-0", SPAN[w.w] || "xl:col-span-6")} title={w.title}
              actions={editor && <div className="flex gap-1 text-xs">
                <button type="button" className="px-1 text-zinc-500 hover:text-brand" aria-label="Move earlier" onClick={() => move(i, -1)}>↑</button>
                <button type="button" className="px-1 text-zinc-500 hover:text-brand" aria-label="Move later" onClick={() => move(i, 1)}>↓</button>
                <button type="button" className="px-1 text-zinc-500 hover:text-brand" onClick={() => setEdit(w)}>Edit</button>
                <button type="button" className="px-1 text-zinc-500 hover:text-red-600" onClick={() => saveWidgets(widgets.filter((x) => x.id !== w.id))}>Remove</button>
              </div>}>
              <div style={{ minHeight: w.h * 52 - 60 }}><WidgetView w={w} minutes={minutes} tz={tz} version={version} /></div>
            </Card>
          ))}
        </div>
      )}
      <Confirm open={del} title="Delete this dashboard?" body="Its widgets are deleted too. The data they show is not affected." confirmLabel="Delete"
        onClose={() => setDel(false)} onConfirm={async () => { await api(`/dashboards/${id}`, { method: "DELETE" }); router.push("/dashboards"); }} />
    </>
  );
}
