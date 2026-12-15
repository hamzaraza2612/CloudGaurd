"use client";

import Link from "next/link";
import { useState } from "react";
import { ago } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import { fmt, KEYS, KIND } from "@/components/ServerExtras";
import { Card, Empty, ErrorBox, PageHeader, Pill, Spinner, Stat, Status } from "@/components/ui";

export default function DatabasesPage() {
  const s = useApi<any>("/services", 20000);
  const [kind, setKind] = useState("");
  if (s.error) return <ErrorBox error={s.error} retry={s.reload} />;
  if (!s.data) return <Spinner />;
  const all: any[] = s.data.items || [];
  const kinds = Array.from(new Set(all.map((i) => i.kind)));
  const items = kind ? all.filter((i) => i.kind === kind) : all;
  const down = all.filter((i) => !i.ok).length;
  return (
    <>
      <PageHeader title="Databases & services" subtitle="Every database, broker and web server the agents check, on every host." />
      {all.length === 0 ? (
        <Empty title="No databases monitored yet">
          On the host that runs the database (or any host that can reach it) run{" "}
          <code className="rounded bg-zinc-100 px-1 dark:bg-zinc-800">sudo cloudguard-agent service-add --kind postgres --name main --container postgres --user cloudguard --password-file /etc/cloudguard/pg.pass</code>.
          Kinds: postgres, mysql, mssql, mongodb, redis, rabbitmq, nginx. See Help → Monitoring.
        </Empty>
      ) : (
        <>
          <div className="mb-4 grid grid-cols-2 gap-3 sm:grid-cols-4">
            <Stat label="Monitored" value={all.length} />
            <Stat label="Healthy" value={all.length - down} tone="green" />
            <Stat label="Down or stale" value={down} tone={down ? "red" : undefined} />
            <Stat label="Hosts" value={new Set(all.map((i) => i.server_id)).size} />
          </div>
          <div className="mb-3 flex flex-wrap gap-2">
            {["", ...kinds].map((k) => (
              <button key={k || "all"} onClick={() => setKind(k)}
                className={`rounded-full border px-3 py-1 text-sm ${kind === k ? "border-brand bg-brand text-white" : "border-zinc-300 dark:border-zinc-700"}`}>
                {k ? KIND[k] || k : "All"} <span className="opacity-70">{k ? all.filter((i) => i.kind === k).length : all.length}</span>
              </button>
            ))}
          </div>
          <div className="grid gap-3 lg:grid-cols-2">
            {items.map((i) => (
              <Card key={i.id}>
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="font-medium">{KIND[i.kind] || i.kind} <span className="text-zinc-500">{i.name}</span>
                    {i.data?.version && <span className="ml-2 text-xs text-zinc-500">v{String(i.data.version)}</span>}</span>
                  {i.stale ? <Pill tone="amber">No data {ago(i.last_seen_at)}</Pill> : <Status value={i.ok ? "running" : "offline"} label={i.ok ? "Healthy" : "Down"} />}
                </div>
                <p className="mt-1 text-xs text-zinc-500">on <Link className="text-brand hover:underline" href={`/servers/${i.server_id}`}>{i.server}</Link> · checked {ago(i.last_seen_at)}</p>
                {i.last_error && !i.ok && <p className="mt-1 break-words text-sm text-red-600">{i.last_error}</p>}
                <dl className="mt-2 grid grid-cols-2 gap-x-4 gap-y-1 text-sm sm:grid-cols-3">
                  {(KEYS[i.kind] || []).map(([k, label]) => <div key={k}><dt className="text-xs text-zinc-500">{label}</dt><dd className="tabular-nums">{fmt(i.data?.[k])}</dd></div>)}
                </dl>
              </Card>
            ))}
          </div>
        </>
      )}
    </>
  );
}
