"use client";

import { useParams } from "next/navigation";
import { TimeChart } from "@/components/Chart";
import { useTimeRange } from "@/components/prefs";
import { useSession } from "@/components/session";
import { Card, ErrorBox, PageHeader, Spinner, Table, cx } from "@/components/ui";
import { decodeParam, ms } from "@/lib/apm";
import { ago } from "@/lib/format";
import { useApi } from "@/lib/hooks";

const VITALS: [string, string, string][] = [
  ["LCP", "Largest Contentful Paint", "How long until the main content shows"],
  ["INP", "Interaction to Next Paint", "How fast the page reacts to clicks and typing"],
  ["CLS", "Cumulative Layout Shift", "How much the layout jumps around"],
  ["FCP", "First Contentful Paint", "How long until anything shows"],
  ["TTFB", "Time to First Byte", "How long the server takes to answer"],
  ["load", "Page load", "Until the load event"],
];
const RATING: Record<string, [string, string]> = { good: ["text-brand dark:text-brand-bright", "Good"], needs_improvement: ["text-amber-600", "Needs improvement"], poor: ["text-red-600 dark:text-red-400", "Poor"] };

export default function BrowserApp() {
  const p = useParams<{ app: string }>();
  const app = decodeParam(p.app);
  const { tz } = useSession();
  const { minutes } = useTimeRange();
  const d = useApi<any>(`/rum/apps/${encodeURIComponent(app)}?minutes=${Math.max(15, minutes)}`, 60000);
  if (d.loading && !d.data) return <Spinner />;
  if (d.error) return <ErrorBox error={d.error} retry={d.reload} />;
  const x = d.data;
  const total = x.devices.reduce((a: number, r: any) => a + r.views, 0) || 1;
  const byDevice: Record<string, number> = {};
  x.devices.forEach((r: any) => (byDevice[r.device || "other"] = (byDevice[r.device || "other"] || 0) + r.views));
  return (
    <>
      <PageHeader crumbs={[{ href: "/browser", label: "Browser" }, { label: app }]} title={app} subtitle="Core Web Vitals at the 75th percentile, which is how Google scores them." />
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-6">
        {VITALS.map(([k, name, help]) => {
          const v = x.vitals[k];
          const [cls, label] = RATING[v?.rating] || ["", "No data"];
          return (
            <div key={k} className="rounded-xl border border-zinc-200 bg-white p-4 dark:border-zinc-800 dark:bg-zinc-900" title={help}>
              <div className="text-xs font-medium text-zinc-500">{k === "load" ? "Load" : k} <span className="sr-only">{name}</span></div>
              <div className={cx("mt-1 text-2xl font-bold tabular-nums", cls)}>{v?.p75 == null ? "—" : k === "CLS" ? v.p75 : ms(v.p75)}</div>
              <div className={cx("text-xs", cls || "text-zinc-500")}>{label}</div>
            </div>
          );
        })}
      </div>
      <div className="mt-4 grid grid-cols-1 gap-4 xl:grid-cols-2">
        <Card title="Page views and JavaScript errors">
          <TimeChart tz={tz} bucketSeconds={x.bucket_seconds} series={[
            { name: "page views", color: "#4f8cff", points: x.series.map((r: any) => ({ t: r.t, v: r.page_views })) },
            { name: "JS errors", color: "#ff7a80", points: x.series.map((r: any) => ({ t: r.t, v: r.errors })) }]} />
        </Card>
        <Card title="LCP p75 (ms)">
          <TimeChart unit="ms" tz={tz} bucketSeconds={x.bucket_seconds} threshold={2500} series={[{ name: "LCP p75", color: "#c084fc", points: x.lcp_series.map((r: any) => ({ t: r.t, v: r.p75 })) }]} />
        </Card>
      </div>
      <Card className="mt-4" title="Pages">
        <Table head={["Page", "Views", "LCP p75", "Load p75", "JS errors"]}>
          {x.pages.map((r: any) => (
            <tr key={r.page}><td className="max-w-[24rem] truncate font-mono text-xs" title={r.page}>{r.page}</td><td className="tabular-nums">{r.views}</td>
              <td className={cx("tabular-nums", r.lcp_p75 > 4000 ? "text-red-600" : r.lcp_p75 > 2500 ? "text-amber-600" : "")}>{ms(r.lcp_p75)}</td><td className="tabular-nums">{ms(r.load_p75)}</td>
              <td className={r.errors ? "text-red-600" : ""}>{r.errors}</td></tr>
          ))}
        </Table>
      </Card>
      <div className="mt-4 grid grid-cols-1 gap-4 xl:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]">
        <Card title="JavaScript errors">
          {x.errors.length === 0 ? <p className="text-sm text-zinc-500">No JavaScript errors in this range.</p> : (
            <Table head={["Error", "Count", "Last", "Page"]}>
              {x.errors.map((e: any, i: number) => (
                <tr key={i}><td className="max-w-[28rem]"><span className="font-mono text-xs font-semibold text-red-600">{e.type}</span><div className="break-words text-xs">{e.message}</div></td>
                  <td className="tabular-nums">{e.count}</td><td className="text-zinc-500">{ago(e.last_seen)}</td><td className="font-mono text-xs">{e.page}</td></tr>
              ))}
            </Table>
          )}
        </Card>
        <Card title="Devices">
          <ul className="grid gap-2 text-sm">
            {Object.entries(byDevice).sort((a, b) => b[1] - a[1]).map(([k, v]) => (
              <li key={k}><div className="flex justify-between"><span className="capitalize">{k}</span><span className="tabular-nums text-zinc-500">{Math.round((v / total) * 100)}%</span></div>
                <div className="h-1.5 rounded-full bg-zinc-200 dark:bg-zinc-800"><div className="h-full rounded-full bg-chart-1" style={{ width: `${(v / total) * 100}%` }} /></div></li>
            ))}
          </ul>
        </Card>
      </div>
    </>
  );
}
