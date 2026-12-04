"use client";

import { useParams } from "next/navigation";
import { useEffect, useState } from "react";

type Page = {
  title: string; description: string | null; organization: string; status: "operational" | "partial_outage" | "major_outage"; generated_at: string;
  monitors: { name: string; state: string; uptime_30d: number | null; days: { date: string; uptime: number | null }[] }[];
  incidents: { monitor: string; title: string; started_at: string; resolved_at: string | null; ongoing: boolean }[];
};

const BANNER = {
  operational: ["All systems operational", "bg-emerald-600"],
  partial_outage: ["Some systems are down", "bg-amber-500"],
  major_outage: ["Major outage", "bg-red-600"],
} as const;

function fmt(iso: string) {
  return new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" }).format(new Date(iso));
}

export default function PublicStatus() {
  const { slug } = useParams<{ slug: string }>();
  const [data, setData] = useState<Page | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let alive = true;
    const load = () => fetch(`/api/v1/public/status/${encodeURIComponent(slug)}`, { cache: "no-store" })
      .then(async (r) => { if (!r.ok) throw new Error(r.status === 404 ? "This status page does not exist." : "Could not load status."); return r.json(); })
      .then((d) => alive && (setData(d), setError("")))
      .catch((e) => alive && setError(e.message));
    load();
    const t = setInterval(load, 60000);
    return () => { alive = false; clearInterval(t); };
  }, [slug]);

  if (error) return <main className="mx-auto max-w-3xl px-4 py-16 text-center text-zinc-600">{error}</main>;
  if (!data) return <main className="mx-auto max-w-3xl px-4 py-16 text-center text-zinc-500">Loading…</main>;
  const [label, color] = BANNER[data.status];
  return (
    <main className="mx-auto max-w-3xl px-4 py-10">
      <h1 className="text-3xl font-bold tracking-tight">{data.title}</h1>
      {data.description && <p className="mt-1 text-zinc-600 dark:text-zinc-400">{data.description}</p>}
      <div className={`mt-6 rounded-xl px-5 py-4 text-lg font-semibold text-white ${color}`}>{label}</div>
      <section className="mt-6 divide-y divide-zinc-200 rounded-xl border border-zinc-200 bg-white dark:divide-zinc-800 dark:border-zinc-800 dark:bg-zinc-900">
        {data.monitors.length === 0 && <p className="p-5 text-sm text-zinc-500">No services are listed yet.</p>}
        {data.monitors.map((m) => (
          <div key={m.name} className="p-5">
            <div className="flex items-center justify-between gap-2">
              <span className="font-medium">{m.name}</span>
              <span className={m.state === "down" ? "text-sm font-medium text-red-600" : "text-sm font-medium text-emerald-700"}>{m.state === "down" ? "Down" : "Operational"}</span>
            </div>
            <div className="mt-3 flex h-8 gap-[2px]" aria-label={`${m.name} daily uptime, last 30 days`}>
              {m.days.map((d) => (
                <div key={d.date} title={`${d.date}: ${d.uptime === null ? "no data" : d.uptime + "%"}`}
                  className={`flex-1 rounded-sm ${d.uptime === null ? "bg-zinc-200 dark:bg-zinc-800" : d.uptime >= 99.9 ? "bg-emerald-500" : d.uptime >= 99 ? "bg-amber-400" : "bg-red-500"}`} />
              ))}
            </div>
            <div className="mt-1 flex justify-between text-xs text-zinc-500"><span>30 days ago</span><span>{m.uptime_30d === null ? "—" : `${m.uptime_30d}% uptime`}</span><span>Today</span></div>
          </div>
        ))}
      </section>
      <h2 className="mt-10 text-lg font-semibold">Recent incidents</h2>
      {data.incidents.length === 0 ? <p className="mt-2 text-sm text-zinc-500">No incidents in the last 14 days.</p> : (
        <ul className="mt-3 grid gap-3">
          {data.incidents.map((i, k) => (
            <li key={k} className="rounded-xl border border-zinc-200 p-4 dark:border-zinc-800">
              <div className="font-medium">{i.title}</div>
              <div className="text-sm text-zinc-500">{fmt(i.started_at)} — {i.ongoing ? <span className="font-medium text-red-600">ongoing</span> : i.resolved_at ? `resolved ${fmt(i.resolved_at)}` : "resolved"}</div>
            </li>
          ))}
        </ul>
      )}
      <p className="mt-10 text-center text-xs text-zinc-400">Updated {fmt(data.generated_at)} · Powered by CloudGuard</p>
    </main>
  );
}
