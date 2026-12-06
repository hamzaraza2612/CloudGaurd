"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { CheckCircle2, ChevronRight, Circle, Rocket, X } from "lucide-react";
import { useSession } from "@/components/session";
import { Card } from "@/components/ui";
import { useApi } from "@/lib/hooks";

/** Short set-up checklist on the overview. Hidden once everything is done, or when the person dismisses it. */
export function GettingStarted() {
  const { me, can } = useSession();
  const key = `cg-onboarding-hidden:${me?.active_organization?.id || ""}`;
  const [hidden, setHidden] = useState(true);
  useEffect(() => { setHidden(localStorage.getItem(key) === "1"); }, [key]);
  const d = useApi<any>(hidden ? null : "/onboarding", 60000);
  if (hidden || !d.data) return null;
  const steps: any[] = (d.data.steps || []).filter((s: any) => s.done || can(s.role));
  const done = steps.filter((s) => s.done).length;
  if (!steps.length || done === steps.length) return null;
  const next = steps.find((s) => !s.done);
  return (
    <Card className="mb-4" title={<span className="flex items-center gap-2"><Rocket size={15} className="text-brand" aria-hidden />Get set up · {done} of {steps.length} done</span>}
      actions={<button type="button" aria-label="Hide the set-up checklist" className="rounded p-1 text-zinc-400 hover:text-zinc-700 dark:hover:text-zinc-200"
        onClick={() => { localStorage.setItem(key, "1"); setHidden(true); }}><X size={16} aria-hidden /></button>}>
      <div className="mb-3 h-1.5 overflow-hidden rounded-full bg-zinc-100 dark:bg-zinc-800" role="progressbar" aria-valuemin={0} aria-valuemax={steps.length} aria-valuenow={done}>
        <div className="h-full rounded-full bg-brand transition-all" style={{ width: `${(100 * done) / steps.length}%` }} />
      </div>
      <ol className="grid gap-1 md:grid-cols-2">
        {steps.map((s) => (
          <li key={s.id}>
            <Link href={s.href} className={`flex items-start gap-3 rounded-lg px-2 py-2 hover:bg-zinc-50 dark:hover:bg-zinc-800/60 ${s.id === next?.id ? "bg-brand/5 ring-1 ring-brand/30" : ""}`}>
              {s.done ? <CheckCircle2 size={18} className="mt-0.5 shrink-0 text-brand" aria-label="Done" /> : <Circle size={18} className="mt-0.5 shrink-0 text-zinc-300 dark:text-zinc-600" aria-label="To do" />}
              <span className="min-w-0 flex-1">
                <span className={`block text-sm font-medium ${s.done ? "text-zinc-500 line-through decoration-zinc-300" : ""}`}>{s.title}</span>
                {!s.done && <span className="block text-xs text-zinc-500">{s.detail}</span>}
              </span>
              {!s.done && <ChevronRight size={16} className="mt-0.5 shrink-0 text-zinc-400" aria-hidden />}
            </Link>
          </li>
        ))}
      </ol>
    </Card>
  );
}
