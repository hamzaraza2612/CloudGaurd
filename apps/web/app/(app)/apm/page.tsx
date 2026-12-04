"use client";

import Link from "next/link";
import { useTimeRange } from "@/components/prefs";
import { Card, Empty, ErrorBox, LinkButton, PageHeader, Pill, Spinner, Table } from "@/components/ui";
import { ago } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import { ms } from "@/lib/apm";

export default function Apm() {
  const { minutes } = useTimeRange();
  const s = useApi<any>(`/apm/services?minutes=${minutes}`, 30000);
  return (
    <>
      <PageHeader title="Application performance" subtitle="Requests, errors and latency for every service that sends OpenTelemetry traces."
        actions={<><LinkButton variant="secondary" href="/apm/map">Service map</LinkButton><LinkButton variant="secondary" href="/errors">Errors inbox</LinkButton><LinkButton href="/apm/setup">Connect an app</LinkButton></>} />
      {s.loading ? <Spinner /> : s.error ? <ErrorBox error={s.error} retry={s.reload} /> : !s.data.has_data ? (
        <Empty title="No traces yet" action={<LinkButton href="/apm/setup">Connect your first app</LinkButton>}>
          Add the OpenTelemetry SDK to your app (Python, Node.js, Java, Go, .NET, PHP, Ruby) and point it at CloudGuard with an ingest key. You&apos;ll see each endpoint&apos;s speed, slow database queries and every exception with its trace.
        </Empty>
      ) : (
        <Card title="Services">
          {s.data.items.length === 0 ? <p className="text-sm text-zinc-500">No requests in this window.</p> : (
            <Table head={["Service", "Apdex", "Requests/min", "Error rate", "p50", "p95", "Open errors", "Last request"]}>
              {s.data.items.map((r: any) => (
                <tr key={r.service}>
                  <td><Link className="font-medium text-brand hover:underline" href={`/apm/${encodeURIComponent(r.service)}`}>{r.service}</Link>{r.language && <span className="ml-2 text-xs text-zinc-500">{r.language}{r.version ? ` · v${r.version}` : ""}</span>}</td>
                  <td>{r.apdex != null ? <Pill tone={r.apdex >= 0.94 ? "green" : r.apdex >= 0.7 ? "amber" : "red"}>{r.apdex.toFixed(2)}</Pill> : "—"}</td>
                  <td className="tabular-nums">{r.throughput_rpm}</td>
                  <td><Pill tone={r.error_rate >= 5 ? "red" : r.error_rate >= 1 ? "amber" : "green"}>{r.error_rate}%</Pill></td>
                  <td className="tabular-nums">{ms(r.p50_ms)}</td>
                  <td className="tabular-nums">{ms(r.p95_ms)}</td>
                  <td>{r.open_errors ? <Link href={`/errors?service=${encodeURIComponent(r.service)}`} className="text-red-600 hover:underline">{r.open_errors}</Link> : "0"}</td>
                  <td className="text-zinc-500">{ago(r.last_seen)}</td>
                </tr>
              ))}
            </Table>
          )}
        </Card>
      )}
    </>
  );
}
