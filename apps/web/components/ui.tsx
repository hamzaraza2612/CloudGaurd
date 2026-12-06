"use client";

import Link from "next/link";
import { ReactNode, useEffect, useRef, useState } from "react";

export function cx(...c: (string | false | null | undefined)[]) {
  return c.filter(Boolean).join(" ");
}

export function Button({ variant = "primary", className, ...p }: React.ButtonHTMLAttributes<HTMLButtonElement> & { variant?: "primary" | "secondary" | "danger" | "ghost" }) {
  const v = {
    primary: "bg-brand text-white shadow-sm shadow-brand/20 hover:bg-brand-dark disabled:bg-brand/50",
    secondary: "border border-zinc-300 bg-white text-ink hover:bg-zinc-50 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-100 dark:hover:bg-zinc-800",
    danger: "bg-red-600 text-white hover:bg-red-700 disabled:bg-red-300",
    ghost: "text-zinc-700 hover:bg-zinc-100 dark:text-zinc-300 dark:hover:bg-zinc-800",
  }[variant];
  return <button {...p} className={cx("inline-flex min-h-9 items-center justify-center gap-2 rounded-lg px-3.5 text-sm font-medium transition disabled:cursor-not-allowed focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand", v, className)} />;
}

export function LinkButton({ href, children, variant = "primary" }: { href: string; children: ReactNode; variant?: "primary" | "secondary" }) {
  return (
    <Link href={href} className={cx("inline-flex min-h-9 items-center justify-center gap-1.5 rounded-lg px-3.5 text-sm font-medium", variant === "primary" ? "bg-brand text-white shadow-sm shadow-brand/20 hover:bg-brand-dark" : "border border-zinc-300 bg-white hover:bg-zinc-50 dark:border-zinc-700 dark:bg-zinc-900")}>
      {children}
    </Link>
  );
}

export function Card({ title, actions, children, className }: { title?: ReactNode; actions?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <section className={cx("min-w-0 rounded-xl border border-zinc-200/80 bg-white p-4 shadow-[0_1px_2px_rgba(16,24,40,0.04)] dark:border-zinc-800 dark:bg-zinc-900/70 dark:shadow-none", className)}>
      {(title || actions) && (
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          {title && <h2 className="text-[13px] font-semibold text-zinc-800 dark:text-zinc-200">{title}</h2>}
          {actions}
        </div>
      )}
      {children}
    </section>
  );
}

export function PageHeader({ title, crumbs, actions, subtitle }: { title: ReactNode; crumbs?: { href?: string; label: string }[]; actions?: ReactNode; subtitle?: ReactNode }) {
  return (
    <div className="mb-5">
      {crumbs && (
        <nav aria-label="Breadcrumb" className="mb-1 flex flex-wrap gap-1 text-sm text-zinc-500">
          {crumbs.map((c, i) => (
            <span key={i}>
              {c.href ? <Link className="hover:underline" href={c.href}>{c.label}</Link> : c.label}
              {i < crumbs.length - 1 && <span className="mx-1">/</span>}
            </span>
          ))}
        </nav>
      )}
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-[22px] font-semibold tracking-tight">{title}</h1>
          {subtitle && <p className="mt-1 text-sm text-zinc-500">{subtitle}</p>}
        </div>
        {actions && <div className="flex flex-wrap gap-2">{actions}</div>}
      </div>
    </div>
  );
}

const STATE_COLORS: Record<string, string> = {
  online: "text-brand", running: "text-brand", active: "text-brand", resolved: "text-brand", trialing: "text-sky-600",
  offline: "text-red-600", exited: "text-red-600", dead: "text-red-600", critical: "text-red-600", triggered: "text-red-600", revoked: "text-red-600", expired: "text-red-600", canceled: "text-red-600",
  restarting: "text-amber-600", warning: "text-amber-600", paused: "text-amber-600", acknowledged: "text-amber-600", past_due: "text-amber-600", pending: "text-zinc-500",
  disabled: "text-zinc-500", removed: "text-zinc-500", created: "text-zinc-500", info: "text-sky-600",
};

export function Status({ value, label }: { value: string; label?: string }) {
  return (
    <span className={cx("inline-flex items-center gap-1.5 whitespace-nowrap text-sm font-medium", STATE_COLORS[value] || "text-zinc-500")}>
      <span aria-hidden className="h-2 w-2 rounded-full bg-current" />
      {label || value.replace("_", " ")}
    </span>
  );
}

export function Pill({ children, tone = "zinc" }: { children: ReactNode; tone?: "zinc" | "green" | "amber" | "red" }) {
  const t = { zinc: "bg-zinc-100 text-zinc-700 dark:bg-zinc-800 dark:text-zinc-300", green: "bg-brand-mist text-brand-dark dark:bg-emerald-950 dark:text-emerald-300", amber: "bg-amber-50 text-amber-800 dark:bg-amber-950 dark:text-amber-300", red: "bg-red-50 text-red-700 dark:bg-red-950 dark:text-red-300" }[tone];
  return <span className={cx("inline-block whitespace-nowrap rounded-full px-2 py-0.5 text-xs font-medium", t)}>{children}</span>;
}

export function Meter({ value }: { value: number | null | undefined }) {
  const v = Math.max(0, Math.min(100, value ?? 0));
  const color = v >= 90 ? "bg-red-500" : v >= 75 ? "bg-amber-500" : "bg-brand";
  return (
    <div className="h-1.5 min-w-16 overflow-hidden rounded bg-zinc-100 dark:bg-zinc-800" role="meter" aria-valuenow={v} aria-valuemin={0} aria-valuemax={100}>
      {value !== null && value !== undefined && <div className={cx("h-full", color)} style={{ width: `${v}%` }} />}
    </div>
  );
}

