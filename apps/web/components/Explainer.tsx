"use client";

import { useState } from "react";
import { api } from "@/lib/api";
import { cleanLog, dt } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import { Button, Card, ErrorBox, Pill, Spinner, cx } from "./ui";

const CONF: Record<string, "red" | "amber" | "zinc"> = { high: "red", medium: "amber", low: "zinc" };
const DOT: Record<string, string> = { critical: "bg-red-500", warning: "bg-amber-500", info: "bg-sky-500" };

export function Explainer({ alertId, tz, canRunAi }: { alertId: string; tz: string; canRunAi: boolean }) {
  const r = useApi<any>(`/alerts/${alertId}/explain`);
  const [ai, setAi] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<unknown>(null);
  if (r.loading) return <Card title="What happened"><Spinner label="Correlating metrics, containers, logs and traces…" /></Card>;
  if (r.error) return <ErrorBox error={r.error} retry={r.reload} />;
  const d = r.data;
  const latest = ai || d.ai?.latest;
  return (
    <div className="grid gap-4">
      <Card title="What happened" actions={d.ai?.available && canRunAi && (
        <Button variant="secondary" disabled={busy} onClick={async () => { setBusy(true); setErr(null); try { setAi(await api(`/alerts/${alertId}/explain/ai`, { method: "POST" })); } catch (e) { setErr(e); } finally { setBusy(false); } }}>
          {busy ? "Writing summary…" : latest ? "Rewrite AI summary" : "Explain with AI"}
        </Button>
      )}>
        <p className="text-sm font-medium">{d.summary}</p>
        <ErrorBox error={err} />
        {latest && (
          <div className="mt-3 rounded-lg border border-emerald-200 bg-brand-mist p-3 text-sm dark:border-emerald-900 dark:bg-emerald-950">
            <div className="mb-1 text-xs text-zinc-500">AI summary · {dt(latest.created_at, tz)}</div>
            <div className="whitespace-pre-wrap">{latest.text}</div>
          </div>
        )}
        {d.likely_causes.length > 0 && (
          <ol className="mt-4 grid gap-3">
            {d.likely_causes.map((c: any, i: number) => (
              <li key={c.id} className="rounded-lg border border-zinc-200 p-3 dark:border-zinc-800">
                <div className="flex flex-wrap items-center gap-2"><span className="font-semibold">{i + 1}. {c.title}</span><Pill tone={CONF[c.confidence]}>{c.confidence} confidence</Pill></div>
                {c.evidence.length > 0 && <ul className="mt-2 list-disc pl-5 text-sm text-zinc-600 dark:text-zinc-400">{c.evidence.map((e: string, k: number) => <li key={k} className="break-words">{e}</li>)}</ul>}
                <div className="mt-2 text-sm"><span className="font-medium">Try:</span>
                  <ul className="list-disc pl-5">{c.suggested_fixes.map((f: string, k: number) => <li key={k}>{f}</li>)}</ul></div>
              </li>
            ))}
          </ol>
        )}
      </Card>
      <Card title="Timeline" actions={<span className="text-xs text-zinc-500">{dt(d.window.from, tz, { timeStyle: "short" })} – {dt(d.window.to, tz, { timeStyle: "short" })}</span>}>
        <ol className="relative grid gap-2 border-l border-zinc-200 pl-4 dark:border-zinc-800">
          {d.timeline.map((t: any, i: number) => (
            <li key={i} className="relative text-sm">
              <span className={cx("absolute -left-[21px] top-1.5 h-2.5 w-2.5 rounded-full", DOT[t.severity] || "bg-zinc-400")} />
              <span className="mr-2 whitespace-nowrap text-xs text-zinc-500">{dt(t.ts, tz, { dateStyle: undefined, timeStyle: "medium" })}</span>
              <span className="mr-2 text-xs uppercase text-zinc-400">{t.kind}</span>
              <span className="break-words">{cleanLog(t.text)}</span>
            </li>
          ))}
        </ol>
      </Card>
      {d.top_log_patterns.length > 0 && (
        <Card title="Repeated errors in logs">
          <ul className="grid gap-2 text-sm">
            {d.top_log_patterns.map((g: any, i: number) => (
              <li key={i} className="rounded-lg bg-zinc-50 p-2 dark:bg-zinc-950">
                <div className="text-xs text-zinc-500">{g.container} · ×{g.count} · {g.level}</div>
                <div className="whitespace-pre-wrap break-all font-mono text-xs">{cleanLog(g.example)}</div>
              </li>
            ))}
          </ul>
        </Card>
      )}
    </div>
  );
}
