"use client";

import Link from "next/link";
import { ago, dt } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import { Card, Pill, Status, Table } from "./ui";

export const KIND: Record<string, string> = { mysql: "MySQL", postgres: "PostgreSQL", redis: "Redis", mongodb: "MongoDB", rabbitmq: "RabbitMQ", nginx: "Nginx", windows_service: "Windows services", iis: "IIS", mssql: "SQL Server", k8s_node: "Node" };
export const KEYS: Record<string, [string, string][]> = {
  mysql: [["connections", "Connections"], ["max_connections", "Max"], ["queries_per_sec", "Queries/s"], ["slow_queries_per_min", "Slow/min"], ["buffer_pool_hit_percent", "Buffer hit %"]],
  postgres: [["connections", "Connections"], ["max_connections", "Max"], ["commits_per_sec", "Commits/s"], ["cache_hit_percent", "Cache hit %"], ["longest_query_seconds", "Longest query s"]],
  redis: [["connected_clients", "Clients"], ["used_memory_bytes", "Memory (bytes)"], ["ops_per_sec", "Ops/s"], ["hit_rate_percent", "Hit %"], ["evicted_keys", "Evicted"]],
  mongodb: [["connections", "Connections"], ["ops_per_sec", "Ops/s"], ["resident_mb", "Memory MB"], ["queued_readers", "Queued reads"], ["queued_writers", "Queued writes"], ["role", "Role"]],
  rabbitmq: [["messages_ready", "Ready"], ["messages_unacked", "Unacked"], ["publish_per_sec", "Publish/s"], ["deliver_per_sec", "Deliver/s"], ["consumers", "Consumers"], ["queues_without_consumers", "Queues w/o consumer"], ["alarms", "Alarms"]],
  nginx: [["active_connections", "Active"], ["requests_per_sec", "Req/s"], ["reading", "Reading"], ["writing", "Writing"], ["waiting", "Waiting"]],
  windows_service: [["auto_total", "Auto-start"], ["running", "Running"], ["stopped", "Stopped (should run)"]],
  iis: [["current_connections", "Connections"], ["requests_per_sec", "Req/s"], ["aspnet_requests_per_sec", "ASP.NET req/s"], ["aspnet_errors_per_sec", "ASP.NET errors/s"], ["not_found_errors_per_sec", "404/s"]],
  mssql: [["user_connections", "Connections"], ["batch_requests_per_sec", "Batches/s"], ["processes_blocked", "Blocked"], ["deadlocks_per_sec", "Deadlocks/s"], ["page_life_expectancy", "Page life (s)"]],
  k8s_node: [["cpu_percent", "CPU %"], ["mem_percent", "Memory %"], ["pods", "Pods"], ["cpu_cores", "Cores"], ["kubelet", "Kubelet"]],
};

export function fmt(v: unknown) {
  if (typeof v !== "number") return v === undefined || v === null ? "—" : String(v);
  return Number.isInteger(v) ? v.toLocaleString() : v.toFixed(2);
}

export function ServerServices({ serverId }: { serverId: string }) {
  const s = useApi<any>(`/servers/${serverId}/services`, 30000);
  const items: any[] = s.data?.items || [];
  return (
    <Card title={items.some((i) => i.kind === "k8s_node") ? "Nodes" : "Databases and services"}>
      {items.length === 0 ? (
        <p className="text-sm text-zinc-500">No services monitored. On the server run <code className="rounded bg-zinc-100 px-1 dark:bg-zinc-800">sudo cloudguard-agent service-add</code> to add PostgreSQL, MySQL, SQL Server, MongoDB, Redis, RabbitMQ or Nginx.</p>
      ) : (
        <div className="grid gap-3">
          {items.map((i) => (
            <div key={i.id} className="rounded-lg border border-zinc-200 p-3 dark:border-zinc-800">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="font-medium">{KIND[i.kind] || i.kind} <span className="text-zinc-500">{i.name}</span>{i.data?.version && <span className="ml-2 text-xs text-zinc-500">v{String(i.data.version)}</span>}</span>
                {i.stale ? <Pill tone="amber">No data {ago(i.last_seen_at)}</Pill> : <Status value={i.ok ? "running" : "offline"} label={i.ok ? "Healthy" : "Down"} />}
              </div>
              {i.last_error && !i.ok && <p className="mt-1 text-sm text-red-600">{i.last_error}</p>}
              <dl className="mt-2 grid grid-cols-2 gap-x-4 gap-y-1 text-sm sm:grid-cols-5">
                {(KEYS[i.kind] || []).map(([k, label]) => <div key={k}><dt className="text-xs text-zinc-500">{label}</dt><dd className="tabular-nums">{fmt(i.data?.[k])}</dd></div>)}
              </dl>
            </div>
          ))}
        </div>
      )}
    </Card>
  );
}

export function ServerEvents({ serverId, tz }: { serverId: string; tz: string }) {
  const e = useApi<any>(`/servers/${serverId}/events`, 30000);
  const items: any[] = e.data?.items || [];
  return (
    <Card title="Container events">
      {items.length === 0 ? <p className="text-sm text-zinc-500">No starts, stops or restarts recorded yet.</p> : (
        <Table head={["When", "Container", "Event"]}>
          {items.slice(0, 30).map((x, k) => (
            <tr key={k}>
              <td className="whitespace-nowrap text-zinc-500" title={dt(x.ts, tz)}>{ago(x.ts)}</td>
              <td><Link className="text-brand hover:underline" href={`/containers/${x.container_id}`}>{x.container}</Link></td>
              <td><Status value={["stopped", "died"].includes(x.event) ? "exited" : x.event === "started" ? "running" : x.event === "removed" ? "removed" : "restarting"} label={x.event} />
                {x.data?.exit_code ? <span className="ml-2 text-xs text-zinc-500">exit {x.data.exit_code}{x.data.exit_code === 137 ? " (killed / OOM)" : ""}</span> : null}</td>
            </tr>
          ))}
        </Table>
      )}
    </Card>
  );
}
