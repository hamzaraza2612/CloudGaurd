"use client";

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useState } from "react";
import { LineChart } from "@/components/LineChart";
import { ServerEvents, ServerServices } from "@/components/ServerExtras";
import { Button, Card, Confirm, ErrorBox, Input, LinkButton, Meter, Notice, PageHeader, Pill, Spinner, Stat, Status, Table, cx } from "@/components/ui";
import { useSession } from "@/components/session";
import { api } from "@/lib/api";
import { ago, bytes, dt, duration, pct } from "@/lib/format";
import { useApi } from "@/lib/hooks";

const RANGES = ["1h", "6h", "24h", "7d"] as const;

export default function ServerDetail() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const { can, tz } = useSession();
  const [range, setRange] = useState<(typeof RANGES)[number]>("6h");
  const srv = useApi<any>(`/servers/${id}`, 15000);
  const m = useApi<any>(`/servers/${id}/metrics?range=${range}`, 30000);
  const [confirm, setConfirm] = useState<null | "revoke" | "delete" | "disable">(null);
  const [rename, setRename] = useState<string | null>(null);
  const [err, setErr] = useState<unknown>(null);

  if (srv.loading) return <Spinner />;
  if (srv.error) return <ErrorBox error={srv.error} retry={srv.reload} />;
  const s = srv.data;
  const l = s.latest;
  const live = s.connection === "online";
  const stale = l && (Date.now() - new Date(l.ts).getTime()) / 1000 > s.offline_after_seconds;
  const pts = (k: string) => (m.data?.points || []).map((p: any) => ({ ts: p.ts, v: p[k] }));
  const act = async (fn: () => Promise<any>) => { setErr(null); try { await fn(); await srv.reload(); } catch (e) { setErr(e); } };

  return (
    <>
      <PageHeader
        crumbs={[{ href: "/servers", label: "Servers" }, { label: s.name }]}
        title={<span className="flex flex-wrap items-center gap-3">{s.name} <Status value={s.connection} /></span>}
        subtitle={`${s.hostname || "unknown host"} · last heartbeat ${ago(s.last_seen_at)} · agent ${s.agent_version || "—"}`}
        actions={<>
          <LinkButton href={`/servers/${id}/containers`}>Containers{s.docker_available ? ` (${s.container_count})` : ""}</LinkButton>
          {can("admin") && s.status !== "revoked" && <>
            <Button variant="secondary" onClick={() => setRename(s.name)}>Rename</Button>
            {s.status === "disabled" ? <Button variant="secondary" onClick={() => act(() => api(`/servers/${id}`, { method: "PATCH", body: { status: "active" } }))}>Enable</Button>
              : <Button variant="secondary" onClick={() => setConfirm("disable")}>Disable</Button>}
            <Button variant="secondary" onClick={() => setConfirm("revoke")}>Revoke agent</Button>
          </>}
          {can("admin") && <Button variant="danger" onClick={() => setConfirm("delete")}>Delete</Button>}
        </>}
      />
      <ErrorBox error={err} />
      {s.connection === "pending" && <Notice tone="amber">The agent enrolled but has not sent a heartbeat yet. Check <code>journalctl -u cloudguard-agent</code> on the server.</Notice>}
      {s.connection === "offline" && <Notice tone="amber">No heartbeat for {ago(s.last_seen_at)}. Values below are the last ones received and may be out of date.</Notice>}
      {s.status === "revoked" && <Notice tone="amber">This server&apos;s agent credential was revoked. Enroll the host again to resume monitoring.</Notice>}
      {rename !== null && (
        <Card className="mb-4" title="Rename server">
          <form className="flex flex-wrap gap-2" onSubmit={(e) => { e.preventDefault(); act(() => api(`/servers/${id}`, { method: "PATCH", body: { name: rename } })).then(() => setRename(null)); }}>
            <Input id="rename" value={rename} onChange={(e) => setRename(e.target.value)} maxLength={120} required className="max-w-sm" />
            <Button type="submit">Save</Button><Button variant="ghost" type="button" onClick={() => setRename(null)}>Cancel</Button>
          </form>
        </Card>
      )}
      <div className={cx("mb-5 grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6", stale && "opacity-60")}>
        <Stat label="CPU" value={live ? pct(l?.cpu_percent) : "—"} />
        <Stat label="Memory" value={pct(l?.mem_percent)} sub={l ? `${bytes(l.mem_used)} of ${bytes(l.mem_total)}` : undefined} />
        <Stat label="Disk (fullest)" value={pct(l?.disk_percent_max)} />
        <Stat label="Load 1 / 5 / 15" value={l ? `${l.load1}` : "—"} sub={l ? `${l.load5} / ${l.load15}` : undefined} />
        <Stat label="Uptime" value={duration(l?.uptime_seconds)} />
        <Stat label="Network" value={l?.net_rx_rate != null ? `${bytes(l.net_rx_rate)}/s` : "—"} sub={l?.net_tx_rate != null ? `↑ ${bytes(l.net_tx_rate)}/s` : "receive / send"} />
      </div>
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <span className="text-sm text-zinc-500">Range</span>
        {RANGES.map((r) => <Button key={r} variant={r === range ? "primary" : "secondary"} className="min-h-9 px-3" onClick={() => setRange(r)}>{r}</Button>)}
        <span className="text-xs text-zinc-500">Times shown in {tz}{l ? ` · latest sample ${dt(l.ts, tz)}` : ""}</span>
      </div>
      {m.error && <ErrorBox error={m.error} />}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        {[["CPU %", "cpu_percent"], ["Memory %", "mem_percent"], ["Disk % (fullest)", "disk_percent"], ["Load (1 min)", "load1"]].map(([t, k]) => (
          <Card key={k} title={t}>{m.loading ? <Spinner /> : <LineChart points={pts(k)} max={k === "load1" ? undefined : 100} unit={k === "load1" ? "" : "%"} tz={tz} bucketSeconds={m.data.bucket_seconds} />}</Card>
        ))}
        <Card title="Network receive (bytes/s)">{m.loading ? <Spinner /> : <LineChart points={pts("net_rx_rate")} unit="B/s" tz={tz} bucketSeconds={m.data.bucket_seconds} />}</Card>
        <Card title="Filesystems">
          {(l?.disks || []).length === 0 ? <p className="text-sm text-zinc-500">No filesystem data yet.</p> : (
            <Table head={["Mount", "Type", "Used", "Size", ""]}>
              {l.disks.map((d: any) => <tr key={d.mount}><td className="font-mono text-xs">{d.mount}</td><td>{d.fstype}</td><td className="tabular-nums">{pct(d.percent)}</td><td className="whitespace-nowrap">{bytes(d.total)}</td><td className="w-28"><Meter value={d.percent} /></td></tr>)}
            </Table>
          )}
        </Card>
      </div>
      <div className="mt-4 grid grid-cols-1 gap-4 lg:grid-cols-2">
        <Card title="Host">
          <dl className="grid grid-cols-[max-content_minmax(0,1fr)] gap-x-4 gap-y-1.5 text-sm">
            <dt className="text-zinc-500">OS</dt><dd>{s.os_name} {s.os_version}</dd>
            <dt className="text-zinc-500">Kernel</dt><dd>{s.kernel || "—"}</dd>
            <dt className="text-zinc-500">Architecture</dt><dd>{s.arch || "—"}</dd>
            <dt className="text-zinc-500">IP addresses</dt><dd>{s.ip_addresses.join(", ") || "—"}</dd>
            <dt className="text-zinc-500">Docker</dt><dd>{s.docker_available ? `Connected (${s.docker_version})` : s.docker_error || "Not detected"}</dd>
            <dt className="text-zinc-500">Interfaces</dt><dd>{(l?.interfaces || []).filter((i: any) => i.name !== "lo").map((i: any) => `${i.name} ${i.up ? "up" : "down"}`).join(", ") || "—"}</dd>
            <dt className="text-zinc-500">Enrolled</dt><dd>{dt(s.created_at, tz)}</dd>
            <dt className="text-zinc-500">Interval</dt><dd>{s.collect_interval}s</dd>
          </dl>
        </Card>
        <Card title="Container log collection">
          <p className="text-sm">{s.log_collection_effective ? <Pill tone="green">Enabled</Pill> : <Pill>Disabled</Pill>} <span className="ml-1 text-zinc-500">Logs are kept for 7 UTC calendar days, then deleted.</span></p>
          {!s.log_collection_enabled || s.log_collection_effective ? null : <p className="mt-1 text-sm text-zinc-500">Disabled for the whole organization in Settings.</p>}
          {can("admin") && <Button className="mt-3" variant="secondary" onClick={() => act(() => api(`/servers/${id}/log-collection`, { method: "PATCH", body: { enabled: !s.log_collection_enabled } }))}>{s.log_collection_enabled ? "Disable for this server" : "Enable for this server"}</Button>}
          <p className="mt-3 text-sm"><Link className="text-brand hover:underline" href={`/alerts?server_id=${id}`}>Alerts for this server</Link></p>
        </Card>
      </div>
      <div className="mt-4 grid grid-cols-1 gap-4 lg:grid-cols-2">
        <ServerServices serverId={id} />
        <ServerEvents serverId={id} tz={tz} />
      </div>
      <Confirm open={confirm === "disable"} title="Disable monitoring?" body="The agent's data will be rejected until you enable the server again. The credential stays valid." confirmLabel="Disable" onClose={() => setConfirm(null)} onConfirm={() => act(() => api(`/servers/${id}`, { method: "PATCH", body: { status: "disabled" } }))} />
      <Confirm open={confirm === "revoke"} title="Revoke agent credential?" body="The agent on this host stops working immediately and cannot be re-enabled. History stays visible. To monitor the host again, enroll it with a new token." confirmLabel="Revoke" onClose={() => setConfirm(null)} onConfirm={() => act(() => api(`/servers/${id}/revoke`, { method: "POST" }))} />
      <Confirm open={confirm === "delete"} title={`Delete ${s.name}?`} body="The agent is revoked, and the server, its metrics, containers and logs are removed. This cannot be undone." confirmLabel="Delete server" onClose={() => setConfirm(null)} onConfirm={async () => { await api(`/servers/${id}`, { method: "DELETE" }); router.replace("/servers"); }} />
    </>
  );
}
