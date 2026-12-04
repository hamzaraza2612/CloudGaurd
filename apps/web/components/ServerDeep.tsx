"use client";

import Link from "next/link";
import { useApi } from "@/lib/hooks";
import { bytes, pct } from "@/lib/format";
import { fmtValue, TimeChart } from "./Chart";
import { useTimeRange } from "./prefs";
import { Card, Meter, Spinner, Table, cx } from "./ui";

type P = Record<string, any>;

/** Host charts and tables for agent 0.3 data: CPU breakdown, per-core, disk I/O, network, processes, container usage. */
export function ServerCharts({ serverId, tz, latest, platform }: { serverId: string; tz: string; latest: P | null; platform: string }) {
  const { serverRange } = useTimeRange();
  const m = useApi<any>(`/servers/${serverId}/metrics?range=${serverRange}`, 30000);
  const pts: P[] = m.data?.points || [];
  const s = (k: string, name: string, color?: string) => ({ name, color, points: pts.map((p) => ({ t: p.ts, v: p[k] ?? null })) });
  const b = m.data?.bucket_seconds || 60;
  const hasBreakdown = pts.some((p) => p.cpu_user != null);
  const hasIo = pts.some((p) => p.disk_read_bps != null);
  const win = platform === "windows";
  if (m.loading) return <Spinner />;
  return (
    <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
      <Card title={hasBreakdown ? "CPU by type" : "CPU %"}>
        {hasBreakdown ? (
          <TimeChart stacked unit="%" max={100} tz={tz} bucketSeconds={b}
            series={[s("cpu_user", "user", "#4f8cff"), s("cpu_system", win ? "privileged" : "system", "#c084fc"), ...(win ? [] : [s("cpu_iowait", "iowait", "#f5b25b"), s("cpu_steal", "steal", "#ff7a80")])]} />
        ) : <TimeChart unit="%" max={100} tz={tz} bucketSeconds={b} series={[s("cpu_percent", "CPU", "#4f8cff")]} />}
      </Card>
      <Card title="Memory and swap %">
        <TimeChart unit="%" max={100} tz={tz} bucketSeconds={b} series={[s("mem_percent", "memory", "#22c27a"), s("swap_percent", win ? "page file" : "swap", "#f5b25b")]} />
      </Card>
      <Card title="Disk I/O">
        {hasIo ? <TimeChart unit="B/s" tz={tz} bucketSeconds={b} series={[s("disk_read_bps", "read", "#4f8cff"), s("disk_write_bps", "write", "#c084fc")]} />
          : <TimeChart unit="%" max={100} tz={tz} bucketSeconds={b} series={[s("disk_percent", "disk used (fullest)", "#f5b25b")]} />}
      </Card>
      <Card title="Network">
        <TimeChart unit="B/s" tz={tz} bucketSeconds={b} series={[s("net_rx_rate", "receive", "#22c27a"), s("net_tx_rate", "send", "#4f8cff")]} />
      </Card>
      {hasIo && <Card title="Disk busy % (busiest disk)"><TimeChart unit="%" max={100} tz={tz} bucketSeconds={b} series={[s("disk_util", "busy", "#ff7a80")]} /></Card>}
      <Card title={win ? "TCP connections (established)" : "Load (1 min) and TCP established"}>
        <TimeChart tz={tz} bucketSeconds={b} series={[...(win ? [] : [s("load1", "load 1m", "#2dd4bf")]), s("tcp_established", "TCP established", "#a3e635")]} />
      </Card>
      {latest?.cores?.length ? <Cores cores={latest.cores} /> : null}
      <Filesystems latest={latest} />
    </div>
  );
}

function Cores({ cores }: { cores: (number | null)[] }) {
  return (
    <Card title={`Per-core CPU (${cores.length} cores, latest)`}>
      <div className="grid grid-cols-4 gap-2 sm:grid-cols-8">
        {cores.map((c, i) => (
          <div key={i} className="rounded-md border border-zinc-200 p-1.5 text-center dark:border-zinc-800" title={`core ${i}: ${pct(c)}`}>
            <div className="text-[11px] text-zinc-500">#{i}</div>
            <div className={cx("text-sm font-semibold tabular-nums", (c ?? 0) >= 90 ? "text-red-600 dark:text-red-400" : (c ?? 0) >= 75 ? "text-amber-600" : "")}>{pct(c)}</div>
            <Meter value={c} />
          </div>
        ))}
      </div>
    </Card>
  );
}

