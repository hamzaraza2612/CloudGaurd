"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";
import { Card, Empty, ErrorBox, Notice, PageHeader, Pill, Spinner, Status, Table } from "@/components/ui";
import { ago } from "@/lib/format";
import { useApi } from "@/lib/hooks";

export default function Containers() {
  const { id } = useParams<{ id: string }>();
  const [removed, setRemoved] = useState(false);
  const { data, error, loading, reload, updatedAt } = useApi<any>(`/servers/${id}/containers?include_removed=${removed}`, 15000);
  if (loading) return <Spinner />;
  if (error) return <ErrorBox error={error} retry={reload} />;
  const s = data.server;
  return (
    <>
      <PageHeader crumbs={[{ href: "/servers", label: "Servers" }, { href: `/servers/${id}`, label: s.name }, { label: "Containers" }]} title="Containers"
        subtitle={s.docker_available ? `Docker ${s.docker_version} · refreshed ${updatedAt ? ago(new Date(updatedAt).toISOString()) : ""}` : undefined}
        actions={<label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={removed} onChange={(e) => setRemoved(e.target.checked)} className="h-4 w-4" /> Show removed</label>} />
      {!s.docker_available ? (
        <Empty title="Docker is not available on this server">{s.docker_error || "The agent did not detect a Docker daemon."} If Docker is installed, make sure the agent user is in the <code>docker</code> group and restart the agent.</Empty>
      ) : data.items.length === 0 ? (
        <Empty title="No containers">Docker is running but there are no containers on this host.</Empty>
      ) : (
        <Card>
          {s.connection !== "online" && <Notice tone="amber">The agent is {s.connection}; container states may be out of date.</Notice>}
          <Table head={["Name", "State", "Image", "Restarts", "Started", "Log driver", ""]}>
            {data.items.map((c: any) => (
              <tr key={c.id}>
                <td><Link className="font-semibold hover:underline" href={`/containers/${c.id}`}>{c.name}</Link><div className="font-mono text-xs text-zinc-500">{c.short_id}</div></td>
                <td><Status value={c.state} /><div className="text-xs text-zinc-500">{c.status}</div></td>
                <td className="max-w-64 truncate font-mono text-xs" title={c.image}>{c.image}</td>
                <td className="tabular-nums">{c.restart_count ?? "—"}</td>
                <td className="whitespace-nowrap text-zinc-500">{c.state === "running" ? ago(c.started_at) : "—"}</td>
                <td>{c.log_supported ? c.log_driver || "json-file" : <Pill tone="amber">{c.log_driver}: unsupported</Pill>}</td>
                <td><Link className="text-sm font-semibold text-brand hover:underline" href={`/containers/${c.id}/logs`}>Logs</Link></td>
              </tr>
            ))}
          </Table>
        </Card>
      )}
    </>
  );
}
