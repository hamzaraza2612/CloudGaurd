"use client";

import { cleanLog, dt } from "@/lib/format";
import { cx } from "./ui";

const LEVEL: Record<string, string> = { error: "text-red-600 dark:text-red-400", fatal: "text-red-600 dark:text-red-400", critical: "text-red-600 dark:text-red-400", warn: "text-amber-600", warning: "text-amber-600" };

/** Log lines linked to a trace (OTLP logs or agent logs that carry a trace_id). */
export function LogLines({ logs, tz, onSpan }: { logs: { ts: string; level?: string | null; message: string; span_id?: string | null; service?: string | null }[]; tz: string; onSpan?: (id: string) => void }) {
  if (!logs?.length) {
    return <p className="text-sm text-zinc-500">No log lines from this request. The app logs nothing during it, or its log level filters the lines out (ASP.NET Core apps often set <code>Microsoft.AspNetCore</code> to <code>Warning</code>). Lines your code writes with <code>ILogger</code> while handling the request appear here, linked to the trace.</p>;
  }
  return (
    <div className="max-h-96 overflow-auto rounded-lg bg-zinc-50 p-2 font-mono text-xs leading-5 dark:bg-zinc-950">
      {logs.map((l, i) => (
        <div key={i} className="flex gap-2 whitespace-pre-wrap break-all">
          <span className="shrink-0 text-zinc-500">{dt(l.ts, tz, { hour: "2-digit", minute: "2-digit", second: "2-digit" })}</span>
          {l.level && <span className={cx("w-12 shrink-0 uppercase", LEVEL[l.level.toLowerCase()])}>{l.level.slice(0, 5)}</span>}
          {l.service && <span className="shrink-0 text-zinc-500">{l.service}</span>}
          <span className="min-w-0 flex-1">{cleanLog(l.message)}</span>
          {l.span_id && onSpan && <button type="button" className="shrink-0 text-brand hover:underline" onClick={() => onSpan(l.span_id!)}>span</button>}
        </div>
      ))}
    </div>
  );
}