export function Spinner({ label = "Loading…" }: { label?: string }) {
  return (
    <div className="flex items-center gap-2 py-6 text-sm text-zinc-500" role="status">
      <span className="h-4 w-4 animate-spin rounded-full border-2 border-zinc-300 border-t-brand" />
      {label}
    </div>
  );
}

export function ErrorBox({ error, retry }: { error: unknown; retry?: () => void }) {
  if (!error) return null;
  const msg = error instanceof Error ? error.message : String(error);
  return (
    <div role="alert" className="my-3 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-800 dark:border-red-900 dark:bg-red-950 dark:text-red-200">
      <span>{msg}</span>
      {retry && <Button variant="secondary" onClick={retry}>Retry</Button>}
    </div>
  );
}

export function Notice({ children, tone = "green" }: { children: ReactNode; tone?: "green" | "amber" }) {
  return <div className={cx("my-3 rounded-lg border px-3 py-2 text-sm", tone === "green" ? "border-emerald-200 bg-brand-mist text-emerald-900 dark:border-emerald-900 dark:bg-emerald-950 dark:text-emerald-200" : "border-amber-200 bg-amber-50 text-amber-900 dark:border-amber-900 dark:bg-amber-950 dark:text-amber-200")}>{children}</div>;
}

export function Empty({ title, children, action }: { title: string; children?: ReactNode; action?: ReactNode }) {
  return (
    <div className="rounded-xl border border-dashed border-zinc-300 px-6 py-10 text-center dark:border-zinc-700">
      <h3 className="text-lg font-semibold">{title}</h3>
      {children && <div className="mx-auto mt-2 max-w-prose text-sm text-zinc-500">{children}</div>}
      {action && <div className="mt-4">{action}</div>}
    </div>
  );
}

export function Field({ label, hint, children }: { label: string; hint?: ReactNode; children: ReactNode }) {
  return (
    <label className="grid gap-1 text-sm">
      <span className="font-medium">{label}</span>
      {children}
      {hint && <span className="text-xs text-zinc-500">{hint}</span>}
    </label>
  );
}

export const inputCls = "min-h-10 w-full rounded-lg border border-zinc-300 bg-white px-3 text-base text-ink focus:border-brand focus:outline-none focus:ring-2 focus:ring-brand/30 dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-100";

export function Input(p: React.InputHTMLAttributes<HTMLInputElement>) {
  return <input {...p} className={cx(inputCls, p.className)} />;
}

export function Select(p: React.SelectHTMLAttributes<HTMLSelectElement>) {
  return <select {...p} className={cx(inputCls, "pr-8", p.className)} />;
}

export function Confirm({ open, title, body, confirmLabel = "Confirm", danger = true, onConfirm, onClose }: {
  open: boolean; title: string; body: ReactNode; confirmLabel?: string; danger?: boolean; onConfirm: () => Promise<void> | void; onClose: () => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<unknown>(null);
  useEffect(() => {
    const d = ref.current;
    if (!d) return;
    if (open && !d.open) d.showModal();
    if (!open && d.open) d.close();
  }, [open]);
  return (
    <dialog ref={ref} onClose={onClose} className="w-[min(92vw,460px)] rounded-xl border border-zinc-200 bg-white p-5 text-ink shadow-xl backdrop:bg-black/40 dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-100">
      <h2 className="text-lg font-semibold">{title}</h2>
      <div className="mt-2 text-sm text-zinc-600 dark:text-zinc-400">{body}</div>
      <ErrorBox error={err} />
      <div className="mt-5 flex justify-end gap-2">
        <Button variant="secondary" onClick={onClose} disabled={busy}>Cancel</Button>
        <Button variant={danger ? "danger" : "primary"} disabled={busy} onClick={async () => {
          setBusy(true);
          setErr(null);
          try {
            await onConfirm();
            onClose();
          } catch (e) {
            setErr(e);
          } finally {
            setBusy(false);
          }
        }}>{busy ? "Working…" : confirmLabel}</Button>
      </div>
    </dialog>
  );
}

export function Table({ head, children }: { head: ReactNode[]; children: ReactNode }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full border-collapse text-sm">
        <thead>
          <tr>{head.map((h, i) => <th key={i} className="whitespace-nowrap border-b border-zinc-200 px-2 py-2 text-left text-[11px] font-semibold uppercase tracking-wide text-zinc-500 dark:border-zinc-800">{h}</th>)}</tr>
        </thead>
        <tbody className="[&>tr>td]:border-b [&>tr>td]:border-zinc-100 [&>tr>td]:px-2 [&>tr>td]:py-2.5 dark:[&>tr>td]:border-zinc-800">{children}</tbody>
      </table>
    </div>
  );
}

export function Stat({ label, value, sub, tone }: { label: string; value: ReactNode; sub?: ReactNode; tone?: "green" | "red" | "amber" }) {
  return (
    <div className="rounded-xl border border-zinc-200/80 bg-white p-4 shadow-[0_1px_2px_rgba(16,24,40,0.04)] dark:border-zinc-800 dark:bg-zinc-900/70 dark:shadow-none">
      <div className="text-xs font-medium text-zinc-500">{label}</div>
      <div className={cx("mt-1 text-2xl font-semibold tabular-nums", tone === "green" && "text-brand", tone === "red" && "text-red-600", tone === "amber" && "text-amber-600")}>{value}</div>
      {sub && <div className="mt-1 text-xs text-zinc-500">{sub}</div>}
    </div>
  );
}
