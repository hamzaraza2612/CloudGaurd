"use client";

import { useParams } from "next/navigation";
import { Fragment } from "react";
import { Card, ErrorBox, LinkButton, Notice, PageHeader, Pill, Spinner, Status } from "@/components/ui";
import { useSession } from "@/components/session";
import { dt } from "@/lib/format";
import { useApi } from "@/lib/hooks";

export default function ContainerDetail() {
  const { id } = useParams<{ id: string }>();
  const { tz } = useSession();
  const { data: c, error, loading, reload } = useApi<any>(`/containers/${id}`, 15000);
  if (loading) return <Spinner />;
  if (error) return <ErrorBox error={error} retry={reload} />;
  const rows: [string, React.ReactNode][] = [
    ["Container ID", <span key="id" className="break-all font-mono text-xs">{c.docker_id}</span>], ["Image", <span key="img" className="break-all font-mono text-xs">{c.image}</span>],
    ["Status", c.status || "—"], ["Created", dt(c.created_at, tz)], ["Started", dt(c.started_at, tz)], ["Finished", c.state !== "running" ? dt(c.finished_at, tz) : "—"],
    ["Restart count", c.restart_count ?? "—"], ["Exit code", c.exit_code ?? "—"], ["Log driver", c.log_supported ? c.log_driver || "json-file" : <Pill key="d" tone="amber">{c.log_driver} (unsupported)</Pill>],
    ["First seen", dt(c.first_seen_at, tz)], ["Last seen", dt(c.last_seen_at, tz)],
  ];
  return (
    <>
      <PageHeader crumbs={[{ href: "/servers", label: "Servers" }, { href: `/servers/${c.server.id}`, label: c.server.name }, { href: `/servers/${c.server.id}/containers`, label: "Containers" }, { label: c.name }]}
        title={<span className="flex flex-wrap items-center gap-3">{c.name} <Status value={c.state} /></span>} actions={<LinkButton href={`/containers/${id}/logs`}>View logs</LinkButton>} />
      {c.state === "removed" && <Notice tone="amber">This container was removed from the host. Retained logs stay available until they expire.</Notice>}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <Card title="Details">
          <dl className="grid grid-cols-[max-content_minmax(0,1fr)] gap-x-4 gap-y-1.5 text-sm">{rows.map(([k, v]) => <Fragment key={k}><dt className="text-zinc-500">{k}</dt><dd>{v}</dd></Fragment>)}</dl>
        </Card>
        <Card title="Labels">
          {Object.keys(c.labels).length === 0 ? <p className="text-sm text-zinc-500">No labels.</p> : (
            <dl className="grid gap-1 text-xs">{Object.entries(c.labels).map(([k, v]) => <div key={k} className="break-all"><dt className="inline font-mono text-zinc-500">{k}</dt> = <dd className="inline font-mono">{String(v)}</dd></div>)}</dl>
          )}
        </Card>
      </div>
    </>
  );
}
