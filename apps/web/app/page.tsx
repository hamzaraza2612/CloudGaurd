import Link from "next/link";
import { redirect } from "next/navigation";
import { Logo } from "@/components/AppShell";

const FEATURES = [
  ["Server health", "CPU, memory, disk, load, uptime and network for every Linux server, with history and stale-data warnings."],
  ["Docker visibility", "Every container on every host: state, image, restarts and log driver, refreshed automatically."],
  ["Container logs", "Live tail, search, date picker and download. One file per container per UTC day, kept for 7 days."],
  ["Alerts", "Offline servers, CPU, memory, disk and crashing containers, with acknowledge and resolve history."],
  ["Teams and roles", "Owner, Admin, Operator and Viewer roles enforced on the server, with a full audit trail."],
  ["Safe by design", "Outbound-only agent, no remote shell, per-server revocable credentials and strict tenant isolation."],
];

export const dynamic = "force-dynamic";

/** A company's own install has no marketing page: go straight to sign-in (or first-run setup). */
async function edition(): Promise<{ edition: string; needs_setup: boolean } | null> {
  try {
    const r = await fetch(`${process.env.API_INTERNAL_URL || "http://localhost:8000"}/api/v1/setup`, { cache: "no-store" });
    return r.ok ? await r.json() : null;
  } catch {
    return null;
  }
}

export default async function Landing() {
  const e = await edition();
  if (e?.edition === "company") redirect(e.needs_setup ? "/signup" : "/signin");
  return (
    <div className="min-h-screen bg-white dark:bg-zinc-950">
      <header className="mx-auto flex max-w-[1240px] items-center justify-between px-4 py-4">
        <Logo />
        <nav className="flex gap-2">
          <Link href="/signin" className="rounded-lg px-4 py-2 text-sm font-semibold hover:bg-zinc-100 dark:hover:bg-zinc-800">Sign in</Link>
          <Link href="/signup" className="rounded-lg bg-brand px-4 py-2 text-sm font-semibold text-white hover:bg-brand-dark">Start free trial</Link>
        </nav>
      </header>
      <section className="bg-brand text-white">
        <div className="mx-auto max-w-[1240px] px-4 py-16 md:py-24">
          <h1 className="max-w-3xl text-4xl font-bold leading-tight tracking-tight md:text-5xl">Your servers, containers and their logs in one secure dashboard</h1>
          <p className="mt-4 max-w-2xl text-lg text-white/90">Install a small agent with one command. CloudGuard shows server health, every Docker container and its logs, and alerts your team when something goes wrong.</p>
          <div className="mt-8 flex flex-wrap gap-3">
            <Link href="/signup" className="rounded-lg bg-white px-5 py-3 font-semibold text-brand-dark hover:bg-brand-mist">Start free trial</Link>
            <Link href="/help" className="rounded-lg border border-white/50 px-5 py-3 font-semibold hover:bg-white/10">How installation works</Link>
          </div>
        </div>
      </section>
      <section className="mx-auto grid max-w-[1240px] gap-6 px-4 py-14 sm:grid-cols-2 lg:grid-cols-3">
        {FEATURES.map(([t, d]) => (
          <div key={t}>
            <h2 className="text-lg font-semibold">{t}</h2>
            <p className="mt-1 text-zinc-600 dark:text-zinc-400">{d}</p>
          </div>
        ))}
      </section>
      <footer className="border-t border-zinc-200 py-8 text-center text-sm text-zinc-500 dark:border-zinc-800">CloudGuard · Linux and Docker monitoring</footer>
    </div>
  );
}
