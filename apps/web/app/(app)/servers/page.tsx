"use client";

import Link from "next/link";
import { Card, Empty, ErrorBox, LinkButton, PageHeader, Pill, Spinner, Status, Table } from "@/components/ui";
import { useSession } from "@/components/session";
import { ago, pct } from "@/lib/format";
import { useApi } from "@/lib/hooks";

export default function Servers() {
  const { can } = useSession();
  const { data, error, loading, reload } = useApi<any>("/servers", 15000);
  return (
    <>
      <PageHeader title="Servers" actions={can("admin") && <LinkButton href="/servers/new">+ Add server</LinkButton>} />
      {loading ? <Spinner /> : error ? <ErrorBox error={error} retry={reload} /> : data.items.length === 0 ? (
        <Empty title="No servers yet" action={can("admin") ? <LinkButton href="/servers/new">Add a server</LinkButton> : undefined}>Enroll a Linux server with a one-time token. The agent sends metrics and container logs over HTTPS.</Empty>
      ) : (
        <Card>
          <Table head={["Name", "Status", "OS", "CPU", "Memory", "Disk", "Containers", "Agent", "Last heartbeat"]}>
            {data.items.map((s: any) => {
              const live = s.connection === "online";
              return (
                <tr key={s.id}>
                  <td><Link href={`/servers/${s.id}`} className="font-semibold hover:underline">{s.name}</Link><div className="text-xs text-zinc-500">{s.hostname}</div></td>
                  <td><Status value={s.connection} /></td>
                  <td className="whitespace-nowrap">{s.os_name} {s.os_version}</td>
                  <td className="tabular-nums">{live ? pct(s.latest?.cpu_percent) : "—"}</td>
                  <td className="tabular-nums">{live ? pct(s.latest?.mem_percent) : "—"}</td>
                  <td className="tabular-nums">{pct(s.latest?.disk_percent_max)}</td>
                  <td className="tabular-nums">{s.docker_available ? s.container_count : <Pill>no Docker</Pill>}</td>
                  <td className="whitespace-nowrap">{s.agent_version || "—"}</td>
                  <td className="whitespace-nowrap text-zinc-500">{ago(s.last_seen_at)}</td>
                </tr>
              );
            })}
          </Table>
        </Card>
      )}
    </>
  );
}
