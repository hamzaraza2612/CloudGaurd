"use client";

import Link from "next/link";
import { LiveBadge, useTimeRange } from "@/components/prefs";
import { Spark } from "@/components/Spark";
import { Card, Empty, ErrorBox, LinkButton, PageHeader, Pill, Spinner, Table } from "@/components/ui";
import { ago } from "@/lib/format";
import { useApi, useLiveStream } from "@/lib/hooks";
import { ms } from "@/lib/apm";

export default function Apm() {
  const { minutes, poll, live } = useTimeRange();
  const s = useApi<any>(`/apm/services?minutes=${minutes}`, poll);
  const stream = useLiveStream(live, s.reload);
  const win = minutes >= 60 ? `${minutes / 60} h` : `${minutes} min`;
  return (
    <>
      <PageHeader title="Application performance" subtitle="Requests, errors and latency for every service that sends OpenTelemetry traces."
        actions={<>{live && <LiveBadge {...stream} />}<LinkButton variant="secondary" href="/traces">Traces</LinkButton><LinkButton variant="secondary" href="/apm/map">Service map</LinkButton><LinkButton variant="secondary" href="/errors">Errors inbox</LinkButton><LinkButton href="/apm/setup">Connect an app</LinkButton></>} />
      {s.loading && !s.data ? <Spinner /> : s.error ? <ErrorBox error={s.error} retry={s.reload} /> : !s.data.has_data ? (
        <Empty title="No traces yet" action={<LinkButton href="/apm/setup">Connect your first app</LinkButton>}>
          Add the OpenTelemetry SDK to your app (Python, Node.js, Java, Go, .NET, PHP, Ruby) and point it at CloudGuard with an ingest key. You&apos;ll see each endpoint&apos;s speed, slow database queries and every exception with its trace.
        </Empty>
      ) : (
        <Card title="Services" actions={<span className="text-xs text-zinc-500">Last {win}. Services quiet in this range are greyed out.</span>}>
          {s.data.items.length === 0 ? <p className="text-sm text-zinc-500">No services have sent traces in the last 7 days.</p> : (
            <Table head={["Service", "Apdex", "Throughput", "Response time", "Error rate", "p95", "Open errors", "Last request"]}>
              {s.data.items.map((r: any) => (
                <tr key={r.service} className={r.active ? "" : "opacity-60"}>
                  <td>
                    <Link className="flex items-center gap-2 font-medium text-brand hover:underline" href={`/apm/${encodeURIComponent(r.service)}`}>
                      <span className={`h-2 w-2 shrink-0 rounded-full ${!r.active ? "bg-zinc-400" : r.error_rate >= 5 ? "bg-red-500" : r.apdex != null && r.apdex < 0.7 ? "bg-amber-500" : "bg-emerald-500"}`} aria-hidden />
                      {r.service}
                    </Link>
                    {r.language && <span className="ml-4 text-xs text-zinc-500">{r.language}{r.version ? ` · v${r.version}` : ""}{r.environment ? ` · ${r.environment}` : ""}</span>}
                  </td>
                  <td>{r.apdex != null ? <Pill tone={r.apdex >= 0.94 ? "green" : r.apdex >= 0.7 ? "amber" : "red"}>{r.apdex.toFixed(2)}</Pill> : "—"}</td>
                  <td><div className="flex items-center gap-2"><span className="w-16 tabular-nums">{r.active ? `${r.throughput_rpm} rpm` : "—"}</span>{r.spark && <Spark values={r.spark.rpm} color="#4f8cff" width={72} height={22} />}</div></td>
                  <td><div className="flex items-center gap-2"><span className="w-16 tabular-nums">{ms(r.avg_ms)}</span>{r.spark && <Spark values={r.spark.avg_ms} color="#22c27a" width={72} height={22} />}</div></td>
                  <td>{r.active ? <Pill tone={r.error_rate >= 5 ? "red" : r.error_rate >= 1 ? "amber" : "green"}>{r.error_rate}%</Pill> : "—"}</td>
                  <td className="tabular-nums">{ms(r.p95_ms)}</td>
                  <td>{r.open_errors ? <Link href={`/errors?service=${encodeURIComponent(r.service)}`} className="text-red-600 hover:underline">{r.open_errors}</Link> : "0"}</td>
                  <td className="whitespace-nowrap text-zinc-500">{ago(r.last_seen)}</td>
                </tr>
              ))}
            </Table>
          )}
        </Card>
      )}
    </>
  );
}