function Filesystems({ latest }: { latest: P | null }) {
  const disks: P[] = latest?.disks || [];
  const io: P[] = latest?.disk_io || [];
  return (
    <Card title="Filesystems and disks">
      {disks.length === 0 ? <p className="text-sm text-zinc-500">No filesystem data yet.</p> : (
        <Table head={["Mount", "Type", "Used", "Size", "Inodes", ""]}>
          {disks.map((d) => (
            <tr key={d.mount}>
              <td className="font-mono text-xs">{d.mount}{d.device && d.device !== d.mount && <div className="text-zinc-500">{d.device}</div>}</td>
              <td>{d.fstype}</td><td className="tabular-nums">{pct(d.percent)}</td><td className="whitespace-nowrap">{bytes(d.total)}</td>
              <td className="tabular-nums">{d.inodes_percent != null ? pct(d.inodes_percent) : "—"}</td><td className="w-24"><Meter value={d.percent} /></td>
            </tr>
          ))}
        </Table>
      )}
      {io.length > 0 && (
        <div className="mt-3">
          <Table head={["Disk", "Read", "Write", "IOPS r/w", "Busy"]}>
            {io.map((d) => (
              <tr key={d.name}><td className="font-mono text-xs">{d.name}</td><td className="tabular-nums">{fmtValue(d.read_bps, "B/s")}</td><td className="tabular-nums">{fmtValue(d.write_bps, "B/s")}</td>
                <td className="tabular-nums">{d.read_iops != null ? `${Math.round(d.read_iops)} / ${Math.round(d.write_iops ?? 0)}` : "—"}</td><td className="tabular-nums">{pct(d.util)}</td></tr>
            ))}
          </Table>
        </div>
      )}
    </Card>
  );
}

export function Processes({ serverId }: { serverId: string }) {
  const p = useApi<any>(`/servers/${serverId}/processes`, 30000);
  const items: P[] = p.data?.items || [];
  return (
    <Card title={`Top processes${p.data?.total ? ` (${p.data.total} running)` : ""}`}>
      {items.length === 0 ? <p className="text-sm text-zinc-500">No process data yet. Agent 0.3 or newer reports the busiest processes (command arguments that look like secrets are removed on the host).</p> : (
        <Table head={["PID", "Process", "User", "CPU", "Memory"]}>
          {items.map((x) => (
            <tr key={x.pid}>
              <td className="tabular-nums text-zinc-500">{x.pid}</td>
              <td className="max-w-[28rem]"><div className="font-medium">{x.name}</div>{x.cmd && <div className="truncate font-mono text-xs text-zinc-500" title={x.cmd}>{x.cmd}</div>}</td>
              <td className="text-zinc-500">{x.user || "—"}</td>
              <td className="tabular-nums">{x.cpu != null ? pct(x.cpu) : "—"}</td>
              <td className="whitespace-nowrap tabular-nums">{bytes(x.rss)}</td>
            </tr>
          ))}
        </Table>
      )}
    </Card>
  );
}

export function ContainerUsage({ serverId, pods }: { serverId: string; pods?: boolean }) {
  const c = useApi<any>(`/servers/${serverId}/container-stats`, 30000);
  const items: P[] = c.data?.items || [];
  if (!items.length) return null;
  return (
    <Card title={pods ? "Pod resource usage" : "Container resource usage"}>
      <Table head={[pods ? "Pod" : "Container", "CPU", "Memory", "Limit", "Net in / out", "Disk r / w"]}>
        {items.slice(0, 50).map((x) => (
          <tr key={x.container_id}>
            <td><Link className="text-brand hover:underline" href={`/containers/${x.container_id}`}>{x.name}</Link></td>
            <td className="tabular-nums">{x.cpu_percent != null ? pct(x.cpu_percent) : "—"}</td>
            <td className="whitespace-nowrap tabular-nums">{bytes(x.mem_used)}</td>
            <td className="whitespace-nowrap tabular-nums text-zinc-500">{x.mem_limit ? bytes(x.mem_limit) : "no limit"}</td>
            <td className="whitespace-nowrap tabular-nums">{x.net_rx_rate != null ? `${fmtValue(x.net_rx_rate, "B/s", true)} / ${fmtValue(x.net_tx_rate, "B/s", true)}` : "—"}</td>
            <td className="whitespace-nowrap tabular-nums">{x.blk_read_rate != null ? `${fmtValue(x.blk_read_rate, "B/s", true)} / ${fmtValue(x.blk_write_rate, "B/s", true)}` : "—"}</td>
          </tr>
        ))}
      </Table>
    </Card>
  );
}

export function Interfaces({ latest }: { latest: P | null }) {
  const ifs: P[] = (latest?.interfaces || []).filter((i: P) => i.name !== "lo");
  if (!ifs.length) return null;
  return (
    <Card title="Network interfaces">
      <Table head={["Interface", "State", "Receive", "Send", "Errors", "Drops"]}>
        {ifs.map((i) => (
          <tr key={i.name}>
            <td className="font-mono text-xs">{i.name}</td><td>{i.up ? "up" : "down"}</td>
            <td className="tabular-nums">{i.rx_rate != null ? fmtValue(i.rx_rate, "B/s") : bytes(i.rx_bytes)}</td>
            <td className="tabular-nums">{i.tx_rate != null ? fmtValue(i.tx_rate, "B/s") : bytes(i.tx_bytes)}</td>
            <td className={cx("tabular-nums", (i.rx_errors || i.tx_errors) && "text-red-600")}>{i.rx_errors != null ? (i.rx_errors || 0) + (i.tx_errors || 0) : "—"}</td>
            <td className="tabular-nums">{i.rx_drops != null ? (i.rx_drops || 0) + (i.tx_drops || 0) : "—"}</td>
          </tr>
        ))}
      </Table>
    </Card>
  );
}
